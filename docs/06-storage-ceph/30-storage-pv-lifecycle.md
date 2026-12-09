# 30 · 存储卷生命周期：SC/PV/PVC 关系与 Released 清理

> **主题**：Kubernetes 存储基础——配方、申请单、卷，以及"删了 PVC 之后发生了什么"
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[sc-pv-pvc-relationship-2026-12-09.md](notes/sc-pv-pvc-relationship-2026-12-09.md)、[ceph-rbd-released-pv-audit-20261005.md](notes/ceph-rbd-released-pv-audit-20261005.md)、[pv-cleanup-report.md](notes/pv-cleanup-report.md)

---

## 1. 三个对象的关系

```
StorageClass（配方）──provisioner 按配方──> PV（真实卷）<──claimRef── PVC（申请单）
```

- **SC**：provisioner + reclaimPolicy + volumeBindingMode，定义"怎么造卷、卷没了怎么处理"
- **PVC**：申请容量/访问模式/SC 名，等价于订单
- **PV**：订单履约结果，`claimRef` 回填指向申请它的 PVC

**动态 vs 静态供给**：动态 = PVC 一提交 provisioner 就造 PV 并自动回填 `claimRef`；静态 = 管理员先造好 PV，PVC 靠 `selector` 认领。本集群两个 SC **都是动态供给**（`claimRef` 由 provisioner 填，不是手工指定——这是常见误解）。

## 2. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| `ceph-rbd-sc` | `rbd.csi.ceph.com`，Retain，Immediate，可扩容 |
| `nfs-sc` | `example.com/nfs`（nfs-subdir-external-provisioner v4.0.2），Delete |
| PV / PVC | **33 / 33，全部 Bound**（巡检命令见 §5） |
| CNPG 卷 | `pg16-ceph-3/4` 数据盘 10Gi、WAL 盘 5Gi（扩容能力已开启） |
| VolumeSnapshotClass | **未安装**（`the server doesn't have a resource type "volumesnapshotclass"`）——快照能力缺失，见 §4 建议 |

## 3. reclaimPolicy：运维语义（全章最重要的一课）

| 策略 | PVC 删除后 | 适用 |
|---|---|---|
| `Delete` | PV 与后端卷自动消失 | 可重建数据（Loki/缓存/测试） |
| `Retain` | PV 变 `Released` **永久滞留**，后端镜像也留下，**必须人工成对清理** | 靠 PV 兜底的有状态数据 |

**Released 产生的完整链路**（本集群真实发生过两级泄漏：2026-10-05 审计发现 9 个 Released PV + 2 个无 PV 追溯的僵尸镜像 ≈3.62 GiB，根因 = Retain + Loki/PG 实例反复重建）：

```
PVC 删除 → claimRef 指向的 PVC 不存在 → PV 置 Released（K8s 永不自动清）
   ├─ Delete → CSI DeleteVolume → 卷消失
   └─ Retain → PV + RBD 镜像双双滞留
        └─ 人工 delete pv → 只清 PV 对象，镜像变"无主僵尸"（第二级泄漏）
```

**推荐规范**（K8s 存储最佳实践 + 本集群教训）：
- 按工作负载拆分 SC：可重建数据用 `Delete`，有状态数据用 `Retain` + 备份体系兜底（"该删的自动删、该留的有备份"）
- Retain 集群必须把"Released PV 存量"纳入巡检与告警（见 §4）

## 4. 推荐规范与告警

**PromQL 告警**（本集群 235 条规则中原为空白，审计后建议补充）：

```promql
# Released PV 存量（>0 即告警）
count(kube_persistentvolume_status_phase{phase="Released"} == 1) > 0

# 单个 Released PV 滞留超 24h（created 无 phase 标签，需 join）
(time() - on(persistentvolume) kube_persistentvolume_created
  and on(persistentvolume) kube_persistentvolume_status_phase{phase="Released"} == 1) > 86400

# Ceph 侧容量与 PV 声明容量背离（泄漏探测）
ceph_pool_percent_used{pool="k8s-rbd"}  # 与 PV 声明总量对照
```

**VolumeSnapshot 建议**：CNPG 的备份走 barman-cloud（物理备份），但应用级快照（VolumeSnapshotClass + csi-snapshotter）适合测试/回滚场景——本集群未安装该 CRD，需要时先装 snapshot-controller + 按 SC 的 snapshot 支持配置。

## 5. 清理五步法（2026-10-06 实测执行，可直接复用）

```bash
# ① 盘点识别：非 Bound 的都是垃圾；Bound 但 PVC 已消失的是异常
kubectl get pv --no-headers -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' | sort | uniq -c
kubectl get pv -o jsonpath='{range .items[?(@.status.phase=="Released")]}{.metadata.name}{"\n"}{end}'

# ② 备份（必做）：PV YAML + 卷内数据
kubectl get pv <pv名> -o yaml > backup-pv-<pv名>.yaml
# 卷内数据：rbd map 只读挂载核验，或直接 rbd export 留档

# ③ 安全校验（Ceph 侧，ceph-01 上执行）
rbd status k8s-rbd/<镜像>      # 期望 Watchers: none
rbd info k8s-rbd/<镜像>        # 期望无 parent/children、无快照
rbd trash ls k8s-rbd           # 回收站为空

# ④ 成对删除：Retain 下先删镜像、再删 PV（顺序反了会留脏 Released PV）
rbd trash mv --pool k8s-rbd csi-vol-<id>       # 先 trash（可回滚）
rbd trash ls k8s-rbd && rbd trash rm --pool k8s-rbd csi-vol-<id>
kubectl delete pv <pv名> --wait=true
# 若卡在 finalizer：kubectl patch pv <pv名> -p '{"metadata":{"finalizers":[]}}' --type=merge

# ⑤ 验证：镜像↔PV 双向 diff 一致 + 业务无损
ssh root@10.0.0.31 'rbd ls k8s-rbd' | sort > /tmp/ceph.txt
kubectl get pv -o jsonpath='{range .items[*]}{.spec.csi.volumeAttributes.imageName}{"\n"}{end}' | sort > /tmp/pv.txt
diff /tmp/ceph.txt /tmp/pv.txt && echo "1:1 mapping OK"
```

**特殊规则**：PostgreSQL 孤儿卷是集群最后的额外副本——**先补备份再清理**（教训见 [34-pg-backup-system.md](34-pg-backup-system.md)）。
