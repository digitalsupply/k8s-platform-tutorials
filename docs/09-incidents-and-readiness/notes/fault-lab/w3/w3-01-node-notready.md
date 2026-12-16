# 故障 W3-1：节点 NotReady

## 故障注入（实测方法论：两种制造方式）

**方式 A（瞬时，教学用）**：patch condition——会被 kubelet 心跳纠正（约 2 分钟）：

```bash
kubectl patch node worker03 --subresource=status -p \
  '{"status":{"conditions":[{"type":"Ready","status":"False"}]}}'
```

**方式 B（持久，本实验采用）**：SSH 到节点停 kubelet——condition 是 kubelet 上报的，kubelet 停了才持久 NotReady：

```bash
ssh root@10.0.0.124 'systemctl stop kubelet'
# 等 60-100s（node-monitor-grace-period 40s + condition 翻转）
kubectl get nodes   # worker03 → NotReady
```

## 你的任务

排查节点为什么 NotReady、新 Pod 为什么调度不过去。请执行：

```bash
# 1. 节点状态（NotReady + NodeStatusUnknown）
kubectl get nodes
kubectl describe node worker03 | grep -A2 'Ready '

# 2. 关键实验：正常调度路径到 worker03（nodeSelector）
kubectl -n fault-lab run test-pod --image=nginx:1.25 \
  --overrides='{"spec":{"nodeSelector":{"kubernetes.io/hostname":"worker03"}}}'
kubectl -n fault-lab describe pod test-pod | grep -A5 'Events'
# 期望：FailedScheduling——NotReady 节点被调度器过滤

# 3. 对照：nodeName 强制指定（绕过调度器——kubelet 实际活着时 Pod 能跑）
#    注意：kubelet 真停了时 nodeName 指定的 Pod 也起不来（kubelet 不拉起）
```

**思考**：
- node condition 谁上报？（kubelet——方式 A 的 patch 会被纠正，证实"condition 是 kubelet 的自报状态"）
- NotReady 的节点：**已有 Pod 不受影响**（kubelet 还在服务），**新 Pod 调度被挡**（调度器过滤）
- 与 cordon 的区别：cordon（unschedulable）只是"不接新 Pod"；NotReady 是"健康信号异常"——两者叠加才是完整隔离

## 修复

```bash
ssh root@10.0.0.124 'systemctl start kubelet'   # 恢复 kubelet
kubectl -n fault-lab delete pod test-pod
```
