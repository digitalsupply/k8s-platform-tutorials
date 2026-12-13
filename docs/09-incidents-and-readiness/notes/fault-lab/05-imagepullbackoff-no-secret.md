# 故障 5：ImagePullBackOff（私有仓库 secret 缺失）

## 故障注入

Pod 引用 Harbor 私有仓库镜像（真实 IP），但**没有 imagePullSecrets**——kubelet 拉取时 401：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-05
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: 192.168.67.202:8443/library/nginx:1.25   # Harbor 私有仓库
  # 注意：没有 imagePullSecrets
```

## 你的任务

排查镜像拉取为什么失败。请执行：

```bash
# 1. Pod 状态（同样 ImagePullBackOff——与故障 4 相同的表象！）
kubectl -n fault-lab get pod fault-05

# 2. Pod 事件（关键：与故障 4 的错误措辞不同——Harbor 对无凭据请求返回 not found）
kubectl -n fault-lab describe pod fault-05

# 3. 对照：集群里有没有可用的 imagePullSecret
kubectl -n fault-lab get secret
kubectl -n default get secret | grep registry
```

**思考**：故障 4 和故障 5 的 Pod 状态都是 ImagePullBackOff——怎么区分根因？

**实测对比**（2026-12-13）：

| | 故障 4（镜像名错） | 故障 5（私有仓库无 secret） |
|---|---|---|
| 镜像 | `nginx:1.99.0`（公共仓库） | `192.168.67.202:8443/...`（Harbor 私有） |
| 错误 | `403 Forbidden`（镜像源：tag 不存在） | `not found`（Harbor：匿名访问私有仓库被拒） |
| 根因 | tag 拼写/不存在 | 无 imagePullSecrets |

注意 Harbor 的行为：**匿名请求私有仓库返回 not found 而非 401**——不泄露仓库是否存在（安全设计）。所以私有仓库缺凭据的表象是"镜像不存在"，排查时要想到"是不是仓库私有 + 没带凭据"。

## 修复

```bash
kubectl -n fault-lab delete pod fault-05
```
