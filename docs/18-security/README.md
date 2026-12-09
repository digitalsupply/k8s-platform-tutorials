# 18 · Linux / Kubernetes / 云原生安全

> 本章解决：安全八域检查项（提权/认证/审计/补丁/基线/供应链/工作负载/零信任）+ RBAC 专项审计。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
安全八域（10-linux-k8s-security）   guides/01
   ├─ RBAC 专项审计（11~14）        guides/01 §2
   └─ 供应链安全（SBOM/Cosign/SLSA） guides/02
```

## guides 索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-security-overview.md](guides/01-security-overview.md) | 八域检查项、RBAC 审计方法、巡检命令 | 10~14 五篇编号文档 + assets/evidence |
| [02-supply-chain-security.md](guides/02-supply-chain-security.md) | SBOM/Cosign/SLSA/Kyverno/Falco 概念与落地顺序 | Harbor Trivy 实测（B 级）；签名/Kyverno/Falco 集群内无（如实） |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 基线 | Rocky 9.6 / Ubuntu 22.04.5、K8s v1.35.9 |
| RBAC | SA/RBAC 全量审计已完成（过度授权发现进 fix-log） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | admin/cluster-admin 到处挂 = 过度授权头号模式 | [01](guides/01-security-overview.md) §2 |
| 2 | PSA restricted 未全覆盖（差距审计 P1） | [01](guides/01-security-overview.md) §4 |

## 原始资料

`assets/evidence/`（k8s-security.txt、linux-baseline.txt 等实测证据）
