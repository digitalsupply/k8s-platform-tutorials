# 03 · NetworkPolicy 对比与 MetalLB L2 平替分析

> **主题**：Calico+Cilium 全量替换后的功能/性能/策略差异、MetalLB Speaker → Cilium L2 平替评估
> **实测**：2026-11-09 历史实测（B 级）；性能结论为实测指标+公开基准（非集群压测，原篇自证）
> **原篇索引**：见 §4

---

## 1. 概念：从 iptables 模型到 eBPF/identity 模型

全量替换后不是"简单 CNI 替换"，而是**网络模型切换**：

| 维度 | 旧（Calico iptables + kube-proxy） | 新（Cilium eBPF） |
|---|---|---|
| Service LB | kube-proxy iptables 链遍历 | BPF Map 查表，内核态 |
| 策略匹配 | IP/标签 → iptables 规则 | identity（标签计算的安全身份）→ BPF |
| 可观测 | 需额外组件 | Hubble 内置（L7 需 l7Proxy） |
| L7/FQDN | 无 | 支持（CiliumNetworkPolicy） |

## 2. 本集群实测结论（2026-11-09 对比分析）

| 维度 | 结论 |
|---|---|
| 功能 | Cilium 是超集（Service/NP/可观测/L7/FQDN）；Calico 的 BGP/Tiers/HostEndpoint 需显式替代或弃用 |
| 资源 | 组件总内存/CPU **低于** Calico+kube-proxy；dense 节点（worker01）Cilium agent CPU 略高 |
| 性能 | 当前规模下差异是"新建连接延迟/每包 CPU"而非吞吐；无 iptables 遍历 |
| 内核限制 | 5.15 不支持 netkit（6.8+）/Big TCP（5.19/6.3+）——**本集群内核 6.8 已解锁** |
| NetworkPolicy | 能力更强但语义更严格——**kubelet 探针被默认拒绝是实测踩到的坑**（见 §3） |

## 3. 迁移期策略运维要点

**策略迁移映射**：
- Calico GlobalNetworkPolicy/Tiers → CiliumClusterwideNetworkPolicy（语义逐条核对）
- 探针放行：kubelet 探针（来自节点 IP）被默认拒绝——需 `CiliumClusterwideNetworkPolicy` 放行 health 路径，否则 Pod 探针失败重启循环
- 默认拒绝 rollout：先 audit 模式（`policyAuditMode`）观察再 enforce

**验证命令**：

```bash
kubectl get cnp,ccnp -A                       # Cilium 策略清单
cilium endpoint list | grep -i policy         # 每端点策略状态
kubectl -n kube-system exec ds/cilium -- hubble observe --protocol icmp --last 20
```

## 4. MetalLB Speaker → Cilium L2 平替评估

**结论：有平替，但不是"马上换"**。

| 维度 | 结论 |
|---|---|
| 功能平替 | ✅ Cilium `LB IPAM` + `L2 Announcements` 覆盖 MetalLB L2 模式（IP 分配/ARP 宣告/VIP 漂移） |
| 生产成熟度 | ⚠️ Cilium L2 Announcements 仍 **Beta**；MetalLB L2 更成熟 |
| 代价 | VIP 切换窗口、默认 10–20s failover、`externalTrafficPolicy: Local` 不兼容 |
| 特殊约束 | 需保留 eth1 VIP 时把 eth1 加入 Cilium devices |

**本集群**：MetalLB v0.13.12 L2 仍在用（speaker 由迁移收尾处理）——平替评估存档，按成熟度择期。

## 5. 推荐规范

- **策略用 Cilium CRD + K8s NP 双层**：L3/L4 用 K8s NP（可移植），L7/FQDN 用 Cilium NP
- **探针/健康检查放行**是迁移后第一件事——否则全集群探针失败
- **L2 平替等 GA**：Beta 特性上生产前评估 failover 窗口与 Local 模式约束
- **策略变更走 GitOps**：NP/CCNP 进 Git 仓库，audit 模式先行

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [calico-vs-cilium-function-performance-policy-analysis-20261109.md](../notes/calico-vs-cilium-function-performance-policy-analysis-20261109.md) | 功能/性能/策略全量对比（900+ 行）+ SRE runbook |
| [metallb_speaker_analysis.md](../notes/metallb_speaker_analysis.md) | MetalLB Speaker 分析 |
| [metallb-speaker-vs-cilium-l2-analysis-20261109.md](../notes/metallb-speaker-vs-cilium-l2-analysis-20261109.md) | L2 平替可行性/收益/代价 |
| [metallb-speaker-to-cilium-l2-replacement-report-20261109.md](../notes/metallb-speaker-to-cilium-l2-replacement-report-20261109.md) | 平替执行报告 |
