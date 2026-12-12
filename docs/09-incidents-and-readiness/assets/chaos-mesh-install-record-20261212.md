# Chaos Mesh 安装与 GitOps 纳入记录（2026-12-12）

## 安装方式演进（踩坑实录）

1. **首轮 helm install**（手动）：chaos-mesh v2.0.2，dashboard 默认开启（values 未生效——当时 values key 写的是 common.dashboard.enabled，2.0.2 schema 不同）
2. **纳入 GitOps**：platform-gitops 仓库加 Application `platform-chaos-mesh`（helm chart 型 source）
3. **helm uninstall** → ArgoCD 接管安装（避免双重管理）

## ArgoCD helm chart 型 source 三个坑（实测）

| 坑 | 现象 | 处置 |
|---|---|---|
| targetRevision 必填 | `InvalidSpecError: spec.source.targetRevision is required if the manifest source is a helm chart` | pin chart 版本（2.7.0） |
| valueFiles 按 chart 仓库解析 | `ComparisonError: open /tmp/.../platform/chaos-mesh/values.yaml: no such file or directory`——ArgoCD 把 valueFiles 路径按 charts.chaos-mesh.org 解析 | 改用 `helm.parameters` 传值 |
| chart 与 K8s 版本兼容 | `failed to discover server resources for group version admissionregistration.k8s.io/v1beta1`——chart 2.0.2 渲染 v1beta1 webhook，K8s 1.35 已移除 | chart 升 2.7.0（v1 webhook） |

## dashboard 清理

`prune: false` 下 ArgoCD 不会自动删除已移除的资源——spec 更新（dashboard.create=false）生效后**手动 delete deploy/svc 一次**即永久（target 不再含它，不会重建）。

## 终态（2026-12-12 实测）

- ArgoCD Application `platform-chaos-mesh`：**Synced / Healthy**
- Pod：controller×3 + daemon×3（worker 节点）+ dns-server 全 Running；dashboard 已移除
- daemon requests 100m/256Mi、controller 200m/512Mi（控制节点内存约束）
- 安装期 controller 3 次重启：ArgoCD 重建 RS 的 leader election 瞬时竞争（非 OOM）

## 配套文件

- values 快照：`platform/chaos-mesh/values.yaml`（platform-gitops 仓库，文档用途——实际传参走 Application 的 helm.parameters）
- Application：`clusters/prod/applications/platform-chaos-mesh.yaml`（platform-gitops 仓库）
- 安装 values（首轮 helm 用）：`chaos-mesh-install-values.yaml`（本章 assets）
