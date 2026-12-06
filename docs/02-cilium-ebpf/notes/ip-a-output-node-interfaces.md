# `ip a` 输出解读：cilium_host / cilium_net / lxc* 分别是干什么的

> 实测环境：m01（`cilium_host` = `10.244.0.177/32`），Cilium 1.20.4，
> KPR=True、Host Routing: BPF、native routing、每节点 /24。
> 姊妹文档：[Pod地址-hostNetwork-cilium_host-router-health解析.md](../Pod地址-hostNetwork-cilium_host-router-health解析.md)
> 讲"谁和谁同网段、谁是网关"；本文讲"**每根网卡是什么、对端在哪、怎么反查 Pod**"。

---

## 〇、整体图景

Cilium 在节点上维护三类网卡：

```text
外部流量                eth0（对外网卡，BPF 挂在上面）
   │
宿主机协议栈（cilium_host = 宿主机与 Pod 世界的"门"）
   │
   ├── cilium_net  ↔ cilium_host     一对 veth，cilium_host 持节点 /32
   ├── lxc_health  ↔ cilium          一对 veth，cilium-health 健康探测用
   └── lxc<podId>  ↔ ifN            每个 Pod 一对 veth，对端在 Pod netns 里
```

Calico 时代对应名字是 `caliXXX`，Cilium 统一 `lxcXXX`，机制类似：
**宿主机侧一根 veth + Pod netns 侧一根 veth，中间是宿主机协议栈 + BPF 程序**。

---

## 一、`cilium_net@cilium_host`（对端，无 IP）

```text
4: cilium_net@cilium_host: <BROADCAST,MULTICAST,NOARP,UP,LOWER_UP> mtu 1500 qdisc noqueue
```

三个细节：

- **`NOARP`**：这对 veth 不参与 ARP 学习——宿主机侧 Pod 网段路由是**静态下发**的（见 cilium_host 的路由），MAC 邻居关系不需要内核维护；
- **没有 IP**：只是"管道的另一头"，不承载地址；
- 在宿主机 netns 里（`/proc/<agent>/net/dev` 可见），与 `cilium_host` 是同一对。

**作用**：宿主机协议栈里凡是"要进/出 Pod 世界"的包都从 `cilium_host` 进出，`cilium_net` 是这条管道的镜像端。BPF 主机路由程序围绕这对 veth 工作——宿主机路由把包交给 `cilium_host`，BPF 程序在上面做最终决策（转给本节点 Pod、SNAT 出去、还是 DNAT 给远端 Pod）。

**举例**（Pod `10.244.0.96` 访问外部 `192.168.67.201`）：

```text
Pod → lxc veth → 宿主机路由 → cilium_host（出向 BPF：查 ipcache，
      目标非 Pod 网段 → SNAT 成 10.0.0.61 → eth0 发出）
```

回程的 DNAT/REVNAT 也在 `cilium_host` 这条路径上完成。

---

## 二、`cilium_host@cilium_net`（门，持节点 /32）

```text
5: cilium_host@cilium_net: ... inet 10.244.0.177/32 scope global cilium_host
```

三件事：

**1. 持有节点的 /32**：`10.244.0.177/32` 从节点 PodCIDR `10.244.0.0/24` 里分出来
（`cilium-dbg status` 的 `IPAM: IPv4: 4/254 allocated from 10.244.0.0/24`）。
它代表"宿主机本身"作为 Pod 网段里的一个端点——Pod 访问宿主机、hostNetwork Pod、
cilium-health 都跟它交互。

**2. 宿主机路由的锚点**（m01 实测）：

```text
10.244.0.0/24 via 10.244.0.177 dev cilium_host proto kernel src 10.244.0.177
```

宿主机协议栈里任何目标在本节点 Pod 网段的包都从 `cilium_host` 送出去；到它之后
由 BPF 程序决定投递方式（本节点 Pod 直送 lxc veth、远端 Pod 查 ipcache 走
native routing、ClusterIP 查 LB map DNAT）。

**3. 与 Calico 的对照**：Calico 时代 felix 的锚点是 IPIP 隧道口（`tunl0`/BIRD 路由）；
Cilium native routing 下 `cilium_host` 是纯 BPF 路由锚点——`Routing: Host: BPF`
说的就是"宿主机侧转发由 BPF 完成，不走 iptables FORWARD 链"。

**举例**（kubelet 访问 CoreDNS Service `10.96.0.10`）：

```text
路由：10.96.0.0/16 不在 Pod 网段 → 默认路由
  但目标是 ClusterIP，包到达 cilium_host 路径上的 BPF 程序
  → 查 LB map：10.96.0.10:53 → 10.244.1.97:53（远端 master01 的 CoreDNS）
  → ipcache：tunnelendpoint=10.0.0.121 → native routing 直达
```

---

## 三、`lxc_health@if6`（健康探测专用 veth）

```text
7: lxc_health@if6: ... link-netnsid 0
```

对端 `if6` **不在宿主机**，在一个独立 netns 里（实测：cilium-health-responder
进程持有 netns，里面有一根叫 `cilium` 的网卡持 `10.244.0.205/32`——本节点的
health 端点 IP）。

**作用**：cilium-health 每节点起一个 responder，从该 netns 向**其他节点**的
健康端点发探测包，测节点间连通性（`cilium-health status` 的 `6/6 reachable`
就是它）。替代 Calico 时代的健康检查机制。

**举例**：m01 的 responder 从 `10.244.0.205` 探测 worker01 的健康端点：

```text
cilium(health netns) → if6 → lxc_health → 宿主机路由 → eth0 → 对端节点
对端回包 → 路由 → lxc_health → if6 → cilium → responder 记录 RTT
```

`link-netnsid 0` 表示对端在 netnsid 0（宿主机）——宿主机侧 veth 的标准标志。

---

## 四、`lxcbbd68a6e26a9@if8`（一个 Pod 的 veth）

```text
9: lxcbbd68a6e26a9@if8: ... link-netns cni-33f9d90b-fbbc-32a3-ed48-6bfe5e55f7bc
```

逐字段拆解：

| 字段 | 含义 |
|---|---|
| `lxc` 前缀 | Cilium 的 veth 命名（Calico 叫 `cali`） |
| `bbd68a6e26a9` | **容器 ID 前 12 位**——可反查 Pod |
| `@if8` | 对端 ifindex 8，在 **Pod netns** 里（不在宿主机） |
| `link-netns cni-33f9d90b…` | 对端 netns 名 = **Pod UID**（`ip netns list` 里的 `cni-xxx`） |
| `qlen 1000` | 发送队列长度，veth 默认 |
| MTU 1500 | native routing 无隧道开销（Calico IPIP 时代 1480） |

Pod 内那侧（在 `cni-33f9d90b` netns 里）看到 `eth0`，IP 即 Pod IP。

**反查 Pod**：

```bash
kubectl get pods -A -o jsonpath='{range .items[*]}{.metadata.uid}{"\t"}{.metadata.name}{"\t"}{.status.podIP}{"\n"}{end}' | grep <UID后缀>
```

**举例**（Pod `10.244.0.141` 访问另一节点 Pod）：

```text
Pod netns: eth0(10.244.0.141) → if8
宿主机: lxcbbd68a6e26a9 → 宿主机路由 → cilium_host
  → BPF：查 ipcache，10.244.x 在远端 → native routing → eth0 发出
```

这根 veth 的宿主机侧挂着 BPF 程序：`cil_from_netdev-lxc*`（ingress：来自
Pod 的包做策略）/ `cil_to_netdev-lxc*`（egress：发往 Pod 的包做 REVNAT/DNAT
投递）。`cilium-dbg endpoint list` 每个 endpoint 对应一根这样的 lxc veth。

---

## 五、`lxc855c1bda2dca@if10`（另一个 Pod，同上）

结构完全一样，只是另一个 Pod（UID `cni-3d0399ae…`）。**每个 Pod 一对**，
所以：

```bash
ip -br a | grep -c ^lxc    # 本节点 Pod 数 + 1（health 那根）
```

---

## 六、速查命令

```bash
# 这根 lxc 是哪个 Pod？
kubectl get pods -A -o jsonpath='{range .items[*]}{.metadata.uid}{"\t"}{.metadata.name}{"\t"}{.status.podIP}{"\n"}{end}' | grep <UID后缀>

# Pod netns 里长什么样（eth0 + 路由）
ip netns exec cni-33f9d90b-fbbc-32a3-ed48-6bfe5e55f7bc ip -br a

# /32 是谁分的、节点 PodCIDR
cilium-dbg status | grep IPAM

# 健康端点与连通性
cilium-health status

# 对端在哪个 netns（netnsid ↔ inode）
lsns -t net
ip netns list
```

一句话：**`cilium_host` 是宿主机与 Pod 世界的门（持 /32、挂路由锚点、BPF 主机
路由在此决策）；`cilium_net` 是它的管道对端；`lxc_health` 专供 cilium-health
探测；每根 `lxc<podId>` 是一个 Pod 的宿主机侧网卡，对端在 Pod netns 里，
用容器 ID 和 Pod UID 可反查。**
