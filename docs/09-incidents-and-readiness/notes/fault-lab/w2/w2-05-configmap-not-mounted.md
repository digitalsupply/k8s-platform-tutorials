# 故障 W2-5：ConfigMap 未挂载（应用读不到配置）

## 故障注入

应用代码依赖 ConfigMap 的配置文件（挂载路径），但 Pod **没挂 ConfigMap**——应用启动时报错退出（找不到配置）：

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
  namespace: fault-lab
data:
  app.conf: |
    server {
      listen 80;
      location / {
        return 200 "config loaded";
      }
    }
---
apiVersion: v1
kind: Pod
metadata:
  name: app-05
  namespace: fault-lab
spec:
  containers:
    - name: app
      image: nginx:1.25
      command: ["/bin/sh", "-c", "cat /etc/app/app.conf || exit 1"]   # 配置文件不在 → 退出
```

## 你的任务

排查应用为什么起不来。请执行：

```bash
# 1. Pod 状态（Exit 1——配置找不到）
kubectl -n fault-lab get pod app-05

# 2. describe 的 Last State（Terminated/Exit 1）
kubectl -n fault-lab describe pod app-05 | grep -A6 'Last State'

# 3. 关键：volumeMounts 里没有 app-config
kubectl -n fault-lab get pod app-05 -o jsonpath='{.spec.containers[0].volumeMounts}{"\n"}'

# 4. 对照：ConfigMap 存在（是"没挂载"不是"ConfigMap 不存在"）
kubectl -n fault-lab get configmap app-config
```

**思考**（与 W2-3 的"东西不存在"的区别）：
- ConfigMap 存在，但 Pod 没挂——故障在**挂载声明**不在资源存在性
- 应用报错"找不到文件"时，第一反应：文件路径对不对 → 挂载了没有 → ConfigMap 里有没有

## 修复

```bash
kubectl -n fault-lab delete pod app-05
```
