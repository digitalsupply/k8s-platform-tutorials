# underlay 与 Cilium native routing / tunnel 的区别

> 以当前集群（Kubernetes `v1.35.9`、Cilium `1.20.4`）为例，讲清三个容易混的概念：
>
> 1. **underlay** 是节点/物理网络，不是一种 CNI 路由模式；
> 2. **native routing** 是 Cilium 让 Pod IP 直接作为 underlay 可路由地址、不做封装；
> 3. **Cilium 的 overlay** 就是 **tunnel 模式**（VXLAN / Geneve），把 Pod 报文封进节点 IP 外层。
>
> 当前集群：`routing-mode=native`、`Host Routing: BPF`、`BPF masquerade`、
> `ipv4-native-routing-cidr=10.244.0.0/16`，无 `cilium_vxlan` 接口。
>
> 文中 IP 是 2026-12-07 在 `master01` 上的实测值，Pod/节点重建后具体地址会变；
> “谁承载谁、谁封装谁”的结论不变。

---

## 目录

1. [一、先分层：underlay 不是路由模式](#一先分层underlay-不是路由模式)
2. [二、underlay / native / tunnel 的关系](#二underlay--native--tunnel-的关系)
3. [三、本集群实测](#三本集群实测)
4. [四、native routing 的三种落地方式](#四native-routing-的三种落地方式)
5. [五、tunnel / overlay 的报文与代价](#五tunnel--overlay-的报文与代价)
6. [六、对比表](#六对比表)
7. [七、混合模式](#七混合模式)
8. [八、常见误区](#八常见误区)
9. [九、怎么判断当前模式](#九怎么判断当前模式)
10. [十、选型建议](#十选型建议)
11. [十一、一句话总结](#十一一句话总结)

---

## 一、先分层：underlay 不是路由模式

这两个词不在同一层，不能直接对比：

| 概念 | 是什么 |
|---|---|
| **underlay** | 节点所在的物理/底层网络：网卡、节点 IP、交换机、VLAN、路由、网关、MTU |
| **Cilium native routing** | Cilium 的一种 **Pod 路由模式**：Pod IP 直接作为可路由地址走 underlay，不做 VXLAN/IPIP 封装 |
| **Cilium tunnel** | Cilium 的另一种 **Pod 路由模式**：把 Pod 报文封装进节点 IP 外层，也就是 overlay |

一个类比：

```text
underlay        = 路
native routing  = Pod 的车直接开上这条路，不装集装箱
tunnel routing  = Pod 的车装进 VXLAN 集装箱，再上路
```

所以：

- **underlay 是前提**：underlay 不通，native routing 一定不通；
- **native routing 是选择**：underlay 通了，Cilium 还可以选 tunnel 模式；
- native routing 不通，不一定是 underlay 不通，也可能是 PodCIDR 路由没写、策略、MTU。

### 1.1 “underlay”在两个语境下的含义

在 Calico/Cilium 语境里，underlay 有时被用来指“Pod IP 在物理网络可路由”的方案：

```text
underlay 模式 ≈ Pod IP 由物理网络/节点路由直达（BGP/静态路由）
overlay 模式  ≈ VXLAN/IPIP，把 Pod IP 封在里面
```

这时“underlay 模式”≈ native routing。

但严格说：

```text
underlay        = 网络本身
native routing  = CNI 的转发方式
```

本文按严格定义使用：**underlay 指节点网络，native/tunnel 指 Cilium 路由模式**。

---

## 二、underlay / native / tunnel 的关系

```text
                     ┌─────────────────────────────┐
                     │        underlay 网络         │
                     │  节点 IP / 交换机 / 路由表    │
                     └─────────────┬───────────────┘
                                   │
              ┌────────────────────┴────────────────────┐
              │                                         │
              ▼                                         ▼
   ┌─────────────────────┐                   ┌─────────────────────┐
   │  native routing      │                   │  tunnel (overlay)   │
   │                     │                   │                     │
   │  PodIP -> PodIP     │                   │  NodeIP -> NodeIP   │
   │  无封装              │                   │  UDP 8472 + VXLAN   │
   │  节点/路由器需有      │                   │  underlay 只需节点   │
   │  PodCIDR 路由        │                   │  互通               │
   └─────────────────────┘                   └─────────────────────┘
```

关键点：

- 两种模式都跑在 underlay 上；
- **overlay 不是替代 underlay，而是叠在 underlay 上面**；
- native routing 要求 underlay 能把“目的 IP 是 Pod IP”的包送到正确节点；
- tunnel 只要求 underlay 能把“节点 IP 到节点 IP”的包送到，PodCIDR 对外不可见。

---

## 三、本集群实测

### 3.1 Cilium 状态

```bash
kubectl -n kube-system exec cilium-dcc79 -- cilium-dbg status
```

实际输出节选：

```text
KubeProxyReplacement: True   [eth0 10.0.0.121 fe80::... (Direct Routing)]
Routing:              Network: Native   Host: BPF
Masquerading:         BPF   [eth0]   10.244.0.0/16
Encryption:           Disabled
```

关键词：

- `Network: Native`：Pod 网络用 native routing；
- `Host: BPF`：节点侧转发也走 BPF；
- `Direct Routing`：eth0 直接承载 Pod 路由；
- 没有 `cilium_vxlan` / `cilium_geneve`。

### 3.2 没有隧道接口

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  sh -c 'ip -br link | grep -Ei "vxlan|geneve|ipip|tunl|cilium"'
```

实际只有：

```text
cilium_net@cilium_host UP
cilium_host@cilium_net UP
```

没有 `cilium_vxlan`，说明不是 tunnel 模式。

### 3.3 节点路由

```bash
kubectl -n kube-system exec cilium-dcc79 -- ip route show | grep 10.244
```

实际输出：

```text
10.244.0.0/24 via 10.0.0.61    dev eth0
10.244.1.0/24 via 10.244.1.19  dev cilium_host
10.244.2.0/24 via 10.0.0.120   dev eth0
10.244.3.0/24 via 10.0.0.122   dev eth0
10.244.4.0/24 via 10.0.0.123   dev eth0
10.244.5.0/24 via 10.0.0.124   dev eth0
```

含义：

- 远端 PodCIDR 的下一跳是**对端节点 IP**；
- 本机 PodCIDR 指向 `cilium_host`；
- 没有 VXLAN 外层。

### 3.4 具体一个远端 Pod

```bash
kubectl -n kube-system exec cilium-dcc79 -- ip route get 10.244.0.96
```

实际输出：

```text
10.244.0.96 via 10.0.0.61 dev eth0 src 10.0.0.121
```

含义：

- 目的 IP 仍然是 Pod IP `10.244.0.96`；
- 下一跳是节点 IP `10.0.0.61`；
- 出接口是 `eth0`；
- 没有 VXLAN 封装。

### 3.5 节点与 PodCIDR 映射

```bash
kubectl -n kube-system exec cilium-dcc79 -- cilium-dbg node list
```

实际输出：

```text
Name            IPv4 Address   Endpoint CIDR
home/m01        10.0.0.61      10.244.0.0/24
home/master01   10.0.0.121     10.244.1.0/24
home/master02   10.0.0.120     10.244.2.0/24
home/worker01   10.0.0.122     10.244.3.0/24
home/worker02   10.0.0.123     10.244.4.0/24
home/worker03   10.0.0.124     10.244.5.0/24
```

### 3.6 配置

```bash
kubectl -n kube-system get cm cilium-config -o json | jq -r '
  .data | to_entries[]
  | select(.key=="routing-mode" or .key=="tunnel-protocol"
           or .key=="ipv4-native-routing-cidr")
  | "\(.key)=\(.value)"'
```

实际输出：

```text
ipv4-native-routing-cidr=10.244.0.0/16
routing-mode=native
tunnel-protocol=vxlan
```

---

## 四、native routing 的三种落地方式

native routing 不是“underlay 自动认识 Pod IP”，而是要求有人把 `PodCIDR` 路由打通。

### 4.1 同网段 + 节点静态路由

本集群就是这种：

```text
节点都在 10.0.0.0/24 二层网段
Cilium 在每台节点写远端 PodCIDR 路由
远端 PodCIDR 下一跳 = 对端节点 IP
```

报文：

```text
Ethernet: src=master01 eth0 MAC, dst=m01 eth0 MAC
IP:       src=10.244.1.109 (Pod) -> dst=10.244.0.96 (Pod)
```

交换机只做二层转发，节点做三层转发。

### 4.2 BGP

节点或 CNI 把 `PodCIDR` 发布给交换机/路由器：

```text
10.244.1.0/24 -> master01
10.244.0.0/24 -> m01
```

适合跨网段、L3 到宿主机、能跑 BGP 的环境。

### 4.3 云路由表

云上把 `PodCIDR` 指向对应节点实例：

```text
10.244.1.0/24 -> master01 实例
10.244.0.0/24 -> m01 实例
```

适合 VPC 支持自定义路由的云环境。

> 三种方式的共同点：**underlay 必须知道 Pod IP 怎么走**。
> 如果路由缺失，表现就是“同节点 Pod 通、跨节点 Pod 不通”。

---

## 五、tunnel / overlay 的报文与代价

tunnel 模式把 Pod 报文封装进节点 IP 外层：

```text
Ethernet: src=master01 eth0 MAC, dst=m01 eth0 MAC
IP:       src=10.0.0.121 (节点) -> dst=10.0.0.61 (节点)
UDP:      8472
VXLAN:    VNI
Inner IP: src=10.244.1.109 -> dst=10.244.0.96
```

优点：

- underlay 只需要节点互通；
- PodCIDR 不需要出现在物理网络；
- 跨子网、跨云更简单。

代价：

- 封装开销；
- MTU 变小（VXLAN 通常 1450，IPIP 通常 1480）；
- 需要放行隧道端口（VXLAN UDP 8472、Geneve UDP 6081、IPIP 协议 4）；
- 排障多一层：隧道接口、FDB/邻居、封装端口。

---

## 六、对比表

| 维度 | underlay | Cilium native routing | Cilium tunnel（VXLAN/Geneve） |
|---|---|---|---|
| 层次 | 物理/节点网络 | CNI 的 Pod 路由模式 | CNI 的 Pod 路由模式 |
| 线上地址 | 节点 IP | Pod IP（无封装） | 外层节点 IP + 内层 Pod IP |
| 依赖 | — | underlay 必须能路由 PodCIDR | underlay 只需节点互通 |
| 设备 | `eth0` | `eth0` + `cilium_host` | `cilium_vxlan` |
| MTU | 1500（本集群） | 通常 1500 | 通常 1450 |
| 防火墙 | 放行 PodCIDR | 放行 PodCIDR | 放行 UDP 8472 / 6081 |
| 查看路由 | `ip route` | `ip route get <podIP>` | `ip route` + 隧道接口 |
| 典型故障 | 节点都不通 | PodCIDR 路由缺失 | 8472 被挡、FDB/邻居问题 |
| 本集群 | `10.0.0.0/24` | ✅ `Network: Native` | ❌ 无 |

---

## 七、混合模式

`ipv4-native-routing-cidr=10.244.0.0/16` 的意思是：

- 落在这个 CIDR 里的 Pod IP 走 native routing；
- 超出这个范围的流量，Cilium 仍可能走 tunnel。

也就是说，Cilium 不是“非 native 即 tunnel”的二选一，而是可以：

```text
PodCIDR 内  → native
PodCIDR 外  → tunnel
```

这叫 **hybrid / native routing with tunnel fallback**。

本集群所有 Pod 都在 `10.244.0.0/16`，所以实际全是 native。

---

## 八、常见误区

### 8.1 `tunnel-protocol=vxlan` 还在，不代表在打隧道

本集群配置里同时有：

```text
routing-mode=native
tunnel-protocol=vxlan
```

Cilium 只在：

```text
routing-mode=tunnel
```

时才使用 `tunnel-protocol`。所以判断当前是不是 overlay，不要看 `tunnel-protocol`。

### 8.2 `tunnelendpoint` 字段不代表在打隧道

native routing 下 ipcache 仍然显示：

```text
10.244.0.96/32  identity=10724  tunnelendpoint=10.0.0.61  flags=hastunnel
```

这个字段在这里表示：

> 该 Pod IP 归属节点 `10.0.0.61`。

Cilium 复用了这个字段表达“远端节点”，不是“正在 VXLAN 封装”。

### 8.3 `Host: BPF` 不是 overlay

```text
Routing: Network: Native   Host: BPF
```

- `Network: Native`：Pod 网络不封装；
- `Host: BPF`：节点侧转发用 BPF，不再走传统的 host 路由/iptables。

两者是正交的。

### 8.4 WireGuard / IPsec 不是 overlay

Cilium 的加密：

- WireGuard
- IPsec

它们是对报文做**加密封装**，解决的是安全，不是“Pod 网络 overlay”。

本集群：

```text
Encryption: Disabled
```

### 8.5 Cilium VTEP 是另一种 overlay 集成

Cilium 还能作为 VTEP 和外部 VXLAN 网络对接。这时是“Cilium 主动参与外部 overlay”，
和 `routing-mode=tunnel` 不是同一件事。

### 8.6 native routing 不等于“没有 overlay 就一定快”

native routing 少了封装开销，但要求：

- PodCIDR 与 underlay 不冲突；
- 路由打通；
- 防火墙放行 PodCIDR；
- MTU 足够。

任一条不满足，native routing 反而不如 tunnel 稳。

---

## 九、怎么判断当前模式

按顺序看四个地方：

```bash
# 1. Cilium 自己怎么说
kubectl -n kube-system exec <cilium> -- cilium-dbg status | grep -E 'Routing|Direct'

# 2. 有没有隧道接口
kubectl -n kube-system exec <cilium> -- \
  sh -c 'ip -br link | grep -Ei "vxlan|geneve|ipip"'

# 3. 远端 Pod 的下一跳
kubectl -n kube-system exec <cilium> -- ip route get <远端PodIP>

# 4. Cilium 配置
kubectl -n kube-system get cm cilium-config -o json | jq -r '
  .data | to_entries[]
  | select(.key=="routing-mode" or .key=="tunnel-protocol"
           or .key=="ipv4-native-routing-cidr")
  | "\(.key)=\(.value)"'
```

判断：

| 现象 | 结论 |
|---|---|
| `Network: Native` + 无 vxlan + 下一跳是节点 IP | native routing |
| `Network: Tunnel` + 有 `cilium_vxlan` + 线上 UDP 8472 | tunnel |
| `routing-mode=native` 但 `tunnel-protocol=vxlan` | 仍是 native，`tunnel-protocol` 未生效 |
| ipcache 有 `tunnelendpoint` | 不代表 tunnel，只代表归属节点 |

---

## 十、选型建议

| 场景 | 建议 |
|---|---|
| 所有节点同一二层网段，能加静态路由 | native routing，简单、无封装 |
| 节点跨三层，但能跑 BGP | native routing + BGP 发布 PodCIDR |
| 云上 VPC 支持自定义路由 | native routing + 云路由表 |
| 网络设备不可控、不想动 underlay | tunnel |
| 节点跨网段且不能跑 BGP | tunnel |
| 对 MTU/性能敏感 | native routing |
| 需要跨子网但运维简单 | tunnel |

本集群：

```text
节点都在 10.0.0.0/24
Cilium 在每台节点写远端 PodCIDR 路由
Pod 报文不封装
=> native routing
```

---

## 十一、一句话总结

> **underlay 是节点网络；native routing 是 Cilium 让 Pod IP 直接走 underlay、不做封装的路由模式；
> Cilium 的 overlay 就是 tunnel 模式（VXLAN/Geneve）。**
>
> 再补一句：**native routing 不是“underlay 自带 Pod 路由”，而是要求你（或 Cilium/BGP/云路由）
> 把 PodCIDR 路由打通；否则 underlay 通、Pod 也不通。**

---

## 相关文档

- [Pod 地址、hostNetwork 与 cilium_host router / health 解析](Pod地址-hostNetwork-cilium_host-router-health解析.md)
- [cilium-bpf-ipcache解析.md](cilium-bpf-ipcache解析.md)
- [Pod 互通排查：同节点与跨节点](Pod互通排查-同节点与跨节点.md)
- [`ip a` 输出解读：cilium_host / cilium_net / lxc*](notes/ip-a-output-node-interfaces.md)
- [07 · Service 不通排查](../07-networking/12-service-dns-endpoint-troubleshooting.md)
