#!/usr/bin/env python3
"""Concurrent HTTP load generator and experiment orchestrator for cache-lab."""
import argparse
import http.client
import json
import random
import statistics
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

BASE = "http://127.0.0.1:8080"
_tls = threading.local()


def _reset_conn():
    conn = getattr(_tls, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    _tls.conn = None


def _conn(timeout):
    conn = getattr(_tls, "conn", None)
    if conn is None:
        u = urlparse(BASE)
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
        _tls.conn = conn
    else:
        conn.timeout = timeout
    return conn


def call(method, path, timeout=15):
    """HTTP call over a per-thread keep-alive connection."""
    t0 = time.time()
    try:
        conn = _conn(timeout)
        conn.request(method, path, headers={"Connection": "keep-alive"})
        resp = conn.getresponse()
        raw = resp.read().decode()
        status = resp.status
        try:
            body = json.loads(raw)
        except Exception:  # noqa: BLE001
            body = {"raw": raw}
        return status, body, (time.time() - t0) * 1000
    except Exception as exc:  # noqa: BLE001
        _reset_conn()
        return 0, {"error": repr(exc)}, (time.time() - t0) * 1000


def pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    if f == c:
        return round(s[f], 3)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def summary(latencies):
    return {
        "count": len(latencies),
        "avg_ms": round(statistics.mean(latencies), 3) if latencies else None,
        "p50_ms": pct(latencies, 0.50),
        "p95_ms": pct(latencies, 0.95),
        "p99_ms": pct(latencies, 0.99),
        "max_ms": round(max(latencies), 3) if latencies else None,
    }


def parallel_requests(paths, concurrency):
    """Fire all paths as simultaneously as possible; returns per-request rows."""
    n = len(paths)
    barrier = threading.Barrier(min(concurrency, n) or 1)
    rows = []
    lock = threading.Lock()
    started = time.time()

    def one(idx_path):
        idx, path = idx_path
        # Only the first wave of threads waits on the barrier.
        if idx < concurrency:
            try:
                barrier.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        status, body, ms = call("GET", path)
        with lock:
            rows.append(
                {
                    "idx": idx,
                    "status": status,
                    "ms": ms,
                    "source": body.get("source") if isinstance(body, dict) else None,
                    "error": body.get("error") if isinstance(body, dict) else None,
                }
            )

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        list(ex.map(one, enumerate(paths)))
    return rows, (time.time() - started) * 1000


def experiment_penetration(args):
    strategy = args.strategy
    count = args.count
    if args.key_mode == "same":
        keys = ["999999"] * count
    else:
        rng = random.Random(20261230)
        keys = [str(900000 + rng.randint(0, 99999)) for _ in range(count)]

    call("POST", "/reset?flush=1")
    if strategy == "bloom":
        build_result = call("POST", f"/bloom/build?n=100000")[1]
    else:
        build_result = None

    waves = []
    for wave in range(1, args.waves + 1):
        call("POST", "/reset?flush=0")
        paths = [f"/cache/{k}?strategy={strategy}&ttl={args.ttl}" for k in keys]
        rows, wall_ms = parallel_requests(paths, args.concurrency)
        time.sleep(0.05)
        stats = call("GET", "/stats")[1]
        waves.append(
            {
                "wave": wave,
                "wall_ms": round(wall_ms, 3),
                "http_status": dict(Counter(r["status"] for r in rows)),
                "sources": dict(Counter(r["source"] for r in rows if r["source"])),
                "latency_ms": summary([r["ms"] for r in rows]),
                "counters": stats["counters"],
            }
        )
    return {
        "experiment": "cache_penetration",
        "strategy": strategy,
        "key_mode": args.key_mode,
        "count": count,
        "concurrency": args.concurrency,
        "ttl": args.ttl,
        "bloom_build": build_result,
        "waves": waves,
    }


def experiment_hot(args):
    strategy = args.strategy
    concurrency = args.concurrency
    ttl = args.ttl
    logical_ttl = args.logical_ttl
    call("POST", "/reset?flush=1")
    # Warm the hot key once.
    warm_path = (
        f"/hot?strategy={strategy}&ttl={ttl}&logical_ttl={logical_ttl}&physical_ttl=600"
    )
    warm_status, warm_body, warm_ms = call("GET", warm_path)
    # Wait until the hot key expires (naive/mutex TTL, logical expireAt).
    wait_s = logical_ttl if strategy == "logical" else ttl
    time.sleep(wait_s + 0.5)
    call("POST", "/reset?flush=0")
    paths = [warm_path] * concurrency
    rows, wall_ms = parallel_requests(paths, concurrency)
    time.sleep(0.35)  # let async logical refresh finish
    stats = call("GET", "/stats")[1]
    # Sample current hot key TTL/PTTL and type for evidence.
    return {
        "experiment": "hot_key_breakdown",
        "strategy": strategy,
        "concurrency": concurrency,
        "ttl": ttl,
        "logical_ttl": logical_ttl,
        "warm": {"status": warm_status, "body": warm_body, "ms": round(warm_ms, 3)},
        "wait_before_burst_s": wait_s + 0.5,
        "wall_ms": round(wall_ms, 3),
        "http_status": dict(Counter(r["status"] for r in rows)),
        "sources": dict(Counter(r["source"] for r in rows if r["source"])),
        "latency_ms": summary([r["ms"] for r in rows]),
        "counters": stats["counters"],
        "app_latency_ms": stats["latency_ms"],
    }


def experiment_avalanche(args):
    policy = args.policy
    count = args.count
    base_ttl = args.base_ttl
    jitter = args.jitter
    call("POST", "/reset?flush=1")
    preload = call(
        "POST",
        f"/avalanche/preload?policy={policy}&count={count}"
        f"&base_ttl={base_ttl}&jitter={jitter}",
    )[1]
    call("POST", "/reset?flush=0")
    # Wait until base TTL has just expired; with fixed TTL nearly all keys expire
    # together, with jitter only the base_ttl bucket does.
    wait_s = base_ttl + 0.6
    time.sleep(wait_s)
    paths = [f"/cache/avalanche:{i}?strategy=naive&ttl=60" for i in range(1, count + 1)]
    rows, wall_ms = parallel_requests(paths, args.concurrency)
    stats = call("GET", "/stats")[1]
    return {
        "experiment": "cache_avalanche",
        "policy": policy,
        "count": count,
        "base_ttl": base_ttl,
        "jitter": jitter,
        "wait_s": wait_s,
        "preload": preload,
        "wall_ms": round(wall_ms, 3),
        "http_status": dict(Counter(r["status"] for r in rows)),
        "sources": dict(Counter(r["source"] for r in rows if r["source"])),
        "latency_ms": summary([r["ms"] for r in rows]),
        "counters": stats["counters"],
        "app_latency_ms": stats["latency_ms"],
    }


def experiment_pool(args):
    call("POST", "/reset?flush=0")
    paths = [f"/pool/ping?key=pool:key"] * args.count
    rows, wall_ms = parallel_requests(paths, args.concurrency)
    stats = call("GET", "/stats")[1]
    errors = Counter(
        (r["error"] or "").split("\n")[0][:160] for r in rows if r["error"]
    )
    return {
        "experiment": "connection_pool",
        "phase": args.phase,
        "count": args.count,
        "concurrency": args.concurrency,
        "wall_ms": round(wall_ms, 3),
        "http_status": dict(Counter(r["status"] for r in rows)),
        "latency_ms": summary([r["ms"] for r in rows]),
        "error_messages": dict(errors.most_common(5)),
        "counters": stats["counters"],
        "app_latency_ms": stats["latency_ms"],
        "pool": stats.get("pool"),
    }


def experiment_probe(args):
    """Sequential cache probe used during Sentinel/Cluster failover."""
    duration = args.duration
    interval = args.interval
    deadline = time.time() + duration
    ok = 0
    errors = []
    latencies = []
    first_error = None
    t_start = time.time()
    while time.time() < deadline:
        status, body, ms = call("GET", "/cache/12345?strategy=naive&ttl=60", timeout=5)
        latencies.append(ms)
        if status == 200 and isinstance(body, dict) and body.get("source") in (
            "cache",
            "db",
            "db_miss",
            "null_cache",
        ):
            ok += 1
        else:
            if first_error is None:
                first_error = {
                    "at_s": round(time.time() - t_start, 3),
                    "status": status,
                    "error": (body.get("error") if isinstance(body, dict) else str(body))[:200],
                }
            errors.append({"at_s": round(time.time() - t_start, 3), "status": status,
                           "error": (body.get("error") if isinstance(body, dict) else str(body))[:200]})
        time.sleep(interval)
    return {
        "experiment": "availability_probe",
        "duration_s": duration,
        "interval_s": interval,
        "requests": ok + len(errors),
        "ok": ok,
        "errors": len(errors),
        "error_rate": round(len(errors) / max(1, ok + len(errors)), 4),
        "first_error": first_error,
        "error_samples": errors[:10],
        "latency_ms": summary(latencies),
    }


def main():
    global BASE
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=BASE)
    sub = parser.add_subparsers(dest="mode", required=True)

    p = sub.add_parser("penetration")
    p.add_argument("--strategy", choices=["naive", "null", "bloom"], required=True)
    p.add_argument("--count", type=int, default=1000)
    p.add_argument("--concurrency", type=int, default=50)
    p.add_argument("--key-mode", dest="key_mode", choices=["same", "random"], default="same")
    p.add_argument("--waves", type=int, default=2)
    p.add_argument("--ttl", type=int, default=60)

    h = sub.add_parser("hot")
    h.add_argument("--strategy", choices=["naive", "mutex", "logical"], required=True)
    h.add_argument("--concurrency", type=int, default=200)
    h.add_argument("--ttl", type=float, default=2)
    h.add_argument("--logical-ttl", type=float, default=2)

    a = sub.add_parser("avalanche")
    a.add_argument("--policy", choices=["fixed", "jitter"], required=True)
    a.add_argument("--count", type=int, default=500)
    a.add_argument("--base-ttl", type=float, default=6)
    a.add_argument("--jitter", type=float, default=5)
    a.add_argument("--concurrency", type=int, default=20)

    pl = sub.add_parser("pool")
    pl.add_argument("--count", type=int, default=100)
    pl.add_argument("--concurrency", type=int, default=100)
    pl.add_argument("--phase", default="baseline")

    pr = sub.add_parser("probe")
    pr.add_argument("--duration", type=float, default=30)
    pr.add_argument("--interval", type=float, default=0.2)

    args = parser.parse_args()
    BASE = args.base_url.rstrip("/")

    if args.mode == "penetration":
        result = experiment_penetration(args)
    elif args.mode == "hot":
        result = experiment_hot(args)
    elif args.mode == "avalanche":
        result = experiment_avalanche(args)
    elif args.mode == "pool":
        result = experiment_pool(args)
    elif args.mode == "probe":
        result = experiment_probe(args)
    else:
        raise SystemExit(f"unknown mode {args.mode}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
