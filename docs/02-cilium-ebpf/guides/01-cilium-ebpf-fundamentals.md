# 01 · Cilium 与 eBPF 原理：从概念到真机观测

> **主题**：CNI/eBPF 基础、Cilium 架构、Service 数据面、Hubble 可观测、排查顺序
> **实测**：2026-12-09（A 级：cilium 实测）；教程内容为官方文档消化（D 级）
> **原篇索引**：见 §6

---

## 1. 概念：为什么是 eBPF

**eBPF**：Linux 内核的可编程层——在不改内核源码、不加载内核模块的前提下，把沙箱程序挂到内核 hook（网络、socket、系统调用…）。云原生用它替代 iptables 做网络数据面：**规则从"链式匹配"变成"每包一次程序执行"**，性能与可编程性双赢。

**Cilium**：基于 eBPF 的 CNI + kube-proxy 替代 + NetworkPolicy（L3/L4/L7）+ Hubble（网络可观测）。**与 Calico 的本质区别**：数据面实现（eBPF vs iptables/IPIP）与可观测性内置（Hubble vs 需要额外装）。

## 2. 原理：Cilium 架构与数据流

```text
kubectl apply Cilium CRD/Helm
   ↓
cilium-agent（DaemonSet，每节点一个）
   ├─ 加载 BPF 程序：tc/egress/from-container、from-netdev、to-container…
   ├─ BPF Map：endpoint 状态、策略、LB 映射（内核态共享）
   ├─ 同步：K8s API（Service/Policy/Pod）→ 内核 Map
   └─ Hubble：flow 事件 → 可观测后端
cilium-operator（集群级：CRD 管理、identity 同步）
```

**Service 负载均衡（KPR 模式）**：

```text
Client → Service VIP
  → 网卡 ingress BPF 程序（from-netdev）：查 BPF Map 的 svc→backend 映射
  → 直接 NAT 到后端 Pod IP（conntrack 记住映射）
  （无 kube-proxy、无 iptables 规则链——06 章诊断报告的历史教训）
```

**NetworkPolicy 执行**：identity（标签计算出的安全身份）代替 IP 匹配——Pod 标签变 → identity 变 → 策略实时生效。

## 3. 关键配置

| 配置 | 作用 | 本集群 |
|---|---|---|
| `kubeProxyReplacement` | true = eBPF 接管 Service LB（kube-proxy 可移除） | ✅ true（KPR 已启用，kube-proxy 已移除） |
| `l7Proxy` | L7（HTTP）可见性与策略 | 未确认（迁移分析建议按需开） |
| `hubble.relay` | flow 中继 | 按部署 |
| `nativeRouting` | 绕过隧道直连（本集群 native routing） | ✅ |

## 4. 日常运维实践（只读为主）

```bash
# 组件健康
kubectl -n kube-system get ds cilium
cilium status --verbose                      # 需 cilium-cli（v0.20.0）
cilium bpf lb list                           # Service → 后端映射（内核态）
cilium endpoint list                         # 每 Pod 的安全身份/策略状态

# Hubble 网络流观测
kubectl -n kube-system exec ds/cilium -- hubble observe --last 20
kubectl -n kube-system exec ds/cilium -- hubble observe --namespace <ns> --protocol http

# 连通性验证（cilium-cli 机器上，不产生持久变更）
cilium connectivity test
```

**排查顺序**（service-troubleshooting-order 结论）：

```text
Pod 不通 → cilium endpoint list（identity/策略）
  → hubble observe（包到哪一步断）
  → cilium bpf lb list（Service 映射对不对）
  → 节点路由/网卡（ip a、路由表）
```

## 5. 本集群实践（2026-12-09 实测）

| 项 | 值 |
|---|---|
| Cilium | v1.20.4（current-state），cilium-cli v0.20.0 |
| 形态 | 3 副本 DaemonSet Running；KPR 启用（kube-proxy 已移除） |
| CRD | ciliumendpoints/identities/cidrgroups/l2announcementpolicies 等全套 |
| 迁移史 | Calico iptables/IPIP → Cilium（2026-11-09 完成，见 [02](02-calico-to-cilium-migration.md)） |

## 6. 推荐规范

- **eBPF 前置**：内核 ≥4.9（本集群 6.8 无忧）；开启 KPR 前确认所有节点内核支持相关 feature
- **Hubble 是 Cilium 最大卖点**：L7 可见性（HTTP 路径/状态码）开 `l7Proxy` 后才有
- **策略用 identity 不用 IP**：Pod 重建 IP 变，identity 不变——NetworkPolicy 写标签
- **connectivity test 是升级/迁移后第一件事**：只读验证，不替代业务验证

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [cilium-ebpf-evaluation.md](../notes/cilium-ebpf-evaluation.md) | eBPF/Cilium 评估结论 |
| [cilium-tutorial-basic-to-advanced-20261109.md](../notes/cilium-tutorial-basic-to-advanced-20261109.md) | Cilium 教程基础到进阶 |
| [hubble-observe-output-and-backend.md](../notes/hubble-observe-output-and-backend.md) | Hubble observe 输出解读与后端 |
| [service-to-pod-datapath-and-node-cli.md](../notes/service-to-pod-datapath-and-node-cli.md) | Service→Pod 数据面与节点命令 |
| [service-troubleshooting-order.md](../notes/service-troubleshooting-order.md) | 排查顺序 |
| [ip-a-output-node-interfaces.md](../notes/ip-a-output-node-interfaces.md) | 节点网卡/地址实测 |
