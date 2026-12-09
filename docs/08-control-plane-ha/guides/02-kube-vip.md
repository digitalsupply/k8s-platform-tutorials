# 02 · kube-vip：VIP 架构、租约误报与重启根因

> **主题**：kube-vip leader election、租约"不续约"100% 误报分析、重启 50+ 次根因、Plan A 全流程
> **实测**：2026-10~11 历史实测（B 级）
> **原篇索引**：见 §5

---

## 1. 概念：kube-vip 与 leader election

```text
3 控制面节点各跑 kube-vip（arp 模式）
  → leader election（kube-vip 自己的 lease，落在 K8s lease 对象）
  → leader 持有 VIP（ARP 广播）+ 对外 6443
  → follower 待命，leader 挂了 → 抢租 → ARP 漂移
```

**关键认知**：kube-vip 的 VIP 漂移靠 **ARP 广播**——租约丢失后 VIP **依然留在网卡上**（仅停止广播），`10.0.0.168` 短期仍可达——**"租约丢了"≠"VIP 立刻断"**（排障时别被这个时间差误导）。

## 2. "leader 不续约"100% 误报分析（kubevip-leader-notrenewing）

**现象**：告警规则报 kube-vip leader 不续约。

**根因**：告警阈值**恰好等于指标固有陈旧度下限**——规则自 Prometheus 重建后**从未返回过正常状态**（结构性误报）。

**分析方法论教训**（原篇精髓）：

```text
判断"抖动/周期性"问题：
  ❌ step=30 对 10s 周期 renew —— 整数倍采样对齐，得出"最大只有 11s 完全正常"的错误结论
  ✅ 非整除 step 或对原始值直接差分
```

**告警治理**：阈值低于指标固有噪声下限的规则 = 结构性误报——**先修规则再查系统**。

## 3. 重启 50+ 次根因（kube-vip-restart-rootcause-and-fix）

**根因链**：人工/脚本维护窗口（重启 containerd、连续重启 kubelet、跑 dnf）→ apiserver 探针失败 + **6443 端口冲突** → 本节点 API 中断数小时 → kube-vip 27 次重启是窗口内连锁反应。

**教训**：维护窗口与 kube-vip 的交互——**节点维护先摘 VIP 流量**（cordon + 迁 API 访问），别让 kube-vip 在窗口里反复抢租。

## 4. Plan A 全流程（kube-vip-planA 系列）

analysis → planA-execution（2026-10-12）→ complete-inventory（10-13）：VIP 方案 A 的完整落地与清单核对。

## 5. 日常运维实践

```bash
# leader 状态
kubectl get lease -n kube-system kube-vip-data
# renewTime 推进（10s 一次 = 正常）
kubectl get lease kube-vip-data -o jsonpath='{.spec.renewTime}'
# VIP 可达性（租约丢失 ≠ 立刻断）
curl -sk https://10.0.0.168:6443/healthz
```

## 6. 推荐规范

- **维护窗口纪律**：节点维护先 cordon + 确认 API 访问路径
- **告警阈值 > 指标固有噪声**：周期性指标别用整除 step 采样
- **VIP 漂移演练**：停 leader → 验证 ARP 漂移 + kubelet 重连
- **6443 冲突排查**：节点上 6443 被占（维护窗口残留进程）→ kube-vip 起不来

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [kube-vip-apiserver-analysis.md](../notes/kube-vip-apiserver-analysis.md) | VIP 架构与 HA 分析 |
| [kubevip-leader-notrenewing-falsepositive-analysis-and-fix-20261006.md](../notes/kubevip-leader-notrenewing-falsepositive-analysis-and-fix-20261006.md) | 误报分析 + step 采样方法论 |
| [kube-vip-restart-rootcause-and-fix.md](../notes/kube-vip-restart-rootcause-and-fix.md) | 重启 50+ 根因 |
| [kube-vip-planA-execution-report-20261012.md](../notes/kube-vip-planA-execution-report-20261012.md) / [complete-inventory](../notes/kube-vip-planA-complete-inventory-20261013.md) | Plan A 全流程 |
