# 存储与数据库运维集成教程（Ceph × Kubernetes × PostgreSQL）

> **整合日期**：2026-12-09
> **整合来源**：`notes/` 下 24 篇实测文档（**原文件全部保留不动**，本文按运维知识分类捋顺关系，细节与原始证据见各原篇）
> **实时核对**：2026-12-09 现场采集（标注 ⁅实时⁆ 的数据）
> **数字约定**：可变数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准，本文不写死

---

## 〇、本集群存储与数据库全景（2026-12-09 实时核对）

```
Ceph 集群（Reef 18.2.8，3 mon：10.0.0.31/41/51，ceph-01/02/03）
   └─ pool k8s-rbd（RBDthin）──── 被 Ceph-CSI 消费
Kubernetes（v1.35.9，6 节点）
   ├─ StorageClass ceph-rbd-sc（rbd.csi.ceph.com，Retain，Immediate）── Ceph-CSI RBD 3.18.2
   ├─ StorageClass nfs-sc（example.com/nfs，Delete）── nfs-subdir-external-provisioner v4.0.2
   └─ PV/PVC ⁅实时⁆ 33 / 33，全部 Bound
CloudNativePG（Operator 1.30.1）
   └─ cnpg-system/pg16-ceph（PG 16.15，2 实例：-4 主 / -3 备）
       ├─ 业务库：n8n / compassio / keycloak / deeptutor / mytest
       ├─ 备份：barman-cloud 插件 0.15.1 → S3（RGW），ScheduledBackup 每天全量
       └─ 11 个 Secret（详见 cnpg-cluster-secrets-webhooks）
对象存储：Ceph RGW（**不是 MinIO**，见 minio-vs-ceph-rgw-analysis）
```

**实时核对快照（2026-12-09）**：

| 项 | 实测值 |
|---|---|
| StorageClass | `ceph-rbd-sc`（Retain/Immediate/可扩容）、`nfs-sc`（Delete） |
| PV / PVC | 33 / 33，全部 Bound（早间 current-state 为 32，实时以 `kubectl get pv` 为准） |
| CNPG 集群 | healthy，instances=2，currentPrimary=`pg16-ceph-4` |
| ScheduledBackup | `pg16-ceph-daily-full` 在跑（64d），上次备份 10h 前 |
| m01 磁盘 | `/dev/sda1` 77G 用 70G（**92%**，偏紧） |
| m01 内存 | 7.8Gi 总，available 1.8Gi（偏紧） |
| ceph-01 SSH | ⚠️ 当前密钥失效（`Permission denied`），Ceph 侧实时数据以 2026-11-24 容量审计为准 |

---

## 一、存储基础：SC / PV / PVC 的关系

**一句话**：SC 是配方（provisioner + reclaimPolicy + bindingMode），PVC 是申请单，PV 是按配方造出来的卷。动态供给下 PVC 一提交，provisioner 就造 PV 并回填 `claimRef`。

本集群两个 SC 都是动态供给（`claimRef` 由 provisioner 自动填，**不是静态供给手工指定**）：

| SC | provisioner | reclaim | 消费者 |
|---|---|---|---|
| `ceph-rbd-sc` | `rbd.csi.ceph.com` | Retain | CNPG、日志、Prometheus 等有状态应用 |
| `nfs-sc` | `example.com/nfs` | Delete | 测试类 NFS 卷 |

**reclaimPolicy 的运维含义**——这是全章最重要的一课：

- `Delete`：PVC 删除 → PV 和后端卷自动消失（Loki/缓存类数据的正确选择）
- `Retain`（本集群 `ceph-rbd-sc` 的选择）：PVC 删除 → PV 变 `Released` **永久滞留**，后端 RBD 镜像也留下，**必须人工成对清理**（PostgreSQL 这类"PV 兜底"思路的选择，代价是泄漏）

**完整字段走查**（用真实对象 `pg16-ceph-3` 的 PVC→PV→RBD image 链路）：

> 原篇：[sc-pv-pvc-relationship-2026-12-09.md](notes/sc-pv-pvc-relationship-2026-12-09.md)（含两个 SC 完整配方 dump、claimRef/provisioner 字段实测、动态 vs 静态供给对照）

---

## 二、PV 生命周期：Released 状态、清理流程与泄漏链

**Released 是怎么产生的**：

```
PVC 删除 → PV 的 claimRef 指向的 PVC 不存在 → PV 置 Released（K8s 永不自动清）
   ├─ reclaimPolicy=Delete → CSI DeleteVolume → PV 与镜像一并消失
   └─ reclaimPolicy=Retain（本案）→ PV + RBD 镜像双双永久滞留
        └─ 人工 delete pv → 只清 PV 对象，镜像变"无主僵尸"（第二级泄漏）
```

**本集群真实发生过两级泄漏**（2026-10-05 审计发现 11 个泄漏对象：9 个 Released PV + 2 个无 PV 追溯的僵尸镜像），根因就是 `ceph-rbd-sc` 的 Retain + Loki/PG 实例反复重建。

**清理五步法**（2026-10-06 实测清理 10 个失效 PV 的完整流程）：

1. **盘点识别**：非 Bound 的都是垃圾；Bound 但 PVC 已消失的是异常
2. **备份**（必做）：PV 对象 YAML + 卷内数据导出
3. **安全校验**：Ceph 侧 `watchers=none`、无快照、无 PVC 绑定、无 Pod 挂载
4. **成对删除**：Retain 下**先删 RBD 镜像（trash mv → 复核 → trash rm），再删 PV 对象**；只删 PV 会再产僵尸镜像
5. **验证**：PV 无残留、镜像与 PV 双向 diff 一致、空间回收确认、业务无损

**两个 PostgreSQL 孤儿卷的特殊性**：集群当时零备份，`pg16-ceph-2` 的两卷是唯一额外副本——**先补备份再清理**（这个教训直接催生了下面的备份体系）。

> 原篇：[ceph-rbd-released-pv-audit-20261005.md](notes/ceph-rbd-released-pv-audit-20261005.md)（审计：11 个泄漏对象逐项评估、时间线、PromQL 告警建议）、[pv-cleanup-report.md](notes/pv-cleanup-report.md)（五步执行报告）

---

## 三、Ceph 集群运维：容量、健康与磁盘

**容量告警排查范式**（2026-11-24 `OSD_NEARFULL`/`POOL_NEARFULL` 实战）：

```
告警 → ceph df 按 pool 拆占用 → 找增长池 → 拆池内大镜像/对象
  → 本案根因：etcd-backups bucket 持续增长（备份保留策略问题）
  → 处理：清理过期备份 + 调整保留期
```

**关键认知**：
- Ceph 容量看 `ceph df` 的 **USE%**（数据/总量），不是 OSD 数 × 磁盘
- 删除对象后空间不降是正常现象（PG 回收延迟 + deep scrub 后才归还）
- `k8s-rbd` 是 thin provisioning：PV 声明容量 ≠ 实际占用（`rbd du` 才准）

**磁盘优化两轮**（2026-11-05）：镜像 GC、Pod 日志清理、Harbor 镜像瘦身、PVE discard——节点磁盘紧张时按"镜像 → 日志 → 缓存 → discard"顺序。

**存储压力复盘**（2026-11-24）：告警链路（Ceph → Alertmanager → 企微）验证 + "删除对象空间不降"坑的原因与处理。

> 原篇：[ceph-capacity-nearfull-audit-20261124.md](notes/ceph-capacity-nearfull-audit-20261124.md)、[ceph-storage-pressure-postmortem-20261124.md](notes/ceph-storage-pressure-postmortem-20261124.md)、[ceph-disk-optimization-2026-11-05.md](notes/ceph-disk-optimization-2026-11-05.md)

---

## 四、Ceph-CSI：Operator 原理、升级与重启排障

**Ceph-CSI 3.16.2 → 3.18.2 → Operator 1.1.0 分阶段升级**（GitOps 方式）：provisioner/nodeplugin 逐个滚动、每个阶段验证 RBD 卷可用、回滚预案。升级期间 `ceph-csi-rbd-nodeplugin` 累计重启问题的根因分析与修复。

**Operator 工作原理**（以 Ceph-CSI 为例，也是所有 Operator 的通用模型）：CRD + controller reconcile + RBAC + leader election——改 spec，operator 持续把 reality 拽向 spec。

> 原篇：[ceph-csi-upgrade-to-operator-2026-11-09.md](notes/ceph-csi-upgrade-to-operator-2026-11-09.md)、[ceph-csi-operator-how-it-works-2026-11-09.md](notes/ceph-csi-operator-how-it-works-2026-11-09.md)、[ceph-csi-restart-analysis.md](notes/ceph-csi-restart-analysis.md)（历史快照：Calico 时期）

---

## 五、CNPG 与 PostgreSQL 运维（本集群最重的域）

### 5.1 连接与认证（先读这篇，其他篇的入口）

三条实测路径：

| 途径 | 命令要点 | 结果 |
|---|---|---|
| 应用用户 TCP | `-h 127.0.0.1 -U <app> -d <db>` + secret 密码 | ✅ `n8nuser`/`compassio` |
| 超管 unix socket | exec 进 pod 去掉 `-h`，`-U postgres` | ✅ peer 认证不查密码 |
| 超管 TCP | `-h 127.0.0.1 -U postgres` + 任何密码 | ❌ 超管无密码（`enableSuperuserAccess: false`） |

**最大的坑**：`pg-superuser-secret` 是遗留凭据（secret 里有值但**不是** postgres 当前密码，`pg_authid.rolpassword` 为 NULL）——照它连必失败。真凭据：`pg-secret`（n8nuser）、`compassio/compassio-db-credentials`（compassio）。

### 5.2 Cluster、Secret 与 webhook

`Cluster` CRD 三层结构（菜谱/厨师/菜，为什么不是 StatefulSet）；11 个 Secret 分组（应用凭据/复制/CA/插件）；GitLab webhook（CI 事件）vs CNPG admission webhook（API 准入）是两类东西。

### 5.3 备份体系（barman-cloud）

架构：`Cluster.spec.backup.barmanObjectStore`（存哪）+ `ScheduledBackup`（何时）+ `Backup`（结果）→ sidecar 注入 → WAL 归档（秒级延迟）+ 每天全量双流 → S3。**覆盖面是整实例**（所有库+配置+角色），不是单库。PITR 恢复闭环。

**教训链**：2026-10-05 审计发现零备份 + `ContinuousArchiving=True` 假健康 → 当月建设 barman 体系 → 2026-11-20 归档失败 1 次（`failed_count=1`，待查）。

### 5.4 巡检 cookbook（每天/每周跑）

会话分布（连接池识别）、库/表大小、复制延迟（async 模式 replay_lag 6ms 正常）、WAL 归档 failed_count、锁与长事务——全部有实测 SQL。

### 5.5 角色与密码管理

8 个可登录角色实测：应用一律 `NOSUPERUSER NOCREATEROLE NOCREATEDB`（爆炸半径限制单库内），超管仅 socket 途径。密码轮换三步：ALTER ROLE → 更新应用 secret → rollout restart（期间双密码并存）。

### 5.6 升级与事故复盘

CNPG 1.22 → 1.30.1 升级踩坑（rp_filter、barman 插件、switchover）；`pg16-ceph-2` 频繁重启 + tempo3 Block 落 S3 失败的根因。

> 原篇：[pg-connection-auth-guide-2026-12-09.md](notes/pg-connection-auth-guide-2026-12-09.md)、[pg-daily-inspection-cookbook-2026-12-09.md](notes/pg-daily-inspection-cookbook-2026-12-09.md)、[pg-roles-passwords-management-2026-12-09.md](notes/pg-roles-passwords-management-2026-12-09.md)、[cnpg-operator-how-it-works-2026-11-09.md](notes/cnpg-operator-how-it-works-2026-11-09.md)、[cnpg-cluster-secrets-webhooks-2026-12-08.md](notes/cnpg-cluster-secrets-webhooks-2026-12-08.md)、[cnpg-barman-cloud-backup-system.md](notes/cnpg-barman-cloud-backup-system.md)、[cnpg-upgrade-postmortem-2026-11-08.md](notes/cnpg-upgrade-postmortem-2026-11-08.md)、[pg-s3-incident-report.md](notes/pg-s3-incident-report.md)、[compassio-pg-redis-ops-plan.md](notes/compassio-pg-redis-ops-plan.md)

---

## 六、对象存储与命名排查

`10.0.0.31:7480` 上跑的是 **Ceph RGW（RADOS Gateway）**——"MinIO" 是命名错误引发的排查。RGW 两种访问路径（radosgw vs S3 API）、在节点装 s3cmd/ceph-common 验证 RBD 与对象存储。

> 原篇：[minio-vs-ceph-rgw-analysis.md](notes/minio-vs-ceph-rgw-analysis.md)、[ceph-s3-rbd-client-setup-20261006.md](notes/ceph-s3-rbd-client-setup-20261006.md)

---

## 七、Ceph Dashboard SSO

Ceph Dashboard 只支持 SAML 2.0，GitLab 是 OIDC IdP——用 Keycloak 做协议转换桥梁（Keycloak 接 GitLab OIDC → 发 SAML assertion 给 Dashboard）。

> 原篇：[keycloak-gitlab-ceph-saml-sso.md](notes/keycloak-gitlab-ceph-saml-sso.md)

---

## 八、运维命令速查（按场景）

**连 PG（超管，socket）**

```bash
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- psql -U postgres
```

**连 PG（应用用户，TCP）**

```bash
PW=$(kubectl -n cnpg-system get secret pg-secret -o jsonpath='{.data.password}' | base64 -d)
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  env PGPASSWORD="$PW" psql -h 127.0.0.1 -U n8nuser -d n8n
```

**巡检四连（会话/复制/归档/锁）**

```sql
select datname,usename,count(*) from pg_stat_activity group by 1,2 order by 3 desc;
select state,sync_state,replay_lag from pg_stat_replication;
select archived_count,failed_count,last_archived_time from pg_stat_archiver;
select count(*) from pg_locks where not granted;
```

**PV 健康**

```bash
kubectl get pv --no-headers -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' | sort | uniq -c
# 期望：全部 Bound；出现 Released/Failed 即按第二章清理五步法
```

**Ceph 侧（需 ceph-01 SSH 或 ceph 客户端）**

```bash
ceph health; ceph df; rbd ls k8s-rbd | wc -l; rbd du <镜像>
```

**RBD 镜像成对清理（Retain 下必做）**

```bash
rbd trash mv --pool k8s-rbd csi-vol-<id>   # 先镜像
rbd trash ls k8s-rbd && rbd trash rm --pool k8s-rbd csi-vol-<id>
kubectl delete pv <pv名>                     # 再 PV
```

---

## 九、文档关系与阅读路径

```
入门    〇 全景 → 一 SC/PV/PVC 基础（10-storage-basics.md 是更底层的基础）
日常    五 5.1 连接 → 5.4 巡检 cookbook → 5.5 角色管理
出事    二 PV 清理（Released/Failed）→ 三 Ceph 容量告警 → 四 CSI 重启/升级
深度    五 5.2 Cluster/Secret/webhook → 5.3 备份体系 → 六 对象存储 → 七 SSO
```

**依赖提醒**：
- `ceph-csi-restart-analysis.md`、`ceph-disk-optimization-2026-11-05.md`、`cnpg-upgrade-postmortem-2026-11-08.md` 是**历史快照**（Calico 时期/CNPG 1.22 时期），现状见 current-state；
- `notes/ceph-audit/` 三篇与 `assets/ceph-audit/` 内容相同（原始证据）；
- 可变数字（库数、PV 数、容量）以 current-state §6/§8 与实时 `kubectl`/`ceph` 输出为准。

---

*整合：2026-12-09 ｜ 集群 v1.35.9 + Ceph Reef 18.2.8 + CNPG 1.30.1 ｜ notes 原篇全部保留，本文为分类索引与知识集成*
