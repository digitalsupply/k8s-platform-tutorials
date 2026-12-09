# 31 · Ceph 集群运维：容量、健康与磁盘

> **主题**：Ceph 容量治理、健康检查与节点磁盘优化（SRE 知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）；Ceph 侧实时数据受 ceph-01 SSH 密钥失效限制，以 2026-11-24 审计为最新
> **原篇**：[ceph-capacity-nearfull-audit-20261124.md](notes/ceph-capacity-nearfull-audit-20261124.md)、[ceph-storage-pressure-postmortem-20261124.md](notes/ceph-storage-pressure-postmortem-20261124.md)、[ceph-disk-optimization-2026-11-05.md](notes/ceph-disk-optimization-2026-11-05.md)

---

## 1. 容量告警排查范式（2026-11-24 `OSD_NEARFULL`/`POOL_NEARFULL` 实战）

```
告警 → ceph df 按 pool 拆占用 → 定位增长池 → 拆池内大对象/大镜像
  → 本案根因：etcd-backups bucket 持续增长（备份保留策略问题）
  → 处理：清理过期备份 + 调整保留期
```

**关键认知**：
- 容量看 `ceph df` 的 **USE%**（数据/总量），不是 OSD 数 × 磁盘
- 删除对象后空间不降是正常现象（PG 回收延迟 + deep scrub 后才归还）——"删除对象空间不降"坑的完整原因与处理见原篇复盘
- `k8s-rbd` 是 thin provisioning：PV 声明容量 ≠ 实际占用，`rbd du` 才准

## 2. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| 集群 | Ceph Reef 18.2.8，3 mon（10.0.0.31/41/51），ceph-01/02/03，6 OSD × 30GiB |
| 最近容量事件 | 2026-11-24 NEARFULL（etcd-backups 增长），已处理 |
| m01 磁盘 | `/dev/sda1` 77G 用 70G（**92%**，偏紧） |
| m01 内存 | 7.8Gi 总，available 1.8Gi（偏紧） |
| ceph-01 SSH | ⚠️ 当前密钥失效（`Permission denied`），Ceph 侧实时查询受限——历史遗留问题，审计报告 §5.4 早有记录 |

## 3. 推荐规范：三级容量阈值（联网核实，2026-12-09）

Ceph 三个阈值存在 **OSDMap**（不是 ceph.conf，改配置文件对运行集群无效）：

| 阈值 | 默认 | 触发行为 |
|---|---|---|
| `nearfull_ratio` | 0.85 | HEALTH_WARN，回填可能被限流 |
| `backfillfull_ratio` | 0.90 | 目标 OSD 拒绝回填数据，恢复受阻 |
| `full_ratio` | 0.95 | **所有写入停止**，客户端 ENOSPC |

**生产建议**（多来源一致）：
- 阈值按 OSD（最满那块盘）评估，不是集群平均值
- 运维经验法则：raw 利用率保持 **70–72% 以下**——才能扛住挂一个 failure domain（主机/机架）后仍有空间完成恢复
- 生产收紧告警：`nearfull 0.75 / backfillfull 0.80 / full 0.85`（提前预警，代价是更早触发告警）

**查询与调整命令**（ceph-01 上执行）：

```bash
# 查当前阈值（在 OSDMap 里，不在 ceph.conf）
ceph osd dump | grep -E 'full_ratio|nearfull_ratio|backfillfull_ratio'

# 收紧阈值（运行时生效；建议同步记入 ceph.conf 防重启丢失）
ceph osd set-nearfull-ratio 0.75
ceph osd set-backfillfull-ratio 0.80
ceph osd set-full-ratio 0.85
```

**Prometheus 告警**：75% 与 85% 两级预警，给扩容留时间窗（本集群 Ceph 相关 21 条规则，容量类已有覆盖）。

## 4. 磁盘优化方法论（2026-11-05 两轮实战）

节点磁盘紧张的清理顺序：**镜像 GC → Pod 日志 → 缓存 → PVE discard**。

- 镜像层：containerd GC 策略、Harbor 镜像瘦身、历史 tag 清理
- 运行时：emptyDir/tmpfs 缓存、dmesg/journal 轮转
- 虚拟化层：PVE discard/TRIM 归还空间

两轮合计释放约 137GiB thin pool + 34GiB 节点根盘。**容量治理要区分"镜像/日志/历史对象"和"真实业务数据"**——Prometheus 的 21G 本地数据不属于可清垃圾。

## 5. 日常健康巡检（可执行）

```bash
ceph health                 # 期望 HEALTH_OK
ceph df                     # pool 级 USE%
ceph osd df                 # OSD 级水位（按 OSD 评估阈值！）
ceph osd dump | grep -E 'full_ratio|nearfull'   # 阈值核对（§3）
rbd ls k8s-rbd | wc -l      # 镜像数，与 PV 数对照（PV 33 ↔ 镜像数应一致）
rbd du k8s-rbd/<镜像>       # 实际占用
ceph osd pool stats <pool>  # pg 状态（Rebuilding/Recovery 异常即查）
```

**告警链路**（2026-11-24 验证）：Ceph → Alertmanager → 企微，健康/OSD/PG/容量/延迟/CSI 错误 21 条规则。

## 6. 遗留行动项

- ceph-01 SSH 密钥分发（审计能力受限的历史问题）
- `k8s-rbd` 的 `imageFeatures` 评估加 `fast-diff`（`rbd du` 慢 + 影响 CNPG 克隆性能，见 [32-ceph-csi-operator.md](32-ceph-csi-operator.md)）
- 容量水位常态化监控，避免再逼近 NEARFULL
