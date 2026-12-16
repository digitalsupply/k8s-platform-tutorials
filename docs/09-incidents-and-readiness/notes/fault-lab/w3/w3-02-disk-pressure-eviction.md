# 故障 W3-2：磁盘压力驱逐 Pod

## 故障注入（实测方法论）

SSH 到 worker02（10.0.0.123）用 fallocate 占满磁盘到压力阈值（nodefs.available < 10% 触发 kubelet 驱逐）：

```bash
ssh root@10.0.0.123 'fallocate -l 20500M /tmp/diskfill.bin'
# 94% 已用（3.7GB free < 10% 阈值）
```

## 你的任务

排查节点为什么进入磁盘压力、Pod 为什么被驱逐。请执行：

```bash
# 1. 节点 condition（DiskPressure: True——本故障的标志性状态）
kubectl describe node worker02 | grep -A2 'DiskPressure'

# 2. 驱逐事件（关键：EvictionThresholdMet）
kubectl get events -A --sort-by=.lastTimestamp | grep -iE 'evict|pressure'

# 3. 驱逐候选分析：worker02 上哪些 Pod 最可能被驱逐（QoS 排序）
#    kubelet 驱逐顺序：BestEffort（无 request）→ Burstable → Guaranteed；同级按优先级
kubectl get pods -A --field-selector spec.nodeName=worker02 \
  -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name,QOS:.status.qosClass
```

**思考**：
- kubelet 驱逐的触发条件？（nodefs.available < 10% 默认阈值）
- 驱逐顺序的 QoS 逻辑？（BestEffort 先死——磁盘压力下"没 request 的 Pod 先被牺牲"）
- 为什么有的节点压力了却没驱逐 Pod？（候选全是系统关键 Pod——驱逐会卡住，节点持续压力）

## 修复（清理填充文件，节点自动恢复）

```bash
ssh root@10.0.0.123 'rm -f /tmp/diskfill.bin'
# DiskPressure 自动恢复（NodeHasNoDiskPressure 事件）
```
