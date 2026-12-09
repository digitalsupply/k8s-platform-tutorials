# 01 · 中间件 OS 层高频坑：Redis/Kafka/Nginx/Java

> **主题**：中间件"慢/抖/OOM"的 OS 层根因（THP/overcommit/swappiness/cgroup/JVM 容器感知）
> **实测**：2026-11-11 本集群实测（B 级）：Redis 7.4 / Kafka 4.1.2（JDK 21）/ Nginx 1.27+1.30 / PG 16.15；MySQL 未部署（用 CNPG 做同层对照，不冒充）
> **原篇索引**：见 §4

---

## 1. 概念：中间件问题的一半在 OS 层

```text
中间件"慢/抖/OOM"
  ├─ 应用层（代码/SQL/连接池）
  └─ OS 层：THP（透明大页）/ overcommit / swappiness
        / page cache / fd 上限 / backlog / cgroup CPU / JVM 容器感知
```

**OS 层坑的共同特征**：中间件配置"正确"但 OS 默认值拖累——排查时先排除 OS 层再查应用。

## 2. 本集群实测要点（10-middleware-os-pitfalls）

| 组件 | OS 层坑 | 处置 |
|---|---|---|
| Redis | THP 导致延迟抖动 | `never` 透明大页 |
| Kafka | overcommit + page cache 压力 | vm.swappiness 调优、cgroup 感知 |
| Nginx | fd/backlog 上限 | worker_connections、somaxconn |
| Java（JDK 21） | JVM 容器感知（MaxRAMPercentage） | cgroup 限制自动识别 |

## 3. 日常运维实践

```bash
# OS 层巡检（节点）
cat /sys/kernel/mm/transparent_hugepage/enabled   # 期望 never
sysctl vm.swappiness vm.overcommit_memory
ulimit -n                                          # fd 上限
# 中间件容器内存（cgroup）
cat /sys/fs/cgroup/<path>/memory.max
```

## 4. 推荐规范

- **THP never**：数据库/中间件节点统一关——延迟抖动头号来源
- **JVM 容器感知**：`-XX:MaxRAMPercentage` 而非固定 `-Xmx`——cgroup 限制漂移时固定值会 OOM
- **overcommit 评估**：Kafka/Redis 大内存部署前算 overcommit 风险
- **MySQL 未部署的诚实**：本集群 PG 16.15 做同层对照——不把 PG 参数冒充 MySQL 建议

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [10-middleware-os-pitfalls.md](../10-middleware-os-pitfalls.md) | OS 层坑全表（根目录文档）+ `assets/` 实测 |
