# 01 · GitLab 安装、账号体系与仓库访问

> **主题**：GitLab Omnibus 安装、账号/角色模型、SSH/HTTPS/PAT/Deploy Token 凭据
> **实测**：2026-12-09 复核（A 级：实例 19.5.0/80）；安装记录为历史实测（B 级）
> **原篇索引**：见 §5

---

## 1. 概念：GitLab 在本环境的三个角色

```text
代码仓库（ArgoCD 拉取 GitOps 仓库）
CI 触发源（Runner / Webhook）
身份提供方（Harbor/ArgoCD/Grafana 的 OIDC/OAuth）
```

**Omnibus 方式**：一体化包（nginx/registry/pages 全打包）——单机部署友好，代价是组件耦合。

## 2. 本集群实践（2026-12-09 实测）

| 项 | 值 |
|---|---|
| 实例 | GitLab CE **19.5.0**，`192.168.67.201`，Omnibus |
| external_url | `http://192.168.67.201`，监听 **80**（历史 8088→80 迁移见 [02](02-gitlab-port80-troubleshooting.md)） |
| registry | 容器 registry 未启用（镜像走 Harbor） |
| 账号 | root、GitLabDuo（人工）+ 2 机器人 + SSO 演练账号 bigdev/smallops（13 章） |

**账号/角色模型**：人工账号按组隔离（digitalsupply/deeptutor）；机器人账号（CI/ArgoCD）最小权限；SSO 账号与组权限矩阵见 13 章 guides。

## 3. 仓库访问凭据（repo-access-tutorial 结论）

| 方式 | 用途 | 特点 |
|---|---|---|
| SSH | 开发者 push/pull | 免密密钥，CI 也可用 |
| HTTPS + PAT | 脚本/ArgoCD 只读拉取 | PAT 可设 scopes（read_repository）最小化 |
| Deploy Token | CI 拉取特定仓库 | 仓库级、不涉用户、最小权限首选 |
| Deploy Key | 只读 SSH 密钥 | 仓库级 |

**ArgoCD 凭据**：拉 GitOps 仓库用 Deploy Token（read_repository）或 PAT——**不用 root 凭据**（生产规范）。

## 4. 日常运维实践

```bash
# 只读巡检
gitlab-rails runner 'puts Rails.application.config.gitlab.version'   # 版本
gitlab-ctl status                     # 组件健康
# 凭据管理（不打印 token）
git credential approve <<EOF           # PAT 创建后立即存入凭据环
```

## 5. 推荐规范

- **凭据最小化**：CI/ArgoCD 用 Deploy Token，不用用户 PAT，更不用 root
- **账号治理**：人工账号按组、机器人账号按用途命名（ci-*/argocd-*）
- **升级**：Omnibus 按官方 apt 源 minor 逐级（19.4→19.5 已走通）
- **external_url 变更**：改后 `gitlab-ctl reconfigure`——端口/证书联动

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [gitlab-19.4-install.md](../gitlab-19.4-install.md) | Omnibus 安装实录（19.4.2/8088 时期） |
| [accounts-roles.md](../accounts-roles.md) | 账号体系与角色（含 bigdev/smallops SSO 演练） |
| [notes/gitlab-repo-access-tutorial-2026-11-09.md](../notes/gitlab-repo-access-tutorial-2026-11-09.md) | SSH/HTTPS PAT/Deploy Token/ArgoCD 凭据教程 |
| [notes/install-and-port.md](../notes/install-and-port.md) | 安装与端口迁移历史记录（19.4.2/8088→19.5.0/80） |
