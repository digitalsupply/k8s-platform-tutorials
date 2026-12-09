# 01 · Linux 实战案例：内存分析、磁盘扩容与应用清理

> **主题**：本环境 Linux 节点运维三案例——内存分析、worker 磁盘扩容、应用下线清理
> **实测**：2026-10~11 历史实测（B 级）
> **原篇索引**：见 §4

---

## 1. 案例 1：m01 内存分析（memory-analysis-m01）

**背景**：m01（control-plane）内存吃紧排查。

**结论要点**（详见原篇）：
- 内存去向拆解：K8s 系统组件 vs 业务 Pod vs buff/cache
- **buff/cache 可回收**——`free` 的 available 比 free 更有参考价值
- control-plane 节点跑业务（本环境共生架构）的内存代价——生产规范：cp 节点只跑系统组件

## 2. 案例 2：worker 磁盘扩容（worker-disk-expansion-20261028）

**背景**：worker 节点根盘 92% 水位告警（同 m01 现状）。

**扩容实录**（PVE 侧）：VM 磁盘扩容 → 节点内 `growpart` + `xfs_growfs`/`resize2fs` 在线扩——**不重启扩容**的关键步骤：

```bash
# PVE 侧（先扩 VM 磁盘）
qm resize <vmid> scsi0 +20G
# 节点内
growpart /dev/sda 1          # 扩分区表
resize2fs /dev/sda1          # 扩文件系统（xfs 用 xfs_growfs）
df -h /                      # 验证
```

## 3. 案例 3：应用下线清理（app-removal-record）

**清理纪律**：下线应用 = 资源全链路清理（Pod/Service/Secret/PVC/证书/DNS）——**PVC 与证书最易漏**（PVC 残留 = RBD 镜像泄漏，见 06 章 guides/03）。

## 4. 推荐规范

- **节点磁盘水位 <80%**：扩容或清理二选一，别等满
- **cp 节点隔离**：共生实验环境可接受，生产必须隔离
- **扩容走 PVE + 在线文件系统扩**：不停机
- **下线清单化**：PVC/证书/ConfigMap 逐项打勾

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [memory-analysis-m01.md](../notes/memory-analysis-m01.md) | m01 内存去向拆解 |
| [worker-disk-expansion-20261028.md](../notes/worker-disk-expansion-20261028.md) | worker 磁盘在线扩容实录 |
| [app-removal-record.md](../notes/app-removal-record.md) | 应用下线清理记录 |
