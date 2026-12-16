# 故障 W3-3：污点与容忍不匹配

## 故障注入

worker01 打上专用污点（dedicated=high-mem:NoSchedule），Pod 没有对应容忍——调度被挡：

```bash
kubectl taint nodes worker01 dedicated=high-mem:NoSchedule
```

## 你的任务

排查 Pod 为什么 Pending。请执行：

```bash
# 1. 节点 taint（关键：dedicated=high-mem:NoSchedule）
kubectl describe node worker01 | grep -A3 Taints

# 2. Pod 事件（关键：untolerated taint(s)）
#    注意：污点只挡"定向该节点"的 Pod——普通调度会落到别的节点
kubectl -n fault-lab run test-pod --image=nginx:1.25 \
  --overrides='{"spec":{"nodeSelector":{"kubernetes.io/hostname":"worker01"}}}'
kubectl -n fault-lab describe pod test-pod | grep -A4 'Events'
# 期望：FailedScheduling——4 untolerated taint(s)（worker01 专用污点 + 3 cp 的 control-plane 污点）

# 3. Pod 的 tolerations（对照：有没有 dedicated 容忍）
kubectl -n fault-lab get pod test-pod -o jsonpath='{.spec.tolerations}{"\n"}'

# 4. 修复实验：加容忍后调度成功
kubectl -n fault-lab delete pod test-pod
kubectl -n fault-lab run test-pod2 --image=nginx:1.25 \
  --overrides='{"spec":{"tolerations":[{"key":"dedicated","operator":"Equal","value":"high-mem","effect":"NoSchedule"}]}}'
kubectl -n fault-lab get pod test-pod2
```

**思考**：
- taint 与 toleration 的匹配规则？（key+effect 必须匹配，value 用 Equal 时还要值相等）
- NoSchedule vs NoExecute 的区别？（NoSchedule 挡新调度；NoExecute 驱逐存量——W3-1 的 unreachable taint 就是 NoExecute）
- W3-1 的 taint（node controller 自动打）和本故障（人工打）的机制统一：都是"节点声明我不接什么流量"

## 4. 实测对照（2026-12-14 完整证据链）

**对照 1：定向 worker01，无容忍 → 被挡**

```text
事件：FailedScheduling
消息：0/6 nodes are available: 2 node(s) didn't match Pod's node affinity/selector,
      4 node(s) had untolerated taint(s)
Pod 状态：Pending
```

**对照 2：定向 worker01 + 容忍 → 放行**

```yaml
tolerations:
  - key: dedicated
    operator: Equal
    value: high-mem
    effect: NoSchedule
```

```text
事件：Scheduled → Successfully assigned fault-lab/test-pod2 to worker01
Pod 状态：ContainerCreating（调度成功，正在拉起）
```

**对照 3：普通调度（不定向）→ 落到别的节点**

```text
事件：Scheduled → assigned to worker02（污点只挡定向该节点的 Pod）
```

**taint/toleration 匹配规则**（对照 1 vs 2 的差异）：

| 字段 | 匹配要求 |
|---|---|
| key | 必须相等（dedicated = dedicated） |
| effect | 必须相等（NoSchedule = NoSchedule） |
| operator: Equal | value 也必须相等（high-mem = high-mem） |
| operator: Exists | 不管 value（只要 key+effect 对） |

**NoSchedule vs NoExecute**：NoSchedule 挡新调度（对照 1/2）；NoExecute 驱逐存量 Pod（W3-1 的 unreachable taint 是 NoExecute——存量 Pod tolerationSeconds:300 后被逐）。

## 修复

```bash
kubectl -n fault-lab delete pod test-pod test-pod2 2>/dev/null
kubectl taint nodes worker01 dedicated=high-mem:NoSchedule-   # 去污点（- 结尾）
```
