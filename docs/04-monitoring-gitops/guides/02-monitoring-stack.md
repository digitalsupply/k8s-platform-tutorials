# 02 · 监控栈运维：Prometheus/Grafana 存储迁移与升级

> **主题**：Prometheus/Alertmanager/Grafana 部署形态、存储迁移（NFS→Ceph）、升级与 UI 运维
> **实测**：2026-11-09 迁移为真实执行（B 级）；组件版本以 current-state 为准
> **原篇索引**：见 §5

---

## 1. 概念：监控栈的组成与存储问题

```text
Prometheus（指标存储 TSDB）+ Alertmanager（告警路由）
  + Grafana（可视化）+ Loki（日志）+ Tempo（链路）+ Alloy（采集）
```

**存储是监控栈的阿喀琉斯之踵**：TSDB 是本地盘重负载——NFS 挂载曾带来性能与可靠性问题（ NFS SPOF + 延迟），迁移到 Ceph RBD 是本集群 2026-11-09 的大动作。

## 2. NFS → Ceph RBD 迁移实录（prometheus-nfs-to-ceph-migration）

**动因**：NFS 单点 + 高延迟；Ceph RBD 本地化（ Immediate SC）+ 已有备份体系。

**迁移步骤**（每组件：PVC 改 SC → 迁移数据 → 验证）：

```bash
# 1. 新建 PVC（ceph-rbd-sc）
# 2. Prometheus 远程读/本地迁移：官方支持 WAL 重放
#    停 Prometheus → 拷贝 TSDB 数据目录 → 新 PVC 起
# 3. 验证：查询历史数据连续 + 抓取恢复
```

**要点**：TSDB 数据目录整体搬（block 格式不变）；保留期策略随 PVC 走；迁移窗口选低峰（分钟级不可用）。

## 3. Grafana 运维（operator 化 + UI 更新）

- **grafana-operator stage-a**：Grafana 走 operator 部署（CRD 管理 dashboard/数据源）
- **HTTPS 修复**（fix-report-grafana-prometheus-https）：Ingress 证书与内部 https 的连锁修复
- **UI 更新**（ui-and-dashboards-update-20261110）：dashboard as code（JSON 进 Git）

## 4. 保留期统一（retention-unification-5d）

LGTM（Loki/Grafana/Tempo/Metrics）保留窗口统一 **5 天**——防存储无限膨胀的统一治理（2026-09-30 执行）。**注意**：Prometheus retention 与 TSDB 容量联动——扩保留期先看盘。

## 5. 日常运维实践

```bash
# 只读巡检
kubectl -n monitoring get pods
kubectl -n monitoring get prometheus,prometheusrule,servicemonitor
# 抓取目标健康
curl -s <prom>/api/v1/targets | jq '.data.activeTargets[] | select(.health!="up")'
# TSDB 水位
curl -s <prom>/api/v1/query?query=prometheus_tsdb_head_series
```

## 6. 推荐规范

- **监控存储与生产数据同等待遇**：Ceph RBD + 备份——监控挂了排障也瞎
- **dashboard as code**：Grafana dashboard JSON 进 Git（ArgoCD 同步），不手工 UI 改
- **保留期分级**：指标 5d、日志 5d（本集群）——按合规与成本定
- **迁移预案**：TSDB 迁移先演练（停→拷→起→验），留旧 PVC 回滚窗口

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [prometheus-nfs-to-ceph-migration-2026-11-09.md](../notes/prometheus-nfs-to-ceph-migration-2026-11-09.md) | NFS→Ceph 全过程与运维手册 |
| [prometheus-nfs-to-ceph-feasibility-2026-11-09.md](../notes/prometheus-nfs-to-ceph-feasibility-2026-11-09.md) | 可行性分析 |
| [monitoring-inventory.md](../notes/monitoring-inventory.md) | 监控资源完整清单 |
| [observability-upgrade-inventory.md](../notes/observability-upgrade-inventory.md) / [observability-upgrade-report.md](../notes/observability-upgrade-report.md) | 可观测栈升级 |
| [grafana-operator-stage-a-2026-11-08.md](../notes/grafana-operator-stage-a-2026-11-08.md) | Grafana operator 化 |
| [fix-report-grafana-prometheus-https.md](../notes/fix-report-grafana-prometheus-https.md) | HTTPS 修复 |
| [ui-and-dashboards-update-20261110.md](../notes/ui-and-dashboards-update-20261110.md) | UI/dashboard 更新 |
| [retention-unification-5d.md](../notes/retention-unification-5d.md) | LGTM 保留统一 5 天 |
