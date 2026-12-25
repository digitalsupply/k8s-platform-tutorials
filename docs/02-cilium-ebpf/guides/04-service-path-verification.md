# 04 · Service 流量路径实测：Pod A → ClusterIP → Pod B（Cilium KPR 验证）

> **主题**：本集群 Cilium eBPF 数据面下 Service 转发的完整链路实测，与传统（Calico + kube-proxy iptables）逐层对比
> **实测**：2026-12-17 实验验证（netlab 同节点）+ 2026-12-25 真实案例验证（compassio-frontend→backend 跨节点生产流量，A 级：端到端 + BPF Map + iptables 缺席 + tcpdump 四重证据）；runbook 见 [notes/service-path-verify/](../notes/service-path-verify/w6-service-path-verification.md)
> **配套**：实验 manifest [w6-netlab.yaml](../assets/service-path-verify/w6-netlab.yaml)

---

## 1. 概念：Service 转发的两种实现

```text
ClusterIP Service 的本质：VIP → 后端 Pod 的映射 + 负载均衡
实现两套：
  传统：kube-proxy（iptables 规则链 / IPVS）——用户态控制器写 iptables，内核 netfilter 执行
  Cilium KPR：eBPF——cilium-agent 把映射写进 BPF Map，内核 BPF 程序查表执行
```

**本集群现状**（实测）：Cilium 1.20.4 + KPR 启用——**kube-proxy 已移除**，服务转发全走 eBPF。

## 2. 原理：两条路径的数据流

### 2.1 传统路径（Calico iptables/IPIP + kube-proxy，迁移前基线）

```text
Pod A 包（dst=VIP）
  → veth → 节点路由
  → iptables PREROUTING：KUBE-SERVICES 链逐条匹配（923 行/节点，迁移分析实测）
  → DNAT 到后端 Pod IP（概率分流规则）
  → Calico IPIP 封装（跨节点）
  → Pod B
```

### 2.2 本集群路径（Cilium eBPF KPR，2026-12-17 实测）

```text
Pod A 包（dst=VIP）
  → veth → from-container BPF hook
  → BPF 程序查 BPF Map（cilium bpf lb list 实测：VIP:80 → 后端:80）
  → 直接 DNAT（conntrack 记映射）
  → 节点路由 → Pod B
```

## 3. 实测证据链（2026-12-17，三重闭环）

| # | 证据 | 命令 | 实测 |
|---|---|---|---|
| 1 | 端到端 | `exec net-a -- curl http://10.98.227.32/` | **http=200** ✓ |
| 2 | eBPF 服务映射 | `cilium bpf lb list` | `10.98.227.32:80 → 10.244.3.90:80`（BPF Map 条目）✓ |
| 3 | kube-proxy 缺席 | `iptables-save \| grep -c KUBE-SERVICES` + `get ds \| grep kube-proxy` | **0 + 0** ✓ |

**tcpdump 的反向证据**：节点 tcpdump 抓 Pod A 的 80 端口流量——**0 packets captured**。KPR 下包在 BPF hook 早期被 DNAT+转发，tcpdump 捕获点看不到——**"tcpdump 抓不到服务流量"本身就是 eBPF 数据面的证据**（iptables 时代必抓到）。

**iptables 残留区分**：节点上仍有 8 条 `KUBE-` 前缀规则——但那是 `KUBE-FIREWALL`（localnet 挡）+ `KUBE-KUBELET-CANARY`（kubelet canary），**kubeadm/kubelet 安全规则，不是 kube-proxy 服务链**。区分器：`KUBE-SERVICES` 服务链不存在。

## 4. 逐层对比表（传统 vs 本集群）

| 层 | 传统（Calico+kube-proxy iptables） | 本集群（Cilium KPR 实测） |
|---|---|---|
| 服务映射存哪 | iptables 规则链（KUBE-SERVICES 923 行/节点） | **BPF Map**（`cilium bpf lb list`） |
| 匹配方式 | 规则链逐条遍历（线性） | Map 查表（O(1)） |
| DNAT 执行者 | netfilter hook | **eBPF 程序**（from-container hook） |
| tcpdump 可见 | ✅ 抓到 | ❌ **抓不到**（BPF 早期截胡） |
| kube-proxy | 运行 + 服务链 | **无**（ds=0 + KUBE-SERVICES=0） |
| 可观测 | 需额外组件 | Hubble（本环境 observe 未出流——见 §5） |

## 4.1 真实案例验证：compassio-frontend → compassio-backend（2026-12-25）

不用 fault-lab 实验环境——**集群真实业务流量**就是 Pod A → Service → Pod B 的活案例：

```text
Pod A：compassio-frontend（worker03，10.244.5.64）
  → Service：compassio-backend（ClusterIP 10.108.227.82，selector app=compassio-backend，8000→8000）
  → Pod B：compassio-backend（worker02，10.244.4.168）——跨节点流量
```

**五步验证（全部实测）**：

```bash
# 1. 三层对应（Service 声明 → 后端 Pod → EndpointSlice 映射）
kubectl -n compassio get svc compassio-backend -o jsonpath='{.spec.clusterIP}{"\n"}{.spec.selector}'
kubectl -n compassio get pods -l app=compassio-backend -o wide
kubectl -n compassio get endpointslice -o jsonpath='{.endpoints[0].addresses}'

# 2. 端到端（Pod A = 真实业务方 frontend——生产流量）
kubectl -n compassio exec deploy/compassio-frontend -- \
  curl -s -o /dev/null -w '%{http_code}' http://10.108.227.82:8000/
# 实测：http=404（应用层应答——链路通；404 是 backend 根路径无路由，不是链路断）

# 3. eBPF 服务映射
kubectl -n kube-system exec ds/cilium -- cilium bpf lb list | grep 10.108.227.82
# 实测：10.108.227.82:8000 → 10.244.4.168:8000（+ [ClusterIP, non-routable] 标记条目）

# 4. kube-proxy 缺席
ssh root@worker 'iptables-save | grep -c KUBE-SERVICES'   # 实测：0
kubectl -n kube-system get ds | grep kube-proxy             # 实测：空

# 5. tcpdump 反向证据（跨节点也抓不到）
tcpdump -i any -nn -c 6 "host 10.244.5.64 and tcp port 8000"   # 实测：0 packets
```

**真实案例的意义**：W6 实验（netlab 同节点）与本案例（跨节点真实业务流量）双重验证——**tcpdump 抓不到跨节点 eBPF 服务流量**（native routing 无隧道封装，包在 BPF hook 早期被处理）。

## 5. 实测局限（如实）

- **Hubble observe 无输出**：flow 流未捕获（observer 配置待查）——BPF Map + 端到端 + iptables 缺席三证据已闭环，Hubble 排障留后续
- **conntrack 条目未捕获**：连接完成后条目老化——长效连接可捕获
- **同节点测试**：两 Pod 同 worker01——跨节点封装（native routing 无隧道）未覆盖（迁移笔记有跨节点实测）

## 6. 推荐规范

- **验证 eBPF 数据面的三件套**：`bpf lb list`（映射）+ 端到端 curl + `KUBE-SERVICES=0`（缺席）——比 tcpdump 更有效（tcpdump 在 eBPF 下抓不到）
- **"tcpdump 抓不到"是特征不是故障**：eBPF 数据面下排查服务问题用 BPF Map/Hubble，不用 tcpdump
- **iptables 残留要区分**：KUBE-FIREWALL/CANARY 是 kubeadm 安全规则——别误判为 kube-proxy 残留
- **迁移评估的实测依据**：本链路验证是 02 章迁移决策（guides/02）的运行时证据

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [w6-service-path-verification.md](../notes/service-path-verify/w6-service-path-verification.md) | 完整实测：环境/端到端/BPF Map/iptables 缺席/tcpdump 反向证据/对比表/局限 |
