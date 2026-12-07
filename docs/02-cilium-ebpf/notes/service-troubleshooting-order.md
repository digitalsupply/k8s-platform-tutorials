# Service 访问不通：从 ClusterIP 开始还是从 Endpoints 开始？

> 结论先行：**从 Endpoints 开始**。ClusterIP 存在性只花 5 秒确认一下就够——
> 空端点 = 配置问题，数据面根本没参与；非空 = 数据面问题。
> 先测 ClusterIP 连通性会把两类问题混在一起。
>
> 实测环境：v1.35.9 + Cilium 1.20.4（KPR=True），命令同样适用于 Calico/kube-proxy 时代。

---

## 判定树

### 第 0 步：确认 Service 契约存在（5 秒）

```bash
kubectl get svc -n traefik traefik
# 10.111.240.160  ports: 80→web(8000) 443→websecure(8443)
```

ClusterIP 是否分配、端口对不对。**别 ping ClusterIP**——它不是任何网卡上的地址，
ICMP 无意义，要测就测 TCP 连端口。

### 第 1 步（关键）：Endpoints / EndpointSlice

```bash
kubectl get ep -n traefik traefik
# traefik   10.244.3.178:8443,10.244.3.178:8000   ← 有端点
```

**空端点 → 停，配置问题，别看数据面**。按这个顺序查：

```bash
kubectl get pods -n traefik --show-labels          # Pod Ready 吗
kubectl describe svc traefik -n traefik             # selector 与 Pod 标签对得上吗
kubectl get endpointslice -n traefik -l kubernetes.io/service-name=traefik
```

典型三因：selector 拼错、Pod 未 Ready（含 CrashLoop）、`targetPort` 写错
（Service 端口对但 targetPort 对不上容器端口）。这些在 Cilium/Calico/kube-proxy
时代**完全一样**——数据面再健康也修不了空端点。

### 第 2 步：端点非空 → 从"发起方"开始测

```bash
# a) Pod 内测（最接近应用视角）
kubectl run netshoot --rm -it --image=busybox:1.36 --restart=Never -- \
  wget -T3 -qO- http://10.111.240.160:80 || echo FAIL

# b) 节点测（宿主机视角）
curl -s -o /dev/null -w '%{http_code}\n' http://10.111.240.160:80
```

分流：

- **Pod 内不通、节点通** → Pod 侧问题：NetworkPolicy（查
  `cilium-dbg endpoint list` 的 POLICY 列、hubble drop）、Pod netns/路由；
- **节点也不通** → 节点数据面问题，进第 3 步。

### 第 3 步：Cilium 时代查"运行时翻译表"（替代老习惯 iptables-save）

**在发起方所在节点**查：

```bash
ssh worker01   # 包从哪来就查哪台
cilium-dbg service list | grep 10.111.240.160
cilium-dbg bpf lb list | grep 10.111.240.160
# 10.111.240.160:443/TCP (1)  10.244.3.178:8443/TCP (41) (1)  ← 正常
# 10.111.240.160:443/TCP (0)  0.0.0.0:0 (41) (0) [non-routable] ← 异常
```

判定：

| 现象 | 含义 |
|---|---|
| Endpoints 有、但本节点 LB 表是 `0.0.0.0:0 [non-routable]` | agent 没同步到端点（刚起 Pod/Cilium 重启/agent 异常），`cilium-dbg status` 看控制器健康 |
| LB 表正常但连不通 | 策略丢包或路由问题 → `hubble observe --since 2m --to-ip 10.244.3.178` 看 drop verdict |
| 远端后端不通 | `cilium-dbg bpf ipcache list` 看 tunnelendpoint，native routing 下查节点间路由/防火墙 |

---

## 为什么不是从 ClusterIP 开始

ClusterIP 是**纯抽象地址**：它"能不能用"完全取决于 Endpoints——

```text
Service（契约）── 有 selector ──► EndpointSlice（实现状态）
                                   │
                                   ├─ 空 ──► 配置问题，BPF/LB 表不参与
                                   └─ 非空 ──► 数据面把 VIP→Pod 翻译好
```

先测 ClusterIP 连通性，等于假设"实现状态没问题"直接测翻译层——翻译层
报错时你分不清是端点没有还是翻译坏了。**Endpoints 是最便宜的分流点**：
5 秒看 `kubectl get ep`，空则一切数据面命令都是白跑。

## 与老方式的对应

kube-proxy 时代的同一判定树只是第 3 步换命令：

```bash
# 老：节点规则链
iptables-save | grep KUBE-SVC | grep <clusterIP hex>

# 新：节点 agent 的 BPF Map（每节点独立，先到对应节点）
cilium-dbg bpf lb list | grep <clusterIP>
```

判定逻辑不变：**契约 → 实现状态 → 发起方连通 → 翻译表 → 策略/路由**。

## 相关文档

- Service→Pod 的完整链路与 kube-proxy/Cilium 对比：
  [07-networking/11-service-endpointslice-kube-proxy-vs-cilium.md](../../07-networking/11-service-endpointslice-kube-proxy-vs-cilium.md)
- Service 不通的分层排查（DNS / EndpointSlice / 后端 / 策略）：
  [07-networking/12-service-dns-endpoint-troubleshooting.md](../../07-networking/12-service-dns-endpoint-troubleshooting.md)
- 节点 CLI 安装与 BPF 表命令：[service-to-pod-datapath-and-node-cli.md](service-to-pod-datapath-and-node-cli.md)
