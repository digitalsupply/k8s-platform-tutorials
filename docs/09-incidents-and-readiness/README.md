# 09 · 事故复盘与不可逆认知

> 本章解决：运行态故障排查方法论（Headlamp 事件案例）、组件下线清理纪律、"三个不可逆"工程判断力。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
事故复盘（事件排查/下线记录）   guides/01
   ├─ 三个不可逆                guides/02
   ├─ 混沌工程与故障演练        guides/03
   ├─ Pod 故障排查实验室（8 故障） guides/04
   ├─ 网络配置层实验室（9 故障）  guides/05
   ├─ 节点调度权限层实验室（8 故障） guides/06
   ├─ kubeadm 证书过期演练       guides/07
   └─ 控制面 HA 演练（quorum/VIP） guides/08
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-incident-postmortems.md](guides/01-incident-postmortems.md) | Headlamp 6 警告事件排查方法论、周报复盘索引、组件下线纪律 | headlamp 事故、周报索引、knative/tekton-demo/root 清理三记录 |
| [02-three-irreversibles.md](guides/02-three-irreversibles.md) | 不可逆操作/状态/决策三类识别与防护 | 10-three-irreversibles（根目录文档）+ assets 实测 |
| [03-chaos-engineering.md](guides/03-chaos-engineering.md) | 混沌工程四原则、演练方法论、恢复能力验证基线 | 混沌平台集群内无（如实）；被动混沌经验为实测 |
| [04-pod-troubleshooting-lab.md](guides/04-pod-troubleshooting-lab.md) | Pod 8 类故障注入实验室：调度/镜像/进程三层定位、决策树、同表象区分表 | 8 故障 2026-12-13 实测（A 级注入 + B 级排查实录） |
| [05-network-config-troubleshooting-lab.md](guides/05-network-config-troubleshooting-lab.md) | 网络/配置层 9 故障实验室：Service/Ingress/ConfigMap/Secret/探针/滚动更新、契约模型、决策树 | 9 故障 2026-12-13/14 实测（A 级注入 + B 级排查实录） |
| [06-node-scheduling-permission-lab.md](guides/06-node-scheduling-permission-lab.md) | 节点/调度/权限层 8 故障实验室：NotReady/磁盘压力/污点/软亲和性/HPA/热更新/RBAC/SC、归属机制、决策树 | 8 故障 2026-12-14/16 实测（A 级注入 + B 级排查实录） |
| [07-certificate-expiration-drill.md](guides/07-certificate-expiration-drill.md) | kubeadm 证书过期演练：通道分断定位、误导性错误识别、renew 修复全流程（含 kubeadm ExtKeyUsage bug 绕行） | 2026-12-16 master01 实测（A 级：真实注入过期证书 + renew 修复） |
| [08-ha-drill-quorum-vip.md](guides/08-ha-drill-quorum-vip.md) | 控制面 HA 演练：双 Master 停机（quorum 丢失读+写全断、VIP 漂移验证、恢复路径）+ etcd 磁盘满预案 | 2026-12-16 实测（A 级：真实停 kubelet/etcd，m01 在线风险受控） |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 事件巡检 | Warning 事件纳入日常巡检（guides/01 §4） |
| 已下线组件 | Knative（2026-10-13）、Tekton demo（2026-10-28）——记录留痕 |
| Chaos Mesh | **2.7.0 已落地**（2026-12-12，ArgoCD 托管 platform-chaos-mesh；daemon 限 100m/256Mi，dashboard 关闭）——恢复能力验证工具 |
| Pod 故障实验室 | **8 故障演练完成**（2026-12-13，A 级注入 + B 级排查实录）——调度/镜像/进程三层定位方法论（guides/04） |
| 网络配置层实验室 | **9 故障演练完成**（2026-12-13/14，A 级注入 + B 级排查实录）——Service/Ingress/配置/探针/更新契约方法论（guides/05） |
| 节点调度权限层实验室 | **8 故障演练完成**（2026-12-14/16，A 级注入 + B 级排查实录）——节点健康/调度约束/归属机制/RBAC 方法论（guides/06） |
| kubeadm 证书过期演练 | **完成**（2026-12-16，master01 实测）——通道分断定位 + renew 修复 + kubeadm ExtKeyUsage bug 绕行（guides/07） |
| 控制面 HA 演练 | **完成**（2026-12-16 实测）——双 Master 停机：quorum 丢失读+写全断（非"只读"）、VIP 漂移正常、恢复 ~3 分钟；etcd 磁盘满预案（guides/08）；SLO 定义见 17 章 guides/03 |

## 事故复盘记录

| 日期 | 复盘 | 要点 |
|---|---|---|
| 2026-12-30 | [chaos-mesh-pod-anomaly-20261230.md](notes/chaos-mesh-pod-anomaly-20261230.md) | Chaos Mesh `vw46m` Failed/OutOfmemory、`jpfzz` worker03 inotify 耗尽、`chaos-dns-server` 两次重启；根因链路串起 [PVE 宿主机坏内存](../12-proxmox-pve/notes/pve-host-unexpected-reboot-memory-ecc-2026-12-30.md) 引发的 15h47m 全集群/监控停机、ArgoCD 24h 缓存 + Helm 随机 `rollme` |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 仪表盘报警先还原数据源——Headlamp 警告 = K8s Warning 事件 | [01](guides/01-incident-postmortems.md) §1 |
| 2 | 下线组件漏 CRD/证书/PVC = 残留泄漏 | [01](guides/01-incident-postmortems.md) §2 |
| 3 | 不可逆操作先备份+dry-run——rm/mkfs/delete ns | [02](guides/02-three-irreversibles.md) §2 |
| 4 | `kubectl get` 显示 `Unknown` ≠ 原因未知：`Failed/OutOfmemory` 被容器 terminated `Unknown` 覆盖，要看 `.status.phase/.reason` | [note](notes/chaos-mesh-pod-anomaly-20261230.md) §4 |
| 5 | `too many open files` 不一定是 fd limit：节点 `fs.inotify.max_user_instances` 会被高密度 Pod 耗尽 | [note](notes/chaos-mesh-pod-anomaly-20261230.md) §5 |

## 原始资料

`notes/` 6 篇全保留（含 2026-12-30 Chaos Mesh Pod 异常与全集群停机复盘）；根目录 `10-three-irreversibles.md` 与 `assets/three-irreversibles/` 实测证据。
