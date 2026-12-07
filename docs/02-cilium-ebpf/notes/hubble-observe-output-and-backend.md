# Hubble observe：输出解读、查询后端与数据存储

> 实测环境：m01，Cilium 1.20.4（KPR=True）。
> 姊妹文档：[service-to-pod-datapath-and-node-cli.md](service-to-pod-datapath-and-node-cli.md)
> 讲 CLI 安装与 BPF 表命令；本文讲 `hubble observe` 输出的每个字段、
> 查询后端是什么、数据存在哪、以及"透视"的边界。

---

## 〇、先解决连接问题：节点上跑 hubble observe 报错

```text
$ hubble observe --since 5m
rpc error: ... dial tcp [::1]:4245: connect: cannot assign requested address
```

两层根因（实测）：

1. **Hubble server 不在 TCP 4245，在 unix socket**：

   ```text
   $ ss -tlnp | grep 4245          → 空
   $ ss -lxnp | grep hubble
   u_str LISTEN ... /var/run/cilium/hubble.sock  users:(("cilium-agent",pid=2484))
   ```

   cilium-agent 把 Hubble server 跑在 unix socket 上；`hubble observe`
   不带 `--server` 时默认连 `localhost:4245`——这个地址在本集群不存在。

2. **localhost 解析到 ::1，节点没有 IPv6**：

   ```text
   $ getent hosts localhost
   ::1   localhost ip6-localhost ip6-loopback     ← IPv6 排前面
   $ ip -br addr show lo
   lo   UNKNOWN   127.0.0.1/8                     ← lo 上没有 ::1
   $ ip -br addr | grep -c inet6
   0                                              ← 全节点零 IPv6
   ```

   gRPC 客户端先试 `[::1]:4245`，节点连 IPv6 栈都没有，于是出现这句
   "cannot assign requested address" 的怪错。

**正确姿势（节点本机流日志）**：

```bash
hubble observe --server unix:///var/run/cilium/hubble.sock --since 5m

# 嫌长就 alias
alias hobs='hubble observe --server unix:///var/run/cilium/hubble.sock'
hobs --since 5m --type drop
```

**集群级流日志**（relay 聚合，另开终端）：

```bash
kubectl -n kube-system port-forward svc/hubble-relay 4245:4245
hubble observe --server 127.0.0.1:4245 --since 5m
# 或直接用已保护的 Hubble UI（hubble.xyz，走 oauth2-proxy）
```

---

## 一、输出逐字段解读

以实测行为例：

```text
Dec  7 06:14:34.404: logging/tempo3-block-builder-0:45996 (ID:19952) -> kube-system/coredns-7cf8c6b4bd-5dz89:53 (ID:10724) to-endpoint FORWARDED (UDP)
```

| 位置 | 含义 |
|---|---|
| ① 时间 | 流被观察到的时刻（毫秒级） |
| ② 源 | `命名空间/Pod名:源端口 (ID:identity)` |
| ③ 方向 | `->` 请求 / `<-` 回包 |
| ④ 目的 | 同② |
| ⑤ 去向类别 | `to-endpoint` / `to-network` / `from-endpoint` / `from-network` |
| ⑥ 判定 | `FORWARDED` / `DROPPED` / `REJECTED` |
| ⑦ 协议细节 | `(UDP)` / `(TCP Flags: ACK, PSH)` |

### 名字与 identity

`(ID:19952)` 不是随机数，是 ipcache 里这串标签的**数值化身份**（Policy 按它匹配）：

```bash
cilium-dbg identity list | grep 19952
# 19952  → tempo3 block-builder 的标签集合
cilium-dbg identity list | grep 10724
# 10724  → coredns 的标签集合
```

名字三种形态：

| 形态 | 含义 |
|---|---|
| `logging/tempo3-...:45996` | 本节点 Pod（agent 认识它） |
| `10.0.0.61:46794 (host)` | 宿主机进程（identity=reserved:host） |
| `10.0.0.120:2380 (ID:33554443)` | 远端节点/节点 IP——agent 不解析远端 Pod 名，反查 identity 是 `cidr:10.0.0.120/32`（reserved:remote-node） |

### 去向类别（相对本节点）

| verdict 方向 | 含义 |
|---|---|
| `to-endpoint` | 包**到达本节点某个 Pod**（投递成功） |
| `from-endpoint` | 包**离开本节点某个 Pod** |
| `to-network` | 包**离开本节点**（发往远端/外部） |
| `from-network` | 包**进入本节点**（来自远端/外部） |

回包行 `<-`：`tempo3 <- coredns:53 to-network` = 应答从网络回到本节点、交给 tempo3——
**同一对通信两条流，方向词+箭头配合读**。

### 判定 verdict

| verdict | 含义 |
|---|---|
| `FORWARDED` | 正常放行 |
| `DROPPED (POLICY_DENIED)` | 被 NetworkPolicy 拒绝（最常见） |
| `DROPPED (CT_NEW)` / `INVALID` | conntrack 异常、包非法 |
| `DROPPED (UNSUPPORTED_L3/L4)` | 协议不支持 |
| `REJECTED` | 显式拒绝（RST/ICMP） |

### 一次真实请求 = 两条流

tempo3 block-builder 查 DNS 实测产生 4 组"一问一答"：

```text
06:14:34.404  tempo3:45996 -> coredns:53   to-endpoint FORWARDED (UDP)  ← 请求
06:14:34.404  tempo3:45996 <- coredns:53   to-network FORWARDED (UDP)  ← 应答
06:14:34.405  tempo3:36154 -> coredns:53   to-endpoint FORWARDED (UDP)  ← 并发查询×3
...
```

**每条通信在 hubble 里都是 2 条流（请求+应答）**——`--since 5m` 输出多不是流量大，
是双向计数。系统流量（节点间 etcd 复制、health 探测）同样可见：

```text
10.0.0.61:52674 (host) -> 10.0.0.121:2380 (ID:33554444)  ← m01 apiserver 连 master01 etcd
10.0.0.61:58582 (host) -> 10.244.4.241:4240 (health)     ← cilium-health 探测 worker02
```

这些流**不走 Service**，是节点直连——`(health)` 就是 health 端点。

---

## 二、常用过滤姿势

```bash
HOBS="hubble observe --server unix:///var/run/cilium/hubble.sock"

$HOBS --since 5m --type drop                          # 只看丢包（排障第一命令）
$HOBS --since 5m --to-ip 10.244.3.178                 # 谁在访问 traefik Pod
$HOBS --since 5m --from-pod logging/alloy-lgmwg       # alloy 发出了什么
$HOBS --since 5m --verdict DROPPED --type l3-l4       # 只查被拒的 L3/L4 流
$HOBS --since 5m --protocol UDP --port 53             # DNS 流量
$HOBS --since 5m --not --type l7                      # 排除 L7
```

**排障口诀**：`--type drop` 先看有没有被策略/异常丢的；没有丢再看
`to-endpoint`/`to-network` 哪一段断——**断在哪一段，问题就在哪一段**。

---

## 三、查询后端与数据存储

`hubble observe` 不是查数据库，是一次 **gRPC 流式查询**：

```text
① BPF 程序（TC/socket 钩子）捕获包事件
   → 写内核 perf 环形缓冲（NodeMonitor：64x4096 shared memory / 4 CPUs）
② cilium-agent 读缓冲 → 富化（查 ipcache 补 identity、Pod 名）
   → 写 agent 自己的 Hubble 环形缓冲
③ hubble observe CLI ──gRPC──► 后端：cilium-agent 进程内的
   Hubble server（监听 unix socket /var/run/cilium/hubble.sock）
④ 后端按 --since/--type/--verdict 过滤 → 返回流
```

| 问题 | 答案 |
|---|---|
| 后端是什么 | cilium-agent 进程内的 Hubble server（gRPC），不是独立组件 |
| 数据存哪 | **纯内存环形缓冲**（agent 侧 4095 条），不落盘 |
| 查询怎么工作 | 一次 gRPC 流式查询，`--since` 是后端按时间过滤 |

### 集群级：relay 是第二层后端

```text
各节点 agent（gRPC server，unix socket）
   │  hubble-peer Service（mTLS，10.101.83.228:443）
   ▼
hubble-relay Deployment（v1.20.4，ClusterIP 10.106.71.91:80）
   │  自己也持一份内存环形缓冲 + 聚合全节点流
   ▼
hubble observe --server <relay>:4245 / Hubble UI
```

relay 只是"多节点聚合 + 第二份内存缓冲"，没有 PVC、没有 etcd、没有数据库——
**重启即清空**。

### 三个推论（排障必知）

**1. `--since` 的回看深度 = 缓冲深度，不是时间**

```bash
hubble observe --since 24h   # 不是"查 24 小时前的数据"
                             # 而是"从缓冲里还能看到的起点开始"
```

实测：`Flows/s: 16.96`，4095 条 ≈ **4 分钟左右滚完**。`--since 5m` 实际是
"5m 内还没被覆盖的部分"；高峰期（flows/s 上百）可能只剩几十秒。**查历史流 = 没戏**。

**2. 重启即失忆**

agent/relay/节点重启 → 缓冲清零。崩溃前的丢包流无法事后查询——丢包告警要接
metrics（`hubble-metrics` Service → Prometheus 抓计数），或外部导出。

**3. 为什么后端在 agent 进程里**

流数据本来就是 agent 在内核缓冲区旁边"顺手富化"的，放进程内零拷贝、零网络；
relay 只是把多节点这份数据汇到一处。**没有"Hubble 数据库"这个东西**。

### 想要"留存"怎么办

| 方案 | 做法 |
|---|---|
| metrics 计数 | `hubble-metrics` Service（9965）→ Prometheus 抓 drop/forwarded 计数——趋势和告警走这条 |
| hubble-flow-exporter | 官方工具，把流导出到 Loki/Elasticsearch 等外部存储 |
| OTel 集成 | Cilium 把流发 OTel collector → Tempo/Loki（集群已有 Tempo 管道） |
| UI 实时看 | Hubble UI（hubble.xyz）同样查 relay 内存，无历史 |

---

## 四、"透视"的边界

Hubble 透视的是**经过本节点的流 + L3/L4 语义**，不是应用层说了什么：

| 维度 | 能看到 | 看不到 |
|---|---|---|
| 范围 | 经过本节点的流 | 不经过节点的流量；Pod→公网只在"进出节点"时可见一次 |
| 层级 | L3/L4：IP、端口、TCP flags、verdict、identity | **L7（HTTP 路径/方法）需要 Envoy 在路径上**——本集群 `l7Proxy` 未开，实测 `--type l7` 空 |
| DNS | 查询流（域名→IP）需要 DNS 流开启 | 本集群 DNS 流未开，查询只以 UDP 53 流出现 |
| 集群级 | relay 聚合全节点 | 没 relay 就只有节点本地视角 |

三个重要限制：

1. **环形缓冲会满——流会丢**（实测 `Current/Max Flows: 4095/4095 (100.00%)`）。
   高峰期旧流被覆盖；`--since` 深度随流量速度缩水。
2. **是观测不是控制**：Hubble 只记不改，包照样按 BPF 程序走；想拦流量是
   NetworkPolicy 的事——但两者共用同一套 identity，`DROPPED (POLICY_DENIED)`
   日志能直接告诉你策略为什么拦（kube-proxy 时代完全没有）。
3. **和 tcpdump 的关系**：tcpdump 抓"字节"（裸包，要自己解 IP/端口），
   Hubble 抓"语义"（Pod 名、identity、verdict、丢的原因）。
   排障顺序：先 Hubble 看 verdict 定位丢包段 → 怀疑内核级问题再 tcpdump。

---

## 一句话

**`hubble observe` 的后端 = cilium-agent/relay 进程内的 gRPC 服务，数据 = 内存环形缓冲
（agent 4095 条 + relay 一份），不落盘；`--since` 是"从缓冲起点回看"（本集群约 4 分钟），
重启即失忆，历史留存靠 metrics 计数或外部导出。它透视的是 L3/L4 的流语义——
谁（identity）以什么协议端口访问谁、判定放行还是丢、丢的原因；L7/应用语义要
Envoy 和 tracing 补。**

## 相关文档

- 数据去向决策与 Prometheus 闭环落地（metrics/Loki/OTel 对比 + 告警规则）：
  [hubble-data-pipeline-decision.md](../../04-monitoring-gitops/notes/hubble-data-pipeline-decision.md)
