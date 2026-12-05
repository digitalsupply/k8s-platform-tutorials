# 性能排查：系统卡先看 CPU 与 IO，load 高不等于 CPU 受限

> 这一章回答：**Linux 系统变卡，怎么快速判断是 CPU 不够还是 IO 拖后腿；
> load average 高到底是不是 CPU 满了。** 所有命令只读、可复制，按"先看 CPU、再看 IO"的顺序走。

## 1. 核心结论先行

- 系统卡，优先看两个方向：**CPU** 和 **IO**。
- `top` 是起点，但**判断 CPU 忙还是等 IO，要看 `top` 里的 `%wa`（iowait）**，单看 load 看不出来。
- **load average 高 ≠ CPU 受限**。load 统计的是"运行队列长度"，包含 R（运行）和 D（不可中断睡眠，通常在等 IO）两类进程。所以 load 高可能是进程在等 IO，而不是 CPU 不够。

## 2. load 的真相：为什么高不一定是 CPU 受限

load average 不是 CPU 利用率，而是：

```
load average = 状态 R（Running）的进程数        ← 真在跑 / 抢 CPU
             + 状态 D（Uninterruptible Sleep）的进程数  ← 卡在等 IO（不可中断）
```

两种典型情形：

| 情形 | 主导状态 | 现象 | 结论 |
|---|---|---|---|
| 进程真在抢 CPU | R 多 | load 高 + `%us/%sy` 高 | **CPU 受限** |
| 进程卡在等磁盘 IO | D 多 | load 高 + `%wa` 高、`%us/%sy` 低 | **IO 受限，CPU 其实在等** |

> 这就是"load 高但不一定是 CPU 受限"的根因：D 状态进程把 load 抬上去了，但 CPU 并没干活。

## 3. 用 top 看 CPU 侧

进 `top` 后按 **`1`** 展开每核，看 CPU 行关键字段：

| 字段 | 含义 | 怎么判 |
|---|---|---|
| `%us` / `%sy` | 用户态 / 内核态真正干活 | 高 → **CPU 受限** |
| `%wa`（iowait） | CPU **空闲但正在等 IO** 的时间 | 高 → **IO 受限**，CPU 在等 |
| `%id`（idle） | 真空闲 | 高 + `%wa` 低 → 真闲，不卡在 IO |
| `%st`（steal） | 被虚拟化宿主偷走的时间 | 虚拟化环境高 → 宿主机抢 CPU |

判断逻辑：
- `%us`+`%sy` 高 → CPU 真忙，CPU 受限；
- `%wa` 高、`%us/%sy` 低 → CPU 没干活、在等 IO，**IO 受限**；
- load 高但 `%wa` 也高、`%idle` 还不少 → 典型"load 高是 IO 等待造成的，不是 CPU 不够"。

> iowait 只统计"CPU 空闲且有未完成 IO"的时间；某核在跑用户代码时其 iowait 为 0。
> 所以多核机器要按 `1` 看每核，别只看平均。

## 4. 确认 IO：top 不够，用这几件

`%wa` 高说明"在等 IO"，要定位**哪个盘、哪个进程**在拖，用：

### 4.1 iostat -x 1 5 —— 看每块盘

- `%util`：设备忙碌比例，长期 >70-80% → 这块盘是瓶颈；
- `await`：每次 IO 平均等待（ms），高 → 盘慢；
- `r/s`、`w/s`：读写 IOPS。

### 4.2 iotop -P —— 按进程看 IO

像 top 一样，直接找"谁在读写、谁卡在等 IO"。

### 4.3 vmstat 1 —— 一眼看全局

- `wa` 列 = iowait；
- `si`/`so` 非 0 → 在换页/交换，**内存压力引发 IO**（也表现为 load 高、`%wa` 高）；
- `bi`/`bo` = 块设备读写。

### 4.4 查 D 状态进程 —— 直接印证"load 高是 IO 等待"

```bash
ps -eo state,pid,wchan:25,cmd | awk '$1=="D"'
```

D 状态进程多，且 `wchan` 指向磁盘/IO 相关，就坐实了"load 高是 IO 等出来的"。

## 5. 完整排查流程

```text
系统卡
  │
  ▼
top（按 1）看 CPU 行
  ├─ %us/%sy 高  → CPU 受限 → top 按进程看谁吃 CPU（%CPU 列），考虑扩容/调优
  └─ %wa 高       → IO 受限，继续 ↓
                        ▼
              iostat -x 1  → 定位哪块盘 %util/await 高
                        ▼
              iotop -P    → 定位哪个进程在读写
                        ▼
              vmstat 1    → 看 si/so 是否在换页（内存压力型 IO）
                        ▼
              ps 查 D 状态 → 确认是 IO 等待而非 CPU
```

## 6. 速查表

| 想看什么 | 命令 |
|---|---|
| CPU 忙还是等 IO（每核） | `top` → 按 `1`，看 `%us/%sy`、`%wa`、`%id` |
| 每块盘是否瓶颈 | `iostat -x 1 5`（看 `%util`、`await`） |
| 哪个进程在读写 IO | `iotop -P` |
| 全局 IO/换页概览 | `vmstat 1`（`wa`、`si/so`、`bi/bo`） |
| D 状态（等 IO）进程 | `ps -eo state,pid,wchan:25,cmd \| awk '$1=="D"'` |
| load 与核数对照 | `cat /proc/loadavg` + `nproc`（load 要和核数比） |

## 7. 常见误区

- **load 高 = CPU 满**：错。load 含 D 状态，可能纯粹是等 IO。
- **只看 top 平均行**：多核要看每核，单核 iowait 高在平均里会被稀释。
- **`%idle` 低就一定是 CPU 忙**：`%wa` 高时 CPU 也"不空闲"，但其实是等 IO，不是算不过来。
- **忽略内存换页**：`vmstat` 里 `si/so` 非 0 时，IO 高是内存不够引发的，治本要加内存/调 swap。

## 8. 相关章节

- [05 进程](05-processes.md)：进程状态（R/D/S）、调度、load 的构成基础。
- [06 内存](06-memory.md)：换页/OOM，内存压力如何转化为 IO。
- [03 文件系统与存储](03-filesystem-storage.md)：磁盘与文件系统侧的 IO 瓶颈分析。
- [10 固件与启动 BIOS/UEFI](10-firmware-bios-uefi.md)：启动阶段卡顿常是 firmware 等待，非 Linux 慢。
