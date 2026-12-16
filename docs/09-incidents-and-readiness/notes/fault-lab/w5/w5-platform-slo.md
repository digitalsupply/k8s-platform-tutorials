# 平台 SLI/SLO 定义（2026-12-16）

> 平台 = K8s 基础设施层（控制面/etcd/网络/存储/入口/CI-CD）。服务 compassio 等业务——**平台 SLO 是业务 SLO 的地基**（平台挂，业务 SLO 无从谈起）。

---

## 1. SLI 定义（平台健康信号）

| SLI | 表达式（PromQL） | 说明 |
|---|---|---|
| **API 可用性** | `sum(rate(apiserver_request_total{code=~"2..|3.."}[5m])) / sum(rate(apiserver_request_total[5m]))` | apiserver 成功请求占比（业务全部经由它） |
| **API 延迟 p99** | `histogram_quantile(0.99, sum by (le) (rate(apiserver_request_duration_seconds_bucket[5m])))` | 平台响应速度 |
| **节点就绪率** | `sum(kube_node_status_condition{condition="Ready",status="true"}) / count(kube_node_status_condition{condition="Ready"})` | 6/6 = 100% |
| **etcd 健康** | `etcd_server_has_leader == 1` + `etcd_mvcc_delete_total 变化率正常` | quorum 在 + 写入活 |
| **入口可用性** | `sum(rate(traefik_requests_total{code=~"2..|3.."}[5m])) / sum(rate(traefik_requests_total[5m]))` | Traefik 成功率 |
| **Pod 不可用时长** | `sum(kube_pod_container_status_waiting_reason{reason="CrashLoopBackOff|ImagePullBackOff|Pending"} > 0)` | 平台组件异常 Pod 数 |

## 2. SLO 声明

| 维度 | SLO | 依据 |
|---|---|---|
| API 可用性 | **99.9%**（30d） | 平台是地基——比业务严（业务 99.5%） |
| API 延迟 p99 | **< 300ms**（30d） | apiserver 直连应轻快 |
| 节点就绪率 | **100%**（无计划外 NotReady） | 6 节点小集群，一个挂就是 17% |
| etcd 健康 | **has_leader=1 持续**（零容忍——quorum 丢 = 平台事故） | W4 演练结论 |
| 入口可用性 | **99.9%**（30d） | 入口是全部流量的门 |

## 3. 错误预算与冻结（平台级）

```text
平台预算比业务紧（可用性 99.9% → 30 天 ~43 分钟）
冻结触发（任一）：
  ├─ etcd has_leader=0          → 立即 P0（不等预算——平台地基）
  ├─ 节点 NotReady > 0（计划外） → 立即 P0
  ├─ API 可用性预算 >50% 耗      → 冻结平台非紧急变更
  └─ API 可用性预算烧完          → 硬性冻结（只 P0 修复）
```

**平台冻结的业务传导**：平台冻结 → **业务发布自动暂停**（业务依赖平台）——平台 SLO 是业务发布门禁的上游。

## 4. 平台特有的 SLO 运维

- **etcd quorum 是零容忍项**：不占预算模型（quorum 丢 = 事故，不是预算问题）——直接 P0 告警（`etcd_server_has_leader == 0`）
- **证书到期进 SLO 前置**：check-expiration <30d = 冻结新变更 + renew 专项（W4 演练结论）
- **容量水位进 SLO 前置**：节点磁盘 >80% / 内存压力 = 冻结扩容类变更（先清理）
- **演练验证**：双 Master 停机演练（W5 实录）验证 quorum/VIP 行为——演练是 SLO 体系的"验收测试"

## 5. 平台 vs 业务 SLO 的关系

```text
平台 SLO（99.9%）严格于业务（99.5%）
  → 平台预算烧完 → 业务发布自动冻结（传导）
  → 平台健康 ≠ 业务健康（平台绿、业务红——业务自己的 SLI 说了算）
两个 SLO 体系独立度量、平台门禁业务——分层治理
```
