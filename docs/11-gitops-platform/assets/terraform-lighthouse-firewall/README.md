# terraform-lighthouse-firewall

腾讯云 **Lighthouse 实例防火墙**的 Terraform 纳管示例，配套教程：
[11 · Terraform 管云上资源与 state](../../11-terraform-state-cloud-firewall.md)。

> ## ⛔ 当前状态：**未 apply，仅作审计与迁移基线**
>
> 2026-11-23 的实际放行是用 `tccli lighthouse CreateFirewallRules`（**追加语义**）完成的。
>
> 原因：`tencentcloud_lighthouse_firewall_rule`（provider v1.83.44）有两个硬伤：
>
> 1. **整表独占**：配置里没有的规则会被删除；
> 2. **不支持 IPv6**：schema 只有 `cidr_block`，Read 只读 `CidrBlock`，`Ipv6CidrBlock` 完全丢失。
>
> 线上原有 9 条规则里有 6 条 IPv6（`::/0`）。一旦 apply，SSH 和 IPv6 规则都会没，
> 所以本目录只保留配置、快照、import 流程和安全闸门，等 provider 支持 IPv6 后再纳管。

## 背景：Lighthouse 没有“安全组”

| 项 | 值 |
|---|---|
| 产品 | 轻量应用服务器 Lighthouse |
| 实例 ID | `lhins-xxxxxxxx`（不是 metadata 里的 `ins-xxxxxxxx`） |
| 防火墙 API | `lighthouse:DescribeFirewallRules` / `CreateFirewallRules` / ... |
| 初始规则 | 9 条，其中 6 条 IPv6 |
| 目标新增 | 12 条（DERP / RustDesk / frp） |

## 目录结构

```text
.
├── main.tf                     # provider + 规则合并 + 资源 + 3 个 precondition
├── variables.tf                # region / instance_id / allowed_cidr
├── terraform.tfvars.example
├── .terraform.lock.hcl         # 锁定 provider 1.83.44（应提交）
├── .gitignore                  # 忽略 state/plan/tfvars/真实快照，但保留 lock
├── cam-policy.json             # CAM 最小权限策略
├── scripts/
│   ├── dump-rules.sh           # 导出线上规则（含 IPv6）→ existing-rules.json
│   ├── apply-safe.sh           # dump -> init -> import -> plan -> guard
│   └── guard-plan.py           # 解析 plan JSON，拒绝 delete/replace/丢旧规则
└── evidence/
    ├── README.md               # 真实执行证据与说明
    ├── before-rules.json       # 变更前 9 条
    ├── after-rules.json        # 变更后 21 条
    └── append-rules.json       # 本次追加的 12 条（回滚用）
```

## 快速开始（仅限非生产实例）

```bash
# 1. CAM 子用户凭据（最小权限见 cam-policy.json）
export TENCENTCLOUD_SECRET_ID="AKID..."
export TENCENTCLOUD_SECRET_KEY="..."

# 2. 参数
cp terraform.tfvars.example terraform.tfvars
# 修改 instance_id / allowed_cidr

# 3. 导出线上规则（会生成 existing-rules.json）
./scripts/dump-rules.sh lhins-xxxxxxxx

# 4. 一键到 plan + 机器检查（不 apply）
./scripts/apply-safe.sh lhins-xxxxxxxx

# 5. 人工核对后再 apply
terraform apply tfplan
```

如果想先离线看“闸门如何拦截 IPv6”，可以这样做：

```bash
cp evidence/before-rules.json existing-rules.json
terraform init
terraform plan
# 预期：precondition 报“快照里存在 IPv6 规则……拒绝执行”
```

## 五道安全闸门

| # | 闸门 | 作用 |
|---|---|---|
| 1 | `dump-rules.sh` | 先导出线上全量规则，形成快照 |
| 2 | 配置合并 | `existing + relay_rules` 去重，配置必须覆盖全表 |
| 3 | `import` | 先让 state 与线上一致，避免 plan 误判 |
| 4 | `precondition` | 快照缺失 / 有 IPv6 / 没有 22 端口 → 拒绝 |
| 5 | `guard-plan.py` | plan 出现 delete/replace 或旧规则丢失 → 拒绝 |

`precondition` 只是“拒绝执行”，不能改变 provider 的删除行为；真正的保护来自
**不 apply + 快照 + 追加型 API**。

## 为什么不能只写“新增的 12 条”

```text
配置只声明 12 条
  → provider 认为整张表应只有 12 条
  → 原有 9 条（含 22 和 6 条 IPv6）被删除
  → SSH 断，IPv6 规则丢失
```

正确做法只有两种：

1. **全量纳管**：配置覆盖线上所有规则（包括 IPv6，前提是 provider 支持）；
2. **换追加型工具**：用 `CreateFirewallRules` 逐批追加，Terraform 暂不接管。

当前 provider 做不到第 1 种，所以选第 2 种。

## 等 provider 支持 IPv6 后怎么迁移

1. 升级 provider，确认 schema 有 IPv6 字段（例如 `ipv6_cidr_block`）；
2. `dump-rules.sh` 重新导出全量规则；
3. 把 IPv6 规则写进 `relay_rules`/本地配置，删除 `has_ipv6` 闸门；
4. `import` → `plan` 确认 **0 destroy**；
5. 在非生产实例验证后，再对生产执行；
6. 保留 22 端口的 break-glass 通道（控制台/VNC），不要把唯一入口交给 Terraform。

## 回滚

只删本次新增的 12 条，不动原有规则：

```bash
tccli lighthouse DeleteFirewallRules \
  --InstanceId lhins-xxxxxxxx \
  --FirewallRules "$(cat evidence/append-rules.json)" \
  --region ap-beijing
```

如果已经 apply 过 Terraform（不推荐），优先用快照恢复，而不是 `terraform destroy`。

## 常见问题

- **`InvalidInstanceId.NotFound`**：用了 `ins-` 而不是 `lhins-`。
- **plan 里出现大量 destroy**：说明 `existing-rules.json` 不完整或过期，重新 dump，不要 apply。
- **precondition 报 IPv6**：不是脚本坏了，是闸门在正确工作。
- **控制台手改后被 plan 还原**：整表独占资源的预期行为；防火墙应统一由一个工具管理。
- **`LimitExceeded`**：Lighthouse 每实例规则有上限，合并后规则数需在限制内。

## 相关

- 教程：[11 · Terraform 管云上资源与 state](../../11-terraform-state-cloud-firewall.md)
- 面试速查：[15 · 07 IaC/Terraform](../../../15-interview-cheatsheet/07-iac-gitops.md)
- 真实证据：[evidence/README.md](evidence/README.md)
