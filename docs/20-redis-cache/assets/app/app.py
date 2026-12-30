#!/usr/bin/env python3
"""
Redis cache lab application (pure Python standard library, no pip packages).

Why no redis-py: the lab image can be the stock python:3.12-alpine image and the
code can be shipped in a ConfigMap. The tiny RESP client + blocking pool below is
deliberately explicit so that connection-pool exhaustion is observable rather
than hidden inside a library.

Endpoints (all return JSON):
  GET  /healthz
  POST /reset?flush=0|1
  GET  /stats
  POST /bloom/build?n=100000
  GET  /cache/<key>?strategy=naive|null|bloom&ttl=60
  GET  /hot?strategy=naive|mutex|logical&ttl=2&logical_ttl=2&physical_ttl=600
  POST /avalanche/preload?policy=fixed|jitter&count=500&base_ttl=6&jitter=5
  GET  /pool/ping?key=pool:key
  GET  /pool/stats
"""
import hashlib
import json
import os
import random
import re
import socket
import threading
import time
import traceback
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "RedisLabPass2026")
SENTINEL_HOSTS = os.getenv(
    "SENTINEL_HOSTS",
    "sentinel-0.sentinel-headless.redis-lab.svc.cluster.local:26379,"
    "sentinel-1.sentinel-headless.redis-lab.svc.cluster.local:26379,"
    "sentinel-2.sentinel-headless.redis-lab.svc.cluster.local:26379",
)
MASTER_NAME = os.getenv("MASTER_NAME", "mymaster")
DIRECT_HOST = os.getenv(
    "DIRECT_REDIS_HOST",
    "redis-sentinel-0.redis-sentinel-headless.redis-lab.svc.cluster.local",
)
DIRECT_PORT = int(os.getenv("DIRECT_REDIS_PORT", "6379"))
POOL_MAX = int(os.getenv("POOL_MAX_CONNECTIONS", "5"))
POOL_WAIT_TIMEOUT = float(os.getenv("POOL_WAIT_TIMEOUT", "0.2"))
POOL_SOCKET_TIMEOUT = float(os.getenv("POOL_SOCKET_TIMEOUT", "1.5"))
DB_LATENCY_MS = float(os.getenv("DB_LATENCY_MS", "50"))
HOT_DB_LATENCY_MS = float(os.getenv("HOT_DB_LATENCY_MS", "150"))
BLOOM_BITS = int(os.getenv("BLOOM_BITS", "2000000"))
BLOOM_HASHES = int(os.getenv("BLOOM_HASHES", "8"))
BLOOM_KEY = "lab:bloom:users"
HOT_CACHE_KEY = "lab:hot:product:1"
HOT_LOCK_KEY = "lab:lock:hot:product:1"
NULL_SENTINEL = "__LAB_NULL__"


# ---------------------------------------------------------------------------
# Minimal RESP2 client
# ---------------------------------------------------------------------------
class RedisError(Exception):
    pass


class RedisConnectionError(RedisError):
    pass


class RedisTimeoutError(RedisError):
    pass


class PoolTimeoutError(RedisError):
    pass


def encode_command(*args):
    parts = [b"*%d\r\n" % len(args)]
    for arg in args:
        if isinstance(arg, bytes):
            raw = arg
        elif isinstance(arg, str):
            raw = arg.encode()
        else:
            raw = str(arg).encode()
        parts.append(b"$%d\r\n%s\r\n" % (len(raw), raw))
    return b"".join(parts)


class RespConnection:
    def __init__(self, host, port, password=None, socket_timeout=5.0, connect_timeout=0.5, client_name=None):
        try:
            self.sock = socket.create_connection((host, int(port)), timeout=connect_timeout)
        except OSError as exc:
            raise RedisConnectionError(f"connect {host}:{port} failed: {exc}") from exc
        self.host = host
        self.port = int(port)
        self.sock.settimeout(socket_timeout)
        self.rfile = self.sock.makefile("rb")
        if password:
            self.command("AUTH", password)
        if client_name:
            try:
                self.command("CLIENT", "SETNAME", client_name)
            except RedisError:
                pass

    def _read_reply(self):
        line = self.rfile.readline()
        if not line:
            raise RedisConnectionError("connection closed by server")
        prefix = line[:1]
        body = line[1:-2]
        if prefix == b"+":
            return body.decode()
        if prefix == b"-":
            raise RedisError(body.decode())
        if prefix == b":":
            return int(body)
        if prefix == b"$":
            length = int(body)
            if length == -1:
                return None
            data = self.rfile.read(length + 2)
            return data[:-2]
        if prefix == b"*":
            length = int(body)
            if length == -1:
                return None
            return [self._read_reply() for _ in range(length)]
        raise RedisError(f"unexpected RESP prefix: {line!r}")

    def _read(self):
        try:
            return self._read_reply()
        except socket.timeout as exc:
            raise RedisTimeoutError("Timeout reading from socket") from exc
        except OSError as exc:
            raise RedisConnectionError(f"socket error: {exc}") from exc

    def command(self, *args):
        try:
            self.sock.sendall(encode_command(*args))
        except socket.timeout as exc:
            raise RedisTimeoutError("Timeout writing to socket") from exc
        except OSError as exc:
            raise RedisConnectionError(f"socket error: {exc}") from exc
        return self._read()

    def pipeline(self, commands):
        payload = b"".join(encode_command(*cmd) for cmd in commands)
        try:
            self.sock.sendall(payload)
        except OSError as exc:
            raise RedisConnectionError(f"socket error: {exc}") from exc
        return [self._read() for _ in commands]

    def close(self):
        try:
            self.rfile.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


class ConnectionPool:
    """Bounded blocking pool: max connections, wait timeout, socket timeout."""

    def __init__(self, factory, max_connections, wait_timeout):
        self.factory = factory
        self.max_connections = int(max_connections)
        self.wait_timeout = float(wait_timeout)
        self._idle = []
        self._created = 0
        self._in_use = 0
        self._cond = threading.Condition()

    def acquire(self):
        deadline = time.monotonic() + self.wait_timeout
        create = False
        with self._cond:
            while True:
                if self._idle:
                    conn = self._idle.pop()
                    self._in_use += 1
                    return conn
                if self._created < self.max_connections:
                    self._created += 1
                    create = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PoolTimeoutError("No connection available.")
                self._cond.wait(remaining)
        if create:
            try:
                conn = self.factory()
            except Exception:
                with self._cond:
                    self._created -= 1
                    self._cond.notify()
                raise
            with self._cond:
                self._in_use += 1
                return conn

    def release(self, conn, broken=False):
        with self._cond:
            self._in_use -= 1
            if broken:
                self._created -= 1
                conn.close()
            else:
                self._idle.append(conn)
            self._cond.notify()

    def execute(self, *args):
        conn = self.acquire()
        broken = False
        try:
            return conn.command(*args)
        except (RedisConnectionError, RedisTimeoutError):
            broken = True
            raise
        finally:
            self.release(conn, broken)

    def snapshot(self):
        with self._cond:
            return {
                "max_connections": self.max_connections,
                "wait_timeout_s": self.wait_timeout,
                "created_connections": self._created,
                "in_use": self._in_use,
                "available": len(self._idle),
            }


class SentinelClient:
    """Sentinel-aware client with a bounded pool and master rediscovery."""

    def __init__(
        self,
        sentinels,
        master_name,
        password,
        max_connections=64,
        wait_timeout=5.0,
        socket_timeout=5.0,
    ):
        self.sentinels = sentinels
        self.master_name = master_name
        self.password = password
        self.socket_timeout = socket_timeout
        self._master = None
        self._master_lock = threading.Lock()
        self.pool = ConnectionPool(self._make_connection, max_connections, wait_timeout)

    def _query_sentinels(self):
        errors = []
        for host, port in self.sentinels:
            try:
                conn = RespConnection(
                    host,
                    port,
                    self.password,
                    socket_timeout=1.0,
                    connect_timeout=0.5,
                    client_name="cache-lab-sentinel-discovery",
                )
                try:
                    res = conn.command("SENTINEL", "get-master-addr-by-name", self.master_name)
                finally:
                    conn.close()
                if res and len(res) >= 2 and res[0]:
                    return res[0].decode(), int(res[1])
                errors.append(f"{host}:{port}: empty master reply")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{host}:{port}: {exc}")
        raise RedisConnectionError("no sentinel available: " + "; ".join(errors))

    def discover_master(self, refresh=False):
        with self._master_lock:
            if self._master is None or refresh:
                self._master = self._query_sentinels()
            return self._master

    def current_master(self):
        try:
            host, port = self.discover_master()
            return {"host": host, "port": port}
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def _make_connection(self):
        host, port = self.discover_master()
        return RespConnection(
            host,
            port,
            self.password,
            socket_timeout=self.socket_timeout,
            connect_timeout=0.5,
            client_name="cache-lab-sentinel",
        )

    def _run_with_retry(self, func):
        last_exc = None
        for attempt in range(2):
            conn = None
            broken = False
            try:
                conn = self.pool.acquire()
                return func(conn)
            except (RedisConnectionError, RedisTimeoutError) as exc:
                last_exc = exc
                broken = True
                try:
                    self.discover_master(refresh=True)
                except Exception:  # noqa: BLE001
                    pass
            except RedisError as exc:
                msg = str(exc)
                if "READONLY" in msg or "MASTERDOWN" in msg:
                    last_exc = exc
                    try:
                        self.discover_master(refresh=True)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    raise
            finally:
                if conn is not None:
                    self.pool.release(conn, broken)
            if attempt == 1:
                raise last_exc
        raise last_exc or RedisError("command failed")

    def execute(self, *args):
        return self._run_with_retry(lambda conn: conn.command(*args))

    def pipeline(self, commands):
        return self._run_with_retry(lambda conn: conn.pipeline(commands))


def parse_hosts(raw):
    hosts = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        host, _, port = item.partition(":")
        hosts.append((host, int(port or "26379")))
    return hosts


# ---------------------------------------------------------------------------
# Global state / stats
# ---------------------------------------------------------------------------
_lock = threading.Lock()
_stats = defaultdict(int)
_latencies = []
_MAX_LATENCY_SAMPLES = 50000


def inc(name, n=1):
    with _lock:
        _stats[name] += n


def record_latency(ms):
    with _lock:
        if len(_latencies) < _MAX_LATENCY_SAMPLES:
            _latencies.append(round(ms, 3))


def reset_stats():
    with _lock:
        _stats.clear()
        _latencies.clear()


def percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return round(sorted_vals[f], 3)
    return round(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f), 3)


sentinel_client = SentinelClient(
    parse_hosts(SENTINEL_HOSTS), MASTER_NAME, REDIS_PASSWORD, max_connections=64, socket_timeout=5.0
)
cache_client = sentinel_client

direct_pool = ConnectionPool(
    factory=lambda: RespConnection(
        DIRECT_HOST,
        DIRECT_PORT,
        REDIS_PASSWORD,
        socket_timeout=POOL_SOCKET_TIMEOUT,
        connect_timeout=0.5,
        client_name="cache-lab-pool",
    ),
    max_connections=POOL_MAX,
    wait_timeout=POOL_WAIT_TIMEOUT,
)


def pool_snapshot():
    snap = direct_pool.snapshot()
    snap.update(
        {
            "socket_timeout_s": POOL_SOCKET_TIMEOUT,
            "direct_host": DIRECT_HOST,
            "direct_port": DIRECT_PORT,
        }
    )
    return snap


def stats_snapshot():
    with _lock:
        st = dict(_stats)
        vals = sorted(_latencies)
    return {
        "counters": st,
        "latency_ms": {
            "samples": len(vals),
            "avg": round(sum(vals) / len(vals), 3) if vals else None,
            "p50": percentile(vals, 0.50),
            "p95": percentile(vals, 0.95),
            "p99": percentile(vals, 0.99),
            "max": round(vals[-1], 3) if vals else None,
        },
        "redis_master": sentinel_client.current_master(),
        "pool": pool_snapshot(),
    }


# ---------------------------------------------------------------------------
# Fake DB layer
# ---------------------------------------------------------------------------
_ID_RE = re.compile(r"(\d+)$")


def key_numeric_id(key):
    m = _ID_RE.search(key)
    return int(m.group(1)) if m else None


def db_lookup(key, latency_ms=None):
    if latency_ms is None:
        latency_ms = DB_LATENCY_MS
    if latency_ms > 0:
        time.sleep(latency_ms / 1000.0)
    inc("db_calls")
    if key.startswith("hot:"):
        return {"id": key, "name": "hot-product", "price": 99.0}
    num = key_numeric_id(key)
    if num is not None and 1 <= num <= 100000:
        return {"id": num, "name": f"user-{num}"}
    return None


# ---------------------------------------------------------------------------
# Redis bitmap Bloom filter
# ---------------------------------------------------------------------------
def bloom_positions(key):
    digest = hashlib.blake2b(key.encode(), digest_size=16).digest()
    h1 = int.from_bytes(digest[:8], "big")
    h2 = int.from_bytes(digest[8:], "big")
    return [(h1 + i * h2) % BLOOM_BITS for i in range(BLOOM_HASHES)]


def bloom_build(n):
    started = time.time()
    cache_client.execute("DEL", BLOOM_KEY)
    cmds = []
    for i in range(1, n + 1):
        key = f"cache:{i}"
        for pos in bloom_positions(key):
            cmds.append(("SETBIT", BLOOM_KEY, pos, 1))
        if len(cmds) >= 1600:
            cache_client.pipeline(cmds)
            cmds = []
    if cmds:
        cache_client.pipeline(cmds)
    return {
        "built": n,
        "bits": BLOOM_BITS,
        "hashes": BLOOM_HASHES,
        "approx_bytes": (BLOOM_BITS + 7) // 8,
        "seconds": round(time.time() - started, 3),
    }


def bloom_might_contain(key):
    cmds = [("GETBIT", BLOOM_KEY, pos) for pos in bloom_positions(key)]
    return all(int(bit) == 1 for bit in cache_client.pipeline(cmds))


# ---------------------------------------------------------------------------
# Cache operations
# ---------------------------------------------------------------------------
def _get_raw(key):
    raw = cache_client.execute("GET", key)
    return raw.decode() if isinstance(raw, bytes) else raw


def cache_get(key, strategy, ttl):
    cache_key = f"cache:{key}"
    if strategy == "bloom":
        if not bloom_might_contain(key):
            inc("bloom_rejects")
            return {"key": key, "value": None, "source": "bloom_reject"}
    raw = _get_raw(cache_key)
    if raw is not None:
        if raw == NULL_SENTINEL:
            inc("null_hits")
            return {"key": key, "value": None, "source": "null_cache"}
        inc("cache_hits")
        return {"key": key, "value": json.loads(raw), "source": "cache"}
    inc("cache_misses")
    value = db_lookup(key)
    if value is None:
        if strategy in ("null", "bloom"):
            cache_client.execute("SETEX", cache_key, int(ttl), NULL_SENTINEL)
        return {"key": key, "value": None, "source": "db_miss"}
    cache_client.execute("SETEX", cache_key, int(ttl), json.dumps(value))
    return {"key": key, "value": value, "source": "db"}


_RELEASE_LOCK_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


def release_lock(key, token):
    try:
        cache_client.execute("EVAL", _RELEASE_LOCK_LUA, 1, key, token)
    except Exception:  # noqa: BLE001
        pass


def hot_naive(ttl):
    raw = _get_raw(HOT_CACHE_KEY)
    if raw is not None:
        inc("cache_hits")
        return {"value": json.loads(raw), "source": "cache"}
    inc("cache_misses")
    value = db_lookup("hot:product:1", HOT_DB_LATENCY_MS)
    cache_client.execute("SETEX", HOT_CACHE_KEY, int(ttl), json.dumps(value))
    return {"value": value, "source": "db"}


def hot_mutex(ttl):
    raw = _get_raw(HOT_CACHE_KEY)
    if raw is not None:
        inc("cache_hits")
        return {"value": json.loads(raw), "source": "cache"}
    inc("cache_misses")
    token = f"{os.getpid()}:{threading.get_ident()}:{time.time_ns()}"
    if cache_client.execute("SET", HOT_LOCK_KEY, token, "NX", "PX", 5000) == "OK":
        inc("lock_acquired")
        try:
            raw = _get_raw(HOT_CACHE_KEY)
            if raw is not None:
                inc("cache_hits")
                return {"value": json.loads(raw), "source": "cache_after_lock"}
            value = db_lookup("hot:product:1", HOT_DB_LATENCY_MS)
            cache_client.execute("SETEX", HOT_CACHE_KEY, int(ttl), json.dumps(value))
            return {"value": value, "source": "db_with_lock"}
        finally:
            release_lock(HOT_LOCK_KEY, token)
    inc("lock_waits")
    deadline = time.time() + 5.0
    while time.time() < deadline:
        time.sleep(0.02)
        raw = _get_raw(HOT_CACHE_KEY)
        if raw is not None:
            inc("cache_hits")
            return {"value": json.loads(raw), "source": "cache_after_lock_wait"}
    inc("lock_wait_timeouts")
    return {"value": None, "source": "lock_timeout"}


def _logical_payload(value, logical_ttl):
    return json.dumps({"value": value, "expireAt": time.time() + float(logical_ttl)})


def _logical_rebuild_sync(logical_ttl, physical_ttl):
    value = db_lookup("hot:product:1", HOT_DB_LATENCY_MS)
    payload = _logical_payload(value, logical_ttl)
    cache_client.execute("SET", HOT_CACHE_KEY, payload, "PX", int(float(physical_ttl) * 1000))
    inc("logical_sync_rebuild")
    return value


def _logical_refresh_async(logical_ttl, physical_ttl):
    token = f"refresh:{os.getpid()}:{threading.get_ident()}:{time.time_ns()}"
    try:
        if cache_client.execute("SET", HOT_LOCK_KEY, token, "NX", "PX", 10000) != "OK":
            return
        inc("stale_refresh_started")
        try:
            value = db_lookup("hot:product:1", HOT_DB_LATENCY_MS)
            payload = _logical_payload(value, logical_ttl)
            cache_client.execute("SET", HOT_CACHE_KEY, payload, "PX", int(float(physical_ttl) * 1000))
            inc("stale_refresh_done")
        finally:
            release_lock(HOT_LOCK_KEY, token)
    except Exception:  # noqa: BLE001
        inc("stale_refresh_errors")


def hot_logical(logical_ttl, physical_ttl):
    raw = _get_raw(HOT_CACHE_KEY)
    if raw is None:
        inc("cache_misses")
        value = _logical_rebuild_sync(logical_ttl, physical_ttl)
        return {"value": value, "source": "logical_miss_rebuild"}
    try:
        doc = json.loads(raw)
        value = doc["value"]
        expire_at = float(doc["expireAt"])
    except Exception:  # noqa: BLE001
        inc("cache_misses")
        value = _logical_rebuild_sync(logical_ttl, physical_ttl)
        return {"value": value, "source": "logical_decode_rebuild"}
    if time.time() < expire_at:
        inc("cache_hits")
        return {"value": value, "source": "logical_fresh"}
    inc("stale_served")
    threading.Thread(
        target=_logical_refresh_async, args=(logical_ttl, physical_ttl), daemon=True
    ).start()
    return {"value": value, "source": "logical_stale"}


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "RedisCacheLab/1.0"
    # Keep-alive + two writes (headers, body) without TCP_NODELAY triggers a
    # ~40ms delayed-ACK stall on loopback/overlay networks, which would swamp
    # the millisecond cache-hit latencies we are measuring.
    disable_nagle_algorithm = True

    def log_message(self, fmt, *args):  # noqa: A003
        if args and str(args[0]).startswith("5"):
            print(f"[{time.strftime('%H:%M:%S')}] {fmt % args}", flush=True)

    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _q(self, name, default=None):
        qs = parse_qs(urlparse(self.path).query)
        vals = qs.get(name)
        return vals[0] if vals else default

    def do_GET(self):  # noqa: N802
        started = time.time()
        path = urlparse(self.path).path
        try:
            if path == "/healthz":
                return self._send(200, {"ok": True})
            if path == "/stats":
                return self._send(200, stats_snapshot())
            if path == "/pool/stats":
                return self._send(200, pool_snapshot())
            if path.startswith("/cache/"):
                key = path[len("/cache/"):]
                strategy = self._q("strategy", "naive")
                ttl = float(self._q("ttl", "60"))
                inc("requests")
                result = cache_get(key, strategy, ttl)
                record_latency((time.time() - started) * 1000)
                return self._send(200, result)
            if path == "/hot":
                strategy = self._q("strategy", "naive")
                ttl = float(self._q("ttl", "2"))
                logical_ttl = float(self._q("logical_ttl", "2"))
                physical_ttl = float(self._q("physical_ttl", "600"))
                inc("requests")
                if strategy == "naive":
                    result = hot_naive(ttl)
                elif strategy == "mutex":
                    result = hot_mutex(ttl)
                elif strategy == "logical":
                    result = hot_logical(logical_ttl, physical_ttl)
                else:
                    return self._send(400, {"error": f"unknown strategy {strategy}"})
                record_latency((time.time() - started) * 1000)
                return self._send(200, result)
            if path == "/pool/ping":
                key = self._q("key", "pool:key")
                inc("pool_requests")
                p0 = time.time()
                try:
                    val = direct_pool.execute("GET", key)
                    inc("pool_success")
                    ms = (time.time() - p0) * 1000
                    record_latency(ms)
                    if isinstance(val, bytes):
                        val = val.decode()
                    return self._send(200, {"value": val, "latency_ms": round(ms, 3)})
                except PoolTimeoutError as exc:
                    inc("pool_errors")
                    inc("pool_wait_timeouts")
                    ms = (time.time() - p0) * 1000
                    record_latency(ms)
                    return self._send(
                        503, {"error": str(exc), "error_type": type(exc).__name__, "wait_ms": round(ms, 3)}
                    )
                except RedisTimeoutError as exc:
                    inc("pool_errors")
                    inc("pool_socket_timeouts")
                    ms = (time.time() - p0) * 1000
                    record_latency(ms)
                    return self._send(
                        503, {"error": str(exc), "error_type": type(exc).__name__, "wait_ms": round(ms, 3)}
                    )
                except RedisConnectionError as exc:
                    inc("pool_errors")
                    inc("pool_other_errors")
                    ms = (time.time() - p0) * 1000
                    record_latency(ms)
                    return self._send(
                        503, {"error": str(exc), "error_type": type(exc).__name__, "wait_ms": round(ms, 3)}
                    )
            return self._send(404, {"error": "not found", "path": path})
        except Exception as exc:  # noqa: BLE001
            inc("errors")
            record_latency((time.time() - started) * 1000)
            return self._send(
                500,
                {
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                    "traceback": traceback.format_exc(limit=3),
                },
            )

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/reset":
                flush = self._q("flush", "0") == "1"
                reset_stats()
                if flush:
                    cache_client.execute("FLUSHDB")
                return self._send(200, {"reset": True, "flushed": flush})
            if path == "/bloom/build":
                n = int(self._q("n", "100000"))
                return self._send(200, bloom_build(n))
            if path == "/avalanche/preload":
                policy = self._q("policy", "fixed")
                count = int(self._q("count", "500"))
                base_ttl = float(self._q("base_ttl", "6"))
                jitter = float(self._q("jitter", "5"))
                rng = random.Random(20261230)
                ttl_values = []
                cmds = []
                for i in range(1, count + 1):
                    ttl = base_ttl if policy == "fixed" else base_ttl + rng.uniform(0, jitter)
                    ttl_values.append(ttl)
                    cmds.append(
                        (
                            "SETEX",
                            f"cache:avalanche:{i}",
                            max(1, int(round(ttl))),
                            json.dumps({"id": i, "name": f"av-{i}"}),
                        )
                    )
                cache_client.pipeline(cmds)
                buckets = {}
                for t in ttl_values:
                    b = str(int(round(t)))
                    buckets[b] = buckets.get(b, 0) + 1
                return self._send(
                    200,
                    {
                        "policy": policy,
                        "count": count,
                        "base_ttl": base_ttl,
                        "jitter": jitter,
                        "ttl_min": min(ttl_values),
                        "ttl_max": max(ttl_values),
                        "ttl_buckets": buckets,
                    },
                )
            return self._send(404, {"error": "not found", "path": path})
        except Exception as exc:  # noqa: BLE001
            inc("errors")
            return self._send(
                500,
                {
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                    "traceback": traceback.format_exc(limit=3),
                },
            )


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 512


def main():
    port = int(os.getenv("PORT", "8080"))
    server = Server(("0.0.0.0", port), Handler)
    print(
        f"redis-cache-lab(stdlib) listening on :{port} "
        f"(sentinels={parse_hosts(SENTINEL_HOSTS)}, master={MASTER_NAME}, "
        f"direct={DIRECT_HOST}:{DIRECT_PORT}, pool_max={POOL_MAX}, "
        f"pool_wait={POOL_WAIT_TIMEOUT}s, socket_timeout={POOL_SOCKET_TIMEOUT}s, "
        f"db_latency={DB_LATENCY_MS}ms, hot_db_latency={HOT_DB_LATENCY_MS}ms)",
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
