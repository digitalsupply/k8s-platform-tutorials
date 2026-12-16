# 故障 W3-7：RBAC 权限不足导致 Pod 起不来

## 故障注入

Pod 用专属 ServiceAccount（**零权限**），应用启动时通过 K8s API 读自己的 Secret（而不是挂载）——SA 没有 get secrets 权限 → Forbidden → 应用启动失败退出：

```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: app-sa
  namespace: fault-lab
---
apiVersion: v1
kind: Secret
metadata:
  name: app-secret
  namespace: fault-lab
type: Opaque
stringData:
  token: "real-secret-value"
---
apiVersion: v1
kind: Pod
metadata:
  name: app-07
  namespace: fault-lab
spec:
  serviceAccountName: app-sa        # 专属 SA——零 RBAC 权限
  containers:
    - name: app
      image: bitnami/kubectl:latest
      # 应用启动时通过 API 读自己的 Secret（真实应用的常见 bootstrap 模式）
      command: ["/bin/sh", "-c",
        "kubectl get secret app-secret -o jsonpath='{.data.token}' && echo READY || exit 1"]
```

## 你的任务

排查应用为什么起不来。请执行：

```bash
# 1. Pod 状态（Forbidden → CrashLoopBackOff）
kubectl -n fault-lab get pod app-07

# 2. 日志（关键：Forbidden——RBAC 拒绝的直接证据）
kubectl -n fault-lab logs app-07 --tail=3

# 3. describe（Last State: Error / Exit Code 1）
kubectl -n fault-lab describe pod app-07 | grep -A6 'Last State'

# 4. 关键诊断：这个 SA 有什么权限？（关键：零权限实锤）
kubectl -n fault-lab auth can-i get secrets --as=system:serviceaccount:fault-lab:app-sa

# 5. 对照：SA 的 RoleBinding（应为空）
kubectl -n fault-lab get rolebinding,clusterrolebinding -o wide | grep app-sa
```

**思考**：
- 应用"读自己的 Secret"为什么走 API 而不是挂载？（挂载是 kubelet 的活——用节点凭据；API 读取是应用自己的活——用 SA token，受 RBAC 约束）
- RBAC 的判定链：SA → RoleBinding → Role（verbs: get, secrets）
- 修复路径：给 SA 授权（最小权限：只 get 本 ns 的 secrets）vs 改挂载方式

## 5. 修复实测实录（2026-12-16，两个坑）

**坑 1：RoleBinding 建出来但 subjects 为空**

```text
跨行输入 create rolebinding --role=... --
  serviceaccount=fault-lab:app-sa
→ "--" 是 kubectl 参数分隔符，serviceaccount 参数被吞
→ RoleBinding 有 roleRef 但 subjects 空 = 谁都没授权
kubectl get rolebinding app-sa-binding -o jsonpath='{.subjects}'   # 空 = 实锤
```

**坑 2：修复生效但 Pod 仍报 Forbidden**

```text
RoleBinding 补上 subjects → auth can-i = yes（RBAC 已放行）
  → 但 app-07 仍 Forbidden？？—— CrashLoopBackOff 的退避延迟
  → 你查的日志是"修复前启动的旧容器"（重启间隔指数拉长）
  → 新建 rbac-test Pod（同 SA）实测：读到 Secret ✓ READY
  → 重建 app-07：日志 READY ✓ 自愈闭环
```

**教训**：修复 RBAC 后**别只看旧 Pod 的日志**——CrashLoopBackOff 的容器是修复前启动的，要么等下一次重启，要么重建验证。

## 修复

```bash
# 方案 A（实测有效）：给 SA 最小授权
kubectl -n fault-lab create role secret-reader --verb=get --resource=secrets
kubectl -n fault-lab create rolebinding app-sa-binding \
  --role=secret-reader --serviceaccount=fault-lab:app-sa
# 注意：subjects 为空时用 patch 补
kubectl -n fault-lab patch rolebinding app-sa-binding -p \
  '{"subjects":[{"kind":"ServiceAccount","name":"app-sa","namespace":"fault-lab"}]}'
```
