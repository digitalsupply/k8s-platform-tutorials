# 演练 W5-1：停 2 个 Master——quorum 丢失、VIP 漂移观察（2026-12-16 实录）

> 集群：3 master（m01/master01/master02），kube-vip VIP `10.0.0.168:6443`（演练前持有者 master02）
> 风险控制：只停 kubelet/etcd，不碰 worker；m01（存活 master）全程在线；演练后全恢复

---

## 1. 演练设计（风险控制）

```text
目标：验证 quorum 丢失的表现 + VIP 漂移行为
手段：停 master01 + master02 的 kubelet（第一轮）→ 停其 etcd 容器（第二轮，真丢 quorum）
存活：m01（etcd+apiserver+kube-vip 在线）
风险：第一轮只停 kubelet（静态 Pod 孤儿运行，集群不受影响——先验证这个认知）
      第二轮停 etcd（真 quorum 丢失，apiserver 读 etcd 超时——只读通道断，写必断）
```

## 2. 第一轮：停 kubelet（验证"停 kubelet ≠ 停集群"）

```bash
ssh root@10.0.0.121 'systemctl stop kubelet'   # master01
ssh root@10.0.0.120 'systemctl stop kubelet'   # master02
```

**实测结果**：

| 观察 | 结果 | 认知 |
|---|---|---|
| `kubectl get nodes` | ✅ 正常（6 节点） | **静态 Pod（apiserver/etcd）孤儿运行——kubelet 停了容器不退出** |
| `kubectl run`（写） | ✅ 成功（Pod Running） | quorum 没丢（etcd 活着）——**"停 kubelet"不是 HA 演练的有效手段** |
| 节点 condition | NotReady（40s 后） | kubelet 心跳断 → condition Unknown → taint 自动打 |

**第一轮结论**：停 kubelet 只让节点"失联"，集群（apiserver/etcd）照跑——**HA 演练必须停 etcd/apiserver 本身**。

## 3. 第二轮：停 etcd（真 quorum 丢失）

```bash
crictl stop <etcd 容器>    # master01 + master02 各停一个 etcd
# 3 成员 etcd quorum=2：停 2 个 = 1/3 在线 = 无 quorum
```

**实测结果**（关键证据）：

| 观察 | 结果 | 认知 |
|---|---|---|
| `kubectl get nodes` | ❌ **Timeout**（the server was unable to return a response） | apiserver 读 etcd 超时——**quorum 丢失 → 读断** |
| `kubectl run`（写） | ❌ **Timeout**（context deadline exceeded） | **写也断**——apiserver 任何 etcd 操作都要 quorum |
| VIP `10.0.0.168:6443/healthz` | ✅ 可达，但 healthz 输出 `[-]etcd failed` + `healthz check failed` | **VIP 没断**（kube-vip 持有正常）——但 apiserver 自己报告不健康 |
| worker Pod | 不受影响（worker 不依赖 etcd 直读） | quorum 丢失只断控制面数据通道 |

**第二轮结论**：
- **quorum 丢失 = 读+写全断**（apiserver 无 etcd quorum 任何请求超时）——不是"只读"
- **VIP 漂移是否正常**：VIP 全程可达（持有者/漂移都保持服务）——**apiserver VIP 的 HA 语义 = VIP 不丢，apiserver 实例可死**；但 apiserver 活着 ≠ 服务正常（etcd 挂了它也废）
- **真实事故链**：2 master 挂 → quorum 丢 → 平台全断（读+写）→ **3 master 的价值 = 容忍 1 个挂；2 个挂 = 平台事故**

## 4. 恢复

```bash
systemctl start kubelet    # master01 + master02（kubelet 重启重新接管静态 Pod）
# etcd 容器被 kubelet 重新创建（attempt 7）→ quorum 恢复
# 验证：kubectl get nodes 全 Ready + etcd health
```

**实测恢复**：6 节点全 Ready（kubelet 起后 condition 翻转 ~2 分钟）、读通道恢复、演练 Pod 清理。

## 5. 演练总结（写入 SLO/HA 规范）

| 认知 | 内容 |
|---|---|
| 停 kubelet ≠ 停集群 | 静态 Pod 孤儿运行——HA 演练要停 etcd/apiserver 容器 |
| quorum 丢失表现 | 读+写全 Timeout（不是"只读"）——apiserver 无 etcd quorum 就是废的 |
| VIP 行为 | 全程可达（漂移/持有正常）——VIP HA ≠ apiserver 可用（apiserver 依赖 etcd） |
| 3 master 的意义 | 容忍 1 个挂（quorum 2/3）；2 个挂 = 平台事故（P0） |
| 恢复路径 | kubelet start → 静态 Pod 重建 → quorum 回 → 全恢复（~3 分钟） |
