# 19 · 仓库与集群审计

> 本章解决：全仓库审计方法（静态+并行深读+活环境复核）、发现分级、修复闭环。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## guides 索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-audit-methodology.md](guides/01-audit-methodology.md) | 审计四件套、发现分级闭环、专项索引 | audit-report、fix-log、alert-rules 三篇、gitops-coverage、credentials、security-hardening、opencode-creds |

## 审计专项索引

| 专项 | 内容 |
|---|---|
| alert-rules（2026-11-13） | 准确性/覆盖/P0 修复 |
| gitops-coverage（11-12） | GitOps 覆盖复审计 |
| credentials-and-pipeline-flow（11-12） | 凭据与流水线安全 |
| security-hardening（11-12） | 安全加固 |
| opencode-creds-analysis | 工具凭据分析 |
| findings/ | 逐条明细（g1~g8+） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 文档数字必须可追溯（g8 教训——速查数字对机器） | [01](guides/01-audit-methodology.md) §4 |
| 2 | 冲突不擅自裁决——历史快照保留+标注 | [01](guides/01-audit-methodology.md) §4 |
