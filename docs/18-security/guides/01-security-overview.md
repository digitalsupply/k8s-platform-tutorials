# 01 · 安全域全景：Linux/K8s 安全项与 RBAC 审计

> **主题**：安全八域（提权/认证密钥/审计/PAM/补丁/基线/供应链/工作负载/零信任）+ ServiceAccount/RBAC 专项审计
> **实测**：2026-11 本集群实测（B 级）：Rocky 9.6 / Ubuntu 22.04.5、K8s v1.35.9、138 Pod、211 容器
> **原篇索引**：见 §4

---

## 1. 概念：安全检查项八域

```text
提权面（sudo/setuid）→ 认证密钥（凭据治理）→ 审计（API audit log）
  → PAM → 补丁（内核/包）→ 基线（镜像/配置）→ 供应链（镜像签名）
  → 工作负载（PSA/安全上下文）→ 零信任（NetworkPolicy/mTLS）
```

**与差距审计的关系**（00 章 guides/03）：PSA 未启用、NetworkPolicy 覆盖低、安全上下文不足——安全域与差距审计 P1 项直接对应。

## 2. RBAC 专项审计（11~14 篇）

| 篇 | 主题 |
|---|---|
| 11-serviceaccount-rbac-audit | SA/RBAC 全量审计（谁有什么权限） |
| 12-rbac-role-binding-subject-analysis | Role/Binding/Subject 全景 |
| 13-rbac-identity-binding-comparison | 身份与绑定对比 |
| 14-rbac-user-group-subjects | user/group/subject 解析 |

**审计方法**：`kubectl get clusterrolebindings,rolebindings -o wide` + 逐 subject 核对——**过度授权（admin 到处挂）是头号发现模式**。

## 3. 日常运维实践

```bash
# RBAC 巡检（只读）
kubectl get clusterrolebindings -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.roleRef.name}{"\n"}{end}'
kubectl auth can-i --list --as=system:serviceaccount:<ns>:<sa>
# 基线核对（PSA label 覆盖）
kubectl get ns -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.labels.kubernetes\.io/pod-security\.enforce}{"\n"}{end}'
```

## 4. 推荐规范

- **RBAC 最小授权**：admin/cluster-admin 绑定逐个审——SA 默认不给 cluster-admin
- **PSA restricted 全覆盖**：ns 级 label 强制（差距审计 P1）
- **凭据治理闭环**：Sealed Secrets（11 章 guides/02）+ 轮换（06 章 guides/07）
- **审计日志**：API audit log 是合规底线（差距审计 P0）

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [10-linux-k8s-security.md](../10-linux-k8s-security.md) ~ [14-rbac-user-group-subjects.md](../14-rbac-user-group-subjects.md) | 五篇编号文档（根目录）+ `assets/evidence/` |
