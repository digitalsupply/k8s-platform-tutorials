# 06 · 可观测性扩展：OpenTelemetry、Blackbox、Profiling 与长期存储

> **主题**：OTel 采集体系、拨测、持续性能剖析、长期指标存储
> **实测**：2026-12-09（A 级：otel-collector 实测存在）；其余组件集群内无（如实标注 F）
> **知识来源**：官方文档消化（D 级）

---

## 1. OpenTelemetry（本集群已落地，A 级）

**概念**：OTel 是厂商中立的遥测标准（traces/metrics/logs 统一 SDK + Collector）——应用埋点一次，导出到任何后端（Tempo/Prometheus/Loki）。**与 Tempo 的关系**：Tempo 是后端，OTel 是采集标准——前面 guides/04 的链路靠 OTel/Alloy 采集。

**本集群现状（2026-12-09 实测）**：

| 项 | 值 |
|---|---|
| 命名空间 | `opentelemetry` |
| Collector | `otel-collector-7f59bb75b4-7bpl4` Running（19d，worker01） |
| Operator | `otel-operator` 2/2 Running（30d） |

**运维实践**：

```bash
kubectl -n opentelemetry get pods
kubectl -n opentelemetry logs <otel-collector-pod> --tail=100   # 采集管道健康
kubectl get pods -A | grep -i otel                            # 应用侧 SDK 接入点
```

## 2. Blackbox Exporter（集群内无，F 级）

**概念**：Prometheus 生态的拨测 exporter——从**集群内视角**探测外部端点（HTTP/ICMP/TCP/SSL），`probe_*` 指标回答"我的服务从集群内可达吗"。

**架构**：

```text
Prometheus → blackbox exporter（HTTP GET /probe?target=...&module=http_2xx）
  → exporter 发请求 → probe_success / probe_duration_seconds / probe_http_status_code
```

**重要性**：**条件性**——本集群入口可达性靠外部拨测（告警体系已有覆盖）；集群内 Blackbox 适合监控"集群→外部依赖"（如 GitLab/Harbor 可达性）。**暂不需要独立部署**——告警体系未出现"外部依赖不可达"误报前不急。

## 3. 持续 Profiling（集群内无，F 级）

**概念**：CPU/内存火焰图的持续采集（Pyroscope/Grafana）——按 query 定位"哪行代码吃 CPU"，比 metrics 的"哪个服务慢"深一层。

**架构**：应用集成 SDK（eBPF 无侵入 or 语言 SDK）→ 采集 → Pyroscope 差分存储（相同帧去重）→ Grafana 火焰图。

**重要性**：**条件性**——性能问题定位到"服务级"用 metrics 已够；定位到"代码行级"才需要。**本集群 p99 219ms 基线健康**（17 章 guides/01）——无 profiling 需求信号。**暂不需要**。

## 4. 长期指标存储（集群内无，F 级）

**概念**：Prometheus 单实例 TSDB 的扩展——Thanos/Mimir/Cortex（对象存储 + 全局视图 + 长期保留）。

**架构**：

```text
Prometheus（远程写/侧载 Sidecar）
  → 对象存储（S3/RGW）：block 长期化
  → Query 层（Thanos Query）：全局视图 + 去重 + 降采样
```

**重要性**：**条件性**——本集群保留 5 天（04 章 guides/02）+ 单机 Prometheus 足够；**当保留期 >30 天或需要跨集群查询时**再上。本集群 Ceph RGW 可直接做后端（06 章 guides/08）——**有基础设施，缺的是需求**。

## 5. 重要性总评

| 组件 | 分级 | 本集群建议 |
|---|---|---|
| OpenTelemetry | ✅ 已落地 | 维护 collector 健康；新应用埋点统一 OTel |
| Blackbox | 条件性 | 外部依赖拨测告警出现时部署 |
| Profiling | 暂不需要 | 性能定位到代码行级再上 |
| 长期存储 | 暂不需要 | 保留期/跨集群需求出现再上 |
