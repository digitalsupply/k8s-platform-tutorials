# 08 · 控制面高可用演练：quorum 丢失与 VIP 行为（2026-12-16 实录）

> **主题**：双 Master 停机演练——quorum 丢失的真实表现、VIP 漂移验证、恢复路径
> **实测**：2026-12-16（A 级：真实停 kubelet/etcd，m01 全程在线，风险受控）；runbook 见 [notes/fault-lab/w5/](../notes/fault-lab/w5/w5-01-two-masters-down-drill.md)
> **配套**：[etcd 磁盘写满处置手册](../notes/fault-lab/w5/w5-02-etcd-disk-full.md)

---

## 1. 概念：3 Master 的 HA 模型

```text
etcd 3 成员（每 master 一个静态 Pod）——quorum = 2/3
  → 容忍 1 个 master 挂（quorum 2/3 保住）
  → 2 个挂 = quorum 1/3 = 丢失 = 平台事故
apiserver VIP（kube-vip 10.0.0.168:6443）
  → VIP 不丢（持有者/漂移保持可达）
  → 但 apiserver 可用 ≠ 平台可用（apiserver 依赖 etcd quorum）
```

## 2. 原理：两层"停"的区分（演练的核心发现）

| 停什么 | 集群表现 | 原因 |
|---|---|---|
| **kubelet**（第一轮） | 集群照跑（get/run 正常） | 静态 Pod（apiserver/etcd）**孤儿运行**——kubelet 停了容器不退出 |
| **etcd 容器**（第二轮） | 读+写全 Timeout | apiserver 任何 etcd 操作都要 quorum——quorum 丢 = apiserver 废 |

**"停 kubelet"不是 HA 演练的有效手段**——它只让节点失联，不碰集群数据面。

## 3. 演练实录（2026-12-16，风险受控）

**第一轮（停 kubelet ×2）**：

```text
kubectl get nodes      → ✅ 6 节点（静态 Pod 孤儿运行）
kubectl run（写）      → ✅ Pod Running（quorum 没丢）
节点 condition         → NotReady（40s 后，心跳断 + taint 自动打）
结论：停 kubelet ≠ 停集群
```

**第二轮（停 etcd ×2，真 quorum 丢失）**：

```text
kubectl get nodes      → ❌ Timeout（apiserver 读 etcd 超时）
kubectl run（写）      → ❌ Timeout（写也断——不是"只读"）
VIP 10.0.0.168:6443    → ✅ 可达（healthz 输出 [-]etcd failed + healthz check failed）
                       → VIP 没断（kube-vip 持有正常），但 apiserver 自己报告不健康
worker Pod            → 不受影响（不直依赖 etcd）
```

**关键结论**：
1. **quorum 丢失 = 读+写全断**（不是"只读"——apiserver 无 etcd quorum 任何请求超时）
2. **VIP 漂移正常**（全程可达）——但 VIP 可达 ≠ 平台可用（apiserver 依赖 etcd）
3. **3 master 的价值 = 容忍 1 挂；2 挂 = 平台 P0 事故**

**恢复**：`systemctl start kubelet`（×2）→ kubelet 重新接管静态 Pod（etcd 重建 attempt 7）→ quorum 回 → 6 节点 Ready（~3 分钟）。

## 4. 排查要点（控制面"只读"表象的区分）

```text
平台"只读/全断"表象 → 区分三因：
├─ quorum 丢失（停 etcd）      → get/run 全 Timeout；etcd endpoint status 失败
├─ etcd 磁盘满（etcd 活着）   → 写断读缓；etcd metrics 有 quota/disk 证据
└─ apiserver 证书过期（W4）   → get 正常 + exec 断（通道分断）
```

## 5. 推荐规范

- **HA 演练停 etcd/apiserver 容器**（不停 kubelet——那是"失联"不是"故障"）
- **演练存活 master ≥1**（quorum 侧在线，演练可恢复）
- **恢复路径演练**：kubelet start → 静态 Pod 重建 → quorum 回（~3 分钟）
- **etcd 磁盘满预案**（w5-02）：quota-backend-bytes + auto-compaction + 80% 告警——etcd 是最不能满的文件系统
- **平台 SLO 零容忍项**：etcd has_leader=0 直接 P0（不占预算模型，见 17 章 guides/03）

## 6. 原篇索引

| 原篇（notes/fault-lab/w5/） | 整合内容 |
|---|---|
| [w5-01-two-masters-down-drill.md](../notes/fault-lab/w5/w5-01-two-masters-down-drill.md) | 双 Master 停机演练五段实录（设计/第一轮/第二轮/恢复/总结） |
| [w5-02-etcd-disk-full.md](../notes/fault-lab/w5/w5-02-etcd-disk-full.md) | etcd 磁盘写满处置手册（预案） |
| 配套脚本（assets/fault-lab/） | [w5-drill.sh](../assets/fault-lab/w5-drill.sh)（演练：kubelet/etcd/recover 三相）、[w5-etcd-disk-check.sh](../assets/fault-lab/w5-etcd-disk-check.sh)（etcd 磁盘只读诊断） |
