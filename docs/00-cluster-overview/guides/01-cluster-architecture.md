# 01 · 集群架构与拓扑：K8s 与 Ceph 共生于一台 PVE

> **主题**：本环境的真实拓扑、控制面/数据面关系与环境定位
> **实测**：2026-12-09（A 级：本次 PVE 直采 + kubectl）；历史快照见原篇
> **原篇索引**：见 §6

---

## 1. 概念：这套环境是什么

一个**实验/学习型一体化平台**：Kubernetes 集群与 Ceph 集群**全部运行在一台 PVE 宿主机（10.0.0.1:8006）的 VM 里**——不是生产架构的"机房分离"，而是"单机共生"。理解这一点，此前所有"异常"（断电后组件随机崩溃、版本跳跃、长时间停机）都有统一解释。

**三层拓扑**：

```text
PVE 宿主机（10.0.0.1，Proxmox 8.4.13，local-lvm thin）
 ├─ K8s VM × 6：m01 / master01 / master02（control-plane）+ worker01/02/03
 └─ Ceph VM × 3：ceph-01 / 02 / 03（mon + mgr + osd + rgw + mds）
```

## 2. 原理：共生架构的推论

- **共享故障域**：宿主机断电 = 两个集群同时停——K8s 的"节点随机崩溃"其实是 VM 被 PVE 一起停掉
- **虚拟磁盘不是裸盘**：Ceph 的 6 个 OSD 跑在 VM 内，底层是虚拟磁盘（sda/sdb），不是直通裸盘——性能与故障模型都和物理机不同
- **资源池**：约 42 vCPU / 61.5 GiB RAM 承担全部负载（K8s 28 vCPU/43Gi，Ceph 14 vCPU/18.5Gi）
- **时间线**：数月断电停止实验 → 2026-09-27 PVE 开机 → 之后所有"新发现"多源于长期停机后的状态漂移

## 3. 本集群实践（2026-12-09 实测）

| 项 | 值 |
|---|---|
| PVE | `teacher`（192.168.67.156），8.4.13，kernel 6.8.12-15-pve |
| PVE 存储 | `local` 29.8%、`local-lvm`（lvmthin）62.5%，98497780→实际 29 GiB/79 GiB |
| K8s 节点 | 6/6 Ready（m01/master01/master02/worker01/02/03） |
| Ceph | HEALTH_OK，3 mon quorum，6 osd up，42.31% RAW 占用 |
| K8s 版本 | v1.35.9（client 1.35.0） |
| CNI | Cilium 1.20.4（KPR 取代 kube-proxy） |

**拓扑真相的三个地址**（易混）：PVE 宿主机 10.0.0.1:8006 ≠ K8s API ≠ Ceph mon——三套独立管理面。

## 4. 推荐规范

- **实验定位明确化**：文档与交接中显式声明"单机共生实验环境"，避免把实验配置当生产标准
- **共生架构的容量纪律**：42 vCPU/61.5Gi 承担双集群——资源水位（本集群 m01 92% 磁盘）必须常态化监控
- **断电演练**：长期停机后开机，按"先 Ceph 后 K8s"顺序恢复（依赖链：K8s 存储在 Ceph 上）
- **生产对标**：生产环境应机房/机架级分离存储与计算故障域——本环境做不到，至少文档里说清楚

## 5. 日常运维实践

```bash
# PVE 侧（只读）
ssh root@<pve> 'qm list; pvesm status; df -h /'
# K8s 侧
kubectl get nodes -o wide
# Ceph 侧
ssh root@10.0.0.31 'ceph -s; ceph df'
```

**开机顺序检查单**（长期停机后）：PVE → Ceph（`ceph -s` HEALTH_OK）→ K8s 节点 → `kubectl get nodes` → 业务 Pod。

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [infra-topology-truth.md](../notes/infra-topology-truth.md) | 拓扑实测表、时间线、"所有异常的真实来源"重解读 |
| [k8s-cluster-report.md](../notes/k8s-cluster-report.md) | 集群基本信息（历史快照：2026-09，K8s 1.29.8/Calico 时期） |
