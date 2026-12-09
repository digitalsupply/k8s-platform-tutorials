# 07 · 网络：入口流量、Service 数据面与排障

> 本章解决：入口流量路径（Traefik/LB/cloudflared）、Service 与 kube-proxy 数据面（iptables/nftables/Cilium KPR）、隧道封装与 DNS。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
入口流量（Traefik/IngressRoute/LB）  guides/01
   ├─ Service 数据面（kube-proxy/KPR） guides/02
   └─ 隧道与 DNS                      guides/03
根目录排障文档（10/11/12）+ assets/network-troubleshooting/
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-traffic-path.md](guides/01-traffic-path.md) | 入口五段式、IngressRoute 优先级坑、cloudflared 双路径排障 | traefik-routing-architecture、ingressroute-fix、loadbalancer-ip-summary、cloudflared-troubleshooting |
| [02-service-kube-proxy.md](guides/02-service-kube-proxy.md) | kube-proxy 模式、nftables 切换失败复盘、EndpointSlice/Cilium KPR、Service DNS 排障 | kube-proxy 两篇、root 11/12 排障文档 |
| [03-tunnel-dns.md](guides/03-tunnel-dns.md) | IPIP/VXLAN/native 选型、ndots 陷阱、DNS 验证 | ipip-vs-vxlan、dns-test-results |

## 根目录排障文档（索引）

| 文档 | 主题 |
|---|---|
| [10-network-troubleshooting.md](10-network-troubleshooting.md) | 网络排障总纲 |
| [11-service-endpointslice-kube-proxy-vs-cilium.md](11-service-endpointslice-kube-proxy-vs-cilium.md) | Service/EndpointSlice/KPR 对比 |
| [12-service-dns-endpoint-troubleshooting.md](12-service-dns-endpoint-troubleshooting.md) | Service DNS 排障 |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 入口 | Traefik + IngressRoute；LB = MetalLB L2；部分入口 cloudflared 隧道 |
| Service 数据面 | **Cilium KPR**（kube-proxy 已移除，BPF Map 查表） |
| 跨节点 | native routing（无隧道封装） |
| DNS | CoreDNS（ndots 配置见 guides/03） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | IngressRoute 多规则共存必须显式 priority | [01](guides/01-traffic-path.md) §3 |
| 2 | nftables 模式切换后规则集为空 = 配置生效≠规则生成 | [02](guides/02-service-kube-proxy.md) §2 |
| 3 | KPR 时代排障查 BPF Map，不查 iptables 规则 | [02](guides/02-service-kube-proxy.md) §3 |
| 4 | 跨节点不通先查 MTU（隧道叠加的隐形坑） | [03](guides/03-tunnel-dns.md) §4 |
| 5 | 外部域名解析慢 = ndots:5 的 SEARCH 顺序代价 | [03](guides/03-tunnel-dns.md) §2 |

## 资产与原始资料

- **资产**：`assets/network-troubleshooting/`（排障证据）
- **原始资料**：`notes/` 9 篇全保留
