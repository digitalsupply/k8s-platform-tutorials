# Service 怎么找到 Pod：EndpointSlice、kube-proxy 与 Cilium 对比

> 以当前集群的 `kube-dns` 为例，把“Service → Pod”拆成控制面、DNS、数据面三层，
> 再对比 `Calico + kube-proxy` 与 `Cilium KPR` 的差异。
>
> 当前集群：Kubernetes `v1.35.9`，Cilium `1.20.4`，`KubeProxyReplacement=True`、
> `Socket LB=Enabled`、`Backend Selection=Maglev`、`Routing: Native`。
>
> 历史集群曾使用 `Calico + kube-proxy(iptables)`；iptables 链的逐条解析见
> [kube-proxy-service-iptables-explained.md](notes/kube-proxy-service-iptables-explained.md)。
>
> 本文讲“Service 如何找到 Pod”；Service 不通时如何分层排查见
> [12-service-dns-endpoint-troubleshooting.md](12-service-dns-endpoint-troubleshooting.md)。
>
> 文中 IP 是 2026-12-06 的实测值，Pod/Service 重建后会变；“谁负责选后端”的结论不变。

---

## 目录

1. [一、一句话记住](#一一句话记住)
2. [二、三层模型](#二三层模型)
3. [三、实测：kube-dns 怎么找到 coredns](#三实测kube-dns-怎么找到-coredns)
4. [四、Pod 变化时，Service 后端怎么更新](#四pod-变化时service-后端怎么更新)
5. [五、Calico + kube-proxy 与 Cilium 的差异](#五calico--kube-proxy-与-cilium-的差异)
6. [六、其他 Service 类型](#六其他-service-类型)
7. [七、常见误区](#七常见误区)
8. [八、速查命令](#八速查命令)
9. [九、总结](#九总结)

---

## 一、一句话记住

> **Service 靠 `selector` + `EndpointSlice` 找到 Pod；DNS 只把 Service 名解析成 ClusterIP；
> kube-proxy、Cilium 或 Calico eBPF 负责把 ClusterIP 选后端并 DNAT 到 Pod IP；
> Calico/Cilium 负责 DNAT 之后的 Pod 网络路由。**

拆开就是：

```text
控制面：Service selector -> EndpointSlice -> Pod IP 列表
DNS：  Service 名 -> ClusterIP
数据面：ClusterIP:port -> 选一个 PodIP:targetPort -> DNAT
```

**Service 不是请求到来时去遍历 Pod。** 后端列表是控制器提前维护好的，数据面只负责按规则选一个。

---

## 二、三层模型

| 层 | 负责什么 | 本集群组件 | 关键对象/命令 |
|---|---|---|---|
| 控制面 | 根据标签选 Pod，维护后端列表 | EndpointSlice controller | `Service`、`EndpointSlice` |
| DNS | Service 名 → ClusterIP | CoreDNS | `getent hosts`、`dig` |
| 数据面 | ClusterIP → PodIP，DNAT/负载均衡 | Cilium KPR | BPF LB map、`cilium-dbg service list` |

这三层是独立的：

- 改 Service selector，影响 EndpointSlice，不影响 DNS 记录本身；
- 改 Pod 标签/Ready 状态，影响 EndpointSlice，数据面随后更新；
- DNS 只负责把名字解析成 ClusterIP，不参与“选哪个 Pod”；
- 数据面只认 Service + EndpointSlice 生成的规则，不直接 watch Pod 标签。

---

## 三、实测：kube-dns 怎么找到 coredns

### 3.1 Service：selector 和端口

```bash
kubectl -n kube-system get svc kube-dns -o json | jq '{
  name:.metadata.name,
  clusterIP:.spec.clusterIP,
  selector:.spec.selector,
  ports:.spec.ports,
  internalTrafficPolicy:.spec.internalTrafficPolicy,
  sessionAffinity:.spec.sessionAffinity
}'
```

实际结果：

```json
{
  "name": "kube-dns",
  "clusterIP": "10.96.0.10",
  "selector": {
    "k8s-app": "kube-dns"
  },
  "ports": [
    {"name":"dns","port":53,"protocol":"UDP","targetPort":53},
    {"name":"dns-tcp","port":53,"protocol":"TCP","targetPort":53},
    {"name":"metrics","port":9153,"protocol":"TCP","targetPort":9153}
  ],
  "internalTrafficPolicy": "Cluster",
  "sessionAffinity": "None"
}
```

含义：

- Service 只选**同 namespace** 下带 `k8s-app=kube-dns` 标签的 Pod；
- `port` 是 Service 端口，`targetPort` 是 Pod 上的端口；
- `internalTrafficPolicy: Cluster`：所有节点上的后端都可选；
- `sessionAffinity: None`：不按客户端 IP 做粘性。

### 3.2 Pod：标签命中

```bash
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide --show-labels
```

实际输出：

```text
NAME                       READY   STATUS    IP            NODE       LABELS
coredns-7cf8c6b4bd-5dz89   1/1     Running   10.244.0.96   m01        k8s-app=kube-dns,pod-template-hash=7cf8c6b4bd
coredns-7cf8c6b4bd-tb7kr   1/1     Running   10.244.1.97   master01   k8s-app=kube-dns,pod-template-hash=7cf8c6b4bd
```

两个 coredns Pod 都命中 selector。

### 3.3 EndpointSlice：真正的“Service → Pod”映射

```bash
kubectl -n kube-system get endpointslice \
  -l kubernetes.io/service-name=kube-dns -o wide
```

实际输出：

```text
NAME             ADDRESSTYPE   PORTS          ENDPOINTS
kube-dns-djnc2   IPv4          53,53,9153     10.244.1.97,10.244.0.96
```

展开 YAML：

```bash
kubectl -n kube-system get endpointslice \
  -l kubernetes.io/service-name=kube-dns -o yaml
```

关键内容：

```yaml
endpoints:
- addresses:
  - 10.244.1.97
  conditions:
    ready: true
    serving: true
    terminating: false
  nodeName: master01
  targetRef:
    kind: Pod
    name: coredns-7cf8c6b4bd-tb7kr
    namespace: kube-system

- addresses:
  - 10.244.0.96
  conditions:
    ready: true
    serving: true
    terminating: false
  nodeName: m01
  targetRef:
    kind: Pod
    name: coredns-7cf8c6b4bd-5dz89
    namespace: kube-system

ports:
- name: dns
  port: 53
  protocol: UDP
- name: dns-tcp
  port: 53
  protocol: TCP
- name: metrics
  port: 9153
  protocol: TCP
```

这一步就是 Service “找到 Pod”的核心：

- `selector` 匹配 Pod 标签；
- EndpointSlice 记录 Pod IP、端口、所在节点、`ready/serving/terminating`；
- 只有 Ready 的 endpoint 才会被数据面使用；
- `targetPort` 会解析成 EndpointSlice 里的实际端口。

> `v1.35` 里 `kubectl get endpoints` 仍有输出，但已经提示 deprecated；
> 新对象是 `discovery.k8s.io/v1` 的 `EndpointSlice`。

### 3.4 DNS：只返回 ClusterIP

在 `alloy` 这个普通 Pod 里查：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts kube-dns.kube-system.svc.cluster.local
```

实际输出：

```text
10.96.0.10      kube-dns.kube-system.svc.cluster.local
```

也就是说：

```text
kube-dns.kube-system.svc.cluster.local  ->  10.96.0.10
```

DNS 返回的是 **ClusterIP**，不是 `10.244.1.97` 或 `10.244.0.96`。

ClusterIP `10.96.0.10` 是虚拟 IP，通常不会出现在任何网卡上；它由数据面拦截和转发。

### 3.5 Cilium：把 ClusterIP 映射到后端 Pod IP

因为这套集群是 Cilium KPR：

```text
KubeProxyReplacement: True
Socket LB:            Enabled
Backend Selection:    Maglev
Routing:              Network: Native
```

Cilium agent 监听 Service/EndpointSlice，并生成 BPF LB 表。看 JSON：

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg service list -o json | jq '
  .[] | select(.["spec"]["frontend-address"]["ip"]=="10.96.0.10") |
  {id:.["spec"].id,
   frontend:.["spec"]["frontend-address"],
   backends:.["spec"]["backend-addresses"]}'
```

实际结果节选：

```json
{
  "id": 94,
  "frontend": {"ip":"10.96.0.10","port":53,"protocol":"TCP"},
  "backends": [
    {"ip":"10.244.0.96","nodeName":"m01","port":53,"weight":100,"state":"active"},
    {"ip":"10.244.1.97","nodeName":"master01","port":53,"weight":100,"state":"active"}
  ]
}
```

UDP 53 和 9153 也类似：

```json
{
  "frontend": {"ip":"10.96.0.10","port":53,"protocol":"UDP"},
  "backends": [
    {"ip":"10.244.0.96","port":53},
    {"ip":"10.244.1.97","port":53}
  ]
}
```

所以数据面看到的是：

```text
10.96.0.10:53/TCP   -> 10.244.0.96:53 或 10.244.1.97:53
10.96.0.10:53/UDP   -> 10.244.0.96:53 或 10.244.1.97:53
10.96.0.10:9153/TCP -> 10.244.0.96:9153 或 10.244.1.97:9153
```

BPF map 里也能看到 frontend/backend 条目：

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg bpf lb list --frontends | grep '10\.96\.0\.10'

kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg bpf lb list --backends | grep -E '10\.244\.(0\.96|1\.97)'
```

实际输出节选：

```text
10.96.0.10:53/TCP (0)     0 2[0] (94)
10.96.0.10:53/UDP (0)     0 2[0] (95)
10.96.0.10:9153/TCP (0)   0 2[0] (96)

69    TCP://10.244.1.97
74    TCP://10.244.0.96
70    UDP://10.244.1.97
75    UDP://10.244.0.96
```

### 3.6 实际抓一段流看后端选择

在 `master01` 上开 Cilium monitor：

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg monitor --type trace --related-to 821
```

同时在 `alloy` Pod 里查 DNS：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts kube-dns.kube-system.svc.cluster.local
```

monitor 实际抓到的流：

```text
10.244.1.109:37476 -> 10.244.0.96:53 udp
10.244.0.96:53     -> 10.244.1.109:37476 udp

10.244.1.97:53     -> 10.244.1.109:37258 udp
```

解释：

- `10.244.1.109` 是 `alloy` Pod；
- 它访问的是 `10.96.0.10:53`；
- Cilium 在数据面把请求选到了 `10.244.0.96:53`，后续查询也命中过 `10.244.1.97:53`；
- 这说明 Service 的后端选择确实落在两个 coredns Pod 上。

> 在 socket/BPF trace 里看到的是后端 Pod IP，不代表 Service 被绕过；
> 这是 Cilium 在 socket/BPF 层完成了 DNAT。

---

## 四、Pod 变化时，Service 后端怎么更新

Service 不是静态表，EndpointSlice 会跟着变：

| 变化 | EndpointSlice | 数据面 |
|---|---|---|
| Pod 被删除 | 对应 endpoint 移除 | 新连接不再选它 |
| Pod NotReady | `ready: false` | 默认不选它；`publishNotReadyAddresses: true` 例外 |
| Pod 改标签，不再匹配 selector | endpoint 移除 | 不再作为后端 |
| Pod 改标签，开始匹配 | 新增 endpoint | 变成新后端 |
| `targetPort` 改了 | EndpointSlice 端口更新 | 后端端口更新 |
| 滚动更新 | 新 Pod IP 加入，旧 IP 移除 | 连接逐步切换 |

另外几个策略会影响“选哪些 Pod”：

- `internalTrafficPolicy: Cluster`：所有节点上的后端都可以选；`kube-dns` 就是 `Cluster`；
- `internalTrafficPolicy: Local`：只选本节点的后端；
- `externalTrafficPolicy`：影响 NodePort/LoadBalancer 的外部流量；
- `sessionAffinity: ClientIP`：同一客户端尽量固定到同一后端；`kube-dns` 是 `None`；
- `publishNotReadyAddresses: true`：即使 NotReady 也发布地址，常用于 StatefulSet 初始化。

---

## 五、Calico + kube-proxy 与 Cilium 的差异

### 5.1 控制面和 DNS 完全一样

不管是：

```text
Calico + kube-proxy
```

还是：

```text
Cilium KPR
```

下面这些都一样：

- Service 的 `selector`；
- EndpointSlice controller；
- EndpointSlice 里的 Pod IP、端口、Ready 状态；
- CoreDNS 把 Service 名解析成 ClusterIP；
- Headless Service 的 DNS 行为。

### 5.2 数据面换了执行者

| 维度 | Calico + kube-proxy | Cilium KPR |
|---|---|---|
| Service 后端来源 | Service + EndpointSlice | Service + EndpointSlice |
| DNS | CoreDNS → ClusterIP | CoreDNS → ClusterIP |
| ClusterIP 负载均衡 | kube-proxy | Cilium BPF |
| 数据面 | iptables / IPVS / nftables | BPF LB map |
| 选后端 | 概率 / IPVS 调度器 | Maglev / 哈希 |
| Socket LB | 无（传统 kube-proxy） | 有，connect 阶段可重定向 |
| Pod 网络 | Calico（IPIP/VXLAN/BGP） | Cilium（tunnel/native） |
| 查看 Service 映射 | `iptables-save` / `ipvsadm` | `cilium-dbg service list` |
| kube-proxy | 存在 | 已移除 |

注意：**Calico 在 `Calico + kube-proxy` 组合里不负责 Service VIP 的负载均衡**。
它负责 Pod IP 分配、Pod 路由/IPIP/VXLAN/BGP、NetworkPolicy；kube-proxy 负责 ClusterIP → PodIP 的 DNAT。

### 5.3 kube-proxy iptables 模式示意

```text
KUBE-SERVICES -d 10.96.0.10/32 -p tcp --dport 53 -j KUBE-SVC-ABC

KUBE-SVC-ABC -m statistic --mode random --probability 0.500000 -j KUBE-SEP-POD1
KUBE-SVC-ABC                                               -j KUBE-SEP-POD2

KUBE-SEP-POD1 -p tcp -j DNAT --to-destination 10.244.1.97:53
KUBE-SEP-POD2 -p tcp -j DNAT --to-destination 10.244.0.96:53
```

关键点：

- 新连接按概率选后端；
- 已有连接由 **conntrack** 固定，不会每个包乱跳；
- 返回流量由 conntrack 做反向 NAT，客户端仍然看到 `10.96.0.10`；
- iptables 规则数量会随 Service/Endpoint 数量增长。

更完整的链式解析见
[kube-proxy-service-iptables-explained.md](notes/kube-proxy-service-iptables-explained.md)。

### 5.4 kube-proxy IPVS 模式示意

```text
TCP  10.96.0.10:53 rr
  -> 10.244.1.97:53
  -> 10.244.0.96:53
```

IPVS 用虚拟服务器 + real server，调度器可选 `rr`、`lc`、`wrr` 等；
NodePort/SNAT 等仍可能配合 iptables。

### 5.5 查看方式不同

Cilium：

```bash
cilium-dbg service list
cilium-dbg bpf lb list --frontends
cilium-dbg bpf lb list --backends
```

kube-proxy：

```bash
# iptables 模式
iptables-save -t nat | grep -E 'KUBE-SERVICES|KUBE-SVC|KUBE-SEP'

# IPVS 模式
ipvsadm -Ln

# nftables 模式
nft list ruleset | grep -A20 'kube-proxy'
```

kube-proxy 没有等价的 `service list` 命令；只能看它生成的规则。

### 5.6 Calico eBPF 是另一种情况

如果 Calico 开启 eBPF 数据面并关闭 kube-proxy，也就是 Calico 自己做
kube-proxy replacement，那么第三层的执行者变成 **Calico eBPF**。

但这时已经不是：

```text
Calico + kube-proxy
```

而是：

```text
Calico eBPF（kube-proxy replacement）
```

---

## 六、其他 Service 类型

### 6.1 Headless Service

`clusterIP: None`，DNS 直接返回 Pod IP，不返回 ClusterIP。

本集群的 Kafka：

```bash
kubectl -n kafka get svc my-cluster-kafka-brokers \
  -o jsonpath='{.metadata.name} clusterIP={.spec.clusterIP}{"\n"}'
# my-cluster-kafka-brokers clusterIP=None
```

DNS 查询：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts my-cluster-kafka-brokers.kafka.svc.cluster.local
```

实际输出：

```text
10.244.5.177    my-cluster-kafka-brokers.kafka.svc.cluster.local
```

Headless 没有 ClusterIP，客户端直接拿到 Pod IP，自己做负载均衡/选主。

### 6.2 ExternalName

把 Service 名 CNAME 到外部 DNS 名，没有 ClusterIP，也没有 selector/EndpointSlice。

### 6.3 没有 selector 的 Service

Service 不会自动找 Pod；需要手工创建 EndpointSlice/Endpoints，或者使用 ExternalName。
常见于外部数据库、跨集群后端。

### 6.4 NodePort / LoadBalancer

它们仍然使用同一套 EndpointSlice 和 Pod 后端：

- `NodePort`：节点端口 → Service → Pod；
- `LoadBalancer`：外部 LB/VIP → Service → Pod；
- `externalTrafficPolicy: Local/Cluster` 决定外部流量是否只落到本节点后端。

---

## 七、常见误区

### 7.1 “DNS 会把 Service 解析成 Pod IP”

普通 ClusterIP Service 不会。DNS 只返回 ClusterIP；只有 Headless Service 才返回 Pod IP。

### 7.2 “ClusterIP 能在网卡上看到”

ClusterIP 是虚拟 IP，通常不会出现在 `ip addr` 里；由 kube-proxy 或 Cilium 在数据面拦截。

### 7.3 “Service 会实时遍历 Pod”

不会。后端列表由 EndpointSlice controller 维护，数据面只消费 EndpointSlice/规则。

### 7.4 “改了 selector，DNS 马上变”

DNS 记录指向 ClusterIP，本身不变；变的是 EndpointSlice 和后端列表。客户端解析结果通常仍是同一个 ClusterIP。

### 7.5 “Endpoints 和 EndpointSlice 是两套不同机制”

EndpointSlice 是新 API；`Endpoints` 是旧对象，`v1.33+` 已 deprecated。
语义一样：都是 Service 的后端地址列表。

### 7.6 “hostPort 就是 hostNetwork”

不是：

- `hostNetwork`：Pod 使用宿主 netns，`podIP` 是节点 IP；
- `hostPort`：Pod 仍有自己的 netns 和 Pod IP，节点端口通过 DNAT 转到 Pod。

### 7.7 “Service 的 selector 可以跨 namespace”

不行。Service 只选同 namespace 的 Pod；跨 namespace 需要 ExternalName 或应用层方案。

---

## 八、速查命令

```bash
# 1. Service 的 selector / ClusterIP / 端口
kubectl -n <ns> get svc <svc> -o yaml

# 2. 命中 selector 的 Pod
kubectl -n <ns> get pods -l <key>=<value> -o wide --show-labels

# 3. Service 的后端列表
kubectl -n <ns> get endpointslice \
  -l kubernetes.io/service-name=<svc> -o wide

# 4. DNS 解析
kubectl -n <ns> exec <pod> -- getent hosts <svc>.<ns>.svc.cluster.local

# 5. Cilium 数据面
CILIUM_POD=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=master01 -o jsonpath='{.items[0].metadata.name}')

kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg service list
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg bpf lb list --frontends
kubectl -n kube-system exec "$CILIUM_POD" -- cilium-dbg bpf lb list --backends

# 6. kube-proxy 数据面
iptables-save -t nat | grep -E 'KUBE-SERVICES|KUBE-SVC|KUBE-SEP'
ipvsadm -Ln
nft list ruleset | grep -A20 'kube-proxy'

# 7. 抓 Service 流
kubectl -n kube-system exec "$CILIUM_POD" -- \
  cilium-dbg monitor --type trace --related-to <endpoint-id>
```

---

## 九、总结

- **控制面**：Service selector → EndpointSlice controller → EndpointSlice；
- **DNS**：Service 名 → ClusterIP；Headless 才返回 Pod IP；
- **数据面**：ClusterIP → 选后端 → DNAT 到 Pod IP；
- **Cilium KPR**：BPF LB map + Socket LB + Maglev；
- **Calico + kube-proxy**：kube-proxy 写 iptables/IPVS/nftables 规则，Calico 负责 Pod 路由；
- **Calico** 在 `Calico + kube-proxy` 组合里不负责 Service VIP 的负载均衡；
- **Calico eBPF** 关闭 kube-proxy 时，才由 Calico 自己承担 Service 数据面。

一句话：

> **Service 负责“声明要哪些 Pod”，EndpointSlice 负责“记录 Pod IP”，DNS 负责“名字到 ClusterIP”，kube-proxy/Cilium 负责“ClusterIP 到 PodIP 的最后一跳”。**

---

## 相关文档

- [12 · Service 不通排查：CoreDNS、EndpointSlice 还是数据面](12-service-dns-endpoint-troubleshooting.md)
- [02 · Service→Pod 数据面与节点 CLI/TC](../02-cilium-ebpf/notes/service-to-pod-datapath-and-node-cli.md)
- [02 · Service 访问不通排查顺序](../02-cilium-ebpf/notes/service-troubleshooting-order.md)
- [kube-proxy / Service / iptables 三者关系](notes/kube-proxy-service-iptables-explained.md)
