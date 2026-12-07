#!/usr/bin/env python3
"""检查 Terraform plan，拦截对 authoritative 资源的危险变更。

用法：
    terraform show -json tfplan > tfplan.json
    python3 scripts/guard-plan.py tfplan.json
    python3 scripts/guard-plan.py tfplan.json --allow-destroy   # 明确允许删除时

检查项：
  1. 任何资源出现 delete 或 replace（actions 含 delete）→ 失败；
  2. tencentcloud_lighthouse_firewall_rule 的 before 规则在 after 中丢失 → 失败；
  3. apply 后规则里没有 SSH 端口 22（或 ALL）→ 失败。

退出码：0 通过；1 拒绝。
"""

from __future__ import annotations

import json
import sys

RULE_TYPE = "tencentcloud_lighthouse_firewall_rule"


def rule_key(rule: dict) -> tuple[str, str, str, str]:
    return (
        str(rule.get("protocol", "")).upper(),
        str(rule.get("port", "")).upper(),
        str(rule.get("cidr_block", "")),
        str(rule.get("action", "")).upper(),
    )


def port_covers_22(port: str) -> bool:
    port = str(port).strip().upper()
    if port in {"ALL", "22"}:
        return True
    for item in port.split(","):
        item = item.strip()
        if item == "22":
            return True
        if "-" in item:
            try:
                lo, hi = (int(x) for x in item.split("-", 1))
            except ValueError:
                continue
            if lo <= 22 <= hi:
                return True
    return False


def main(argv: list[str]) -> int:
    if not argv:
        print("用法: guard-plan.py <tfplan.json> [--allow-destroy]", file=sys.stderr)
        return 2

    path = argv[0]
    allow_destroy = "--allow-destroy" in argv[1:]

    with open(path, encoding="utf-8") as f:
        plan = json.load(f)

    errors: list[str] = []
    changes = plan.get("resource_changes", [])

    for rc in changes:
        addr = rc.get("address", "?")
        actions = rc.get("change", {}).get("actions", [])
        if "delete" in actions and not allow_destroy:
            errors.append(f"{addr}: plan 包含 delete（actions={actions}）")

        if rc.get("type") != RULE_TYPE:
            continue

        before = (rc.get("change", {}).get("before") or {}).get("firewall_rules") or []
        after = (rc.get("change", {}).get("after") or {}).get("firewall_rules") or []

        before_keys = {rule_key(r) for r in before}
        after_keys = {rule_key(r) for r in after}
        missing = sorted(before_keys - after_keys)
        if missing and not allow_destroy:
            errors.append(
                f"{addr}: apply 后会丢掉 {len(missing)} 条原有规则，"
                f"例如 {missing[0]}"
            )

        if not allow_destroy and (not after or not any(port_covers_22(r.get("port", "")) for r in after)):
            errors.append(f"{addr}: apply 后的规则为空或没有 22 端口（或 ALL）")

    if errors:
        print("PLAN REJECTED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        print(
            "\n如果是预期的删除/替换，请人工确认后加 --allow-destroy；"
            "否则先补 existing-rules.json / 配置，再重新 plan。",
            file=sys.stderr,
        )
        return 1

    print(f"PLAN OK: {len(changes)} 个资源变更，无 delete/replace，旧规则与 22 端口检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
