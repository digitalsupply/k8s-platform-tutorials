# 故障 W2-9：滚动更新卡住（maxUnavailable 与 PDB 冲突）

## 故障注入

Deployment 滚动更新，`maxUnavailable: 0`（不允许任何 Pod 不可用）+ **PDB 要求至少保留 1 个可用**——但 replicas=1：更新时新 Pod 没起来，旧 Pod 不能停（maxUnavailable=0），PDB 又不允许降到 0 可用 → **死锁卡住**：

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web-09
  namespace: fault-lab
spec:
  replicas: 1
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxUnavailable: 0      # 不允许任何不可用（新 Pod 不 Ready，旧 Pod 不能停）
      maxSurge: 1
  selector:
    matchLabels:
      app: web-09
  template:
    metadata:
      labels:
        app: web-09
    spec:
      containers:
        - name: nginx
          image: nginx:1.26    # 新版本
          readinessProbe:            # 新 Pod 永远不 Ready——死锁的可见化手段
            httpGet:
              path: /not-exist
              port: 80
            initialDelaySeconds: 3
            periodSeconds: 5
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: web-09-pdb
  namespace: fault-lab
spec:
  minAvailable: 1            # 至少保留 1 个可用
  selector:
    matchLabels:
      app: web-09
```

## 你的任务

排查滚动更新为什么卡住。请执行：

```bash
# 1. Deployment 状态（关键：UP-TO-DATE=0，AVAILABLE=0，更新卡住）
kubectl -n fault-lab get deploy web-09

# 2. Pod 状态（新 Pod Pending/ContainerCreating，旧 Pod Terminating 卡住）
kubectl -n fault-lab get pods -n fault-lab

# 3. 事件（关键：PDB 阻止 disruption / 旧 Pod 无法终止）
kubectl -n fault-lab describe deploy web-09

# 4. PDB 状态
kubectl -n fault-lab get pdb web-09-pdb
```

**思考**（死锁的读法）：
- `maxUnavailable: 0` = 更新时旧 Pod 必须等新 Pod Ready 才能停
- PDB `minAvailable: 1` + replicas=1 = 任何 disruption（停旧 Pod）都不允许
- **两者叠加**：新 Pod 起不来（探针/镜像问题）→ 旧 Pod 不能停 → 更新永远卡住
- 生产规范：replicas=1 的服务要么 PDB minAvailable=1 + maxUnavailable≥1，要么干脆不设 PDB

## 修复

```bash
kubectl -n fault-lab delete deploy web-09
kubectl -n fault-lab delete pdb web-09-pdb
```
