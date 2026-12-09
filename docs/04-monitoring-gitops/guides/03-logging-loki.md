# 03 · 日志体系：Loki 组件、缓存 OOM 与标签治理

> **主题**：logging 命名空间组件分析、Loki chunks-cache OOM 修复、标签与 node-exporter 错误治理
> **实测**：2026-09~11 历史实测（B 级）
> **原篇索引**：见 §5

---

## 1. 概念：Loki 日志架构

```text
应用stdout → Grafana Alloy（采集器 DaemonSet）
  → Loki（distributor → ingester → 存储）
     ├─ chunks（压缩日志块，存对象存储/本地）
     └─ chunks-cache（ingester 前缓存，Memcached 模式）
→ Grafana Explore 查询（LogQL）
```

**Loki 的设计**：只索引标签（ns/pod/app），不索引日志正文——存储成本比 ELK 低一个量级。查询时按标签缩小范围再扫 chunk。

## 2. chunks-cache OOM 修复实录（2026-11-04）

**现象**：Loki ingester 频繁 OOMKill（内存超 Pod limit）。

**根因链**：chunks-cache 配置过大（缓存上限超过容器内存 limit）+ 业务日志量增长 → 缓存吃满内存 → OOM。

**修复**：
1. 下调 chunks-cache 大小/内存分配（与 Pod limit 对齐）
2. 重新校准 ingester 内存（按日志量估算）
3. 验证 OOM 消失 + 查询性能不回退

**教训**：**缓存类组件的内存 limit 必须与缓存上限联动**——cache size > container limit = 定时自杀。

## 3. 标签治理（loki-labels-and-node-exporter-errors）

**日志标签**：统一 `namespace/pod/container` 标签约定——查询才可关联（Metrics/Traces 标签对齐，见 [01](01-observability-fundamentals.md) §1）。

**node-exporter 错误治理**（node-exporter-fix-report）：错误日志刷屏的根因与修复（硬件指标采集错误的忽略/过滤）。

## 4. logging 组件清单（logging-components-analysis）

logging ns 全组件版本与角色（Alloy/Loki/Tempo/Grafana）——清单见原篇 inventory。

## 5. 日常运维实践

```bash
# Loki 健康
kubectl -n logging get pods | grep loki
# 查询延迟（LogQL 实测）
# {namespace="compassio"} | json | line_format "{{.msg}}" [5m]
# OOM 巡检（重启计数）
kubectl -n logging get pods -o wide | grep -E 'loki|alloy'
```

## 6. 推荐规范

- **cache size ≤ container limit 的 80%**：给业务与 GC 留余量
- **日志标签约定进模板**：采集配置统一注入——不靠应用自觉
- **日志量治理**：大日志应用走采样/过滤（`{} | label_format` 丢弃噪声）
- **drilldown 修复**（logging-drilldown-fix-20261109）：Grafana → Loki drilldown 链接断裂的修复记录——UI 链接也纳入运维面

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [logging-components-analysis.md](../notes/logging-components-analysis.md) | logging 组件清单与版本 |
| [loki-cache-oom-fix-20261104.md](../notes/loki-cache-oom-fix-20261104.md) | chunks-cache OOM 修复 |
| [loki-labels-and-node-exporter-errors.md](../notes/loki-labels-and-node-exporter-errors.md) | 标签与 node-exporter 错误 |
| [node-exporter-fix-report.md](../notes/node-exporter-fix-report.md) | node-exporter 修复执行 |
| [logging-drilldown-fix-20261109/](../notes/logging-drilldown-fix-20261109/) | drilldown 链接修复 |
| [loki-and-cephcsi-probe-report.md](../notes/loki-and-cephcsi-probe-report.md) | Loki 与 CSI 探针 |
