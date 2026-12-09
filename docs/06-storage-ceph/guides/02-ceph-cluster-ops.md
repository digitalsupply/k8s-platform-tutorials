# 31 · Ceph 集群运维：容量、健康与磁盘

> **主题**：Ceph 容量治理、健康检查与节点磁盘优化（SRE 知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）；Ceph 侧实时数据受 ceph-01 SSH 密钥失效限制，以 2026-11-24 审计为最新
> **原篇索引**：见 §6

---

## 1. 概念：Ceph 的三层数据模型与容量语义

```
Pool（逻辑池）→ Placement Group（放置组，数据条带化单位）→ OSD（物理盘进程）
```

- **Pool**：应用视角的存储池（`k8s-rbd`、`etcd-backups` 等），配 PG 数、size（副本数）、failure domain
- **PG**：数据条带化单位——对象均匀打散到 PG，PG 整体放置到 OSD 集合（CRUSH 算法决定）
- **OSD**：实际存数据的守护进程，容量以 OSD 为评估单位

**容量语义**：
- `ceph df` 的 USE% 是数据/总量——**不是 OSD 数 × 磁盘**
- thin provisioning（PV 声明容量）≠ 实际占用——`rbd du` 才准
- 删除对象后空间不降是正常现象（PG 回收延迟 + deep scrub 后才归还）

## 2. 原理：三级阈值与容量告警机制

三个容量阈值存在 **OSDMap**（不是 ceph.conf——改配置文件对运行集群无效）：

| 阈值 | 默认 | 触发行为 |
|---|---|---|
| `nearfull_ratio` | 0.85 | HEALTH_WARN，回填可能被限流 |
| `backfillfull_ratio` | 0.90 | 目标 OSD 拒绝回填数据，恢复受阻 |
| `full_ratio` | 0.95 | **所有写入停止**，客户端 ENOSPC |

**评估机制**：阈值按 **OSD**（最满那块盘）评估，不是集群平均值——"集群平均 60% 但某块盘 90%"照样触发。

**告警链路**（本集群）：Ceph mon → Prometheus（ceph exporter）→ Alertmanager → 企微，容量/OSD/PG/健康/延迟/CSI 错误 21 条规则。

## 3. 本集群现状（⁅实时⁆ 2026-12-09，A 级证据：本次经 ceph-01 直采）

| 项 | 值 |
|---|---|
| 集群 | Ceph Reef 18.2.8，clusterID `594e535e-d82c-11f0-afa7-bc24112b746f`，3 mon（quorum 正常，age 2w） |
| 健康 | **HEALTH_OK**；mgr active 于 ceph-02；mds 1/1 up；osd 6/6 up；rgw 2 active |
| 容量 | 180 GiB RAW，已用 **76 GiB（42.31%）**——远低于 70–72% 水位线，健康 |
| 阈值 | `full 0.95 / backfillfull 0.90 / nearfull 0.85`——**默认值未收紧**（§4 收紧建议未采纳） |
| k8s-rbd | 14 个 RBD 镜像（与 RBD PV 数对应） |
| 最近容量事件 | 2026-11-24 NEARFULL（etcd-backups bucket 增长），已处理 |
| m01 磁盘 | `/dev/sda1` 77G 用 70G（**92%**，偏紧） |
| m01 内存 | 7.8Gi 总，available 1.8Gi（偏紧） |

## 4. 推荐规范（联网核实，2026-12-09）

- **运维经验法则**：raw 利用率保持 **70–72% 以下**——才能扛住挂一个 failure domain（主机/机架）后仍有空间完成恢复（多来源一致）
- **生产收紧告警**：`nearfull 0.75 / backfillfull 0.80 / full 0.85`（提前预警，代价是更早触发告警）
- **Prometheus 两级预警**：75% 与 85%，给扩容留时间窗

**查询与调整命令**（ceph-01 上执行）：

```bash
# 查当前阈值（在 OSDMap 里）
ceph osd dump | grep -E 'full_ratio|nearfull_ratio|backfillfull_ratio'
# 收紧阈值（运行时生效；同步记入 ceph.conf 防重启丢失）
ceph osd set-nearfull-ratio 0.75
ceph osd set-backfillfull-ratio 0.80
ceph osd set-full-ratio 0.85
```

## 5. 日常运维实践（可执行）

**巡检命令（每天）**

```bash
ceph health                 # 期望 HEALTH_OK
ceph df                     # pool 级 USE%
ceph osd df                 # OSD 级水位（按 OSD 评估阈值！）
rbd ls k8s-rbd | wc -l      # 镜像数，与 PV 数对照（PV 33 ↔ 镜像数应一致）
ceph osd pool stats <pool>  # PG 状态（Rebuilding/Recovery 异常即查）
```

**容量告警排查范式**（2026-11-24 `OSD_NEARFULL`/`POOL_NEARFULL` 实战）：

```
告警 → ceph df 按 pool 拆占用 → 定位增长池 → 拆池内大对象/大镜像
  → 本案根因：etcd-backups bucket 持续增长（备份保留策略问题）
  → 处理：清理过期备份 + 调整保留期
```

**节点磁盘优化方法论**（2026-11-05 两轮实战）：清理顺序 **镜像 GC → Pod 日志 → 缓存 → PVE discard**——两轮合计释放约 137GiB thin pool + 34GiB 节点根盘。**容量治理要区分"镜像/日志/历史对象"和"真实业务数据"**——Prometheus 的 21G 本地数据不属于可清垃圾。

**m01 偏紧的应对**（⁅实时⁆ 92% 磁盘、available 1.8Gi 内存）：优先清镜像层（containerd GC、Harbor 历史 tag），内存紧张查 Pod request 超卖与 buff/cache 可回收量。

## 6. 原篇索引

| 原篇 | 内容 |
|---|---|
| [ceph-capacity-nearfull-audit-20261124.md](../notes/ceph-capacity-nearfull-audit-20261124.md) | 72% 占用拆解、空间占用排名、etcd-backups 增长根因与处理建议 |
| [ceph-storage-pressure-postmortem-20261124.md](../notes/ceph-storage-pressure-postmortem-20261124.md) | 容量告警完整复盘 + "删除对象空间不降"坑的原因与处理 |
| [ceph-disk-optimization-2026-11-05.md](../notes/ceph-disk-optimization-2026-11-05.md) | 镜像/Pod/GC/Harbor/Tekton/PVE discard 两轮清理（历史快照：Calico 时期） |
