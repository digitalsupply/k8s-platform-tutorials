# 04 · 工具链版本对照表与升级建议

> **主题**：本环境工具链版本全景与升级路径
> **实测**：2026-10-03 采集（B 级，版本号取自 GitHub Release API 与上游文档）；K8s 版本 2026-12-09 实测更新
> **原篇索引**：见 §4

---

## 1. 概念：版本对照为什么重要

实验环境"能跑"掩盖版本漂移：同一命令在不同版本行为不同、文档对不上号。版本对照表是排障的第一站——**先确认版本，再查文档**。

## 2. 本集群版本全景（2026-12-09 实测核对）

| 层 | 组件 | 版本 | 备注 |
|---|---|---|---|
| K8s | server/client | v1.35.9 / 1.35.0 | 3 control-plane + 3 worker |
| CNI | Cilium | 1.20.4 | KPR 取代 kube-proxy |
| 数据面 | kube-proxy | 已移除 | Cilium KPR 取代 |
| 运行时 | containerd | 2.3.2 | |
| 存储 | Ceph | Reef 18.2.8 | 6 OSD / 42.3% 占用 |
| 存储 | Ceph-CSI RBD | 3.18.2 | 2026-11-09 升级完成 |
| 数据库 | CNPG | 1.30.1 | PG 16.15 |
| 备份 | barman-cloud 插件 | 0.15.1 | |
| GitLab | CE | — | 192.168.67.201 |
| 其他 | Harbor/ArgoCD/Keycloak 等 | 见原篇全表 | |

## 3. 升级建议（原篇结论 + 现状）

- **kubeadm 升级路径**：1.29 → 1.35 已走通（notes/upgrade-1.29-to-1.35 系列，01 章）——版本跳跃按 minor 逐级，不跳版
- **CNPG 1.22 → 1.30.1**：已升级（06 章复盘）——rp_filter 坑必读
- **CSI 3.16.2 → 3.18.2**：分阶段 GitOps（06 章 guides/04）
- **Cilium/Calico 迁移**：已完成（02 章）——KPR 开启后 kube-proxy 移除
- **client 版本差**（server 1.35.9/client 1.35.0）：无害，但 kubectl 与 apiserver 大版本差 >1 会拒——升级时同步

## 4. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [工具链版本对照表.md](../notes/工具链版本对照表.md) | 全组件版本表（含 GitLab/Tekton/Grafana 等 30+ 项）与升级建议 |
