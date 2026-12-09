# 01 · 面试速查知识集成：十五域索引与验证矩阵

> **主题**：面试速查 16 篇笔记（linux→network→cloud-native→storage→k8s→virtualization→iac→cicd→observability→irreversibles→middleware→sre→security→logging→network-troubleshooting）的知识集成索引
> **实测**：验证矩阵（00-verification-matrix）保证"数字对得上机器"
> **原篇索引**：见 §3

---

## 1. 知识地图（十五域）

```text
01 linux → 02 network → 03 cloud-native → 04 storage → 05 kubernetes
→ 06 virtualization-boot → 07 iac-gitops → 08 cicd-release → 09 observability
→ 10 irreversibles → 11 middleware-os → 12 sre → 13 security → 14 logging → 15 network-troubleshooting
```

**每篇一句话**（详见各篇）：
- 04 storage：数字以 06 章 guides 为准（19 章审计教训：速查数字必须对得上机器）
- 10 irreversibles：三个不可逆（09 章 guides/02 详解）
- 12 sre：巡检/事故/复盘方法论（09 章 guides/01）

## 2. 验证矩阵（00-verification-matrix）

**原则**：速查表里每个数字都能在 current-state / assets 里找到出处——面试被追问"哪来的"要答得出。**已修复项**：88 GiB 等历史快照数字已改引用（19 章 g8 审计修复）。

## 3. 与各章 guides 的对应

| 速查域 | 深读指南 |
|---|---|
| 04 storage | 06 章 guides/01~03 |
| 05 kubernetes | 01 章 guides/01~03 |
| 06 virtualization | 12 章 guides/03 |
| 07 iac-gitops | 11 章 guides/01、03 |
| 08 cicd-release | 10 章 guides/01、02 |
| 09 observability | 04 章 guides/01~05 |
| 15 network-troubleshooting | 07 章 guides/01~03 |

## 4. 原篇索引

| 原篇 | 主题 |
|---|---|
| [00-verification-matrix.md](../00-verification-matrix.md) ~ [15-network-troubleshooting.md](../15-network-troubleshooting.md) | 16 篇速查（根目录编号文档）+ `labs/` + `assets/evidence/` |
