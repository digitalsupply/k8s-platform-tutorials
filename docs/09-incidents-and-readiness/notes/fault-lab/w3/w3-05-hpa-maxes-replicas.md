# 故障 W3-5：Deployment 副本数被 HPA 顶满（手工扩缩被还原）

## 故障注入

Deployment 配 HPA（min=2, max=3）——**HPA 接管了 replicas 字段**，手工 `kubectl scale` 的改动会被 HPA 的 reconcile 循环还原：

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web-05
  namespace: fault-lab
spec:
  replicas: 2
  selector:
    matchLabels:
      app: web-05
  template:
    metadata:
      labels:
        app: web-05
    spec:
      containers:
        - name: nginx
          image: nginx:1.25
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: web-05-hpa
  namespace: fault-lab
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: web-05
  minReplicas: 2
  maxReplicas: 3        # 顶满上限—— replicas 被 HPA 锁在 [2,3]
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 50
```

## 你的任务

排查"为什么 scale 不生效"。请执行：

```bash
# 1. Deployment replicas（HPA 接管后，手工改动被还原）
kubectl -n fault-lab get deploy web-05

# 2. 关键实验：手工扩容到 5——观察被还原
kubectl -n fault-lab scale deploy web-05 --replicas=5
sleep 10
kubectl -n fault-lab get deploy web-05     # replicas 又回到 2/3？

# 3. HPA 状态（关键：ScalingActive / LastScaleTime）
kubectl -n fault-lab get hpa web-05-hpa -o wide

# 4. HPA 事件（还原动作的来源）
kubectl -n fault-lab describe hpa web-05-hpa | grep -A6 'Events'
```

**思考**：
- HPA 与 Deployment 的 replicas 归属？（HPA 的 scaleTargetRef 指向 Deployment——HPA 是 replicas 的"所有者"，手工改 spec.replicas 会被 reconcile 还原）
- 为什么"顶满"？（maxReplicas=3 是硬上限——负载再高也不超过 3）
- 生产规范：要临时扩容先 scale HPA 的 maxReplicas（或暂停 HPA：kubectl autoscale pause），不是 scale Deployment

## 4. 实测证据（2026-12-16 完整链）

```text
手工 scale 到 5 → 12 秒后 Deployment 4/5（扩容生效）
  → 25 秒后 HPA reconcile：SuccessfulRescale New size: 3
     reason: Current number of replicas above Spec.MaxReplicas   ← HPA 发现 5 > maxReplicas 3，还原！
  → 终态：3/3（replicas 被 HPA 锁回 [2,3] 区间）
```

**附带实测发现**（真实坑）：

```text
Warning FailedGetResourceMetric: missing request for cpu in container nginx
  → nginx 容器没配 CPU request → HPA 算不出利用率 → 指标链路断
  → HPA 需要容器有 resources.requests.cpu 才能工作（本实验 nginx 没配，
    所以 HPA 靠"副本数 vs maxReplicas"的兜底逻辑还原，而非指标计算）
```

## 修复

```bash
kubectl -n fault-lab delete hpa web-05-hpa
kubectl -n fault-lab delete deploy web-05
```
