# 01 · 可观测性基础：三支柱、Prometheus 与 PromQL 实战

> **主题**：Metrics/Logs/Traces 三支柱理论、Prometheus 架构、PromQL 与告警规则实战
> **实测**：教程数据来自集群真实采集（B 级，2026-10-06 快照）；理论为官方文档消化（D 级）
> **原篇索引**：见 §5

---

## 1. 概念：三支柱与各自定位

| 支柱 | 回答的问题 | 本集群组件 | 数据模型 |
|---|---|---|---|
| Metrics | **多快/多少**（系统状态数字） | Prometheus + Alertmanager | 时间序列（标签集合→浮点时间线） |
| Logs | **具体发生了什么** | Loki | 标签流（每行日志带 Pod/ns 标签） |
| Traces | **请求在分布式系统里怎么走的** | Tempo + Grafana Alloy | trace → span 树（W3C Trace Context） |

**关联**：三支柱靠**同一组标签**（namespace/pod/service）join——Metrics 里 `container_network_*` 的 pod 标签 = Loki 的 pod 标签 = Tempo 的 service.name。这就是"三支柱关联"的全部机制。

## 2. 原理：Prometheus 架构

```text
目标（exporter/应用 /metrics）
  ↑ pull（Prometheus 定时拉，15s 默认）
Prometheus Server
  ├─ TSDB（本地盘，2h head block → 持久化）
  ├─ PromQL 引擎（查询/告警规则求值）
  └─ Alertmanager（告警去重/分组/路由→通知）
Grafana（可视化，PromQL 数据源）
```

**pull 模型的意义**：目标无需知道 Prometheus 在哪；服务发现（K8s SD）自动发现目标——Pod 重建 IP 变，SD 自动跟上。

## 3. PromQL 与告警实战（教程核心）

**四类基础查询**（教程全集群实测数据）：

```promql
# 速率类（counter 必须用 rate/increase）
sum(rate(container_cpu_usage_seconds_total{namespace="compassio"}[5m]))
# 水位类（gauge 直接看）
sum(kube_pod_container_resource_requests{resource="memory"}) / sum(machine_memory_bytes)
# 变更类
increase(kube_pod_container_restarts_total[1h]) > 3
# 可用性类
up{job="kube-state-metrics"} == 0
```

**告警规则三段式**：

```yaml
- alert: HighMemory
  expr: container_memory_working_set_bytes / container_spec_memory_limit_bytes > 0.9
  for: 5m          # 持续 5 分钟才触发（防抖动）
  labels: {severity: warning}
  annotations: {summary: "...", description: "{{ $labels.namespace }} ..."}
```

**for 的意义**：瞬时毛刺不告警；**annotations 用模板**带上上下文——告警要能"直接 actionable"。

## 4. 本集群实践

| 项 | 值（2026-12-09） |
|---|---|
| Prometheus | monitoring ns，K8s 原生 operator 部署 |
| 存储 | **Ceph RBD**（2026-11-09 从 NFS 迁来，见 [02](02-monitoring-stack.md)） |
| Loki/Tempo | logging ns（日志/链路） |
| 保留 | LGTM 统一 5 天（retention-unification） |

## 5. 推荐规范

- **告警要 actionable**：每条规则带 summary+description+runbook 链接——不可执行的告警是噪音
- **for 防抖 + 聚合防风暴**：同类告警聚合（Alertmanager group_by）
- **记录规则（recording rule）预聚合**：大仪表盘先算 recording rule 再查——降 PromQL 开销
- **三支柱标签对齐**：部署时统一 pod/ns/service 标签约定——关联分析的前提

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [prometheus-promql-alerting-tutorial.md](../notes/prometheus-promql-alerting-tutorial.md) | PromQL 四类查询 + 告警规则实战（全集群真实数据） |
| [observability-lab.md](../notes/observability-lab.md) | 可观测性实战实验手册（命令+实测输出） |
| [traces-architecture-and-correlation.md](../notes/traces-architecture-and-correlation.md) | Traces 原理与三支柱关联 |
