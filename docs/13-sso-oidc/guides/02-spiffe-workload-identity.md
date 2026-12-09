# 02 · 工作负载身份：SPIFFE/SPIRE 与 mTLS

> **主题**：工作负载身份（SPIFFE/SPIRE）、服务间 mTLS、与 OIDC 用户身份的区别
> **实测**：SPIRE 集群内无（F 级）；OIDC 用户身份已落地（B 级，13 章 guides/01）
> **知识来源**：SPIFFE 规范 + 官方文档消化（D 级）

---

## 1. 概念：用户身份 vs 工作负载身份

```text
用户身份（OIDC，13 章 guides/01）：人 → Keycloak/GitLab → token → 应用授权
工作负载身份（SPIFFE）：服务 → SVID（X.509/JWT）→ 服务间 mTLS 认证
```

**为什么分开**：OIDC 解决"人访问系统"；服务间调用没有"人"——**工作负载需要自己的身份**（Pod 重建 IP 变，身份不变——与 NetworkPolicy 的 identity 模型同源，02 章 guides/01）。

## 2. SPIFFE/SPIRE 架构

```text
SPIRE Server（信任根：签发 SVID）
  ↓  Workload API（Unix socket，Pod 内）
每个工作负载 → 获 SVID（URI: spiffe://<trust-domain>/<namespace>/<service>）
  → X.509 SVID（mTLS）或 JWT SVID（HTTP 调用）
服务间调用：出示 SVID → 对端校验（信任域 + 授权策略）
```

**与 Cilium 的关系**：Cilium 的 NetworkPolicy identity 是**网络策略身份**（标签计算）；SPIFFE 是**加密身份**（可验证的密码学身份）——两者互补：identity 管"能不能通"，SPIFFE 管"通的是不是真的"。

## 3. 本集群现状（如实）

- **无 SPIRE**——服务间调用当前**无 mTLS**（应用直连，13 章 guides/01 的 OIDC 只管用户入口）
- 已有的身份资产：OIDC 链（GitLab→Keycloak→应用）覆盖**用户→应用**；SA/RBAC（18 章 14-rbac）覆盖**K8s 授权**
- **服务间调用面**：compassio→PG（pg-secret 密码）、backend→LLM API（API key）——**密码/key 共享，密码学身份缺失**

## 4. 重要性分析

| 级别 | 判断 |
|---|---|
| 生产多服务系统 | **推荐**——服务间 mTLS 是零信任的基座（"零信任"= 每次调用验证身份，18 章 guides/01 八域之一） |
| 本集群（当前规模） | **条件性**：服务数量少（compassio/n8n/keycloak 等个位数），mTLS 的运维成本 > 收益 |
| 触发条件 | 服务数 >10 / 合规要求（金融/医疗）/ 跨边界调用（集群外服务）出现 |

**务实替代**（不上 SPIRE 时的梯度）：
1. 服务间共享 secret + 网络隔离（NetworkPolicy 限制调用方）——**当前水平**
2. 服务网格（Linkerd/Istio）自动 mTLS——**比 SPIRE 重，但自动化程度高**
3. SPIFFE/SPIRE——**最轻的工作负载身份方案**

## 5. 推荐规范

- **身份分层落地**：用户 OIDC（已达成）→ SA/RBAC（已达成）→ 工作负载 SPIFFE（按需）
- **mTLS 从最敏感链路开始**：compassio→PG 的凭据传输——若上 mTLS 先这条
- **SVID 短时效**：自动轮换（SPIRE 默认）——手工证书轮换是运维黑洞
- **别为用而用**：个位数服务的 mTLS 是仪式不是安全——先 NetworkPolicy 后密码学
