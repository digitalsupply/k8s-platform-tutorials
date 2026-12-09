# 13 · GitLab SSO / OIDC：统一身份与权限治理

> 本章解决：SSO/OIDC 理论、Keycloak 集成、各应用接入方式（ArgoCD/Harbor/Grafana/Traefik/Headlamp/Ceph）、多用户权限矩阵。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
SSO 集成全景与权限治理   guides/01
工作负载身份（SPIFFE）       guides/02
notes/ 20 篇编号笔记（01~19）：理论→接入→治理的完整序列
scripts/（Keycloak admin 工具）
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-sso-integration-overview.md](guides/01-sso-integration-overview.md) | 认证授权理论、本集群 SSO 拓扑、应用接入索引、多用户权限治理、token 治理 | notes 20 篇集成索引（01~19） |
| [02-spiffe-workload-identity.md](guides/02-spiffe-workload-identity.md) | 工作负载身份（SPIFFE/SPIRE 概念）、服务间 mTLS、与 OIDC 用户身份分层 | SPIRE 集群内无（如实）；落地顺序建议 |

## 笔记序列（notes/ 20 篇，按序学习）

| 段 | 笔记 | 主题 |
|---|---|---|
| 理论 | 01-sso-overview / 02-sso-ops-tutorial | SSO 概念与运维教程 |
| 接入 | 03~07 | ArgoCD / Harbor / Grafana / Keycloak basic / Sealed |
| 入口 | 08~09 | GitLab OAuth 应用 / Traefik forwardauth |
| Keycloak | 10~13 | realm 概念 / admin token / Ceph SSO / admin 控制台 |
| 治理 | 14~17 | Headlamp 接入 / 多用户矩阵 / 账号映射 / per-user RBAC |
| 凭据 | 18~19 | token 与凭据 / stale session |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| IdP 链 | GitLab（上游）→ Keycloak（broker/token）→ 应用消费方 |
| 应用 | ArgoCD / Harbor / Grafana / Headlamp / Ceph Dashboard（SAML 桥） |
| 权限治理 | 组映射（账号→组→角色三跳）；bigdev/smallops 演练账号 |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 应用原生 OIDC 优先，oauth2-proxy 是兼容层不是首选 | [01](guides/01-sso-integration-overview.md) §7 |
| 2 | Keycloak realm 变更后应用 stale session | notes/19 |
| 3 | client secret 明文进 Git = 泄露面——进 Sealed Secrets | [01](guides/01-sso-integration-overview.md) §7 |
| 4 | 权限逐用户配 = 治理灾难——走组映射 | [01](guides/01-sso-integration-overview.md) §4 |

## 脚本与原始资料

- **脚本**：`scripts/`（Keycloak admin 工具，见 scripts/README）
- **原始资料**：`notes/` 20 篇全保留——本篇为集成索引，不重复正文
