# etcd 磁盘写满处置手册（方法论，未实写填满——风险控制）

> etcd 是平台唯一事实源——磁盘满 = 写入全断 = 平台事故。本手册为**预案**（演练 W5-2 如需实做需单独授权）。

---

## 1. 为什么 etcd 磁盘满是平台级事故

```text
etcd 写入（WAL + snapshot）→ 磁盘满 → etcd 拒绝写入（空间不足）
  → apiserver 写操作全断（Deployment/Pod/Secret 任何创建失败）
  → 读勉强可用（内存缓存）——"只读"状态
  → 磁盘满持续 → etcd 可能锁死（无法 compaction、无法删 WAL）
```

**etcd 的空间模型**：

| 段 | 说明 | 满的后果 |
|---|---|---|
| **WAL**（预写日志） | 每次写先落 WAL | WAL 满 → 写拒绝 |
| **snapshot + backend** | 定期快照 + bbolt 事务 | backend 满 → 写拒绝 |
| **空间阈值** | `etcd --quota-backend-bytes`（默认 2GB）+ `--auto-compaction` | 超阈值 → **etcd 自我保护拒绝写入**（不是崩溃） |

**关键认知**：etcd 磁盘满时**不崩**——它自我保护（拒绝写入），平台表现为"只读集群"。

## 2. 处置流程（磁盘满时）

```bash
# 第 1 步：确认（只读诊断）
df -h /var/lib/etcd          # 磁盘水位
ETCDCTL_API=3 etcdctl --endpoints=... endpoint status   # etcd 还活着？
curl -s http://<etcd>/metrics | grep etcd_mvcc_db_total_db_size   # backend 大小 vs quota

# 第 2 步：紧急腾空间（按代价从小到大）
# ① 触发 compaction（历史版本清理——空间大头）
etcdctl compact <revision>
# ② 物理删除已 compact 的旧 WAL（最安全的空间回收）
systemctl stop etcd（或 crictl stop etcd 容器）
# 备份后删旧 WAL：只保留最新 snapshot + 其后的 WAL
rm /var/lib/etcd/member/snap/0000000000000000-0000000000000000.wal 等旧文件
systemctl start etcd
# ③ 扩磁盘（PVE 侧 VM 磁盘扩容 + growpart + resize——05 章 guides/01 方法）

# 第 3 步：写恢复验证
kubectl get nodes        # 写通道恢复（创建个 Pod 验证）
```

## 3. 预防（比处置重要）

| 措施 | 配置 |
|---|---|
| **quota-backend-bytes** | `--quota-backend-bytes=4Gi`（按数据量）——超限自我保护 |
| **auto-compaction** | `--auto-compaction-retention=1h`（保留 1 小时历史） |
| **空间告警** | etcd 磁盘 >80% 告警（Prometheus node exporter / etcd metrics） |
| **WAL 监控** | `etcd_mvcc_delete_total` / disk 水位进平台 SLI（17 章 guides/02） |
| **磁盘冗余** | etcd 节点磁盘留 30% 余量——etcd 是最不能满的文件系统 |

## 4. 与 W5-1 演练的联动

- quorum 丢失（停 etcd）≠ 磁盘满（etcd 活着但拒绝写）——**两种平台故障的表象都是"写断"**，区分靠 etcd 健康检查（endpoint status / metrics）
- 磁盘满的恢复**不需要 quorum**（etcd 活着）——比 quorum 丢失好处置
- 3 master 的 etcd 磁盘**独立**（各自 VM 盘）——一个满不影响其他（quorum 还在）——**处置时只处理满的成员**
