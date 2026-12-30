#!/usr/bin/env python3
"""Sequential Redis Cluster probe used during Chaos Mesh PodKill failover.

Talks RESP directly to a seed node (redis-cluster-1) inside the pod, follows
MOVED redirects, and records availability/latency/error timings for a key in
the killed master's slot range (slot 1898 = lab:key:3).
"""
import argparse
import json
import statistics
import time
from collections import Counter

import app


class ClusterProbe:
    def __init__(self, seed_host, seed_port, password):
        self.seed = (seed_host, int(seed_port))
        self.password = password
        self.conns = {}

    def _connect(self, host, port):
        key = (host, int(port))
        conn = self.conns.get(key)
        if conn is None:
            conn = app.RespConnection(
                host,
                int(port),
                self.password,
                socket_timeout=2.0,
                connect_timeout=0.5,
                client_name="cluster-failover-probe",
            )
            self.conns[key] = conn
        return conn

    def _drop(self, host, port):
        conn = self.conns.pop((host, int(port)), None)
        if conn is not None:
            conn.close()

    def command(self, *args):
        host, port = self.seed
        for _ in range(5):
            try:
                conn = self._connect(host, port)
                return conn.command(*args)
            except app.RedisError as exc:
                msg = str(exc)
                if msg.startswith("MOVED ") or msg.startswith("ASK "):
                    parts = msg.split()
                    target_host, target_port = parts[2].rsplit(":", 1)
                    host, port = target_host, int(target_port)
                    if msg.startswith("ASK "):
                        self._connect(host, port).command("ASKING")
                    continue
                self._drop(host, port)
                raise
        raise app.RedisError("too many cluster redirects")


def pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed-host", default="redis-cluster-1.redis-cluster-headless.redis-lab.svc.cluster.local")
    parser.add_argument("--seed-port", type=int, default=6379)
    parser.add_argument("--key", default="lab:key:3")
    parser.add_argument("--expected", default="v-before-failover")
    parser.add_argument("--duration", type=float, default=35)
    parser.add_argument("--interval", type=float, default=0.1)
    args = parser.parse_args()

    probe = ClusterProbe(args.seed_host, args.seed_port, app.REDIS_PASSWORD)
    deadline = time.time() + args.duration
    started = time.time()
    ok = 0
    errors = []
    latencies = []
    counter = Counter()
    while time.time() < deadline:
        t0 = time.time()
        try:
            raw = probe.command("GET", args.key)
            val = raw.decode() if isinstance(raw, bytes) else raw
            ms = (time.time() - t0) * 1000
            latencies.append(ms)
            if val == args.expected:
                ok += 1
                counter["ok"] += 1
            else:
                errors.append(
                    {"at_s": round(time.time() - started, 3), "status": "unexpected_value", "error": repr(val), "latency_ms": round(ms, 3)}
                )
                counter["unexpected_value"] += 1
        except Exception as exc:  # noqa: BLE001
            ms = (time.time() - t0) * 1000
            latencies.append(ms)
            msg = str(exc)
            errors.append(
                {
                    "at_s": round(time.time() - started, 3),
                    "status": "error",
                    "error": msg[:240],
                    "latency_ms": round(ms, 3),
                }
            )
            # Normalize connection-refused errors so the summary stays readable.
            if "Connection refused" in msg or "connect " in msg:
                counter["connection_refused"] += 1
            elif "CLUSTERDOWN" in msg:
                counter["clusterdown"] += 1
            elif "Timeout" in msg:
                counter["timeout"] += 1
            else:
                counter[msg[:60]] += 1
        time.sleep(args.interval)

    total = ok + len(errors)
    result = {
        "experiment": "cluster_failover_probe",
        "key": args.key,
        "seed": f"{args.seed_host}:{args.seed_port}",
        "duration_s": args.duration,
        "interval_s": args.interval,
        "requests": total,
        "ok": ok,
        "errors": len(errors),
        "error_rate": round(len(errors) / max(1, total), 4),
        "error_classes": dict(counter),
        "first_error": errors[0] if errors else None,
        "last_error": errors[-1] if errors else None,
        "error_samples": errors[:12],
        "latency_ms": {
            "count": len(latencies),
            "avg_ms": round(statistics.mean(latencies), 3) if latencies else None,
            "p50_ms": pct(latencies, 0.50),
            "p95_ms": pct(latencies, 0.95),
            "p99_ms": pct(latencies, 0.99),
            "max_ms": round(max(latencies), 3) if latencies else None,
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
