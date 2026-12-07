#!/usr/bin/env bash
# 从 Lighthouse API 导出当前防火墙规则，生成 existing-rules.json
# 用法: ./scripts/dump-rules.sh <lhins-xxxxxxxx>
set -euo pipefail

INSTANCE_ID="${1:-${TF_VAR_instance_id:-}}"
if [ -z "$INSTANCE_ID" ]; then
  echo "用法: $0 <lhins-xxxxxxxx>" >&2
  exit 1
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/existing-rules.json"
TMP="$(mktemp)"

if ! command -v tccli >/dev/null 2>&1; then
  echo "tccli 未安装。执行: apt-get install -y python3-pip && pip3 install tccli && tccli configure" >&2
  exit 1
fi

REGION="${REGION:-ap-beijing}"
TC_ARGS=(--region "$REGION")
if [ -n "${TENCENTCLOUD_SECRET_ID:-}" ]; then
  TC_ARGS+=(--secretId "$TENCENTCLOUD_SECRET_ID" --secretKey "${TENCENTCLOUD_SECRET_KEY:?缺少 TENCENTCLOUD_SECRET_KEY}")
fi

echo "== 拉取 $INSTANCE_ID 的防火墙规则 (region=$REGION) =="
tccli lighthouse DescribeFirewallRules "${TC_ARGS[@]}" \
  --InstanceId "$INSTANCE_ID" \
  --Offset 0 --Limit 100 > "$TMP"

python3 - "$OUT" "$TMP" <<'PY'
import json, sys
out, src = sys.argv[1], sys.argv[2]
data = json.load(open(src))
raw = data.get("FirewallRuleSet") or []
rules = []
for r in raw:
    # 注意：provider 1.83.x 只认 CidrBlock，读不到 Ipv6CidrBlock。
    # 这里把 IPv6 也导出来，是为了让 precondition 能发现并拒绝 apply。
    rules.append({
        "protocol": (r.get("Protocol") or "TCP").upper(),
        "port": str(r.get("Port") or "ALL"),
        "cidr_block": r.get("CidrBlock") or r.get("Ipv6CidrBlock") or "0.0.0.0/0",
        "action": (r.get("Action") or "ACCEPT").upper(),
        "description": r.get("FirewallRuleDescription") or "",
    })
json.dump(rules, open(out, "w"), ensure_ascii=False, indent=2)
print(f"共 {len(rules)} 条规则 -> {out}")
for x in rules:
    print(f'  {x["protocol"]:<7} {x["port"]:<12} {x["cidr_block"]:<18} {x["action"]:<6} {x["description"]}')
if not any(r["port"] == "ALL" or r["port"] == "22" or "22" in r["port"].split(",") for r in rules):
    print("\n[警告] 规则里没有 22 端口！terraform apply 会被 precondition 拒绝；"
          "若 SSH 不在 22，请同步修改 main.tf 里的 precondition。", file=sys.stderr)
PY

rm -f "$TMP"
echo "== 完成。下一步: terraform import + plan =="
