# 32 · Ceph-CSI 与 Operator 模式：升级、原理与排障

> **主题**：CSI 驱动运维 + Kubernetes Operator 通用模型（云原生核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §6

---

## 1. 概念：CSI 接口与 Operator 模式

**CSI（Container Storage Interface）**：K8s 与外部存储系统之间的标准接口——存储厂商实现一次 CSI 驱动，所有 K8s 版本通用。驱动 = 两个服务：

```
Controller service（provisioner/attacher）：CreateVolume/DeleteVolume/ControllerPublish——集群级
Node service（nodeplugin）：NodeStageVolume/NodePublishVolume——节点级 attach/mount
```

**Operator 模式**（云原生的通用骨架）：

```
CRD（声明式 API）+ controller（reconcile 循环）+ RBAC + leader election
用户改 spec → operator 持续把 reality 拽向 spec（期望状态收敛）
```

**理解了这个模型，CNPG、Prometheus Operator、ArgoCD 全是同一套骨架**——这是云原生最重要的通用知识之一。

## 2. 原理：sidecar 协作与 reconcile 收敛

**PV 供给链路**（sidecar 协作，CSI 部署在 kube-controller-manager 旁边）：

```
external-provisioner watch PVC（无 PV 匹配）→ 调驱动 Controller CreateVolume
  → 驱动建 RBD 镜像 → provisioner 建 PV 对象（写 spec.csi.* + claimRef 回填）
external-attacher watch PV（未 attach）→ 调驱动 ControllerPublish → 写 node 信息
kubelet 见 PV 可用 → nodeplugin NodeStage/PublishVolume → 挂载到 Pod 目录
```

**reconcile 循环**：controller watch CRD 事件 → 读 spec（期望）→ 读 reality（现状）→ diff → 执行收敛动作（创建/更新/删除）→ 循环。**幂等性**是 reconcile 的生命线——任何动作重复执行必须无副作用。

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| StorageClass | `ceph-rbd-sc`（`rbd.csi.ceph.com`，Retain，Immediate，可扩容） |
| 驱动形态 | Ceph-CSI RBD **3.18.2**（2026-11-09 从 3.16.2 分阶段升级完成） |
| provisioner | `ceph-csi-rbd-provisioner`（动态供给 PV，回填 claimRef） |
| nodeplugin | `ceph-csi-rbd-nodeplugin`（attach/mount，节点级 DaemonSet） |
| `imageFeatures` | 仅 `layering`（缺 `fast-diff`，见 §4） |

## 4. 推荐规范

**升级纪律**（本集群实战提炼）：
1. **每阶段只动一个组件**（provisioner 或 nodeplugin 单独滚动），不混批
2. **阶段间验证**：RBD 卷可读写、CNPG 复制流正常、`Released` PV 无新增
3. **回滚预案**：每阶段留 manifest 快照，`kubectl apply` 回退
4. **GitOps 化**：升级过程全部走 Git 仓库声明，不手工裸 `kubectl apply`
5. **版本兼容矩阵**：CSI 驱动 ↔ K8s 版本 ↔ Ceph 版本三方核对后再升

**`imageFeatures` 与克隆性能**：`layering` 是基础 feature；**`fast-diff` 缺失的代价**——`rbd du` 告警慢（容量巡检变慢）+ CNPG 每次重建实例（`pg_basebackup` 克隆）性能受损。建议新建 SC 带完整 feature 集（`layering,exclusive-lock,object-map,fast-diff,journaling`），存量镜像不动。

```bash
# 新建带 fast-diff 的 SC（存量 PV 不受影响，新 PVC 生效）
kubectl apply -f - <<'EOF'
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: ceph-rbd-sc-fastdiff
provisioner: rbd.csi.ceph.com
parameters:
  clusterID: <ceph-cluster-id>
  pool: k8s-rbd
  imageFeatures: layering,exclusive-lock,object-map,fast-diff,journaling
  csi.storage.k8s.io/fstype: ext4
reclaimPolicy: Retain
volumeBindingMode: Immediate
allowVolumeExpansion: true
EOF
```

## 5. 日常运维实践（可执行）

**升级每阶段验证命令**

```bash
kubectl -n rook-ceph wait --for=condition=Available deploy/ceph-csi-rbd-provisioner --timeout=120s
# 现有卷读写验证（logging 为例）
kubectl exec -n logging loki-0 -- touch /data/verify && rm /data/verify
# CNPG 复制流验证
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  psql -U postgres -At -c "select state from pg_stat_replication"
```

**排障路径（CSI 故障通用思路）**

```bash
# 挂载失败：nodeplugin 日志
kubectl -n rook-ceph logs -l app=ceph-csi-rbd-nodeplugin --tail=100 | grep -i fail
# 供给失败：provisioner 日志
kubectl -n rook-ceph logs -l app=ceph-csi-rbd-provisioner --tail=100 | grep -i fail
# PV/PVC 状态
kubectl get pv,pvc | grep -E 'Released|Failed|Pending'
# Ceph 侧：镜像存在否、有无 watchers
ssh root@10.0.0.31 'rbd info k8s-rbd/<镜像>; rbd status k8s-rbd/<镜像>'
```

**常见坑**：PV `Released` 滞留（Retain + PVC 删除）→ [03-storage-pv-lifecycle](../guides/03-storage-pv-lifecycle.md) §5；镜像存在但 PV 查不到 = 僵尸镜像（第二级泄漏）；mount 超时查 nodeplugin ↔ kubelet 通信。

## 6. 原篇索引

| 原篇 | 内容 |
|---|---|
| [ceph-csi-upgrade-to-operator-2026-11-09.md](../notes/ceph-csi-upgrade-to-operator-2026-11-09.md) | 3.16.2 → 3.17.2 → 3.18.2 → Operator 1.1.0 分阶段升级与回滚（GitOps） |
| [ceph-csi-operator-how-it-works-2026-11-09.md](../notes/ceph-csi-operator-how-it-works-2026-11-09.md) | Operator/CRD/reconcile 全过程、RBAC、leader election |
| [ceph-csi-restart-analysis.md](../notes/ceph-csi-restart-analysis.md) | nodeplugin 累计重启根因与修复（历史快照：Calico 时期） |
