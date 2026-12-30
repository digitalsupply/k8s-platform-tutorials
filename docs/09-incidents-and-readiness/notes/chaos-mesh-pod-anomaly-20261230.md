# Chaos Mesh Pod 异常溯源：`vw46m` Unknown 44h、`jpfzz` 重启 10 次、`chaos-dns-server` 重启 2 次

> 排查时间：2026-12-30 15:00–16:00 CST（07:00–08:00 UTC）
> 环境：kubeadm Kubernetes `v1.35.9`、containerd `2.3.2`、6 节点（3 control-plane + 3 worker）；6 个 K8s 节点与 3 个 Ceph 节点全部运行在单台 PVE 宿主机 `teacher` 上
> 相关组件：Chaos Mesh chart `2.7.0`（ArgoCD Application `platform-chaos-mesh`）、ArgoCD `v3.5.3`
> 宿主机根因：[PVE 宿主机意外重启复盘](../../12-proxmox-pve/notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md) —— 坏内存 `CPU1_C1D0` 不可纠正 ECC → 致命 MCE → warm reset；第二次启动卡在 `Loading initial ramdisk ...` 约 15.5h，12-30 09:08 人工 BMC 断电重上电恢复。
> 数据源：`kubectl` API / Pod `containerStatuses` / node-debugger 读取 guest 日志与 `/proc` / kubelet 与 containerd syslog / ArgoCD repo-server 与 application-controller 日志 / PVE pstore、BMC SEL、VM 配置；外部对照 Kubernetes `v1.35.0`、Chaos Mesh `v2.7.0` chart、ArgoCD `v3.5.3` 源码。
> 调试 Pod（`node-debugger-worker02-t8rs6`、`node-debugger-worker03-97x25`）已删除；本文未改动集群工作负载。

---

## 一、结论速览

`kubectl get pod -n chaos-mesh -o wide` 当时的输出：

```text
NAME                                        READY   STATUS    RESTARTS          AGE     IP             NODE
chaos-controller-manager-6474788594-6gmpz   1/1     Running   0                 6h27m   10.244.4.112   worker02
chaos-controller-manager-6474788594-jpfzz   1/1     Running   10 (6h11m ago)    6h32m   10.244.5.245   worker03
chaos-controller-manager-6474788594-phgv4   1/1     Running   0                 6h32m   10.244.3.199   worker01
chaos-controller-manager-b987dbf5c-vw46m    0/1     Unknown   0                 44h     <none>         worker02
chaos-daemon-ddgll                          1/1     Running   0                 6h32m   10.244.3.50    worker01
chaos-daemon-pzfrz                          1/1     Running   0                 6h32m   10.244.5.130   worker03
chaos-daemon-q8c8h                          1/1     Running   0                 6h32m   10.244.4.150   worker02
chaos-dns-server-7f68f9d95b-l9jj8           1/1     Running   2 (6h35m ago)    17d     10.244.4.134   worker02
```

三个异常**不是同一个根因**，而是同一条宿主机故障链叠加三个独立机制：12-29 17:19 / 17:25 PVE 宿主机 `teacher` 因坏内存两次致命 MCE，第一次 warm reset 后全集群只恢复了约 1 分钟，第二次直接卡死在 initramfs，全集群（K8s + Ceph + 监控）停机 **15h47m**，直到 12-30 09:08 人工 BMC 断电重上电才恢复。

| 现象 | 直接原因 | 深层原因 |
|---|---|---|
| `vw46m` 44h `Unknown` | 12-29 17:19 宿主机 panic 强杀 VM，17:24 VM 重启时容器记 exit 255 `Unknown`；随后 kubelet 因内存不足 **Pod admission denied**，写 `.status.phase=Failed/.reason=OutOfmemory`；旧 RS 已缩到 0，不清理 Failed Pod | worker02 配置 10GiB（`memory: 10240`），但 PVE 宿主机 62GiB 承载全部 K8s+Ceph VM（memory 配置合计 64GiB，guest 实际 MemTotal 合计约 61.5GiB，另加宿主/QEMU 开销）依赖 balloon/动态回收；17:24 启动时 worker02 `MemTotal` 仅约 7.10GiB，kubelet 启动时按此算出 `allocatable=5.40GiB`，之后不随 `MemTotal` 更新；当时 Pod requests 已用 5.798GiB，再申请 512MiB 即被拒 |
| `jpfzz` 重启 10 次 | 12-30 09:16–09:37 容器启动即崩：`too many open files` / `leader election lost`（`main.go:208`） | 12-30 09:13 全集群冷启动 + 01:16 新 RS 重建 Pod，worker03 的 `fs.inotify.max_user_instances=128`（Ubuntu 默认）被高密度 Pod 耗尽；containerd 连 `memory.events` 的 inotify FD 都创建失败。与容器 `RLIMIT_NOFILE=524288`、进程 fd 数无关。worker01/02 上的同 RS 副本 0 重启，是**节点级**问题 |
| `chaos-dns-server` 重启 2 次 | 12-29 17:19 / 17:25 两次宿主机故障各中断一次容器（exit 255 `Unknown`） | 只是 worker02 所在宿主机两次宕机的连带计数，本身无应用崩溃；chart 中 `chaos-dns-server` 没有随机 `rollme` 注解 |
| （放大因素）每天一次 controller-manager 滚动重建 | Chaos Mesh chart `2.7.0` 的 Pod 模板带 `rollme: {{ randAlphaNum 5 }}`；ArgoCD `repo-server` 默认 manifest cache 24h 过期后重新 `helm template`，随机值变化触发新 RS | 12-29 那次每日滚动**缺失**，因为 17:25–次日 09:12 全集群（含 3 个 control-plane 和 ArgoCD）都在宿主机卡死期间停机；12-30 09:13 冷启动后 cache 已过期，01:16 重新渲染，产生新 RS `6474788594` 和 `jpfzz` |

一句话：**`vw46m` 是 PVE 宿主机坏内存 panic → worker02 内存回收 + kubelet allocatable 启动快照不一致 → admission 拒绝残留；`jpfzz` 是 worker03 上 128 个 inotify instance 被冷启动 Pod 风暴用光导致的启动崩溃循环；`chaos-dns-server` 只是两次宿主机宕机的受害者。** 更大的风险是：**PVE 宿主机坏内存尚未更换，而 6 个 K8s 节点 + 3 个 Ceph 节点 + 监控/告警全在同一台宿主上；12-29 17:25–12-30 09:12 全集群和监控一起失明 15h47m。**

---

## 二、现场拓扑与对象

| 项 | 值 |
|---|---|
| PVE 宿主机 | `teacher`（`10.0.0.1` / `192.168.67.156`），PVE `8.4.13`，内核 `6.8.12-15-pve`，62GiB RAM；**K8s 6 节点 VM 119–124 与 Ceph 3 节点 VM 116–118 全部在同一台宿主**；故障 DIMM `CPU1_CH1_DIMM0` / SEL `CPU1_C1D0`（16GB Hynix `HMA42GR7MFR4N-TF`，S/N `80AD011527244BD792`） |
| Kubernetes / 运行时 | `v1.35.9` / containerd `2.3.2` |
| 节点 | `master01` 10.0.0.121、`master02` 10.0.0.120、`worker01` 10.0.0.122、`worker02` 10.0.0.123、`worker03` 10.0.0.124、`m01` 10.0.0.61（Rocky Linux 9.6） |
| VM 配置 | worker01/worker02 均 `cores: 6, memory: 10240`；master01 6144、master02 4096、m01 6144、worker03 8192（MiB）；VM `memory` 配置合计 64GiB（K8s 44GiB + Ceph 20GiB），guest 实际 MemTotal 合计约 61.5GiB，宿主仅 62GiB |
| Chaos Mesh | chart `2.7.0`，Deployment `chaos-controller-manager` 3 副本（requests 200m/512Mi、limits 1/1Gi）、`chaos-daemon` 3 个 DaemonSet Pod（requests 100m/256Mi、limits 500m/512Mi）、`chaos-dns-server` 1 副本，dashboard 关闭 |
| ArgoCD Application | `platform-chaos-mesh`：Helm repo `https://charts.chaos-mesh.org`，`targetRevision: 2.7.0`；`selfHeal: true`、`prune: false`、`ServerSideApply=true`、`CreateNamespace=true`；application-controller 在 worker02，repo-server 在 worker03 |
| 当时 Chaos CR | 全空（无 StressChaos/PodChaos/NetworkChaos/DNSChaos 等活动实验），排除 chaos 实验本身造成资源耗尽 |

当前 Deployment `chaos-controller-manager` 3/3 Ready（6gmpz@worker02、jpfzz@worker03、phgv4@worker01），`chaos-dns-server` 1/1 Ready，DaemonSet 3/3 Ready；旧 Pod `vw46m` 是唯一 `Failed` 残留。另有同批被拒的 `china-study-free-6qj2k`、`tekton-operator-proxy-webhook-shvf4` 两个 Failed 残留（见 §8）。

---

## 三、证据时间线

### 3.1 第一轮：2026-12-29 17:19–17:25 CST —— PVE 宿主机两次致命 MCE

宿主机侧证据（pstore / BMC SEL / journal）详见 [PVE 宿主机意外重启复盘](../../12-proxmox-pve/notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md)，与 guest 内看到的日志完全对齐：

- **17:19:26 Panic#1**：SEL 17:19:15 报 `Memory CPU1_C1D0 Uncorrectable ECC`；内核在 CPU71（socket 1）Bank 1 触发 MCE `0xbd80000000100134`，`Data load in unrecoverable area of kernel` → `Kernel panic - not syncing: Fatal local machine check`；17:19:47 平台自动 `warm reset`。
- **17:22:36 宿主重启完成**；**17:23:45 左右 PVE 自动拉起 VM 121~124**，同宿主的 VM 119/120 与 Ceph VM 116–118 也一并受影响重启。guest 内 worker02 的 wtmp 记录 `reboot system boot Tue Dec 29 17:23:51`，worker02/worker03 在 17:24:10 左右出现新 boot 内核日志；`auth.log` 无 SSH/sudo 登录、无 clean shutdown——因为这不是 guest 内发起的重启，而是 PVE 宿主整机 panic/reset。
- **17:24:10–17:24:21 worker02 恢复窗口**：kubelet 启动时看到的 `MemTotal` 只有约 7.10GiB（正常配置 10GiB 被宿主内存回收压缩），算出 `allocatable=5.40GiB`；已有 Pod requests 已占 5.798GiB，17:24:21 同一秒以 `Pod admission denied` 拒绝 4 个 Pod（详见 §4.1），`vw46m` 被写成 `Failed/OutOfmemory`。
- **17:25:07 Panic#2**：距第一次恢复仅约 1 分钟，宿主机再次致命 MCE（先 7 次 `MCE records pool full!`，CPU20 socket 1 Bank 7 `0xf20a22c000200400`，`Processor context corrupt`）；17:25:37 `warm reset` 后卡死在 `Loading initial ramdisk ...`。BMC 在 17:27:48 记 `OS Boot`，随后 17:28:10 `Undetermined system hardware failure`、17:30:47 `CPU0_Status Uncorrectable machine check exception`，但内核再也没能启动到写日志的阶段，机器僵死约 15.5 小时。

两次宿主机故障间 guest 实际只运行了约 1 分钟（17:24–17:25）。各节点在两次恢复后的内核：

| 节点 | 12-29 第一次宿主机复位后 | 12-30 人工上电冷启动后 | 备注 |
|---|---|---|---|
| m01 | `5.14.0-570.58.1.el9_6` | 不变 | Rocky Linux |
| master01 | `5.15.0-203-generic` | `5.15.0-208-generic` | — |
| master02 | `5.15.0-203-generic` | `5.15.0-208-generic` | — |
| worker01 | `5.15.0-203-generic` | `5.15.0-208-generic` | — |
| worker02 | `5.15.0-208-generic` | 不变 | 208 内核包 12-09 已安装 |
| worker03 | `5.15.0-217-generic` | 不变 | 217 内核包 12-29 06:27 安装 |

> 之前从 guest 内只能判断“无正常关机痕迹、疑似平台强制复位”；现在 PVE pstore/SEL 已给出确定根因：坏内存 `CPU1_C1D0` 引发致命 MCE，平台按策略 warm reset。12-29 17:19 前的旧 boot 已连续运行 39 天；同一根条在 11-20 就报过 3 次 Uncorrectable ECC 并打死过 VM 123（worker02），属于慢性故障复发。

### 3.2 第二轮：2026-12-30 09:08–09:13 CST —— 人工 BMC 上电，全集群冷启动

- 12-30 09:08:49–09:09:14 人工到 BMC 断电重上电 + hard reset；09:12:01 宿主机内核正常启动。Prometheus `node_boot_time_seconds`（恢复后查询）显示 **6 个节点在 28 秒内依次恢复**：

| 节点 | IP | boot_time（UTC） | CST |
|---|---|---|---|
| m01 | 10.0.0.61 | 2026-12-30T01:12:45Z | 09:12:45 |
| master02 | 10.0.0.120 | 2026-12-30T01:12:48Z | 09:12:48 |
| master01 | 10.0.0.121 | 2026-12-30T01:12:53Z | 09:12:53 |
| worker01 | 10.0.0.122 | 2026-12-30T01:13:02Z | 09:13:02 |
| worker02 | 10.0.0.123 | 2026-12-30T01:13:07Z | 09:13:07 |
| worker03 | 10.0.0.124 | 2026-12-30T01:13:13Z | 09:13:13 |

- 这次“全部节点在 30 秒内重启”不是计划内批量重启，而是 15h47m 停机后的冷启动：3 个 control-plane 与 3 个 worker 全在同一宿主机，所以控制面和所有节点一起启动。启动后所有 Pod 被重建/重新拉起，形成全节点 Pod 风暴；worker03 在此窗口暴露 inotify 限额导致 `jpfzz` 崩溃循环（§5），ArgoCD 在 01:16 重新渲染 manifest 生成新 RS `6474788594`（§7）。
- **为什么 worker02 的 Node `Ready=True` lastTransitionTime 仍是 `2026-11-20T07:55:50Z`？** 11-20 同一根坏内存已把 VM 123（worker02）打死过一次，PVE 15:53:16 恢复，worker02 于 15:55:50 CST（07:55:50Z）重新 Ready——这个时间戳是 11-20 留下的。12-29/30 中断期间，3 个 control-plane 也全部在宿主机上停机，没有任何存活的 node-controller 能把节点改成 NotReady/Unknown；12-30 恢复时 kubelet 先恢复心跳，条件时间戳未被改写。**不能据此认为 worker02 在 15h47m 里一直活着。**

### 3.3 15 小时 47 分钟全集群停机与监控盲区（12-29 17:25:07 – 12-30 09:12:01 CST）

- 宿主机第二次 Panic 后卡死在 initramfs，直到 12-30 09:08 人工 BMC 上电。由于 **K8s 6 节点 + Ceph 3 节点全在同一台 `teacher` 上**，这不是 worker02 单节点静默，而是整个 K8s 控制面、所有 worker、全部 Ceph OSD/MON 一起停机约 **15h47m**。
- guest 内“16 小时无日志”就是 VM 没有运行，不是节点内 I/O/运行时卡死：
  - worker02 的 `syslog` 在 12-29 17:25:05 后完全断流，直到 12-30 09:13:29 新 boot 才恢复；按小时统计 12-29 18–23 点、12-30 00–08 点均为 **0 行**；`auth.log`、`kern.log` 同时段 0 行。
  - 扫描 `/host/var/log/pods` 下所有容器日志，mtime 落在 `2026-12-29T09:26Z..2026-12-30T01:12Z` 的数量为 **0**。
  - ArgoCD `argocd-application-controller-0`（worker02）的日志 `2.log` 从 17:24:40 CST 启动到 17:25:05 最后一行后戛然而止，直到 12-30 09:14:04 CST 才在 `3.log` 恢复。
  - Prometheus 同样没有采样：`node_boot_time_seconds` 在 12-29 09:18Z 之后到 12-30 01:20Z 之间查不到任何节点数据（Prometheus 自身在 worker02，且全部 Ceph 存储也停了）。
- wtmp 没有 clean shutdown 记录，只有 17:23:51 和 12-30 09:13 两次 boot 记录；`last` 中 runlevel 显示 `17:24:11 - 09:13:30 (15:49)` 只是两次 boot 记录的时间差，不代表系统持续运行。
- **监控与 GitOps 全盲**：Prometheus、Alertmanager、Grafana、Loki、ArgoCD、企微告警适配器以及 Ceph 全在同一台宿主机上；这 15h47m 内没有指标、没有告警评估、没有 GitOps 同步，也没有任何集群外 deadman 能发现“监控自己挂了”。这正是 44h 陈旧 Failed Pod 与节点资源异常无人报警的直接原因。
- worker02 上可核对的 6 个 Pod / 9 个容器（Prometheus、Alertmanager、Grafana、Loki backend/write、CNPG `pg16-ceph-4`）自 12-29T09:24:10Z 容器退出后，直到 12-30T01:15:39–01:15:46Z 冷启动后才重新启动：

| Namespace | Pod | 容器 | lastState 结束（UTC） | 恢复启动（UTC） |
|---|---|---|---|---|
| monitoring | prometheus-prometheus-prometheus-0 | prometheus / config-reloader | 2026-12-29T09:24:10Z | 2026-12-30T01:15:46Z |
| monitoring | alertmanager-prometheus-alertmanager-0 | alertmanager / config-reloader | 2026-12-29T09:24:10Z | 2026-12-30T01:15:43Z |
| monitoring | prometheus-grafana-8975965b4-kk45x | grafana | 2026-12-29T09:24:10Z | 2026-12-30T01:15:41Z |
| logging | loki-backend-0 | loki / loki-sc-rules | 2026-12-29T09:24:10Z | 2026-12-30T01:15:39Z |
| logging | loki-write-0 | loki | 2026-12-29T09:24:10Z | 2026-12-30T01:15:40Z |
| cnpg-system | pg16-ceph-4 | postgres | 2026-12-29T09:24:10Z | 2026-12-30T01:15:44Z |

- 12-29 17:24 恢复的约 1 分钟内，worker02 的 `rbd.csi.ceph.com-nodeplugin-6dqh7` 处于 CrashLoopBackOff；kubelet 17:24:20–17:25:04 记录 221 条 `rbd.csi.ceph.com` 挂载/注册错误（`driver name rbd.csi.ceph.com not found in the list of registered CSI drivers`、`MountDevice failed`，涉及 prometheus/grafana/loki/pg16-ceph 等卷）。这是宿主+PVC 存储同时冷启动、CSI 尚未注册就绪的并发连带；17:25:05 后随宿主卡死日志中断，不是 15h 停机的根因。
- 停机期间 Ceph 三个节点、CNPG `pg16-ceph-4` 与全部业务 Pod 同时中断；恢复后需另行核对数据完整性、备份与主从切换记录。PVE 复盘 §7 特别提示：坏内存可能造成静默数据损坏，不能只看“现在能启动”。

---

## 四、根因 A：`vw46m` 为何 Failed/OutOfmemory 且 `kubectl get` 显示 Unknown

### 4.1 12-29 17:24 worker02 恢复窗口内的 kubelet admission

12-29 17:24（宿主机第一次 panic 复位后约 1 分钟），worker02 kubelet 启动时看到的物理内存约 **7.10 GiB**（由 allocatable 反推：`5,802,586,112` allocatable + `1,820,311,552` 预留 = `7,622,897,664` B ≈ 7.10 GiB；kubelet 预留为 `systemReserved.memory=512Mi` + `kubeReserved.memory=1Gi` + `evictionHard memory.available=200Mi` = 1736 MiB）。worker02 的 PVE 配置是 `memory: 10240`，但宿主 62GiB 要同时承载 6 个 K8s VM + 3 个 Ceph VM + 宿主自身，启动时已发生内存回收（12-30 运行期也直接观测到 `MemTotal` 在 9.71↔5.71 GiB 间阶梯变化），因此 kubelet 只看到 7.10GiB。

kubelet 上报并缓存了启动时快照：

- `allocatable.memory = 5,802,586,112` B（5.40 GiB）
- 恢复已有 Pod 时，requests 已经占用 `5,796,528,128` B（5.798 GiB），距离 allocatable 只差 6,057,984 B（约 5.78 MiB）。

17:24:21 kubelet 在同一秒拒绝了 4 个 Pod（`Pod admission denied`，`reason=OutOfmemory`）：

| Pod | 请求内存 | admission message 中的 used（bytes） | 结果 |
|---|---|---|---|
| `tekton-pipelines/tekton-operator-proxy-webhook-68d9d74f66-shvf4` | 100 MiB（104,857,600） | 5,729,419,264 | `Failed/OutOfmemory` |
| `china-study-free/china-study-free-5fd6bc8569-6qj2k` | 256 MiB（268,435,456） | 5,762,973,696 | `Failed/OutOfmemory` |
| `chaos-mesh/chaos-daemon-sp8jw` | 256 MiB（268,435,456） | 5,796,528,128 | `Failed/OutOfmemory`（后随 DaemonSet 新模板被替换） |
| `chaos-mesh/chaos-controller-manager-b987dbf5c-vw46m` | 512 MiB（536,870,912） | 5,796,528,128 | `Failed/OutOfmemory`（残留至今） |

`vw46m` 的完整 message：

```text
Pod was rejected: Node didn't have enough resource: memory, requested: 536870912, used: 5796528128, capacity: 5802586112
```

源码口径（Kubernetes `v1.35.0`）：

- `pkg/kubelet/allocation/allocation_manager.go`：记录 `"Pod admission denied"`，`reason=OutOfmemory`；
- `pkg/scheduler/framework/plugins/noderesources/fit.go` 的 `fitsRequest`：`Capacity: nodeInfo.GetAllocatable().GetMemory()`、`Used: nodeInfo.GetRequested().GetMemory()`；
- `pkg/kubelet/lifecycle/predicate.go` 的 `InsufficientResourceError.Error()` 生成上述 message——所以这里的 `capacity` 实际是 **allocatable**（5,802,586,112），不是节点原始 capacity。
- 这 4 条 admission 决定写完仅约 46 秒后（17:25:07），宿主机再次 Panic 并卡死；这也是为什么 `vw46m` 的 `Failed` 状态被保留下来、没有后续控制器在 1 分钟窗口内处理它。

### 4.2 为什么节点 capacity 是 9.71 GiB，而实际 MemTotal 只有 5.71 GiB？

12-30 09:13 全集群冷启动时，worker02 以接近 10GiB 的 `MemTotal` 启动，kubelet 注册为 `capacity=10,179,372 Ki`（9.71 GiB）、`allocatable=8,401,708 Ki`（8.01 GiB）；之后 PVE 再次回收内存，但 kubelet 上报的 `capacity/allocatable` 是启动快照，**不随 `MemTotal` 变化**：

- 12-30 01:16Z 约 9.71 GiB → 01:21–01:31Z 每 ~20 秒降 0.29 GiB 至 5.71 GiB → 01:36–01:43Z 阶梯回升到 9.71 GiB。
- 截至排查时（15:44 CST / 07:44Z），worker02 实际 `MemTotal=5,985,068 kB`（5.71 GiB）、`MemAvailable=1,294,448 kB`（1.23 GiB），节点仍声明 `capacity=9.71 GiB`、`allocatable=8.01 GiB`。
- Prometheus 复核（`node_memory_MemTotal_bytes` vs `kube_node_status_capacity{resource="memory"}`）：

| 节点 | 实际 MemTotal | kubelet capacity | kubelet allocatable | MemTotal − capacity |
|---|---|---|---|---|
| master02 | 3.82 GiB | 3.82 GiB | 2.97 GiB | 0 |
| master01 | 5.78 GiB | 5.78 GiB | 4.59 GiB | 0 |
| worker01 | 5.71 GiB | 8.18 GiB | 6.48 GiB | **−2.47 GiB** |
| worker02 | 5.71 GiB | 9.71 GiB | 8.01 GiB | **−4.00 GiB** |
| worker03 | 7.75 GiB | 7.75 GiB | 6.06 GiB | 0 |
| m01 | 5.53 GiB | 5.53 GiB | 3.84 GiB | 0 |

- worker02 当前 Pod requests 已达 **5912 Mi（约 5.77 GiB，占 allocatable 72%）**，已经**超过物理 MemTotal 5.71 GiB**，更远超按实际内存重算的 allocatable（5.71 GiB − 1736 MiB ≈ 4.0 GiB）；limits 13984 Mi（占 allocatable 170%）。
- worker01 同样脱节：实际 MemTotal 5.71 GiB 但 capacity 8.18 / allocatable 6.48 GiB；requests 3934 Mi（59%）、limits 11892 Mi（179%）。这是 PVE 动态内存+全 VM 超分导致的集群级风险，不是 worker02 单点。

### 4.3 为什么 `kubectl get` 显示 `Unknown` 而不是 `OutOfmemory`

Pod 对象里同时有两层状态：

```text
.status.phase = Failed
.status.reason = OutOfmemory
.status.message = Pod was rejected: ... requested: 536870912, used: 5796528128, capacity: 5802586112
.status.containerStatuses[0].state.terminated = {
  exitCode: 255, reason: "Unknown",
  startedAt: 2026-12-28T11:04:44Z, finishedAt: 2026-12-29T09:24:10Z
}
```

- 12-29 17:19 宿主机 panic 时 VM 被强杀；17:24 VM 恢复启动时，kubelet/containerd 把上一个容器实例记为 `reason=Unknown`、exitCode 255（强制掉电/宿主机崩溃的典型表现），并将 `finishedAt` 记为恢复时刻 `09:24:10Z`。
- `kubectl get` 的 STATUS 列来自 `pkg/printers/internalversion/printers.go` 的 `printPod()`：先取 `pod.Status.Reason`（`OutOfmemory`），随后遍历普通容器，遇到 `container.State.Terminated != nil` 且 `Reason` 非空时执行 `reason = container.State.Terminated.Reason`，把 `Unknown` 覆盖到输出上。因此 **显示 Unknown 与 YAML 的 phase=Failed/reason=OutOfmemory 并不矛盾**，不是 kubectl 缓存或状态丢失。

验证命令：

```bash
kubectl -n chaos-mesh get pod chaos-controller-manager-b987dbf5c-vw46m \
  -o custom-columns=PHASE:.status.phase,REASON:.status.reason,CONTAINER_REASON:.status.containerStatuses[0].state.terminated.reason,EXIT:.status.containerStatuses[0].state.terminated.exitCode,FINISHED:.status.containerStatuses[0].state.terminated.finishedAt
# PHASE    REASON        CONTAINER_REASON   EXIT   FINISHED
# Failed   OutOfmemory   Unknown            255    2026-12-29T09:24:10Z
```

### 4.4 为什么 44 小时没人清理它？

- `vw46m` 的 owner 是旧 ReplicaSet `chaos-controller-manager-b987dbf5c`（12-28 11:03Z 创建，`rollme=n7bot`）；该 RS 已被新 RS `6474788594`（12-30 01:16:28Z，`rollme=TBDyx`）取代，`spec.replicas=0`。
- Deployment 默认 `revisionHistoryLimit=10`，旧的 0 副本 RS 会保留以便回滚（当前正好保留 10 个历史 RS）；RS 控制器在缩容/同步时只处理活跃 Pod（`IsPodActive` 过滤掉 `Succeeded/Failed`），因此这个已 `Failed` 的 Pod 既不被 ReplicaSet 删除，也没有新副本需求，变成“无主残留”。
- `selfHeal`/`prune` 的 ArgoCD 同步只管理清单里的资源；已绑定节点的 Pod 是 RS 的运行时产物，不会因为 Deployment 模板变化被自动清掉。
- 更直接地说：`vw46m` 17:24:21 被拒，17:25:07 整台宿主就卡死了；恢复后已是 12-30 09:13，新 RS 直接接管了 3 个副本，旧 RS 的 Failed Pod 从未进入任何清理路径。因此它只是一个**不影响可用性的陈旧状态对象**（当前 3 个新副本 3/3 Ready），但会一直污染 `kubectl get pod -n chaos-mesh` 的输出与巡检告警，需手工删除。

---

## 五、根因 B：`jpfzz` 10 次重启——worker03 inotify instance 耗尽

### 5.1 崩溃事实

- 12-30 09:13 全集群冷启动后 Pod 集中重建；ArgoCD 在 01:16Z 重新渲染 manifest 生成新 RS `6474788594`，**01:16:30Z** 创建 `jpfzz` 并调度到 **worker03**（不是 12-29 之前的旧 Pod 原地重启）。
- 从 01:16:30Z 创建到 01:37:22Z，容器连续崩溃 9 次、最后第 10 次退出（`lastState.terminated.reason=Error`、`exitCode=1`、`finishedAt=2026-12-30T01:37:22Z`）；kubelet 日志显示 CrashLoopBackOff 退避 `10s → 20s → ... → 5m`；在 5 分钟退避结束后于 **01:42:25Z** 启动成功并稳定运行（当前 `startedAt=2026-12-30T01:42:25Z`，restartCount=10）。
- 最后一次崩溃日志（`kubectl logs --previous`）：

```text
2026-12-30T01:37:22.645Z  ERROR  manager/internal.go:490  error received after stop sequence was engaged  {"error": "leader election lost"}
2026-12-30T01:37:22.645Z  ERROR  setup  chaos-controller-manager/main.go:208  unable to start manager  {"error": "too many open files"}
```

- 同 RS 另外两个副本 `6gmpz`（worker02）、`phgv4`（worker01）重启次数均为 **0**；说明不是 controller-manager 镜像/配置/Leader 选举的全局问题，而是 worker03 节点局部问题。

### 5.2 节点侧证据：inotify 额度打满

worker03 的 syslog 中 containerd 反复报错：

```text
level=error msg="failed to watch oom events"
  error="failed to get memory.events watch FD: failed to create inotify fd: too many open files"
```

- 首次出现于 12-27 19:02:56；合计 **43 次**，其中 **12-30 有 35 次**：
  - 09:14 × 11、09:15 × 4、09:16 × 3、09:17 × 2，09:19/09:22/09:27/09:32/09:37 各 1 次（正好覆盖全集群冷启动 Pod 风暴与 `jpfzz` 崩溃循环时段）；
  - 15:34 × 1、15:48 × 8、15:49 × 1（截至 15:49 排查时再次出现，说明根因仍在，**尚未修复**）。
- 同时 systemd-networkd-wait-online 也曾报 `Could not create manager: Too many open files`（12-28 起共 5 次）。
- worker03 当前 sysctl：

```text
fs.inotify.max_user_instances = 128
fs.inotify.max_user_watches   = 61013
fs.file-max                   = 9223372036854775807
/proc/sys/fs/file-nr          = 5472 0 9223372036854775807
```

- worker02 的 `max_user_instances` 同为 128，但 `failed to watch oom events` 为 **0 次**；差别在 Pod 密度：排查时（含当时两个 `node-debugger` 调试 Pod）worker01/02/03 的 Pod 数分别为 **31 / 44 / 61**，worker03 明显最高（全集群冷启动后 Pod 风暴期间同样最多）。

### 5.3 为什么不是 `RLIMIT_NOFILE` / 系统 fd 耗尽？

- `fs.inotify.max_user_instances` 是 **按真实 UID（root）在内核 user namespace 维度计数的 inotify 实例总数**，不是单个进程的 fd 上限；容器没有启用 userns remap 时，所有以 root 运行的进程共享这 128 个实例。
- 每个 fsnotify watcher（如 containerd 监控各容器 cgroup `memory.events` 的 OOM 事件、controller-runtime 的 `certwatcher` 监听 TLS 证书文件、其他组件的文件监听）都要占用一个 inotify instance。128 个实例被 61 个 Pod（多容器 Pod 更多）里的进程快速吃光后，`inotify_init1()` 返回 `EMFILE`，即使进程自身 `RLIMIT_NOFILE=524288`（容器内实际只开了约 12 个 fd）也无法创建新 watcher。
- `jpfzz` 启动时 controller-runtime 创建证书 watcher / 各 controller 启动 EventSource，任一环节 `fsnotify.NewWatcher()` 失败即 `too many open files`，manager 退出 → 容器 exit 1 → CrashLoopBackOff。节点上 Pod 数在 09:42 后回落（或部分 watcher 释放）后，退避到 01:42:25Z 的重启才成功。
- 同类报错在 15:48 再次出现，意味着若不调大限制，后续 Pod 重启/滚动时 `jpfzz` 或 worker03 上其他控制器仍可能再次崩溃循环。

---

## 六、根因 C：`chaos-dns-server` 重启 2 次只是宿主机两次宕机的计数

- `chaos-dns-server-7f68f9d95b-l9jj8` 创建于 12-12T14:00:59Z，RS `7f68f9d95b` 17 天未变；chart `chaos-dns-server-deployment.yaml` **没有** `rollme` 随机注解（已对照 v2.7.0 模板），因此不受每日滚动重建影响。
- 容器状态：`restartCount=2`，当前 `running.startedAt=2026-12-30T01:14:17Z`；`lastState.terminated={reason:Unknown, exitCode:255, startedAt:2026-12-29T09:24:50Z, finishedAt:2026-12-30T01:13:30Z}`。
- 两次重启分别对应宿主机的两次致命故障：
  1. **12-29 17:19 Panic#1**：worker02 VM 被强杀；17:24 VM 自动恢复时 kubelet 将旧容器记为 exit 255 `Unknown`，`chaos-dns-server` 于 17:24:50 CST（09:24:50Z）重新启动；
  2. **12-29 17:25:07 Panic#2 → 卡死 15h47m**：容器只再运行了约 17 秒，VM 随宿主停机，容器来不及写退出时间；12-30 09:13:30 CST（01:13:30Z）冷启动时 kubelet 将旧实例补记为 exit 255 `Unknown`（所以 `finishedAt` 看似在 12-30，实际运行截止 12-29 17:25:07），随后 09:14:17 CST 新实例启动。
- 无应用异常日志、无 OOMKilled（exit 137），属于宿主机级故障的正常连带；RS 未变化、Pod 位置（worker02）一直固定。

---

## 七、放大器：Helm 随机 `rollme` + ArgoCD 24h manifest cache

这条不是本次三个异常的直接根因，但它解释了**为什么每天都会出现新的 `chaos-controller-manager` RS**，也是 `jpfzz` 这类新 Pod 在 12-30 冷启动后必然出现、并暴露 worker03 inotify 问题的背景。

### 7.1 Chart 里的随机注解

Chaos Mesh `v2.7.0` 的 `helm/chaos-mesh/templates/controller-manager-deployment.yaml`：

```yaml
template:
  metadata:
    annotations:
      {{- /* it requires to reload the latest re-generated certs for mtls after helm upgrade*/}}
      rollme: {{ randAlphaNum 5 | quote }}
```

`chaos-daemon-daemonset.yaml` 在 `chaosDaemon.mtls.enabled` 时也有同样的 `rollme: {{ randAlphaNum 5 | quote }}`；当前 chaos-daemon Pod 注解带 `rollme: JTSkO`，说明 mTLS 开启，也会随模板重新渲染被重建。`chaos-dns-server-deployment.yaml` 无此注解。

实测历史：Deployment 的旧 RS 每天在 10:51–11:03Z（18:51–19:03 CST）左右产生一个 `rollme` 变化的新 RS，正好是一天一次：

| 创建时间（UTC） | RS | rollme |
|---|---|---|
| 2026-12-19T10:51:23Z | `6f758b69cf` | `reahB` |
| 2026-12-20T10:52:56Z | `7b96df59ff` | `ypU02` |
| 2026-12-21T10:54:52Z | `7996c7b88` | `sjMBY` |
| 2026-12-22T10:56:53Z | `7d59f6945b` | `AFPmk` |
| 2026-12-23T10:57:03Z | `5b8fc8dcbf` | `5ieRy` |
| 2026-12-24T10:57:12Z | `6f97cc6c` | `7wWV9` |
| 2026-12-25T10:59:28Z | `57bf9d7d4` | `RW0mS` |
| 2026-12-26T10:59:37Z | `5999bd87d8` | `33gFP` |
| 2026-12-27T11:02:49Z | `d57c7f9db` | `oKlOn` |
| 2026-12-28T11:03:04Z | `b987dbf5c` | `n7bot`（`vw46m` 所属） |
| **12-29 缺失** | — | —（17:25–12-30 09:12 全集群因宿主机卡死停机；17:24 的 ~1 分钟恢复窗口也不足以完成同步） |
| 2026-12-30T01:16:28Z | `6474788594` | `TBDyx`（当前 3 副本） |

### 7.2 为什么 24h 后会重新渲染

- ArgoCD `argocd-repo-server` 的 `--repo-cache-expiration` 默认 **24h0m0s**，文档说明其缓存包含 “app lists, app details, manifest generation, revision meta-data”；源码 `reposerver/cache/cache.go` 中 `ARGOCD_REPO_CACHE_EXPIRATION` 默认 `24 * time.Hour`。
- Application 的 `targetRevision` 固定为 `2.7.0`，Git/Helm 版本未变；但 24h 后 cache 过期，repo-server 重新执行 `helm template`。`randAlphaNum 5` 每次生成不同随机串 → Pod 模板 annotation 变化 → Deployment 创建新 RS 并滚动 3 个副本；DaemonSet 也重建 chaos-daemon Pod。
- 12-30 09:13 全集群冷启动后：worker03 上的 repo-server 于 01:14:37Z 重启；worker02 上的 application-controller 于 01:14:04Z 重启；repo-server 日志在 01:16:07Z 出现 `manifest cache miss`（`platform-chaos-mesh`），01:16:19Z 执行 `helm template . --name-template platform-chaos-mesh ...`，01:16:26–01:16:28Z ArgoCD operation `Succeeded (all tasks run)`，于是产生新 RS `6474788594` 和 3 个新 Pod（`phgv4`/`jpfzz`/`6gmpz`）。
- 结论：**即使不改任何 Git 配置，只要不在 chart 源头固定 `rollme`，这个每日滚动会一直发生**（ArgoCD 重启/缓存过期还会带来额外时点的滚动）。把 `repo-cache-expiration` 调长只能延后，不能根治。

---

## 八、影响评估

| 影响面 | 实际情况 | 风险等级 |
|---|---|---|
| PVE 宿主机 / 全集群可用性 | 12-29 17:25–12-30 09:12 全集群 K8s 6 节点 + Ceph 3 节点 + 监控全部停机 **15h47m**；根因坏内存 `CPU1_C1D0` 仍在机内，宿主 `kernel.panic=0`（再次 panic 不会自动重启）；坏内存还可能造成静默数据损坏 | **极高（单宿主 SPOF + 硬件故障未消除，可能复发）** |
| Chaos Mesh 控制面 | 12-30 09:16–09:42 `jpfzz` 单副本 CrashLoop（10 restarts）；另外 2 副本正常，ControllerManager 3/3 已恢复；旧 `vw46m` 残留；Chaos CR 全空，无实验受影响 | 中（若同时 2 副本异常或节点再出问题会降低冗余） |
| worker 资源安全 | worker02 kubelet 声明 8.01 GiB allocatable，实际 MemTotal 仅 5.71 GiB；requests 5912 Mi 已超物理内存；limits 13984 Mi；worker01 同样 capacity 8.18 vs MemTotal 5.71 GiB | **高**：下次内存回收/业务峰值可能触发再次 admission 拒绝、驱逐或 OOM |
| worker03 inotify | `max_user_instances=128` 未改；12-30 已出现 35 次 containerd OOM watch 失败，15:34–15:49 再次复发；排查时 Pod 数 61 为三 worker 最高 | **高**：`jpfzz` 类控制器/Pod 随时可能再次 CrashLoop |
| 监控与 GitOps 盲区 | 15h47m 全集群停机：Prometheus、Alertmanager、Grafana、Loki、ArgoCD、企微适配器全部不可用；期间无指标、无告警评估、无自动同步，且无集群外 deadman | **高**（本次 44h 异常无告警的直接原因） |
| 数据库 / 存储 | Ceph 3 节点与 `pg16-ceph-4`（CNPG）同期停机 15h47m，12-30 01:15:44Z 恢复；需另行核对数据一致性、备份与主从切换记录 | 待评估（叠加坏内存静默损坏风险） |
| 其它业务 Pod | 同批被拒的 `china-study-free-6qj2k`、`tekton-operator-proxy-webhook-shvf4` 仍为 Failed/OutOfmemory 残留；它们的 RS 已在 worker01 拉起替代 Pod，但替代 Pod 重启 82/83 次 CrashLoopBackOff，是**独立的业务应用故障**，需另行排查 | 中（独立问题叠加） |
| 日常滚动噪音 | 每天随机 `rollme` 触发 controller-manager 全量滚动 + chaos-daemon 重建；增加冷启动 Pod 风暴并发压力，干扰排障 | 中 |

---

## 九、修复与加固建议

### P0（当天/次日处理）

1. **处理 PVE 宿主机坏内存（最高优先级）**

- 按 [PVE 复盘](../../12-proxmox-pve/notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md) 的结论处置：更换 `CPU1_CH1_DIMM0`（16GB Hynix `HMA42GR7MFR4N-TF`，S/N `80AD011527244BD792`）；更换前先备份/迁出该宿主上的重要 VM；若换条后同槽位仍报 ECC，再查 CPU1 内存控制器/主板槽位，并用 memtest86+ 全量验证。
- 安装 `rasdaemon`（+ 可选 `mcelog`）持续记录 CE/UE，别等下次 panic 再翻 pstore；配置 `kernel.panic=10`（sysctl 或 GRUB `panic=10`）并启用 IPMI 硬件看门狗，避免再次 panic 后僵死等人工；在监控侧对 BMC SEL `Uncorrectable ECC` / `machine check exception` 事件告警。
- 单台 PVE 承载全部 K8s + Ceph 是最大单点：硬件修复前避免非必要重启/升级，修复后评估把关键负载迁到第二台宿主或拆分故障域。

2. **清理陈旧 Failed Pod（只删已无副本需求的残留）**

```bash
# chaos-mesh：owner RS b987dbf5c 已 desired=0，删除安全
kubectl -n chaos-mesh delete pod chaos-controller-manager-b987dbf5c-vw46m

# 其余两个同批被拒的残留（对应 RS 已在 worker01 有替代 Pod，可清理旧 Failed 对象）
kubectl -n china-study-free delete pod china-study-free-5fd6bc8569-6qj2k
kubectl -n tekton-pipelines delete pod tekton-operator-proxy-webhook-68d9d74f66-shvf4
```

清理前先确认 owner RS 状态与业务副本；更通用的盘点方式：

```bash
kubectl get pods -A -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name,PHASE:.status.phase,REASON:.status.reason,NODE:.spec.nodeName | awk '$3=="Failed" || $4=="OutOfmemory"'
```

3. **修复 worker03（及所有节点）inotify 上限并持久化**

```bash
cat >/etc/sysctl.d/99-k8s-inotify.conf <<'EOF'
fs.inotify.max_user_instances = 1024
fs.inotify.max_user_watches = 524288
EOF
sysctl --system
# 验证
sysctl fs.inotify.max_user_instances fs.inotify.max_user_watches
```

- 用 Ansible/IaC 下发到全部节点并纳入节点基线；`1024` 相对当前 `128` 留出约 8 倍余量（worker03 排查时 61 Pod；集群扩容后可再评估 2048）。
- 同步观察 `journalctl -u containerd`/`/var/log/syslog` 是否仍出现 `failed to watch oom events`、`Too many open files`；验证 `jpfzz` 及其他控制器不再因 EMFILE 崩溃。

4. **消除 worker01/worker02 的“虚假容量”与宿主内存超分**

- 先量化：worker02 实际 MemTotal 5.71 GiB，但 kubelet capacity 9.71 / allocatable 8.01 GiB；worker01 实际 5.71 GiB，capacity 8.18 / allocatable 6.48 GiB。worker02 当前 requests 5912 Mi 已超过实际物理内存，limits 13984 Mi（allocatable 170%）。
- PVE 侧：确认 balloon 行为（当前 VM 配置只有 `memory: 10240`，无显式 balloon 配置；宿主 62GiB 承载 `memory` 配置合计 64GiB、guest 实际 MemTotal 约 61.5GiB 的 9 台 VM + 宿主/QEMU 开销，必然依赖动态回收）。要把 worker01/02 设为固定内存，必须先降低超分（缩减/迁移 VM、加宿主内存或增加第二台宿主），否则只是把回收压力转给别的 VM。
- K8s 侧：按**最小保证内存**重新规划 requests。若 worker02 最低只有 5.71GiB，扣除 kubelet 预留 1736MiB 后 allocatable 约 4.0GiB，而现有 requests 5912Mi 超出约 1.76GiB，必须迁移/缩减 Pod 或扩容节点；同时把 limits 超卖从 170% 降到合理范围（先用 `kubectl describe node` 找 requests/limits 大户）。
- 修复后验证：

```bash
awk '/MemTotal|MemAvailable/{print}' /proc/meminfo           # 节点内（或通过 node-exporter）
kubectl get node worker02 -o jsonpath='{.status.capacity.memory}{" / "}{.status.allocatable.memory}{"\n"}'
kubectl describe node worker02 | sed -n '/Allocated resources/,/Events/p'
# Prometheus 侧对比（修复后应接近 0 偏差）：
# node_memory_MemTotal_bytes  vs  kube_node_status_capacity{resource="memory"}
```

- 同时核对 `systemReserved/kubeReserved/evictionHard` 与真实内存一致；当前 `MemoryPressure=False` 只说明最近没触发驱逐，不代表容量安全。
- 监控栈（Prometheus/Alertmanager/Grafana）与 ArgoCD application-controller 目前都落在 worker02；在宿主内存超分未解决前，至少给它们加反亲和/迁出，避免与动态回收赛跑（HA/外部 deadman 见 P1）。

5. **固定 Chaos Mesh 的 `rollme`，停止无意义的每日滚动**

- 根治方式：把 Chaos Mesh chart `2.7.0` **vendor 到平台 GitOps 仓库**（或维护内部 fork），将 `controller-manager-deployment.yaml` 与 `chaos-daemon-daemonset.yaml` 中的

```yaml
rollme: {{ randAlphaNum 5 | quote }}
```

改为固定值（如 `rollme: "2.7.0"`），仅在真正升级 chart / 需要重载 mTLS 证书时手工变更该值；同步移除/管理 Application 对 `https://charts.chaos-mesh.org` 的直接依赖。这样既保留 chart 注释要求的“升级后重载证书”语义，又不再每次渲染都生成新 RS。
- 不要只依赖 ArgoCD `ignoreDifferences` 或延长 `--repo-cache-expiration`：前者只在对比阶段忽略差异，任何一次 sync（包括控制器重启、手工 sync、selfHeal 触发的同步）仍会把新随机值 apply 下去；后者只能把每日滚动延后，缓存失效或重启后仍会发生。
- 若短期无法 vendor chart，可临时在 ArgoCD Application 上对 `rollme` 注解配置 `ignoreDifferences` 作为止血，但仍要尽快完成固定化；改动后验证 `kubectl -n chaos-mesh get rs -l app.kubernetes.io/component=controller-manager` 不再每日新增 RS。
- 观察 `chaos-daemon`：其 `rollme` 受 `chaosDaemon.mtls.enabled` 控制，固定 chart 时两个模板都要处理。

### P1（一周内）

1. **节点/VM 变更与日志留存规范化**：本次宿主机重启根因已由 PVE pstore/BMC 确认，不再需要查“发起方”；后续 VM 重启/内核升级仍必须逐节点 `kubectl drain --ignore-daemonsets --delete-emptydir-data` → 重启/验证 `MemTotal/capacity/Ready` → `uncordon`，禁止多节点并发；给 guest 启用持久化 journald（`/etc/systemd/journald.conf` `Storage=persistent`），避免下次只能靠 guest 日志碎片猜测。
2. **补齐监控/告警盲区**：
   - Prometheus/Alertmanager 改 HA（至少 2 副本 + 反亲和/PDB）；Grafana/Loki 也避免单点。但注意：所有 VM 都在同一台 PVE 宿主上，**同宿主的多副本不跨故障域**；真正兜底必须靠集群外 deadman（外部主动探测 Prometheus `/-/ready`、`/api/v1/query` 或接收 Watchdog 心跳的独立接收端）和独立告警通道。
   - ArgoCD application-controller / repo-server 做 HA 或反亲和，至少不要同时落在一个被内存回收的 worker 上。
   - 增加节点/资源事件告警：`kube_node_status_condition{condition="Ready",status="true"} != 1`、node-exporter/KSM `up`、节点内存 available 低于阈值、`node_memory_MemTotal_bytes` 与 `kube_node_status_capacity{resource="memory"}` 偏差告警（如偏差 > 10% 持续 5m）、Pod `phase=Failed` 持续 >10m、容器重启速率/单 Pod 重启次数突增、日志关键字 `Pod admission denied` / `too many open files`（Loki 或 node 日志采集规则）。
   - 把 PVE 侧 `Uncorrectable ECC` / MCE / 宿主 boot 变化纳入外部监控（本次 11-20 到 12-29 之间完全无人察觉）。
3. **排查独立业务故障**：`china-study-free` 与 `tekton-operator-proxy-webhook` 的替代 Pod 在 worker01 上 CrashLoopBackOff（82/83 次重启），查看 `kubectl logs --previous` 找出应用自身原因；不要和本次宿主/OOM 事故混为一谈。
4. **架构层**：单台 PVE 承载全部 K8s + Ceph，无第二宿主、无独立存储；这是 [infra-topology-truth](../../00-cluster-overview/notes/infra-topology-truth.md) 早已指出的最大风险，本次已实际发生。要提升可用性只能加第二台 PVE / 迁移关键 VM / 外部存储；若定位为实验环境，应在仓库明确可接受的停机时间，别按生产承诺。

### P2（持续）

- 节点 Pod 密度治理：worker03 排查时 61 个 Pod（含 2 个调试 Pod）明显高于 worker01/02；设置每节点 Pod 上限/调度均衡，减少单节点 inotify/watcher/fd 压力。
- 把本次的排查命令沉淀为只读巡检脚本/runbook（admission denied、Failed Pod、inotify 错误、MemTotal vs capacity、ArgoCD 每日 RS 变化），加入周检。
- 节点扩容或升级后重新核对 kubelet 预留（systemReserved/kubeReserved/evictionHard）与真实内存、QoS 分布、limits 超卖比（当前 worker02 limits 达 allocatable 170%）。

---

## 十、排查命令附录

```bash
# 0) PVE 宿主机侧根因（在 teacher 上执行；详见 12 章 PVE 复盘）
journalctl --list-boots
ls -R /var/lib/systemd/pstore/
ipmitool sel elist
ipmitool sel get 0x7de          # 本次 Uncorrectable ECC 记录

# 1) 观察 Pod 状态（STATUS 列会被容器 terminated.reason 覆盖，务必结合 -o json/custom-columns）
kubectl get pod -n chaos-mesh -o wide
kubectl -n chaos-mesh get pod chaos-controller-manager-b987dbf5c-vw46m -o json | jq '.status.phase,.status.reason,.status.message,.status.containerStatuses[0].state'

# 2) 查看 RS/rollme 滚动历史
kubectl -n chaos-mesh get rs -l app.kubernetes.io/component=controller-manager \
  -o custom-columns=NAME:.metadata.name,DESIRED:.spec.replicas,ROLLME:.spec.template.metadata.annotations.rollme,CREATED:.metadata.creationTimestamp

# 3) 节点内存真相：容量/可分配 vs 实际 MemTotal
kubectl get node worker02 -o json | jq '{capacity:.status.capacity.memory,allocatable:.status.allocatable.memory}'
awk '/MemTotal|MemAvailable/{print}' /proc/meminfo
# 或通过 Prometheus 对比所有节点：
#   node_memory_MemTotal_bytes
#   kube_node_status_capacity{resource="memory"}
#   kube_node_status_allocatable{resource="memory"}

# 4) node-debugger 取证（本次使用，完成后已删除；hostNetwork/hostPID + hostPath /host）
kubectl debug node/worker02 --image=nicolaka/netshoot -- tail -f /dev/null
# 进入后（示例）：
#   grep "Pod admission denied" /host/var/log/syslog
#   grep "failed to watch oom events" /host/var/log/syslog
#   chroot /host last -x -F
#   cat /proc/sys/fs/inotify/max_user_instances
#   grep "apiserver" /host/var/log/... 按需
kubectl delete pod node-debugger-worker02-xxxxx

# 5) worker03 inotify 与 containerd 错误
grep "failed to watch oom events\|Too many open files" /host/var/log/syslog | tail -20
cat /proc/sys/fs/inotify/max_user_instances /proc/sys/fs/inotify/max_user_watches
cat /proc/sys/fs/file-nr

# 6) jpfzz 最近一次崩溃日志（当前容器已恢复，--previous 取上一次退出的容器）
kubectl -n chaos-mesh logs chaos-controller-manager-6474788594-jpfzz --previous | tail -40

# 7) Prometheus 查询节点 boot 时间（恢复后）
kubectl -n monitoring exec prometheus-prometheus-prometheus-0 -c prometheus -- \
  wget -qO- 'http://localhost:9090/api/v1/query?query=node_boot_time_seconds'

# 8) ArgoCD 同步/缓存证据
kubectl -n argocd get app platform-chaos-mesh -o yaml | grep -A12 'operationState'
kubectl -n argocd logs deploy/argocd-repo-server | grep -E 'platform-chaos-mesh|helm template|manifest cache'
```

### 源码与外部依据

- 宿主机根因与时间线：[PVE 宿主机意外重启复盘](../../12-proxmox-pve/notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md)（pstore MCE、BMC SEL、人工 BMC 恢复、坏 DIMM 定位与防复发）。
- 拓扑单点：`docs/00-cluster-overview/notes/infra-topology-truth.md`、`docs/00-cluster-overview/assets/current-state.md`（K8s 6 节点 VM 119–124 + Ceph 3 节点 VM 116–118 全在 PVE `teacher`）；`docs/12-proxmox-pve/assets/vm-configs/123.conf.before-discard`（worker02 `memory: 10240`）。
- Kubernetes `v1.35.0`：`pkg/kubelet/allocation/allocation_manager.go`（`Pod admission denied`）、`pkg/kubelet/lifecycle/predicate.go`（`InsufficientResourceError` message）、`pkg/scheduler/framework/plugins/noderesources/fit.go`（`fitsRequest` 中 `Capacity=allocatable`、`Used=requested`）、`pkg/printers/internalversion/printers.go`（`printPod` 中容器 terminated reason 覆盖 Pod reason）。
- Chaos Mesh `v2.7.0`：`helm/chaos-mesh/templates/controller-manager-deployment.yaml`、`helm/chaos-mesh/templates/chaos-daemon-daemonset.yaml`（随机 `rollme`）；`chaos-dns-server-deployment.yaml` 无 `rollme`。
- ArgoCD `v3.5.3`：`argocd-repo-server --repo-cache-expiration` 默认 `24h0m0s`（缓存含 manifest generation）；`reposerver/cache/cache.go` 的 `ARGOCD_REPO_CACHE_EXPIRATION` 默认 `24h`；官方文档 Operator Manual → `argocd-repo-server`。
