# 12 · Proxmox VE 与虚拟化：存储、批量部署与 KVM

> 本章解决：PVE 存储栈（VG/LVM-thin/VM 磁盘位置）、openEuler 批量部署全链路、KVM/virtio/cloud-init 虚拟化基础。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
PVE 存储布局            guides/01
   ├─ 批量 VM 部署       guides/02
   ├─ KVM/virtio 基础    guides/03
   └─ Packer/生命周期    guides/04
根目录 10-kvm 教程 + iac/（IaC 六篇）+ labs/
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-pve-storage-layout.md](guides/01-pve-storage-layout.md) | VG/LVM-thin 四层栈、VM 磁盘块设备位置、容量甜点 | pve-vg-thinpool、pve-vm-disk-location、pve-lvm-storage-guide |
| [02-batch-vm-deploy.md](guides/02-batch-vm-deploy.md) | Terraform+cloud-init+Ansible 三层批量链路、金镜像方法论 | openeuler-batch-deploy、vm-110-115-archive、xceuler-readme、iac/ |
| [03-kvm-virtio-fundamentals.md](guides/03-kvm-virtio-fundamentals.md) | KVM/QEMU 分工、virtio、引导链与 cloud-init | 10-kvm-qemu-virtio-cloud-boot（根目录文档） |
| [04-packer-infra-lifecycle.md](guides/04-packer-infra-lifecycle.md) | Packer 金镜像概念、基础设施生命周期四段（构建/部署/配置/退役） | Packer 集群内无（如实）；生命周期更新段最弱为实测 |

## 真实集群概览（2026-12-09 实测）

| 项 | 值 |
|---|---|
| PVE | `teacher`（192.168.67.156），8.4.13，931.5G NVMe |
| 存储 | local 29.8%、**local-lvm 62.5%**（thin pool 水位 <75%） |
| VM | 19 个（K8s 六节点 + ceph 三节点 running） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | VM 磁盘不是文件——是 /dev/pve/vm-* 块设备（df 看不到） | [01](guides/01-pve-storage-layout.md) §1 |
| 2 | thin pool 满 = 所有 VM 写盘失败（超分代价） | [01](guides/01-pve-storage-layout.md) §4 |
| 3 | cloud-init 只做出声明基座，持续配置走 Ansible | [02](guides/02-batch-vm-deploy.md) §5 |
| 4 | 快照 ≠ 备份（同池一起完蛋） | [03](guides/03-kvm-virtio-fundamentals.md) §4 |
| 5 | 单台 PVE 承载全部 K8s+Ceph：坏内存 MCE → 宿主卡死 15.5h → 全集群/监控一起停 | [PVE 复盘](notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md)、[Pod 异常复盘](../09-incidents-and-readiness/notes/chaos-mesh-pod-anomaly-20261230.md) |

## 资产与原始资料

- **资产**：`assets/kvm-cloud-boot/`、`assets/iac/`、`assets/xceuler/`（引导/IaC 证据）
- **原始资料**：`notes/` 7 篇全保留（含 2026-12-30 [PVE 宿主机意外重启复盘](notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md)）；根目录 `10-kvm-qemu-virtio-cloud-boot.md`；`iac/` 六篇 + labs（IaC 实战层）
