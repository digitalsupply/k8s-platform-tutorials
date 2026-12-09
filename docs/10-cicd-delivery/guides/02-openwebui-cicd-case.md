# 02 · 案例：OpenWebUI 的 CI/CD 与 GitOps 落地

> **主题**：OpenWebUI 应用从构建到发布的完整 CI/CD + GitOps 实践（runbook）
> **实测**：2026-11 历史实测（B 级）
> **原篇索引**：见 §4

---

## 1. 概念：应用级 GitOps 的标准形态

```text
应用仓库（GitLab）
  → CI（Tekton Pipeline：构建镜像 → 推 Harbor）
  → GitOps 仓库（tag/Helm values 更新）
  → ArgoCD Application（集群内同步）
```

**应用级 CI/CD 与平台级（03 章 guides/04）的区别**：本案例是"一个应用走通全链路"——模板价值高于平台本身。

## 2. OpenWebUI 落地要点（openwebui-cicd-gitops）

- 镜像构建（backend/frontend 双 Dockerfile）→ Harbor
- GitOps 仓库 values 更新 → ArgoCD sync
- **sealed-secrets**（11 章）管理敏感值进 Git

## 3. 运维 runbook（openwebui-ops-runbook）

发布、升级、回滚的标准操作序列——**回滚 = GitOps 仓库回退 commit + ArgoCD sync**（GitOps 的回滚就是 git revert）。

## 4. 日常运维实践

```bash
# 发布验证
kubectl -n <ns> get pods | grep openwebui
kubectl -n <ns> rollout status deploy/<app>
# 回滚（GitOps 方式）
# git revert <commit> → ArgoCD 自动 sync
```

## 5. 推荐规范

- **回滚走 Git**：git revert + ArgoCD——不回退 Harbor 镜像（保留可追溯）
- **应用 runbook 模板化**：发布/升级/回滚/排障四段——每个应用一份
- **values 与镜像 tag 分离**：GitOps 仓库只动 tag/values——构建产物不手工改

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [openwebui-cicd-gitops.md](../notes/openwebui-cicd-gitops.md) | OpenWebUI CI/CD + GitOps 落地 |
| [openwebui-ops-runbook.md](../notes/openwebui-ops-runbook.md) | 运维 runbook |
| [buildkit-troubleshooting.md](../notes/buildkit-troubleshooting.md) | BuildKit 构建排障 |
