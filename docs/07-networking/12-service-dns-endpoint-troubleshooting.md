# Service 不通排查：CoreDNS、EndpointSlice 还是数据面

> 回答一个常见误判：**Service 不通，是不是 CoreDNS 异常？**
>
> 结论先说：**大多数不是。** CoreDNS 只负责“Service 名 → ClusterIP”；
> 解析成功但连不上，问题通常在 EndpointSlice、后端端口、策略或数据面。
>
> 当前集群：Kubernetes `v1.35.9`、Cilium `1.20.4`、`KubeProxyReplacement=True`、
> `Routing: Native`。文中 IP 是 2026-12-07 的实测值，Pod/Service 重建后会变。
>
> Service 如何找到 Pod 的机制见
> [11-service-endpointslice-kube-proxy-vs-cilium.md](11-service-endpointslice-kube-proxy-vs-cilium.md)。

---

## 目录

1. [一、结论：CoreDNS 只管第一层](#一结论coredns-只管第一层)
2. [二、四层模型](#二四层模型)
3. [三、本集群三个真实反例](#三本集群三个真实反例)
4. [四、排查顺序](#四排查顺序)
5. [五、判读表](#五判读表)
6. [六、命令清单](#六命令清单)
7. [七、常见误区](#七常见误区)
8. [八、总结](#八总结)

---

## 一、结论：CoreDNS 只管第一层

> **CoreDNS 只负责“Service 名 → ClusterIP”。**
>
> **解析成功、连接失败，基本不是 CoreDNS 的问题。**

完整链路：

```text
1. DNS：       service.namespace.svc.cluster.local -> ClusterIP
2. Service：   selector -> EndpointSlice
3. 后端：      Pod 是否 Ready、targetPort 是否有监听
4. 数据面：    ClusterIP -> 选后端 -> DNAT -> PodIP
```

CoreDNS 只管第 1 层：

- 第 2 层 EndpointSlice 为空，DNS 仍然能解析；
- 第 3 层后端没监听，DNS 仍然能解析；
- 第 4 层数据面/策略出问题，DNS 仍然能解析。

所以排查第一步永远是：

```bash
getent hosts <svc>.<ns>.svc.cluster.local
```

- 解析成功 → 不要去重启 CoreDNS；
- 解析失败 → 才轮到 CoreDNS、53 端口策略、`resolv.conf`。

---

## 二、四层模型

| 层 | 负责什么 | 出问题时表现 | 关键命令 |
|---|---|---|---|
| DNS | 名字 → ClusterIP | 超时、NXDOMAIN、SERVFAIL | `getent hosts`、`dig` |
| Service | selector → EndpointSlice | 解析正常，但连不上 | `get endpointslice` |
| 后端 | Pod Ready、端口监听 | 解析正常，connection refused/timeout | `ss -lntp` |
| 数据面 | ClusterIP → PodIP DNAT | 解析正常，部分节点/部分客户端失败 | `cilium-dbg service list`、monitor |

再补两个容易忽略的策略：

- `internalTrafficPolicy: Local`：只选本节点后端；
- `publishNotReadyAddresses: true`：NotReady 也发布地址。

---

## 三、本集群三个真实反例

### 3.1 `open-webui`：DNS 正常，但没有后端

```bash
kubectl -n open-webui get svc open-webui -o wide
kubectl -n open-webui get pods -o wide
kubectl -n open-webui get endpointslice \
  -l kubernetes.io/service-name=open-webui -o wide
```

实际输出：

```text
NAME         TYPE        CLUSTER-IP     PORT(S)
open-webui   ClusterIP   10.97.137.68   80/TCP

No resources found in open-webui namespace.

NAME               ADDRESSTYPE   PORTS     ENDPOINTS
open-webui-pc8s7   IPv4          <unset>   <unset>
```

DNS 解析：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts open-webui.open-webui.svc.cluster.local
```

实际输出：

```text
10.97.137.68    open-webui.open-webui.svc.cluster.local
```

解析完全正常。

但 Cilium 数据面里：

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg service list -o json | jq -r '
  .[] | select(.["spec"]["frontend-address"]["ip"]=="10.97.137.68") |
  {frontend:.["spec"]["frontend-address"], backends:.["spec"]["backend-addresses"]}'
```

实际输出：

```json
{
  "frontend": {"ip":"10.97.137.68","port":80,"protocol":"TCP"},
  "backends": null
}
```

连接测试：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  sh -c 'timeout 3 bash -c "echo > /dev/tcp/open-webui.open-webui.svc.cluster.local/80"'
```

实际失败（本次表现为 `Operation not permitted`，不同数据面可能表现为 timeout/refused）。

结论：

```text
CoreDNS 正常
Service 正常
EndpointSlice 为空
后端 Pod 不存在
→ 连接失败
```

这不是 CoreDNS 的锅。

---

### 3.2 `hubble-peer`：`internalTrafficPolicy: Local`

```bash
kubectl -n kube-system get svc hubble-peer -o wide
kubectl -n kube-system get svc hubble-peer \
  -o jsonpath='{.spec.internalTrafficPolicy}{"\n"}'
```

实际：

```text
NAME          TYPE        CLUSTER-IP      PORT(S)
hubble-peer   ClusterIP   10.101.83.228   443/TCP

Local
```

在 `master01` 上看 Cilium 的后端：

```bash
kubectl -n kube-system exec cilium-dcc79 -- \
  cilium-dbg service list -o json | jq -r '
  .[] | select(.["spec"]["frontend-address"]["ip"]=="10.101.83.228") |
  {frontend:.["spec"]["frontend-address"], backends:.["spec"]["backend-addresses"]}'
```

实际：

```json
{
  "frontend": {"ip":"10.101.83.228","port":443,"protocol":"TCP"},
  "backends": [
    {"ip":"10.0.0.121","nodeName":"master01","port":4244,"protocol":"TCP",
     "state":"active","weight":100,"preferred":true}
  ]
}
```

因为 `Local`：

- 每个节点只保留**本节点**的后端；
- `master01` 只看到 `10.0.0.121:4244`；
- 如果某节点没有本地后端，访问就会失败；
- 这既不是 CoreDNS，也不是 EndpointSlice 为空。

---

### 3.3 CoreDNS 日志报错，但集群 DNS 正常

```bash
kubectl -n kube-system logs -l k8s-app=kube-dns --tail=5 --prefix
```

实际有：

```text
[ERROR] plugin/errors: 2 opencode.ai. A: read udp 10.244.1.97:...->223.5.5.5:53: i/o timeout
[ERROR] plugin/errors: 2 open.feishu.cn. A: read udp 10.244.0.96:...->1.1.1.1:53: i/o timeout
```

但集群内部名解析正常：

```bash
kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts kubernetes.default.svc.cluster.local

kubectl -n logging exec alloy-b7c77 -c alloy -- \
  getent hosts kube-dns.kube-system.svc.cluster.local
```

实际：

```text
10.96.0.1    kubernetes.default.svc.cluster.local
10.96.0.10   kube-dns.kube-system.svc.cluster.local
```

Corefile：

```text
.:53 {
    kubernetes cluster.local in-addr.arpa ip6.arpa { ... }
    forward . 223.5.5.5 119.29.29.29 1.1.1.1
    cache 30
}
```

含义：

- `cluster.local` 由 CoreDNS 自己答；
- 外部域名转发到公网 DNS；
- 公网 DNS 偶尔超时，只影响外部域名；
- **不代表集群内 Service DNS 坏了**。

本集群 `kube-dns` 本身还是健康的：

```text
Service:      10.96.0.10
Endpoints:    10.244.1.97, 10.244.0.96
EndpointSlice: kube-dns-djnc2
```

实测：

```text
alloy -> 10.244.1.97:53   ok   （同节点）
alloy -> 10.244.0.96:53   ok   （跨节点）
alloy -> 10.96.0.10:53    ok   （Service VIP）
```

---

## 四、排查顺序

### 第 1 步：先分清 DNS 还是数据面

```bash
kubectl -n <ns> exec <pod> -- \
  getent hosts <svc>.<ns>.svc.cluster.local
```

两种结果：

```text
A. 返回 ClusterIP
   → DNS 正常，问题在 Service/Endpoint/策略/数据面

B. 超时 / NXDOMAIN / SERVFAIL
   → 才轮到 CoreDNS、53 端口策略、resolv.conf
```

这是最重要的一刀。

> 如果客户端已经解析出 ClusterIP（或直接用 ClusterIP 访问），下一步应直接从 EndpointSlice 开始，
> 而不是继续在 ClusterIP 上打转。这条“从 Endpoints 开始”的判定树见
> [02 · Service 访问不通排查顺序](../02-cilium-ebpf/notes/service-troubleshooting-order.md)。

### 第 2 步：如果 DNS 失败

查 CoreDNS 本身：

```bash
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
kubectl -n kube-system get endpointslice \
  -l kubernetes.io/service-name=kube-dns -o wide
kubectl -n kube-system logs -l k8s-app=kube-dns --tail=100
```

查客户端配置：

```bash
kubectl -n <ns> exec <pod> -- cat /etc/resolv.conf
```

正常应该是：

```text
search <ns>.svc.cluster.local svc.cluster.local cluster.local
nameserver 10.96.0.10
options ndots:5
```

查 53 端口策略：

```bash
kubectl get networkpolicy -A
kubectl get ciliumnetworkpolicy -A
```

常见问题：

- egress 没放行 UDP/TCP 53；
- `kube-dns` 的 endpoint 为空；
- 所有 CoreDNS 副本都不 Ready；
- 节点到 `10.96.0.10` 的数据面异常。

### 第 3 步：DNS 正常，看 EndpointSlice

```bash
kubectl -n <ns> get endpointslice \
  -l kubernetes.io/service-name=<svc> -o wide
```

重点：

- `ENDPOINTS` 是否为空；
- 端口是否是 `targetPort`；
- endpoint 是否 `ready`；
- 是否有 `terminating`。

展开看：

```bash
kubectl -n <ns> get endpointslice \
  -l kubernetes.io/service-name=<svc> -o yaml
```

重点字段：

```yaml
endpoints:
- addresses: [10.244.x.x]
  conditions:
    ready: true
    serving: true
    terminating: false
ports:
- port: 8080
  protocol: TCP
```

### 第 4 步：看后端 Pod 是否真的在监听

```bash
kubectl -n <ns> get pods -o wide --show-labels
kubectl -n <ns> exec <backend-pod> -- ss -lntp
```

常见：

- Pod Running 但没监听；
- 监听 `127.0.0.1:8080`，不是 `0.0.0.0`；
- `targetPort` 写错；
- readinessProbe 失败，endpoint 不 Ready；
- 容器端口和 Service `targetPort` 不一致。

### 第 5 步：看 Cilium/kube-proxy 数据面

Cilium KPR：

```bash
kubectl -n kube-system exec <cilium> -- \
  cilium-dbg service list | grep <clusterIP>

kubectl -n kube-system exec <cilium> -- \
  cilium-dbg bpf lb list --frontends | grep <clusterIP>
```

重点：

- frontend 是否存在；
- backends 是否为空；
- 后端端口是否是 `targetPort`；
- 后端是否 `active`。

kube-proxy：

```bash
iptables-save -t nat | grep -E 'KUBE-SERVICES|KUBE-SVC|KUBE-SEP' | grep <clusterIP>
ipvsadm -Ln | grep -A5 <clusterIP>
```

### 第 6 步：看策略和 drop

```bash
kubectl -n kube-system exec <cilium> -- \
  cilium-dbg monitor --type drop

kubectl -n kube-system exec <cilium> -- \
  cilium-dbg monitor --type policy-verdict
```

常见：

| drop | 原因 |
|---|---|
| `Policy denied` | NetworkPolicy/CNP |
| `Service backend not found` | EndpointSlice 为空 |
| `No route to host` | 路由/underlay |
| `MTU exceeded` | MTU |

### 第 7 步：看是不是“只有某些节点/客户端不通”

重点查：

```bash
kubectl -n <ns> get svc <svc> -o jsonpath='{.spec.internalTrafficPolicy}{"\n"}'
kubectl -n <ns> get svc <svc> -o jsonpath='{.spec.externalTrafficPolicy}{"\n"}'
```

- `internalTrafficPolicy: Local`：只选本节点后端；
- `externalTrafficPolicy: Local`：外部流量只落到有后端的节点；
- `sessionAffinity: ClientIP`：同一客户端固定后端，后端挂了会持续失败；
- `publishNotReadyAddresses: true`：NotReady 也发布，可能把流量打到没准备好的 Pod。

还要看该节点的 Cilium：

```bash
kubectl -n kube-system exec <该节点cilium> -- cilium-dbg status
```

---

## 五、判读表

| 现象 | 大概率原因 | 先查 |
|---|---|---|
| `getent` 超时/NXDOMAIN | CoreDNS/53 策略/resolv.conf | coredns pod、endpointslice、policy |
| 解析到 ClusterIP，connection refused | 后端没监听/端口错 | `ss -lntp`、targetPort |
| 解析到 ClusterIP，timeout | 无后端/策略/路由 | endpointslice、`cilium service list` |
| 解析到 Pod IP | Headless，正常 | — |
| 只有某节点不通 | `internalTrafficPolicy: Local` | Service spec、该节点 agent |
| 只有某 namespace 不通 | NetworkPolicy | `get networkpolicy -A` |
| 间歇性失败 | conntrack/DNS 上游/丢包 | monitor、coredns 日志 |
| 小请求通、大响应卡 | MTU | `ping -M do -s` |
| 老连接失败、新连接正常 | conntrack 残留 | `bpf ct list` |
| CoreDNS 日志有外部域名超时 | 公网 DNS 上游，不影响集群 DNS | 看解析的具体域名 |

---

## 六、命令清单

```bash
# 1. DNS 是否正常
kubectl -n <ns> exec <pod> -- \
  getent hosts <svc>.<ns>.svc.cluster.local
kubectl -n <ns> exec <pod> -- cat /etc/resolv.conf

# 2. Service 定义
kubectl -n <ns> get svc <svc> -o wide
kubectl -n <ns> get svc <svc> -o json | jq '{
  clusterIP:.spec.clusterIP,
  selector:.spec.selector,
  ports:.spec.ports,
  internalTrafficPolicy:.spec.internalTrafficPolicy,
  externalTrafficPolicy:.spec.externalTrafficPolicy
}'

# 3. 后端列表
kubectl -n <ns> get endpointslice \
  -l kubernetes.io/service-name=<svc> -o wide
kubectl -n <ns> get endpointslice \
  -l kubernetes.io/service-name=<svc> -o yaml

# 4. 后端 Pod 是否监听
kubectl -n <ns> get pods -o wide --show-labels
kubectl -n <ns> exec <backend-pod> -- ss -lntp

# 5. Cilium 数据面
kubectl -n kube-system exec <cilium> -- \
  cilium-dbg service list | grep <clusterIP>
kubectl -n kube-system exec <cilium> -- \
  cilium-dbg bpf lb list --frontends | grep <clusterIP>
kubectl -n kube-system exec <cilium> -- \
  cilium-dbg bpf lb list --backends

# 6. 策略与 drop
kubectl get networkpolicy -A
kubectl get ciliumnetworkpolicy -A
kubectl -n kube-system exec <cilium> -- cilium-dbg monitor --type drop

# 7. kube-proxy 环境
iptables-save -t nat | grep -E 'KUBE-SERVICES|KUBE-SVC|KUBE-SEP'
ipvsadm -Ln
```

---

## 七、常见误区

### 7.1 “CoreDNS Pod Running，所以 DNS 一定正常”

Running 不等于能解析。要实际查：

```bash
kubectl -n <ns> exec <pod> -- getent hosts <svc>.<ns>.svc.cluster.local
```

### 7.2 “CoreDNS 日志有 ERROR，所以集群 DNS 坏了”

先看报错的是哪个域名：

- `cluster.local` 报错 → 可能是集群 DNS/策略/数据面；
- 外部域名（`opencode.ai`、`open.feishu.cn`）超时 → 多半是公网 DNS 上游。

### 7.3 “Service 不通就是 CoreDNS 异常”

解析成功但连接失败，CoreDNS 已经完成工作了。问题在 Endpoint/端口/策略/数据面。

### 7.4 “Headless Service 返回 Pod IP 是异常”

`clusterIP: None` 的 Headless Service 本来就返回 Pod IP，属于正常。

### 7.5 “ClusterIP 应该能在网卡上看到”

ClusterIP 是虚拟 IP，通常不会出现在 `ip addr` 里，由 kube-proxy/Cilium 在数据面拦截。

### 7.6 “Endpoints 和 EndpointSlice 是两套机制”

EndpointSlice 是新 API；`Endpoints` 是旧对象，`v1.33+` 已 deprecated。
语义一样：都是 Service 的后端地址列表。

### 7.7 “改了 selector，DNS 马上变”

DNS 记录指向 ClusterIP，本身不变；变的是 EndpointSlice 和后端列表。
客户端解析结果通常仍是同一个 ClusterIP。

### 7.8 “Service 会实时遍历 Pod”

不会。后端列表由 EndpointSlice controller 维护，数据面只消费 EndpointSlice/规则。

---

## 八、总结

一条排查主线：

```text
getent hosts <svc>
  ├─ 解析失败 → CoreDNS / 53 策略 / resolv.conf
  └─ 解析成功
      ├─ EndpointSlice 为空 → selector / Pod Ready / 标签
      ├─ 有 Endpoint 但连不上 → targetPort / 后端监听 / 策略
      ├─ 只有某节点失败 → internalTrafficPolicy=Local / 该节点 agent
      └─ 间歇失败 → conntrack / DNS 上游 / 丢包 / MTU
```

一句话：

> **CoreDNS 只负责“名字 → ClusterIP”；Service 不通，先看解析是否成功，
> 再看 EndpointSlice、端口、后端监听、策略和 `internalTrafficPolicy`，
> 不要一上来就重启 CoreDNS。**

---

## 相关文档

- [11 · Service 怎么找到 Pod：EndpointSlice、kube-proxy 与 Cilium 对比](11-service-endpointslice-kube-proxy-vs-cilium.md)
- [10 · 网络故障排查](10-network-troubleshooting.md)
- [kube-proxy / Service / iptables 三者关系](notes/kube-proxy-service-iptables-explained.md)
- [02 · Service 访问不通排查顺序](../02-cilium-ebpf/notes/service-troubleshooting-order.md)
- [02 · Service→Pod 数据面与节点 CLI/TC](../02-cilium-ebpf/notes/service-to-pod-datapath-and-node-cli.md)
- [02 · Pod 互通排查：同节点与跨节点](../02-cilium-ebpf/Pod互通排查-同节点与跨节点.md)
- [02 · underlay 与 Cilium native routing / tunnel 的区别](../02-cilium-ebpf/underlay-native-routing-tunnel解析.md)
