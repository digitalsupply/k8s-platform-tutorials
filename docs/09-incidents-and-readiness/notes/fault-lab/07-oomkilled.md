# 故障 7：OOMKilled

## 故障注入

容器内存 limit 设极小（16Mi），启动即分配远超 limit 内存被 cgroup OOM killer 杀：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-07
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: python:3.12-alpine
      command: ["/bin/sh", "-c", "python3 -c 'a = bytearray(64 * 1024 * 1024); import time; time.sleep(600)'"]
      resources:
        limits:
          memory: 16Mi      # 分配 64Mi > limit 16Mi → OOMKilled
```

（实测注记：nginx:1.25 在 16Mi limit 下能跑——nginx 主进程才 4Mi，OOM 不会触发。所以故障注入用"启动即分配大内存"的负载——这是 OOMKilled 故障的可复现构造法。）

## 你的任务

排查容器为什么被杀。请执行：

```bash
# 1. Pod 状态（OOMKilled + RESTARTS 增长）
kubectl -n fault-lab get pod fault-07

# 2. Pod 事件（关键：OOMKilling / The container was terminated）
kubectl -n fault-lab describe pod fault-07

# 3. 上一次崩溃日志（关键：Last State 的 Exit Code = 137）
kubectl -n fault-lab describe pod fault-07 | grep -A6 'Last State'

# 4. 对照：limit 是多少（16Mi）
kubectl -n fault-lab describe pod fault-07 | grep -A3 'Limits'
```

**思考**：
- OOMKilled 与 CrashLoopBackOff（故障 6）的区别？exit code 137 意味着什么（137 = 128+9 = SIGKILL）？
- cgroup OOM killer 杀的是"超 limit 的进程"——为什么 nginx 16Mi 就超？

## 修复

```bash
kubectl -n fault-lab delete pod fault-07
```
