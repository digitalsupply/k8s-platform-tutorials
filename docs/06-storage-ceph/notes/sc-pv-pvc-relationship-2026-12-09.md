# StorageClass、PV、PVC 的关系：配方、真实卷和申请单

> **日期**：2026-12-09
> **集群**：kubeadm Kubernetes `v1.35.9`，Ceph Reef `18.2.8`（外部），Ceph-CSI RBD `3.18.2`
> **证据**：[sc-pv-pvc-evidence-20261209.txt](../assets/storage-basics/sc-pv-pvc-evidence-20261209.txt)（只读采集）

一句话：

> **SC（StorageClass）是一张“配方”，PV（PersistentVolume）是一个“真实存在的卷对象”。**
> **PVC 申请时引用 SC，provisioner 按配方动态造出 PV，再把 PV 和 PVC 双向绑定。**

本文用本集群的真实对象把这个链路走一遍，并纠正一个常见误解：
**“NFS 的 SC 是静态供给、claimRef 手工指定”——不对，本集群两个 SC 都是动态供给。**

---

## 1. 三者关系

```text
你写的（申请单）          模板（配方）              系统生成的（真实卷）
   PVC                     SC                       PV
     │                       │                        ▲
     │ spec.storageClassName │                        │ provisioner 按配方创建
     └──────────────────────►│                        │
                             │  provisioner: rbd.csi.ceph.com
                             │  parameters: pool=k8s-rbd ...
                             │                        │
                             └────────────────────────┘
                                                      │
                             PV.spec.claimRef ◄───────┘ 绑定（双向锁定）
```

- **PVC**：命名空间内，你写的“要 10Gi、RWO、用 ceph-rbd-sc”
- **SC**：集群级模板，说“用哪个 provisioner、什么参数、删了怎么回收”
- **PV**：集群级真实对象，背后是 Ceph RBD image / NFS 目录 / 云盘

---

## 2. 本集群两个 SC 都是动态供给

```bash
kubectl get sc -o custom-columns='NAME:.metadata.name,PROVISIONER:.provisioner,RECLAIM:.reclaimPolicy'
```

实际：

```text
NAME          PROVISIONER        RECLAIM
ceph-rbd-sc   rbd.csi.ceph.com   Retain
nfs-sc        example.com/nfs    Delete
```

两个 SC **都有 provisioner**，都走动态供给，只是 provisioner 不同：

| SC | provisioner | 谁在干 | 建什么 |
|---|---|---|---|
| `ceph-rbd-sc` | `rbd.csi.ceph.com` | ceph-csi（RBD CSI driver） | Ceph pool `k8s-rbd` 里的 RBD image |
| `nfs-sc` | `example.com/nfs` | nfs-subdir-external-provisioner | NFS server `10.0.0.1` 上的目录 |

`nfs-sc` 不是“没有 provisioner 的静态 SC”。它的 provisioner 是
`example.com/nfs`，由 `nfs-provisioner` namespace 里的
`nfs-subdir-external-provisioner:v4.0.2` Deployment 实现。

---

## 3. 实例：`pg16-ceph-3` 完整链路

### 3.1 PVC（你写的）

```bash
kubectl -n cnpg-system get pvc pg16-ceph-3 -o json | jq '{
  sc:.spec.storageClassName, size:.spec.resources.requests.storage,
  modes:.spec.accessModes, phase:.status.phase, volume:.spec.volumeName}'
```

实际：

```text
sc: ceph-rbd-sc
size: 10Gi
modes: [ReadWriteOnce]
phase: Bound
volume: pvc-312f456c-85da-4c85-b6a4-3aa2a682900a
```

### 3.2 SC（配方）

```bash
kubectl get sc ceph-rbd-sc -o json | jq '{provisioner, reclaim, binding, expansion, parameters}'
```

实际：

```text
provisioner: rbd.csi.ceph.com        # ceph-csi 的 RBD provisioner
reclaim: Retain                      # PVC 删了，PV 保留
binding: Immediate
expansion: true                      # 允许扩 PVC
parameters:
  clusterID: 594e535e-...
  pool: k8s-rbd                      # Ceph 里用哪个 pool
  imageFeatures: layering
  mountOptions: [discard]
```

### 3.3 PV（系统生成的，provisioner 按配方造出来的）

```bash
kubectl get pv pvc-312f456c-85da-4c85-b6a4-3aa2a682900a -o json | jq '{
  phase:.status.phase, sc:.spec.storageClassName,
  claim:.spec.claimRef, csi:.spec.csi}'
```

实际：

```text
phase: Bound
sc: ceph-rbd-sc                        # 和 PVC 引用的是同一个 SC
claim:
  name: pg16-ceph-3                    # 指回 PVC（双向锁定）
  ns: cnpg-system
  uid: 312f456c-85da-4c85-b6a4-3aa2a682900a
csi:
  driver: rbd.csi.ceph.com
  volumeHandle: 0001-0024-594e535e-...-0a6cc9fb-...
  volumeAttributes:
    pool: k8s-rbd
    imageName: csi-vol-0a6cc9fb-1001-41bd-bf9c-f8f206b8c13e   # Ceph 里的 RBD image
```

链路串起来：

```text
PVC pg16-ceph-3 (10Gi, ceph-rbd-sc)
  → provisioner rbd.csi.ceph.com 按 SC 配方
  → 在 Ceph pool k8s-rbd 创建 RBD image csi-vol-0a6cc9fb-...
  → 生成 PV pvc-312f456c-...（claimRef 指回 PVC）
  → kubelet 调 ceph-csi 把 RBD map 到节点、格式化 ext4、挂进 Pod
```

---

## 4. 绑定靠哪些字段

| 字段 | 在哪 | 作用 |
|---|---|---|
| `PVC.spec.storageClassName` | PVC | 引用哪个 SC；provisioner 按它造 PV |
| `PV.spec.storageClassName` | PV | 和 PVC 一致，证明“出身” |
| `PV.spec.claimRef` | PV | 指回 PVC（name/namespace/uid），**绑定后 PV 就是 PVC 的了** |
| `PVC.spec.volumeName` | PVC | 指向 PV |
| `PV.status.phase` / `PVC.status.phase` | 两边 | `Bound` 表示已绑定；PVC 找不到卷时为 `Pending` |

PVC 找 PV 的顺序：

1. 有 `volumeName` → 直接用指定 PV；
2. 否则找 `phase=Available` 且 SC 相同、容量够、访问模式兼容的 PV；
3. 找不到且 SC 有 provisioner → **动态供给**，provisioner 造新 PV；
4. 都找不到 → PVC 一直 `Pending`。

---

## 5. 动态供给 vs 静态供给

| | 动态供给（本集群两个 SC 都是） | 静态供给 |
|---|---|---|
| PV 谁创建 | provisioner 按 SC 创建 | 管理员手工 `kubectl apply` PV |
| PVC 怎么写 | 写 `storageClassName` + size | PV 里写 `claimRef` 或留空等匹配 |
| PV 命名 | `pvc-<uuid>`（provisioner 生成） | 管理员自定义 |
| 典型场景 | 大部分业务卷 | 已有云盘/NFS 目录要挂进来 |

### 5.1 纠正：`nfs-sc` 也是动态供给

看一个真实 NFS PV：

```bash
kubectl get pv pvc-04a6d4d8-6728-4066-85e4-01c5ab152d86 -o yaml
```

关键证据：

```yaml
metadata:
  annotations:
    pv.kubernetes.io/provisioned-by: example.com/nfs   # ← provisioner 建的
  name: pvc-04a6d4d8-6728-4066-85e4-01c5ab152d86      # ← pvc-<uuid> 命名，动态供给的特征
spec:
  claimRef:
    name: pvc-7e6a40b078          # ← provisioner 填的，不是人填的
    namespace: cicd
  nfs:
    path: /data/nfs/cicd-pvc-7e6a40b078-pvc-04a6d4d8-...
    server: 10.0.0.1
```

`claimRef` 是 provisioner 创建 PV 后**自动填**的，不是管理员手工指定。
PV 名 `pvc-<uuid>` 也是动态供给的标准命名。

### 5.2 NFS 动态供给的完整链路

```text
PVC 要 nfs-sc
  → kube-controller 调 provisioner example.com/nfs
  → nfs-subdir-external-provisioner 在 NFS server (10.0.0.1) 建目录
      /data/nfs/<ns>-<pvc名>-<pv名>
  → provisioner 创建 PV（nfs server/path），填 claimRef
  → 绑定完成
```

对比 ceph：

```text
PVC 要 ceph-rbd-sc
  → kube-controller 调 provisioner rbd.csi.ceph.com
  → ceph-csi 在 Ceph pool k8s-rbd 建 RBD image
  → ceph-csi 创建 PV（csi volumeHandle），填 claimRef
  → kubelet 调 ceph-csi map RBD、格式化 ext4、挂载
```

### 5.3 真正的静态供给长什么样

如果 SC 没有 provisioner（比如 `provisioner: ""` 或干脆不写），PVC 就找不到人建卷，
只能匹配管理员手工 `kubectl apply` 的 PV，那些 PV 里才需要人手工写 `claimRef`：

```yaml
# 静态供给：管理员手工建 PV，PVC 按 SC 名匹配
apiVersion: v1
kind: PersistentVolume
metadata:
  name: my-cloud-disk
spec:
  storageClassName: my-static-sc    # PVC 引用这个 SC
  capacity:
    storage: 100Gi
  accessModes: [ReadWriteOnce]
  claimRef:                          # ← 手工指定给谁
    name: my-pvc
    namespace: default
  csi:
    driver: disk.csi.example.com
    volumeHandle: disk-12345
```

本集群 **没有** 这种静态 SC。两个 SC 都有 provisioner，都走动态供给。

---

## 6. `reclaimPolicy`：删 PVC 时发生什么

本集群两种策略都有，实测分布：

```bash
kubectl get pv --no-headers | awk '{print $4}' | sort | uniq -c
```

实际：

```text
     18 Delete
     14 Retain
```

- **Retain**（`ceph-rbd-sc`，数据卷：CNPG、prometheus、kafka、loki …）：
  删 PVC → PV 变 `Released`，**RBD image 保留**。数据还在，但要手工重建 PVC
  静态绑定（改 claimRef）才能再用；本集群曾因此积累 10 个 Released PV
  （见 [06 章坑 1](../README.md) 与 [pv-cleanup-report.md](pv-cleanup-report.md)）。

- **Delete**（`nfs-sc`，临时/可再生卷：CI 的 `cicd/pvc-*` …）：
  删 PVC → PV 和后端资源一起删。CI 临时卷适合这种。

所以：**数据库用 Retain，临时构建缓存用 Delete**，
`reclaimPolicy` 在 SC 上定，PV 创建后不可改。

---

## 7. 常见误解

| 误解 | 实际 |
|---|---|
| “SC 创建卷” | SC 只是配置；真正创建 PV 的是 SC 里指定的 **provisioner**（ceph-csi / nfs provisioner） |
| “PV 在 PVC 里” | PV 是集群级对象，PVC 只是引用它（`volumeName`/`claimRef`） |
| “删 PVC = 删数据” | Retain 下数据在 RBD image 里还活着，只是 PV 变 Released |
| “扩容是 PVC 自己的事” | 要 SC `allowVolumeExpansion: true`，改 PVC size 后 ceph-csi 在线扩 RBD |
| “SC 可以随时换” | 卷创建后 SC 不可变；换 SC = 新建 PVC + 迁数据 |
| “nfs-sc 是静态供给，claimRef 手工指定” | 本集群 `nfs-sc` 有 provisioner `example.com/nfs`，claimRef 由 provisioner 自动填 |
| “RWO = 单 Pod” | RWO = 单节点；同节点多 Pod 可共享，跨节点不行 |

---

## 8. 常用命令

```bash
# SC 配方
kubectl get sc ceph-rbd-sc -o yaml

# PVC -> PV -> 后端 image 一条链
kubectl -n cnpg-system get pvc pg16-ceph-3 -o jsonpath='{.spec.volumeName}'
kubectl get pv pvc-312f456c-85da-4c85-b6a4-3aa2a682900a \
  -o jsonpath='{.spec.csi.volumeAttributes.imageName}'

# 全集群 PV/PVC 对账
kubectl get pv --no-headers | awk '{print $4}' | sort | uniq -c   # reclaim 策略
kubectl get pv --no-headers | awk '{print $5}' | sort | uniq -c   # phase
kubectl get pvc -A --no-headers | awk '{print $3}' | sort | uniq -c

# Ceph 侧核对（image 是否存在、有没有 watchers）
rbd -p k8s-rbd info csi-vol-0a6cc9fb-1001-41bd-bf9c-f8f206b8c13e
```

一句话总结：**PVC 引用 SC，SC 的 provisioner 按配方造 PV，PV 用 `claimRef` 和 PVC
双向绑定，背后才是 Ceph RBD image 或 NFS 目录；SC 管“怎么造、怎么回收”，PV 管“这个卷
现在在哪、归谁”。**
