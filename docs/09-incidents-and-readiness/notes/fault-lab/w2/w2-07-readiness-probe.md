# 故障 W2-7：Readiness 探针失败导致流量被摘

## 故障注入

应用正常运行，但 **readiness 探针指向错误路径**（探针 URL 返回 404）——探针失败 → 容器 Ready=False → Service endpoints 摘除该 Pod → **流量不通但 Pod 在跑**：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: app-07
  namespace: fault-lab
  labels:
    app: web
spec:
  containers:
    - name: nginx
      image: nginx:1.25
      readinessProbe:
        httpGet:
          path: /not-exist        # 写错：nginx 根路径是 /，不是 /not-exist
          port: 80
        initialDelaySeconds: 5
        periodSeconds: 5
```

## 你的任务

排查“Pod 在跑但访问不通”。请执行：

```bash
# 1. Pod 状态（Ready=False 但 Running——本故障的标志性状态！）
kubectl -n fault-lab get pod app-07

# 2. 探针失败详情（关键：Readiness probe failed: ... 404）
kubectl -n fault-lab describe pod app-07 | grep -A6 'Readiness probe'

# 3. 服务视角：Pod 被摘出 endpoints
kubectl -n fault-lab get endpoints app-07 2>/dev/null   # 若无 Service，先建一个 selector app=web 的
```

**思考**（与 W2-1/2 的区别）：
- W2-1/2：endpoints 空因为**没有后端**（Pod 不存在/selector 错）
- W2-7：endpoints 空因为**后端 Pod 不 Ready**——Pod 在跑，探针失败，被摘
- **“Pod Running 但没流量” = 探针层**（Ready=False 或探针失败）

## 修复

```bash
kubectl -n fault-lab delete pod app-07
```
