# 03 · K8s 集群运维：巡检审计、扩缩容与节点改造

> **主题**：集群巡检方法论、自动扩缩容决策、节点 CPU 改造、负载均衡方案
> **实测**：2026-10~11 历史实测（B 级）；水位数字以 current-state 为准
> **原篇索引**：见 §6

---

## 1. 概念：巡检三问

磁盘去哪了？资源谁在吃？哪些能删？——巡检的三个基本问题，对应三层观测：节点层（df/内存）、集群层（TopPods/事件）、资产层（镜像清单）。

## 2. 巡检实践（k8s-cluster-audit 方法论）

**磁盘巡检**（2026-10-03 实测结论：containerd 是绝对主导，kubelet 镜像 GC 受 85% 阈值门控从未触发——镜像滞留靠 containerd GC 被动触发）：

```bash
df -h /                                   # 根分区水位
crictl ps -a | wc -l                      # 镜像/容器清单
kubectl top nodes                         # 资源水位（注意：缺 cgroup 指标时虚低）
kubectl top pods -A --containers          # 消耗 Top
```

**资源巡检**：节点 allocatable vs request/limit 总和（超卖比）；TopPods 定位大户。

**镜像清理**（审计 Tier 1/2 分级）：集群级废弃镜像安全删（~7.2GB）；节点级闲置谨慎删（~5.4GB）——先 `crictl rmi --dry` 思路核验。

## 3. 自动扩缩容：HPA vs VPA 决策（compassio 实战）

| 维度 | HPA | VPA |
|---|---|---|
| 改什么 | 副本数 | 单 Pod 资源 request/limit |
| 适合 | 无状态、流量驱动 | 资源画像（Off 模式） |
| 冲突 | — | VPA Auto 与 HPA 同时改 CPU 会冲突 |

**本集群结论**（2026-11-09）：compassio 用 **HPA，触发条件以"学生真实等待 LLM 的 P95"为主，CPU 兜底**；VPA 只用 Off 模式做画像。原因：单纯 CPU HPA 可能不触发或触发过晚（LLM 等待才是真瓶颈）。落地配置见原篇。

## 4. 节点 CPU 改造：x86-64-v3 迁移（2026-11-09）

**背景**：标准 Ceph-CSI v3.18.2 镜像要求 v3（06 章 ImagePullBackOff 事故的根因之一）。

```bash
# PVE 侧改 VM CPU model（qm set <vmid> --cpu x86-64-v3）
# 验证（节点内）
grep -o 'v3' /proc/cpuinfo | head -1    # lscpu flags 含 v3 特征
```

**结果**：6 台 VM 全部 `x86-64-v2-AES → x86-64-v3` ✅。**注意**：CPU 型号变更需 VM 重启；改前确认所有镜像/内核支持 v3 指令集。

## 5. Pod 负载均衡方案（pod-load-balancing-plan）

节点级不均（3 worker 负载差）的方案谱系：HPA（应用层）→ 调度器打分（default 打分插件）→ 显式权重（nodeSelector/affinity）→ 自建均衡器。结论与集群实测见原篇。

## 6. 推荐规范

- **巡检节奏**：磁盘/资源每周；镜像清理按月（Tier 分级）；水位 >80% 告警
- **扩缩容**：无状态 HPA（业务指标优先）；VPA 仅 Off 画像；有状态靠副本数而非单机扩容
- **节点改造**：CPU/内核变更先单节点试点（线 1 方法论），全量前留 etcd 快照
- **default ns 治理**：Pod 来源与关联资源审计（default-ns-pod-provenance）——避免"谁部署的都不知道"

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [notes/k8s-cluster-audit-2026-10-03.md](../notes/k8s-cluster-audit-2026-10-03.md) | 磁盘/资源巡检全报告 + Tier 镜像清理 |
| [notes/K8s-1.35-审计报告.md](../notes/K8s-1.35-审计报告.md) | 1.35 升级后合规审计 + 工具链版本 |
| [notes/compassio-autoscaling-analysis-20261109.md](../notes/compassio-autoscaling-analysis-20261109.md) | HPA vs VPA 决策与落地 |
| [notes/cpu-v3-migration-2026-11-09.md](../notes/cpu-v3-migration-2026-11-09.md) | 6 节点 CPU v3 迁移实录 |
| [notes/pod-load-balancing-plan-20261003.md](../notes/pod-load-balancing-plan-20261003.md) | 节点负载均衡方案 |
| [notes/default-ns-pod-provenance.md](../notes/default-ns-pod-provenance.md) | default ns Pod 来源审计 |
