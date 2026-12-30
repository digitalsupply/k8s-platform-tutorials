#!/usr/bin/env bash
# Reproduce connection-pool exhaustion using a real server-side stall:
#   CLIENT PAUSE 1000ms ALL  -> wait timeout (200ms) / "No connection available."
#   CLIENT PAUSE 2500ms ALL  -> socket timeout (1.5s) / "Timeout reading from socket"
#
# IMPORTANT: cache-lab's direct pool points at the initial master redis-sentinel-0.
# Run this BEFORE the Sentinel failover experiment (or on a fresh redis-lab).
set -euo pipefail

OUT_DIR="${1:-/tmp/opencode/redis-lab-pool-results}"
mkdir -p "${OUT_DIR}"

run_pool() {
  kubectl exec -n redis-lab deploy/cache-lab -- python /app/loadgen.py pool "$@"
}

ROLE="$(kubectl exec -n redis-lab redis-sentinel-0 -- sh -c \
  'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | awk -F: "/^role:/{print \$2}"' \
  | tr -d '\r')"
if [ "${ROLE}" != "master" ]; then
  echo "ERROR: redis-sentinel-0 is '${ROLE}', not master; the direct pool would point to a replica and writes/reads semantics differ." >&2
  echo "Run this on a fresh redis-lab or before Sentinel failover." >&2
  exit 1
fi

PASS="$(kubectl get secret redis-auth -n redis-lab -o jsonpath='{.data.password}' | base64 -d)"

echo "== baseline =="
run_pool --phase baseline --count 500 --concurrency 50 > "${OUT_DIR}/05-pool-baseline.json"

echo "== CLIENT PAUSE 1000ms ALL (wait timeout) =="
kubectl exec -n redis-lab redis-sentinel-0 -- \
  env REDISCLI_AUTH="${PASS}" redis-cli CLIENT PAUSE 1000 ALL >/dev/null
run_pool --phase server-pause-1000ms --count 500 --concurrency 50 \
  > "${OUT_DIR}/05-pool-chaos-server-pause-1000.json"

sleep 1.5
echo "== recovery =="
run_pool --phase recovery-after-pause --count 500 --concurrency 50 \
  > "${OUT_DIR}/05-pool-recovery.json"

echo "== CLIENT PAUSE 2500ms ALL (socket timeout, 5 in-flight) =="
kubectl exec -n redis-lab redis-sentinel-0 -- \
  env REDISCLI_AUTH="${PASS}" redis-cli CLIENT PAUSE 2500 ALL >/dev/null
run_pool --phase server-pause-2500ms --count 20 --concurrency 5 \
  > "${OUT_DIR}/05-pool-socket-timeout.json"
sleep 3

echo "done. results in ${OUT_DIR}"
