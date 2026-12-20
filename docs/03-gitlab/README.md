# 03 · GitLab、Harbor 与 CI/CD 集成

> 本章解决：GitLab 安装/账号/凭据、端口 80 故障排查（Cilium 残留）、Harbor 仓库运维、GitLab→GitOps 链路。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
GitLab 安装与访问        guides/01
   ├─ 端口 80 排查        guides/02
   ├─ Harbor 仓库        guides/03
   ├─ CI/CD→GitOps 链路  guides/04
   └─ 多仓库同步实战      guides/05
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-gitlab-install-access.md](guides/01-gitlab-install-access.md) | Omnibus 安装、账号/角色、SSH/PAT/Deploy Token/ArgoCD 凭据 | gitlab-19.4-install、accounts-roles、repo-access-tutorial、install-and-port |
| [02-gitlab-port80-troubleshooting.md](guides/02-gitlab-port80-troubleshooting.md) | 监听 80 但访问超时：Cilium 残留 iptables 规则根因与修复 | port80 系列四篇 |
| [03-harbor-registry.md](guides/03-harbor-registry.md) | Harbor Compose 部署、配置坑、Trivy、OIDC 登录消失事故 | harbor-config-pitfalls、harbor-accounts-registry、harbor-oidc note |
| [04-cicd-gitops-integration.md](guides/04-cicd-gitops-integration.md) | GitLab→Tekton→Harbor→ArgoCD 链路（无路由约束下的轮询方案）、Token/Webhook 凭据 | cicd-gitops、tokens-webhooks |
| [05-git-multi-repo-sync.md](guides/05-git-multi-repo-sync.md) | 多仓库同步实战：集群内取 GitLab 凭据、git 协议被墙走 GitHub Git Data API、gitee 强推、非 ASCII 路径、非快进 rebase、Argo refresh、一键同步脚本 | 2026-12-12 compassio 三仓同步实战 |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| GitLab | CE 19.5.0，`192.168.67.201:80`，Omnibus |
| Harbor | v2.14.5，`192.168.67.202`，Compose，HTTP 8080/HTTPS 8443 |
| CI/CD | 集群内 Runner（Kubernetes executor）轮询 GitLab → Tekton → Harbor → GitOps → ArgoCD |
| 身份 | GitLab 是 Harbor/ArgoCD/Grafana 的 OIDC IdP（13 章 SSO） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | GitLab 监听 80 但不通 = Cilium 残留 iptables 规则（k3s 删除不净） | [02](guides/02-gitlab-port80-troubleshooting.md) §1 |
| 2 | Harbor 重启后 GitLab 登录项消失 = nginx 缓存旧 core IP | [03](guides/03-harbor-registry.md) §2 |
| 3 | GitLab 与集群无路由 → Webhook 推送方案不可行，改 Runner 轮询 | [04](guides/04-cicd-gitops-integration.md) §1 |
| 4 | ArgoCD 拉 GitOps 仓库用 Deploy Token，不用 root 凭据 | [01](guides/01-gitlab-install-access.md) §3 |
| 5 | GitLab webhook ≠ K8s admission webhook（两类机制） | [04](guides/04-cicd-gitops-integration.md) §3 |
| 6 | 主机盘满 ≠ 提交次数多：46G 是 0 容器下的 Docker 镜像层，仓库总共才 758M | [note](notes/gitlab-host-disk-99pct-docker-containerd-2026-12-20.md) §3 |

## 资产、脚本与原始资料

- **资产**：`assets/gitlab-runner-*.yaml`（Runner 部署）、`argocd-repo-secret.example.yaml`、`harbor-nginx-reload.*`（登录修复）
- **原始资料**：`notes/` 4 篇全保留（repo-access 教程、harbor-oidc 事故、install-and-port 历史记录、主机磁盘 99% 清理）
