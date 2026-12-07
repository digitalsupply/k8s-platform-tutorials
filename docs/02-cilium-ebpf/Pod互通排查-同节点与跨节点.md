# Pod 互通排查：同节点与跨节点

> 以当前集群（Kubernetes `v1.35.9`、Cilium `1.20.4`、native routing、KPR）为例，
> 把 “Pod 不通” 分成 **同节点** 和 **跨节点** 两条路径，给出按现场顺序执行的排查清单。
>
> 核心结论：
>
> - 同节点 Pod 流量 **不出 `eth0`**，走 `lxc*` veth + `cilium_host` + BPF；
> - 跨节点 Pod 流量才走 `eth0` 和 underlay；
> - 同节点不通，先别查交换机；跨节点不通，先看路由和 underlay。
>
> 文中 IP、endpoint id、veth 名是 2026-12-07 在 `master01` 上的实测值，
> Pod 重建后会变；“先看哪一层”的顺序不变。

---

## 目录

1. [一、先判断范围](#一先判断范围)
2. [二、同节点路径](#二同节点路径)
3. [三、同节点排查步骤](#三同节点排查步骤)
4. [四、同节点判读表](#四同节点判读表)
5. [五、跨节点路径](#五跨节点路径)
6. [六、跨节点排查步骤](#六跨节点排查步骤)
7. [七、跨节点判读表](#七跨节点判读表)
8. [八、命令清单](#八命令清单)
9. [九、本集群基线](#九本集群基线)
10. [十、常见误区](#十常见误区)

---

## 一、先判断范围

先回答四个问题：

| 问题 | 意义 |
|---|---|
| 同节点 Pod 通不通？ | 同节点通、跨节点不通 → 优先查路由/underlay |
| 是所有节点都不通，还是个别节点？ | 个别节点 → 查该节点 Cilium agent / 路由 / 防火墙 |
| 是 Pod IP 不通，还是 Service/DNS 不通？ | Pod IP 通、Service 不通 → 查 EndpointSlice/KPR，不是 Pod 网络 |
| 单向不通还是双向不通？ | 单向 → 重点查回程路由和目的端策略 |

判断树：

```text
Pod IP 直接通吗？
├─ 不通
│   ├─ 同节点也不通 → 源/目标 Pod、Cilium endpoint、策略
│   └─ 同节点通、跨节点不通 → 路由 / underlay / MTU / 策略
└─ 通
    ├─ Service 不通 → EndpointSlice、kube-proxy/Cilium Service
    └─ DNS 不通 → CoreDNS、53 端口策略
```

> ICMP 可能被 NetworkPolicy 单独禁掉，**不要只凭 ping 判断**；优先测实际 TCP 端口。

测试优先用实际端口：

```bash
kubectl -n <ns> debug -it <src-pod> \
  --image=nicolaka/netshoot --target=<src-pod> -- \
  nc -vz -w 3 <dst-pod-ip> <port>
```

以及记录两端信息：

```bash
kubectl -n <ns> get pod <src-pod> <dst-pod> -o wide
```

重点：

- 源/目标 Pod IP；
- 源/目标节点；
- 是否 `hostNetwork`（hostNetwork Pod 用的是节点 IP，不是 PodCIDR）；
- 是否 `Running/Ready`。

---

## 二、同节点路径

同节点 Pod 到 Pod **不出 `eth0`**。

本集群实测：

```bash
kubectl -n kube-system exec cilium-dcc79 -- ip route get 10.244.1.97
```

输出：

```text
10.244.1.97 dev cilium_host src 10.244.1.19
```

同节点目标不是 `via 节点IP`，而是直接进 `cilium_host`。

Pod 里的默认网关也是 `cilium_host`：

```text
alloy Pod /proc/net/route:
default via 10.244.1.19 dev eth0
```

路径大致是：

```text
Pod A eth0
   │ veth
   ▼
host lxcXXXX
   │ TC/BPF
   ▼
cilium_host / BPF redirect
   │
   ▼
host lxcYYYY
   │ veth
   ▼
Pod B eth0
```

本集群对应关系：

| Pod | IP | endpoint id | host veth | ifindex |
|---|---|---|---|---|
| alloy | `10.244.1.109` | 821 | `lxc50e48de0fed1` | 9 |
| coredns | `10.244.1.97` | 505 | `lxc5c8da63e310b` | 11 |

`cilium-dbg bpf endpoint list` 的实际输出：

```text
10.244.1.97:0    id=505   sec_id=10724 ifindex=11 mac=6E:98:3A:72:37:E6 nodemac=92:D4:53:4F:A9:3E
10.244.1.109:0   id=821   sec_id=7817  ifindex=9  mac=36:EB:D9:0F:43:0F nodemac=4A:75:E0:F8:A1:78
```

`ifindex` 正好对应：

```text
9  -> lxc50e48de0fed1
11 -> lxc5c8da63e310b
```

这是同节点排查最有用的“账本”。

---

## 三、同节点排查步骤

### 第 0 步：确认范围

| 问题 | 意义 |
|---|---|
| 同节点所有 Pod 都不通，还是只有这一对？ | 全部 → 节点级；单对 → 策略/端口/应用 |
| 双向都不通，还是单向？ | 单向 → 回程/策略/监听 |
| ICMP 不通，TCP 通不通？ | ICMP 可能被策略单独禁 |
| 新连接不通，老连接还活着吗？ | 老连接通 → conntrack 残留 |

### 第 1 步：确认两个 Pod 都在同一节点且 Ready

```bash
kubectl -n <ns> get pod <src-pod> <dst-pod> -o wide
```

重点：

- `READY` 是否 `1/1`；
- `NODE` 是否同一个；
- `IP` 是否是预期值；
- 是否 `hostNetwork`。

### 第 2 步：看本节点 endpoint 是否都在

```bash
CILIUM=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=<node> -o jsonpath='{.items[0].metadata.name}')

kubectl -n kube-system exec "$CILIUM" -- cilium-dbg endpoint list
```

本集群健康时：

```text
505   Disabled  Disabled  10724  10.244.1.97   ready
821   Disabled  Disabled  7817   10.244.1.109  ready
```

重点：

- 目标 Pod 是否**在本节点 endpoint list 里**；
- `STATUS` 是否 `ready`；
- `IDENTITY` 是否正常；
- `POLICY (ingress/egress)` 是否开启。

如果目标 Pod 不在这里：

- Pod 可能不在这个节点；
- 或 CNI 没给它建 endpoint；
- 或 agent 有问题。

### 第 3 步：看 endpoint 详情

```bash
kubectl -n kube-system exec "$CILIUM" -- cilium-dbg endpoint get <id>
```

重点字段：

```text
state: ready
policy: OK
interface-name: lxc...
interface-index: 11
mac / host-mac
policy-enabled: none / ingress / egress / both
```

健康检查：

```bash
kubectl -n kube-system exec "$CILIUM" -- cilium-dbg endpoint health <id>
```

实际输出：

```text
Overall Health:   OK
BPF Health:       OK
Policy Health:    OK
Connected:        yes
```

如果这里已经 `KO`，基本就是该 endpoint 的 BPF/策略问题。

### 第 4 步：看 host veth

```bash
kubectl -n kube-system exec "$CILIUM" -- \
  sh -c 'ip -br link | grep lxc'
```

本集群：

```text
lxc50e48de0fed1@if8   UP
lxc5c8da63e310b@if10  UP
```

检查：

```bash
kubectl -n kube-system exec "$CILIUM" -- \
  ip -d link show lxc5c8da63e310b
```

重点：

- `state UP`；
- `MTU 1500`；
- 对端 `@ifXX` 是否和 Pod 内 `eth0@ifXX` 对上；
- 是否有 drops/errors。

Pod 内看：

```bash
kubectl -n <ns> exec <pod> -- sh -c \
  'cat /sys/class/net/eth0/iflink; cat /sys/class/net/eth0/mtu'
```

`iflink` 就是 host 侧 veth 的 ifindex。

### 第 5 步：看主机路由

```bash
kubectl -n kube-system exec "$CILIUM" -- ip route get <dst-pod-ip>
```

同节点正确结果：

```text
10.244.1.97 dev cilium_host src 10.244.1.19
```

如果变成：

```text
10.244.1.97 via 10.0.0.x dev eth0
```

说明：

- 路由被旧 CNI/旧节点信息污染；
- 或 Pod IP 被误判为远端；
- 或 IPAM 冲突。

同节点流量本不该出 `eth0`。

### 第 6 步：看 BPF drop / trace

一边开 monitor：

```bash
kubectl -n kube-system exec "$CILIUM" -- \
  cilium-dbg monitor --type drop --related-to <src-endpoint-id>
```

另一边发起请求：

```bash
kubectl -n <ns> exec <src-pod> -- \
  nc -vz -w 3 <dst-pod-ip> <port>
```

常见 drop 原因：

| drop 原因 | 含义 |
|---|---|
| `Policy denied` | 策略拒绝 |
| `Invalid source` | 源地址校验/rp_filter |
| `Stale or invalid connection` | conntrack 残留 |
| `MTU exceeded` | MTU 问题 |
| `No route to host` | 路由/邻居 |
| `Service backend not found` | Service 无后端 |

再看 trace：

```bash
kubectl -n kube-system exec "$CILIUM" -- \
  cilium-dbg monitor --type trace --related-to <src-endpoint-id>
```

trace 能看到包从哪个 endpoint 进、到哪个 endpoint 出、verdict 是什么。

### 第 7 步：看策略

```bash
kubectl get networkpolicy -A
kubectl get ciliumnetworkpolicy -A
kubectl get ciliumclusterwidenetworkpolicy
```

本集群当前：

```text
No resources found
```

别的集群要重点看：

- egress 和 ingress 是**分别**生效的；
- 源端放行、目标端没放行，照样不通；
- `namespaceSelector`、`podSelector` 组合容易写错；
- ICMP 和 TCP 可能是不同规则；
- DNS 53 没放行，会表现成“Service 名解析不了”。

### 第 8 步：看 conntrack

```bash
kubectl -n kube-system exec "$CILIUM" -- \
  cilium-dbg bpf ct list | grep -E '<src-ip>|<dst-ip>'
```

处理思路：

- 换一个源端口重试；
- 必要时清对应 conntrack 条目（生产慎用）；
- 确认不是 NAT/端口复用问题。

### 第 9 步：进 Pod netns 看 Pod 自己

Pod 内可能有自己的 iptables/路由/监听问题：

```bash
CID=$(kubectl -n <ns> get pod <pod> -o jsonpath='{.status.containerStatuses[0].containerID}' | sed 's#.*://##')
NSPID=$(crictl inspect "$CID" | jq -r '.info.pid')
nsenter -t "$NSPID" -n -- ip addr
nsenter -t "$NSPID" -n -- ip route
nsenter -t "$NSPID" -n -- ss -lntp
nsenter -t "$NSPID" -n -- iptables -t nat -S
```

重点：

- 目标端口有没有 `LISTEN`；
- 监听地址是 `0.0.0.0` 还是 `127.0.0.1`；
- Pod 内有没有异常 iptables；
- Pod 的默认路由是否指向 `cilium_host`。

### 第 10 步：看 agent 日志和状态

```bash
kubectl -n kube-system exec "$CILIUM" -- cilium-dbg status --verbose
kubectl -n kube-system logs "$CILIUM" -c cilium-agent --tail=200
```

重点：

- `Cilium: Ok`；
- `Controller Status: 24/24 healthy`；
- endpoint regeneration 是否失败；
- 是否有 `Unable to regenerate endpoint`、`BPF map` 相关错误。

---

## 四、同节点判读表

| 现象 | 大概率原因 | 先查 |
|---|---|---|
| 两个 Pod 都不 Ready | Pod 自身/探针 | `kubectl describe pod` |
| endpoint 不在列表 | CNI 未建 endpoint | agent 日志、Pod 事件 |
| endpoint `not-ready` | regeneration/策略失败 | `endpoint get`、`endpoint log` |
| endpoint ready，但 ping 不通 | 策略/BPF | `monitor --type drop` |
| ping 不通，TCP 通 | ICMP 被策略禁 | 正常现象，别慌 |
| 小包通，大包卡 | MTU | `ping -M do -s` |
| 新连接不通，老连接通 | conntrack 残留 | `bpf ct list` |
| 只有某端口不通 | 应用没监听/targetPort | Pod 内 `ss -lntp` |
| 只有某 namespace 不通 | NetworkPolicy | `get networkpolicy -A` |
| 请求出去没回包 | 目标 Pod 路由/监听 | 目标 netns、`tcpdump -ni any` |
| 时通时不通 | IP 冲突/arp/conntrack | `ipcache`、`arping`、`ct list` |

---

## 五、跨节点路径

跨节点 Pod 流量才走 `eth0` 和 underlay：

```text
Pod A eth0
   │ veth
   ▼
host lxcXXXX
   │ BPF/路由
   ▼
eth0 (src=节点 A IP)
   │ underlay：节点 A -> 节点 B
   ▼
节点 B eth0
   │ BPF/路由
   ▼
host lxcYYYY
   │ veth
   ▼
Pod B eth0
```

本集群实测：

```bash
kubectl -n kube-system exec cilium-dcc79 -- ip route get 10.244.0.96
```

```text
10.244.0.96 via 10.0.0.61 dev eth0 src 10.0.0.121
```

远端 PodCIDR 路由：

```text
10.244.0.0/24 via 10.0.0.61  dev eth0
10.244.2.0/24 via 10.0.0.120 dev eth0
10.244.3.0/24 via 10.0.0.122 dev eth0
10.244.4.0/24 via 10.0.0.123 dev eth0
10.244.5.0/24 via 10.0.0.124 dev eth0
```

Cilium node 映射：

```text
home/m01       10.0.0.61    10.244.0.0/24
home/master01  10.0.0.121   10.244.1.0/24
home/master02  10.0.0.120   10.244.2.0/24
home/worker01  10.0.0.122   10.244.3.0/24
home/worker02  10.0.0.123   10.244.4.0/24
home/worker03  10.0.0.124   10.244.5.0/24
```

---

## 六、跨节点排查步骤

### 第 1 步：两端 Cilium 健康

```bash
SRC_CILIUM=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=<src-node> -o jsonpath='{.items[0].metadata.name}')

DST_CILIUM=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=<dst-node> -o jsonpath='{.items[0].metadata.name}')
```

两端都看：

```bash
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-dbg status --verbose
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-health status
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-dbg node list
```

本集群健康时：

```text
Cilium:          Ok
Cluster health:  6/6 reachable
Routing:         Network: Native   Host: BPF
```

如果 `Cluster health` 少了一个节点，先查那个节点的 Cilium agent 和节点网络。

### 第 2 步：源节点到目标 Pod 的路由

```bash
kubectl -n kube-system exec "$SRC_CILIUM" -- ip route get <dst-pod-ip>
```

正确结果应该指向**目标节点 IP**：

```text
10.244.0.96 via 10.0.0.61 dev eth0 src 10.0.0.121
```

重点判断：

- 是否指向目标节点 IP；
- 是否有 `!`、`unreachable`、`prohibit`；
- 是否指向旧节点/错误节点；
- 本机 PodCIDR 是否指向 `cilium_host`。

### 第 3 步：目标节点回程路由

```bash
kubectl -n kube-system exec "$DST_CILIUM" -- \
  ip route get <src-pod-ip>
```

**只有去程、没有回程**，表现通常就是“请求发出去了，但没有响应”。

### 第 4 步：Cilium 是否认识目标 Pod

```bash
kubectl -n kube-system exec "$SRC_CILIUM" -- \
  cilium-dbg bpf ipcache list | grep '<dst-pod-ip>'
```

本集群：

```text
10.244.0.96/32  identity=10724  tunnelendpoint=10.0.0.61  flags=hastunnel
```

这里 `tunnelendpoint=10.0.0.61` 只表示“目标 Pod 归属 m01”，
不代表在打隧道；当前是 native routing。

再看目标节点 endpoint：

```bash
kubectl -n kube-system exec "$DST_CILIUM" -- cilium-dbg endpoint list
```

注意：

- 源节点 `endpoint list` 只列**本节点**的 endpoint；
- 远端 Pod 不在源节点 endpoint list 里，只在 ipcache 里；
- 目标节点上应该能看到目标 Pod 的 endpoint，状态 `ready`。

### 第 5 步：underlay 先通

在源节点/主机上：

```bash
ping -c 3 <dst-node-ip>
ip route get <dst-node-ip>
ip neigh show <dst-node-ip>
```

如果节点 IP 都不通：

- underlay 路由/交换机/VLAN；
- 防火墙/安全组；
- ARP/NDP；
- 云上安全组是否放行节点间流量。

如果节点 IP 通，但 Pod IP 不通：

- PodCIDR 路由没有覆盖；
- 防火墙没放行 PodCIDR；
- CNI/策略/MTU。

> Cilium agent 镜像里通常没有 `ping`/`tcpdump`，这些命令在节点主机上执行，
> 或用 `nicolaka/netshoot` 临时 Pod。

### 第 6 步：MTU

native routing 通常 MTU 1500；overlay 会小一些：

- VXLAN：通常 1450；
- IPIP：通常 1480。

测试：

```bash
ping -M do -s 1472 -c 2 <dst-pod-ip>
ping -M do -s 1400 -c 2 <dst-pod-ip>
```

现象：

- 小包通、大包不通；
- TCP 握手能成，但 TLS/大响应卡住；
- `curl` 小接口正常，传文件卡死。

这类优先怀疑 **MTU 黑洞**。

### 第 7 步：防火墙/安全组

native routing：

- 放行 PodCIDR（本集群 `10.244.0.0/16`）；
- 放行节点间必要协议。

tunnel：

- Cilium VXLAN：UDP `8472`；
- Calico VXLAN：UDP `4789`；
- IPIP：IP protocol `4`；
- Geneve：UDP `6081`；
- WireGuard：UDP `51871`（如果启用）。

如果只放了节点 IP、没放 PodCIDR，跨节点 Pod 就会不通。

### 第 8 步：Cilium drop / policy

在源节点和目标节点都开：

```bash
kubectl -n kube-system exec "$SRC_CILIUM" -- \
  cilium-dbg monitor --type drop

kubectl -n kube-system exec "$DST_CILIUM" -- \
  cilium-dbg monitor --type drop
```

同时发起测试。常见 drop：

| drop 原因 | 优先排查 |
|---|---|
| `Policy denied` | NetworkPolicy / CiliumNetworkPolicy |
| `No route to host` | 主机路由 / underlay |
| `MTU exceeded` | MTU / 封装 |
| `Invalid source` | rp_filter / 源地址校验 |
| `Stale or invalid connection` | conntrack / 重启后旧连接 |

策略 verdict：

```bash
kubectl -n kube-system exec "$SRC_CILIUM" -- \
  cilium-dbg monitor --type policy-verdict
```

### 第 9 步：抓包

在源节点和目标节点同时抓：

```bash
# 源节点
tcpdump -ni eth0 host <dst-pod-ip>

# 目标节点
tcpdump -ni eth0 host <src-pod-ip>
```

判断：

| 现象 | 结论 |
|---|---|
| 源节点有包发出，目标节点没收到 | underlay/防火墙/路由 |
| 目标节点收到，但没有回包 | 目标路由/策略/应用没监听 |
| 目标节点回包，源节点没收到 | 回程路由/防火墙 |
| 两边都有包，但 TCP 重传/卡住 | MTU、conntrack、应用 |
| 只有 SYN，没有 SYN-ACK | 目标端口/策略/路由 |

也可以抓 `cilium_host`、`lxc*`：

```bash
tcpdump -ni any host <dst-pod-ip>
```

但优先看 `eth0`，先确认包有没有跨节点。

### 第 10 步：Calico + kube-proxy 环境

跨节点 Pod-to-Pod **不经过 kube-proxy**。kube-proxy 只负责 Service VIP，
Pod 到 Pod 是 Calico 的路由。

所以排查重点是 Calico：

```bash
calicoctl node status
ip route show
ip link show tunl0
ip link show vxlan.calico
bird cli show protocols
```

重点：

- BGP peer 是否 Established；
- 远端 PodCIDR 是否有路由；
- IPIP 协议 4 / VXLAN UDP 4789 是否被防火墙放行；
- `tunl0` / `vxlan.calico` 是否 UP；
- MTU 是否匹配。

如果 Pod IP 直接通、只有 Service 不通，才去看 kube-proxy：

```bash
iptables-save -t nat | grep -E 'KUBE-SERVICES|KUBE-SVC|KUBE-SEP'
ipvsadm -Ln
```

---

## 七、跨节点判读表

| 根因 | 典型现象 |
|---|---|
| 远端 PodCIDR 路由缺失 | 同节点通，跨节点不通 |
| 回程路由缺失 | 请求发出，没响应；单向不通 |
| 防火墙/安全组没放行 PodCIDR | 节点通，Pod 不通 |
| 隧道端口被挡 | VXLAN/IPIP 跨节点全挂 |
| MTU 不匹配 | 小包通，大包/TLS 卡住 |
| NetworkPolicy | 同节点可能通，跨节点目标端拒绝 |
| Cilium agent 异常 | 该节点 Pod 全部异常，`Cluster health` 下降 |
| endpoint not ready | 目标 Pod 有 IP，但数据面没有 ready endpoint |
| IPAM 冲突/重复 IP | 个别 Pod 时通时不通 |
| rp_filter / FORWARD drop | 包到节点但被内核丢 |
| CNI 迁移残留 | 新旧路由/接口/iptables 混杂 |
| 节点 NotReady | 该节点所有 Pod 不可达 |

---

## 八、命令清单

```bash
# ===== 0. 基本信息 =====
kubectl -n <ns> get pod <src> <dst> -o wide

# ===== 1. 两端 Cilium =====
SRC_CILIUM=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=<src-node> -o jsonpath='{.items[0].metadata.name}')
DST_CILIUM=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=<dst-node> -o jsonpath='{.items[0].metadata.name}')

kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-dbg status --verbose
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-health status
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-dbg node list

# ===== 2. 去程/回程路由 =====
kubectl -n kube-system exec "$SRC_CILIUM" -- ip route get <dst-pod-ip>
kubectl -n kube-system exec "$DST_CILIUM" -- ip route get <src-pod-ip>

# ===== 3. ipcache / endpoint =====
kubectl -n kube-system exec "$SRC_CILIUM" -- \
  cilium-dbg bpf ipcache list | grep '<dst-pod-ip>'

kubectl -n kube-system exec "$DST_CILIUM" -- cilium-dbg endpoint list
kubectl -n kube-system exec "$DST_CILIUM" -- cilium-dbg endpoint get <id>
kubectl -n kube-system exec "$DST_CILIUM" -- cilium-dbg endpoint health <id>

# ===== 4. drop / trace =====
kubectl -n kube-system exec "$SRC_CILIUM" -- cilium-dbg monitor --type drop
kubectl -n kube-system exec "$SRC_CILIUM" -- \
  cilium-dbg monitor --type trace --related-to <id>

# ===== 5. underlay / MTU =====
ping -c 3 <dst-node-ip>
ip route get <dst-node-ip>
ip neigh show <dst-node-ip>
ping -M do -s 1472 -c 2 <dst-pod-ip>

# ===== 6. 抓包 =====
tcpdump -ni eth0 host <dst-pod-ip>
tcpdump -ni eth0 host <src-pod-ip>

# ===== 7. 策略 =====
kubectl get networkpolicy -A
kubectl get ciliumnetworkpolicy -A
```

---

## 九、本集群基线

健康时，`master01` 上看 `m01` 上的 `10.244.0.96`：

```text
10.244.0.96 via 10.0.0.61 dev eth0 src 10.0.0.121
```

Cilium node 映射：

```text
home/m01       10.0.0.61    10.244.0.0/24
home/master01  10.0.0.121   10.244.1.0/24
```

健康时 `cilium-health status`：

```text
Cluster health: 6/6 reachable
```

同节点 `10.244.1.97`（coredns）：

```text
10.244.1.97 dev cilium_host src 10.244.1.19
```

实际跨节点流也能在 monitor 里看到：

```text
10.244.1.109:37476 -> 10.244.0.96:53 udp
```

---

## 十、常见误区

### 误区一：同节点不通还去查交换机

同节点 Pod 流量不出 `eth0`，交换机/防火墙/underlay 基本无关。

### 误区二：只看 ping

ICMP 可能被策略单独禁掉，但 TCP 是通的。**以实际业务端口为准**。

### 误区三：跨节点不通就重启 Cilium

先看路由和 `cilium-health`，再决定是否重启。重启会清 conntrack、打断现有连接。

### 误区四：把 `tunnelendpoint` 当成“正在打隧道”

native routing 下这个字段只表示归属节点。判断模式看 `Routing: Network:`。

### 误区五：以为 kube-proxy 参与 Pod-to-Pod

kube-proxy 只负责 Service VIP；Pod 到 Pod 是 CNI 路由。

---

## 相关文档

- [underlay 与 Cilium native routing / tunnel 的区别](underlay-native-routing-tunnel解析.md)
- [Pod 地址、hostNetwork 与 cilium_host router / health 解析](Pod地址-hostNetwork-cilium_host-router-health解析.md)
- [`ip a` 输出解读：cilium_host / cilium_net / lxc*](notes/ip-a-output-node-interfaces.md)
- [07 · Service 不通排查](../07-networking/12-service-dns-endpoint-troubleshooting.md)
- [07 · 网络故障排查](../07-networking/10-network-troubleshooting.md)
