# 故障 8：容器启动后无日志

## 故障注入

容器启动成功、进程在跑，但**没有任何日志输出**——排查时容易误判"容器没起来"：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-08
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: nginx:1.25
      # nginx 默认日志走 stdout，但这里用 sleep 静默运行
      command: ["/bin/sh", "-c", "sleep 600"]
```

## 你的任务

排查"为什么没日志"。请执行：

```bash
# 1. Pod 状态（Running + Ready——容器其实活着！）
kubectl -n fault-lab get pod fault-08

# 2. 容器日志（空的）
kubectl -n fault-lab logs fault-08

# 3. 进程在不在（关键：exec 进去看——容器活着）
#    nginx:1.25 镜像无 ps 命令，用 /proc 直接验证：
kubectl -n fault-lab exec fault-08 -- sh -c 'for p in /proc/[0-9]*/cmdline; do tr "\0" " " < $p; echo; done'

# 4. 对照：同镜像正常启动（nginx 默认 entrypoint）会有 access log
```

**思考**：
- "无日志"和"容器死了"怎么区分？
- 静默命令（sleep）vs 有输出的命令——日志为空本身是线索还是噪音？
- exec 能进 = 容器活着；logs 空 = 只是没输出——两个证据要一起看

## 修复

```bash
kubectl -n fault-lab delete pod fault-08
```
