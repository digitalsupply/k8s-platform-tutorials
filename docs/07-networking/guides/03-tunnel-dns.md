# 03 · 隧道封装与 DNS：IPIP/VXLAN 选型与解析验证

> **主题**：CNI 隧道封装对比（IPIP vs VXLAN）、本集群 DNS 实测与解析验证
> **实测**：历史实测（B 级）；现状 Cilium native routing（A 级）
> **原篇索引**：见 §4

---

## 1. 概念：为什么要隧道

跨节点 Pod 互通：同节点走网桥，跨节点必须封装（源/目的 IP 是 Pod IP，中间网络不认）：

| 封装 | 协议 | 开销 | 特点 |
|---|---|---|---|
| IPIP | IP-in-IP（proto 4） | 20B | 旧 Calico 默认；MTU 代价小 |
| VXLAN | UDP（4789） | 50B | 跨三层友好；防火墙友好（UDP） |
| native routing | 无封装 | 0 | 路由可达即直连——**性能最好**（本集群 Cilium native） |

**选型逻辑**：网络三层可达 → native（最优）；不可达 → VXLAN（UDP 穿透好）；legacy Calico → IPIP。

## 2. 本集群 DNS 实测（dns-test-results）

CoreDNS 解析行为实测：集群域解析、ndots 陷阱（`ndots:5` 导致外部域名先查集群域——SEARCH 顺序代价）、解析超时的常见误判。**排障口诀**：Pod 内 `nslookup` 先查 `/etc/resolv.conf` 的 ndots/search。

## 3. 日常运维实践

```bash
# 封装现状（Cilium native 下无隧道）
cilium bpf tunnel list                    # 隧道映射（native 下空）
# MTU 检查（隧道场景的隐形坑）
ip link show | grep mtu
# DNS 验证
kubectl exec <pod> -- cat /etc/resolv.conf
kubectl exec <pod> -- nslookup <external-domain>
```

## 4. 推荐规范

- **能 native 不隧道**：路由可达就 native——MTU/性能/排障三优
- **MTU 纳入部署检查**：隧道叠加（云 + CNI）MTU 逐级减——不分层查 MTU 是跨节点不通的头号隐形原因
- **ndots 显式配置**：Pod DNS 策略按场景定（`ndots:1` + 绝对域名写法 或 保持 5）

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [ipip-vs-vxlan-explained.md](../notes/ipip-vs-vxlan-explained.md) | IPIP/VXLAN 封装对比 |
| [dns-test-results.md](../notes/dns-test-results.md) | DNS 解析实测（ndots/search） |
