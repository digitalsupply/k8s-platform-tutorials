# 02 · 三个「不可逆」：操作、状态与决策

> **主题**：三类不可逆的识别与防护——面试与工程实践都值钱的判断力
> **实测**：本环境实测证据（assets/three-irreversibles/）
> **原篇索引**：见 §4

---

## 1. 概念：为什么"不可逆"值得专章

运维事故的分水岭不是技术难度，而是**有没有在不可逆的点上踩住**。三类不可逆：

```text
不可逆操作：rm -rf / mkfs / dd / wipefs / drop database / kubectl delete ns
不可逆状态：XFS 不能缩 / LVM 缩容可能损数据 / etcd 恢复回退全集群 / 证书签发无法撤回
不可逆决策：分区方案 / CIDR / 命名规范 / 云区域
```

## 2. 防护机制（每类对应）

| 类别 | 防护 |
|---|---|
| 操作 | 先备份、先 dry-run、`--dry-run=server`（K8s 侧）、高危命令双人复核 |
| 状态 | 扩前确认缩回路径；etcd 恢复前快照留档；证书轮换双轨（新旧并存期） |
| 决策 | 设计阶段评审——事后无法补救，只能绕行 |

## 3. 本环境实测对应

| 不可逆点 | 本环境案例 |
|---|---|
| etcd 恢复回退状态 | 00 章 guides/02（恢复=回退到快照点，之后的变更丢失） |
| XFS 不能缩 | 05 章 guides/01（磁盘只扩不缩） |
| kubectl delete ns | PVC/RBAC 级联删——06 章 guides/03 的 Released 泄漏即此 |
| 集群 CIDR | 02 章 guides/01（Pod CIDR 规划） |

## 4. 推荐规范

- **命令分级**：把命令按可逆性分级——不可逆的进"变更单"流程（备份+dry-run+复核）
- **状态评估进 runbook**：缩容/迁移/恢复前先问"回得去吗"
- **决策评审**：CIDR/分区/命名这类设计决策写进设计文档——口头共识会丢

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [10-three-irreversibles.md](../10-three-irreversibles.md) | 三类不可逆详解与实测（根目录文档） |
| [assets/three-irreversibles/](../assets/three-irreversibles/) | 实测证据 |
