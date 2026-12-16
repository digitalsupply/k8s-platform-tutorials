# 故障 W3-6：ConfigMap 热更新未生效（进程未 reload）

## 故障注入

应用把 ConfigMap 挂载为文件（kubelet 会同步更新文件内容），但**应用进程不监听文件变化**——ConfigMap 更新了，文件新了，进程还在用旧配置：

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
  namespace: fault-lab
data:
  message: "v1"
---
apiVersion: v1
kind: Pod
metadata:
  name: app-06
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: nginx:1.25
      command: ["/bin/sh", "-c", "MSG=$(cat /etc/app/message); while true; do echo $(date) $MSG; sleep 5; done"]
      volumeMounts:
        - name: config
          mountPath: /etc/app
  volumes:
    - name: config
      configMap:
        name: app-config
```

## 你的任务

验证"ConfigMap 更新后应用是否感知"。请执行：

```bash
# 1. Pod 启动，输出 v1
kubectl -n fault-lab logs app-06 --tail=3

# 2. 更新 ConfigMap（kubelet 会同步更新挂载文件）
kubectl -n fault-lab patch configmap app-config -p \
  '{"data":{"message":"v2"}}'

# 3. 等 30 秒再看日志（关键：还是 v1？）
sleep 30
kubectl -n fault-lab logs app-06 --tail=3

# 4. 对照：文件本身已更新（kubelet 同步成功）
kubectl -n fault-lab exec app-06 -- cat /etc/app/message
```

**实测注记**（2026-12-16）：

```text
patch ConfigMap → v2
  → 等 25s：文件仍 v1（kubelet 同步周期，默认 60s 内首次同步）
  → 等 45s（共 70s）：文件已 v2 ✓（kubelet 同步成功）
  → 日志仍 v1 ✗（进程启动时读一次存内存，不再读文件）
```

**两个时间差的教学点**：
1. kubelet 的 ConfigMap 同步**不是即时的**（periodical sync，~60s）——"更新了但文件没变"是常见误判
2. 文件同步了但进程不感知——**K8s 只保证文件同步，不保证进程 reload**

**思考**：
- 文件更新了（步骤 4 验证）但输出还是 v1（步骤 3）——**进程读的是启动时读入内存的值，不是"文件内容"**
- "启动时读一次存内存"是真实应用的常态（配置在 boot 加载）——所以 ConfigMap 热更新对多数应用**天然不生效**
- 生产里：应用必须自己监听文件变化（inotify/SIGHUP reload）或用 sidecar 重启——**K8s 只保证文件同步，不保证进程 reload**

## 5. 重启验证实录（2026-12-16，机制闭环）

```text
patch CM → v2 → 等 70s → exec cat 文件 = v2（kubelet 同步成功）
  → 删 Pod + Pod-only manifest 重建（不动 ConfigMap）
  → 新进程日志 = v2 ✓（启动时 cat 读到 v2 文件）
```

**踩坑记录**（验证过程中的真实坑）：

```text
第一次验证失败：kubectl apply 全量 YAML（CM+Pod）→ ConfigMap 被重置回 v1
  → 新进程读到 v1 → 实验"无效"
教训：apply 含 ConfigMap 的 manifest 会覆盖手工 patch
  → 验证重启用 Pod-only manifest（w3-06-pod-only.yaml）
```

**机制全景**：

```text
CM v2 → kubelet 同步 → 文件 v2（~60s）
旧进程：启动时读 v1 存内存 → 永远 v1（未 reload）
新进程（重启后）：启动时 cat 文件（已是 v2）→ 输出 v2 ✓
结论：进程不监听文件变化时，配置生效的唯一途径是重启进程
```

## 修复

```bash
kubectl -n fault-lab delete pod app-06
```
