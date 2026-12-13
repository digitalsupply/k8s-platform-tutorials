# 故障 2：Pod Pending（nodeSelector 无匹配节点）

## 故障注入

Pod 声明一个不存在的 nodeSelector（集群节点都在 zone=test-a，没有 test-z）：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-02
  namespace: fault-lab
spec:
  nodeSelector:
    zone: test-z          # 集群里没有这个 zone
  containers:
    - name: nginx
      image: nginx:1.25
```

## 你的任务

排查为什么 Pending。请执行：

```bash
kubectl -n fault-lab get pod fault-02 -o wide
kubectl -n fault-lab describe pod fault-02
# 关键对照：节点实际有什么 label
kubectl get nodes --show-labels | grep zone
```

## 修复

```bash
kubectl -n fault-lab delete pod fault-02
```
