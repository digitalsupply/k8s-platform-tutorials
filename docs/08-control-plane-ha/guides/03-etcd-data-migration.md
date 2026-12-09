# 03 · etcd 数据与迁移

> **主题**：etcd 数据模型、集群数据迁移（跨集群/重建场景）
> **实测**：历史实测（B 级）；**恢复实战见 00 章 guides/02**
> **原篇索引**：见 §4

---

## 1. 概念：etcd 数据边界

```text
etcd 存：Pod/Service/Secret/CRD/lease/…（K8s 全部对象状态）
etcd 不存：Pod 磁盘数据、日志、镜像、PV 数据（对象存储/块存储）
```

**迁移场景**：新集群接入（v1 集群迁到 v2 集群）、etcd 重建（误删恢复，见 00 章 guides/02）、跨 K8s 版本迁移（API 资源版本升级）。

## 2. 迁移机制（k8s-etcd-data-and-migration）

```bash
# 快照（源集群）
ETCDCTL_API=3 etcdctl snapshot save snapshot.db
# 恢复（目标集群，静态 Pod 停状态下）
ETCDCTL_API=3 etcdctl snapshot restore snapshot.db --data-dir /var/lib/etcd-restored
# 起 etcd → etcd 成员重建 → 验证对象数
```

**版本兼容**：快照跨 minor 恢复官方支持（n→n+2 内）；**跨大版本走 kubeadm 升级路径**——不做 etcd 快照直迁大版本。

## 3. 日常运维实践

```bash
# 快照巡检（备份 CronJob 在跑？）
kubectl get cronjob -n kube-system | grep etcd
# 恢复演练（半年一次）
# 见 00 章 guides/02 的六步流程
```

## 4. 推荐规范

- **快照 + 恢复演练成对**：备份不演练 = 没有备份（00 章审计 P0 教训）
- **迁移走官方路径**：跨版本升级用 kubeadm，不手工跨大版本迁 etcd
- **数据边界认知**：etcd 迁移 ≠ 数据迁移——PV/对象存储数据要独立搬

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [k8s-etcd-data-and-migration.md](../notes/k8s-etcd-data-and-migration.md) | etcd 数据模型与迁移机制 |
