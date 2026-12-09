# 01 · SSO/OIDC 集成全景：Keycloak、应用与多用户权限治理

> **主题**：SSO 认证授权理论、Keycloak 集成、各应用接入方式、多用户权限矩阵
> **实测**：2026-11~12 历史实测（B 级）；本篇为 20 篇编号笔记的知识集成索引
> **原篇索引**：见 §5

---

## 1. 概念：认证、授权与 SSO 四件套

```text
认证（你是谁）→ 授权（你能干什么）→ SSO（一次认证多处通行）
OAuth2（授权框架：token 委托）/ OIDC（认证层：ID Token 身份断言）
Authorization Code + PKCE（本集群标准流程）
```

**四种接入方式**（本集群实测）：内嵌 OIDC（应用原生支持）、oauth2-proxy（前置代理）、forwardauth（Traefik 中间件）、Keycloak 桥协议（06 章 Ceph Dashboard SAML）。

## 2. 本集群 SSO 拓扑（keycloak-ceph-sso 结论）

```text
GitLab（上游 IdP，OIDC）
  ← Keycloak（broker：聚合多 IdP + 发 token + 用户管理）
     → ArgoCD / Harbor / Grafana / Headlamp / Ceph Dashboard（消费方）
```

**Keycloak 的角色**：本集群的统一认证中心——GitLab 是上游 IdP，Keycloak 做 broker 与 token 发放，应用信任 Keycloak。

## 3. 应用接入实测索引（notes 系列）

| 应用 | 接入方式 | 笔记 |
|---|---|---|
| ArgoCD | OIDC（直接） | 06-argocd-helm-bootstrap |
| Harbor | OIDC（GitLab） | 03 章 guides/03 |
| Grafana | OIDC + 团队映射 | 05-grafana-sso |
| Traefik 入口 | forwardauth 中间件 | 09-oidc-identity-permissions |
| Headlamp | oauth2-proxy vs 原生 OIDC + RBAC | 14-headlamp |
| Ceph Dashboard | Keycloak SAML 桥 | 06 章 guides/08 |

## 4. 多用户权限治理（bigdev/smallops 演练）

**权限矩阵**（15/16 篇）：root / bigdev（digitalsupply 组）/ smallops（deeptutor 组）——**组映射决定可见性**：Keycloak 组 → K8s RBAC / 应用角色。

**账号-权限映射**（16 篇）：账号 → 组 → 角色三跳——审计按此链查"谁能干什么"。

**per-user RBAC**（17 篇 Headlamp token 登录）：token 级别的细粒度控制。

## 5. 凭据与 token 治理（18 篇）

OIDC client secret / ID Token claim 核对——**token 泄露面收敛**：client secret 进 Sealed Secrets（11 章 guides/02）。

## 6. 日常运维实践

```bash
# Keycloak 健康
kubectl -n <keycloak-ns> get pods
# realm 侧（admin token 短期获取）
kcadm.sh get realms            # 见 11 篇 admin-token 方法
# 应用侧验证：未登录访问 → 302 跳 Keycloak → 登录回跳
curl -sI http://<app>/ | head -1
```

## 7. 推荐规范

- **组映射是权限治理主线**：账号→组→角色三跳，别在应用里逐用户配
- **oauth2-proxy vs 原生 OIDC**：应用原生支持用原生（不兼容用 proxy）——proxy 是兼容层不是首选
- **stale session 治理**（19 篇）：Keycloak 侧 realm 变更后清应用会话
- **client secret 进 Sealed Secrets**：明文 secret 零容忍（11 章 guides/02）

## 8. 原篇索引

| 原篇（notes/ 20 篇） | 主题 |
|---|---|
| [01-sso-overview.md](../notes/01-sso-overview.md) / [02-sso-ops-tutorial.md](../notes/02-sso-ops-tutorial.md) | SSO 理论与运维教程 |
| [03~07](../notes/03-phase2-argocd-harbor-ceph.md) | ArgoCD/Harbor/Grafana/Keycloak/Sealed 接入 |
| [08~09](../notes/08-gitlab-oauth-apps-oauth2-proxy.md) | GitLab OAuth 应用、Traefik forwardauth |
| [10~13](../notes/10-keycloak-realm-concepts-integration.md) | Keycloak realm/集成/admin/ceph-sso |
| [14~17](../notes/14-headlamp-oauth2-proxy-vs-native-oidc-rbac.md) | Headlamp、多用户矩阵、账号映射、per-user RBAC |
| [18~19](../notes/18-sso-oidc-credentials-and-id-tokens.md) | 凭据与 token、stale session |
