# 04 · Pod 故障排查实战实验室：8 故障演练

> **主题**：Pod 八类典型故障的注入、排查与修复——从表象到定位层的完整决策链
> **实测**：2026-12-13 故障实验室（故障注入 A 级：本人逐项注入验证；学员排查输出 B 级：会话实录）；方法论见 [notes/fault-lab/00](../notes/fault-lab/00-故障排查方法论.md)
> **配套**：8 个故障 YAML（`../assets/fault-lab/fault-01..08.yaml`）+ 8 个 runbook（`../notes/fault-lab/`）

---

## 1. 概念：为什么做故障注入

**故障注入（Fault Injection）**：主动制造已知故障，验证排查能力——与混沌工程（guides/03）同源，但目标是**人**而非系统。

**实验室设计**：8 个故障覆盖 Pod 生命周期的全部典型失败点——调度（3 个）、镜像（2 个）、进程（2 个）、静默（1 个）。每个故障**表象相同、根因不同**——这是排查能力的核心训练：**同表象不同根因的区分**。

## 2. 原理：Pod 失败的分层模型

```text
Pod 创建
  ├─ 调度层（default-scheduler）：资源/标签/taint 匹配 → 失败 = Pending
  │    └─ 存储层（persistentvolume-controller）：PVC 供给 → 失败 = PVC Pending
  ├─ 镜像层（kubelet）：拉取镜像 → 失败 = ImagePullBackOff
  └─ 进程层（kubelet）：启动进程 → 失败 = CrashLoopBackOff / OOMKilled
```

**定位第一原则**：事件的 `From:` 字段秒定位责任组件——scheduler（调度）/ kubelet（镜像与进程）/ pv-controller（存储）。

## 3. 关键配置：故障注入的构造法

| 故障 | 构造要点 | 实测注记 |
|---|---|---|
| CPU 不足 | request 超节点 allocatable（`cpu: "100"` = 100 核——单位陷阱） | worker allocatable 5.6 核 |
| selector 无匹配 | nodeSelector 写不存在的 label | 节点 zone 只有 test-a/test-b |
| SC 不存在 | storageClassName 写错名 | 集群只有 ceph-rbd-sc/nfs-sc |
| 镜像名错 | 不存在的 tag | 镜像源返回 403 |
| 私有仓库无凭据 | 真实 Harbor IP + 无 imagePullSecrets | **Harbor 匿名返回 not found 而非 401**（不泄露仓库存在性） |
| 命令错 | `command: exit 1` | 无日志——静默失败 |
| OOMKilled | limit < 需求——**nginx 4Mi 跑在 16Mi limit 下不触发**，需"启动即分配大内存"负载 | Exit 137 = SIGKILL |
| 无日志 | `command: sleep 600` | State Running + Ready True——活着但静默 |

## 4. 本集群真实实践（2026-12-13 实测，A 级注入 + B 级排查）

| # | 故障 | 表象 | 定位层 | 决定性证据 | 修复 |
|---|---|---|---|---|---|
| 1 | CPU 不足 | Pending | scheduler | `Insufficient cpu`（request 100 核 vs allocatable 5.6） | delete pod |
| 2 | selector 无匹配 | Pending | scheduler | `didn't match node affinity/selector`（label 核对） | delete pod |
| 3 | SC 不存在 | PVC Pending | pv-controller | `ProvisioningFailed ... not found`（SC 对照） | delete pvc |
| 4 | 镜像名错 | ImagePullBackOff | kubelet | `403 Forbidden`（tag 不存在）+ x122 退避 | delete pod |
| 5 | 私有仓库无 secret | ImagePullBackOff | kubelet | `not found`（Harbor 匿名被拒）+ ns 无 secret | delete pod |
| 6 | 命令错 | CrashLoopBackOff | kubelet | `Last State: Terminated / Exit 1`（Command 可见） | delete pod |
| 7 | OOMKilled | CrashLoopBackOff | kubelet | `Last State: OOMKilled / Exit 137`（limit 16Mi < 需求 64Mi） | delete pod |
| 8 | 无日志 | Running（无输出） | —（正常） | `State: Running / Ready: True / Restart 0` + exec 验证进程 | delete pod |

**学员排查质量实录**：8 个故障全部定位到正确根因；故障 5 差一环（未核对 pod spec 的 imagePullSecrets——已补）；**最有价值的追问**：cgroup OOM 判定的是"容器用量超容器自己的 limit"而非节点内存——limit 是容器自己的天花板。

## 5. 故障排查决策树（8 故障浓缩）

```text
get pod → STATUS
├─ Pending → describe → Events From?
│   ├─ default-scheduler → Insufficient cpu（资源）/ selector（标签）/ taint
│   └─ persistentvolume-controller → ProvisioningFailed（SC 不存在）
├─ ImagePullBackOff → kubelet → 403（镜像名错）/ not found（私有仓库无凭据）
├─ CrashLoopBackOff → Last State?
│   ├─ Terminated/Exit 1 → 命令主动退出
│   └─ OOMKilled/Exit 137 → cgroup limit 超限
└─ Running 无日志 → State Running + Ready True → 静默命令（不是故障）
```

**同表象区分表**：

| 表象 | 区分器 |
|---|---|
| Pending ×3 | 事件 From（scheduler vs pv-controller）+ 消息措辞 |
| ImagePullBackOff ×2 | 错误措辞：403（镜像源）vs not found（Harbor） |
| CrashLoopBackOff ×2 | Last State.Reason：Error vs OOMKilled |
| 无日志 vs 静默失败 | State Running（活着）vs Last State Terminated（死了） |

## 6. 推荐规范

- **排查顺序**：get（状态）→ describe（事件+Last State）→ logs --previous（崩溃前输出）→ exec（进程验证）——四步不跳
- **事件 From 字段第一**：scheduler/kubelet/pv-controller 分工明确，先看谁在说话
- **Exit Code 解码**：137 = SIGKILL（cgroup OOM）；1 = 应用错误；OOM 不给清理机会——logs 常空
- **"镜像不存在"先想私有仓库**：Harbor 匿名返回 not found——排查私有仓库故障先查 imagePullSecrets
- **空日志是线索不是噪音**：State Running + 空日志 = 静默命令（正常）；Last State Terminated + 空日志 = 静默失败（查命令）
- **实验室纪律**：注入 → 学员自查（不代查）→ 评价 → 修复——故障注入的目的是训练排查，不是演示

## 7. 原篇索引

| 原篇（notes/fault-lab/） | 整合内容 |
|---|---|
| [00-故障排查方法论.md](../notes/fault-lab/00-故障排查方法论.md) | 决策树、区分表、6 知识点、命令速查 |
| [01~08](../notes/fault-lab/) | 8 个故障 runbook（注入 YAML、排查命令、修复、实测注记） |
| [assets/fault-lab/](../assets/fault-lab/) | 8 个故障注入 YAML（可复现） |
