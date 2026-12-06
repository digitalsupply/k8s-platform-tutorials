# Pod 地址、hostNetwork 与 cilium_host router / health 解析

> 以 `master01` 为例，讲清三个最容易混的点：
>
> 1. 为什么有些 Pod 显示 `10.0.0.121`，而不是 `10.244.1.x`；
> 2. `cilium_host` 上的 `10.244.1.19` 是不是 Pod 的“网络出口”；
> 3. `health` endpoint 是干什么的，为什么它也占一个 Pod 网段地址。
>
> 实测环境：kubeadm Kubernetes `v1.35.9`，Cilium `1.20.4`，
> `KubeProxyReplacement=True`、`Host Routing: BPF`、`BPF masquerade`、`native routing`，
> IPAM 为 Kubernetes IPAM（每节点 `/24`）。
>
> 文中 IP 是 2026-12-06 在 `master01` 上的实测值，Pod/节点重建后具体地址会变；
> “谁和谁同网段、谁是网关、hostNetwork 走哪张网”这些结论不变。

---

## 目录

1. [一、先把 master01 的地址分层看清楚](#一先把-master01-的地址分层看清楚)
2. [二、查看某节点 Pod IP 的几种方法](#二查看某节点-pod-ip-的几种方法)
3. [三、为什么有些 Pod 是 10.0.0.121](#三为什么有些-pod-是-1000121)
4. [四、hostNetwork 到底是什么](#四hostnetwork-到底是什么)
5. [五、10.244.1.19 是不是 Pod 的出口](#五10244119-是不是-pod-的出口)
6. [六、health endpoint 是干什么的](#六health-endpoint-是干什么的)
7. [七、边界与常见误区](#七边界与常见误区)
8. [八、速查命令](#八速查命令)
9. [九、一句话总结](#九一句话总结)
10. [十、附：Pod 网络类型全景](#十附pod-网络类型全景)

---

## 一、先把 master01 的地址分层看清楚

`master01` 上同时存在两套地址：

```text
节点网络（underlay）
  eth0 / InternalIP              10.0.0.121
  网段                            10.0.0.0/24

Pod 网络（Cilium）
  节点 PodCIDR                    10.244.1.0/24
  cilium_host（router）           10.244.1.19/32
  coredns Pod                     10.244.1.97
  alloy Pod                       10.244.1.109
  health endpoint                 10.244.1.79
```

判断一个地址属于哪一层，最简单的办法：

- `10.0.0.x`：节点 underlay 地址；
- `10.244.x.x`：Cilium 的 Pod 地址；
- `cilium_host` 的地址虽然显示 `/32`，但它仍然是从该节点 PodCIDR 里分配的；
- 真正的 Pod 网段看 `Node.spec.podCIDR`、`CiliumNode.spec.ipam.podCIDRs`，
  或者 `cilium-dbg node list` 的 `Endpoint CIDR`。

---

## 二、查看某节点 Pod IP 的几种方法

以下命令都以 `master01` 为例。

### 2.1 最简单：`kubectl get pods -o wide`

```bash
kubectl get pods -A -o wide --field-selector spec.nodeName=master01
```

本环境输出节选：

```text
NAMESPACE     NAME                                        IP             NODE
kube-system   cilium-dcc79                                10.0.0.121     master01
kube-system   cilium-operator-97769cbd-9xxkc              10.0.0.121     master01
kube-system   coredns-7cf8c6b4bd-tb7kr                    10.244.1.97    master01
kube-system   etcd-master01                               10.0.0.121     master01
kube-system   kube-apiserver-master01                     10.0.0.121     master01
kube-system   kube-controller-manager-master01            10.0.0.121     master01
kube-system   kube-scheduler-master01                     10.0.0.121     master01
kube-system   kube-vip-ds-sxp4p                           10.0.0.121     master01
logging       alloy-b7c77                                 10.244.1.109   master01
monitoring    prometheus-prometheus-node-exporter-vm6v5   10.0.0.121     master01
```

这里已经能看出两类：

- `10.244.1.x`：普通 Pod，走 Cilium Pod 网络；
- `10.0.0.121`：`hostNetwork` Pod，直接使用节点 IP。

如果想明确标出 `hostNetwork`：

```bash
kubectl get pods -A \
  -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name,IP:.status.podIP,HOSTNETWORK:.spec.hostNetwork,NODE:.spec.nodeName' \
  --field-selector spec.nodeName=master01
```

### 2.2 用 CiliumEndpoint（CEP）

CEP 只包含 Cilium 管理的普通 Pod endpoint，不含 `hostNetwork` Pod，因此更适合回答
“这个节点上有哪些 Cilium Pod IP”。

注意：在这个版本里，`CiliumEndpoint.status.networking.node` 存的是**节点 IP**，
不是节点名。所以过滤时要用节点 InternalIP：

```bash
NODE=master01

NODE_IP=$(kubectl get node "$NODE" \
  -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')

kubectl get cep -A -o json | jq -r --arg ip "$NODE_IP" '
  .items[]
  | select(.status.networking.node == $ip)
  | [.metadata.namespace, .metadata.name, (.status.networking.addressing[]?.ipv4 // "-")]
  | @tsv'
```

本环境输出：

```text
kube-system    coredns-7cf8c6b4bd-tb7kr    10.244.1.97
logging        alloy-b7c77                10.244.1.109
```

也可以用 `-o wide` 快速看所有 CEP 的 IPv4，再按 PodCIDR 过滤：

```bash
kubectl get cep -A -o wide | grep '10\.244\.1\.'
```

### 2.3 在 Cilium agent 里看本节点 IPAM 分配

这是最直观的方式，能一次看到 router、health 和普通 Pod：

```bash
CILIUM_POD=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=master01 \
  -o jsonpath='{.items[0].metadata.name}')

kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg status --verbose \
  | sed -n '/^IPAM:/,/^IPv4 BIG TCP:/p'
```

本环境输出：

```text
IPAM:                   IPv4: 4/254 allocated from 10.244.1.0/24,
Allocated addresses:
  10.244.1.109 (logging/alloy-b7c77)
  10.244.1.19 (router)
  10.244.1.79 (health)
  10.244.1.97 (kube-system/coredns-7cf8c6b4bd-tb7kr)
```

其中：

- `10.244.1.19 (router)`：`cilium_host` 的 router 地址；
- `10.244.1.79 (health)`：Cilium health endpoint；
- 其余是普通 Pod。

### 2.4 看节点 PodCIDR 和 `cilium_host`

```bash
# Kubernetes 视角
kubectl get node master01 -o jsonpath='{.spec.podCIDR}{"\n"}'
# 10.244.1.0/24

# Cilium 视角（更推荐，CiliumNode 是 Cilium IPAM 的权威对象）
kubectl get ciliumnode master01 -o json | jq -r '
  "podCIDRs: \(.spec.ipam.podCIDRs | join(","))",
  "CiliumInternalIP: \([.spec.addresses[] | select(.type=="CiliumInternalIP") | .ip] | join(","))"'
```

本环境输出：

```text
podCIDRs: 10.244.1.0/24
CiliumInternalIP: 10.244.1.19
```

`CiliumInternalIP` 就是 `cilium_host` 的地址。

然后直接在节点网络命名空间看接口和路由：

```bash
kubectl -n kube-system exec "$CILIUM_POD" -- ip -br addr show cilium_host
kubectl -n kube-system exec "$CILIUM_POD" -- ip route show | grep 10.244.1.
```

本环境输出：

```text
cilium_host@cilium_net UP    10.244.1.19/32

10.244.1.0/24 via 10.244.1.19 dev cilium_host proto kernel src 10.244.1.19
10.244.1.19 dev cilium_host proto kernel scope link
```

注意：

- `cilium_host@cilium_net` 是一对 veth，`@` 后面只是 peer 名称；
- 有 IP 的是 `cilium_host`，`cilium_net` 本身没有地址；
- `10.244.1.19/32` 不是网段，真正的网段是 `10.244.1.0/24`；
- 本环境 router 不是常见的 `.1`，而是 `.19`。具体值由 Cilium 分配，不要写死。

### 2.5 看所有节点的 PodCIDR

```bash
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg node list
```

本环境输出：

```text
Name            IPv4 Address   Endpoint CIDR   ...
home/m01        10.0.0.61      10.244.0.0/24
home/master01   10.0.0.121     10.244.1.0/24   ... local
home/master02   10.0.0.120     10.244.2.0/24
home/worker01   10.0.0.122     10.244.3.0/24
home/worker02   10.0.0.123     10.244.4.0/24
home/worker03   10.0.0.124     10.244.5.0/24
```

`Endpoint CIDR` 就是每个节点的 Pod 网段，`local` 表示当前 agent 所在节点。

---

## 三、为什么有些 Pod 是 10.0.0.121

因为它们是 `hostNetwork` Pod。

`10.0.0.121` 是 `master01` 节点自身的 InternalIP，不是 Cilium 从 PodCIDR 分配的地址。

`master01` 上的实际情况：

| Pod | IP | `hostNetwork` | 说明 |
|---|---|---|---|
| `cilium-dcc79` | 10.0.0.121 | `true` | Cilium agent，需要管理宿主网络、BPF、路由 |
| `cilium-operator-...` | 10.0.0.121 | `true` | 这套安装把 operator 也设成了 hostNetwork |
| `etcd-master01` | 10.0.0.121 | `true` | 控制面静态 Pod，直接使用宿主端口 |
| `kube-apiserver-master01` | 10.0.0.121 | `true` | 控制面静态 Pod |
| `kube-controller-manager-master01` | 10.0.0.121 | `true` | 控制面静态 Pod |
| `kube-scheduler-master01` | 10.0.0.121 | `true` | 控制面静态 Pod |
| `kube-vip-ds-...` | 10.0.0.121 | `true` | 需要在宿主上宣告/绑定 VIP |
| `node-exporter-...` | 10.0.0.121 | `true` | 采集节点指标，使用节点网络 |
| `coredns-...` | 10.244.1.97 | `false` | 普通 Pod，走 Cilium Pod 网络 |
| `alloy-...` | 10.244.1.109 | `false` | 虽然是 DaemonSet，但走 Pod 网络 |

两个容易误解的点：

1. **多个 Pod 显示同一个 `10.0.0.121` 是正常的**  
   因为它们共享节点网络命名空间，IP 是节点的，不是每个 Pod 各有一个。

2. **DaemonSet 不等于 hostNetwork**  
   `alloy` 也是 DaemonSet，但 `hostNetwork=false`，所以它有独立的 Pod IP `10.244.1.109`。  
   是否使用宿主网络，只看 Pod 模板里的 `hostNetwork`。

查看某个 Pod 是否 hostNetwork：

```bash
kubectl -n kube-system get pod cilium-dcc79 \
  -o jsonpath='{.spec.hostNetwork}{"\n"}'
# true
```

---

## 四、hostNetwork 到底是什么

`hostNetwork: true` 的含义是：

> 这个 Pod 的容器不创建独立的网络命名空间，而是直接使用宿主机的网络命名空间。

因此：

- 它看到节点的 `eth0`、`cilium_host`、`lxc*` 等所有宿主接口；
- 它和节点共享同一张路由表、同一套 iptables/nftables、同一个 IP；
- 它监听端口时，直接占用宿主机的端口；
- Kubernetes 不会为它调用 CNI，也不会给它分配 Pod IP；
- `kubectl get pod -o wide` 里的 `IP` 是节点 IP，所以 `status.podIP = 10.0.0.121`；
- 它不会作为普通 Pod endpoint 出现在 CEP 里，而是归入节点的 host endpoint（`reserved:host`）；
- 多个 hostNetwork Pod 显示同一个 IP 是正常的。

典型用途：

- **Cilium agent**：要操作宿主网络、加载 BPF、管理路由和网卡；
- **kube-vip**：要在宿主机上绑定/宣告 VIP；
- **node-exporter**：采集节点网络指标；
- **etcd / apiserver / scheduler / controller-manager**：控制面静态 Pod，需要绑定宿主端口，且不能依赖 CNI 才能启动；
- **cilium-operator**：这套安装也设成了 hostNetwork，避免依赖 Pod 网络；但并非所有 Cilium 安装都这样，属于部署配置。

代价：

- 端口容易冲突；
- 容器能看到宿主机所有网络流量，安全边界更弱；
- 不享受 Cilium 基于 Pod identity 的普通网络策略，通常按 host endpoint / host policy 处理；
- 如果要用集群 DNS，通常需要设置 `dnsPolicy: ClusterFirstWithHostNet`。

---

## 五、10.244.1.19 是不是 Pod 的出口

### 5.1 它是 Pod 的默认网关

对于 `master01` 上的普通 Pod：

```text
Pod 默认路由：
default via 10.244.1.19 dev eth0
```

在 `alloy` 这个普通 Pod 里看 `/proc/net/route`：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- sh -c 'cat /proc/net/route'
```

输出：

```text
Iface  Destination  Gateway   Flags  ...
eth0   00000000     1301F40A  0003   ...
eth0   1301F40A     00000000  0005   ...
```

`1301F40A` 按小端序还原就是 `10.244.1.19`。

所以，master01 上同一网段 Pod 的 L3 网关确实就是 `10.244.1.19`，也就是
`cilium_host` 上的 **router 地址**。

```text
coredns / alloy 等 Pod
  10.244.1.97 / 10.244.1.109
        │
        │ default via 10.244.1.19
        ▼
  cilium_host 10.244.1.19/32
        │
   Cilium BPF / 主机路由
     ├─ 同节点 Pod：直接转发
     ├─ 跨节点 Pod：native routing 或 tunnel
     └─ 集群外：SNAT 成节点 IP 10.0.0.121
```

### 5.2 它不是访问外网时的 SNAT 地址

“出口”要分两层看：

| 场景 | 源地址 | 下一跳 / 出口 |
|---|---|---|
| Pod → 同节点 Pod | Pod IP | `10.244.1.19`（cilium_host router） |
| Pod → 跨节点 Pod | Pod IP（native routing） | 节点 underlay 路由，通常不 SNAT |
| Pod → 集群外 | 通常 SNAT 成节点 IP `10.0.0.121` | 节点 `eth0` |

本环境 Cilium 状态里：

```text
Routing:       Network: Native   Host: BPF
Masquerading:  BPF   [eth0]   10.244.0.0/16   [IPv4: Enabled]
```

也就是说：

- `10.244.1.19` 是 Pod 网络内部的逻辑路由器/默认网关；
- 访问集群外时，Cilium 会做 masquerade，外部看到的是节点 IP `10.0.0.121`；
- 它不是物理网卡地址，也不是节点管理 IP。

### 5.3 为什么是 `/32`，为什么不是 `.1`

- `cilium_host` 显示 `10.244.1.19/32`，这是 Cilium 给 router 地址的写法；
- 真正的网段看 `10.244.1.0/24` 这条路由，以及 PodCIDR；
- router 地址由 Cilium 从该节点 PodCIDR 中分配，不保证是 `.1`；
- 本环境是 `.19`，别的集群可能是 `.1` 或其他地址。

判断时不要用 `cilium_host` 的 `/32` 去算网段，而要看：

```text
Node.spec.podCIDR
CiliumNode.spec.ipam.podCIDRs
cilium-dbg node list 的 Endpoint CIDR
ip route 里的 "10.244.1.0/24 via 10.244.1.19 dev cilium_host"
```

---

## 六、health endpoint 是干什么的

`10.244.1.79 (health)` 是 Cilium 的 **health endpoint**，不是业务 Pod。

它的作用：

> 定期探测集群各节点的网络连通性，用来发现路由、隧道、策略、数据面故障。

特点：

- 它不是 Kubernetes Pod，`kubectl get pods` 看不到；
- 但它是 Cilium endpoint，会出现在：
  ```bash
  cilium-dbg endpoint list
  ```
  标签是 `reserved:health`；
- 它会从节点 PodCIDR 中分配一个 IP，这里是 `10.244.1.79`，因为探测流量需要走真实的 Pod 数据面；
- Cilium agent 内置的 `cilium-health` 守护进程会周期性向其他节点的 health endpoint 发探测（ICMP/HTTP 等）；
- 探测结果会显示在 `cilium-health status` 和 `cilium-dbg status --verbose` 里。

本环境实际输出：

```bash
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-health status
```

```text
Cluster health:               6/6 reachable   (2026-12-06T13:35:01Z)   (Probe interval: 2m33.896961447s)
Name                          IP              Node                     Endpoints
  home/master01 (localhost)   10.0.0.121      1/1                      1/1
  home/m01                    10.0.0.61       1/1                      1/1
  home/master02               10.0.0.120      1/1                      1/1
  home/worker01               10.0.0.122      1/1                      1/1
  home/worker02               10.0.0.123      1/1                      1/1
  home/worker03               10.0.0.124      1/1                      1/1
```

其中：

- `Node 1/1`：节点级探测是否通；
- `Endpoints 1/1`：endpoint 级探测是否通；
- `6/6 reachable`：6 个节点全部可达。

`cilium-dbg status --verbose` 里也能看到：

```text
Cilium health daemon:   Ok
Cluster health:         6/6 reachable
```

health endpoint 和业务流量的区别：

- **业务 Pod**：跑应用，Cilium 为它分配 Pod IP，并应用网络策略；
- **health endpoint**：只做网络健康探测，不处理业务请求；
- **hostNetwork Pod**：使用节点 IP，不经过 Cilium 的 Pod IPAM。

它占一个 Pod 网段地址，是因为它需要像普通 Pod 一样经过 Cilium 的转发路径，
这样探测结果才能反映真实的 Pod 数据面状态。

---

## 七、边界与常见误区

### 7.1 默认 IPAM 下才有“每节点一个 PodCIDR”

本文结论适用于默认的 cluster-pool / Kubernetes IPAM：

- 每个节点分配一个 PodCIDR；
- `cilium_host` 从该 PodCIDR 中取一个地址作为 router/gateway；
- 该节点普通 Pod 的 IP 也都从该 PodCIDR 分配。

以下情况不一定成立：

- **ENI / Azure / AlibabaCloud 等云厂商 IPAM**：Pod IP 来自 VPC 子网，节点可能有多个 ENI/子网；
- **multi-pool IPAM**：一个节点可以有多个 PodCIDR，Pod 可能来自不同池；
- **节点没有分配 PodCIDR**：`CiliumNode.spec.ipam.podCIDRs` 可能为空。

### 7.2 hostNetwork Pod 不占 PodCIDR

hostNetwork Pod 使用节点网络，不参与 Cilium Pod IPAM，也不会生成普通 CEP。
它们对应的是节点的 host endpoint（`reserved:host`），不是每个 Pod 一个 endpoint。

### 7.3 `Node.spec.podCIDR` 可能为空

使用 Cilium cluster-pool IPAM 时，权威来源是 `CiliumNode`：

```bash
kubectl get ciliumnode master01 -o jsonpath='{.spec.ipam.podCIDRs}{"\n"}'
```

不要只依赖 `kubectl get node -o yaml` 里的 `spec.podCIDR`。

### 7.4 命令版本差异

- Cilium 1.13+ 使用 `cilium-dbg`；
- 更早版本使用 `cilium`；
- `cilium-health` 是独立二进制，不在 `cilium-dbg` 子命令里。

---

## 八、速查命令

```bash
NODE=master01

# 1. 节点上所有 Pod 的 IP，以及是否 hostNetwork
kubectl get pods -A \
  -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name,IP:.status.podIP,HOSTNETWORK:.spec.hostNetwork,NODE:.spec.nodeName' \
  --field-selector spec.nodeName="$NODE"

# 2. 节点 PodCIDR
kubectl get node "$NODE" -o jsonpath='{.spec.podCIDR}{"\n"}'
kubectl get ciliumnode "$NODE" -o jsonpath='{.spec.ipam.podCIDRs}{"\n"}'

# 3. CiliumEndpoint（按节点 IP 过滤）
NODE_IP=$(kubectl get node "$NODE" \
  -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')
kubectl get cep -A -o json | jq -r --arg ip "$NODE_IP" '
  .items[]
  | select(.status.networking.node == $ip)
  | [.metadata.namespace, .metadata.name, (.status.networking.addressing[]?.ipv4 // "-")]
  | @tsv'

# 4. 本节点 IPAM 分配
CILIUM_POD=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName="$NODE" \
  -o jsonpath='{.items[0].metadata.name}')
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg status --verbose \
  | sed -n '/^IPAM:/,/^IPv4 BIG TCP:/p'

# 5. cilium_host 和 Pod 网段路由
kubectl -n kube-system exec "$CILIUM_POD" -- ip -br addr show cilium_host
kubectl -n kube-system exec "$CILIUM_POD" -- ip route show | grep "$(kubectl get node "$NODE" -o jsonpath='{.spec.podCIDR}' | cut -d/ -f1 | cut -d. -f1-3)"

# 6. 所有节点的 PodCIDR
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg node list

# 7. health
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-health status
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg endpoint list | grep -i health
```

---

## 九、一句话总结

- `10.0.0.121` 是 `master01` 节点 IP，那些 Pod 的 `spec.hostNetwork=true`，所以直接使用节点网络，不是 Cilium 分配的 Pod IP。
- `hostNetwork` 让 Pod 共享宿主机的网络命名空间，适合 Cilium agent、控制面、kube-vip、node-exporter 这类基础设施组件；DaemonSet 不一定 hostNetwork。
- `10.244.1.19` 是 master01 上 Pod 网络的默认网关/router 地址，Pod 的默认路由指向它；但访问集群外时会被 SNAT 成节点 IP `10.0.0.121`。
- `10.244.1.79 (health)` 是 Cilium 的内部健康探测 endpoint，用来检查节点和 endpoint 之间的网络连通性，不承载业务流量。

---

## 十、附：Pod 网络类型全景

### 10.1 先纠正两个叫法

- `hostNetwork` 不是一种 CNI 类型，而是 Pod 使用宿主机网络命名空间；
- `cilium_host` 不是 CNI 插件，而是 Cilium 在宿主机侧创建的 veth/router 接口；
  Pod 网络类型应叫“**Cilium CNI 的 Pod 网络**”。

Kubernetes 里讨论“网络类型”，至少要分四个维度：

1. **网络命名空间**：Pod 自己的 netns，还是宿主机 netns；
2. **CNI 数据面**：overlay、native routing、VPC-native、L2、SR-IOV 等；
3. **IPAM**：每节点 PodCIDR、VPC 子网、多池、DHCP/静态；
4. **接口/网卡数量**：veth、macvlan、ipvlan、SR-IOV、单网卡/多网卡。

### 10.2 按网络命名空间分

| 类型 | 网络命名空间 | Pod IP | 典型 |
|---|---|---|---|
| 普通 Pod 网络 | 独立 Pod netns + CNI | Cilium/Calico/Flannel 等分配 | 绝大多数业务 Pod |
| hostNetwork | 宿主机 netns | 节点 IP | Cilium agent、kube-vip、etcd/apiserver、node-exporter |
| 共享 netns | 临时共享目标 Pod netns | 目标 Pod IP | `kubectl debug --target` 的 ephemeral container，不是独立网络类型 |

### 10.3 普通 Pod 网络下，按 CNI 数据面分

| 类型 | 怎么走 | 常见实现 | 特点 |
|---|---|---|---|
| Overlay / 隧道 | VXLAN、IPIP、Geneve 封装 | Flannel VXLAN、Calico IPIP/VXLAN、Cilium VXLAN/Geneve、OVN-Kubernetes | 不要求 underlay 路由 Pod 网段；有封装开销，MTU 变小 |
| Native routing / 三层直达 | 节点路由/BGP 通告 PodCIDR | Calico BGP、Flannel host-gw、Cilium native routing、kube-router | 无封装、MTU 大；要求 underlay 能路由 Pod 网段 |
| Cloud VPC-native | Pod IP 直接是 VPC 子网 IP | AWS VPC CNI/ENI、Azure CNI、GCP alias IP、阿里云 ENI/Terway、Cilium ENI/Azure | 与 VPC 网络/安全组集成；受 ENI/IP 配额限制 |
| L2 underlay | Pod 直接拿 underlay 网段 IP | bridge、macvlan、ipvlan、kubenet | 二层可见；macvlan 每 Pod 独立 MAC，ipvlan 共享 MAC |
| SR-IOV / RDMA | VF 直通给 Pod | SR-IOV CNI、RDMA CNI | 高吞吐、低延迟；需要网卡/驱动支持 |
| host-device | 把整块物理网卡移入 Pod | host-device CNI | 独占设备，不是共享宿主网络 |
| 多网卡 | 主 CNI + 多张附加网卡 | Multus + NetworkAttachmentDefinition | 存储网、DPDK、SR-IOV、macvlan 等按需挂载 |
| CNI chaining | 主 CNI + 策略/可观测插件 | Calico + Cilium chaining、Flannel + Calico policy | 保留原 CNI 数据面，叠加能力 |

注意：eBPF、iptables、IPVS 是实现方式，不是并列的“网络类型”。
Cilium 可以用 eBPF 做 native routing，也可以用 eBPF 做 VXLAN；Calico 也有 eBPF 模式。

### 10.4 按 IPAM 分

| IPAM 方式 | Pod IP 来源 | 例子 |
|---|---|---|
| 每节点 PodCIDR | 每个节点一个 `/24` 或更大网段 | Kubernetes IPAM、Cilium cluster-pool |
| VPC 子网 | 云厂商子网 | AWS ENI、Azure CNI、阿里云 ENI |
| 多池 | 一个集群/节点多个池 | Cilium multi-pool |
| 静态/DHCP/Whereabouts | 手工或外部分配 | static、dhcp、whereabouts |

IPAM 决定“Pod IP 从哪来、是否同网段”，数据面决定“包怎么走”，两者不要混为一谈。

### 10.5 容易混淆但不是 Pod 网络类型

| 名词 | 实际是什么 |
|---|---|
| `hostPort` | Pod 仍有自己的 netns 和 Pod IP；节点上的端口通过 DNAT 转到 Pod |
| `NodePort` / `LoadBalancer` | Service 的暴露方式，不是 Pod 网络 |
| `Ingress` / Gateway API | L7 入口路由，不是 Pod 网络 |
| `NetworkPolicy` / `CiliumNetworkPolicy` | 策略控制，不是网络类型 |
| ClusterIP / Service CIDR | Service 虚拟网络，不是 Pod 接口 |
| `cilium_host` | Cilium 的 host 侧 veth/router 接口，不是 CNI 类型 |
| `cilium_host` 的 `/32` | router 地址的写法，不代表 Pod 网段 |

### 10.6 本集群属于哪几类

本集群同时存在：

- **hostNetwork**：Cilium agent、operator、控制面静态 Pod、kube-vip、node-exporter；
- **Cilium CNI + native routing**：coredns、alloy 等普通 Pod；
- **Kubernetes IPAM（每节点 `/24`）**：`master01` 为 `10.244.1.0/24`；
- **Cilium BPF host routing + BPF masquerade**：不是新的 CNI 类型，而是 Cilium 的数据面实现。

判断命令：

```bash
# 是否 hostNetwork
kubectl get pod -A -o json | jq -r '.items[] |
  select(.spec.hostNetwork==true) |
  [.metadata.namespace,.metadata.name,(.status.podIP // "-")] | @tsv'

# Cilium 当前数据面
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg status --verbose \
  | grep -E 'Routing:|Masquerading:|IPAM:'

# 是否 Multus 多网卡
kubectl get pod <pod> -n <ns> \
  -o jsonpath='{.metadata.annotations.k8s\.v1\.cni\.cncf\.io/networks}{"\n"}'
```

如果这个注解为空，通常就是“单网卡 + 主 CNI”；有值则是 Multus 附加网络。
