# 04 · Policy as Code、多集群 GitOps 与平台自举

> **主题**：K8s 策略引擎（Policy as Code）、多集群 GitOps、平台自举（bootstrap）
> **实测**：策略引擎集群内无（F 级）；GitOps 单集群已落地（B 级，ArgoCD v3.5.3）
> **知识来源**：官方文档消化（D 级）

---

## 1. Policy as Code（集群内无，F 级）

**概念**：集群治理规则**写成代码**（而非控制台/手工 kubectl）—— admission webhook 校验每个资源创建/更新，违反即拒绝。

**两大引擎**：

| 引擎 | 语言 | 特点 |
|---|---|---|
| Kyverno | YAML（k8s 原生） | 策略即 k8s 资源，审计模式（只报告不阻断）先行 |
| OPA Gatekeeper | Rego | 表达力强，学习曲线陡 |

**策略谱系**（18 章 guides/01 的安全项 + 00 章 guides/03 的差距项）：

```text
PSA（pod-security enforce label）—— 已可落地（k8s 原生，无引擎）
ResourceQuota/LimitRange per ns
NetworkPolicy 默认拒绝
镜像来源限制（只允许 Harbor）
RBAC 最小授权（18 章 14-rbac 审计的自动化延续）
```

**重要性**：**条件性推荐**——本集群差距审计 P1 项（PSA 未启用、Quota 覆盖低）**先用 k8s 原生能力**（PSA label、Quota）覆盖大部分；**引擎（Kyverno）在需要"镜像来源限制/合规自动校验"时上**——原生能力不够用再引引擎，避免引擎运维成本。

## 2. 多集群 GitOps（集群内无第二集群，F 级）

**概念**：一套 Git 仓库管多个集群——ArgoCD ApplicationDestination 多集群 / Cluster API 管理集群本身。

**架构**：

```text
Git 仓库（环境分层：base/overlays per 集群）
  → ArgoCD（每集群一个 or 中心一个管多集群）
  → Application 指向各集群的 kubeconfig
```

**重要性**：**暂不需要**——单集群实验环境（00 章 guides/01）。**多集群出现时的顺序**：先 GitOps 覆盖完备（单集群）→ Application 加 destination → 集群差异走 overlays。**不要为多集群提前引入 KubeFed/Cluster API 复杂度**。

## 3. 平台自举（Bootstrap）

**概念**：**平台自己管理自己**——bootstrap 集群用 ArgoCD 装 ArgoCD（app-of-apps：Application 管 Application）、Terraform 管 Terraform 的云资源。

**自举链**：

```text
裸集群（kubeadm/云 init）
  → bootstrap Application（唯一手工资源）
  → ArgoCD 安装 Application（装监控/GitOps 引擎/策略引擎）
  → 其余 100% GitOps
```

**重要性**：**推荐**（当前缺失）——本集群 ArgoCD 是 Helm 手工装的（11 章 notes），**bootstrap Application 缺失**意味着"重装一个集群"的恢复路径不完整。**建议**：把 ArgoCD + 监控栈 + Sealed Secrets 的安装写成 bootstrap Application（一次性手工，幂等可重放）——**灾备演练（06 章 guides/10）的前置**。

## 4. 推荐规范

- **策略先原生后引擎**：PSA/Quota/NP 用 k8s 原生；Kyverno 在合规自动化需求明确时上
- **多集群暂缓**：单集群 GitOps 完备是前提
- **bootstrap Application 补位**：ArgoCD 自己进 GitOps——重装路径可执行
- **策略进 Git**：即使原生 label（PSA）也要进 GitOps 仓库——手动 label 是雪花
