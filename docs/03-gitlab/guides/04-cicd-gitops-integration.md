# 04 · GitLab CI/CD 到 GitOps：Runner、Tekton 与 Webhook

> **主题**：GitLab push → 构建 → Harbor → GitOps tag → ArgoCD 同步 的落地架构；Token/Webhook 凭据体系
> **实测**：历史实测（B 级）；架构约束为环境事实（A 级：192.168.67.0/24 与 10.0.0.0/24 无路由）
> **原篇索引**：见 §5

---

## 1. 概念：目标架构与环境约束

**目标链路**：

```text
GitLab push → 构建镜像 → 推 Harbor → 更新 GitOps 仓库 tag → ArgoCD 同步
```

**硬约束**：GitLab（192.168.67.0/24）与 K8s 集群（10.0.0.0/24）**之间没有路由**——GitLab 无法直接访问集群内的 Tekton EventListener。

**因此没有采用**"GitLab Webhook 触发 EventListener"的常规方案，而是：

```text
GitLab Push
  → 集群内 GitLab Runner（Kubernetes executor）轮询任务   ← 反向：集群主动拉
  → Tekton 构建 → Harbor → GitOps tag → ArgoCD
```

**教训**：跨网段架构先确认路由可达性——不可达就走轮询（pull）而非推送（push）。

## 2. 原理：Runner 轮询模式

```text
GitLab 侧：CI 变量配 Runner token
集群侧：GitLab Runner Deployment（Kubernetes executor）
  → 每个 job 起一个 Pod（按 CI 镜像）
  → Tekton PipelineRun（构建/测试/推送）
  → 更新 GitOps 仓库（git push tag/commit）
  → ArgoCD 检测 GitOps 仓库变化 → sync 应用
```

**Tekton 在链中的位置**：Task/Pipeline/PipelineRun 抽象 CI 步骤；BuildKit 做镜像构建（buildkit-troubleshooting 见 10 章）。

## 3. Token 与 Webhook 凭据体系（tokens-webhooks 结论）

| 凭据 | 用途 | 规范 |
|---|---|---|
| Runner registration token | Runner 注册 | 一次性，注册后轮换 |
| CI variables 中的 PAT/Deploy Token | push GitOps 仓库 | 最小 scope（write_repository） |
| Webhook secret | GitLab→接收端校验 | 每个 webhook 独立 secret |

**两类 webhook 别混**（06 章 CNPG 篇有对照）：
- **GitLab webhook**：GitLab 主动 POST 事件给下游（CI 集成）
- **K8s admission webhook**：apiserver 写 etcd 前调用（API 扩展）——机制完全不同

## 4. 日常运维实践

```bash
# Runner 健康（集群内）
kubectl get deploy, pods -n <runner-ns>
# 任务历史
kubectl get pipelineruns -n <ci-ns> -o wide
# GitOps 仓库同步状态（ArgoCD）
kubectl get applications -n argocd
```

## 5. 推荐规范

- **凭据不落日志**：CI variables + masked/protected——不 `echo` token
- **Webhook secret 独立**：每接收端一个 secret，泄露可单独轮换
- **GitOps 仓库写权限收敛**：只有 CI 的 Deploy Token 能 push——人走 MR
- **轮询模式的代价**：触发延迟（分钟级）——对发布节奏要求高的场景考虑打通路由改 push

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [cicd-gitops.md](../cicd-gitops.md) | Runner+Tekton+Harbor+ArgoCD 目标架构与轮询方案 |
| [tokens-webhooks.md](../tokens-webhooks.md) | Token/Webhook 凭据体系 + 与 admission webhook 对照 |
| [10 章（[../../10-cicd-delivery/README.md](../../10-cicd-delivery/README.md) | Tekton/BuildKit/ArgoCD 细节（跨章引用） |
