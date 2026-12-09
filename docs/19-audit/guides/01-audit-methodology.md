# 01 · 仓库审计：方法、发现与修复闭环

> **主题**：全仓库审计（静态检查+并行深读+活环境复核）、发现分级、修复日志
> **实测**：2026-11-11 审计（B 级）：19 分类、886 文件、约 12.2 万行 Markdown
> **原篇索引**：见 §4

---

## 1. 概念：审计方法四件套

```text
静态检查（py_compile/yaml/bash -n/链接/围栏）
  + 8 组并行逐文件深读
  + 活环境只读实测复核（数字对机器）
  → findings/（逐条明细）+ assets/ground-truth.md（实测基准）
```

**审计与重构的关系**：本次 20 章 guides 重构的直接输入——g6（PV 数字）、g8（速查数字）等发现已回改。

## 2. 发现分级与修复闭环（fix-log）

```text
发现（findings/）→ 分级（P0/P1/P2）→ 修复（fix-log 逐条）→ 验证（数字对机器）
```

**修复纪律**：每条修复有证据（改了什么、为什么）；**冲突不擅自裁决**（如历史快照 vs 现状——标注而非覆盖）。

## 3. 审计专项索引

| 专项 | 内容 |
|---|---|
| alert-rules 三篇 | 告警规则准确性/覆盖/P0 修复（2026-11-13） |
| gitops-coverage | GitOps 覆盖复审计 |
| credentials-and-pipeline-flow | 凭据与流水线安全 |
| security-hardening | 安全加固 |
| opencode-creds-analysis | 工具凭据分析 |

## 4. 推荐规范

- **审计季度化**：仓库/集群季度审计——发现分级进 backlog
- **数字对机器**：文档里每个数字可追溯（g8 教训，全仓库已执行）
- **修复留痕**：fix-log 逐条——不回改历史（历史快照保留+标注）

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [audit-report.md](../audit-report.md) | 审计总报告 |
| [fix-log.md](../fix-log.md) | 修复日志 |
| [alert-rules 三篇](../alert-rules-accuracy-review-20261113.md) / [gitops-coverage](../gitops-coverage-20261112.md) / [credentials](../credentials-and-pipeline-flow-20261112.md) / [security-hardening](../security-hardening-20261112.md) / [opencode-creds](../opencode-creds-analysis.md) | 各专项 |
| [findings/](../findings/) | 逐条明细（g1~g8+） |
