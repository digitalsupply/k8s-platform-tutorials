# 故障 1：Pod Pending（CPU 不足）

## 故障注入

创建一个 CPU request 远超节点 allocatable 的 Pod：

```bash
kubectl -n fault-lab run fault-01 --image=nginx:1.25 -- \
  --requests.cpu=100 --requests.memory=128Mi
```

Pod 会卡在 Pending——因为没有节点有足够 CPU。

## 你的任务

排查这个 Pod 为什么 Pending。请执行以下命令并记录输出：

```bash
# 1. Pod 状态
kubectl -n fault-lab get pod fault-01 -o wide

# 2. Pod 事件（关键：看 Events 里的 reason）
kubectl -n fault-lab describe pod fault-01

# 3. 节点 allocatable vs 这个 Pod 的 request
kubectl describe nodes | grep -A5 "Allocated resources"
```

## 修复

```bash
kubectl -n fault-lab delete pod fault-01
```
