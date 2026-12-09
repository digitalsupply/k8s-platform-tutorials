# 02 · Service 与 kube-proxy：iptables 模式、Cilium 替代与排障

> **主题**：kube-proxy iptables 模式原理、nftables 切换失败复盘、EndpointSlice 与 Cilium KPR、Service DNS 排障
> **实测**：2026-10~11 历史实测（B 级）；CNI 现状 Cilium KPR（A 级）
> **原篇索引**：见 §5

---

## 1. 概念：kube-proxy 的两种模式

```text
iptables 模式（默认）：Service VIP → iptables 规则链（随机概率分发）
  规则量 = O(services × endpoints)——大集群规则爆炸
nftables 模式（1.28+）：等价语义，nft 规则集——更紧凑
Cilium KPR：eBPF 接管——无 kube-proxy（本集群现状）
```

**EndpointSlice**： endpoints 分片（每 100 端点一切片）——大 Service 的规则量控制，kube-proxy 与 Cilium 都消费。

## 2. nftables 切换失败复盘（kube-proxy-nftables-diagnosis）

**现象**：切 nftables 后 `nft` 规则集为空（0 条规则）——Pod 网络不受影响但 Service 转发失效 → Tempo3StorageBackendConnectFailing 告警 → 回滚 iptables。

**教训**：模式切换后**必须验证规则生成**（`nft list ruleset` 非空 + Service 连通性测试）——"配置生效"≠"规则生成"。

## 3. Cilium KPR 与 kube-proxy 对比（11-service-endpointslice）

KPR 下：Service 映射在 BPF Map（`cilium bpf lb list` 验证）——无 iptables 规则可查。**排障工具随数据面换**：iptables 时代查规则，KPR 时代查 BPF Map。

## 4. Service DNS 排障（12-service-dns-endpoint-troubleshooting）

```text
Service 不通 → DNS 解析对不对（nslookup svc.namespace.svc.cluster.local）
  → endpoints 有无（kubectl get endpoints <svc>）
  → 端口/协议匹配
  → 网络策略（Cilium endpoint list）
```

## 5. 日常运维实践

```bash
# Service 健康
kubectl get svc,ep -A
# kube-proxy 模式（Cilium KPR 下无 kube-proxy）
kubectl -n kube-system get ds | grep kube-proxy   # 空 = KPR
cilium bpf lb list                                # KPR 的 Service 映射
# DNS 验证
kubectl run dns-test --rm -it --image=busybox -- nslookup kubernetes.default
```

## 6. 推荐规范

- **模式切换验证清单**：规则生成 + 连通性 + 业务探针三验
- **KPR 排障 runbook**：BPF Map 替代 iptables 规则——工具链同步换
- **EndpointSlice 是默认**：新集群直接开（kube-proxy flag / Cilium 默认）

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [kube-proxy-service-iptables-explained.md](../notes/kube-proxy-service-iptables-explained.md) | iptables 模式原理 |
| [kube-proxy-nftables-diagnosis.md](../notes/kube-proxy-nftables-diagnosis.md) | nftables 切换失败复盘 |
| [11-service-endpointslice-kube-proxy-vs-cilium.md](../11-service-endpointslice-kube-proxy-vs-cilium.md) | EndpointSlice 与 Cilium KPR |
| [12-service-dns-endpoint-troubleshooting.md](../12-service-dns-endpoint-troubleshooting.md) | Service DNS 排障 |
