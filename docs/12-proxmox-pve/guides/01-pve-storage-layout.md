# 01 · PVE 存储布局：VG、LVM-thin 与虚拟机磁盘位置

> **主题**：Proxmox VE 的存储栈（VG→thin pool→VM 磁盘块设备）、容量甜点分析
> **实测**：2026-11-06/07 历史实测（B 级，主机 teacher 931.5G NVMe）；2026-12-09 PVE 复核（A 级）
> **原篇索引**：见 §4

---

## 1. 概念：PVE 存储栈四层

```text
物理盘（NVMe 931.5G）
  → VG（pve：整盘一个卷组）
    → 两个 thin pool：local（ext4 目录存储）+ local-lvm（LVM-thin VM 磁盘）
      → VM 磁盘 = /dev/pve/vm-<vmid>-disk-0（块设备，QEMU 直接打开）
```

**关键认知**（pve-vm-disk-location 结论）：**虚拟机磁盘不是 `/` 下的文件，而是 `/dev/pve/vm-*` 块设备**——`df` 看不到 VM 磁盘占用（它在 VG 里），`lvs`/`pvesm` 才看得到。

## 2. 本集群容量现状（2026-12-09 实测）

| 项 | 值 |
|---|---|
| local（dir） | 29.8% |
| local-lvm（lvmthin） | **62.5%** |
| VM 总数 | 19（K8s 六节点 + ceph 三节点 + 业务/测试） |

**容量甜点分析**（pve-vg-thinpool）：thin pool 的"表观容量 vs 实际占用"差 = 可超分空间；**thin pool 满 = 所有 VM 写盘失败**（超分的代价）——水位监控看 thin pool 的 actual%，不是表观。

## 3. 日常运维实践（只读）

```bash
ssh root@<pve> 'pvs; vgs; lvs'          # 存储栈全貌
ssh root@<pve> 'pvesm status'           # PVE 存储后端
ssh root@<pve> 'df -h /'                # 根分区（ISO/template 在这）
ssh root@<pve> 'qm list'                # VM 清单
# thin pool 实际占用
ssh root@<pve> 'lvs -o lv_name,lv_size,data_percent /dev/pve/local-lvm'
```

## 4. 推荐规范

- **thin pool 水位 <75%**：超分是特性不是许可——满池 = 全 VM 故障
- **VM 磁盘走 local-lvm**：ISO/模板/备份走 local（目录）——两类负载分离
- **容量规划按 VM 增量**：每 VM 磁盘增长趋势进巡检（`lvs` 序列）
- **备份独立于 thin pool**：VM 备份别放同一 thin pool（池满时无备份可用）

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [pve-vg-thinpool-analysis-2026-11-06.md](../notes/pve-vg-thinpool-analysis-2026-11-06.md) | VG/LVM-thin 布局与容量甜点 |
| [pve-vm-disk-location-2026-11-07.md](../notes/pve-vm-disk-location-2026-11-07.md) | VM 磁盘块设备位置解析 |
| [pve-lvm-storage-guide-2026-11-07.md](../notes/pve-lvm-storage-guide-2026-11-07.md) | LVM 存储指南 |
