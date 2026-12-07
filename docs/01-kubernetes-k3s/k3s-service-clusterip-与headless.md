# Service：普通 ClusterIP 与 Headless 的区别，及本集群实例对比

> 本章用**本集群真实数据**对比两种 Service：普通 ClusterIP 与 Headless（`clusterIP: None`）。
> 重点澄清一个常见误区：**headless ≠ 专给有状态 Pod 区分名字**。headless 的两种用法、
> "区分"的本质，以及 CNPG 这类有状态服务为何反而用 ClusterIP，都在本章讲清。

## 1. 核心概念：headless 的本质

headless 的**本质只是"无 VIP + DNS 返回所有后端 IP"**，它**本身不负责"区分每个 Pod"**。
能不能按名字区分每个 Pod，取决于**后端有没有稳定名字（是否 StatefulSet Pod）**——
这是 headless 与 StatefulSet 稳定网络标识**组合**出来的能力，不是 headless 自带的。

| | 普通 ClusterIP | Headless（`clusterIP: None`） |
|---|---|---|
| ClusterIP | 分配虚拟 IP（如 `10.106.132.62`） | 不分配（`None`） |
| kube-proxy | 为该 VIP 建 DNAT 负载均衡规则 | 不建规则（无 VIP 可 DNAT） |
| 负载均衡在哪 | kube-proxy 在 VIP 层透明负载均衡 | 客户端/DNS 拿到多个后端 IP，自行选择 |
| DNS | 1 条 A 记录 → ClusterIP | N 条 A 记录 → 各后端 IP |

## 2. headless 的两种用法（关键）

| | **用法 A：稳定名**（有状态，按名字定位特定 Pod） | **用法 B：集合遍历**（无状态/节点级，按 IP 集合处理） |
|---|---|---|
| 后端 | **StatefulSet Pod**（稳定有序名 pod-0/pod-1） | 节点 / 无稳定名的 Pod |
| selector | **有**，端点由 Pod 自动填充 | **常无 selector**，端点手动维护 |
| DNS | **每个 Pod 独立名**：`pod-0.svc…`、`pod-1.svc…` | **所有 IP 挂同一个服务名** |
| 怎么区分 | 按**稳定 DNS 名**精确定位到特定 Pod | 按** IP 本身**区分；客户端遍历整个集合 |
| 本集群实例 | `kafka/my-cluster-kafka-brokers` | `kube-system/prometheus-kubelet`、`logging/loki-memberlist` |

> 纠正一个误解：`prometheus-kubelet` 的多条 A 记录**并不相同**，是 6 个不同的节点 IP；
> 它们共享同一个 DNS 名，但** IP 本身就区分了它们**，不需要给每个起名字。

## 3. 用法 A：稳定名 —— `kafka/my-cluster-kafka-brokers`

headless + **有 selector**，后端是 StatefulSet Pod，每个 broker 有**稳定有序名**，
于是 DNS 给每个 Pod 独立名，能**按名字精确定位**。

```yaml
# kubectl get svc my-cluster-kafka-brokers -n kafka -o yaml（关键部分）
spec:
  clusterIP: None          # 无头
  selector:                # 有 selector，端点由 broker Pod 自动填充
    ...
  ports:
    - port: 9092   # 客户端
    - port: 9093   # 控制器
    - port: 9090   # 管理
```

- **本集群当前是单 broker**：Strimzi 用 `kafkaNodePools` 定义节点池，只有一个池
  `single-pool`、副本数为 1，Pod 名规则为 `<集群名>-<池名>-<序号>`，因此**只有
  `my-cluster-single-pool-0`，没有 `-1`**。Endpoint 为 `10.244.5.177`。
- **把池副本数调大（如 `replicas: 3`）后**，才会出现 `-0`、`-1`、`-2`，此时每个 broker
  才有**独立稳定的 DNS 名**（注意：`-1`、`-2` 是扩副本后的假设情形，当前集群并不存在）：
  ```
  my-cluster-single-pool-0.my-cluster-kafka-brokers.kafka.svc.cluster.local → broker-0 的 IP
  my-cluster-single-pool-1.my-cluster-kafka-brokers.kafka.svc.cluster.local → broker-1 的 IP
  my-cluster-single-pool-2.my-cluster-kafka-brokers.kafka.svc.cluster.local → broker-2 的 IP
  ```
- 集群内组件可按名字**精确连到指定 broker**；Pod 重建后 DNS 名不变。这才是"有状态、区分不同 Pod"。

## 4. 用法 B：集合遍历 —— `kube-system/prometheus-kubelet`

headless + **无 selector**，端点是**手动维护的节点 IP**。DNS 把全部 IP 挂在一个服务名下返回，
客户端（Prometheus）拿到"一组 IP"，**逐个抓取**，不需要按名字区分。

```yaml
# kubectl get svc prometheus-kubelet -n kube-system -o yaml（关键部分）
spec:
  clusterIP: None        # 无头
  # 无 selector：端点不从 Pod 自动填充，而是手动维护的节点 IP
  ports:
    - port: 10250   # kubelet
    - port: 4194
    - port: 10255
```

- **后端 Endpoints**（实测，6 个，全是节点 IP）：
  ```
  10.0.0.61, 10.0.0.120, 10.0.0.121, 10.0.0.122, 10.0.0.123, 10.0.0.124
  ```
- **实测 DNS**（集群内 `getent`，6 条 A 记录，同一服务名）：
  ```
  10.0.0.61     prometheus-kubelet.kube-system.svc.cluster.local
  10.0.0.120    prometheus-kubelet.kube-system.svc.cluster.local
  10.0.0.121    prometheus-kubelet.kube-system.svc.cluster.local
  10.0.0.122    prometheus-kubelet.kube-system.svc.cluster.local
  10.0.0.123    prometheus-kubelet.kube-system.svc.cluster.local
  10.0.0.124    prometheus-kubelet.kube-system.svc.cluster.local
  ```
- **为什么用 headless 不用普通 ClusterIP**：普通 ClusterIP 只给 1 个 VIP、kube-proxy 负载均衡，
  Prometheus **拿不到完整节点清单、也无法逐节点独立抓取**；headless 直接吐全部 IP，
  才能对每个 kubelet 单独抓取、单独打标签。"这是哪个节点"靠抓取到的指标里 kubelet 上报的
  node 名识别，**不靠 DNS 名**。

**同类实例**：`logging/loki-memberlist`（headless，3 个 Pod IP：`10.244.3.70`、`10.244.4.126`、
`10.244.4.29`），Loki 各成员用 memberlist 协议互相发现、组成集群，拿到完整成员列表后直连彼此。

## 5. 有状态 ≠ 一定 headless：CNPG 用 ClusterIP 浮动主库

本集群的 CNPG（`pg16-ceph`）是**有状态数据库，却用 ClusterIP，不是 headless**——
这是有状态服务的**另一种寻址模式**：

```yaml
# kubectl get svc pg16-ceph-rw -n cnpg-system（关键）
spec:
  clusterIP: 10.111.4.92
  selector:
    cnpg.io/instanceRole: primary   # 始终指向当前主库
# kubectl get svc pg16-ceph-ro -n cnpg-system
spec:
  clusterIP: 10.99.172.229
  selector:
    cnpg.io/instanceRole: replica   # 指向副本
```

- 后端 Pod：`pg16-ceph-3`、`pg16-ceph-4`（有稳定序号名）。
- CNPG 用 **controller 动态更新 selector 匹配的 Pod**：主库切换时，`pg16-ceph-rw` 这个
  **ClusterIP VIP 不变**，只是 selector 自动指向新的主库 Pod（"浮动主库"）。
- 客户端始终连稳定的 VIP，**不关心当前主库是哪个 Pod**——与 headless"按 Pod 名直连"是两种思路。

**三种有状态寻址模式对比**：

| 模式 | 机制 | 客户端视角 | 本集群实例 |
|---|---|---|---|
| headless + 稳定名 | StatefulSet 稳定名，按 Pod 名直连 | 按名精确定位特定 Pod | Kafka brokers |
| ClusterIP 浮动主库 | VIP 不变，controller 改 selector 指向新主库 | 连稳定 VIP，主库在背后漂移 | CNPG pg16 |
| 普通 ClusterIP | VIP + kube-proxy 负载均衡 | 连 VIP，透明分流 | compassio-frontend |

## 6. 实测 DNS 对比（同一 pod 内 getent）

```bash
# 普通 ClusterIP：1 条 A 记录（ClusterIP）
$ kubectl exec -n compassio compassio-backend-... -- getent hosts \
    compassio-frontend.compassio.svc.cluster.local
10.106.132.62   compassio-frontend.compassio.svc.cluster.local

# Headless：N 条 A 记录（各后端 IP）
$ kubectl exec -n compassio compassio-backend-... -- getent hosts \
    prometheus-kubelet.kube-system.svc.cluster.local
10.0.0.61       prometheus-kubelet.kube-system.svc.cluster.local
10.0.0.120      prometheus-kubelet.kube-system.svc.cluster.local
...（共 6 条，每个节点 IP 一条）
```

## 7. 验证命令

```bash
# 看 ClusterIP 列：普通有 IP，headless 显示 <none>
kubectl get svc -A

# 看后端端点（两者都有 Endpoints，都"有后端"）
kubectl get endpoints <svc> -n <ns>

# 确认 headless + 是否有 selector
kubectl get svc <svc> -n <ns> -o jsonpath='{.spec.clusterIP} selector={.spec.selector}'; echo

# 集群内实测 DNS 返回几条 A 记录
kubectl exec -n <ns> <pod> -- getent hosts <svc>.<ns>.svc.cluster.local

# StatefulSet Pod 的稳定名（headless 稳定名模式的前提）
kubectl get pods -n <ns> --field-selector=status.phase=Running
```

## 8. 一句话总结

- **headless 本质是"无 VIP、DNS 返回所有后端 IP"**，不自带"区分 Pod 名"的能力。
- **要按名字区分不同 Pod**：需 headless + StatefulSet 稳定名（用法 A，如 Kafka），DNS 给每个 Pod 独立名。
- **不需要按名字、只要全部后端**：headless 当集合用（用法 B，如 prometheus-kubelet），多条 A 记录是
  **不同的 IP**，靠 IP 本身区分，客户端遍历逐个连，身份来自抓取的数据而非 DNS 名。
- **有状态 ≠ 一定 headless**：CNPG 用 ClusterIP 浮动主库，是另一种模式。

## 9. 相关章节

- [k3s-cilium-网络分析.md](k3s-cilium-网络分析.md)：Pod/Service 网段、Cilium eBPF 与 Calico 的机制对比。
- [k3s-pod-概念观测实验.md](k3s-pod-概念观测实验.md)：Pod 的 UID、sandbox、netns、PID 等基础概念。
- [k3s-cluster-analysis.md](k3s-cluster-analysis.md)：k3s 集群全景与 Pod 分类。
