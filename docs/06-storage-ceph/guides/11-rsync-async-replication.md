# 11 · rsync 异步复制：增量同步与备份通道

> **主题**：rsync 增量同步原理、异步复制用法、核心优势、本集群 rsync 备份通道实践
> **实测**：本集群 ceph-02 承载 rsync 守护进程作为 NFS 之外的备份通道（B 级）；
> Prometheus NFS→Ceph 迁移用 rsync 做数据拷贝（B 级）
> **知识来源**：官方文档消化 + 本集群运维记录（D/B 级）

---

## 1. rsync 是什么

**概念**：`rsync` 是 Linux/Unix 下最常用的**增量文件同步工具**，核心能力是**只传输源端与目标端不同的部分**，而不是整份文件。配合 cron 即可实现低成本的**异步复制**（非实时、按批次周期同步）。

**与"同步复制"的区别**：

| 维度 | 异步复制（rsync） | 同步复制（如 DRBD/数据库主从） |
|---|---|---|
| 时序 | 周期/触发式，存在延迟（RPO > 0） | 实时，写入即同步（RPO ≈ 0） |
| 带宽 | 增量传输，只传差异 | 每次写入都传 |
| 一致性 | 最终一致 | 强一致 |
| 适用 | 定期备份、异地容灾、大目录同步 | 高可用、零数据丢失场景 |

**本集群定位**：rsync 在本集群承担**文件级异步备份通道**角色——ceph-02 上 `rsync --daemon`（873 端口）与 NFS 构成双备份通道，`/playbook-backup` 导出至 `172.16.1.0/24`。它不是集群内强一致方案，而是**周期性的文件级兜底备份**。

## 2. 核心原理：增量传输算法

rsync 省带宽的关键在于**块级差异检测**，流程分两步：

### 2.1 文件级快速跳过

- 比对文件的 **大小 + mtime**：若两者完全一致，直接跳过整个文件，不传任何数据；
- 只有大小或时间戳变化的文件，才进入下一步。

### 2.2 块级 Rolling Checksum（核心）

对需要传输的文件，rsync 把文件切成固定大小的数据块（默认 700 字节），对每块计算 **Rolling Checksum**：

```text
1. 源端把文件切成块，计算每块的 checksum，生成清单（block size, checksum, offset）
2. 目标端已有该文件时，同样切块算 checksum
3. 两端比对清单，只传目标端缺失/不同的块
4. 目标端按清单重新拼装出完整文件
```

**效果**：大文件只改了少数字节时，rsync 只传变化的那几个块，而非整个文件。对 GB 级日志/备份，改动少时带宽消耗可降低 90% 以上。

> 通俗理解：rsync 不是"复制文件"，而是"用差异补丁把目标端补成和源端一样"。

## 3. 基本用法

### 3.1 常用选项

| 选项 | 含义 | 典型场景 |
|---|---|---|
| `-a` / `--archive` | 归档模式，等价 `-rlptgoD`，保留权限/属主/时间戳/软硬链接 | 备份首选 |
| `-v` | 详细输出 | 排查时看具体传了哪些文件 |
| `-z` | 传输时压缩 | 跨网络/慢链路 |
| `--delete` | 删除目标端多余文件，保持两端一致 | 镜像同步 |
| `--bwlimit` | 限速（KB/s） | 避免占用生产带宽 |
| `--exclude` | 排除文件/目录 | 排除 `*.log`、`.tmp` 等 |
| `--checksum` | 强制按内容校验（忽略 mtime/size 快速跳过） | 内容重要、mtime 不可信时 |
| `--dry-run` | 只演练不实际传输 | **生产操作前必做** |
| `--progress` | 显示传输进度 | 大批量同步 |
| `--partial` | 中断保留已传的不完整文件 | 配合 `--inplace` 实现断点续传 |

### 3.2 本地到远程（推）

```bash
rsync -avz --delete /data/ user@backup-host:/backup/data/
```

### 3.3 远程到本地（拉）

```bash
rsync -avz --delete user@source-host:/data/ /local/backup/data/
```

### 3.4 生产操作前先演练

```bash
# 预览会删什么、传什么，不实际执行
rsync -avz --delete --dry-run --progress /data/ user@backup-host:/backup/data/
```

> 本仓库多篇笔记反复强调：`rm` 没有 dry-run，但 `rsync --dry-run --delete` 可以安全预览删除操作——见 [10-three-irreversibles.md](../../09-incidents-and-readiness/10-three-irreversibles.md) 与 [00-verification-matrix.md](../../15-interview-cheatsheet/00-verification-matrix.md)。

## 4. 核心优势

### 4.1 增量同步，只传差异数据（最大优势）

块级 Rolling Checksum + 文件级快速跳过，只传变化部分。大文件小改动场景下，带宽和耗时大幅降低——这是 rsync 区别于 `cp`、`tar+scp` 的根本优势。

### 4.2 断点续传

同步中断（网络抖动、磁盘满）后重新执行，已传好的文件/块不会重复传输。配合 `--partial` 保留不完整文件，适合网络不稳定或大批量数据场景。

### 4.3 保持文件属性

`-a` 保留时间戳、权限、属主、软硬链接等，目标端与源端一致。本集群 Prometheus NFS→Ceph 迁移时正是靠 `rsync -a` 保留 UID/GID，避免权限错位——见 [prometheus-nfs-to-ceph-feasibility-2026-11-09.md](../../04-monitoring-gitops/notes/prometheus-nfs-to-ceph-feasibility-2026-11-09.md)。

### 4.4 灵活轻量，无守护进程依赖

无需像 DRBD、Pacemaker 那样配置集群仲裁。一条命令即可完成，配合 crontab 实现周期性异步复制：

```bash
# crontab：每天凌晨 2 点做一次增量同步，限速 50M 避免占用带宽
0 2 * * * rsync -avz --bwlimit=50M --delete /data/ user@backup-host:/backup/data/ >> /var/log/rsync-backup.log 2>&1
```

### 4.5 精细控制：限速、排除、校验

- `--bwlimit` 控制带宽占用，避免影响生产；
- `--exclude` 排除临时文件/日志；
- `--checksum` 强制内容级校验，应对 mtime 不可信场景；
- `--delete` 保持两端一致（镜像模式）。

## 5. 异步复制实践

### 5.1 cron 周期备份（最常见）

```bash
# 增量备份，保留属性，限速，排除大日志
0 2 * * * rsync -avz --bwlimit=50M --delete \
    --exclude='*.log' --exclude='.tmp' \
    /var/lib/app/ user@backup-host:/backup/app/ \
    >> /var/log/rsync-app-backup.log 2>&1
```

### 5.2 rsync 守护进程（多客户端拉取）

服务端配置 `/etc/rsyncd.conf` 暴露模块，多客户端主动拉取，适合一对多备份：

```ini
# /etc/rsyncd.conf
[backup]
    path = /backup
    comment = rsync backup
    read only = yes
    list = no
    auth users = backupuser
    hosts = 172.16.1.0/24
    use chroot = no
```

客户端：

```bash
rsync -avz --password-file=/etc/rsync-pass backupuser@backup-host::backup/ /local/backup/
```

> **本集群现状**：ceph-02 的 rsync 守护进程 `use chroot = no` 且 873 端口对 `0.0.0.0` 开放，审计建议**限制监听地址并开启 chroot**以收窄攻击面——见 [ceph_audit_findings_and_actions.md](../assets/ceph-audit/ceph_audit_findings_and_actions.md) 与 [ceph_non_ceph_process_report.md](../assets/ceph-audit/ceph_non_ceph_process_report.md)。

### 5.3 inotify 触发近实时同步

对需要更短延迟的场景，用 `inotifywait` 监听源目录变化，触发 rsync 增量同步，比固定 cron 更及时：

```bash
# watch.sh：源目录有变化就触发 rsync
inotifywait -m -r -e modify,create,delete /data/ |
  while read -r dir event file; do
    rsync -az --delete /data/ user@backup-host:/backup/data/
  done
```

> 注意：inotify 触发比 cron 实时，但仍是**异步**（事件→触发→传输存在延迟），不适合要求强一致的场景。

### 5.4 K8s Pod 内数据同步

在 K8s 里用临时 Pod 挂载源和目标卷，Pod 内执行 rsync，适合 PVC 间数据迁移：

```bash
# 本集群 Prometheus NFS→Ceph 迁移即用此模式（见 04 章 notes）
kubectl run rsync-helper --rm -it --restart=Never \
  --volume=old:pvc:claimName=prometheus-old \
  --volume=new:pvc:claimName=prometheus-new \
  --overrides='{"spec":{"containers":[{"name":"rsync-helper","image":"alpine","command":["sh","-c","rsync -a /old/ /new/"]}]}}'
```

## 6. 本集群实践

| 场景 | rsync 用法 | 证据 |
|---|---|---|
| ceph-02 备份通道 | `rsync --daemon`（873），`/playbook-backup` 导出至 172.16.1.0/24，与 NFS 双通道 | [ceph_cluster_host_report.md](../assets/ceph-audit/ceph_cluster_host_report.md) |
| Prometheus NFS→Ceph 迁移 | `rsync -a /old/ /new/`，保留 UID/GID，helper Pod 内执行 | [prometheus-nfs-to-ceph-feasibility](../../04-monitoring-gitops/notes/prometheus-nfs-to-ceph-feasibility-2026-11-09.md) |
| 不可逆操作预览 | `rsync --dry-run --delete` 替代 `rm` 的 dry-run | [10-three-irreversibles.md](../../09-incidents-and-readiness/10-three-irreversibles.md) |

**本集群定位**：rsync 是**文件级异步备份与迁移工具**，不承担集群内强一致复制。灾备核心仍是 etcd 快照 + CNPG barman 备份 + GitOps（见 [10-velero-disaster-recovery.md](10-velero-disaster-recovery.md) §2 灾备基线），rsync 是文件/目录级的补充通道。

## 7. 故障排查

| 现象 | 可能原因 | 排查与修复 |
|---|---|---|
| 每次全量传输，没体现增量 | 目标端 mtime 不可靠 / 跨文件系统时间戳精度丢失 | 用 `--checksum` 强制内容校验；或统一两端时区/时间源 |
| `--delete` 误删目标端文件 | 路径末尾斜杠语义错误，或 dry-run 没做 | 先用 `--dry-run -v` 预览；注意 `/data/` 与 `/data` 区别（见下） |
| 大文件同步慢 | 首次全量或块大小不合适 | 首次全量后增量才快；大文件可调 `--block-size`（如 `--block-size=32768` 减少块数量） |
| 权限/属主丢失 | 没用 `-a`，或目标端非 root | 用 `-a` 保留属性；跨系统注意 UID/GID 映射（本集群用 fsGroup） |
| 传输中断后重传整个文件 | 未用 `--partial` | 加 `--partial --inplace` 保留已传数据，下次续传 |
| rsyncd 安全风险 | `use chroot = no` + 端口全开 | 开启 chroot、限制 `hosts`、用 `auth users` + 密码文件 |

**路径斜杠语义（高频踩坑）**：

```bash
rsync -avz /data/  dest/    # 同步 /data 下的内容到 dest/（dest/ 下直接是文件，不含 data 目录）
rsync -avz /data   dest/    # 同步 /data 目录本身到 dest/（dest/data/ 下是文件）
```

## 8. 推荐规范

1. **生产操作前必做 `--dry-run`**：尤其是带 `--delete` 的镜像同步，先预览再执行；
2. **备份用 `-a` 保留属性**：权限、属主、时间戳是恢复可用的前提；
3. **限速保生产**：跨网络/共享链路用 `--bwlimit` 控制带宽，避免影响业务；
4. **rsyncd 收紧安全**：开启 `use chroot = yes`、限制 `hosts` 来源、使用 `auth users`，避免 873 端口裸奔；
5. **异步复制要有 RPO 意识**：rsync 是异步的，存在数据延迟——关键数据用同步复制或数据库原生复制，rsync 做兜底文件级备份；
6. **演练留痕**：备份后定期验证可恢复性，记录 RTO/RPO 实测值（与 [10-velero-disaster-recovery.md](10-velero-disaster-recovery.md) §4 DR 演练方法论一致）；
7. **日志留底**：cron 任务重定向日志，便于追溯每次同步结果与异常。

## 9. 原篇索引

| 笔记 | 对应本篇内容 |
|---|---|
| [assets/ceph-audit/ceph_cluster_host_report.md](../assets/ceph-audit/ceph_cluster_host_report.md) | §6 ceph-02 rsync 双备份通道 |
| [assets/ceph-audit/ceph_non_ceph_process_report.md](../assets/ceph-audit/ceph_non_ceph_process_report.md) | §5.2 rsync 守护进程、§7 安全排查 |
| [assets/ceph-audit/ceph_audit_findings_and_actions.md](../assets/ceph-audit/ceph_audit_findings_and_actions.md) | §5.2 chroot/hosts 加固建议 |
| [../../04-monitoring-gitops/notes/prometheus-nfs-to-ceph-feasibility-2026-11-09.md](../../04-monitoring-gitops/notes/prometheus-nfs-to-ceph-feasibility-2026-11-09.md) | §4.3、§5.4 rsync -a 保留属性、Pod 内迁移 |
| [../../09-incidents-and-readiness/10-three-irreversibles.md](../../09-incidents-and-readiness/10-three-irreversibles.md) | §3.4 dry-run 预览 |
| [../../15-interview-cheatsheet/00-verification-matrix.md](../../15-interview-cheatsheet/00-verification-matrix.md) | §3.4 dry-run 验证证据 |
