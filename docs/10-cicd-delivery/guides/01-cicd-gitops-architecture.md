# 01 · CI/CD 架构与 GitOps 落地：Tekton、Webhook 与发布

> **主题**：Compassio CI/CD 架构分析、webhook 直连改造、Tekton Operator 迁移、发布产物与保留策略
> **实测**：2026-10~11 历史实测（B 级，真实落地）；架构约束 A 级（网络路由）
> **原篇索引**：见 §6

---

## 1. 概念：目标链路与环境约束

```text
GitLab push → webhook 直连 EventListener（Tekton）
  → PipelineRun（构建/测试/推送 Harbor）
  → 更新 GitOps 仓库 → ArgoCD 同步发布
```

**2026-10-18 落地改造**（ci-cd-architecture 更新）：
1. **webhook 直连 + 来源校验**：从 SSH 隧道 `127.0.0.1:18080` 改为 `http://ci-compassio.xyz/`；EL 加 `gitlab` ClusterInterceptor（校验 `X-Gitlab-Token` + 仅收 Push Hook）
2. **隧道退休**：m01 `gitlab-el-tunnel.service` 移除
3. **内网直连路由**：GitLab 主机加 `10.0.0.0/24 via 192.168.67.156`（systemd unit）——Tailscale 退居备用
4. **潜伏 bug 修复**：`04-eventlistener.yaml` 手工声明的同名 Service 导致 controller reconcile 失败、EL 配置永不下发——改为交 controller 托管 ClusterIP

**教训**：**手工声明与 controller 托管冲突的资源 =  reconcile 死锁**——Operator 托管的资源别手工写同名对象。

## 2. Tekton Operator 迁移（2026-11-07）

standalone 官方 YAML → **Tekton Operator v0.81.3 + ArgoCD GitOps**；保留策略 1 天 → **30 天**（生产级）。

**迁移纪律**：operator 托管后 Tekton 资源进 Git——升级走 GitOps，不再手工 apply。

## 3. Webhook 故障与恢复（ci-webhook-recovery / webhook-direct-and-tunnel-retirement）

webhook 断连的排查（EventListener 日志 → GitLab webhook 设置 → 网络路径）与隧道退休后的直连验证。

## 4. 发布产物与保留（10-pipeline-release-artifacts + tekton-history-retention）

- PipelineRun 产物（镜像/chart/GitOps tag）归档路径
- **Tekton 历史保留 30 天**（迁移后）：history 存储与清理策略

## 5. 日常运维实践

```bash
# EventListener 健康
kubectl get el -n <ci-ns>
kubectl logs -n <ci-ns> <el-pod> | grep -i event
# PipelineRun 状态
kubectl get pipelineruns -n <ci-ns> -o wide
# webhook 端到端验证（手动触发一次 push 或 curl EL）
```

## 6. 推荐规范

- **webhook 来源校验必开**：X-Gitlab-Token + event 类型白名单——EL 不做校验 = 开放重放面
- **Operator 托管的资源不手工写同名对象**：reconcile 死锁的头号来源
- **保留策略生产级**：Tekton history 30 天起配——1 天太短排查无依据
- **发布走 GitOps tag**：镜像 tag → GitOps 仓库 commit → ArgoCD——可追溯

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [ci-cd-architecture-and-gitops.md](../notes/ci-cd-architecture-and-gitops.md) | 架构分析 + 2026-10-18 落地四改 |
| [ci-cd-operations-manual.md](../notes/ci-cd-operations-manual.md) | CI/CD 运维手册 |
| [ci-cd-pipeline-end-to-end.md](../notes/ci-cd-pipeline-end-to-end.md) | 流水线端到端 |
| [ci-webhook-recovery.md](../notes/ci-webhook-recovery.md) | webhook 恢复 |
| [webhook-direct-and-tunnel-retirement.md](../notes/webhook-direct-and-tunnel-retirement.md) | 直连改造与隧道退休 |
| [tekton-operator-migration-2026-11-07.md](../notes/tekton-operator-migration-2026-11-07.md) | Operator 迁移实录 |
| [tekton-history-retention-2026-11-06.md](../notes/tekton-history-retention-2026-11-06.md) | 保留策略 |
| [10-pipeline-release-artifacts.md](../10-pipeline-release-artifacts.md) | 发布产物（根目录文档） |
