# 故障 W2-4：Ingress 502（路由通但后端不应答）

## 故障注入

后端 Pod 在跑、Service 存在——但 **targetPort 写错**（nginx 听 80，Service 指向 8080）。Traefik 能连到 Pod 但端口无监听 → 502：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: web-backend
  namespace: fault-lab
  labels:
    app: web
spec:
  containers:
    - name: nginx
      image: nginx:1.25
---
apiVersion: v1
kind: Service
metadata:
  name: svc-04
  namespace: fault-lab
spec:
  selector:
    app: web
  ports:
    - port: 80
      targetPort: 8080      # 写错：nginx 听 80，不是 8080
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: ingress-04
  namespace: fault-lab
spec:
  ingressClassName: traefik
  rules:
    - host: fault-04.local
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: svc-04
                port:
                  number: 80
```

## 你的任务

排查为什么 502。请执行：

```bash
# 1. endpoints 非空（后端 Pod 在——与 W2-1/2 的空 endpoints 不同！）
kubectl -n fault-lab get endpoints svc-04

# 2. Service 的 targetPort vs Pod 实际监听端口
kubectl -n fault-lab describe svc svc-04 | grep -A2 TargetPort

# 3. Pod 内 nginx 实际听什么端口
kubectl -n fault-lab exec web-backend -- sh -c 'netstat -tlnp 2>/dev/null || cat /proc/net/tcp' | head -5
```

**验证**（需要 /etc/hosts 加一行 `10.0.0.252 fault-04.local`，同 W2-3 的手法）：

```bash
curl http://fault-04.local/
# 期望：502 Bad Gateway——路由通了，后端端口无监听
```

**思考**（W2-3 vs W2-4 的本质区别）：
- 404：路由层断（Service 不存在）
- 502：路由通了，后端不应答（端口错/应用挂）——**Traefik 知道后端在哪，但连不上/收不到有效响应**

## 修复

```bash
kubectl -n fault-lab delete ingress ingress-04
kubectl -n fault-lab delete svc svc-04
kubectl -n fault-lab delete pod web-backend
```
