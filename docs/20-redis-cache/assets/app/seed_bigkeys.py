#!/usr/bin/env python3
"""Create deterministic big keys + small keyspace for --bigkeys / SLOWLOG lab.

Run inside the cache-lab pod:
  kubectl exec -n redis-lab deploy/cache-lab -- python /app/seed_bigkeys.py
Optional cleanup:
  kubectl exec -n redis-lab deploy/cache-lab -- python /app/seed_bigkeys.py --cleanup
"""
import argparse
import json
import time

import app


def chunks(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()
    client = app.cache_client

    if args.cleanup:
        for pattern in ("lab:big:*", "lab:small:*", "lab:bloom:*"):
            cursor = b"0"
            keys = []
            while True:
                cursor, batch = client.execute("SCAN", cursor, "MATCH", pattern, "COUNT", 500)
                keys.extend(batch)
                if int(cursor) == 0:
                    break
            for i in range(0, len(keys), 500):
                client.execute("UNLINK", *keys[i : i + 500])
        print(json.dumps({"cleanup": True, "deleted_keys": len(keys) if keys else 0}))
        return

    started = time.time()
    client.execute("FLUSHDB")
    client.execute("SET", "lab:big:string", "x" * 1048576)
    cmds = []
    for i in range(50000):
        cmds.append(("HSET", "lab:big:hash", f"field:{i}", f"value-{i}-" + "y" * 16))
        if len(cmds) >= 1000:
            client.pipeline(cmds)
            cmds = []
    if cmds:
        client.pipeline(cmds)

    cmds = []
    for i in range(100000):
        cmds.append(("RPUSH", "lab:big:list", f"item-{i}-" + "z" * 16))
        if len(cmds) >= 1000:
            client.pipeline(cmds)
            cmds = []
    if cmds:
        client.pipeline(cmds)

    cmds = []
    for i in range(50000):
        cmds.append(("SADD", "lab:big:set", f"member-{i}"))
        if len(cmds) >= 1000:
            client.pipeline(cmds)
            cmds = []
    if cmds:
        client.pipeline(cmds)

    cmds = []
    for i in range(50000):
        cmds.append(("ZADD", "lab:big:zset", i, f"member-{i}"))
        if len(cmds) >= 1000:
            client.pipeline(cmds)
            cmds = []
    if cmds:
        client.pipeline(cmds)

    cmds = []
    for i in range(20000):
        cmds.append(("SET", f"lab:small:{i}", f"small-value-{i}"))
        if len(cmds) >= 1000:
            client.pipeline(cmds)
            cmds = []
    if cmds:
        client.pipeline(cmds)

    usage = {}
    for key in (
        "lab:big:string",
        "lab:big:hash",
        "lab:big:list",
        "lab:big:set",
        "lab:big:zset",
    ):
        usage[key] = client.execute("MEMORY", "USAGE", key)
    print(
        json.dumps(
            {
                "seeded": True,
                "seconds": round(time.time() - started, 3),
                "keys": {
                    "lab:big:string": "1 MiB string",
                    "lab:big:hash": "50000 fields",
                    "lab:big:list": "100000 elements",
                    "lab:big:set": "50000 members",
                    "lab:big:zset": "50000 members",
                    "lab:small:*": "20000 small keys",
                },
                "memory_usage_bytes": usage,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
