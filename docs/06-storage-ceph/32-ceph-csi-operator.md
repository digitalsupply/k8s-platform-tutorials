# 32 · Ceph-CSI 与 Operator 模式：升级、原理与排障

> **主题**：CSI 驱动运维 + Kubernetes Operator 通用模型（云原生核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[ceph-csi-upgrade-to-operator-2026-11-09.md](notes/ceph-csi-upgrade-to-operator-2026-11-09.md)、[ceph-csi-operator-how-it-works-2026-11-09.md](notes/ceph-csi-operator-how-it-works-2026-11-09.md)、[ceph-csi-restart-analysis.md](notes/ceph-csi-restart-analysis.md)

---

## 1. Operator 通用模型（所有 Operator 的共性）

```
CRD（声明式 API）+ controller（reconcile 循环）+ RBAC + leader election
用户改 spec → operator 持续把 reality 拽向 spec（期望状态收敛）
```

以 Ceph-CSI 为例：CSI 驱动本身就是一组 CRD（`CephCSIDriver`/`CephCSIConfig` 等）+ operator Deployment。**理解了这个模型，CNPG、Prometheus Operator、ArgoCD 全是同一套骨架**——这是云原生的通用知识。

## 2. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| StorageClass | `ceph-rbd-sc`（`rbd.csi.ceph.com`，Retain，Immediate，可扩容） |
| 驱动形态 | Ceph-CSI RBD **3.18.2**（2026-11-09 从 3.16.2 分阶段升级完成） |
| provisioner | `ceph-csi-rbd-provisioner`（动态供给 PV，回填 claimRef） |
| nodeplugin | `ceph-csi-rbd-nodeplugin`（attach/mount，节点级 DaemonSet） |
| `imageFeatures` | 仅 `layering`（缺 `fast-diff`，见 §4 建议） |

## 3. 推荐规范：CSI/Operator 升级纪律（本集群实战提炼）

1. **每阶段只动一个组件**（provisioner 或 nodeplugin 单独滚动），不混批
2. **阶段间验证**：RBD 卷可读写、CNPG 复制流正常、`Released` PV 无新增
3. **回滚预案**：每阶段留 manifest 快照，`kubectl apply` 回退
4. **GitOps 化**：升级过程全部走 Git 仓库声明，不手工裸 `kubectl apply`
5. **版本兼容矩阵**：CSI 驱动 ↔ K8s 版本 ↔ Ceph 版本三方核对后再升

**分阶段升级命令骨架**（3.16.2 → 3.18.2 实战）：

```bash
# 每阶段：改 deployment 镜像 → 滚动 → 验证
kubectl -n rook-ceph wait --for=condition=Available deploy/ceph-csi-rbd-provisioner --timeout=120s
# 验证：现有卷读写
kubectl exec -n logging loki-0 -- touch /data/verify && rm /data/verify
# 验证：CNPG 复制流
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  psql -U postgres -At -c "select state from pg_stat_replication"
```

## 4. 推荐规范：`imageFeatures` 与克隆性能

`layering` 是 RBD 基础 feature；**`fast-diff` 缺失的代价**：
- `rbd du` 每次告警 `fast-diff map is not enabled ... operation may be slow`（容量巡检变慢）
- CNPG 每次重建实例（`pg_basebackup` 克隆）性能受损

**建议**：新建 SC 时加 `imageFeatures: layering,exclusive-lock,object-map,fast-diff,journaling`（按驱动默认推荐集），存量镜像不动（改 SC 不追溯存量卷）。

```bash
# 查看当前 SC 配方
kubectl get sc ceph-rbd-sc -o jsonpath='{.provisioner}{" "}{.reclaimPolicy}{" "}{.volumeBindingMode}'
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

## 5. 排障路径（CSI 故障通用思路，可执行）

```bash
# 挂载失败：mount 事件 → nodeplugin 日志
kubectl -n rook-ceph logs -l app=ceph-csi-rbd-nodeplugin --tail=100 | grep -i fail
# 供给失败：provisioner 日志
kubectl -n rook-ceph logs -l app=ceph-csi-rbd-provisioner --tail=100 | grep -i fail
# PV/PVC 状态
kubectl get pv,pvc --show-labels | grep -E 'Released|Failed|Pending'
# Ceph 侧：镜像存在否、有无 watchers
ssh root@10.0.0.31 'rbd info k8s-rbd/<镜像>; rbd status k8s-rbd/<镜像>'
```

**常见坑**：
- PV `Released` 滞留：Retain + PVC 删除 → [30-storage-pv-lifecycle.md](30-storage-pv-lifecycle.md) §5 五步法
- 镜像存在但 PV 查不到：僵尸镜像（第二级泄漏，同上）
- mount 超时：nodeplugin ↔ kubelet 通信、`maprbd` 设备名

## 6. 与存储知识的关系

- SC/PV/PVC 字段细节 → [30-storage-pv-lifecycle.md](30-storage-pv-lifecycle.md)
- Ceph 集群侧容量/健康 → [31-ceph-cluster-ops.md](31-ceph-cluster-ops.md)
- CNPG 消费 CSI 的方式（实例卷也是 RBD 卷）→ [33-cnpg-architecture.md](33-cnpg-architecture.md)
