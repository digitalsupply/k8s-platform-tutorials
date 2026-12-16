# 故障 W3-4：调度到错误节点（affinity 写错——软约束静默失效）

## 故障注入

Pod 用 **preferred（软）亲和性**声明"最好落在 zone=test-z"——但集群没有这个 zone。软约束不匹配时**不报错，静默落到任意节点**：

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: app-04
  namespace: fault-lab
spec:
  affinity:
    nodeAffinity:
      preferredDuringSchedulingIgnoredDuringExecution:
        - weight: 100
          preference:
            matchExpressions:
              - key: zone
                operator: In
                values: [test-z]      # 集群没有这个 zone——软约束静默失效
  containers:
    - name: nginx
      image: nginx:1.25
```

## 你的任务

排查"Pod 落到了我不想要的节点"。请执行：

```bash
# 1. Pod 落在哪（关键：无报错，落到了任意节点——本故障的隐蔽性）
kubectl -n fault-lab get pod app-04 -o wide

# 2. 对照：preferred 亲和性的声明（软约束——不匹配不报错）
kubectl -n fault-lab get pod app-04 -o jsonpath='{.spec.affinity.nodeAffinity}{"\n"}'

# 3. 节点实际 zone（对照：集群只有 test-a/test-b，没有 test-z）
kubectl get nodes --show-labels | grep zone
```

**思考**（软约束 vs 硬约束的本质区别）：
- **required（硬）**：不匹配 → Pending（故障显形）
- **preferred（软）**：不匹配 → **静默落任意节点**（故障隐形！）
- 生产事故模式：应用"最好靠近数据节点"写成了 preferred，数据亲和性失效但无告警——性能劣化静默发生
- 排查口诀："Pod 在跑但性能/位置不对" → 查 affinity 是 required 还是 preferred

## 修复

```bash
kubectl -n fault-lab delete pod app-04
```
