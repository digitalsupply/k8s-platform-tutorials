# 故障 W2-6：Secret 类型写错（Opaque 当 TLS 用）

## 故障注入

Ingress 引用 TLS Secret，但 Secret 的 **type 是 Opaque 而不是 kubernetes.io/tls**——TLS 挂载/引用时校验失败：

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: tls-secret
  namespace: fault-lab
type: Opaque          # 写错：TLS Secret 必须是 kubernetes.io/tls
data:
  tls.crt: LS0tLS1CRUdJTiBDRVJUSUZJQ0FURS0tLS0tCg==   # 假证书（base64）
  tls.key: LS0tLS1CRUdJTiBQUklWQVRFTEtFUC0tLS0tCg==
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: ingress-06
  namespace: fault-lab
spec:
  ingressClassName: traefik
  tls:
    - hosts: [fault-06.local]
      secretName: tls-secret      # 引用这个"类型不对"的 Secret
  rules:
    - host: fault-06.local
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: svc-not-exist
                port:
                  number: 80
```

## 你的任务

排查 HTTPS 为什么起不来。请执行：

```bash
# 1. Secret 的 type（关键：Opaque vs kubernetes.io/tls）
kubectl -n fault-lab get secret tls-secret -o jsonpath='{.type}{"\n"}'

# 2. Ingress 的 TLS 引用
kubectl -n fault-lab describe ingress ingress-06 | grep -A3 TLS

# 3. 对照：合法的 TLS Secret 长什么样（type + 两个 key）
kubectl -n fault-lab describe secret tls-secret
```

**思考**：
- TLS Secret 的 type 校验在哪一层？（Ingress 控制器的 admission/校验逻辑）
- Opaque Secret 能存 tls.crt/tls.key 数据，但**类型不对为什么就不行**——type 是给控制器的"使用契约"
- 正确构造：`type: kubernetes.io/tls`（tls.crt + tls.key 两个 key 是 type 的隐含契约）

## 修复

```bash
kubectl -n fault-lab delete secret tls-secret
kubectl -n fault-lab delete ingress ingress-06
```
