# 05 · Linux 基础到实战：内核、进程、内存与系统运维

> 本章解决：Linux 内核/用户态/文件系统/权限/进程/内存/systemd 基础教程 + 本环境节点运维实战案例。
> 配套：根目录 `01-kernel` ~ `10-firmware-bios-uefi` 十一篇编号教程（基础层）+ `labs/`（实验）+ `guides/`（实战整合）。

---

## 本章知识地图

```text
Linux 基础教程（根目录 01~10 编号文档）
   ├─ guides/01 实战案例（内存/扩容/清理）
   └─ labs/ 配套实验
```

## guides 实战索引

| guide | 主题 | 覆盖的 notes |
|---|---|---|
| [01-linux-ops-cases.md](guides/01-linux-ops-cases.md) | m01 内存分析、worker 磁盘在线扩容、应用下线清理纪律 | memory-analysis-m01、worker-disk-expansion、app-removal-record |

## 基础教程索引（根目录编号文档）

| 文档 | 主题 |
|---|---|
| [01-kernel.md](01-kernel.md) | 内核基础 |
| [02-userspace.md](02-userspace.md) | 用户态 |
| [03-filesystem-storage.md](03-filesystem-storage.md) | 文件系统与存储（06 章存储的 Linux 基础） |
| [04-permissions-ugo-to-capabilities.md](04-permissions-ugo-to-capabilities.md) | 权限：ugo 到 capabilities |
| [05-processes.md](05-processes.md) | 进程 |
| [06-memory.md](06-memory.md) | 内存（含 buff/cache 语义） |
| [07-systemd-boot.md](07-systemd-boot.md) | systemd 与启动 |
| [08-kernel-params-limits.md](08-kernel-params-limits.md) | 内核参数与限制 |
| [09-case-studies.md](09-case-studies.md) | 案例研究 |
| [10-firmware-bios-uefi.md](10-firmware-bios-uefi.md) | 固件/BIOS/UEFI |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 节点 OS | Ubuntu 22.04.5（master/worker）、Rocky 9.6（m01） |
| 磁盘水位 | m01 92%（偏紧，扩容/清理案例见 guides/01） |
| 内核 | 6.8（PVE host）/ 各节点发行版内核 |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | `free` 的 free 不代表可用——看 available（buff/cache 可回收） | 根目录 06-memory |
| 2 | 磁盘扩容不改分区表/文件系统 = 白扩（growpart + resize2fs） | [01](guides/01-linux-ops-cases.md) §2 |
| 3 | 应用下线漏 PVC/证书 = 资源泄漏 | [01](guides/01-linux-ops-cases.md) §3 |

## 原始资料

`notes/` 3 篇全保留（内存分析、磁盘扩容、应用清理）；根目录 11 篇教程与 `labs/`、`assets/evidence/` 为基础层与实验层。
