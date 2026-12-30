# PVE 宿主机意外重启复盘：内存不可纠正 ECC → 致命 MCE → 自动 warm reset（2026-12-29/30）

> 主机：`teacher`（Proxmox VE 节点，Inspur SA5212M5，2× Xeon Gold 6138）
> 事件：2026-12-29 17:19 / 17:25 两次内核 panic 重启；随后一次启动卡在 `Loading initial ramdisk ...` 约 15.5 小时，2026-12-30 09:08 由人工到 BMC 断电重上电恢复。
> 结论先行：**不是人为重启、不是正常重启、不是看门狗误触发；是一根内存条（`CPU1_C1D0`）反复报不可纠正 ECC，引发致命 Machine Check Exception，内核 panic 后平台自动 warm reset。第三次启动同样被同一硬件故障卡死在 early boot。**
> 连锁影响：该宿主承载全部 K8s 6 节点 + Ceph 3 节点，卡死期间全集群与监控停机 15h47m；K8s 侧异常（Chaos Mesh `vw46m` admission 拒绝、`jpfzz` inotify 崩溃等）见 [Chaos Mesh Pod 异常复盘](../../09-incidents-and-readiness/notes/chaos-mesh-pod-anomaly-20261230.md)。

---

## 1. 现象

1. 12-29 17:19 前后主机毫无征兆地重启：VM 全部掉线，SSH 断连；重启后 17:23 左右 VM 121~124 被自动拉起，看似"正常重启"。
2. 17:25 再次重启；这次启动**卡死在 `Loading initial ramdisk ...`**，KVM 控制台无任何后续输出，机器僵死 15.5 小时。
3. 期间无任何 `reboot`/`shutdown` 记录（无 cron、无维护窗口、无登录操作），排查时只能到 BMC 手动断电重上电（12-30 09:08）才恢复。
4. 疑问焦点：这次重启到底是谁触发的？为什么前两次能起来、第三次卡 ramdisk？

## 2. 主机环境

| 项 | 值 |
|---|---|
| 角色 | Proxmox VE 节点（hostname `teacher`），无集群（standalone） |
| 内核 | 6.8.12-15-pve（PMX 6.8.12-15, 2025-09-12） |
| 整机 | Inspur SA5212M5 / YZMB-00882-104，BIOS 4.1.29（2023-10-25），AMI ALASKA ACPI |
| CPU | 2× Intel Xeon Gold 6138（Skylake-SP，2S×20C×2T=80 threads，microcode 0x02007006） |
| 内存 | 4× 16GB Hynix `HMA42GR7MFR4N-TF` DDR4-2133 Registered/Rank2：`CPU0_CH0_DIMM0`、`CPU0_CH1_DIMM0`、`CPU1_CH0_DIMM0`、`CPU1_CH1_DIMM0`（其余槽位空） |
| BMC | Inspur BMC，IPMI 2.0，FW 4.29（BMC 时钟比主机慢约 15 秒，见 §4.2） |

## 3. 系统记录与痕迹（证据清单）

### 3.1 journald 多启动记录（`journalctl --list-boots`）

```
-2  02b05f92…  Fri 2026-11-20 15:53:41 → Tue 2026-12-29 17:19:03   ← 39 天 uptime，末行 17:19:03 sshd 噪声后戛然而止
-1  e6861f8f…  Tue 2026-12-29 17:22:36 → Tue 2026-12-29 17:24:58   ← 17:19 重启后的启动，约 2 分钟（17:25 再次 panic）
 0  a42f1394…  Wed 2026-12-30 09:12:01 → still running            ← 人工上电后的当前启动
```

关键事实：**boot -2 的最后一条日志是 17:19:03 的 sshd 连接噪声，没有任何关机流程日志**（无 `systemd` shutdown、无 `pve-guests` stop、无 `reboot`/`power` 记录）——排除人为/正常重启，符合 panic 猝死。且 boot -2 内核日志中**没有出现 MCE 文本**：panic 时 printk 走控制台，journald 已来不及落盘，证据只能从 pstore 取。

### 3.2 pstore / ERST panic 现场（决定性证据）

`/var/lib/systemd/pstore/`（内核 panic 前通过 ACPI ERST 持久化）：

```
/var/lib/systemd/pstore/7724653154649/dmesg-erst-*      ← 12-29 17:19 的 panic（Panic#1）
/var/lib/systemd/pstore/7724654619233/dmesg-erst-*      ← 12-29 17:25 的 panic（Panic#2）
```

**Panic#1（12-29 17:19:26，CST）：**

```
<3>[3374755.823241] mce: Erratum detected, disable fast string copy instructions.
<3>[3374755.823258] {1}[Hardware Error]: Hardware error from APEI Generic Hardware Error Source: 1
<3>[3374755.823265] {1}[Hardware Error]: event severity: recoverable
<3>[3374755.823277] {1}[Hardware Error]:   section_type: general processor error
<3>[3374755.823284] {1}[Hardware Error]:   error_type: 0x01
<3>[3374755.823287] {1}[Hardware Error]:   cache error
<0>[3374759.646128] mce: [Hardware Error]: CPU 71: Machine Check Exception: f Bank 1: bd80000000100134
<0>[3374759.646135] mce: [Hardware Error]: RIP 10:<ffffffffafd507ca> {update_load_avg+0x1a/0x830}
<0>[3374759.646154] mce: [Hardware Error]: TSC 19f0a8cec567b8 ADDR 105f9b4d00 MISC 86 PPIN 6749a169a9e60725
<0>[3374759.646159] mce: [Hardware Error]: PROCESSOR 0:50654 TIME 1798535966 SOCKET 1 APIC 63 microcode 2007006
<0>[3374759.648776] mce: [Hardware Error]: Machine check: Data load in unrecoverable area of kernel
<0>[3374759.648779] Kernel panic - not syncing: Fatal local machine check
```

**Panic#2（12-29 17:25:07，CST）：**

```
<4>[  171.940790] mce: MCE records pool full!
   （连续 7 次 pool full —— 短时间内错误爆发，MCi_STATUS.OVER=1）
<0>[  171.940875] mce: [Hardware Error]: CPU 20: Machine Check Exception: 5 Bank 7: f20a22c000200400
<0>[  171.940881] mce: [Hardware Error]: RIP !INEXACT! 10:<ffffffffa515cfce> {intel_idle_ibrs+0x8e/0x120}
<0>[  171.940898] mce: [Hardware Error]: PROCESSOR 0:50654 TIME 1798536307 SOCKET 1 APIC 40 microcode 2007006
<0>[  171.943511] mce: [Hardware Error]: Machine check: Processor context corrupt
<0>[  171.943513] Kernel panic - not syncing: Fatal machine check
<0>[  173.036268] Shutting down cpus with NMI
```

两次 panic 都由内核自己判定为 **Fatal**（不可恢复），且 CPU 71 / CPU 20 均属 **SOCKET 1**（APIC 63 / 40）。

### 3.3 BMC SEL（`ipmitool sel elist`，记录 ID 0x7d4 起）

```
7d4 | 11/20/2026 03:46:58 PM | Memory CPU1_C1D0     | Uncorrectable ECC          | Asserted   ┐ 同一根内存
7d5 | 11/20/2026 03:47:24 PM | Memory CPU1_C1D0     | Uncorrectable ECC          | Asserted   ├ 11-20 已报 3 次
7d6 | 11/20/2026 03:50:23 PM | Memory CPU1_C1D0     | Uncorrectable ECC          | Asserted   ┘
7d7 | 11/20/2026 03:50:28 PM | System Boot Initiated | Initiated by warm reset    ← 11-20 也自动复位过一次
7de | 12/29/2026 05:19:15 PM | Memory CPU1_C1D0     | Uncorrectable ECC          | Asserted   ┐
7df | 12/29/2026 05:19:47 PM | System Boot Initiated | Initiated by warm reset    ├ 本次事件
7e5 | 12/29/2026 05:25:37 PM | System Boot Initiated | Initiated by warm reset    ┘
7eb | 12/29/2026 05:28:10 PM | System Event         | Undetermined system hardware failure | Asserted
7ec | 12/29/2026 05:30:47 PM | Processor CPU0_Status| Uncorrectable machine check exception | Asserted
7ed | 12/30/2026 09:08:49 AM | System ACPI Power State| Legacy OFF state        ← 人工断电
7ee | 12/30/2026 09:08:49 AM | Processor CPU0_Status| Uncorrectable machine check exception | Deasserted
7ef | 12/30/2026 09:09:01 AM | System ACPI Power State| Legacy ON state
7f1/7f2 | 12/30/2026 09:09:05/09:09:14 | System Boot Initiated | Initiated by hard reset
7f7 | 12/30/2026 09:11:23 AM | OS Boot              | boot completed
```

要点：
- `CPU1_C1D0`（第二 CPU 的 Channel 1 / DIMM0）报 **Uncorrectable ECC** —— 11-20 报过 3 次，12-29 又报。
- 两次 panic 后 BMC 都记录 `Initiated by warm reset`（**warm** reset；人工断电重上电则是 OFF/ON + **hard** reset，可区分）。
- 第三次启动（卡 ramdisk 那次）BMC 记录了 `OS Boot` 后紧接 `Undetermined system hardware failure` 和 `Uncorrectable machine check exception` —— 启动阶段又发生了硬件错误。

### 3.4 其他痕迹

- 11-20 的 boot -3 内核日志里对应 SEL 7d4~7d6：
  ```
  Nov 20 15:46:56 kernel: mce: Uncorrected hardware memory error in user-access at e7fb71740
  Nov 20 15:46:56 kernel: Memory failure: 0xe7fb71: Sending SIGBUS to CPU 5/KVM:14854 due to hardware memory corruption
  Nov 20 15:47:19 kernel: mce: Uncorrected hardware memory error in user-access at 105fbf1f00
  Nov 20 15:47:19 kernel: Memory failure: 0x105fbf1: unhandlable page.
  Nov 20 15:47:19 kernel: mce: Memory error not recovered     ← VM 123 被 qmeventd 清理
  ```
  即这根内存**至少自 11-20 起就在持续出错**，期间曾把 VM 123 打死过一次。
- EDAC（skx_edac）四通道当前计数均为 0（重启后清零，需靠 SEL/pstore 回溯历史）。
- `ipmitool mc watchdog get`：BMC 看门狗 Stopped，未启用；OS 侧 `watchdog-mux` 用的是 **softdog（软件看门狗）**，内核 panic 后不可能触发复位——排除"OS 看门狗咬人"。

## 4. 分析过程

### 4.1 排除项

| 假设 | 证据 | 结论 |
|---|---|---|
| 人为 `reboot`/PVE 面板重启 | 无任何 qm/vz stop、无 shutdown 流程日志、无 pveproxy 任务记录 | 排除 |
| 正常重启后 hang | boot -2 末行是 sshd 噪声且无关机序列；BMC 是 **warm reset** 而非 OFF/ON | 排除 |
| OS 软件看门狗（softdog）复位 | softdog 属内核，panic 后自身已死；watchdog-mux 记录为 Software Watchdog | 排除 |
| 过热/掉电 | SEL 无 Thermal/PSU 掉电记录；两次复位均为 warm reset | 排除 |
| 内核 oops/panic（软件） | panic 消息明确为 `Fatal local/fatal machine check`，RIP 落在 `update_load_avg`/`intel_idle_ibrs` 等正常代码路径 | 排除软件原因，指向硬件 |

### 4.2 时间线重建（主机时间 CST；BMC 时间慢约 15 秒，SEL 已按实际事件对齐）

| 时间 | 事件 |
|---|---|
| 11-20 15:46:56~15:47:19 | 同一内存条两次不可纠正内存错误，VM 123 被 SIGBUS 打死；15:50:23 第三次 ECC，15:50:28 warm reset，15:53:16 恢复 |
| 12-29 17:19:15 | SEL：`CPU1_C1D0 Uncorrectable ECC` |
| 12-29 17:19:26 | **Panic#1**：CPU71(socket1) Bank1 `bd80000000100134`，ADDR `0x105f9b4d00`，`Data load in unrecoverable area of kernel` → kernel panic |
| 12-29 17:19:47 | SEL：`Initiated by warm reset`（panic 后平台自动复位） |
| 12-29 17:22:36 | 内核启动；17:23:45 VM 121~124 拉起（`startall` OK）——表象像"正常重启" |
| 12-29 17:25:07 | **Panic#2**：CPU20(socket1) Bank7 `f20a22c000200400`，先 7× `MCE records pool full!`，`Processor context corrupt` → kernel panic |
| 12-29 17:25:37 | SEL：`Initiated by warm reset`；**本次启动无任何内核日志**（journal 无此 boot） |
| 12-29 17:27:48 | SEL：`OS Boot`（固件认为已交接 OS）；随后卡死在 `Loading initial ramdisk ...` |
| 12-29 17:28:10 / 17:30:47 | SEL：`Undetermined system hardware failure` / `CPU0_Status Uncorrectable machine check exception` —— early boot 阶段又发生硬件错误，机器僵死 |
| 12-30 09:08:49~09:09:14 | 人工 BMC 断电重上电 + hard reset（恢复操作） |
| 12-30 09:12:01 | 内核正常启动；至今无新 MCE/ECC（EDAC 计数为 0） |

### 4.3 MCE 寄存器解码（Skylake-SP）

**Panic#1 — Bank 1（CPU 通用错误 bank），STATUS=`0xbd80000000100134`：**

- bit63 VAL=1、bit61 **UC=1（不可纠正）**、bit60 **EN=1（该错误已使能上报→致命）**、bit59 MOS=1、bit58 MISCV=1
- MCACOD=`0x0134`、MSCOD=`0x0010`；ADDR=`0x105f9b4d00`（出错物理地址）
- 内核判定：`Machine check: Data load in unrecoverable area of kernel` —— 数据加载发生在内核不可恢复区域 → **Fatal local machine check**
- RIP 落在 `update_load_avg`（CFS 负载均衡）纯属"倒霉时刻"，不是该代码的 bug。

**Panic#2 — Bank 7（Skylake-SP 的 M2M/内存控制器通路），STATUS=`0xf20a22c000200400`：**

- bit63 VAL=1、bit62 **OVER=1（错误溢出：前一条还没处理完又来了，与 7× `MCE records pool full!` 吻合）**、bit61 UC=1、bit60 EN=1
- MCACOD=`0x0400`、MSCOD=`0x0020`（mcelog 解码为 `MscodTimeout`，内存控制器侧超时类错误）
- 内核判定：`Machine check: Processor context corrupt` → **Fatal machine check**
- Bank 7/8 在 Skylake-SP 上对应 M2M（mesh-to-memory）通路；MCACOD `0400H` 亦见于 Intel Skylake-SP errata 文档中的机器检查签名。

两次致命 MCE 的 CPU（71、20）都在 **socket 1**，与 SEL 报错的 `CPU1_C1D0`（socket 1 的 channel 1）同侧，指向一致。

### 4.4 关于 `mce: Erratum detected, disable fast string copy instructions.`

这是 Linux 对 Skylake/Cascade/Cooper Lake 已知 erratum 的缓解（CVE-2022-49124）：`REP MOVS`（快速字符串拷贝）可能把拷贝目标**后面那条 cache line** 里的不可纠正错误一起读进来，触发一个"看起来指向下一条指令"的 MCE。缓解措施是首次遇到后在该 CPU 上关闭 fast-string。**注意：它只能消除"虚假" MCE；本机内存条是真的坏了，所以缓解无效，该 panic 的照样 panic。** 这条日志的出现反而佐证了错误是真实存在的 cache/内存数据错误。

### 4.5 为什么前两次能起来、第三次卡在 `Loading initial ramdisk ...`

- 前两次 panic 都发生在**系统运行很久之后**（uptime 39 天 / 2.5 分钟），复位后内存重新训练、坏页运气好没被踩到，所以能起来。
- 第三次是复位后**极早期启动**：内核/initramfs 解压加载阶段就要大量读内存。BMC 记录 `OS Boot` 后立刻 `Undetermined system hardware failure` + `Uncorrectable machine check exception`，且**全程没有任何内核日志**——故障发生在 console/journald 尚未就绪之前，坏内存破坏了 initramfs 加载过程，于是卡死在 GRUB 的 `Loading initial ramdisk ...`。
- 换句话说：**三次"重启"是同一条坏内存的三种表现**（运行中致命 MCE×2、early boot 致命 MCE×1），不是三个独立问题。

### 4.6 故障 DIMM 定位

SEL 传感器 `CPU1_C1D0`（Entity 32.14，Memory Device）对应 dmidecode：

```
Locator:  CPU1_CH1_DIMM0   （NODE 2）
Size:    16 GB  Hynix HMA42GR7MFR4N-TF  DDR4-2133 Registered, Rank 2
Serial:  80AD011527244BD792
```

与 11-20 的三次 `Uncorrectable ECC`、两次 panic 的 socket 1 归属完全吻合。**结论：这根内存条（`CPU1_CH1_DIMM0`，S/N `80AD011527244BD792`）是根因，且至少自 11-20 起持续劣化。**

## 5. 完整结论

1. **直接原因**：`CPU1_C1D0`（CPU1_CH1_DIMM0）内存条不可纠正 ECC 错误 → Skylake-SP 机器检查（Bank 1 数据加载致命错误 / Bank 7 M2M 通路错误溢出）→ 内核 `Kernel panic - not syncing: Fatal local machine check` → 平台自动 warm reset。
2. **不是**人为重启、正常重启、软件看门狗、过热或掉电。
3. 12-29 17:25 的第三次启动卡在 `Loading initial ramdisk ...`，是**同一条坏内存在 early boot 阶段再次致命 MCE**（BMC 有 `OS Boot` + hardware failure + uncorrectable MCE 记录，但内核来不及写任何日志），并非 GRUB/镜像本身损坏。
4. 该内存条 11-20 已报过 3 次不可纠正 ECC 并打死过 VM 123，属于**慢性故障复发**，不是偶发。
5. 12-30 人工上电后至今未再出现 MCE/ECC（EDAC 计数为 0），但**坏条仍在机器上，随时可能复发**；且 `kernel.panic=0`，未来若 panic 不会自动重启，很可能再次僵死等人工处理。

## 6. 处置与建议

**立即：**
1. 备份/迁出该节点上的重要 VM（坏内存可能造成静默数据损坏）。
2. 更换内存条：`CPU1_CH1_DIMM0`，Hynix 16GB DDR4-2133（`HMA42GR7MFR4N-TF`），S/N `80AD011527244BD792`。更换前可先重插+清洁金手指做排除。
3. 若换条后同槽位仍报 ECC → 查 CPU1 内存控制器/主板插槽；可用 memtest86+ 做全量验证。

**防复发：**
4. 安装 `rasdaemon`（+ 可选 `mcelog`）持续记录 MCE/CE，别再依赖事后翻 pstore。
5. 配置 panic 自动重启：`kernel.panic=10`（sysctl）或 GRUB `panic=10`；并考虑启用 IPMI 硬件看门狗（当前 BMC watchdog 为 Stopped，OS 侧只有 softdog，panic 后无人复位——这正是它僵死 15.5 小时的原因之一）。
6. 可选：BIOS 4.1.29（2023-10）不算新，关注 Inspur 是否有带内存 RAS 修复的 BIOS。
7. 在监控里对 SEL 的 `Uncorrectable ECC` / `machine check exception` 事件告警（本次从 11-20 到 12-29 之间完全无人察觉）。

## 7. 补充讨论：为什么"现在正常"？为什么能连续几十天不出问题？

> 常见疑问："内存条都报 Uncorrectable ECC 了，为什么现在跑得好好的？以前还连续稳定几十天？"
> 答案：**间歇性故障 ≠ 彻底损坏，"现在正常"不构成健康证据。**

### 7.1 内存故障是渐进劣化，不是硬性死亡

DRAM 颗粒失效绝大多数是**边缘性劣化**：单元电特性变弱（漏电增加、数据保持时间下降），在正常条件下还能被 ECC 纠正、甚至干脆读对；只在**特定条件组合**下才翻车——温度、负载突增时的电压 droop、总线噪声、特定访问模式、刷新时序边界。因此它是**概率性**的：长期安静 → 短时间内爆发。

"彻底坏了"的条根本跑不起来；能稳定 39 天又 6 分钟内两次致命 MCE，说明是**少数弱单元 + 边缘裕量**，时好时坏恰恰是它的典型签名。

### 7.2 本机证据链完全符合该模式

| 时段 | 状态 |
|---|---|
| 09-27 → 11-04 | 稳定 38 天 |
| **11-20 15:46~15:50** | **4 分钟内 3 次 Uncorrectable ECC**，打死 VM 123，warm reset |
| 11-20 → 12-29 | 又稳定 39 天（boot -2 的 uptime） |
| **12-29 17:19~17:25** | **6 分钟内 2 次致命 MCE**，第三次启动连 initramfs 都过不去 |

三次报错地址 `0xe7fb71740`、`0x105fbf1f00`、`0x105f9b4d00` 集中在 node1 局部区域——**只有访问到这几页才翻车**，工作负载不同、踩中概率不同。

### 7.3 为什么 12-30 上电后"正常"

1. **冷上电重新训练内存**：12-30 是人工 OFF→ON 硬断电，BIOS 完整重新训练，时序裕量可能优于 warm reset 后的训练（第三次启动失败恰恰是 warm reset 后）。
2. **坏页被隔离**：11-20 那次不可纠正错误后 Linux 会 poison/下线出错页（`Memory failure: unhandlable page`），弱单元所在页可能已不再使用。
3. **踩中弱单元是概率事件**：当前 uptime 仅数小时，观察窗口太短。
4. **条件差异**：12-29 17:19 是傍晚高负载时段；现在负载与温度都不同。
5. **patrol scrub 在掩盖问题**：巡逻 scrub 周期读整条内存并纠正可纠正错误（CE），只要弱单元还能纠，系统就一直"看着正常"。而本机**没装 rasdaemon/mcelog，CE 历史完全不可见**——第一次 UE 出现前可能已偷偷积累 CE 很久。

### 7.4 结论与建议（强化版）

- **"稳定运行几十天"不是健康证据，只是运气**——上一条 39 天稳定期的终点就是两次 MCE。趋势是恶化（第三次连 initramfs 都过不去），不是自愈。
- **必须做交叉验证排除触点问题**：间歇性接触不良（插槽氧化、虚接）表现与颗粒坏一模一样。步骤：① 重插+清洁金手指；② 把这条换到别的槽位跑几天——**错误跟着条走 = 条坏；错误留在原槽位 = 槽或 CPU1 内存控制器问题**；③ 换条后 memtest86+ 全量验证。
- **现在就装 rasdaemon**持久化 CE/UE（否则每次重启计数清零，历史全丢，只能等下一次 panic 再翻 pstore）。
- **SEL 加告警**：对 `Uncorrectable ECC` / `machine check exception` 告警（11-20 → 12-29 完全无人察觉就是因为没告警）。
- **别赌它继续稳定**：验证完成前重要 VM 尽量迁走——弱单元在被 scrub 纠正前可能已造成静默数据损坏。

一句话：**它现在正常，就像发烧间歇的人"现在不烧"——病在，只是今天没发作。**

## 8. 附录：取证命令速查

```bash
# 启动历史（找"猝死"点）
journalctl --list-boots
journalctl -b -2 --no-pager -o short-precise | tail -50     # 最后日志戛然而止=panic

# panic 现场（journald 没来得及写时靠它）
ls -R /var/lib/systemd/pstore/
grep -n -B6 -A15 "mce: \[Hardware Error\]" /var/lib/systemd/pstore/*/dmesg-erst-*

# BMC 事件日志（区分 warm/hard reset、定位报错的 DIMM 传感器）
ipmitool sel elist
ipmitool sel get 0x7de        # 单条详情（传感器/事件数据）

# 内存条身份
dmidecode -t memory | grep -E "Locator|Serial|Part Number|Size:"

# EDAC 实时计数（重启后清零）
for d in /sys/devices/system/edac/mc/mc*; do echo "$d ce=$(cat $d/ce_count) ue=$(cat $d/ue_count)"; done

# 看门狗状态（排除/确认 OS watchdog）
ipmitool mc watchdog get
systemctl status watchdog-mux
```
