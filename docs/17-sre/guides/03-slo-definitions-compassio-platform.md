# 03 · SLI/SLO 落地实例：compassio 与平台两套体系（2026-12-16）

> **主题**：把"资源指标"换成"用户症状"——compassio（业务）与平台（K8s 基础设施）两套 SLI/SLO 定义、错误预算与冻结策略
> **实测**：compassio 基线 2026-11-11 实测（17 章 guides/01：7 天 9,370 万请求、99.93% 健康检查、p99 219ms）；平台 SLO 依据 HA 演练（W5，09 章 guides/08）
> **配套**：[w5-compassio-slo.md](../../09-incidents-and-readiness/notes/fault-lab/w5/w5-compassio-slo.md)、[w5-platform-slo.md](../../09-incidents-and-readiness/notes/fault-lab/w5/w5-platform-slo.md)

---

## 1. 概念：为什么要两套 SLO

```text
平台 SLO（99.9%）严格于业务（99.5%）
  → 平台是地基：平台挂，业务 SLO 无从谈起
  → 平台预算烧完 → 业务发布自动冻结（传导门禁）
两个体系独立度量、平台门禁业务——分层治理
```

## 2. compassio SLI/SLO（业务，用户症状）

**SLI 过滤原则**：健康检查流量（99.93% 的探针）不算业务请求——只统计真实业务流量。

| SLI | PromQL | SLO（30d 滚动） |
|---|---|---|
| 可用性 | `2xx+3xx / 全部`（过滤探针） | **99.5%** |
| 延迟 p99 | `histogram_quantile(0.99, ...)` | **< 500ms**（基线 219ms） |
| 错误率 | `5xx / 全部` | **< 0.5%**（4xx 是学生输错，不算） |

**为什么 99.5% 不是 99.9%**：学习平台非金融——99.5% = 30 天允许 ~3.6h 不可用，给迭代留空间。**SLO 是决策工具不是道德约束**。

## 3. 平台 SLI/SLO（基础设施）

| SLI | SLO | 特殊项 |
|---|---|---|
| API 可用性（apiserver 2xx 占比） | **99.9%**（30d） | 比业务严（地基） |
| API 延迟 p99 | < 300ms | |
| 节点就绪率 | **100%**（零计划外 NotReady） | 6 节点小集群 |
| **etcd has_leader** | **零容忍**（不占预算） | quorum 丢 = 事故直接 P0（W5 演练结论） |
| 入口可用性（Traefik） | 99.9% | |

## 4. 错误预算与冻结策略

```text
预算 = 1 - SLO（滚动窗口自愈，不手动重置）
compassio：99.5% → 30 天 ~3.6h；平台：99.9% → 30 天 ~43 分钟

冻结分级（compassio）：
  >50% 耗 → 停功能发布（紧急修复继续）
  >80% 耗 → 停非 P0 + 稳定性专项
  100%   → 硬性冻结（只 P0 修复，预算回补自动解冻）

平台冻结（任一触发）：
  etcd has_leader=0 / 计划外 NotReady → 立即 P0（不等预算）
  API 预算 >50% → 冻结平台非紧急变更 → 业务发布传导冻结
```

**冻结执行**：GitOps 只进 hotfix 分支（release/* 冻结）；ArgoCD 非 hotfix Application 暂停 sync（label 门禁）；**解冻自动化**（预算回补 <50% 自动解冻——不靠人记得）。

**燃烧率告警**（多窗口，04 章 guides/05）：14 天 burn rate > 14 → page。

## 5. 混沌验证 SLO 体系（09 章 guides/03）

| 演练 | 验证 |
|---|---|
| 杀 compassio Pod | 可用性 SLI 掉 + 告警触发 + 重建时间 |
| NetworkChaos 注入延迟 | p99 响应 + 冻结策略启动 |
| 停 worker | 调度迁移，可用性不破 SLO |

## 6. 推荐规范

- **SLI 先过滤探针流量**（99.93% 探针稀释可用性——compassio 基线实证）
- **平台零容忍项不占预算**（etcd quorum/证书到期/容量水位——直接 P0）
- **冻结自动化**：预算阈值驱动 GitOps 门禁，不靠人
- **演练验收 SLO**：混沌 + HA 演练（W5）是 SLO 体系的验收测试——没演练过的 SLO 是纸面承诺
