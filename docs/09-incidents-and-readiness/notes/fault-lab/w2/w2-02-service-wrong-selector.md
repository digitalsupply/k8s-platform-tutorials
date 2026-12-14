# 故障 W2-2：Service selector 写错（后端在跑但 endpoints 空）

## 故障注入

真实的 nginx Pod 在跑（label app=web），但 Service 的 selector 写错（app=web-wrong）：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: web-backend
  namespace: fault-lab
  labels:
    app: web            # Pod 真实 label
spec:
  containers:
    - name: nginx
      image: nginx:1.25
---
apiVersion: v1
kind: Service
metadata:
  name: svc-02
  namespace: fault-lab
spec:
  selector:
    app: web-wrong      # selector 写错——对不上 Pod 的 app=web
  ports:
    - port: 80
      targetPort: 80
```

## 你的任务

排查“Pod 在跑为什么 endpoints 空”。请执行：

```bash
# 1. endpoints 空
kubectl -n fault-lab get endpoints svc-02

# 2. Service 的 selector
kubectl -n fault-lab describe svc svc-02 | grep -i selector

# 3. 关键对照：Pod 的 label vs Service 的 selector
kubectl -n fault-lab get pods --show-labels
```

**思考**（与 W2-1 的区别）：W2-1 是“没有后端”，这个故障是“后端在跑但对不上”——selector 匹配是**字符串全等**，一个字符之差就断。

## 修复

```bash
kubectl -n fault-lab delete svc svc-02
kubectl -n fault-lab delete pod web-backend
```
