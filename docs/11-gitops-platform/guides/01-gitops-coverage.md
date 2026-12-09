# 01 · GitOps 覆盖盘点与生产化

> **主题**：GitOps 覆盖审计（ArgoCD）、P0 执行日志、平台 GitOps 仓库结构
> **实测**：2026-11-08 历史实测（B 级）；ArgoCD v3.5.3
> **原篇索引**：见 §4

---

## 1. 概念：GitOps 的三个不变量

```text
声明在 Git（唯一事实源）→ 集群与 Git 持续对账（ArgoCD sync）→ 漂移被纠正（self-heal）
```

**覆盖审计问题**：哪些工作负载在 GitOps 里、哪些是"雪花"（手工部署无法追溯）——审计按 Deploy/STS/DS 逐个对 Application 覆盖。

## 2. 本集群审计结论（gitops-coverage）

| 类别 | 结论 |
|---|---|
| ArgoCD | v3.5.3（Helm 安装，argocd ns） |
| 覆盖 | 部分工作负载已 Application 化；剩余按 P0→P2 排期收编 |
| 漂移风险 | 未纳入 GitOps 的资源 = 变更不可追溯——审计后逐个收编 |

## 3. P0 执行（p0-gitops-execution-log）

P0 项执行顺序与验证——**每收编一个工作负载：Application 创建 → sync 验证 → 手工资源清理**。

## 4. 平台 GitOps 仓库（platform-gitops-repo）

仓库结构（apps/ values/ overlays 分环境）——应用仓库与平台仓库分离：**平台仓库管基础设施，应用仓库管业务**。

## 5. 日常运维实践

```bash
# ArgoCD 健康
kubectl -n argocd get apps -o wide
kubectl -n argocd get app -o jsonpath='{.items[*].status.sync.status}'
# 漂移检测（self-heal 开着时手工改集群会被拉回——先看 diff）
kubectl -n argocd get app <app> -o jsonpath='{.status.operationState.phase}'
```

## 6. 推荐规范

- **Application per app**：一个 Application 管一个应用（app-of-apps 规模化）
- **syncPolicy self-heal + prune**：漂移纠正与孤儿清理开——但 prune 前确认资源真没人手工依赖
- **覆盖审计季度跑**：新工作负载必须当天进 GitOps——"先跑起来再补 Git"是雪花之源
- **平台/应用仓库分离**：基础设施与应用互不阻塞

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [gitops-coverage-and-recommendations-2026-11-08.md](../notes/gitops-coverage-and-recommendations-2026-11-08.md) | 覆盖盘点与生产化建议 |
| [p0-gitops-execution-log-2026-11-08.md](../notes/p0-gitops-execution-log-2026-11-08.md) | P0 执行日志 |
| [notes/platform-gitops-repo/](../notes/platform-gitops-repo/) | 平台 GitOps 仓库文档集 |
