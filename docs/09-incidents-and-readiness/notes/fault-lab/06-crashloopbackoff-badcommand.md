# 故障 6：CrashLoopBackOff（启动命令错误）

## 故障注入

容器启动命令立即失败（退出码非 0）——nginx 镜像被命令强行退出：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-06
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: nginx:1.25
      command: ["/bin/sh", "-c", "exit 1"]   # 启动即失败
```

## 你的任务

排查容器为什么反复重启。请执行：

```bash
# 1. Pod 状态（CrashLoopBackOff + RESTARTS 持续增长）
kubectl -n fault-lab get pod fault-06

# 2. Pod 事件（关键：Started/Back-off restarting failed container）
kubectl -n fault-lab describe pod fault-06

# 3. 容器日志（启动命令的输出/报错）
kubectl -n fault-lab logs fault-06

# 4. 上一次崩溃的日志（关键：崩溃前的最后输出）
kubectl -n fault-lab logs fault-06 --previous
```

**思考**：CrashLoopBackOff 和 ImagePullBackOff 的区别？启动命令错和镜像拉的失败，分别停在哪一层？

## 修复

```bash
kubectl -n fault-lab delete pod fault-06
```
