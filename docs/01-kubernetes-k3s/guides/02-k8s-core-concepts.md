# 02 · K8s 核心对象观测：Pod、Service 与网络链路

> **主题**：Pod 生命周期、Service 类型、ClusterIP/Headless、CNI 数据面的真机观测方法
> **实测**：2026-11 历史实测（B 级，interview-evidence 资产为真实采集）；CNI 现状 2026-12-09 实测
> **原篇索引**：见 §5

---

## 1. 概念：三个对象一条链

```text
Pod（最小调度单元）
  ↑ labels/selectors
Service（稳定 VIP + 负载均衡抽象）
  ↑ endpoints/endpointslice
后端 Pod 集合
  ↓
CNI（Cilium eBPF 数据面：包怎么到 Pod）
```

**ClusterIP vs Headless**：
- ClusterIP：Service 分配虚拟 IP， kube-proxy/Cilium 负载均衡到后端（有状态应用慎用——IP 不稳定但抽象稳定）
- Headless（`clusterIP: None`）：不分配 VIP，DNS 直接返回 Pod IP 列表——StatefulSet 标配（每 Pod 独立 DNS）

## 2. 原理：请求链路（以实测环境为准）

```text
Client → Service VIP (10.x) → Cilium eBPF LB（bpf 程序在 socket/网络 hook）
  → 后端 Pod IP:containerPort → conntrack 映射 → Pod
```

Cilium KPR（kube-proxy replacement）模式下：Service 负载均衡由 eBPF 接管，kube-proxy 移除——iptables 规则不再生成（06 章诊断报告的历史教训：切 nftables 失败回滚即此时期）。

## 3. 观测实验（可复现，只读为主）

**Pod 生命周期观测**

```bash
kubectl get pod <pod> -o yaml            # phase/conditions/containerStatuses
kubectl describe pod <pod>               # events（调度/拉镜像/探针）
kubectl get pod <pod> -o jsonpath='{.status.conditions[*].type}'
```

**Service 与 endpoints**

```bash
kubectl get svc,ep -o wide
kubectl get svc <svc> -o jsonpath='{.spec.clusterIP}{"\n"}'    # ClusterIP 或 None
kubectl run tmp --rm -it --image=busybox --restart=Never -- \
  sh -c 'nslookup <headless-svc> | head'    # Headless 返回 Pod IP 列表
```

**网络链路验证（节点级）**

```bash
# 从 Pod A ping/telnet Pod B 的 Service IP
kubectl exec <podA> -- nc -zv <svc-ip> <port>
# Cilium 数据面验证（02 章 guides）
cilium status --verbose
cilium bpf lb list
```

## 4. 本集群实践

- Service 类型分布、Headless 用法（StatefulSet：CNPG/日志类）见 `10-k8s-core-evidence.md` 资产
- CNI 现状：Cilium 1.20.4 + KPR（kube-proxy 已移除，2026-11-09 完成）
- Pod 重启分析：metallb speaker 64 次重启为节点重启累积（263d）——重启计数要结合 AGE 看

## 5. 推荐规范

- **有状态服务用 Headless + StatefulSet**（稳定网络身份）
- **探针三件套**：readiness（流量准入）+ liveness（重启）+ startup（大启动应用）
- **preStop + terminationGracePeriod**：优雅下线（06 章 storage-basics 有实践）
- **观测优先 exec**：排障先 `kubectl exec -- nc/telnet` 分层验证，不猜

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [k3s-pod-概念观测实验.md](../k3s-pod-概念观测实验.md) | Pod 概念 + 观测实验（根目录历史文档，本次纳入 git） |
| [k3s-pod-process-chain.md](../k3s-pod-process-chain.md) | Pod 内进程链观测 |
| [k3s-service-clusterip-与headless.md](../k3s-service-clusterip-与headless.md) | ClusterIP/Headless 实测对比 |
| [k3s-cluster-analysis.md](../k3s-cluster-analysis.md) | 集群结构分析 |
| [k3s-cilium-网络分析.md](../k3s-cilium-网络分析.md) | Cilium 网络分析（迁移前基线） |
| [10-k8s-core-evidence.md](../10-k8s-core-evidence.md) | 核心对象证据汇总（interview-evidence 资产索引） |
