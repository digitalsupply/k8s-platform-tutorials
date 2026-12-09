# 01 · Kubernetes 1.29 → 1.35 升级全程实录

> **主题**：kubeadm 集群跨 6 个 minor 版本升级的完整方法论与五线执行记录
> **实测**：2026-11-13 历史实测（B 级，真实执行）；升级后 1.35 特性详解为官方文档消化（D 级）
> **原篇索引**：见 §7

---

## 1. 概念：为什么升级要"分线"

跨 6 个 minor（1.29→1.35）不能一步到位：kubeadm 官方只保证 n→n+1。**分线** = 把升级拆成正交的几条工作流，逐线执行、逐线验证：

```text
线 1：节点 OS/内核试点（worker03 先试）→ 全集群
线 2：CNI 升级（Calico 3.27 → Cilium）      ← 网络栈最险
线 3：kube-proxy 模式（iptables → 移除，Cilium KPR 取代）
线 4：K8s 版本逐级（1.30 → 1.31 → … → 1.35）
线 5：收尾（审计、工具链、验证）
```

**核心方法论**：每线"试点节点 → 验证 → 全集群滚动 → 回滚预案"；版本线按 minor 逐级不跳版；CNI 线与版本线解耦（先网络后版本，或反之但各自验证）。

## 2. 原理：kubeadm 升级的机制

```bash
# 每个 control-plane 节点（一次一台）
kubeadm upgrade plan
kubeadm upgrade apply v1.35.9
# worker 节点（逐个 drain 后）
kubeadm upgrade node
```

- `upgrade apply`：拉新版本 control plane 静态 Pod manifest → apiserver/etcd 滚动重启 → 组件版本对齐
- drain/cordon：`kubectl drain <node> --ignore-daemonsets` 驱逐 Pod（配合 PDB 保可用）
- **版本 skew 规则**：kubelet 可比 apiserver 旧 ≤3 个 minor； kubectl 与 apiserver 差 >1 拒连

## 3. 本集群五线执行结果（2026-11-13 完成）

| 线 | 内容 | 结果 |
|---|---|---|
| 1 | worker03 试点（OS/内核） | ✅ 全集群完成 |
| 2 | Calico → Cilium | ✅ 完成（02 章 guides 有迁移细节） |
| 3 | kube-proxy iptables → 移除（KPR） | ✅ 完成 |
| 4 | K8s 1.30 → 1.31 → … → 1.35 | ✅ 逐级完成 |
| 5 | 收尾审计 | ✅ 1.35 合规审计（见 [03-k8s-operations.md](03-k8s-operations.md)） |

**配套大改**：节点 VM CPU 升 `x86-64-v3`（6 台全完成）——为了标准 Ceph-CSI v3.18.2 镜像（不再需要 rocky9 构建），见 [03](03-k8s-operations.md) §4。

## 4. 关键配置与坑

| 坑 | 现象 | 处置 |
|---|---|---|
| CPU 不支持 v3 | Ceph-CSI ImagePullBackOff（06 章事故） | 节点 VM CPU 升 v3 |
| CNI 与版本耦合 | 直接升版本后网络断 | CNI 线独立执行 |
| kubelet skew | drain 后 Pod 卡 Terminating | 等 kubelet 对齐或手动删 finalizer |
| rp_filter=1 | CNPG webhook 全集群超时（06 章坑 13） | sysctl 修复 |

## 5. 日常运维实践：升级检查单

```bash
# 升级前
kubeadm upgrade plan                    # 看差几个 minor
kubectl get nodes -o wide               # 基线
# 每台 control-plane
kubeadm upgrade apply v1.X.Y --yes
kubectl get pods -n kube-system         # control plane 组件 Ready
# 每台 worker
kubectl drain <node> --ignore-daemonsets
kubeadm upgrade node
kubectl uncordon <node>
kubectl get nodes                       # Ready 且版本对齐
```

**回滚**：kubeadm 不支持降级——升级前留 etcd 快照 + 静态 Pod manifest 备份；大版本升级前演练恢复。

## 6. 1.35 值得知道的新特性（官方文档消化，D 级）

- **GA：Pod 资源原地更新**（resize 子资源直接改运行中容器的 CPU/内存——不用重建 Pod）
- **Beta：Pod 证书**（原生工作负载身份，mTLS 免手工 cert）
- **GA：StatefulSet maxUnavailable**（有状态更新提速）
- **Beta：用户命名空间**（容器逃逸防护）
- **GA：存储版本迁移原生支持**（etcd 数据迁移内建）

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [01-现状盘点与官方要求.md](../01-现状盘点与官方要求.md) | 升级前基线盘点（本文件为根目录历史文档，本次纳入 git） |
| [02-升级方案.md](../02-升级方案.md) | 五线拆分方案 |
| [03-执行总纲.md](../03-执行总纲.md) | 执行纪律与回滚预案 |
| [04~09-线N执行报告](../04-线1执行报告-worker03试点.md) | 五线执行报告（试点→全集群逐级） |
| [notes/Kubernetes-1.35-详解.md](../notes/Kubernetes-1.35-详解.md) | 1.35 特性详解（官方文档消化） |
| [notes/ansible-for-k8s-upgrade-analysis.md](../notes/ansible-for-k8s-upgrade-analysis.md) | Ansible 升级优缺点分析（结论：手工 kubeadm 更适合本规模） |
