#!/usr/bin/env bash
# 一键安全流程：导出规则 -> init -> import -> plan -> 机器检查
# 加 -y 参数则检查通过后直接 apply。
#
# 用法:
#   export TENCENTCLOUD_SECRET_ID=...
#   export TENCENTCLOUD_SECRET_KEY=...
#   ./scripts/apply-safe.sh <lhins-xxxxxxxx>       # 只到 plan + guard
#   ./scripts/apply-safe.sh <lhins-xxxxxxxx> -y    # 检查通过后 apply
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

INSTANCE_ID="${1:-${TF_VAR_instance_id:-}}"
if [ -z "$INSTANCE_ID" ]; then
  echo "用法: $0 <lhins-xxxxxxxx> [-y]" >&2
  exit 1
fi
AUTO=0
[ "${2:-}" = "-y" ] && AUTO=1

if [ -z "${TENCENTCLOUD_SECRET_ID:-}" ]; then
  echo "[提示] 未设置 TENCENTCLOUD_SECRET_ID，将尝试使用 tccli 已配置的凭据。" >&2
fi

echo "== 1/6 导出现有规则 =="
./scripts/dump-rules.sh "$INSTANCE_ID"

echo "== 2/6 terraform init =="
terraform init -input=false -no-color

echo "== 3/6 import 现有规则集 =="
if terraform state list 2>/dev/null | grep -q 'tencentcloud_lighthouse_firewall_rule.relay'; then
  echo "已在 state 中，跳过 import"
else
  terraform import -input=false -no-color \
    tencentcloud_lighthouse_firewall_rule.relay "$INSTANCE_ID"
fi

echo "== 4/6 plan =="
terraform plan -input=false -no-color -out=tfplan

echo "== 5/6 机器检查 plan（拒绝 delete/replace、拒绝丢旧规则） =="
terraform show -json tfplan > tfplan.json
python3 scripts/guard-plan.py tfplan.json

echo
echo "== 6/6 =="
if [ "$AUTO" = "1" ]; then
  terraform apply -input=false -no-color tfplan
  echo "已 apply。请从外部网络验证端口，不要只看本机 ss。"
else
  echo "guard 通过。请再人工核对 terraform show tfplan：应当只有新增，没有删除/替换。"
  echo "确认无误后执行: terraform apply tfplan"
fi
