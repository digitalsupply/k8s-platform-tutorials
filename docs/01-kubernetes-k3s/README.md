# 01 · Kubernetes 核心：从 1.29 升级到 1.35、Pod/Service 原理与集群运维

> 本章解决：kubeadm 集群跨 6 个 minor 升级的全过程、Pod/Service/CNI 核心对象的真机观测、集群巡检与扩缩容运维。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
升级全程（盘点→五线执行→1.35）   guides/01
   ├─ 核心对象观测（Pod/Service/CNI） guides/02
   ├─ 集群运维（巡检/扩缩容/节点改造） guides/03
   └─ 容量规划与弹性伸缩     guides/04
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-k8s-upgrade-journey.md](guides/01-k8s-upgrade-journey.md) | 1.29→1.35 升级方法论、五线执行实录、1.35 新特性 | 根目录 01~09 升级系列（历史执行文档，已纳入 git）+ notes/Kubernetes-1.35-详解 + ansible 分析 |
| [02-k8s-core-concepts.md](guides/02-k8s-core-concepts.md) | Pod 生命周期、ClusterIP/Headless、Cilium 数据面观测 | k3s-pod 系列观测实验 + 10-k8s-core-evidence |
| [03-k8s-operations.md](guides/03-k8s-operations.md) | 巡检三问、HPA vs VPA 决策、CPU v3 改造、负载均衡方案 | 集群巡检审计、1.35 合规审计、compassio 扩缩容、cpu-v3、pod-load-balancing、default-ns 来源 |
| [04-capacity-scaling.md](guides/04-capacity-scaling.md) | 容量规划方法论、Cluster Autoscaler/KEDA 概念与重要性分析 | Autoscaler/KEDA 集群内无（如实）；compassio HPA 实测 |

## 真实集群概览（2026-12-09 实测）

| 项 | 值 |
|---|---|
| 版本 | v1.35.9（2026-11-13 从 1.29 升级完成） |
| 节点 | 6（3 cp + 3 worker），CPU 全 x86-64-v3 |
| CNI | Cilium 1.20.4（KPR，kube-proxy 已移除） |
| 升级配套 | CPU v3 迁移、Calico→Cilium、kube-proxy 移除全部完成 |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 跨 minor 升级必须逐级，kubeadm 只保证 n→n+1 | [01](guides/01-k8s-upgrade-journey.md) §2 |
| 2 | CPU 不支持 v3 → 标准 CSI 镜像 ImagePullBackOff（06 章事故） | [03](guides/03-k8s-operations.md) §4 |
| 3 | kubelet skew >3 minor 拒连；kubectl 与 apiserver 差 >1 拒 | [01](guides/01-k8s-upgrade-journey.md) §2 |
| 4 | kubelet 镜像 GC 85% 门控从未触发——镜像滞留靠 containerd GC | [03](guides/03-k8s-operations.md) §2 |
| 5 | 单纯 CPU HPA 可能不触发——LLM 等待才是真瓶颈（compassio 教训） | [03](guides/03-k8s-operations.md) §3 |
| 6 | kubeadm 不支持降级——升级前留 etcd 快照 | [01](guides/01-k8s-upgrade-journey.md) §5 |

## 资产、脚本与原始资料

- **资产**：`assets/interview-evidence/`（Pod/Service/探针/证书真实采集）、`assets/cpu-v3/`、`assets/ansible/`（升级 playbook）
- **脚本**：`assets/ansible/restart-containerd.yml` 等升级工具
- **原始资料**：`notes/` 10 篇全保留；根目录升级五线执行报告（01~09）为历史执行记录，本次重构已纳入 git 保全；`k3s-*` 观测系列文档同
