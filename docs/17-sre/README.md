# 17 · SRE：SLO、事故管理与告警设计

> 本章解决：把"资源指标"换成"用户症状"——SLO/错误预算、事故闭环、告警设计。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
SLO 与事故管理        guides/01
   ├─ SLO 实施/Toil/容量 guides/02
   └─ SLO 定义实例（compassio/平台） guides/03
```

## guides 索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-slo-incident-management.md](guides/01-slo-incident-management.md) | 错误预算、用户症状告警、事故闭环、健康检查流量教训 | 10-slo-incident-alerting（根目录文档）+ assets 实测 |
| [02-slo-oncall-toil-capacity.md](guides/02-slo-oncall-toil-capacity.md) | SLO 实施落地、On-call 替代（响应 SLA）、可靠性测试、Toil 清单、容量管理 | 实践层方法论；Toil/容量盘点为实测 |
| [03-slo-definitions-compassio-platform.md](guides/03-slo-definitions-compassio-platform.md) | compassio 与平台两套 SLI/SLO 定义（探针过滤/99.5% vs 99.9%）、错误预算分级冻结、混沌验证 | compassio 基线 2026-11-11 实测；平台 SLO 依据 HA 演练（W5，09 章 guides/08） |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 告警规则 | 251 条（治理见 04 章 guides/05） |
| 业务基线 | Compassio 7 天 9,370 万请求（99.93% 健康检查）、p99 219ms |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 健康检查占 99.93% 时"总请求数"是误导指标 | [01](guides/01-slo-incident-management.md) §2 |
| 2 | 告警报 CPU 高 ≠ 报用户症状——SLO 按错误率/延迟 | [01](guides/01-slo-incident-management.md) §4 |
