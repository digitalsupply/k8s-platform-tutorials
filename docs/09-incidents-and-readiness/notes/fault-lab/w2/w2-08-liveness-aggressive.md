# 故障 W2-8：liveness 探针过激导致反复重启

## 故障注入

应用启动慢（模拟 30 秒初始化），但 **liveness 探针 initialDelaySeconds 太短**（5 秒）——应用还没初始化完，探针就判定"死了"杀容器 → 重启 → 又没初始化完 → 又杀 → **重启死循环**：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: app-08
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: nginx:1.25
      command: ["/bin/sh", "-c", "sleep 30 && nginx -g 'daemon off;'"]   # 模拟 30s 慢启动
      livenessProbe:
        httpGet:
          path: /
          port: 80
        initialDelaySeconds: 5     # 过激：应用 30s 才就绪，5s 就探
        periodSeconds: 5
        failureThreshold: 3
```

## 你的任务

排查 Pod 为什么反复重启。请执行：

```bash
# 1. Pod 状态（Restarts 持续增长 + Running/CrashLoop 交替）
kubectl -n fault-lab get pod app-08

# 2. 探针事件（关键：Liveness probe failed —— 注意与 readiness 的区别）
kubectl -n fault-lab describe pod app-08 | grep -A4 'Liveness probe'

# 3. 命令本身：sleep 30 —— 应用 30 秒后才开始服务
kubectl -n fault-lab get pod app-08 -o jsonpath='{.spec.containers[0].command}{"\n"}'
```

**思考**（W2-7 vs W2-8 的本质区别）：
- readiness 失败：Pod 活着，**流量被摘**（不重启）
- liveness 失败：**容器被杀重启**（探针误以为应用死了）
- **liveness 探针误杀慢启动应用**是生产事故高发模式——initialDelaySeconds 要 ≥ 应用最长启动时间，或用 startupProbe（专门保护慢启动）

## 修复

```bash
kubectl -n fault-lab delete pod app-08
```
