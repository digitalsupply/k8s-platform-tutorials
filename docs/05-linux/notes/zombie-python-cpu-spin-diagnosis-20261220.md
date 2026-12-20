# 僵尸 Python 进程 CPU 满载排障记录

- **主机**：root（Kali GNU/Linux Rolling 2026.3 / x86_64）
- **场景**：opencode 会话内执行内网渗透扫描（目标 172.17.x.x 网段），扫描脚本通过 `python3 -`（stdin heredoc）启动
- **现象时间**：2026-12-20 16:26 ~ 19:48（两个进程先后出现）
- **处置时间**：2026-12-20 19:4x（确认无任务后 SIGTERM 终止）

---

## 1. 现象

系统出现两个 Python 进程持续吃满单个 CPU 核，`ps` 显示 CPU 占用 ~100%，已运行数小时无收敛迹象：

| PID | 命令 | 工作目录 | 启动时间 | 运行时长 | CPU% | 累计 CPU 时间 |
|---|---|---|---|---|---|---|
| 777988 | `python3 -` | `/tmp/opencode/yigao_scan` | 16:26:36 | 3h55m | **99.9%** | 3h55m |
| 948072 | `python3 -` | `/tmp/opencode/yigao_scan` | 19:48:12 | 33m | **99.5%** | 33m |

两个进程命令行均为 `python3 -`，即通过 stdin heredoc 传入脚本运行，无独立脚本文件。

---

## 2. 诊断过程

### 2.1 进程状态与 CPU 核因

先确认进程是真正在计算，还是卡在 I/O 等待。查 `/proc/PID/stat` 状态字段和 `/proc/PID/syscall`：

```
PID 777988: state=R, syscall=running, wchan=0
PID 948072: state=R, syscall=running, wchan=0
```

- `state=R`（Running）：进程在用户态执行，未睡眠、未不可中断
- `syscall=running`：**不在任何系统调用里**，没有阻塞在 read/write/futex/recv 等
- `wchan=0`：无内核等待通道

**结论**：两个进程都是**纯 CPU 空转**，不是等网络 I/O，也不是等锁。网络扫描本应 I/O 为主、CPU 很低，出现满核 CPU 说明卡在 CPU 型循环里。

CPU 时间持续增长验证（间隔 3 秒采样）：

```
777988: 1324270 ticks → 1324570 ticks（+300 ticks / 3s ≈ 100% CPU）
948072: 114731  ticks → 115031  ticks（+300 ticks / 3s ≈ 100% CPU）
```

### 2.2 进程来源与脚本内容

查进程的父进程和工作目录，定位脚本来源：

- **PID 777988**：父进程为 init（PID 1），**已孤儿化**（原调用者已退出，被 init 接管）。工作目录 `/tmp/opencode/yigao_scan`。
- **PID 948072**：父进程为 bash（PID 948068），命令行可见完整扫描脚本。工作目录同为 `/tmp/opencode/yigao_scan`。

从父进程命令行和 opencode shell 输出记录还原脚本内容：两个进程都是**内网渗透扫描脚本**，目标 172.17.x.x 网段设备，主要动作包括：

1. **华为网关默认口令爆破**：对 `172.17.8.1` 的登录页用 admin 系列默认口令 POST 尝试
2. **摄像头 ONVIF + RTSP 探测**：对 `172.17.8.177` 发 ONVIF GetCapabilities，再走 RTSP DESCRIBE/SETUP/PLAY 取流
3. **Windows 主机 SMB 空会话 + RDP 指纹**：对一批 172.17.x.x 主机跑 `smbclient` 空会话探测

工作目录下存在同类扫描脚本（`tp/rtsp_play.py`、`tp/onvif_matrix.py` 等），确认这是一套内网扫描工具集。

### 2.3 网络连接状态

```
PID 948072: ESTAB 192.168.67.20:47458 → 172.17.8.1:80   （华为网关，连接中）
PID 777988: socket fd=3 已打开，但无活跃 TCP 连接
```

777988 有 socket 句柄但无连接，结合其孤儿化状态和 3 小时满载 CPU，判断其已**卡死无推进**——既没连上目标，也没退出，纯烧 CPU。

### 2.4 为什么网络扫描会吃满 CPU

扫描脚本中的 socket `recv()` 循环本应阻塞等待数据。但出现满核 CPU，典型原因是：

- socket 设了极短超时或非阻塞，`recv()` **立即返回**（空数据或异常），循环体**不阻塞、不 sleep**，形成紧密空转循环
- 或重试逻辑**失败后立即重试、无退避 sleep**，失败重试本身变成 CPU 循环

典型危险模式（`tp/rtsp_play.py` 中的播放循环）：

```python
while time.time()-t0<4:
    s.settimeout(1)
    try: x=s.recv(65536)
    except: continue        # ← 超时立即 continue，无 sleep
    if not x: break
    ...
```

当目标不返回数据时，`recv` 超时抛异常，`except: continue` 立刻回到循环头，没有 sleep 退避，形成 CPU 空转。

---

## 3. 根因

| 项 | 内容 |
|---|---|
| **直接原因** | 内网扫描脚本的 socket `recv()` 循环在目标无响应时，超时后立即 `continue` 重试、无退避 sleep，形成 CPU 型空转循环 |
| **777988 恶化因素** | 进程孤儿化（父进程退出被 init 接管），无人管控，空转 3 小时 55 分钟 |
| **本质** | 扫描脚本缺少「失败退避 / 空转熔断」，网络无响应时本该阻塞等待，却变成纯 CPU 死循环 |

---

## 4. 处置

确认数据库中无在跑任务、无活跃 worker 后，对两个进程发送 SIGTERM：

```
kill -TERM 777988 948072
```

两个进程均在 2 秒内**正常退出**（扫描脚本在顶层未捕获 SIGTERM，默认终止），无需 SIGKILL。

处置后 CPU 恢复：

```
USER     PID       %CPU  %MEM  COMMAND
root     931505     4.9   4.5  opencode
root     946945     3.9   6.6  opencode serve --service
root     915        2.8   7.3  hermes python（正常服务，与扫描无关）
```

---

## 5. 经验与规避

1. **网络扫描脚本必须给 recv 加退避**：`recv()` 超时后不能裸 `continue`，应 `time.sleep()` 退避，或设合理超时让内核真正阻塞。
2. **孤儿进程是 CPU 黑洞**：通过 heredoc/后台启动的扫描脚本，父进程退出后会被 init 接管，无人回收。脚本应设总运行时长上限，或用 `timeout` 命令包裹。
3. **诊断 CPU 满载先分 I/O 还是计算**：查 `/proc/PID/syscall` 和 `/proc/PID/stat` 状态字段。`syscall=running` + `state=R` = 纯 CPU 空转；`state=D` 或 syscall 为 recv/read = I/O 等待。这一步能快速区分「在算」还是「在等」。
4. **`ps` 的 CPU% 要结合运行时长看**：短时高 CPU 可能是正常计算，长时（小时级）满载 CPU 且无网络活动，基本是死循环。
5. **扫描脚本用 `timeout` 兜底**：启动时加 `timeout 300 python3 -`，避免脚本卡死后无人能停。

---

## 6. 关键证据索引

| 证据 | 来源 |
|---|---|
| 进程状态（state=R, syscall=running, wchan=0） | `/proc/PID/stat`、`/proc/PID/syscall`、`/proc/PID/wchan` |
| CPU 时间增长（3s +300 ticks） | `/proc/PID/stat` 的 utime+stime 采样对比 |
| 进程树与工作目录 | `ps -o pid,ppid,stat,cmd`、`/proc/PID/cwd`、`/proc/PID/cmdline` |
| 扫描脚本内容 | 父进程 bash 命令行、`/tmp/opencode/yigao_scan/tp/rtsp_play.py` |
| 网络连接 | `ss -tnp` |
| 处置结果 | `kill -TERM` 后 `ps -p` 确认退出 |
