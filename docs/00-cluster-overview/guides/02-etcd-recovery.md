# 02 · etcd 数据目录误删恢复实战

> **主题**：etcd 集群运维与单成员数据目录误删的完整恢复流程
> **实测**：2026-11-17 历史实测（B 级，真实执行记录）；本文命令模板按官方 etcdctl 文档核对
> **原篇索引**：见 §5

---

## 1. 概念：etcd 与 quorum

**etcd**：K8s 的唯一事实源（control plane 状态全在 etcd：Pod/Service/Secret/CRD…）。3 节点集群，quorum = 2——**挂 1 个成员仍可读写，挂 2 个即只读/不可用**。

**数据目录**：每个成员的 `member/snap/db`（本集群约 126M）——误删单成员目录 = 该成员数据丢失，但集群整体仍 quorum 健康（其余 2 票够）。

**恢复的本质**：从健康成员取快照 → 重建丢失成员 → 以新成员身份加回集群。

## 2. 原理：恢复为什么这样走

```
误删 master02 的 member/snap/db
  ↓ 集群仍 2/3 quorum，健康（不中断业务）
  ↓
① 快照：从任一健康成员导出当前状态（ETCDCTL_API=3 etcdctl snapshot save）
② 移除：etcdctl member remove <master02 的 memberID>   ← 必须先移除，不能直接覆盖
③ 清理：master02 上删残留 member 目录（加入时会重建）
④ 加入：etcdctl member add master02 --peer-urls=...      ← 新成员身份
⑤ 重建：master02 的 etcd 以 initial-cluster 状态启动，从 peers 拉全量数据
⑥ 验证：member list 显示 3 个 healthy + 客户端读写验证
```

**为什么先 remove 再 add**：etcd 成员身份由集群侧（剩余成员）维护——直接覆盖目录会成员身份错乱（peer URL 不匹配、已有 memberID 冲突）。

## 3. 关键配置

| 配置 | 作用 | 本集群 |
|---|---|---|
| `ETCDCTL_API=3` | etcdctl v3 API（v2 已废弃） | 恢复命令必须带 |
| `--endpoints` | 指向**健康成员**（不是丢失的那个） | master01/master02/m01 中任一健康 |
| `--cacert/--cert/--key` | 客户端证书（静态 Pod 的 peer/client cert） | 从 `/etc/kubernetes/pki/etcd/` 取 |
| initial-cluster | 静态 Pod 启动参数，member add 后要与集群侧一致 | 核对 `/etc/kubernetes/manifests/etcd.yaml` |

## 4. 日常运维实践

**巡检命令（只读）**

```bash
# 集群健康
kubectl -n kube-system exec etcd-m01 -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt \
  --cert /etc/kubernetes/pki/etcd/server.crt \
  --key /etc/kubernetes/pki/etcd/server.key \
  endpoint health
# 成员状态
etcdctl member list --write-out=table
# 关键指标（metrics）
curl -s <metrics-endpoint>/metrics | grep etcd_server_has_leader
```

**备份（生产规范，本集群当时缺失）**

```bash
# 定期快照（cron），保留 N 份
ETCDCTL_API=3 etcdctl snapshot save /backup/etcd-snapshot-$(date +%F).db
```

## 5. 本集群实践（2026-11-17 实战记录，B 级证据）

真实故障：**master02 的 etcd 数据目录被误删**（实验操作误伤）。恢复六步全部执行成功：

1. 快照健康成员 → 126M db 文件传输到 master02
2. `etcdctl member remove` 移除 master02（memberID 从 member list 取）
3. master02 停 etcd → 清理残留 member 目录
4. `member add` 以 peer URL 重新加入
5. etcd 重建数据目录、从 peers 同步全量
6. 验证 3 成员 healthy + `kubectl get nodes` 正常

**经验**：quorum 保护让"单成员误删"不中断业务——这是 etcd 3 节点设计的价值；恢复窗口约 10 分钟级。**教训**：etcd 备份当时缺失（生产化差距审计 P0-1.1 的直接诱因，见 [03-production-readiness.md](03-production-readiness.md)）。

## 6. 推荐规范

- **etcd 定期快照是 P0**：无备份 = control plane 状态不可恢复（本集群审计后已补 etcd-backup CronJob，见 assets）
- **恢复演练半年一次**：备份不演练等于没有
- **变更纪律**：动 etcd 目录/member 前先 `member list` 留档 + 快照
- **危险警告**：`member remove`/`member add` 是集群级变更——必须确认目标成员 ID 与 peer URL，执行前快照

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [etcd-member-datadir-recovery-20261117.md](../notes/etcd-member-datadir-recovery-20261117.md) | 完整六步恢复流程、每步真实命令输出、验证结果 |
