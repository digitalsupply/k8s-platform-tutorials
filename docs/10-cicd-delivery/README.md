# 10 · CI/CD 交付：Tekton、GitOps 与发布管理

> 本章解决：CI/CD→GitOps 链路架构与落地（webhook 直连改造）、Tekton Operator 迁移、OpenWebUI 案例、发布产物与保留策略。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
CI/CD→GitOps 架构与落地    guides/01
   ├─ OpenWebUI 案例        guides/02
   └─ 渐进式交付/DORA       guides/03
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-cicd-gitops-architecture.md](guides/01-cicd-gitops-architecture.md) | 目标链路、webhook 直连四改、Tekton Operator 迁移、发布产物与保留 | ci-cd-architecture、operations-manual、pipeline-e2e、webhook 两篇、tekton 三篇、10-pipeline-release-artifacts |
| [02-openwebui-cicd-case.md](guides/02-openwebui-cicd-case.md) | 应用级 CI/CD+GitOps 标准形态、runbook、BuildKit 排障 | openwebui 两篇、buildkit-troubleshooting |
| [03-progressive-delivery-dora.md](guides/03-progressive-delivery-dora.md) | 金丝雀/蓝绿、DORA 四指标、质量门禁 | Rollouts/Flagger 集群内无（如实）；DORA 从现有数据起步 |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| CI | Tekton（Operator v0.81.3，GitOps 托管），history 保留 30 天 |
| Webhook | 直连 `ci-compassio.xyz` + X-Gitlab-Token 校验（隧道已退休） |
| 发布 | GitOps tag → ArgoCD sync；回滚 = git revert |
| 路由 | GitLab 主机 `10.0.0.0/24 via 192.168.67.156`（systemd unit） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | Operator 托管的资源手工写同名对象 = reconcile 死锁 | [01](guides/01-cicd-gitops-architecture.md) §1 |
| 2 | webhook 不做来源校验 = 开放重放面 | [01](guides/01-cicd-gitops-architecture.md) §6 |
| 3 | Tekton history 保留 1 天太短——排查无依据，生产 30 天起 | [01](guides/01-cicd-gitops-architecture.md) §4 |
| 4 | GitOps 回滚 = git revert + ArgoCD——不手工回退集群 | [02](guides/02-openwebui-cicd-case.md) §5 |

## 资产、脚本与原始资料

- **资产**：`assets/openwebui/`、`assets/pipeline-release/`（流水线产物证据）
- **脚本**：见 09 章 `scripts/cleanup_checklist.md`（清理清单）
- **原始资料**：`notes/` 12 篇全保留；根目录 `10-pipeline-release-artifacts.md`
