# 03 · KVM/QEMU 虚拟化基础：virtio、云主机与引导

> **主题**：虚拟机底层（KVM/QEMU、virtio 驱动、云主机 vs 物理机、cloud-init 引导链）
> **实测**：本环境实测（assets/kvm-cloud-boot/）
> **原篇索引**：见 §4

---

## 1. 概念：KVM/QEMU 分工

```text
KVM（内核模块）：把 VM 变成"特殊的进程"——CPU 虚拟化（VT-x）， guest 当宿主进程调度
QEMU（用户态）：模拟设备（磁盘/网卡/显卡）——VM 的"主板"
virtio：半虚拟化驱动——guest 主动配合，绕过纯模拟的性能损耗（virtio-blk/virtio-net）
```

**云主机 vs 物理机**：云主机 = QEMU 进程（可迁移/快照/销毁）；物理机 = 真实硬件。**169.254.169.254（IMDS）**：云 metadata 服务——K8s/云厂商靠它给实例注入信息。

## 2. 引导链（assets/kvm-cloud-boot 实测）

```text
UEFI/BIOS → bootloader（grub） → kernel + initramfs → systemd
cloud-init 在 initramfs 早期介入：改网络/用户/SSH——"首启魔法"
```

**Packer 金镜像**：build 一次 → 批量 deploy——镜像与声明分离（guides/02 的方法论）。

## 3. 本环境实践

- 所有 VM（K8s 六节点 + ceph 三节点 + 业务）跑在 teacher 的 KVM 上
- UEFI + virtio 磁盘/网卡为标准配置（openEuler/Ubuntu 模板）
- cloud-init 注入 IP/用户——批量部署链路（guides/02）

## 4. 推荐规范

- **virtio 三件套**：磁盘/网卡/ balloon 全 virtio——纯模拟设备只留给安装兼容场景
- **UEFI 统一**：新 VM 全 UEFI（Secure Boot 可选）——legacy BIOS 逐步淘汰
- **cloud-init 幂等**：user-data 可重复执行不炸——验证方法：二次注入不报错
- **快照 ≠ 备份**：快照在同一存储（thin pool 满一起完蛋）——备份独立存放

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [10-kvm-qemu-virtio-cloud-boot.md](../10-kvm-qemu-virtio-cloud-boot.md) | KVM/QEMU/virtio/cloud-init/引导链详解（根目录文档） |
| [assets/kvm-cloud-boot/](../assets/kvm-cloud-boot/) | 引导链实测证据 |
