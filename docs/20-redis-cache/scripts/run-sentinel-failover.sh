#!/usr/bin/env bash
# Reproduce Sentinel PodChaos pod-kill of the initial master redis-sentinel-0.
# Assumes a fresh redis-lab where redis-sentinel-0 is still master.
# Captures probe JSON, master-view timeline, before/during/after state and logs.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHAPTER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CHAOS_FILE="${CHAPTER_DIR}/assets/manifests/chaos/01-podkill-sentinel-master.yaml"
OUT_DIR="${1:-/tmp/opencode/redis-lab-sentinel-failover}"
mkdir -p "${OUT_DIR}/chaos"

ROLE="$(kubectl exec -n redis-lab redis-sentinel-0 -- sh -c \
  'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | awk -F: "/^role:/{print \$2}"' \
  | tr -d '\r')"
if [ "${ROLE}" != "master" ]; then
  echo "ERROR: redis-sentinel-0 is '${ROLE}', not master. Run on a fresh redis-lab." >&2
  exit 1
fi

capture_state() {
  local out="$1" label="$2"
  {
    echo "# Sentinel failover ${label} — $(date -u +%FT%TZ)"
    echo "## pods"
    kubectl get pods -n redis-lab -o wide
    echo "## sentinel-1 master view"
    kubectl exec -n redis-lab sentinel-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli -p 26379 --raw SENTINEL get-master-addr-by-name mymaster'
    echo "--- master fields"
    kubectl exec -n redis-lab sentinel-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli -p 26379 SENTINEL master mymaster | paste - -' \
      | grep -E '^(name|ip|port|flags|down-after-milliseconds|config-epoch|num-slaves|num-other-sentinels|quorum|failover-timeout)\b'
    echo "--- replicas fields"
    kubectl exec -n redis-lab sentinel-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli -p 26379 SENTINEL replicas mymaster'
    echo "## roles"
    for p in redis-sentinel-0 redis-sentinel-1 redis-sentinel-2; do
      echo "-- ${p}"
      kubectl exec -n redis-lab "${p}" -- sh -c \
        'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | grep -E "^(role|master_host|master_port|master_link_status|connected_slaves|run_id):"'
    done
    echo "## app stats"
    kubectl exec -n redis-lab deploy/cache-lab -- python -c \
      'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8080/stats", timeout=5).read().decode())'
  } > "${out}" 2>&1
}

echo "== before =="
capture_state "${OUT_DIR}/06-sentinel-failover-before.txt" "before kill"

echo "== start probe (45s) and timeline =="
( kubectl exec -n redis-lab deploy/cache-lab -- python /app/loadgen.py probe \
    --duration 45 --interval 0.2 > "${OUT_DIR}/06-sentinel-failover-probe.json" ) &
PROBE_PID=$!
(
  for _ in $(seq 1 45); do
    ts="$(date -u +%T.%3N)"
    out="$(kubectl exec -n redis-lab sentinel-0 -- sh -c '
      export REDISCLI_AUTH=$REDIS_PASSWORD
      m=$(redis-cli -p 26379 --raw SENTINEL get-master-addr-by-name mymaster | tr "\n" " ")
      f=$(redis-cli -p 26379 SENTINEL master mymaster | paste - - | grep -E "^(flags|config-epoch|num-slaves|num-other-sentinels|quorum)" | tr "\n" " ")
      echo "$m $f"
    ' 2>&1 | tr '\n' ' ')"
    echo "${ts} ${out}"
    sleep 1
  done
) > "${OUT_DIR}/06-sentinel-failover-timeline.txt" 2>&1 &
TIMELINE_PID=$!

sleep 2
echo "applying PodChaos at $(date -u +%FT%TZ)"
kubectl delete -f "${CHAOS_FILE}" --ignore-not-found >/dev/null 2>&1 || true
kubectl apply -f "${CHAOS_FILE}"
sleep 2
kubectl get podchaos -n redis-lab redis-lab-kill-sentinel-master -o yaml \
  > "${OUT_DIR}/chaos/01-podkill-sentinel-applied.yaml" 2>&1 || true
kubectl get pods -n redis-lab -o wide \
  > "${OUT_DIR}/06-sentinel-failover-pods-during.txt" 2>&1 || true

wait "${PROBE_PID}"
wait "${TIMELINE_PID}"

echo "waiting for redis-sentinel-0 ready and Sentinel to convert it to replica"
kubectl wait --for=condition=ready pod/redis-sentinel-0 -n redis-lab --timeout=90s || true
sleep 35

kubectl get podchaos -n redis-lab redis-lab-kill-sentinel-master -o yaml \
  > "${OUT_DIR}/chaos/01-podkill-sentinel-after.yaml" 2>&1 || true
capture_state "${OUT_DIR}/06-sentinel-failover-after.txt" "after kill"
{
  echo "## sentinel-0 log (tail)"
  kubectl logs -n redis-lab sentinel-0 --tail=60 2>&1 || true
  echo "## sentinel-1 log (tail)"
  kubectl logs -n redis-lab sentinel-1 --tail=80 2>&1 || true
  echo "## sentinel-2 log (tail)"
  kubectl logs -n redis-lab sentinel-2 --tail=80 2>&1 || true
  echo "## redis-sentinel-0 log (bootstrap + role change)"
  kubectl logs -n redis-lab redis-sentinel-0 --tail=60 2>&1 || true
  echo "## redis-sentinel-1 log (promotion)"
  kubectl logs -n redis-lab redis-sentinel-1 --tail=60 2>&1 || true
} >> "${OUT_DIR}/06-sentinel-failover-after.txt"

echo "done. results in ${OUT_DIR}"
