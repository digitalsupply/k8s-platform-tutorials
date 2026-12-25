# W6 · Pod A → ClusterIP → Pod B 完整链路验证（Cilium KPR 实测 + 传统对比）

> 2026-12-17 实测（fault-lab，net-a → svc-net → net-b，全 worker01）。本集群现状：**Cilium 1.20.4 + KPR（kube-proxy 已移除）**。

---

## 1. 实验环境

```yaml
# net-a（客户端，curlimages/curl，sleep 3600）
# net-b（后端 nginx，label app=net-b）
# svc-net（ClusterIP service，selector app=net-b，80→80）
```

实测：`net-a` 10.244.3.155（worker01）、`net-b` 10.244.3.90（worker01）、Service ClusterIP **10.98.227.32**。

## 2. 本集群实测链路（Cilium eBPF，2026-12-17）

### 2.1 端到端验证

```bash
kubectl -n fault-lab exec net-a -- curl -s -o /dev/null -w '%{http_code}' http://10.98.227.32/
# 实测：http=200 ✓
```

### 2.2 eBPF Service Map（流量转发的"路由表"）

```bash
kubectl -n kube-system exec ds/cilium -- cilium bpf lb list
```

实测输出：

```text
SERVICE ADDRESS              BACKEND ADDRESS (REVNAT_ID) (SLOT)
10.98.227.32:80/TCP (1)      10.244.3.90:80/TCP (164) (1)
10.98.227.32:80/TCP (0)      0.0.0.0:0 (164) (0) [ClusterIP, non-routable]
```

**解读**：Service VIP `10.98.227.32:80` → 后端 Pod `10.244.3.90:80` 的映射**存在 BPF Map 里**——这是 eBPF 模式的"服务路由表"，内核态查表转发。

### 2.3 kube-proxy 缺席证据（iptables 对照）

```bash
# KUBE-SERVICES 链（kube-proxy 的服务链——应无）
iptables-save | grep -c KUBE-SERVICES    # 实测：0

# kube-proxy DaemonSet
kubectl -n kube-system get ds | grep -c kube-proxy   # 实测：0
```

**注意**：节点上仍有 8 条 `KUBE-` 前缀规则——但那是 `KUBE-FIREWALL`（挡 localnet 回环）+ `KUBE-KUBELET-CANARY`（kubelet canary），**kubeadm/kubelet 的安全规则，不是 kube-proxy 的服务链**。区分器：`KUBE-SERVICES` 服务链不存在 = kube-proxy 不在做服务转发。

### 2.4 tcpdump 的"抓不到"（eBPF 路径的实证）

```bash
# 节点上 tcpdump 抓 net-a 的 80 端口流量
tcpdump -i any -nn -c 10 "host 10.244.3.155 and tcp port 80"
# 实测：0 packets captured（2 packets received by filter）
```

**为什么抓不到**：KPR 下包在**网卡 ingress BPF hook（from-netdev/from-container）就被 DNAT + 转发**——tcpdump 的捕获点在 BPF 处理之后/之外，SLL2 cooked capture 看不到被 eBPF 截胡的包。**"tcpdump 抓不到服务流量"本身就是 eBPF 数据面的证据**（iptables 时代 tcpdump 必抓到）。

## 3. 完整链路对比（Cilium vs 传统 Calico+kube-proxy）

### 3.1 传统路径（Calico iptables/IPIP + kube-proxy iptables，迁移前基线）

```text
Pod A 发出包（dst=10.98.227.32）
  → veth → 节点 bridge/路由
  → iptables PREROUTING：KUBE-SERVICES 链逐条匹配（923 行规则/节点）
     ├─ KUBE-MARK-DROP / KUBE-SEP-* 链（endpoint 概率分流）
     └─ 匹配到 svc-net 的规则 → DNAT 到 10.244.3.90:80
  → Calico IPIP 隧道封装（跨节点时）
  → Pod B
tcpdump：能抓到（包在 iptables 链里走完才转发）
```

### 3.2 本集群路径（Cilium eBPF KPR，2026-12-17 实测）

```text
Pod A 发出包（dst=10.98.227.32）
  → veth → from-container BPF hook
  → BPF 程序查 BPF Map（bpf lb list 实测：10.98.227.32:80 → 10.244.3.90:80）
  → 直接 DNAT（conntrack 记映射，BPF nat/conntrack 表）
  → 节点路由 → Pod B
tcpdump：抓不到（包在 BPF hook 早期就被处理）
```

### 3.3 逐层对比表

| 层 | 传统（Calico + kube-proxy iptables） | 本集群（Cilium KPR 实测） |
|---|---|---|
| **服务映射存哪** | iptables 规则链（KUBE-SERVICES，923 行/节点） | **BPF Map**（`cilium bpf lb list` 实测） |
| **匹配方式** | 逐条规则链遍历（包越多越慢） | Map 查表（O(1)，与规则数无关） |
| **DNAT 执行者** | iptables内核 netfilter hook | **eBPF 程序**（from-container/from-netdev hook） |
| **tcpdump 可见** | ✅ 抓到（包穿过 iptables 链） | ❌ **抓不到**（BPF 早期截胡——实测 0 packets） |
| **kube-proxy** | DaemonSet 运行 + KUBE-SERVICES 链 | **无**（ds=0 + KUBE-SERVICES=0 实测） |
| **可观测** | 需额外组件 | Hubble（本环境 observe 未出流——见 §4） |
| **性能** | 规则数线性开销 | Map 查表常数开销（迁移分析：当前规模差异小，是"未来潜力"） |

## 4. 实测局限（如实记录）

- **Hubble observe 无输出**：`hubble observe --namespace fault-lab` 空——Hubble flow 流未捕获（可能 observer 后端/配置问题）。**BPF Map + 端到端 + iptables 缺席三证据已闭环链路**，Hubble 排障留作后续（04 章可观测性资产有 hubble 配置线索）
- **conntrack 表未抓到该流**：`cilium bpf conntrack list | grep 10.98.227.32` 空——连接完成后条目可能已老化。长效连接（或持续打流量）可捕获
- **同节点测试**：两 Pod 同 worker01——跨节点路径（IPIP/原生路由封装）未在本实验覆盖（迁移笔记有跨节点实测：native routing 无隧道）

## 5. 真实案例补充（2026-12-25：compassio-frontend → compassio-backend，跨节点生产流量）

不用实验环境——**集群真实业务**就是活案例（五步命令全部实测）：

```text
Pod A：compassio-frontend（worker03，10.244.5.64）
  → Service compassio-backend（ClusterIP 10.108.227.82，8000→8000）
  → Pod B：compassio-backend（worker02，10.244.4.168）——跨节点
```

| 验证 | 命令 | 实测 |
|---|---|---|
| 三层对应 | `get svc -o jsonpath` + `get pods -l app=compassio-backend -o wide` + endpointslice | 10.108.227.82 / worker02 10.244.4.168 / ready=true |
| 端到端 | `exec deploy/compassio-frontend -- curl http://10.108.227.82:8000/` | **http=404**（应用层应答——链路通） |
| eBPF 映射 | `cilium bpf lb list \| grep 10.108.227.82` | `→ 10.244.4.168:8000` ✓ |
| kube-proxy 缺席 | `iptables-save \| grep -c KUBE-SERVICES` | **0** ✓ |
| tcpdump（跨节点） | worker03 抓 `host 10.244.5.64 and tcp port 8000` | **0 packets** ✓ |

**双重验证意义**：W6 实验（同节点）+ 真实案例（跨节点生产流量）——tcpdump 抓不到跨节点 eBPF 服务流量（native routing 无隧道，包在 BPF hook 早期被处理）。

## 6. 验证命令速查（复现）

```bash
# 端到端
kubectl -n fault-lab exec net-a -- curl -s -o /dev/null -w '%{http_code}' http://<CLUSTERIP>/
# eBPF 服务映射
kubectl -n kube-system exec ds/cilium -- cilium bpf lb list | grep <CLUSTERIP>
# kube-proxy 缺席
iptables-save | grep -c KUBE-SERVICES          # 0 = kube-proxy 服务链不在
kubectl -n kube-system get ds | grep kube-proxy  # 空 = 无 kube-proxy
# tcpdump 对照（eBPF 下抓不到）
tcpdump -i any -nn -c 10 "host <podA-IP> and tcp port 80"
```
