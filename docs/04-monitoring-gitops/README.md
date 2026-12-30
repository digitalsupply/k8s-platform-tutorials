# 04 · 可观测性：Prometheus、Loki、Tempo 与告警治理

> 本章解决：三支柱理论、PromQL/告警实战、监控栈存储迁移、日志链路体系、告警治理。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
三支柱与 PromQL          guides/01
   ├─ 监控栈运维（存储迁移） guides/02
   ├─ 日志 Loki            guides/03
   ├─ 链路 Tempo           guides/04
   ├─ 告警治理             guides/05
   └─ 可观测性扩展（OTel）   guides/06
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-observability-fundamentals.md](guides/01-observability-fundamentals.md) | 三支柱、Prometheus 架构、PromQL 四类查询与告警规则实战 | promql-alerting-tutorial、observability-lab、traces-architecture |
| [02-monitoring-stack.md](guides/02-monitoring-stack.md) | 监控栈组成、NFS→Ceph 存储迁移、Grafana operator、保留期统一 | nfs-to-ceph 两篇、monitoring-inventory、upgrade 系列、grafana 三篇、retention |
| [03-logging-loki.md](guides/03-logging-loki.md) | Loki 架构、chunks-cache OOM 修复、标签治理 | logging-components、loki 三篇、node-exporter、drilldown-fix |
| [04-traces-tempo.md](guides/04-traces-tempo.md) | Trace 传播、Tempo 冷热分层、Grafana 空数据排障、tempo3 退役 | trace-context-propagation、grafana-traces-empty、tempo3 五篇 |
| [05-alerting-governance.md](guides/05-alerting-governance.md) | 覆盖审计、有效性分析、修复执行、死规则清理 | alerting 三篇、coverage-gap、alerts-analysis、DEAD-RULES/MCRUN 根目录文档 |
| [06-observability-extensions.md](guides/06-observability-extensions.md) | OTel（集群已落地实测）、Blackbox/Profiling/长期存储（概念+重要性分析） | OTel collector 实测；其余集群内无（如实） |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 指标 | Prometheus（monitoring ns），存储 **Ceph RBD**（2026-11-09 从 NFS 迁来） |
| 日志 | Loki + Grafana Alloy（logging ns） |
| 链路 | Tempo（热本地/冷对象存储分层） |
| 保留 | LGTM 统一 5 天 |
| 告警 | PrometheusRule → Alertmanager → 企微 |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | Grafana Traces 空 = 时间范围/标签不匹配，不是 Tempo 没数据 | [04](guides/04-traces-tempo.md) §3 |
| 2 | Loki chunks-cache 超过内存 limit → OOMKill | [03](guides/03-logging-loki.md) §2 |
| 3 | Prometheus 走 NFS = SPOF + 高延迟 → 迁 Ceph RBD | [02](guides/02-monitoring-stack.md) §2 |
| 4 | 死规则长期 pending 从不 firing = 噪音，季度清理 | [05](guides/05-alerting-governance.md) §5 |
| 5 | 告警疲劳头号原因：不可执行的规则堆积 | [05](guides/05-alerting-governance.md) §7 |
| 6 | 监控/告警/Ceph/ArgoCD 与集群同宿主：宿主机坏内存卡死 15h47m，监控全盲且无外部 deadman | [复盘](../09-incidents-and-readiness/notes/chaos-mesh-pod-anomaly-20261230.md) §3.3 |

## 资产、脚本与原始资料

- **资产**：`assets/`（监控组件配置、dashboard JSON、快照）
- **原始资料**：`notes/` 31 篇 + `notes/tempo3/` 5 篇全部保留；根目录 CHANGE-RECORD/DEAD-RULES/MCRUN/REPORT 四篇历史文档本次纳入 git 保全
