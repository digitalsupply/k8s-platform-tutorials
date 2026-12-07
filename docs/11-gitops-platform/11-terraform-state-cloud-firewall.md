# 11 · Terraform 管云上资源与 state：从「放行一个端口」说起

> 面试原题：**你用 Terraform 管过云上资源吗？state 怎么管？**
>
> 这一章先给一套能直接说 30 秒、也能展开 10 分钟的答案；后半部分是真实案例：
> 用 Terraform 给腾讯云 **Lighthouse 实例防火墙**放行 12 条端口规则。
> 结果是 **配置写完了、import 流程设计了、但最终没有 apply**——原因不是“Terraform 不会用”，
> 而是这个 provider 的资源模型和线上规则不匹配。这个“没 apply”的案例，恰好把
> state、import、plan 审查、资源语义和工具边界全部串起来了。

相关章节：

- 一句话版本：[15 面试速查 · 07 IaC/Terraform](../15-interview-cheatsheet/07-iac-gitops.md)
- Ansible/Terraform/GitOps 的能力边界：[10-iac-evolution.md](10-iac-evolution.md)
- Proxmox VM 的 Terraform 建机：[12 PVE · 01-terraform-proxmox.md](../12-proxmox-pve/iac/01-terraform-proxmox.md)
- 本章代码：[assets/terraform-lighthouse-firewall/](assets/terraform-lighthouse-firewall/README.md)

---

## 0. 先给结论：面试怎么答

### 0.1 30 秒版（可直接背）

> 管过。Terraform 管的是**资源生命周期**，state 是 HCL 配置和真实资源之间的映射，
> 同时也是依赖图和敏感数据的载体。生产上我不会把 state 放本地或 Git，而是
> **远端 backend + 状态锁 + 加密 + 版本控制**；变更走 `plan -out` 产物审批，
> 存量资源用 `import` 纳管，漂移用定时 `plan` 发现。
> 在腾讯云上可以用 **COS backend**（原生支持锁）或 S3 + 原生锁文件；
> 在 Kubernetes 侧则把集群内资源交给 ArgoCD，Terraform 只守 IaaS/PaaS 边界。

### 0.2 2 分钟版（按这条线展开）

```text
资源建模：哪些资源该由 Terraform 管，哪些不该
  → state 后端：远端、锁、加密、版本、权限
  → 变更流程：PR → plan 产物 → 人工看 destroy → apply 同一份产物
  → 存量纳管：dump → import → plan 对齐 → 再纳入日常
  → 漂移与应急：定时 plan、锁卡住、state 丢失、误删
  → 工具边界：Terraform / Ansible / ArgoCD / 云 API 各自负责什么
```

### 0.3 这个案例的“钩子”

如果面试官继续追问“有没有踩过坑”，就讲 Lighthouse：

> 给云主机放行端口时，我发现 `tencentcloud_lighthouse_firewall_rule` 是**整表独占**资源，
> 而且当时的 provider 读不到 IPv6 规则。配置里只写新增的 12 条，plan 会删掉原有 9 条
> （含 SSH 和 6 条 IPv6），apply 会直接把 SSH 锁死。
> 所以我没有硬上 Terraform，而是先用 API 导出规则快照、设计 import 流程和安全闸门，
> 最后用**追加语义**的云 API 完成变更，Terraform 目录保留为迁移基线。
> 结论是：**state 不只是“记录”，它决定了 Terraform 认为哪些资源应该存在；
> provider 读不到的东西，在 state 里就是不存在，下一次 apply 就可能被删掉。**

---

## 1. 我在哪些场景真的用过

| 场景 | 资源 | 做法 | 结果 |
|---|---|---|---|
| Proxmox VE 批量建机 | VM、磁盘、cloud-init | Terraform + `bpg/proxmox`，单模块 | `state list` 3 台 VM；plan 发现 3 台 `started` 漂移，只留证据未 apply |
| 腾讯云 Lighthouse 放行端口 | 实例防火墙规则 | Terraform 写配置 + import 设计 + 安全闸门 | **未 apply**，改用追加型 API；规则 9 → 21，IPv6 全保留 |
| K8s 平台组件 | 集群内工作负载 | 不塞进 Terraform，交给 ArgoCD | app-of-apps，Git 单一事实源 |
| 云上入口/网络 | 安全组、防火墙、DNS、LB | Terraform 管生命周期，Ansible 管主机内配置 | 边界清晰，避免“一套工具管所有” |

这里要主动说明一个面试官很在意的点：

> **“管过”不等于“什么都敢 apply”。**
> 真正的生产经验是知道**什么时候不该 apply**，以及怎么在不 apply 的情况下仍然把变更做安全。

---

## 2. state 到底是什么

### 2.1 三段式：配置、state、真实资源

```text
HCL 配置（期望状态）
        │
        │  refresh：调云 API 读真实资源
        ▼
   state（上次已知状态） ──对比──▶ plan（差异）
        ▲                              │
        │                              │ apply
        └──────── 真实资源 ◀───────────┘
```

- **配置**：人写的“我想要什么”；
- **state**：Terraform 上次看到的“世界上有什么”，以及资源 ID、属性、依赖；
- **真实资源**：云上此刻实际是什么；
- **refresh**：把真实资源读回来，更新 state 的内存副本；
- **plan**：配置 vs 刷新后的 state，算出要 create/update/delete/replace 什么。

一句话：**state 是 Terraform 的“账本”，不是云上的备份，也不是 Git 的替代品。**

### 2.2 state 文件里有什么

一个简化后的结构（字段名以实际版本为准）：

```json
{
  "version": 4,
  "terraform_version": "1.17.2",
  "serial": 42,
  "lineage": "0f3c...",
  "outputs": {},
  "resources": [
    {
      "mode": "managed",
      "type": "tencentcloud_lighthouse_firewall_rule",
      "name": "relay",
      "provider": "provider[\"registry.terraform.io/tencentcloudstack/tencentcloud\"]",
      "instances": [
        {
          "attributes": {
            "id": "lhins-xxxxxxxx",
            "instance_id": "lhins-xxxxxxxx",
            "firewall_rules": [
              { "protocol": "TCP", "port": "22", "cidr_block": "0.0.0.0/0" }
            ]
          },
          "dependencies": []
        }
      ]
    }
  ]
}
```

几个关键字段：

| 字段 | 作用 | 面试可展开 |
|---|---|---|
| `serial` | state 每次写入递增 | 并发/回滚时用来判断新旧 |
| `lineage` | 这份 state 的“血缘” | `state push` 会校验，防止把别的环境 state 推进来 |
| `resources[].instances[].attributes` | 资源真实属性 | **可能含密码、私钥、token** |
| `dependencies` | 资源间依赖 | 决定创建/销毁顺序 |
| `outputs` | 输出值 | 也可能含敏感值 |

### 2.3 state 的四个作用

1. **映射**：HCL 里的 `resource "x" "y"` ↔ 云上的某个真实 ID；
2. **依赖图**：知道先建 VPC 还是先建子网，销毁时反过来；
3. **差异基线**：plan 要拿它和真实资源比；
4. **性能与一致性**：不必每次把所有资源重新枚举一遍。

### 2.4 state 是敏感文件

很多人以为 `sensitive = true` 就安全了。不是：

- `sensitive = true` 只影响 **CLI 输出**，不改变 state 里存的是明文；
- 数据库密码、TLS 私钥、云厂商 secret、连接串都可能出现在 state；
- 所以 state 的访问权限要按**密钥**级别管理：
  - bucket 私有 + 服务端加密 + 对象版本；
  - 读 state 的权限 ≈ 读生产密钥的权限；
  - CI 的 plan 和 apply 用不同角色，plan 只读。

### 2.5 为什么不把 state 提交到 Git

| 问题 | 说明 |
|---|---|
| 泄密 | state 可能含明文凭据，Git 历史很难真正删除 |
| 冲突 | 两人同时改，Git 合并出来的 JSON 不是合法 state |
| 无锁 | Git 没有“apply 期间独占”的语义 |
| 体积 | 大 state 每次变更都产生巨大 diff |
| 回滚错觉 | `git checkout state` 不会回滚云资源，只会让账本和现实错位 |

> **纠偏**：不是“state 绝对不能进 Git”，而是“生产 state 不应该作为普通代码文件进 Git”。
> 临时实验、一次性 demo 可以本地 state，但一旦多人/生产，就必须上远端后端。

---

## 3. 生产怎么管 state

### 3.1 四条硬要求

```text
远端（共享、持久、可审计）
  + 锁（同一时刻只有一个 apply）
  + 加密（静态加密 + 传输 TLS）
  + 版本（对象版本/历史，误删可恢复）
```

### 3.2 backend 选型

| 后端 | 锁 | 适用 | 备注 |
|---|---|---|---|
| **S3** | 原生锁文件（Terraform ≥ 1.10，`use_lockfile = true`）或 DynamoDB（旧方案） | AWS | 开 bucket versioning + SSE |
| **COS** | 原生支持 | 腾讯云 | 开对象版本；本章案例所在云 |
| **GCS** | 原生 | GCP | 开 object versioning |
| **azurerm** | Blob lease | Azure | |
| **GitLab HTTP** | 支持 | 自建 GitLab | 和代码同平台，权限模型简单 |
| **HCP Terraform / Terraform Enterprise** | 原生 | 不想自建 | 附带 run、策略、审批 |
| **Kubernetes** | Lease/ConfigMap | 已有 K8s、小团队 | 注意 Secret 权限 |
| **pg** | advisory lock | 已有 Postgres | |
| **local** | 无 | 单人实验 | **不能用于生产** |

腾讯云 COS 的最小示例：

```hcl
terraform {
  backend "cos" {
    region  = "ap-beijing"
    bucket  = "tf-state-1250000000"
    prefix  = "prod/network"
    encrypt = true
    # 凭据用环境变量，不写进代码：
    # TENCENTCLOUD_SECRET_ID / TENCENTCLOUD_SECRET_KEY
  }
}
```

AWS S3 的新写法（Terraform ≥ 1.10）：

```hcl
terraform {
  backend "s3" {
    bucket       = "tf-state-prod"
    key          = "prod/network/terraform.tfstate"
    region       = "cn-north-1"
    encrypt      = true
    use_lockfile = true   # 原生锁文件；DynamoDB 是旧方案
  }
}
```

> **注意**：backend 块里不能引用变量。环境差异用 `-backend-config=prod.hcl` 或
> `terraform init -backend-config=...` 注入，不要把生产 bucket 写死在所有环境共用的文件里。

### 3.3 锁到底锁什么

apply 开始时，Terraform 会在 backend 写入一条锁记录：

```text
Error: Error acquiring the state lock

Lock Info:
  ID:        a1b2c3d4-...
  Path:      prod/network/terraform.tfstate
  Operation: OperationTypeApply
  Who:       ci-runner@build-07
  Created:   2026-11-23 10:12:31.000000 +0000 UTC
```

正确处理：

1. 先确认那个 apply 是不是还在跑（CI 页面、进程、云上资源变更记录）；
2. 确认已经死了，再 `terraform force-unlock <LOCK_ID>`；
3. 不要因为“等不及”就 force-unlock，两个 apply 并发会写坏 state；
4. 临时等待可以用 `-lock-timeout=5m`，不要绕过锁。

### 3.4 state 怎么拆：按爆炸半径，不按资源类型

一个 state 管所有资源，听起来省事，实际是**把全公司的爆炸半径绑在一起**：
改一个 DNS 记录，plan 要刷新几百个资源；state 损坏，所有资源一起失控。

推荐按**生命周期和爆炸半径**拆：

```text
envs/
├── prod/
│   ├── network/      # VPC、子网、路由、防火墙：变更少、影响大
│   ├── compute/      # VM、节点池：变更频繁
│   └── data/         # 数据库、对象存储：最危险，单独 state + 保护
└── staging/
    ├── network/
    └── compute/
```

| 方案 | 优点 | 缺点 | 适用 |
|---|---|---|---|
| 单 state 全量 | 简单、依赖直观 | 爆炸半径大、plan 慢、锁竞争 | 极小环境 |
| 按环境拆 | 环境隔离 | 跨环境复制 | 大多数团队 |
| 按层/生命周期拆 | 爆炸半径小、权限可分级 | 跨栈引用要用 `remote_state`/data source | 生产推荐 |
| workspace | 同一份代码多套 state | 容易误切、差异难审查 | 临时/测试，谨慎用于生产 |

> **面试点**：workspace 不是“多环境银弹”。生产更推荐**目录 + 独立 backend key**，
> 因为环境差异在代码评审里看得见，而不是藏在 `terraform workspace select` 里。

### 3.5 目录布局与权限

```text
terraform/
├── modules/
│   ├── network/
│   └── vm/
├── envs/
│   └── prod/
│       ├── network/
│       │   ├── main.tf
│       │   ├── backend.hcl
│       │   └── terraform.tfvars
│       └── compute/
└── policies/            # OPA/Conftest、plan 检查脚本
```

权限分层：

- **plan 角色**：只读云资源 + 读 state；
- **apply 角色**：写云资源 + 写 state；
- **state bucket**：独立权限，禁止普通开发者直接 `state push`；
- CI 用 OIDC/实例角色拿短期凭据，不落长期 AK；
- 生产资源加 `prevent_destroy` / 云厂商的删除保护，双保险。

### 3.6 `.terraform.lock.hcl` 要提交，`.terraform/` 不要提交

| 文件 | 是否提交 | 原因 |
|---|---|---|
| `.terraform.lock.hcl` | **提交** | 锁定 provider 版本和校验和，保证 CI 与本地一致 |
| `.terraform/` | 不提交 | 插件缓存，体积大、平台相关 |
| `*.tfstate*` | 不提交 | 含敏感数据，且应放远端 |
| `*.tfplan` / `tfplan.json` | 不提交 | 可能含敏感值，且是一次性产物 |
| `terraform.tfvars` | 通常不提交 | 可能含环境差异/敏感值；提交 `.example` |
| `crash.log` | 不提交 | 可能含敏感信息 |

多平台 CI 要显式锁校验和：

```bash
terraform providers lock \
  -platform=linux_amd64 \
  -platform=darwin_arm64
```

> 本章配套代码早期版本把 `.terraform.lock.hcl` 也写进了 `.gitignore`，
> 这是常见错误；仓库里的示例已经纠正为**提交 lock 文件**。

---

## 4. 团队变更流程：plan 才是审批对象

### 4.1 标准流水线

```text
PR
 ├─ terraform fmt -check
 ├─ terraform validate
 ├─ tflint / checkov / conftest
 ├─ terraform plan -out=tfplan        # 只读凭据
 ├─ terraform show -json tfplan       # 机器检查 destroy/replace
 └─ 人工 review：新增/修改/删除/替换
        │
        ▼
合并 + 手动触发 apply
 ├─ 下载同一份 tfplan（同一 commit）
 ├─ 校验 plan 未被篡改/未过期
 └─ terraform apply tfplan
```

关键点：

- **apply 的必须是 review 过的那份 plan**，不是重新 plan 一次；
- plan 文件可能含敏感值，artifact 要加密、限权、短期保留；
- 生产 apply 要有人工审批，不要让“合并即 apply”；
- apply 后做外部验证（端口、HTTP、DNS），不要只看 `Apply complete`。

### 4.2 读 plan 的五个危险信号

```text
Plan: 1 to add, 0 to change, 9 to destroy.
```

看到这些要停下来：

| 信号 | 含义 | 动作 |
|---|---|---|
| `destroy` 数量 > 预期 | 配置漏了资源，或资源是整表独占 | 停，先补快照/import |
| `must be replaced` / `-/+` | 不可变字段变了，会先删后建 | 确认数据/IP/磁盘会不会丢 |
| `forces replacement` | 同上，常见于名称、可用区、磁盘类型 | 评估停机与回滚 |
| `(known after apply)` 出现在关键字段 | 依赖尚未确定 | 分阶段 apply 或补依赖 |
| `for_each` 的 key 被改名 | 旧 key 会 destroy，新 key 会 create | 用 `moved` 块迁移地址 |

### 4.3 漂移检测

```bash
# 有差异时退出码 2，适合 CI 告警
terraform plan -detailed-exitcode

# 只刷新 state，不改资源；用于“先看真实状态”
terraform plan -refresh-only
terraform apply -refresh-only
```

生产建议：

- 定时（每天/每周）跑只读 plan，有 diff 就告警；
- 控制台手改后，要么用代码覆盖回去，要么把改动纳入代码；
- **不要**用 `-refresh=false` 假装没有漂移——它只比较 state，根本不看真实资源。

> **本环境实证**：Proxmox 3 台 VM 在 state 里是 `started=true`，真实是 stopped。
> `plan -refresh=false` 显示 No changes；带 refresh 的 plan 显示 3 台要启动。
> 见 [10-iac-evolution.md](10-iac-evolution.md) §2.3。

### 4.4 一个容易被忽略的点：provider 读不到 = state 里没有

Terraform 的“真实状态”不是云 API 的全部，而是**provider 的 Read 实现能读出来的部分**。

如果 provider 的 schema 里没有某个字段（比如 IPv6 网段），那么：

1. refresh 读不到它；
2. state 里不会记录它；
3. plan 认为它“不存在”；
4. 对于整表独占资源，apply 就会把它删掉。

这不是 state 的 bug，是 **state 的边界**。本章案例就是活例子。

---

## 5. state 运维手册：命令、场景、风险

### 5.1 常用命令

| 命令 | 作用 | 风险/注意 |
|---|---|---|
| `terraform state list` | 列出 state 中的资源地址 | 只读 |
| `terraform state show <addr>` | 看单个资源属性 | 可能输出敏感值 |
| `terraform state mv <old> <new>` | 改资源地址（重构） | 先备份；配合 `moved` 更可审查 |
| `terraform state rm <addr>` | 从 state 移除，**不删真实资源** | 之后 Terraform 不再管理它 |
| `terraform import <addr> <id>` | 把存量资源纳入 state | 只写 state，不生成 HCL |
| `terraform plan -generate-config-out=gen.tf` | 配合 `import` 块生成配置草稿 | 生成后必须人工清理 |
| `terraform state pull > backup.tfstate` | 导出远端 state | 含敏感值，注意保管 |
| `terraform state push <file>` | 推回 state | 校验 lineage/serial，危险操作 |
| `terraform force-unlock <id>` | 解卡锁 | 确认没有并发 apply |
| `terraform apply -replace=<addr>` | 强制重建单个资源 | 旧写法 `taint` 已不推荐 |
| `terraform plan -refresh-only` | 只同步真实状态 | 不产生资源变更 |

### 5.2 纳管存量资源：dump → import → plan → 对齐

以本章防火墙为例：

```bash
# 1. 先导出线上真实规则，形成快照
./scripts/dump-rules.sh lhins-xxxxxxxx > /dev/null
# 生成 existing-rules.json

# 2. 写 HCL，把快照里的规则也纳入配置
# 3. init + import（把线上资源地址写进 state）
terraform init
terraform import tencentcloud_lighthouse_firewall_rule.relay lhins-xxxxxxxx

# 4. plan 必须只显示“新增”，不能有 destroy
terraform plan -out=tfplan
terraform show tfplan
```

注意：

- 经典 `terraform import` **只写 state，不生成 HCL**；配置要自己补；
- Terraform 1.5+ 的 `import` 块更适合代码化：
  ```hcl
  import {
    to = tencentcloud_lighthouse_firewall_rule.relay
    id = "lhins-xxxxxxxx"
  }
  ```
  再配合 `terraform plan -generate-config-out=generated.tf` 生成草稿；
- import 前**先备份 state**，import 后立刻 plan 对齐；
- 如果 import 后 plan 显示大量 destroy，说明配置没覆盖全，不要 apply。

### 5.3 重构资源地址：用 `moved`，不要手改 state

```hcl
moved {
  from = tencentcloud_lighthouse_firewall_rule.old
  to   = tencentcloud_lighthouse_firewall_rule.relay
}
```

`moved` 会写进代码、可 review、可回滚；`state mv` 是一次性命令，容易漏。
模块地址变化、`for_each` key 改名，都优先用 `moved`。

### 5.4 不再管理但不想删除：`removed` 块

Terraform 1.7+：

```hcl
removed {
  from = tencentcloud_lighthouse_firewall_rule.relay

  lifecycle {
    destroy = false   # 只从 state 移除，不删真实资源
  }
}
```

这比直接 `state rm` 更可审查，也更适合“迁移到别的工具/手工管理”的场景。

### 5.5 state 丢了/坏了怎么恢复

按优先级：

1. **backend 对象版本**：COS/S3/GCS 开 versioning，直接恢复上一个版本；
2. **`terraform state pull` 的备份**：变更前导出的快照；
3. **重新 import**：按资源 ID 一个个纳管；资源多时用脚本枚举云 API；
4. **云资源标签反查**：给 Terraform 创建的资源打 `managed-by=terraform`、`stack=...` 标签，
   丢失后能反查归属；
5. **最后才手改 JSON**：先备份、保持 `serial` 递增、改完 `state push` 并立刻 plan 验证。

> **不要把“重新 apply”当恢复手段**：没有 state 的 apply 会尝试新建同名资源，
> 轻则冲突，重则产生重复资源和额外费用。

### 5.6 锁卡住

```bash
# 1. 看锁信息
terraform plan   # 报错里带 Lock ID / Who / Created

# 2. 确认没有并发 apply
#    CI 页面、runner 进程、云资源变更记录

# 3. 确认后解卡
terraform force-unlock <LOCK_ID>
```

### 5.7 state 泄露了敏感值

1. **先轮换凭据**，不要先忙着删历史；
2. 收紧 backend bucket 权限，查访问日志；
3. 评估是否需要 `terraform state replace-provider`/重建资源来清除旧值；
4. 把敏感值移到 Vault/云 Secrets，用 data source 引用，避免再进 state。

---

## 6. 真实案例：给 Lighthouse 放行 12 条端口规则

> 本节实例 ID、公网 IP 已替换为文档保留值；原始记录留在内网资产。
> 端口和规则数量来自 2026-11-23 的实际执行。

### 6.1 背景：Lighthouse 没有“安全组”

目标机器是腾讯云 **轻量应用服务器 Lighthouse**，不是普通 CVM：

| 项 | 值 |
|---|---|
| 类型 | Lighthouse（轻量应用服务器） |
| 实例 ID | `lhins-xxxxxxxx`（**不是** metadata 里的 `ins-xxxxxxxx`） |
| 地域 | `ap-beijing` |
| 公网 IP | `198.51.100.10`（文档保留地址） |
| 初始规则 | 9 条，其中 6 条是 IPv6 `::/0`（22/80/443/3389/ICMPv6） |
| 目标 | 新增 12 条：DERP、RustDesk、frp |

要放行的端口：

| 协议 | 端口 | 用途 |
|---|---|---|
| TCP | 8443 | DERP over HTTPS |
| UDP | 3478 | DERP STUN |
| TCP | 8080 | derper HTTP |
| TCP | 21115 | RustDesk NAT 测试 |
| TCP/UDP | 21116 | RustDesk ID 注册/心跳 |
| TCP | 21117 | RustDesk 中继 |
| TCP | 21118 / 21119 | RustDesk WebSocket |
| TCP | 7000 | frp 控制端口 |
| TCP | 8089 / 8449 | frp vhost 代理 |

### 6.2 第一版写法：只写“我要新增的规则”

最直觉的写法：

```hcl
resource "tencentcloud_lighthouse_firewall_rule" "relay" {
  instance_id = "lhins-xxxxxxxx"

  dynamic "firewall_rules" {
    for_each = local.relay_rules   # 只有 12 条新增规则
    content {
      protocol = firewall_rules.value.protocol
      port     = firewall_rules.value.port
      cidr_block = "0.0.0.0/0"
      action   = "ACCEPT"
    }
  }
}
```

如果直接 apply，语义上会发生：

```text
配置只声明 12 条新增规则
→ provider 把“整张规则表”替换成这 12 条
→ 原有 9 条（含 22 和 6 条 IPv6）被删除
→ SSH 立刻断，IPv6 规则全部丢失
```

> 上面的 plan 数字是**按资源语义推导的示意**，不是实际执行输出。
> 实际流程在 plan 前就因为缺凭证暂停，随后读 provider 源码确认了风险。

### 6.3 两个硬伤

#### 硬伤 1：整表独占（authoritative）

`tencentcloud_lighthouse_firewall_rule` 不是“一条规则一个资源”，而是
**一个实例的整张防火墙规则表**。它的 Update 语义是“用配置里的集合替换线上集合”。

这和“逐条追加”的资源（例如某些安全组规则）完全不同：

| 资源模型 | 配置里没写的规则 | 适合 |
|---|---|---|
| **authoritative / 整表独占** | apply 时会被删除 | 全量纳管、规则稳定 |
| **additive / 逐条追加** | 不受影响 | 增量放行、与手工/其他工具共存 |

> **面试点**：看到“整表独占”四个字，第一反应必须是
> **先 import + 导出快照，再 plan 看 destroy**，绝不能拿生产直接试。

#### 硬伤 2：provider 读不到 IPv6

本次使用的 `tencentcloudstack/tencentcloud` v1.83.44，源码里：

- schema 只有 `cidr_block`，没有 IPv6 字段；
- Read 只读 `CidrBlock`，`Ipv6CidrBlock` 被丢掉；
- 线上 6 条 IPv6 规则在 state 里等于“不存在”。

于是形成一个闭环：

```text
线上有 IPv6 规则
  → provider Read 读不到
  → state 里没有
  → plan 认为“配置里也没有，那就删掉”
  → apply 删除 6 条 IPv6 规则
```

这再次说明：**state 的完整性取决于 provider 的 Read 实现，不是云 API 的全部。**

### 6.4 安全纳管设计：即使不 apply 也要有的五道闸门

配套代码在 [assets/terraform-lighthouse-firewall/](assets/terraform-lighthouse-firewall/README.md)。

```text
① dump：调 DescribeFirewallRules 导出线上规则 → existing-rules.json
② merge：把“现有规则 + 新增规则”合并去重，配置必须覆盖全表
③ import：先把线上整表纳入 state，再 plan
④ precondition：快照缺失 / 没有 22 端口 / 存在 IPv6 → 直接拒绝
⑤ plan guard：解析 plan JSON，出现 delete/replace 或旧规则丢失 → 拒绝 apply
```

`main.tf` 里的关键闸门（简化）：

```hcl
locals {
  existing_rules = try(jsondecode(file("${path.module}/existing-rules.json")), null)

  # provider 读不到 IPv6；只要线上还有 IPv6，就拒绝 apply
  has_ipv6 = anytrue([
    for r in coalesce(local.existing_rules, []) : can(regex(":", r.cidr_block))
  ])

  # 只把 IPv4 规则纳入配置，避免 provider 直接报错
  existing_ipv4 = [
    for r in coalesce(local.existing_rules, []) : r
    if !can(regex(":", r.cidr_block))
  ]
}

resource "tencentcloud_lighthouse_firewall_rule" "relay" {
  # ...

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = local.existing_rules != null && length(local.existing_rules) > 0
      error_message = "缺少 existing-rules.json，先运行 dump-rules.sh，否则 apply 会清空原有规则。"
    }

    precondition {
      condition     = !local.has_ipv6
      error_message = "线上存在 IPv6 规则，当前 provider 读不到 Ipv6CidrBlock；apply 会删除它们，拒绝执行。"
    }

    precondition {
      condition = anytrue([
        for r in coalesce(local.existing_rules, []) :
        r.port == "ALL" || r.port == "22" || contains(split(",", r.port), "22")
      ])
      error_message = "快照里没有 22 端口（或 ALL），拒绝 apply 以免锁死 SSH。"
    }
  }
}
```

> **注意**：`precondition` 能在 plan/apply 前拦住错误，但它**不能改变 provider 的行为**。
> 如果 provider 本身会删 IPv6，闸门的作用是“拒绝执行”，不是“帮你保留”。

### 6.5 最终为什么没有 apply

三个原因，按权重排序：

1. **爆炸半径不可接受**：SSH 锁死 + 6 条 IPv6 规则丢失，恢复要靠控制台/VNC；
2. **provider 能力不匹配**：为一个 12 条规则的变更去 patch provider，不划算；
3. **有更合适的工具**：Lighthouse 的 `CreateFirewallRules` 是**追加语义**，天然适合增量放行。

实际执行：

```bash
tccli lighthouse CreateFirewallRules \
  --InstanceId lhins-xxxxxxxx \
  --FirewallRules "$(cat new-rules.json)" \
  --region ap-beijing
```

结果：

```text
规则总数：9 → 21
原有 9 条（含 6 条 IPv6 ::/0）完整保留
新增 12 条全部生效
```

外部验证（跨公网，不只看本机 `ss`）：

```bash
nc -zv 198.51.100.10 8443
nc -zv 198.51.100.10 7000
curl -k https://198.51.100.10:8443/derp/latency-check   # 期望 HTTP 200
```

Terraform 目录保留为**迁移基线**：

- 明确标注“未 apply，仅审计参考”；
- 等 provider 支持 IPv6、或改成逐条资源后，再走 `dump → import → plan → apply`；
- 回滚只需删除新增的 12 条，不动原有规则。

### 6.6 这个案例在面试里怎么讲（STAR）

| 环节 | 说法 |
|---|---|
| Situation | 轻量服务器要放行 DERP/RustDesk/frp 共 12 条规则，线上已有 9 条（含 6 条 IPv6） |
| Task | 用 Terraform 做可重复、可审计的变更，且不能锁死 SSH |
| Action | 写 HCL → dump 规则 → 设计 import/合并/闸门 → 读 provider 源码发现整表独占 + 不支持 IPv6 → 改用追加型 API |
| Result | 9 → 21 条，IPv6 全保留，外部验证通过；Terraform 配置留作迁移基线 |

如果面试官问“那你到底会不会 Terraform”，补一句：

> 会，而且知道它的边界。这个案例里，**正确地不用**比“硬 apply 然后救火”更体现生产判断。

### 6.7 如果必须用 Terraform 纳管，正确姿势

1. 升级 provider，确认 schema 是否支持 IPv6（`ipv6_cidr_block` 之类）；
2. 优先找“逐条规则”的资源；如果只有整表资源，配置必须覆盖全表；
3. 先 `dump` 全量规则，生成 `existing-rules.json`；
4. `import` 整表，`plan` 确认 **0 destroy**；
5. 给 22 端口留 break-glass：控制台/VNC/云助手，别把唯一入口交给 Terraform；
6. 先在非生产实例验证，再上生产；
7. 保留快照和回滚脚本，apply 前后都能撤。

---

## 7. 云上放行端口的通用检查清单

### 7.1 变更前

- [ ] 确认产品类型：CVM 安全组 / Lighthouse 实例防火墙 / 云防火墙 / 主机防火墙（ufw/firewalld）
- [ ] 确认资源模型：逐条追加，还是整表独占
- [ ] `dump` 当前全量规则，保存快照（含 IPv4/IPv6）
- [ ] 确认管理入口（SSH/RDP）在快照里，且有 break-glass 通道
- [ ] 确认 provider 版本和 schema 能表达现有规则
- [ ] 在非生产实例跑通 import + plan

### 7.2 变更中

- [ ] `plan` 只显示新增，`destroy = 0`
- [ ] 没有 `must be replaced` / `forces replacement`
- [ ] `apply` 的是 review 过的那份 plan
- [ ] 变更窗口内有人盯着 SSH/业务探针

### 7.3 变更后

- [ ] 云 API 复核规则数量与内容
- [ ] 从**外部网络**验证端口（`nc`/`curl`），不只看本机监听
- [ ] 检查 IPv6 规则是否还在
- [ ] 记录回滚命令和快照位置
- [ ] 把本次变更纳入代码/文档，避免“控制台手改—代码覆盖”循环

---

## 8. 面试追问 20 题

### 8.1 state 基础

**Q1：state 能不能放 Git？**
不能作为生产方案。state 含敏感值、会冲突、没有锁；应放远端 backend。临时单机实验可以本地 state，但要进 `.gitignore`。

**Q2：两个人同时 apply 会怎样？**
如果 backend 支持锁，后一个会拿不到锁并报错；如果不支持锁（local），可能互相覆盖 state，导致资源重复或丢失。生产必须用支持锁的 backend，并让 apply 走单通道（CI）。

**Q3：state 丢了怎么办？**
优先从 backend 对象版本/备份恢复；其次按资源 ID 重新 `import`；最后才手改 JSON。不要直接重新 apply，否则会尝试新建重复资源。

**Q4：`state rm` 和 `destroy` 的区别？**
`state rm` 只从账本移除，真实资源不动，Terraform 以后不再管理；`destroy` 会真的删云资源。

**Q5：`import` 会生成 HCL 吗？**
经典 CLI `import` 只写 state；Terraform 1.5+ 的 `import` 块配合 `plan -generate-config-out` 可以生成草稿，但仍需人工清理。

**Q6：state 里有密码怎么办？**
state 本身就是敏感文件：backend 加密 + 最小权限 + 访问审计；密码/密钥尽量放 Vault/云 Secrets，用 data source 引用；泄露后先轮换凭据。

**Q7：`.terraform.lock.hcl` 要不要提交？**
要。它锁定 provider 版本和校验和；`.terraform/` 不提交。多平台 CI 用 `terraform providers lock -platform=...` 补校验和。

**Q8：provider 升级要注意什么？**
先看 changelog 和 schema diff；在非生产跑 `plan`；锁文件变更要 review；大版本升级可能改资源语义（本章的整表独占就是典型）。

### 8.2 变更与漂移

**Q9：plan 里出现 destroy 怎么办？**
先停下来判断：是配置漏了、资源被替换、还是资源本身是整表独占。补快照/import/配置，确认 destroy 是预期的再 apply。

**Q10：怎么发现 drift？**
定时 `terraform plan -detailed-exitcode`（有差异退出码 2）并告警；`-refresh-only` 只同步状态；不要用 `-refresh=false` 假装没漂移。

**Q11：控制台手改了资源，Terraform 会怎样？**
下次 plan 会显示差异；apply 会用代码覆盖回去。要么接受代码为准，要么把手工变更纳入代码。不要长期让两边各改各的。

**Q12：怎么防止误删生产？**
`prevent_destroy`、云厂商删除保护、plan 机器检查（拒绝 delete/replace）、独立 apply 权限、人工审批、备份/快照。多层防御，不能只靠一个。

**Q13：`-refresh=false` 有什么用？**
只看 state、不调云 API，适合离线/限流场景；但它检测不到真实漂移，不能用于日常 drift 检查。

**Q14：plan 文件能直接给别人吗？**
谨慎。plan 文件可能含敏感值；artifact 要加密、限权、短期保留。给别人 review 时优先给 `terraform show` 的脱敏输出或 CI 评论。

### 8.3 架构与边界

**Q15：Terraform 和 Ansible 怎么分工？**
Terraform 管“资源生命周期”（创建/销毁/依赖），Ansible 管“已有主机的配置”（幂等安装/配置）。Terraform 建机 + cloud-init 首启 + Ansible 基线，是常见组合。

**Q16：K8s 资源用 Terraform 还是 ArgoCD？**
集群内工作负载优先 ArgoCD/GitOps；Terraform 管集群外/基础设施（VPC、LB、DNS、节点池、防火墙）。两者都管 K8s 会造成双写和漂移。

**Q17：Terraform 和 Pulumi/Crossplane 的区别？**
Terraform 是 HCL + provider 模型，生态最大；Pulumi 用通用语言；Crossplane 把云资源变成 K8s CRD，适合平台化但运维复杂度更高。选型看团队和边界，不是越新越好。

**Q18：多环境用 workspace 还是目录？**
生产推荐目录 + 独立 backend key：差异可 review、爆炸半径小。workspace 适合临时/测试，容易误切。

**Q19：CI 里怎么安全拿云凭据？**
OIDC/实例角色换短期凭据，不落长期 AK；plan 只读、apply 写；state bucket 独立权限；敏感输出用 `sensitive` + 受控日志。

**Q20：为什么这个防火墙案例最后不用 Terraform？**
因为资源模型不匹配：整表独占 + provider 读不到 IPv6，apply 会删 SSH 和 6 条 IPv6。与其硬上，不如用追加型 API 完成变更，Terraform 留作迁移基线。**工具是手段，不是信仰。**

---

## 9. 最小复现

> 需要腾讯云 CAM 凭据和一台 Lighthouse 实例；**不要拿生产直接试**。
> 代码在 [assets/terraform-lighthouse-firewall/](assets/terraform-lighthouse-firewall/README.md)。

```bash
cd docs/11-gitops-platform/assets/terraform-lighthouse-firewall

# 1. 配置凭据（CAM 子用户，最小权限见 cam-policy.json）
export TENCENTCLOUD_SECRET_ID="AKID..."
export TENCENTCLOUD_SECRET_KEY="..."

# 2. 复制参数
cp terraform.tfvars.example terraform.tfvars
# 修改 instance_id / region / allowed_cidr

# 3. 导出线上规则
./scripts/dump-rules.sh lhins-xxxxxxxx

# 4. init + import + plan
terraform init
terraform import tencentcloud_lighthouse_firewall_rule.relay lhins-xxxxxxxx
terraform plan -out=tfplan
terraform show tfplan

# 5. 机器检查：有 delete/replace 就拒绝
terraform show -json tfplan > tfplan.json
python3 scripts/guard-plan.py tfplan.json

# 6. 只有 guard 通过，才 apply
terraform apply tfplan
```

预期结果（当前 provider + 线上有 IPv6 时）：

```text
Error: Resource precondition failed
线上存在 IPv6 规则，当前 provider 读不到 Ipv6CidrBlock；apply 会删除它们，拒绝执行。
```

这不是脚本坏了，而是**闸门在正确工作**。

---

## 10. 一页速查

| 问题 | 一句话答案 |
|---|---|
| state 是什么 | HCL ↔ 真实资源的映射 + 依赖图 + 敏感数据载体 |
| 放哪 | 远端 backend，不放本地/Git |
| 四个硬要求 | 远端、锁、加密、版本 |
| 腾讯云用什么 | COS backend（原生锁）；开对象版本 |
| 怎么防并发 | backend 锁 + CI 单通道；卡住先确认再 `force-unlock` |
| 怎么纳管存量 | dump → import → plan 对齐 → 再纳入日常 |
| 怎么防误删 | `prevent_destroy` + plan guard + 删除保护 + 审批 |
| 怎么发现漂移 | 定时 `plan -detailed-exitcode`；不要 `-refresh=false` |
| state 丢了 | 版本恢复 → 备份 → 重新 import；不要直接 apply |
| 多环境 | 目录 + 独立 backend key；workspace 谨慎 |
| 和 Ansible 的分工 | Terraform 管生命周期，Ansible 管主机配置 |
| 和 ArgoCD 的分工 | Terraform 管集群外，ArgoCD 管集群内 |
| 本案例的教训 | provider 读不到的字段，state 里就是不存在；整表独占资源 apply 会删全表 |
| 什么时候不用 Terraform | 资源模型不匹配、爆炸半径不可接受、有更合适的追加型 API |

---

## 11. 本目录文档与资产

| 内容 | 链接 |
|---|---|
| 本章配套代码（Terraform + 闸门脚本 + CAM 策略） | [assets/terraform-lighthouse-firewall/](assets/terraform-lighthouse-firewall/README.md) |
| 真实执行记录（规则 9→21、IPv6 保留、外部验证） | [assets/terraform-lighthouse-firewall/evidence/](assets/terraform-lighthouse-firewall/evidence/README.md) |
| Ansible/Terraform/GitOps 能力边界 | [10-iac-evolution.md](10-iac-evolution.md) |
| 面试一句话版 | [15 · 07 IaC/Terraform](../15-interview-cheatsheet/07-iac-gitops.md) |
| Proxmox VM 建机 | [12 PVE · 01-terraform-proxmox.md](../12-proxmox-pve/iac/01-terraform-proxmox.md) |
