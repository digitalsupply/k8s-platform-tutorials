# 03 · 混沌工程与故障演练：恢复能力验证

> **主题**：Chaos Engineering 原则、故障演练方法论、恢复能力验证
> **实测**：**Chaos Mesh 2.7.0 已落地**（2026-12-12，A 级：ArgoCD 托管实测）；演练经验为历史实战（B 级：etcd 恢复/CNPG PITR）
> **知识来源**：Chaos Engineering 原则（Netflix 传统）+ 官方文档消化（D 级）

---

## 1. 概念：混沌工程是什么

**定义**：在系统上做**受控实验**，验证系统在**真实故障条件**下的韧性——不是"搞破坏"，是"用实验代替假设"。

**四个原则**（Netflix Chaos Engineering）：
1. **建立稳态假设**（系统正常长什么样——metrics 定义）
2. **引入真实世界事件**（节点断、网络分区、Pod 杀、依赖挂）
3. **观察**（稳态假设是否被打破——爆炸半径多大）
4. **自动化，持续运行**（不靠人肉英雄主义）

**与演练的区别**：演练（DR drill）验证"恢复流程"；混沌验证"系统设计"（冗余是否真的接管、告警是否真的触发）。

## 2. 平台谱系（集群内无，F 级）

| 平台 | 特点 | 适用 |
|---|---|---|
| Chaos Mesh | K8s 原生（CRD：网络/Pod/IO/时间/内核） | K8s 生态首选 |
| Litmus | ChaosHub 场景库 | 场景丰富 |
| AWS FIS / GCP | 云厂商故障注入 | 云上 |
| Pumba/docker | 单机容器级 | 轻量 |

**集成**：混沌平台跑在集群内（独立 ns）→ CRD 声明实验 → 观察（04 章可观测体系是混沌的"眼睛"——没可观测不配做混沌）。

## 3. 本集群现状（Chaos Mesh 已落地，2026-12-12 实测）

**安装实录**（A 级）：

| 项 | 值 |
|---|---|
| 版本 | Chaos Mesh **2.7.0**（chart 2.7.0——v1 webhook 兼容 K8s 1.35；2.0.2 是 v1beta1 已移除，踩坑记录） |
| 管理方式 | **ArgoCD Application `platform-chaos-mesh`**（helm chart 型 source，targetRevision pin 2.7.0）——已消除雪花 |
| 资源约束 | daemon requests 100m/256Mi、controller 200m/512Mi（控制节点内存紧）；**dashboard 关闭**（省内存，CRD/CLI 方式够用） |
| daemon 落点 | 3 个 worker 节点（chart 默认无 control-plane toleration——desired=3；实验目标是 worker 负载，无影响） |
| 首轮状态 | controller×3 + daemon×3 + dns-server 全 Running；安装期 controller 3 次重启为 ArgoCD 重建 RS 的 leader election 瞬时竞争（非 OOM） |

**踩坑记录**（Helm chart 型 Application 的三个坑）：
1. helm chart source 必须 `targetRevision`（pin 版本）——空值报 InvalidSpecError
2. helm chart source 的 `valueFiles` 按 **chart 仓库**解析（不是 GitOps 仓库）——传值改用 `helm.parameters`
3. chart 版本与 K8s 版本兼容性——admissionregistration v1beta1（chart 2.0.2）在 1.35 已移除，选 2.7.0（v1 webhook）

**已有"被动混沌"经验**：断电（共生架构反复发生）、nodeplugin 重启、kube-proxy nftables 切换失败（07 章 guides/02）——真实故障充当了混沌实验，现在有了系统性工具。

**恢复能力验证基线**（现有实证）：
- etcd 单成员误删 → 六步恢复成功（00 章 guides/02）✅
- CNPG 主备切换（compassio RTO/RPO 方案，06 章 guides/07）✅
- Ceph NEARFULL 处置（06 章 guides/02）✅

## 4. 重要性分析

| 级别 | 判断 |
|---|---|
| **生产业务集群** | **推荐**——混沌是 SRE 的验收测试：没有混沌的"高可用"是口头承诺 |
| **本集群（实验定位）** | **已落地**（2026-12-12）：Chaos Mesh 2.7.0 入 GitOps——用于**恢复能力验证**（首轮实验按下方起步建议）；业务上线后扩展为常态化韧性测试 |
| **前置条件** | 可观测体系完备（04 章）→ 稳态假设有 metrics 依据；告警有效性已治理（04 章 guides/05）→ 实验信号可信 |

**起步建议**（真要开始时）：Chaos Mesh 单场景起步——**杀一个 Pod**（最温和）→ 验证 Pod 重建 + 告警触发 → 逐步到网络分区/节点故障。**永远不在业务高峰做首轮实验**。

## 5. 推荐规范

- **混沌前置可观测**：稳态假设 = metrics 表达式（不是感觉）
- **爆炸半径控制**：先 ns 级隔离实验，禁全集群首轮
- **实验即事故**：混沌发现的每个弱点进复盘（09 章 guides/01 流程）
- **与 DR 演练互补**：混沌验设计、演练验流程（06 章 guides/10）
