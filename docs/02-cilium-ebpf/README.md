# 02 · CNI/eBPF：Cilium、Calico 迁移与网络策略

> 本章解决：eBPF/Cilium 原理、Calico→Cilium 迁移决策与执行、NetworkPolicy 语义差异、MetalLB L2 平替评估。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
Cilium/eBPF 原理与观测       guides/01
   └─ Calico→Cilium 迁移全程   guides/02
        └─ NetworkPolicy 对比  guides/03
根目录实战教程（bpf lb/ipcache/四核心概念…） 见下方索引
labs/（分级实验）+ experiment/（原始采集）
Service 流量路径实测          guides/04
```

## guides 教程索引

| guide | 主题 | 覆盖的 notes |
|---|---|---|
| [01-cilium-ebpf-fundamentals.md](guides/01-cilium-ebpf-fundamentals.md) | eBPF/Cilium 架构、Service 数据面、Hubble、排查顺序 | cilium-ebpf-evaluation、cilium-tutorial、hubble-observe、service-datapath、troubleshooting-order、ip-a |
| [02-calico-to-cilium-migration.md](guides/02-calico-to-cilium-migration.md) | 迁移决策框架、Phase 0、全量切换、KPR、收尾 | migration-analysis、readiness、phase0-felix、full-cutover、kubeproxy-replacement、leftover-cleanup |
| [03-network-policy-comparison.md](guides/03-network-policy-comparison.md) | 功能/性能/策略对比、探针放行坑、MetalLB L2 平替 | calico-vs-cilium 全量对比、metallb 三篇 |
| [04-service-path-verification.md](guides/04-service-path-verification.md) | Service 流量路径实测：Pod A→ClusterIP→Pod B（Cilium KPR 三重证据：BPF Map + KUBE-SERVICES=0 + tcpdump 反向证据）+ 传统 iptables 逐层对比 | 2026-12-17 worker01 实测（A 级） |

## 根目录实战教程（已跟踪文档，索引）

| 文档 | 主题 |
|---|---|
| [ebpf-四核心概念实战.md](ebpf-四核心概念实战.md) | eBPF 四大核心概念（hook/program/map/helper）实战 |
| [Cilium-EBPF数据面实战教程.md](Cilium-EBPF数据面实战教程.md) / [完整版](Cilium-eBPF数据面实战教程-完整版.md) | 数据面实战（基础/完整版） |
| [cilium-bpf-lb-analysis.md](cilium-bpf-lb-analysis.md) / [多轮问答汇总](cilium-bpf-lb多轮问答汇总.md) | Service LB 映射分析 |
| [cilium-bpf-ipcache解析.md](cilium-bpf-ipcache解析.md) | ipcache Map 解析 |
| [PodIP规划与Cilium-eBPF生产安装.md](PodIP规划与Cilium-eBPF生产安装.md) | Pod CIDR 规划与生产安装 |
| [Pod互通排查-同节点与跨节点.md](Pod互通排查-同节点与跨节点.md) | Pod 互通排查 |
| [Pod地址-hostNetwork-cilium_host-router-health解析.md](Pod地址-hostNetwork-cilium_host-router-health解析.md) | hostNetwork 与 cilium_host/router health |
| [underlay-native-routing-tunnel解析.md](underlay-native-routing-tunnel解析.md) | native routing vs tunnel |
| [实验-Hubble-LB-ipcache-tcpdump穿越跟踪.md](实验-Hubble-LB-ipcache-tcpdump穿越跟踪.md) | Hubble/LB/ipcache/tcpdump 联合跟踪实验 |

## 实验室

- **labs/**（分级实验）：`00-setup`（环境）→ `01-basics` → `02-observability`（Hubble）→ `03-policy-l3l4` → `04-policy-l7`
- **experiment/**：原始采集（ipc/lbtables 输出 + analyze_monitor.py 工具）

## 真实集群概览（2026-12-09 实测）

| 项 | 值 |
|---|---|
| CNI | Cilium v1.20.4，KPR 启用，kube-proxy 已移除 |
| 内核 | 6.8（解锁 netkit/Big TCP——对比分析的内核限制已解除） |
| MetalLB | v0.13.12 L2 仍用（Cilium L2 平替评估见 guides/03） |
| 迁移史 | Calico iptables/IPIP → Cilium（2026-11-09 完成） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | kubelet 探针被默认拒绝 → Pod 探针失败重启循环 | [03](guides/03-network-policy-comparison.md) §3 |
| 2 | 5.15 内核不支持 netkit/Big TCP（6.8+ 解锁） | [03](guides/03-network-policy-comparison.md) §2 |
| 3 | Cilium L2 Announcements 仍 Beta——平替 MetalLB 前评估 failover | [03](guides/03-network-policy-comparison.md) §4 |
| 4 | L7 可见性需 l7Proxy=true（默认不开） | [01](guides/01-cilium-ebpf-fundamentals.md) §6 |
| 5 | 迁移基线是 Calico iptables/IPIP（不是 Calico eBPF） | [02](guides/02-calico-to-cilium-migration.md) §1 |

## 原始资料

`notes/` 19 篇全部保留（迁移分析 900+ 行、全量对比 900+ 行为本章最深两份）；根目录教程与 labs/experiment 为实战层，见上索引。
