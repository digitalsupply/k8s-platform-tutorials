# 16 · 中间件与 OS：高频坑实战

> 本章解决：中间件"慢/抖/OOM"的 OS 层根因（THP/overcommit/swappiness/cgroup/JVM 容器感知）。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## guides 索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-middleware-os-pitfalls.md](guides/01-middleware-os-pitfalls.md) | OS 层坑全表、巡检命令、THP/JVM 规范 | 10-middleware-os-pitfalls（根目录文档）+ assets 实测 |

> Redis 高可用（Sentinel / Cluster）、缓存穿透/击穿/雪崩、连接池打满与 `INFO`/`SLOWLOG`/`--bigkeys` 诊断实战见 [20 · Redis 缓存与高可用](../20-redis-cache/README.md)。

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 中间件 | Redis 7.4 / Kafka 4.1.2（JDK 21）/ Nginx 1.27+1.30 / PG 16.15（CNPG） |
| MySQL | 未部署（用 PG 同层对照，不冒充） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 中间件"正确配置"仍抖——先查 OS 层（THP 头号） | [01](guides/01-middleware-os-pitfalls.md) §1 |
| 2 | JVM 固定 -Xmx 在 cgroup 漂移时 OOM——用 MaxRAMPercentage | [01](guides/01-middleware-os-pitfalls.md) §4 |
