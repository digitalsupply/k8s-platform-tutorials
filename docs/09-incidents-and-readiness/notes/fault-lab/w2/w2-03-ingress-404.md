# 故障 W2-3：Ingress 404（路由指向不存在的 Service）

## 故障注入

Ingress 规则把域名路由到一个**不存在的 Service**：

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: ingress-03
  namespace: fault-lab
spec:
  ingressClassName: traefik
  rules:
    - host: fault-03.local
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: svc-not-exist    # 不存在的 Service
                port:
                  number: 80
```

## 你的任务

排查访问 `http://fault-03.local/` 为什么 404。请执行：

```bash
# 1. Ingress 定义（backend 指向谁）
kubectl -n fault-lab describe ingress ingress-03

# 2. 对照：Service 实际存在哪些
kubectl -n fault-lab get svc

# 3. Ingress 的实际后端解析（关键：后端 Service 是否解析成功）
kubectl -n fault-lab get ingress ingress-03 -o jsonpath='{.spec.rules[0].http.paths[0].backend.service.name}{"\n"}'

# 4. （可选）从集群内验证：curl Ingress 的后端 Service
```

**思考**：
- 404 和 502 的区别？（W2-3 是路由断——后端 Service 不存在；W2-4 是后端存在但应用挂）
- Ingress 404 时 Traefik 的日志会说什么？

## 修复

```bash
kubectl -n fault-lab delete ingress ingress-03
```
