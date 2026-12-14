# 故障 W2-1：Service 无 Endpoints（后端不存在）

## 故障注入

Service 的 selector 指向不存在的应用（没有任何 Pod 带这个 label）：

```yaml
apiVersion: v1
kind: Service
metadata:
  name: svc-01
  namespace: fault-lab
spec:
  selector:
    app: web-not-exist    # 没有 Pod 带这个 label
  ports:
    - port: 80
      targetPort: 80
```

## 你的任务

排查 Service 为什么没有 Endpoints。请执行：

```bash
# 1. Service 的 endpoints（关键：ADDRESSES 为空）
kubectl -n fault-lab get endpoints svc-01

# 2. Service 的 selector
kubectl -n fault-lab describe svc svc-01

# 3. 对照：集群里实际跑着哪些 Pod、什么 label
kubectl -n fault-lab get pods --show-labels
```

**思考**：Service 显示正常（ClusterIP 有值），但访问不通——问题出在哪一层？

## 修复

```bash
kubectl -n fault-lab delete svc svc-01
```
