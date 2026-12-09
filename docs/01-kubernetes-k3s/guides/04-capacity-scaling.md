# 04 · 容量规划与弹性伸缩：Cluster Autoscaler、KEDA

> **主题**：容量规划方法论、Cluster Autoscaler、KEDA 事件驱动伸缩
> **实测**：Autoscaler/KEDA 集群内无（F 级）；compassio HPA 为实测（B 级，01 章 guides/03）
> **知识来源**：官方文档消化（D 级）

---

## 1. 容量规划方法论（本集群实测基线）

**容量三问**：

```text
当前水位多少？（节点 allocatable vs request/limit 总和——超卖比）
增长趋势如何？（PV/会话/请求量的时间序列）
何时扩？（水位线：70% 预警 / 85% 扩容评估）
```

**本集群基线（2026-12-09 实测，00 章 current-state）**：
- 6 节点（3cp+3worker），42 vCPU/61.5GiB 承载双集群
- m01 磁盘 92%、available 内存 1.8Gi——**本集群的真实容量压力在节点磁盘/内存，不在 Pod 调度**
- compassio HPA 已落地（LLM 等待 P95 触发，01 章 guides/03）

## 2. Cluster Autoscaler（集群内无，F 级）

**概念**：节点级弹性——Pod 因资源 pending 自动加节点；节点利用率低自动缩容。

**架构**：

```text
调度器判 pending（资源不足）→ CA 观察 → 调云 API/机器管理器加节点
  → 节点 Ready → Pod 调度；利用率低（<50%）→ CA 缩容（drain 后释放）
```

**前提**：节点来自**可编程供给**（云 ASG / PVE API / Karpenter）——本集群节点是 PVE VM（12 章 guides/02 的 Terraform Proxmox provider 已具备供给能力！）。

**重要性**：**条件性**——CA 的价值在"突发负载自动加节点"；本集群**节点供给已 IaC 化**（Terraform Proxmox，12 章 guides/02）+ **负载可预测**（实验环境）——**手工扩容（qm resize + 加 VM）够用**。**触发条件**：业务流量出现不可预测的尖峰（如 compassio 学生潮）时再上 Karpenter/CA。

## 3. KEDA（集群内无，F 级）

**概念**：事件驱动伸缩——按**外部事件源**（队列深度/Kafka 积压/OTel 指标/Prometheus query）驱动 HPA，比 CPU 指标更贴近业务。

**架构**：

```text
KEDA Operator（scaler）→ 查事件源（队列长度）→ 写 KEDA ScaledObject
  → 生成/驱动标准 HPA（scale Pod 数）
```

**与 compassio HPA 的对照**（01 章 guides/03 实测教训）：

| 维度 | compassio HPA（已落地） | KEDA |
|---|---|---|
| 指标 | LLM 等待 P95（Prometheus query） | 任意事件源（队列/深度） |
| 复杂度 | 中（自定义指标） | 低（声明式 ScaledObject） |

**重要性**：**条件性**——compassio 的 HPA 已经用 Prometheus query 实现了"业务指标驱动"（01 章 guides/03 的结论）——**KEDA 的边际价值在队列类事件源**（Kafka/NATS 深度）。**本集群 Kafka 4.1.2 存在**（16 章 guides/01）——**Kafka consumer lag 驱动伸缩是 KEDA 最契合的场景**，但当前 Kafka 负载轻（16 章 guides/01 无容量压力信号）——**暂不需要**。

## 4. 推荐规范

- **容量规划先行**：水位巡检（05 章 guides/01）+ 超卖比季度评估——**先于任何伸缩工具**
- **应用层 HPA 优先**：compassio 模式（业务指标驱动）已验证——节点层 CA 是第二道防线
- **节点供给 IaC 化**（已达成：Terraform Proxmox）——CA/Karpenter 的前置已具备
- **伸缩工具按需上**：尖峰不可预测 → KEDA/CA；可预测 → 手工扩容 + HPA 足够
