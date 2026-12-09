# 11 · GitOps 平台化：覆盖治理、Secret 管理与 IaC

> 本章解决：GitOps 覆盖审计与生产化、Secret 进 Git（Sealed Secrets/Vault 决策）、IaC 三代演进。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
GitOps 覆盖与生产化       guides/01
   ├─ Secret 管理         guides/02
   ├─ IaC 演进            guides/03
   └─ Policy as Code/多集群 guides/04
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-gitops-coverage.md](guides/01-gitops-coverage.md) | GitOps 三不变量、覆盖审计、P0 执行、平台仓库结构 | gitops-coverage、p0-execution-log、platform-gitops-repo |
| [02-secret-management.md](guides/02-secret-management.md) | Secret 方案谱系、Sealed Secrets 迁移实录、Vault/ESO 决策 | sealed-secrets-openwebui、vault-eso-feasibility |
| [03-iac-evolution.md](guides/03-iac-evolution.md) | 雪花→Ansible→Terraform→GitOps 演进、state 与漂移治理 | 10-iac-evolution、11-terraform-state-cloud-firewall（根目录文档） |
| [04-policy-as-code-multicluster.md](guides/04-policy-as-code-multicluster.md) | Policy as Code（Kyverno/Gatekeeper 概念）、多集群 GitOps、平台自举 | 策略引擎集群内无（如实）；bootstrap Application 缺失为实测缺口 |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| GitOps 引擎 | ArgoCD v3.5.3（Helm，argocd ns） |
| Secret | Sealed Secrets v0.41.2 已落地（open-webui 3 Secret 迁移完成） |
| IaC | Ansible（节点级）+ Terraform（云防火墙）+ GitOps（应用层）分层 |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 未进 GitOps 的资源 = 变更不可追溯（雪花） | [01](guides/01-gitops-coverage.md) §2 |
| 2 | Sealed Secrets 私钥丢 = 所有 SealedSecret 不可解——私钥备份 | [02](guides/02-secret-management.md) §4 |
| 3 | Vault 的决策点不是技术，是 unseal 运维与真实需求 | [02](guides/02-secret-management.md) §3 |
| 4 | Terraform state 丢 = 云资源失联——state 备份 P0 | [03](guides/03-iac-evolution.md) §4 |

## 资产与原始资料

- **资产**：`assets/iac-evolution/`、`assets/terraform-lighthouse-firewall/`（实测证据）
- **原始资料**：`notes/` 4 篇 + `notes/platform-gitops-repo/` 全保留；根目录 10/11 两篇 IaC 文档
