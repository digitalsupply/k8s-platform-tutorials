# 10 · 固件与启动：BIOS 与 UEFI 的本质区别，以及 MBR 与 GPT 的必然性

> 本章证据：本机（PVE 宿主）实测——AMI UEFI 固件 4.1.29、Intel Xeon Gold 6138、
> NVMe 盘 GPT 分区、ESP 分区（`/boot/efi`）、`shimx64.efi → grubx64.efi → LVM` 启动链。
>
> 这一章回答四个问题：
> **机器从通电到进入系统，固件和引导各自做了什么；BIOS 与 UEFI 到底差在哪；
> 为什么"只支持 BIOS"就必须用 MBR；为什么 UEFI 几乎必然配 GPT，"UEFI 开机"又是什么意思。**
>
> 07 章从 systemd 视角讲"启动耗时"，把 firmware 当作一个黑盒计时项；本章把这个黑盒
> 拆开，讲清固件层的协议差异。排障时若遇到"盘装不上系统""引导丢失""只能识别 2TB"
> 这类问题，根因往往就在这一层。

## 1. 本机实测：一台标准的 UEFI + GPT 机器

先把本机的真实参数列出来，后面所有结论都用它验证：

| 项目 | 本机实测值 |
|---|---|
| 固件厂商 | **American Megatrends Inc. (AMI)**，版本 **4.1.29**，发布日期 2023-10-25 |
| 固件类型 | **UEFI**（`/sys/firmware/efi` 存在，`efivars/` 下有 `Boot0001/Boot0002/BootCurrent/BootOrder` 等标准 UEFI 变量） |
| CPU | Intel Xeon Gold 6138 @ 2.00GHz（x86_64，Skylake-SP，family 6 / model 4） |
| 磁盘 | NVMe SSD，931.5G，**GPT 分区表**（`PTTYPE=gpt`） |
| 分区结构 | `p1` 1007K（保护性 MBR）→ `p2` 1G vfat，挂载 **`/boot/efi`（即 ESP）** → `p3` 930.5G LVM2 |
| 系统 | Proxmox VE（虚拟化宿主机） |
| ESP 内容 | `/boot/efi/EFI/BOOT/`、`/boot/efi/EFI/proxmox/`，含 `shimx64.efi`、`grubx64.efi`、`BOOTx64.efi` |
| 启动项描述 | `BOOTX64.CSV`：`shimx64.efi, proxmox, , This is the boot entry for proxmox` |

一句话：**本机是典型的「AMI UEFI 固件 + GPT 分区 + ESP 引导 + shim→GRUB→LVM」启动链，没有传统 BIOS 的 CSM。**

## 2. 本机的完整启动流程（UEFI 路径）

按时间顺序，从通电到进入系统：

1. **上电 → CPU 复位**。UEFI 固件（AMI 4.1.29）从 CPU 复位向量开始执行。固件本身是存放在主板 SPI Flash 里的一段程序，**不在硬盘上**。

2. **固件初始化（SEC→PEI 阶段）**。固件初始化内存、CPU、芯片组、外设，并加载**内置 UEFI 驱动**。本机用 NVMe 盘，UEFI 固件内置了 NVMe 驱动，所以能直接识别 `nvme0n1`，不需要额外驱动。

3. **读取分区表 → 找 ESP**。固件解析 `nvme0n1` 上的 **GPT**，扫描所有分区，寻找 **ESP（EFI System Partition）**——类型 GUID 为 `C12A7328-F81F-11D2-BA4B-00AA003E147B` 的分区。本机对应 **`nvme0n1p2`**（1G，vfat，挂载在 `/boot/efi`）。

4. **加载 EFI 引导程序**。按 UEFI 规范，固件先尝试启动 NVRAM 里 `BootOrder` 指定的启动项（本机 `BootCurrent` 指向 proxmox 项）；找不到再走**默认回退路径** `\EFI\BOOT\BOOTx64.efi`。本机两条都有：`/boot/efi/EFI/proxmox/shimx64.efi` 与 `/boot/efi/EFI/BOOT/BOOTx64.efi`。

5. **Shim 阶段**。`shimx64.efi` 是 GRUB 的安全启动引导器（Shim），在 Secure Boot 环境下负责校验并加载 `grubx64.efi`。

6. **GRUB 接管**。`grubx64.efi` 读取 ESP 上的 `grub.cfg`，关键一行：
   ```
   search.fs_uuid 0444de59-... root lvmid/...
   ```
   GRUB 按这个 UUID 在整盘里定位到 **LVM 卷 `pve-root`**，把 `root` 指向它。

7. **加载内核 + initramfs**。GRUB 把 `vmlinuz` 与 `initramfs` 载入内存，通过 `root=` 内核参数传给内核，然后跳转执行内核。

8. **initramfs → systemd**。内核解压 initramfs，挂载真正的根文件系统（LVM 上的 ext4 `pve-root`），移交给 `systemd`，进入 Proxmox VE。

**关键观察**：整条链里**没有任何一步去读硬盘前 512 字节的 MBR 引导代码**。固件是直接按 GPT 分区表找到 ESP、再按文件路径加载 `.efi` 的。这正是 UEFI 启动与 BIOS 启动最本质的差异，也是后面所有结论的起点。

### 2.1 一个极易混淆的点：`/boot` 与 `/boot/efi` 不是一回事

启动链里最容易踩的坑，是把两个都叫 "boot" 的路径当成同一个东西。本机实测它们**在不同分区、装不同内容**：

| 路径 | 实际所在分区 | 装了什么 |
|---|---|---|
| **`/boot/efi`**（ESP） | 独立分区 `nvme0n1p2`（vfat，1G） | **只有 EFI 引导程序**：`shimx64.efi`、`grubx64.efi`、`BOOTx64.efi` 等 `.efi` 文件。**没有内核** |
| **`/boot`**（内核目录） | **LVM 的 `pve-root`**（`findmnt` 验证：`/boot` 来自 `/dev/mapper/pve-root`，ext4） | **内核** `vmlinuz`、`initrd.img`、`grub.cfg`、`config-*`、`System.map` |

两者在启动链中的角色完全不同：

```text
SPI Flash(主板)          ESP /boot/efi (p2)        LVM pve-root (p3)
[UEFI 固件本体]          [只有 .efi 引导程序]       [内核 + initramfs + 根系统]
   │                        │                          │
   │ 固件从这里起跑          │ 固件加载 shim→GRUB        │ GRUB 在这里找 kernel，
   │                        │                          │ 挂载根，进入 PVE
   └── 初始化硬件 ─────────► 加载 BOOTx64.efi ───────► 加载 vmlinuz + initrd
```

**要点**：`/boot/efi`（ESP）只是"门钥匙"，里面只有引导程序；PVE 的本体（内核 + 根文件系统）在 LVM 根分区上，不在 ESP 里。固件根据 ESP 里的引导程序启动，引导程序再根据 LVM 根分区里的内核启动 PVE。

排障提示：若误把内核放进 ESP、或把 ESP 当普通分区格式化，会导致"有引导程序却找不到内核"或"引导直接丢失"——先 `findmnt -T /boot` 和 `findmnt -T /boot/efi` 确认两者各在哪个分区，再排查。

## 3. BIOS 与 UEFI 的本质区别

| 维度 | 传统 BIOS（Legacy） | UEFI |
|---|---|---|
| 代码形态 | 16 位实模式代码，ROM/Flash | 32/64 位，固件本身是一台小型操作系统 |
| 启动时 CPU 模式 | 16 位实模式，依赖中断（INT 10h/13h/19h） | 32/64 位长模式，不依赖 BIOS 中断 |
| 找启动盘的方式 | 读**磁盘前 512 字节的 MBR**，执行里面的引导代码 | 解析**分区表（GPT）**，按 NVRAM 启动项或默认路径加载 ESP 里的 `.efi` |
| 引导代码位置 | **写在 MBR 的 446 字节里** | **写在 ESP 分区里的 `\EFI\BOOT\BOOTx64.efi` 等文件里** |
| 分区表 | 必然 MBR（4 个主分区） | 原生 GPT（128+ 分区，2^64 容量） |
| 容量上限 | 2.2TB（LBA 28 位），后有 48 位 LBA 扩展 | 几乎无上限 |
| 界面 | 无，纯文本 | 可图形化 Setup，支持鼠标 |
| 安全启动 | 无 | 支持 Secure Boot |
| 启动速度 | 慢（跑自检 + 16 位代码） | 快 |

**本质一句话**：
BIOS 把"引导逻辑"**写死在磁盘最开始的 512 字节（MBR）**里，固件只负责"把这段代码搬到内存去跑"；
UEFI 把"引导逻辑"做成磁盘上的**一个文件**（ESP 里的 `.efi`），固件本身能识别文件系统、能加载文件。

## 4. 为什么"只支持 BIOS"的必须用 MBR？

这是问题的核心，分三层拆：

### 4.1 BIOS 的"接力规则"决定了引导代码必须放在 MBR

BIOS 加电自检（POST）后，最后一步是执行**启动盘引导**，做法固定且死板：

> 从第一块硬盘的**第 0 扇区（前 512 字节）**读入内存，检查末尾两字节是不是 `0x55AA`，
> 如果是，就跳过去执行这 512 字节里的代码。

这 512 字节就是 **MBR（Master Boot Record）**，结构如下：

```
[0~445]   引导代码（boot code）      ← BIOS 要执行的部分
[446~509] 分区表（4 条，每条 16 字节）  ← 最多 4 个主分区
[510~511] 0x55 0xAA                  ← 签名，BIOS 靠它判断"这是可启动的"
```

所以 **BIOS 模式必须把引导代码塞进 MBR 的这 446 字节**。这是 BIOS 的协议，BIOS 只认这一处。

### 4.2 分区表就被迫必须是 MBR

MBR 的 446 字节引导代码后面紧跟着 **4 条目的分区表**，这就是传统 MBR 分区方案。BIOS 固件本身**不理解 GPT**——它不会去解析 GPT 的次级分区表头，也不会去找 ESP 分区，更不会去加载 `.efi` 文件。

所以只要走 BIOS 路径，就必须：
- 引导代码在 MBR 里 →
- 分区表用 MBR 结构 →
- 最多 4 个主分区（或 3 主 + 1 扩展分区里挂逻辑分区）。

### 4.3 GPT 磁盘的"保护性 MBR"为什么救不了 BIOS 启动

GPT 磁盘为了兼容老工具，第一个扇区也会写一个**保护性 MBR（Protective MBR）**，但它的作用只是声明"整块盘是一个分区"，里面**没有真正的引导代码**，也没有可供 BIOS 接力的有效 `0x55AA` 启动签名。BIOS 即使读到它，也没有东西可执行。真正的 GPT 引导逻辑在 ESP 分区的 `.efi` 文件里，而 BIOS 根本不知道"ESP"和"文件"是什么。

**结论**：**"只支持 BIOS"这个限定，直接锁死了引导代码必须在 MBR 的 446 字节里，而那里天生就是 MBR 分区表的位置，于是分区方案只能是 MBR。**这是协议耦合，不是厂商偷懒。

## 5. 为什么有的称呼"UEFI 开机"？

这是**术语历史遗留 + 大众口语**造成的，从三个层面看：

1. **"BIOS"一词被泛化了**。从 IBM PC 时代起，大众就把"开机时按的那个固件设置界面"叫"BIOS"（更确切叫 BIOS Setup / CMOS Setup）。UEFI 出现后，设置界面还在，大众继续叫"进 BIOS 设置"，其实按到的是 **UEFI Setup**。厂商也没刻意纠正，导致"UEFI BIOS"这种混合说法泛滥。

2. **为了区分两种启动模式**。UEFI 普及后，主板上同时存在两种启动方式，必须分名字：
   - **Legacy / 传统 BIOS 模式 / CSM（Compatibility Support Module）**：走 MBR + BIOS 中断的老路。
   - **UEFI 模式**：走 GPT + ESP + `.efi` 的新路。

   于是大家把"用 UEFI 固件启动"简称为 **"UEFI 开机"**，与"传统 BIOS 开机"对应。本机在固件层面**只有 UEFI 变量、没有 CSM 痕迹**（efivars 全是标准 UEFI GUID，启动走 ESP），所以本机开机就是标准的"UEFI 开机"。

3. **规范地说，UEFI 不是 BIOS**。UEFI 是"统一可扩展固件接口"，它取代了 BIOS 的职能，但实现完全不同（是操作系统级的固件环境，不是 16 位中断式 BIOS）。所以严格讲"UEFI BIOS"不严谨，正确说法是 **UEFI 固件** 与传统 **BIOS** 二选一。

**小结**：所谓"UEFI 开机"，就是**用 UEFI 固件、走 ESP 引导的启动方式**，与"传统 BIOS 开机"相对。本机正是如此。

## 6. UEFI 与 GPT 的关系

"UEFI 必须 GPT"这个说法在实践中基本成立，原因如下：

### 6.1 为什么 UEFI 天然配 GPT

- **ESP 依赖 GPT**：UEFI 的启动逻辑是"找 ESP → 加载 `.efi`"，而 ESP 是 GPT 体系里的一种**特殊分区类型（GUID `C12A7328-...`）**。MBR 没有"分区类型 GUID"这个概念，无法定义 ESP。
- **容量与分区数**：GPT 支持 128+ 分区、2^64 字节容量，匹配现代大容量盘和本机这种"一块盘上跑十几个虚拟机磁盘"的虚拟化场景。本机 `nvme0n1p3` 的 LVM 里挂了 20+ 个逻辑卷，GPT 轻松承载。
- **固件原生支持**：UEFI 固件原生解析 GPT；安全启动（Secure Boot）整个体系都建立在 UEFI + GPT + ESP 之上。

### 6.2 严格说有个例外

技术上 UEFI **也能**从 MBR 启动——通过主板的 **CSM（兼容支持模块）**，UEFI 固件去模拟传统 BIOS 行为，读 MBR 引导代码。但这是"退回到 BIOS 兼容模式"，不是纯粹的 UEFI。**纯净的、开启 Secure Boot 的 UEFI 启动，实际上就是 GPT + ESP**，所以实践中"UEFI 必须 GPT"基本成立。

### 6.3 本机的印证

| 验证点 | 本机实测 |
|---|---|
| 分区表 | `nvme0n1` 的 `PTTYPE=gpt` ✓ |
| ESP 分区 | `nvme0n1p2` 是 vfat、挂载在 `/boot/efi` ✓ |
| EFI 引导文件 | `/boot/efi/EFI/proxmox/shimx64.efi` + `grubx64.efi` ✓ |
| UEFI 变量 | efivars 里有 `Boot0001/Boot0002/BootCurrent/BootOrder` ✓ |
| 固件 | AMI UEFI 4.1.29，Xeon Gold 6138（原生 UEFI，无需 CSM）✓ |

**本机就是"UEFI + GPT + ESP"这套组合的教科书式实例。**

## 7. 一图串起两个问题

```text
            ┌─ 传统 BIOS 启动路径 ─────────────────────────────┐
  上电 ─────►│ 固件只认"前512字节 MBR"                         │
            │   MBR[446B 引导代码 | 64B 分区表 | 55AA]          │
            │   → 必须 MBR（协议锁死：引导代码与分区表同空间）    │
            └──────────────────────────────────────────────────┘
            │
            │  本机走的是下面这条（无 CSM）
            ▼
            ┌─ UEFI 启动路径（本机）─────────────────────────────┐
  上电 ─────►│ AMI UEFI 4.1.29 初始化 → 解析 GPT → 找 ESP        │
            │   ESP(nvme0n1p2, /boot/efi) 里的 .efi 文件         │
            │   → 必然 GPT（ESP 是 GPT 分区类型，固件原生解析）   │
            │   shimx64.efi → grubx64.efi → LVM(pve-root)        │
            └──────────────────────────────────────────────────┘
```

## 8. 速查结论

- **BIOS 必须 MBR**：BIOS 的启动协议是"执行磁盘前 512 字节（MBR）里的引导代码"，引导代码的位置和 MBR 分区表是同一块物理空间，协议锁死，分区只能是 MBR。
- **UEFI 必须 GPT**：UEFI 的启动协议是"解析 GPT → 找 ESP → 加载 `.efi` 文件"，这套逻辑依赖 GPT 的分区类型 GUID 和文件系统，MBR 无法承载 ESP 和文件式引导。
- **"UEFI 开机"**：相对于"传统 BIOS 开机"的叫法，指用 UEFI 固件、走 ESP 引导的启动方式；"BIOS"一词在口语里被泛化，所以产生了这个称呼。
- **本机**（AMI UEFI 4.1.29 / Xeon Gold 6138 / GPT / NVMe ESP / shim→GRUB→LVM）完整走 UEFI 路径，无任何 BIOS/CSM 成分。

## 9. 排障映射

| 现象 | 可能根因（固件/引导层） |
|---|---|
| 装系统时整盘识别不到、只认前 2TB | BIOS 模式 + MBR 的 LBA 限制，或 CSM 关闭后未用 UEFI 安装 |
| UEFI 装完开机进 BIOS/无引导 | ESP 缺失或 `\EFI\BOOT\BOOTx64.efi` 不在标准回退路径，或 BootOrder 未设置 |
| 装了系统却不认盘 | 固件启动模式（Legacy vs UEFI）与分区表（MBR vs GPT）不匹配 |
| Secure Boot 报错 | shim 未签名或未 enroll 密钥，需用 Shim + 签名 GRUB |
| PVE 启动 3 分钟 | firmware 阶段（硬件/BIOS 初始化），非 Linux 慢，见 [07 systemd 与启动](07-systemd-boot.md) |

## 10. 相关章节

- [07 systemd 与启动流程](07-systemd-boot.md)：从 systemd 视角看启动耗时，把 firmware 当计时黑盒。
- [12 Proxmox 10-kvm-qemu-virtio-cloud-boot](../12-proxmox-pve/10-kvm-qemu-virtio-cloud-boot.md)：虚拟化层 UEFI/Secure Boot/PXE/initramfs 缺驱动。
- [03 文件系统与存储](03-filesystem-storage.md)：LVM、分区、文件系统在固件之后如何被挂载。
