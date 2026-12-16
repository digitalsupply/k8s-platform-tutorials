# 故障 W3-8：StorageClass 不存在（PVC 供给失败）

## 故障注入

PVC 引用一个不存在的 StorageClass——与 W1-3 同源（从"存储视角"再看一遍：W1-3 看的是 PVC 事件，本故障看供给链与 PV 的关系）：

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: pvc-08
  namespace: fault-lab
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: no-such-sc    # 不存在
  resources:
    requests:
      storage: 1Gi
```

## 你的任务

排查 PVC 为什么不 Bound。请执行：

```bash
# 1. PVC 状态（Phase: Pending）
kubectl -n fault-lab get pvc pvc-08

# 2. PVC 事件（关键：ProvisioningFailed——与 W1-3 对照）
kubectl -n fault-lab describe pvc pvc-08 | grep -A5 'Events'

# 3. 供给链对照：SC → provisioner → PV（关键：三条链路断在哪）
kubectl get sc no-such-sc    # SC 不存在（NotFound）
kubectl get pv               # 没有对应 PV（供给失败就没 PV）

# 4. 与 W1-3 的对照（同故障两视角）
#    W1-3：PVC Pending + ProvisioningFailed 事件（事件层）
#    W3-8：SC NotFound + 无 PV（资源层）——两个视角互补
```

**思考**：
- 动态供给的完整链：PVC → SC（provisioner）→ PV。SC 名错一格，整链断
- `kubectl get sc no-such-sc` 的 NotFound 与事件里的 ProvisioningFailed 是同一事实的两层表达
- 静态供给对照：如果 PV 已手工建好（volumeMode/accessModes/capacity 匹配），PVC 不依赖 SC——"SC 不存在"只杀动态供给

## 修复

```bash
kubectl -n fault-lab delete pvc pvc-08
```
