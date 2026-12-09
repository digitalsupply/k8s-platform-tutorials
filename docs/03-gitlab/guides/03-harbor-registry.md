# 03 · Harbor 镜像仓库：配置、账号与 OIDC 登录

> **主题**：Harbor Docker Compose 部署、配置坑、账号体系、GitLab OIDC 登录（重启后登录项消失事故）
> **实测**：历史实测（B 级）
> **原篇索引**：见 §5

---

## 1. 概念：Harbor 在本环境的定位

GitLab registry 未启用 → **Harbor 是唯一镜像仓库**：CI 推镜像、节点拉镜像、ArgoCD 拉 Helm chart。部署方式 **Docker Compose**（`192.168.67.202`，离线安装包 v2.14.5，HTTP 8080 / HTTPS 8443，自签证书）。

## 2. 关键配置与坑

| 项 | 值/坑 | 说明 |
|---|---|---|
| 安装目录 | `/root/harbor` | compose 方式 |
| 端口 | HTTP 8080 / HTTPS 8443 | 自签证书 |
| Trivy | 扫描器曾故障 | harbor-config-pitfalls 有修复记录 |
| OIDC | 接 GitLab | 登录走 GitLab OAuth |

**"重启后登录页没有 Login with GitLab"事故**（2026-11-26）：

```text
ubuntu02 重启 → docker compose up -d
  → Harbor core 容器重启拿到新 IP
  → 但 nginx 缓存了旧 core IP → 登录页拿不到 OIDC 配置 → GitLab 登录项消失
  → 修复：重启 nginx（或让 core IP 稳定）
```

**教训**：compose 重启顺序与 IP 缓存——core 依赖（DB/Redis/registry）先起，nginx 最后起且清缓存。

## 3. 账号体系

- 项目级账号 + OIDC 用户（走 GitLab 组映射）
- robot 账号（CI 推送，最小权限）——生产规范：不用个人账号推镜像

## 4. 日常运维实践

```bash
# 只读巡检（202 主机）
docker compose ps                       # 组件健康
curl -sk https://127.0.0.1:8443/api/v2.0/health
# 镜像清理（防膨胀）
curl -sk -u $ROBOT_TOKEN https://127.0.0.1:8443/api/v2.0/projects \
  | jq '.[].name'                       # 项目清单
# Trivy 扫描任务状态
docker compose logs trivy --tail 50
```

## 5. 推荐规范

- **OIDC 登录故障先查 nginx 缓存**：core IP 变了但 nginx 缓存旧的——重启 nginx 是第一响应
- **compose 重启顺序**：依赖先行、nginx 最后
- **robot 账号按仓库授权**；Trivy 扫描纳入 CI（harbor-config-pitfalls 的修复）
- **自签证书**：节点信任锚点分发——拉镜像 401/ x509 先查证书链

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [harbor-config-pitfalls.md](../harbor-config-pitfalls.md) | 实际配置、端口/证书、Trivy 修复 |
| [harbor-accounts-registry.md](../harbor-accounts-registry.md) | 账号与项目体系 |
| [notes/harbor-oidc-login-missing-after-reboot-2026-11-26.md](../notes/harbor-oidc-login-missing-after-reboot-2026-11-26.md) | OIDC 登录项消失事故（nginx 缓存旧 core IP） |
