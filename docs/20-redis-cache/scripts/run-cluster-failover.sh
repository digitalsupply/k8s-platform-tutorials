#!/usr/bin/env bash
# Reproduce Redis Cluster master failure experiments with Chaos Mesh PodChaos.
# Usage: run-cluster-failover.sh [kill|failure] [out_dir]
#   kill    -> PodChaos pod-kill redis-cluster-0 (fast restart usually prevents failover)
#   failure -> PodChaos pod-failure 20s redis-cluster-0 (longer than cluster-node-timeout=5s)
#
# IMPORTANT: runs on a fresh redis-lab where redis-cluster-0 is still master of
# slots 0-5460 and redis-cluster-4 is its replica. Run kill then failure on the
# same fresh lab only if you understand that failure then targets cluster-0 as slave
# after kill (the saved results ran failure after kill while cluster-0 was still
# master because the kill did not trigger failover).
set -euo pipefail

MODE="${1:-kill}"
OUT_DIR="${2:-/tmp/opencode/redis-lab-cluster-${MODE}}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHAPTER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
mkdir -p "${OUT_DIR}/chaos"

case "${MODE}" in
  kill)
    CHAOS_FILE="${CHAPTER_DIR}/assets/manifests/chaos/03-podkill-cluster-master.yaml"
    CHAOS_NAME="redis-lab-kill-cluster-master"
    PROBE_DURATION=35
    ;;
  failure)
    CHAOS_FILE="${CHAPTER_DIR}/assets/manifests/chaos/04-podfailure-cluster-master.yaml"
    CHAOS_NAME="redis-lab-failure-cluster-master"
    PROBE_DURATION=32
    ;;
  *)
    echo "usage: $0 [kill|failure] [out_dir]" >&2
    exit 2
    ;;
esac

ROLE0="$(kubectl exec -n redis-lab redis-cluster-0 -- sh -c \
  'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | awk -F: "/^role:/{print \$2}"' \
  | tr -d '\r')"
if [ "${ROLE0}" != "master" ]; then
  echo "ERROR: redis-cluster-0 is '${ROLE0}', not master. Run this on a fresh redis-lab." >&2
  exit 1
fi

echo "== seed lab:key:3 (slot 1898, owned by redis-cluster-0) =="
kubectl exec -n redis-lab redis-cluster-1 -- \
  env REDISCLI_AUTH="$(kubectl get secret redis-auth -n redis-lab -o jsonpath='{.data.password}' | base64 -d)" \
  redis-cli -c SET lab:key:3 v-before-failover >/dev/null
kubectl exec -n redis-lab redis-cluster-1 -- \
  env REDISCLI_AUTH="$(kubectl get secret redis-auth -n redis-lab -o jsonpath='{.data.password}' | base64 -d)" \
  redis-cli -c GET lab:key:3

capture_state() {
  local out="$1" label="$2"
  {
    echo "# Redis Cluster ${label} — $(date -u +%FT%TZ)"
    echo "## pods"
    kubectl get pods -n redis-lab -l app=redis-cluster -o wide
    echo "## CLUSTER INFO from redis-cluster-1"
    kubectl exec -n redis-lab redis-cluster-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli CLUSTER INFO | tr -d "\r"'
    echo "## CLUSTER NODES from redis-cluster-1"
    kubectl exec -n redis-lab redis-cluster-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli CLUSTER NODES'
    echo "## Role of each cluster pod"
    for p in redis-cluster-0 redis-cluster-1 redis-cluster-2 redis-cluster-3 redis-cluster-4 redis-cluster-5; do
      echo -n "${p}: "
      kubectl exec -n redis-lab "${p}" -- sh -c \
        'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | grep -E "^(role|master_host|master_port|master_link_status)" | tr "\n" " "; echo'
    done
    echo "## GET lab:key:3 via redis-cli -c from redis-cluster-1"
    kubectl exec -n redis-lab redis-cluster-1 -- sh -c \
      'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli -c GET lab:key:3'
    echo "## redis-cluster-4 log tail"
    kubectl logs -n redis-lab redis-cluster-4 --tail=40 2>&1 || true
    echo "## redis-cluster-0 log tail"
    kubectl logs -n redis-lab redis-cluster-0 --tail=40 2>&1 || true
  } > "${out}" 2>&1
}

echo "== before =="
capture_state "${OUT_DIR}/08-cluster-${MODE}-before.txt" "before ${MODE}"

echo "== start probe (${PROBE_DURATION}s) and timeline =="
( kubectl exec -n redis-lab deploy/cache-lab -- python /app/cluster_probe.py \
    --duration "${PROBE_DURATION}" --interval 0.1 \
    > "${OUT_DIR}/08-cluster-${MODE}-probe.json" ) &
PROBE_PID=$!
(
  for _ in $(seq 1 32); do
    ts="$(date -u +%T.%3N)"
    out="$(kubectl exec -n redis-lab redis-cluster-1 -- sh -c '
      export REDISCLI_AUTH=$REDIS_PASSWORD
      redis-cli CLUSTER INFO | tr -d "\r" | grep -E "^(cluster_state|cluster_slots_ok|cluster_slots_pfail|cluster_slots_fail|cluster_known_nodes|cluster_size):" | tr "\n" " "; echo
      redis-cli CLUSTER NODES | awk "\$3 ~ /master/ {print \$2, \$3, \$9}" | tr "\n" ";"
    ' 2>&1 | tr '\n' ' ')"
    echo "${ts} ${out}"
    sleep 1
  done
) > "${OUT_DIR}/08-cluster-${MODE}-timeline.txt" 2>&1 &
TIMELINE_PID=$!

sleep 2
echo "applying PodChaos (${MODE}) at $(date -u +%FT%TZ)"
kubectl delete -f "${CHAOS_FILE}" --ignore-not-found >/dev/null 2>&1 || true
kubectl apply -f "${CHAOS_FILE}"
sleep 2
kubectl get podchaos -n redis-lab "${CHAOS_NAME}" -o yaml \
  > "${OUT_DIR}/chaos/$(basename "${CHAOS_FILE}" .yaml)-applied.yaml" 2>&1 || true
kubectl get pods -n redis-lab -l app=redis-cluster -o wide \
  > "${OUT_DIR}/08-cluster-${MODE}-pods-during.txt" 2>&1 || true

wait "${PROBE_PID}"
wait "${TIMELINE_PID}"

echo "waiting for redis-cluster-0 ready"
kubectl wait --for=condition=ready pod/redis-cluster-0 -n redis-lab --timeout=120s || true
sleep 3

kubectl get podchaos -n redis-lab "${CHAOS_NAME}" -o yaml \
  > "${OUT_DIR}/chaos/$(basename "${CHAOS_FILE}" .yaml)-after.yaml" 2>&1 || true
capture_state "${OUT_DIR}/08-cluster-${MODE}-after.txt" "after ${MODE}"

echo "done. results in ${OUT_DIR}"
