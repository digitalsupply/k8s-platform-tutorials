# Service 怎么找到 Pod：kube-proxy 规则链 vs Cilium eBPF Map + 节点排障 CLI / TC 入门

> 集群实测：Kubernetes v1.35.9，Cilium 1.20.4（KPR=True，Host BPF，BPF masquerade，native routing），
> kube-proxy 已删除。节点 CLI：`cilium-dbg` / `hubble` 已从镜像复制到 `/usr/local/bin`。
> 日期：2026-12-06

---

## 一、Service 怎么找到 Pod

### 1.1 不变的部分：数据源

不管 Calico 时代还是 Cilium 时代，**Service 自己永远不转发**，它只是 etcd 里的一个声明：

```yaml
spec:
  clusterIP: 10.111.240.160      # 虚拟 IP，没有任何网卡持有它
  selector: app.kubernetes.io/name: traefik
  ports: - port: 443 → targetPort: 8443
```

真正"知道 Pod 在哪"的是 **EndpointSlice**（k8s 1.33+ 默认）：

```bash
kubectl get endpointslice -n traefik -l kubernetes.io/service-name=traefik
# → 10.244.3.178:8443   （traefik Pod 的真实 IP）
```

controller-manager 监听 Pod 变化 → 更新 EndpointSlice → **翻译官** watch 到变化后重写"路由表"。
唯一区别是翻译官把表写到了哪里。

### 1.2 老方式：kube-proxy 翻译成 netfilter 规则链

iptables 模式（本集群 1.29→1.35 升级期间用的就是这个）：

```text
Pod 10.244.5.10 访问 10.111.240.160:443
  │ 包进入宿主机，命中 PREROUTING 钩子
  ▼
KUBE-SERVICES 链        ← 入口：-d 10.111.240.160/32 匹配
  ▼
KUBE-SVC-XXX 链         ← Service 级：statistic 模块随机选一条（负载均衡）
  ▼
KUBE-SEP-XXX 链         ← Endpoint 级：DNAT 改写目标地址
  ▼
目标被改写为 10.244.3.178:8443 → 包继续走路由 → 到达 Pod
```

特点：

- 规则是"链"：沿链逐条匹配，规则越多越慢（本集群当时 800+ 条 `KUBE-*` 规则/节点、341 条 `KUBE-SVC`）；
- 负载均衡靠 `statistic` 模块**随机**选；
- 回包靠 **conntrack** 反查 NAT 记录，把源地址改回 ClusterIP；
- 规则全在宿主机 netfilter 里，Pod 内的包到达节点前就已经被 DNAT。

IPVS 模式（1.29 之前）：Service 表变成内核 IPVS 哈希表（`ipvsadm -Ln` 可见），查找 O(1)，
适合大 Service 规模；但仍要 iptables 辅助 masquerade/NodePort，调试更绕。后来统一迁回
iptables，再后来干脆删了 kube-proxy。

### 1.3 新方式：Cilium 翻译成 eBPF Map

集群现状：

```text
kubectl -n kube-system get ds kube-proxy
# Error from server (NotFound): daemonsets.apps "kube-proxy" not found   ← 已删除

cilium-dbg status:
KubeProxyReplacement: True
Routing: Network: Native   Host: BPF
Masquerading: BPF
```

LB map（`cilium-dbg bpf lb list` 实测，worker01）：

```text
SERVICE ADDRESS              BACKEND ADDRESS (REVNAT_ID) (SLOT)
10.111.240.160:443/TCP (1)   10.244.3.178:8443/TCP (41) (1)     ← traefik Service
10.111.240.160:80/TCP  (1)   10.244.3.178:8000/TCP  (40) (1)   ← traefik 80
10.96.0.10:53/UDP   (2)      10.244.1.97:53/UDP    (27) (2)   ← CoreDNS（远端 master01）
10.111.240.160:443/TCP (0)   0.0.0.0:0 (41) (0) [ClusterIP, non-routable] ← 无活跃端点占位
```

- 左边 ClusterIP，右边 **真实 Pod IP:targetPort**——这就是"Service 找到 Pod"的最终产物；
- `(41)` 是 **REVNAT ID**：回包时把源地址从 Pod IP 改回 ClusterIP，替代 conntrack 反向映射；
- **每个节点都有全量 LB 表**：本节点后端直投，远端后端由 ipcache 引导走 native routing；
- `0.0.0.0:0 [non-routable]` = 该 Service 当前无活跃端点（headless 或暂时无后端）。

ipcache map（`cilium-dbg bpf ipcache list` 实测）：

```text
10.244.3.178/32   identity=64419  tunnelendpoint=0.0.0.0   flags=<none>      ← 本节点，直投
10.244.5.207/32   identity=11380  tunnelendpoint=10.0.0.124 flags=hastunnel ← 远端节点
10.244.3.0/24     identity=2      tunnelendpoint=10.0.0.124 flags=hastunnel  ← 整段 /24
```

回答两个问题："这个 IP 是谁"（identity 是标签集合的数值化，NetworkPolicy 按它匹配）、
"怎么到它"（tunnelendpoint=0.0.0.0 直投；远端 IP 走隧道/native routing）。

BPF conntrack（`cilium-dbg bpf nat list` 实测）：

```text
TCP OUT 10.244.3.157:47306 -> 10.0.0.31:7480 XLATE_SRC 10.0.0.122:47306
TCP IN  10.0.0.31:7480     -> 10.0.0.122:53290 XLATE_DST 10.244.3.179:53290
```

`XLATE_SRC/XLATE_DST` 就是 BPF 版连接跟踪（masquerade + DNAT 状态）。

### 1.4 一次请求的完整链路（用本集群真实 IP）

```text
① Pod 里 curl 10.111.240.160:443（traefik Service）
② cgroup/connect4（socket LB）钩子触发：
   查 LB Map → 后端 10.244.3.178:8443
   ★ 后端在本节点：直接把目标地址写进 socket，包不需要 NAT
   ★ 后端在远端：查 ipcache → native routing 直达
③ 包到达宿主机网卡（远端后端情形）：
   TC egress 做 SNAT/masquerade（masquerade=BPF）
④ 到达 worker01 上的 traefik Pod
⑤ 回包：REVNAT Map（id=41）把源地址改回 10.111.240.160
```

### 1.5 两代对比

| 项 | Calico + kube-proxy(iptables) | Cilium KPR |
|---|---|---|
| "路由表"载体 | netfilter 规则链（800+ 条 KUBE-*） | BPF Map（LB/ipcache/conntrack/REVNAT） |
| 表由谁维护 | kube-proxy DaemonSet | Cilium Agent（同一 DaemonSet 形态） |
| 数据源 | Service + EndpointSlice | 完全相同 |
| 查找开销 | 沿链匹配，O(规则数) | 哈希 Map 查找，O(1) |
| 负载均衡 | statistic 随机 | Map 里 Random（本集群）/ Maglev |
| 回包还原 | conntrack 反查 | REVNAT Map + BPF conntrack |
| Socket 级优化 | 无 | 有（本节点后端免 NAT） |
| 策略执行 | iptables/Calico 规则 | 按 identity 的 BPF 程序 |
| 排障命令 | `iptables-save \| grep KUBE` | `cilium-dbg bpf lb list` 等 |

---

## 二、Cilium 哪些能力取代了 kube-proxy；Calico 模式下 kube-proxy 做了什么

### 2.1 取代关系

| kube-proxy 的职责 | Cilium 的对应能力 | 挂载点 |
|---|---|---|
| ClusterIP 的 VIP→Pod DNAT | **BPF LB map** | cgroup/socket + TC |
| NodePort / LoadBalancer / externalIPs | 同一张 LB map + NodePort 监听（30000–32767） | TC ingress |
| 后端选择（statistic 随机） | LB map 的 backend 列表，Random（可切 Maglev） | socket/TC |
| 回包还原 VIP（conntrack） | **REVNAT map**：每个 Service 一个 ID | TC |
| 连接跟踪 / masquerade | **BPF conntrack**（`bpf nat list` 的 XLATE）+ **BPF masquerade**（已开） | TC egress |
| 本节点后端优化 | **Socket LB**（`Socket LB: Enabled, Coverage: Full`）：发起连接时 socket 层直接定向 | cgroup/connect4 |
| 宿主机路由 | **eBPF host routing**（`Host: BPF`） | BPF host route |
| Service 健康检查 | Cilium health daemon（6/6 reachable） | — |

关键认知：**kube-proxy 从来不管 CNI**。它只做"Service 翻译"；Pod 网卡、路由、NetworkPolicy
在 Calico 时代是 Calico felix 干的活。所以 Cilium 取代 kube-proxy 的同时是"CNI + kube-proxy
合体"——这也解释了迁移为什么要全量重启 Pod。

### 2.2 Calico 模式下 kube-proxy 在做什么

每节点一个 DaemonSet，watch API Server 的 Service/EndpointSlice，只往本节点 netfilter 写规则：

```text
ClusterIP DNAT:   KUBE-SERVICES → KUBE-SVC-xxx → KUBE-SEP-xxx（当时 341 条 KUBE-SVC、825 条 KUBE-*）
NodePort:        KUBE-NODEPORTS 链
LoadBalancer:    同上 + externalIPs 规则
Masquerade 标记:  KUBE-MARK-MASQ（节点访问 Service 时打 mark，由 iptables MASQUERADE 执行）
回包还原:         conntrack 反查 NAT 记录
```

三种模式只是"写表方式"不同：

| 模式 | 表载体 | 本集群轨迹 |
|---|---|---|
| iptables | netfilter 链，沿链匹配 | 1.29→1.35 升级时从 IPVS 迁回这个 |
| IPVS | 内核 IPVS 哈希表 + iptables 辅助 | 1.29 之前 |
| nftables | nft 规则 | 曾试过，规则为空回退 |

它**不做**的事：Pod IP 分配（IPAM 是 Calico 的）、Pod 间路由（Calico BIRD/IPIP）、
NetworkPolicy（Calico `cali-*` 链）。所以"Calico + kube-proxy"是两个组件拼出来的网络。

---

## 三、cilium-dbg 只能在 Cilium Pod 里用吗？节点 CLI 怎么装

### 3.1 默认只能在 Pod 里

实测 worker01 节点：`ls /usr/bin | grep -iE 'cilium|hubble'` → **none**。
二进制打包在 cilium-agent 镜像里，且靠本地 unix socket
`/var/run/cilium/cilium.sock` 连本节点 agent，所以必须在能访问 agent socket 的地方跑。

agent 本身是 **hostNetwork Pod**（实测 `hostNetwork=true`，挂载 `/sys/fs/bpf`、
`/var/run/cilium` 等），所以 Pod 里的视角 = 节点视角，不需要 nsenter 进 netns。

### 3.2 节点 CLI 全套安装（已实测：6 节点全装）

镜像里共 10 个 cilium* 可执行文件，其中 6 个是 CLI 套件：

| 程序 | 用途 |
|---|---|
| `cilium-dbg` | 主调试工具：status / bpf lb / ipcache / nat / endpoint / service / identity |
| `cilium` | symlink → cilium-dbg（镜像里就是这样） |
| `hubble` | 流日志：`observe --since` / `--type drop` / `--to-ip` |
| `cilium-health` | 集群健康：`cilium-health status`（节点间连通） |
| `cilium-health-responder` | 健康探测进程本体（调试 health 问题时可手动起） |
| `cilium-bugtool` | 一键收集全套诊断（bpf 表 + 日志 + 内核信息），提 issue 用 |

**不装**：`cilium-agent`（agent 进程本体）、`cilium-envoy` + 两个 envoy 辅助程序（Envoy 数据面本体）、
`cilium-mount`/`cilium-sysctlfix`（agent 启动时的一次性 helper）——运行时组件，无 CLI 用途。

```bash
# 1) 从某节点的 cilium pod 拷出（hostNetwork Pod，socket 节点可直接用）
POD=$(kubectl -n kube-system get pod -l k8s-app=cilium \
  --field-selector spec.nodeName=m01 -o jsonpath='{.items[0].metadata.name}')
for b in cilium-dbg cilium hubble cilium-health cilium-health-responder cilium-bugtool; do
  kubectl cp kube-system/$POD:/usr/bin/$b /tmp/$b
done

# 2) 本机安装
cp /tmp/cilium-dbg /tmp/hubble /tmp/cilium-health \
   /tmp/cilium-health-responder /tmp/cilium-bugtool /usr/local/bin/
chmod 755 /usr/local/bin/cilium-dbg /usr/local/bin/hubble \
           /usr/local/bin/cilium-health /usr/local/bin/cilium-health-responder \
           /usr/local/bin/cilium-bugtool
ln -sf cilium-dbg /usr/local/bin/cilium

# 3) 分发其余节点（ssh + scp）
for ip in <其余节点 IP...>; do
  scp -q /tmp/cilium-dbg /tmp/hubble /tmp/cilium-health \
        /tmp/cilium-health-responder /tmp/cilium-bugtool root@$ip:/usr/local/bin/
  ssh root@$ip 'chmod 755 /usr/local/bin/cilium-* /usr/local/bin/hubble && ln -sf cilium-dbg /usr/local/bin/cilium'
done
```

验证（6 节点全部实测通过）：

```text
$ cilium-dbg version
Client: 1.20.4 beb276d2 ...   Daemon: 1.20.4 beb276d2 ...
$ hubble version
hubble v1.20.4@HEAD-beb276d2 compiled with go1.26.10
$ cilium-health status
Cluster health: 6/6 reachable
$ cilium-bugtool --help   → ok
```

**节点上跑 cilium-dbg = 进该节点 agent 的视角**，和 `kubectl exec` 等价。

### 3.3 hubble 的两个层次

- 节点本地流日志：`hubble observe --since 5m`（镜像里自带 CLI）；
- 集群级观测：经 hubble-relay（`hubble observe --server <relay>:4245`）或 Hubble UI；
- cilium-operator 是控制面组件（2/2），**不是每节点**，别在节点上找它；
- cilium-health 只做集群健康探测，不用于排障命令。

### 3.4 为什么要"每节点一份"？数据面是每节点独立的

Cilium 的数据面**每节点独立**：每节点 agent 有自己的 BPF Map（LB/ipcache/nat）、
自己的 endpoint、自己的 /24。CLI 只是连**本机 socket**
`/var/run/cilium/cilium.sock` 的客户端——实测对比：

```text
m01     endpoint list → 只有 m01 的 Pod（10.244.0.x），IPAM: 10.244.0.0/24
worker01 endpoint list → 只有 worker01 的 Pod，IPAM: 10.244.3.0/24
```

在 m01 上跑 `cilium-dbg bpf lb list` 永远看不到 worker01 的表——
**没有"中央查询"这条路**，agent 之间不同步 BPF Map（同步的是 CiliumNode/identity
这类控制面数据）。

三种等价入口（选一个）：

| 方式 | 命令 | 要不要装节点 CLI |
|---|---|---|
| kubectl exec（零安装） | `kubectl -n kube-system exec <该节点的cilium-pod> -- cilium-dbg bpf lb list` | 不用 |
| 节点 CLI（本文已装） | `ssh worker01 && cilium-dbg bpf lb list` | 要 |
| 批量脚本 | 循环 ssh 或循环 kubectl exec | 都不装也行 |

**例外——集群级视图不需要逐节点**：hubble-relay 聚合全集群流日志
（`hubble observe --server <relay>:4245` 或 UI）。数据面表必须到对应节点，
流量观测可以一处看全集群。

升级 cilium 后节点二进制不会自动更新，按同样流程重新拷一次即可。

---

## 四、节点 CLI 常用命令（本集群实测输出）

### 4.1 总览

```bash
cilium-dbg status
```

```text
KubeProxyReplacement: True [eth0 10.0.0.61 10.0.0.168 (Direct Routing)]
Routing:    Network: Native   Host: BPF
Masquerading: BPF [eth0] 10.244.0.0/16
IPAM: IPv4: 4/254 allocated from 10.244.0.0/24
```

一行行对应 kube-proxy 的接管状态。**每节点输出不同**（IPAM 每节点 /24），查谁就看谁。

### 4.2 Service→后端汇总

```bash
cilium-dbg service list
```

```text
ID    Frontend                  Service Type   Backend
3     10.101.24.239:3500/TCP    ClusterIP      1 => 10.244.3.183:3500/TCP (active)
                                               2 => 10.244.4.156:3500/TCP (active)
                                               3 => 10.244.5.190:3500/TCP (active)
```

LB map 的可读汇总，三后端分布在三个节点——与 EndpointSlice 对应，但是
"已写进内核、正在生效"的版本。kube-proxy 时代等价物：`iptables-save | grep KUBE-SVC`。

### 4.3 原始 LB 表

```bash
cilium-dbg bpf lb list
```

见 §1.3 的真实输出：ClusterIP→Pod IP、REVNAT ID、远端后端条目、无端点占位。

### 4.4 IP→身份+路径

```bash
cilium-dbg bpf ipcache list
```

见 §1.3：identity + tunnelendpoint。本节点直投 vs 远端走隧道/native routing。

### 4.5 BPF conntrack

```bash
cilium-dbg bpf nat list
```

见 §1.3：XLATE_SRC（出节点 SNAT=BPF masquerade）/ XLATE_DST（外部 DNAT）。

### 4.6 身份表

```bash
cilium-dbg identity list
```

```text
263  k8s:app.kubernetes.io/name=vertical-pod-autoscaler ...（一串标签）
```

identity = 标签集合的数值化。NetworkPolicy 不再按 IP 匹配（IP 会变），按 identity 匹配——
policy 计算和转发查表共用 ipcache，这是 Calico 时代"路由表 + 策略表 + Service 表"三表合一。

### 4.7 本节点端点

```bash
cilium-dbg endpoint list
```

```text
ENDPOINT  POLICY(ingress)  IDENTITY  LABELS...                IPv4        STATUS
8         Disabled         6575      k8s:app=...tempo(memcached) 10.244.3.77  ready
```

本节点每个 Pod 一个 endpoint，带 policy enforcement 状态和完整标签。
endpoint 不 ready = CNI 没建好；identity=5（reserved:init）= 还在初始化。

### 4.8 流日志

```bash
hubble observe --since 5m --type drop          # 本节点丢包
hubble observe --since 5m --to-ip 10.244.3.178 # 到 traefik 的流
# 集群级：hubble observe --server <relay>:4245，或走 hubble.xyz UI
```

socket LB 和 LB map 的动作全部可观测——谁访问了哪个 Service、被策略丢了没、TCP 重传。
这是 kube-proxy 时代完全没有的（iptables 只留 reject/drop 日志）。

### 4.9 集群健康

```bash
cilium-health status    # 6/6 reachable（替代 Calico health check 的角色）
```

### 4.10 排障习惯差异

老习惯本机 `iptables-save | grep KUBE` 现在只会看到 kubelet 的 8 条基线规则。
换成**先指定节点**再查对应 agent——这是从 kube-proxy 迁移过来最大的习惯差异。

---

## 五、TC / ingress / egress 是什么

### 5.1 TC 本体

TC = Traffic Control，本是 Linux 的流量控制子系统（`fq`、`fq_codel`、`htb` 等 qdisc），
但它提供了 eBPF 的 TC hook：**在网卡收发包的路径上挂程序**。

内核处理包的流水线：

```text
网卡收到包
  ├─ XDP（最早时机，还在驱动层）
  ├─ TC ingress（刚进内核，还没路由）      ← BPF 程序 cil_from_netdev
  ├─ 路由决策
  ├─ TC egress（要从网卡发出去了）         ← BPF 程序 cil_to_netdev
  └─ 发包
```

### 5.2 ingress / egress 的确切语义

| 方向 | 内核路径 | 典型用途 |
|---|---|---|
| **TC ingress** | 包刚被网卡接收、进协议栈**之前** | DNAT、丢非法包、策略入口、识别外部流量 |
| **TC egress** | 包路由完成、即将从网卡发出**之前** | SNAT/masquerade、出口策略、标记包 |

对 **eth0**（宿主机对外网卡）：ingress = 别人发给本节点的包；egress = 本节点发出去的包。
对 **veth**（Pod 侧网卡，宿主机侧）：进 veth = 从 Pod 收到包；出 veth = 发给 Pod。
方向永远以**被查看的那一端**为准——排障最易混的点。

### 5.3 Cilium 的程序布局（实测 worker01）

```text
$ tc qdisc show dev eth0
qdisc fq 889a: root ...                 ← 内核默认流量整形（fq = Fair Queue，与 BPF 无关）
qdisc clsact ffff: parent ffff:fff1    ← Cilium 的 BPF 挂载点

$ tc filter show dev eth0 ingress
filter protocol all pref 1 bpf chain 0 handle 0x1 cil_from_netdev-eth0 direct-action id 604
$ tc filter show dev eth0 egress
filter protocol all pref 1 bpf chain 0 handle 0x1 cil_to_netdev-eth0  direct-action id 609
```

Cilium 在每个网卡挂一对程序，命名规律 `<方向>_<网卡名>`：

| 程序位置 | 职责（对照 kube-proxy 时代） |
|---|---|
| eth0 ingress | 外部进来的包：NodePort/LB VIP 命中后 DNAT、集群入口策略 |
| eth0 egress | Pod 出节点时 SNAT/masquerade（`Masquerading: BPF` 在此做）、出口策略 |
| veth ingress（宿主机侧） | 来自 Pod 的包：查 ipcache 做策略、决定直投还是隧道 |
| veth egress（宿主机侧） | 发往 Pod 的包：DNAT 到后端、REVNAT 还原 |

### 5.4 clsact：为什么 qdisc 显示 ffff:

普通 qdisc 是排队用的，一个网卡只能一个 root qdisc；Cilium 要挂程序但不消耗队列，
于是用 **clsact 特殊 qdisc**——不排队，纯粹是 TC ingress/egress 两个分类钩子的容器。
`tc filter show dev eth0 ingress` 的 `chain 0` 就是 clsact 下的 ingress 链。

### 5.5 TC vs XDP

| | XDP | TC |
|---|---|---|
| 时机 | 网卡驱动最早（包还没进协议栈） | 进/出协议栈，路由前后 |
| 能力 | 只能丢/转发/重定向，一般做不了 NAT | 能 DNAT/SNAT、查路由、改包 |
| 本集群 | `XDP Acceleration: Disabled` | **主战场** |

Service 的 DNAT、masquerade 必须等路由决策完成，所以 Cilium 的 KPR 全靠 TC；
XDP 只用于 DSR 加速或早期 drop，网卡/规模不支持时关掉。

### 5.6 TCX 与 Legacy TC（本集群两节点实测不一致）

- **Legacy TC**（worker01）：老方式，创建 clsact qdisc，程序挂 clsact 的 ingress/egress 链；
- **TCX**（m01）：新方式，走 eBPF link（`bpftool link show | grep cil_`），程序生命周期
  与网卡绑定更干净，不依赖 clsact 兼容性包袱。同版本集群混跑正常，排障别假设所有节点一样。

---

## 一句话总结

"Service 找到 Pod"的数据源（EndpointSlice）从来没变，变的是翻译官把这张表写到了
netfilter 规则链还是 BPF Map；查表从"沿链走"变成"eBPF 程序在包和 socket 上直接哈希查表"。
节点上装好 `cilium-dbg`/`hubble` 后，排障 = 指定节点 → 看 LB/ipcache/nat 三张表 →
TC ingress/egress 程序确认挂载，再配合 hubble 看流。
