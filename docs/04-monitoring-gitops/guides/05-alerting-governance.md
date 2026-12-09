# 05 · 告警治理：覆盖审计、有效性与降噪

> **主题**：告警规则覆盖审计、告警有效性分析、修复执行与降噪（死规则清理）
> **实测**：2026-09~10 历史实测（B 级）
> **原篇索引**：见 §5

---

## 1. 概念：告警治理三问

**覆盖**（该告的有没有规则）→ **有效**（告了有没有人动）→ **噪音**（不该告的占多少）。三问分别对应覆盖审计、有效性分析、死规则清理。

## 2. 覆盖审计（alerting-coverage-audit 结论）

审计维度：K8s 对象（Pod/Node/ PVC 事件）、业务面（n8n/compassio 可用性）、基础设施（Ceph/CNI/证书）。

**审计方法**：

```promql
# 规则数量按 job 分组（谁在告）
count by (job) (ALERTS_FOR_STATE or alert_rules)
# 长期 pending 不触发的规则（写了没人看的信号）
ALERTS_FOR_STATE{alertstate="pending"} offset 7d
```

**结论模式**：监控组件自身（Prometheus/Loki）覆盖好；业务面与存储事件类覆盖弱——按"故障域×业务影响"矩阵补规则。

## 3. 有效性分析（cluster-alert-effectiveness-report）

**有效性指标**：触发次数、确认率（有人响应）、MTTA（确认时长）、重复率。

**典型发现**：高触发低响应的规则 = 噪音（阈值不合理或不可执行）；触发即 actionable 的规则 = 资产。**砍噪音比加规则更重要**——告警疲劳是监控体系失效的头号原因。

## 4. 修复执行（alert-fix-execution-report）

修复四步：审计出清单 → 逐条调阈值/补规则 → 验证（触发测试）→ 记录（变更留痕）。

## 5. 死规则清理（DEAD-RULES-AUDIT / MCRUN 系列）

**死规则特征**：长期 pending、从不 firing、firing 但无 action。清理纪律：**先记录后删除**——每条死规则留一行"为什么死"（阈值不合理/对象消失/被替代）。

## 6. 日常运维实践

```bash
# 告警健康巡检（只读）
curl -s <alertmanager>/api/v2/alerts | jq '.[] | {labels, state}'
# 近 7 天触发统计（Prometheus）
sum(increase(alerts_received_total[7d])) by (severity)
# pending 堆积
ALERTS_FOR_STATE{alertstate="pending"} > 0
```

## 7. 推荐规范

- **每条规则可执行**：annotations 带 runbook——不可执行的告警进"待治理"队列
- **季度有效性复审**：触发/确认/MTTA 三指标——低价值规则下线
- **告警分级路由**：severity→路由（企微/电话/PagerDuty）——本集群企微单通道（差距审计 P2 项）
- **规则 as code**：PrometheusRule 进 Git——变更走 MR，删除留痕

## 8. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [alerting-coverage-audit-20260930.md](../notes/alerting-coverage-audit-20260930.md) | 告警覆盖审计（监控+业务面） |
| [cluster-alert-effectiveness-report.md](../notes/cluster-alert-effectiveness-report.md) | 告警有效性分析 |
| [alert-fix-execution-report.md](../notes/alert-fix-execution-report.md) | 修复执行报告 |
| [monitoring-coverage-gap-report.md](../notes/monitoring-coverage-gap-report.md) | 覆盖缺口报告 |
| [monitoring-alerts-analysis.md](../notes/monitoring-alerts-analysis.md) | 告警分析 |
| [DEAD-RULES-AUDIT-20261001.md](../DEAD-RULES-AUDIT-20261001.md) | 死规则审计（根目录历史文档） |
| [CHANGE-RECORD-20261001.md](../CHANGE-RECORD-20261001.md) / [MCRUN 系列](../MCRUN-INCIDENT-20261001.md) | 告警出口改造与 MCRUN 事故记录（根目录历史文档） |
