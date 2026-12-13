# 故障 4：ImagePullBackOff（镜像名错误）

## 故障注入

Pod 引用一个不存在的镜像 tag——kubelet 拉取失败：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: fault-04
  namespace: fault-lab
spec:
  containers:
    - name: nginx
      image: nginx:1.99.0    # 不存在的版本
```

## 你的任务

排查镜像拉取为什么失败。请执行：

```bash
# 1. Pod 状态（ImagePullBackOff）
kubectl -n fault-lab get pod fault-04

# 2. Pod 事件（关键：Back-off pulling image 消息）
kubectl -n fault-lab describe pod fault-04

# 3. 对照：确认镜像名/tag 在仓库里是否存在（手动 docker pull 验证）
#    在任意节点或本地：
docker pull nginx:1.99.0
```

## 修复

```bash
kubectl -n fault-lab delete pod fault-04
```
