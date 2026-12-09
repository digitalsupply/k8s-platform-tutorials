# 30 · 存储卷生命周期：SC/PV/PVC 关系与 Released 清理

> **主题**：Kubernetes 存储基础——配方、申请单、卷，以及"删了 PVC 之后发生了什么"
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §6

---

## 1. 概念：三个对象与两种供给

```
StorageClass（配方）──provisioner 按配方──> PV（真实卷）<──claimRef── PVC（申请单）
```

- **StorageClass**：provisioner + reclaimPolicy + volumeBindingMode——"怎么造卷、卷没了怎么处理"的标准配方
- **PVC（PersistentVolumeClaim）**：申请容量/访问模式/SC 名，等价于订单
- **PV（PersistentVolume）**：订单履约结果，`claimRef` 回填指向申请它的 PVC

**两种供给模式**：
| 模式 | 机制 | claimRef 谁填 |
|---|---|---|
| 动态供给 | PVC 一提交，provisioner watch 到即造 PV | provisioner 自动回填 |
| 静态供给 | 管理员先造 PV，PVC 靠 `selector` 认领 | 手工指定 |

本集群两个 SC **都是动态供给**（`claimRef` 由 provisioner 填——"nfs-sc 是静态供给手工指定"是常见误解，实测 `provisioned-by` 注解可证）。

## 2. 原理：动态供给时序与 Released 状态机

**动态供给的完整时序**（PVC 提交后）：

```
kube-controller-manager 看到 PVC（无 PV 匹配）
  → external-provisioner sidecar watch 到（CSI 驱动注册了 provisioner）
  → 调用 CSI CreateVolume（后端 Ceph 建 RBD 镜像）
  → 建 PV 对象（provisioner 写 spec.csi.* 字段 + claimRef 回填）
  → PV 与 PVC 绑定（kubelet 见 Bound）
```

**Released 状态机**（PVC 删除后的全部路径）：

```
PVC 删除 → claimRef 指向的 PVC 不存在 → PV 置 Released（K8s 设计上永不自动清）
   ├─ reclaimPolicy=Delete → external-attacher 调 CSI DeleteVolume → PV 与镜像一并消失
   └─ reclaimPolicy=Retain → PV + RBD 镜像双双永久滞留
        └─ 人工 delete pv → K8s 只清 PV 对象，镜像变"无主僵尸"（第二级泄漏）
```

本集群真实发生过两级泄漏（2026-10-05 审计：9 个 Released PV + 2 个无 PV 追溯的僵尸镜像 ≈3.62 GiB，根因 = `ceph-rbd-sc` 的 Retain + Loki/PG 实例反复重建）。

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| `ceph-rbd-sc` | `rbd.csi.ceph.com`，Retain，Immediate，可扩容 |
| `nfs-sc` | `example.com/nfs`（nfs-subdir-external-provisioner v4.0.2），Delete |
| PV / PVC | **33 / 33，全部 Bound** |
| CNPG 卷 | 数据盘 10Gi、WAL 盘 5Gi（扩容能力已开启） |
| VolumeSnapshotClass | **未安装**（`the server doesn't have a resource type "volumesnapshotclass"`）——快照能力缺失 |

## 4. 推荐规范

- **按工作负载拆分 SC**：可重建数据（Loki/缓存/测试）用 `Delete`；有状态数据用 `Retain` + 备份体系兜底——"该删的自动删、该留的有备份"
- **Released PV 存量纳入巡检与告警**（PromQL 见 §5）——Retain 集群没有这个检查就等于没有泄漏检测
- **成对清理纪律**：Retain 下删 PV 永远先删镜像，顺序反了会留指向空镜像的脏 Released PV

## 5. 日常运维实践（可执行）

**巡检命令（每天）**

```bash
# PV phase 分布：期望全部 Bound
kubectl get pv --no-headers -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' | sort | uniq -c
# Released/Failed 即触发清理流程
kubectl get pv -o jsonpath='{range .items[?(@.status.phase=="Released")]}{.metadata.name}{"\n"}{end}'
```

**PromQL 告警**（本集群 235 条规则中原为空白，审计后建议补充）：

```promql
count(kube_persistentvolume_status_phase{phase="Released"} == 1) > 0
(time() - on(persistentvolume) kube_persistentvolume_created
  and on(persistentvolume) kube_persistentvolume_status_phase{phase="Released"} == 1) > 86400
```

**清理五步法**（2026-10-06 实测执行）

```bash
# ① 盘点识别：非 Bound 的都是垃圾；Bound 但 PVC 已消失的是异常
# ② 备份（必做）：PV YAML + 卷内数据
kubectl get pv <pv名> -o yaml > backup-pv-<pv名>.yaml
# ③ 安全校验（Ceph 侧）：watchers=none、无快照、无 PVC 绑定
rbd status k8s-rbd/<镜像> && rbd info k8s-rbd/<镜像> && rbd trash ls k8s-rbd
# ④ 成对删除：先镜像后 PV
rbd trash mv --pool k8s-rbd csi-vol-<id>
rbd trash ls k8s-rbd && rbd trash rm --pool k8s-rbd csi-vol-<id>
kubectl delete pv <pv名> --wait=true
# ⑤ 验证：镜像↔PV 双向 diff + 业务无损
ssh root@10.0.0.31 'rbd ls k8s-rbd' | sort > /tmp/ceph.txt
kubectl get pv -o jsonpath='{range .items[*]}{.spec.csi.volumeAttributes.imageName}{"\n"}{end}' | sort > /tmp/pv.txt
diff /tmp/ceph.txt /tmp/pv.txt && echo "1:1 OK"
```

**特殊规则**：PostgreSQL 孤儿卷是集群最后的额外副本——**先补备份再清理**（教训见 [06-pg-backup-system](../guides/06-pg-backup-system.md)）。

## 6. 原篇索引

| 原篇 | 内容 |
|---|---|
| [sc-pv-pvc-relationship-2026-12-09.md](../notes/sc-pv-pvc-relationship-2026-12-09.md) | 两个 SC 完整配方 dump、PVC→PV→RBD 真实链路走查、动态 vs 静态供给对照 |
| [ceph-rbd-released-pv-audit-20261005.md](../notes/ceph-rbd-released-pv-audit-20261005.md) | 11 个泄漏对象逐项安全评估、完整时间线、根因定位、PromQL |
| [pv-cleanup-report.md](../notes/pv-cleanup-report.md) | 五步清理的执行报告（10 个失效 PV，95Gi） |
