# Hubble 观测数据往哪去：Prometheus metrics / Loki / OTel 决策与 Prometheus 闭环落地

> 实测环境：v1.35.9 + Cilium 1.20.4，2026-12-07。
> 姊妹文档：[hubble-observe-output-and-backend.md](../../02-cilium-ebpf/notes/hubble-observe-output-and-backend.md)
> （讲 observe 输出与后端）；本文讲**流数据的去向决策**与 **Prometheus 闭环的实际落地**。

---

## 一、决策问题

Hubble 的数据（流事件）有三个候选去处：

1. **Prometheus metrics**（`hubble-metrics` Service → Prometheus 抓计数）；
2. **Loki**（`hubble-flow-exporter` 把流导成日志）；
3. **OTel**（Cilium → otel-collector → 下游）。

决策依据不是"哪个更高级"，而是**每条路的收益/成本与你集群的实际管道**。

## 二、集群现状盘点（实测，先纠正一个误判）

我最初只查了 `monitoring` 命名空间的 ServiceMonitor，得出"Prometheus 没在抓 hubble"
的**错误结论**。实际补齐检查后发现闭环大部分已存在：

```text
kubectl -n kube-system get servicemonitor
→ cilium-agent / cilium-operator / hubble          ← chart 生成的，在 kube-system

kubectl get servicemonitor -A -o json | grep release: prometheus
→ 27 个 ServiceMonitor 都带 release: prometheus 标签

Prometheus CR 的 serviceMonitorSelector:
→ matchLabels: {release: prometheus}                ← 正好匹配 chart 生成的 SM
```

于是整条链是通的：

```text
cilium-agent 暴露 hubble-metrics（9965）
  → ServiceMonitor "hubble"（chart 生成，select k8s-app=hubble，port hubble-metrics，
    relabel 补 node 标签）
  → Prometheus 发现并抓取
  → 实测 6 targets 全 up（每节点一个 cilium-agent）
```

**实测指标**（PromQL 直接查到）：

```text
cilium_drop_count_total   labels: reason / direction / node / pod
  例：reason="CT: Map insertion failed", direction=INGRESS, node=worker02  → 6
      reason="Unsupported L3 protocol", direction=EGRESS, node=worker01 → 17644
hubble_flows_processed_total                                          → 223612（全集群累计）
sum(rate(hubble_flows_processed_total[5m]))                          → 628/s
```

**缺的只有一环：告警规则**——数据在库里，但没有规则把"丢包"变成"告警"。
这正是本文补的闭环。

## 三、三条路的收益与成本

### 1. Prometheus metrics（✅ 推荐，闭环已落地）

| 维度 | 结论 |
|---|---|
| 收益 | 丢包**趋势与告警**（`cilium_drop_count_total` 按 reason 聚合）；cardinality 有界（按 reason/direction 聚合，序列封顶）；**零新增组件**——agent 一直在吐，只是没人写规则 |
| 成本 | 几乎为零；告警规则一条 YAML，走现有 GitOps 管道 |
| 局限 | 回答"丢没丢、丢多少"，回答不了"10:32:05 谁拒了谁"（那是逐条事件） |

### 2. Loki（⚠️ 按需、必须过滤）

| 维度 | 结论 |
|---|---|
| 收益 | 逐条流日志：谁拒了谁、第几跳、被什么策略拒——metrics 回答不了的细节问题；Loki 管道现成 |
| 成本 | **cardinality 爆炸**：每条流一行日志带 src/dst IP:port、identity、verdict 标签，高峰期 Flows/s 上百 = 千万行/天；多一个 exporter DaemonSet 要运维；查询要扫海量行 |
| 结论 | **只导过滤后的流**（`--type drop` 或按 namespace/identity），排障窗口临时开；全量导 = 给 Loki 灌洪水 |

### 3. OTel（❌ 暂不推荐导流）

| 维度 | 结论 |
|---|---|
| 收益 | 统一管道（metrics/logs/traces），未来接 tracing 顺手 |
| 成本 | Cilium→OTel 流导出配置复杂（collector 加 receiver/processor）；流数据进 Tempo 没有意义（flow≠trace），最终还是落 Loki——**绕一圈还是 Loki，多一跳**；collector 已在给 Tempo 供 traces，别让它背流量洪峰拖累 traces 延迟 |

### 决策一句话

**metrics 回答"丢没丢"（有界、告警、常开）；Loki 回答"怎么丢的"（无界、按需、过滤后）；OTel 导流是绕远路。**

## 四、Prometheus 闭环落地（已完成）

### 4.1 新增告警规则（platform-gitops，ArgoCD 同步）

`platform/monitoring/rules/cilium-hubble-alerts.yaml`：

```yaml
groups:
- name: cilium.rules
  rules:
  # 持续丢包：按 reason 聚合，5m 窗口平均每秒 > 0.5 且持续 10 分钟
  - alert: CiliumDropSustained
    expr: sum by (reason) (rate(cilium_drop_count_total[5m])) > 0.5
    for: 10m
    labels: {severity: warning}
  # 流处理停滞：全集群 5m 平均每秒 < 1，持续 15 分钟
  - alert: HubbleFlowsStalled
    expr: sum(rate(hubble_flows_processed_total[5m])) < 1
    for: 15m
    labels: {severity: critical}
```

要点：

- 指标名是**实测**的：`cilium_drop_count_total`（不是网上常见的
  `cilium_drop_reason_total`——那个名字在本集群不存在，查出来是空）；
- `reason` 标签直接告诉你丢的原因（CT: Map insertion failed = conntrack 满、
  POLICY_DENIED = 策略拒绝、Unsupported L3 protocol = 组播/未知协议）；
- 规则必须带 `release: prometheus` 标签（Prometheus CR 的 ruleSelector 白名单），
  `platform.gitops/managed=true` 由 kustomization patches 自动补。

### 4.2 GitOps 闭环（实测链路）

```text
提交 platform-gitops（commit e11afa0）
  → ArgoCD platform-monitoring-rules 自动同步
  → PrometheusRule cilium-hubble-alerts 创建（namespace monitoring）
  → operator 加载进 Prometheus：rule group cilium.rules，2 条规则
  → ALERTS 查询可评估（当前不触发——实测丢包 0.02/s < 0.5 阈值，正确沉默）
```

验证命令：

```bash
# 规则已加载
kubectl -n monitoring exec prometheus-prometheus-prometheus-0 -c prometheus -- \
  sh -c 'wget -qO- --post-data="query=prometheus_rule_group_rules" \
    http://localhost:9090/api/v1/query' | grep cilium
# → ...;cilium.rules rules: 2

# 丢包速率（按 reason）
kubectl -n monitoring exec prometheus-prometheus-prometheus-0 -c prometheus -- \
  sh -c 'wget -qO- --post-data="query=sum(rate(cilium_drop_count_total[5m])) by (reason)" \
    http://localhost:9090/api/v1/query'
```

### 4.3 告警触发后怎么查（闭环的最后一公里）

```text
WeCom 收到 CiliumDropSustained（reason=CT: Map insertion failed）
  → 定位节点：告警 labels 里有 node（relabel 补的）
  → 该节点：hubble observe --server unix:///var/run/cilium/hubble.sock \
      --type drop --verdict DROPPED
  → 看到具体被拒的 src/dst/identity → 对照 NetworkPolicy 修正
```

**这就是闭环的意义**：metrics 保证"凌晨丢的包早上能看见"（内存缓冲 4 分钟滚完，
事后查不到），Loki/exporter 只在"查细节"时按需上。

## 五、什么时候再动 Loki

出现这两种需求时再上 `hubble-flow-exporter`，且严格过滤：

1. 丢包告警频发但 reason/metrics 看不出"谁拒谁"——需要逐条事件；
2. 安全审计要求留存流记录（合规）——按天导出 drop 流到 Loki，保留期对齐日志 5 天。

配置要点（届时）：exporter DaemonSet + `--type drop`（或按 namespace 过滤）、
Loki 标签只留 `namespace/reason/verdict/node`（砍掉 IP:port 明细控 cardinality）、
保留策略与 Loki 对齐。

## 六、决策记录（给后来人）

| 决策 | 结论 | 依据 |
|---|---|---|
| metrics→Prometheus | ✅ 已闭环（chart SM + 告警规则） | 零新增组件、cardinality 有界、告警链路现成 |
| 全量流→Loki | ❌ 不做 | cardinality 洪水（千万行/天）、查询慢、多一个组件 |
| 过滤流→Loki | ⏸ 按需 | 只在"查细节/审计"时临时开，`--type drop` 起步 |
| 流→OTel | ❌ 不做 | 绕路（最终还是落 Loki）、拖累 traces 管道 |
| 告警规则 | ✅ 已加 | `cilium-hubble-alerts`（reason 聚合 + 流停滞），GitOps 管理 |

**一句话：观测数据"常开"的部分走 metrics（有界、可告警、零成本），"按需"的部分
才走 Loki（无界、过滤），OTel 导流是绕远路——先闭环 metrics，再按需 Loki。**
