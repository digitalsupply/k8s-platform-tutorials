# 04 · 链路追踪：Tempo 架构、冷热分层与 Grafana 排障

> **主题**：Trace 上下文传播、Tempo 冷热分层、Grafana Traces 空数据排障、tempo3 退役全过程
> **实测**：2026-10~11 历史实测（B 级）
> **原篇索引**：见 §6

---

## 1. 概念：Trace 与上下文传播

**Trace**：一次请求在分布式系统里的完整路径——root span + 子 span 树（W3C Trace Context：traceparent header 传播）。

```text
Client → Gateway（span: gateway）
  → compassio-backend（span: handler）
    → PG（span: db）
    → LLM（span: llm_call，耗时大头）
  ← 汇总
```

**传播机制**：服务间 HTTP header 自动注入/提取（Alloy/OTel SDK）——**没有传播就没有 trace**（断链 = 只看到单边 span）。

## 2. 原理：Tempo 冷热分层（trace-context-propagation-and-tempo-tiering）

```text
热层（本地盘/近期 block）：最近 N 小时查询快
  ↓ 后台 compaction
冷层（对象存储 S3/Parquet）：历史查询慢但便宜
```

**分层意义**：trace 查询集中在近期（排障场景）——热层小内存快查，冷层全量低成本。**查询时间范围决定命中哪层**。

## 3. Grafana Traces "空数据" 排障实录（grafana-traces-empty-analysis）

**现象**：Grafana Traces 面板无数据——此前报告误判"Tempo 完全空转/零 trace block"。

**根因**（结论先行）：**Tempo 有数据（3 个真实 Parquet block、≥6 条 trace），是"时间范围"和"标签"两处不匹配**：
1. 查询时间范围不在数据所在窗口
2. 标签选择器（service.name 等）与 Tempo 里存的标签对不上

**排障方法论**：

```text
Grafana 空 → Tempo 直查（tempo query API）确认有数据
  → 有数据 = 前端问题（时间范围/标签/数据源）
  → 无数据 = 后端问题（采集/传播/存储）
```

**教训**：**"没数据"先分层验证后端**——别在前端反复折腾，也别轻易下"系统坏了"的结论。

## 4. tempo3 退役全程（notes/tempo3 五篇）

```text
共存评估（tempo3 与主 Tempo 能否共存）
  → S3 兼容性验证（tempo3 存储后端）
  → 流量切换（逐步切到主 Tempo）
  → 告警迁移（tempo3 告警规则）
  → 退役报告（资源回收）
```

**退役纪律**：共存评估先行 → 存储兼容验证 → 灰度切换 → 告警迁移 → 最后才删——每一步可回退。

## 5. 日常运维实践

```bash
# Tempo 健康
kubectl -n logging get pods | grep tempo
# 直查 trace（绕过 Grafana 验证后端）
curl -s <tempo>/api/traces/<traceID>
# 采集端： Alloy 传播配置核对
kubectl -n logging get ds alloy -o yaml | grep -A5 traces
```

## 6. 推荐规范

- **传播配置纳入 Git**：OTel/Alloy 的 propagator 配置变更走 MR——断链事故多数源于此
- **Grafana 空数据先直查后端**：tempo/prometheus API 直查是分层验证的第一步
- **退役走灰度**：共存→切换→迁移→删除，每步留回退
- **trace 采样**：高流量服务按比例采样（尾采样优先错误）——全量存不起

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [trace-context-propagation-and-tempo-tiering.md](../notes/trace-context-propagation-and-tempo-tiering.md) | 传播机制 + Tempo 冷热分层 + 三支柱关联 |
| [grafana-traces-empty-analysis.md](../notes/grafana-traces-empty-analysis.md) | Traces 空数据根因（时间范围/标签不匹配） |
| [notes/tempo3/](../notes/tempo3/) 五篇 | 共存评估、S3 兼容、流量切换、告警迁移、退役报告 |
| [hubble-data-pipeline-decision.md](../notes/hubble-data-pipeline-decision.md) | Hubble 数据管道决策（网络流与 trace 互补） |
