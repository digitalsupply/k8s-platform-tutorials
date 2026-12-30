#!/usr/bin/env bash
# Reproduce the three cache pathology experiments (penetration / hot key / avalanche).
# Results are written to the output directory (default under /tmp/opencode) and are
# intentionally NOT overwritten into assets/results unless you copy them yourself.
set -euo pipefail

OUT_DIR="${1:-/tmp/opencode/redis-lab-cache-results}"
mkdir -p "${OUT_DIR}"

run_loadgen() {
  kubectl exec -n redis-lab deploy/cache-lab -- python /app/loadgen.py "$@"
}

echo "== cache penetration =="
# naive: same key / random key
run_loadgen penetration --strategy naive --count 1000 --concurrency 50 \
  --key-mode same --waves 2 --ttl 60 > "${OUT_DIR}/03-penetration-naive-same.json"
run_loadgen penetration --strategy naive --count 1000 --concurrency 50 \
  --key-mode random --waves 1 --ttl 60 > "${OUT_DIR}/03-penetration-naive-random.json"

# null cache: serial same key, concurrent same key, random keys
run_loadgen penetration --strategy null --count 200 --concurrency 1 \
  --key-mode same --waves 2 --ttl 60 > "${OUT_DIR}/03-penetration-null-same-conc1.json"
run_loadgen penetration --strategy null --count 1000 --concurrency 50 \
  --key-mode same --waves 2 --ttl 60 > "${OUT_DIR}/03-penetration-null-same-conc50.json"
run_loadgen penetration --strategy null --count 1000 --concurrency 50 \
  --key-mode random --waves 2 --ttl 60 > "${OUT_DIR}/03-penetration-null-random.json"

# bloom: build 100k-key bitmap (2M bits, 8 hashes), then same key + 20k random keys
run_loadgen penetration --strategy bloom --count 1000 --concurrency 50 \
  --key-mode same --waves 2 --ttl 60 > "${OUT_DIR}/03-penetration-bloom-same.json"
run_loadgen penetration --strategy bloom --count 20000 --concurrency 50 \
  --key-mode random --waves 1 --ttl 60 > "${OUT_DIR}/03-penetration-bloom-random.json"

echo "== hot key breakdown =="
run_loadgen hot --strategy naive --concurrency 50 --ttl 1 --logical-ttl 2 \
  > "${OUT_DIR}/04-hot-naive.json"
run_loadgen hot --strategy mutex --concurrency 50 --ttl 1 --logical-ttl 2 \
  > "${OUT_DIR}/04-hot-mutex.json"
run_loadgen hot --strategy logical --concurrency 50 --ttl 2 --logical-ttl 1 \
  > "${OUT_DIR}/04-hot-logical.json"

echo "== cache avalanche =="
run_loadgen avalanche --policy fixed --count 200 --base-ttl 3 --jitter 3 \
  --concurrency 20 > "${OUT_DIR}/04-avalanche-fixed.json"
run_loadgen avalanche --policy jitter --count 200 --base-ttl 3 --jitter 3 \
  --concurrency 20 > "${OUT_DIR}/04-avalanche-jitter.json"

echo "done. results in ${OUT_DIR}"
