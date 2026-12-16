# 06 · 节点/调度/权限层故障排查实战实验室：8 故障演练

> **主题**：节点健康（NotReady/磁盘压力）、调度约束（污点/亲和性）、副本与更新语义（HPA/ConfigMap 热更新）、RBAC 权限、存储供给——八类故障的注入、排查与修复
> **实测**：2026-12-14/16 故障实验室（故障注入 A 级：本人逐项注入验证，含 SSH 停 kubelet/fallocate 磁盘压力等真实操作；学员排查输出 B 级：会话实录）；方法论见 [notes/fault-lab/w3/00](../notes/fault-lab/w3/00-W3节点调度权限层故障方法论.md)
> **配套**：8 个故障 YAML/命令（`../assets/fault-lab/w3-*.yaml`）+ 8 个 runbook（`../notes/fault-lab/w3/`）

---

## 1. 概念：节点/调度/权限层的故障面

```text
节点健康（kubelet 自报 + kubelet 行为）
  ├─ NotReady：kubelet 停 → condition Unknown → taint 自动打（隔离）
  └─ 磁盘压力：kubelet 驱逐管理器按 QoS 牺牲 Pod
调度约束（scheduler 过滤 + 亲和性打分）
  ├─ taint/toleration：节点声明"不接什么"，Pod 声明"能忍什么"
  └─ affinity：required（硬，错=Pending）vs preferred（软，错=静默落任意节点）
权限与更新语义（控制器 reconcile）
  ├─ RBAC：SA token 的 API 读取受 RoleBinding 约束（挂载走节点凭据不受约束）
  ├─ HPA：replicas 的所有者——手工 scale 被 reconcile 还原
  └─ ConfigMap：kubelet 同步文件（~60s）≠ 进程 reload（应用自己负责）
```

## 2. 原理：三个"归属"机制

**condition 的归属**：node condition 是 kubelet 的自报状态——手工 patch 会被心跳纠正；持久 NotReady = kubelet 真停（node controller 等 40s grace 后打 taint 隔离）。

**replicas 的归属**：HPA 的 scaleTargetRef 指向 Deployment——HPA 是 replicas 的所有者，手工改 spec.replicas 会被 reconcile 还原（SuccessfulRescale 事件实锤）。

**文件与进程的归属**：ConfigMap → 容器文件是 kubelet 的活（周期同步 ~60s）；容器文件 → 进程内存是应用自己的活（多数应用 boot 时读一次）——**K8s 只保证文件同步，不保证进程 reload**。

## 3. 关键配置：故障注入的构造法

| 故障 | 构造要点 | 实测注记 |
|---|---|---|
| 节点 NotReady | patch condition（瞬时）vs SSH 停 kubelet（持久） | kubelet 心跳 ~2 分钟纠正 patch；真实停 kubelet 才持久 |
| 磁盘压力 | fallocate 瞬间占 GB 级（不用 dd） | 驱逐按 QoS 排序；没低 QoS 可牺牲则节点卡压力 |
| 污点不匹配 | taint + 无 toleration 的定向 Pod | 污点只挡定向该节点的 Pod（普通调度落别处） |
| affinity 错 | preferred 声明不存在的 zone | **软约束静默失效**——无事件无报错 |
| HPA 顶满 | min=2 max=3 + 手工 scale 5 | HPA 兜底还原（SuccessfulRescale）；需容器有 CPU request |
| ConfigMap 热更新 | 启动时读一次存内存的命令 | 两层时间差：kubelet ~60s + 进程不 reload |
| RBAC 不足 | 专属 SA（零权限）+ API 读 Secret | 挂载方式天然绕过 SA 权限 |
| SC 不存在 | storageClassName 写错名 | 与 W1-3 同源（事件层 vs 资源层两视角） |

## 4. 本集群真实实践（2026-12-14/16 实测，A 级注入 + B 级排查）

| # | 故障 | 表象 | 定位层 | 决定性证据 | 修复 |
|---|---|---|---|---|---|
| 1 | 节点 NotReady | worker03 NotReady | 节点层 | `NodeStatusUnknown` + taint 三件套自动打 | systemctl start kubelet |
| 2 | 磁盘压力驱逐 | worker02 DiskPressure True | 节点层 | `EvictionThresholdMet` + ImagePullBackOff 连锁 | rm 填充文件（自愈） |
| 3 | 污点不匹配 | 定向 Pod Pending | 调度层 | `4 untolerated taint(s)` + 加容忍放行 | 去污点 |
| 4 | affinity 错 | 37h 无报错落错节点 | 调度层 | preferred 声明 `zone=test-z`（不存在） | delete pod |
| 5 | HPA 顶满 | scale 5 被还原 | 控制器层 | `SuccessfulRescale: above Spec.MaxReplicas` | 扩 maxReplicas/暂停 HPA |
| 6 | ConfigMap 热更新 | 文件 v2 进程 v1 | 更新语义层 | exec cat=v2 + 日志=v1 分离 | 重启进程 |
| 7 | RBAC 不足 | CrashLoop + Forbidden | 权限层 | `auth can-i`=no + RoleBinding 修复自愈 | Role+RoleBinding |
| 8 | SC 不存在 | PVC Pending | 存储层 | `ProvisioningFailed ... not found`（x62） | delete pvc |

**修复过程两个真实坑**（已记入 runbook）：RoleBinding 跨行输入被 `--` 吞掉 serviceaccount 参数（subjects 空=谁都没授权）；CrashLoopBackOff 修复后旧容器日志仍是旧的（退避延迟，重建验证）。

## 5. 故障排查决策树（8 故障浓缩）

```text
节点异常 → describe node：NodeStatusUnknown（kubelet 停）/ DiskPressure（fallocate 类）
调度异常 → FailedScheduling：untolerated taint（污点）/ selector（标签）
  Pod 落点不对但无报错 → preferred 亲和性静默失效
副本异常 → scale 被还原 → describe hpa SuccessfulRescale（HPA 接管）
更新异常 → ConfigMap 更新没生效 → 文件（exec cat）vs 进程（logs）分离 → 重启
权限异常 → Forbidden 日志 → auth can-i --as=SA → RoleBinding subjects 核对
存储异常 → PVC Pending → SC NotFound（资源层）/ ProvisioningFailed（事件层）
```

## 6. 推荐规范

- **节点隔离两手段**：cordon（不接新 Pod）vs NotReady taint（健康信号+驱逐存量）——维护节点先 cordon 再处理
- **软约束慎用**：preferred 亲和性错静默失效——数据亲和性这类关键约束用 required（错了显形）
- **HPA 的 replicas 归属**：临时扩容扩 maxReplicas 或暂停 HPA，不 scale Deployment
- **配置生效两条路**：应用监听文件变化（inotify/SIGHUP）或重启——K8s 不替你 reload
- **RBAC 最小授权**：SA → RoleBinding → Role 三层核对；修复后重建验证（CrashLoop 退避延迟）
- **磁盘压力预防**：水位 <80% 告警；fallocate 类突发（容器日志膨胀）纳入巡检

## 7. 原篇索引

| 原篇（notes/fault-lab/w3/） | 整合内容 |
|---|---|
| [00-W3节点调度权限层故障方法论.md](../notes/fault-lab/w3/00-W3节点调度权限层故障方法论.md) | 决策树、区分表、10 知识点、命令速查 |
| [w3-01~08](../notes/fault-lab/w3/) | 8 个故障 runbook（注入方法、排查命令、修复、实测注记） |
| [assets/fault-lab/](../assets/fault-lab/) | W1+W2+W3 全部 25 个故障注入 YAML/命令 |
