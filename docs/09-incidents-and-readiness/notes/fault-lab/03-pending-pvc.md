# 故障 3：PVC 未绑定（Pending）

## 故障注入

PVC 引用一个不存在的 StorageClass——provisioner 找不到，PVC 永远 Pending：

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: fault-03
  namespace: fault-lab
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: does-not-exist   # 集群里没有这个 SC
  resources:
    requests:
      storage: 1Gi
```

## 你的任务

排查 PVC 为什么不 Bound。请执行：

```bash
# 1. PVC 状态（Phase: Pending）
kubectl -n fault-lab get pvc

# 2. PVC 事件（关键：provisioner 相关消息）
kubectl -n fault-lab describe pvc fault-03

# 3. 对照：集群实际有哪些 StorageClass
kubectl get sc
```

## 修复

```bash
kubectl -n fault-lab delete pvc fault-03
```
