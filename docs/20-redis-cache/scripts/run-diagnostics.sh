#!/usr/bin/env bash
# Reproduce INFO / SLOWLOG / --bigkeys diagnostics on the current Sentinel master.
# WARNING: seed_bigkeys.py runs FLUSHDB and writes ~20k keys (about 20MB) with
# maxmemory 200MB/noeviction. Only run in the isolated redis-lab namespace.
set -euo pipefail

OUT_DIR="${1:-/tmp/opencode/redis-lab-diagnostics-results}"
mkdir -p "${OUT_DIR}"

# Find the current master pod among the 3 Sentinel data nodes.
MASTER_POD=""
for p in redis-sentinel-0 redis-sentinel-1 redis-sentinel-2; do
  role="$(kubectl exec -n redis-lab "${p}" -- sh -c \
    'export REDISCLI_AUTH=$REDIS_PASSWORD; redis-cli INFO replication | tr -d "\r" | awk -F: "/^role:/{print \$2}"' \
    2>/dev/null | tr -d '\r' || true)"
  if [ "${role}" = "master" ]; then
    MASTER_POD="${p}"
    break
  fi
done
if [ -z "${MASTER_POD}" ]; then
  echo "ERROR: could not find Sentinel master pod" >&2
  exit 1
fi
echo "master pod: ${MASTER_POD}"

echo "== seed big keys =="
kubectl exec -n redis-lab deploy/cache-lab -- python /app/seed_bigkeys.py \
  > "${OUT_DIR}/07-diagnostics-seed.json"

echo "== INFO =="
kubectl exec -n redis-lab "${MASTER_POD}" -- sh -c '
  export REDISCLI_AUTH=$REDIS_PASSWORD
  echo "## INFO server"
  redis-cli INFO server | tr -d "\r" | grep -E "^(redis_version|redis_mode|os|process_id|tcp_port|uptime_in_seconds|config_file):"
  echo "## INFO memory"
  redis-cli INFO memory | tr -d "\r" | grep -E "^(used_memory_human|used_memory_peak_human|used_memory_rss_human|mem_fragmentation_ratio|maxmemory_human|maxmemory_policy):"
  echo "## INFO clients"
  redis-cli INFO clients | tr -d "\r" | grep -E "^(connected_clients|blocked_clients|rejected_connections):"
  echo "## INFO persistence"
  redis-cli INFO persistence | tr -d "\r" | grep -E "^(loading|rdb_last_bgsave_status|aof_enabled|aof_last_bgrewrite_status|aof_last_write_status):"
  echo "## INFO replication"
  redis-cli INFO replication | tr -d "\r" | grep -E "^(role|connected_slaves|master_host|master_link_status|master_repl_offset):"
  echo "## INFO keyspace"
  redis-cli INFO keyspace | tr -d "\r" | grep -E "^db"
  echo "DBSIZE: $(redis-cli DBSIZE)"
  echo "## INFO stats (selected)"
  redis-cli INFO stats | tr -d "\r" | grep -E "^(total_commands_processed|instantaneous_ops_per_sec|keyspace_hits|keyspace_misses|expired_keys|evicted_keys):"
  echo "## CONFIG (selected)"
  redis-cli CONFIG GET maxmemory maxmemory-policy appendonly save slowlog-log-slower-than slowlog-max-len replica-read-only min-replicas-to-write tcp-backlog | paste - -
' > "${OUT_DIR}/07-diagnostics-info.txt"

echo "== SLOWLOG (threshold 10ms) =="
kubectl exec -n redis-lab "${MASTER_POD}" -- sh -c '
  export REDISCLI_AUTH=$REDIS_PASSWORD
  echo "## CONFIG slowlog"
  redis-cli CONFIG GET slowlog-log-slower-than
  redis-cli CONFIG GET slowlog-max-len
  echo "## SLOWLOG RESET"
  redis-cli SLOWLOG RESET
  redis-cli EVAL "local s=0 for i=1,5000000 do s=s+i end return s" 0
  echo "KEYS lab:small:* returned: $(redis-cli KEYS "lab:small:*" | wc -l) keys"
  echo "HGETALL lines: $(redis-cli HGETALL lab:big:hash | wc -l)"
  echo "LRANGE items: $(redis-cli LRANGE lab:big:list 0 -1 | wc -l)"
  echo "ZRANGE members: $(redis-cli ZRANGE lab:big:zset 0 -1 | wc -l)"
  echo "## SLOWLOG LEN"
  redis-cli SLOWLOG LEN
  echo "## SLOWLOG GET 10"
  redis-cli SLOWLOG GET 10
  echo "## INFO commandstats (selected)"
  redis-cli INFO commandstats | tr -d "\r" | grep -E "cmdstat_(eval|keys|hgetall|lrange|zrange):"
' > "${OUT_DIR}/07-diagnostics-slowlog.txt"

echo "== --bigkeys =="
START_MS="$(date +%s%3N)"
{
  echo "# redis-cli --bigkeys on master ${MASTER_POD} — $(date -u +%FT%TZ)"
  echo "## command: REDISCLI_AUTH=<redacted> redis-cli --bigkeys"
  kubectl exec -n redis-lab "${MASTER_POD}" -- sh -c \
    'REDISCLI_AUTH=$REDIS_PASSWORD redis-cli --bigkeys'
  END_MS="$(date +%s%3N)"
  echo "## host-measured wall time (includes kubectl exec overhead): $((END_MS - START_MS)) ms"
} > "${OUT_DIR}/07-diagnostics-bigkeys.txt"

echo "done. results in ${OUT_DIR}"
