# 02 · Calico → Cilium 迁移全程：决策分析与执行

> **主题**：CNI 迁移的决策框架、eBPF 评估、Phase 0 试点、全量切换与收尾
> **实测**：2026-11-07~09 历史实测（B 级，真实执行）；性能结论基于实测指标+公开基准（非集群压测，原篇自证）
> **原篇索引**：见 §6

---

## 1. 概念：迁移决策框架

**先问要不要换，再问怎么换**。迁移分析的核心结论（2026-11-07）：

| 问题 | 结论 |
|---|---|
| 当前有"必须换 CNI"的性能问题吗？ | **没有**——换 Cilium 的收益是"未来潜力 + 消除 IPIP/iptables"，不是当前救火 |
| 基线是什么？ | **Calico iptables/BIRD + IPIP**（不是 Calico eBPF——当时 Calico 未开 eBPF 数据面） |
| eBPF 的收益？ | Service LB 内核态化、Hubble L7 可观测、NetworkPolicy identity 模型 |
| 代价？ | 内核依赖、学习曲线、迁移期网络风险 |

**决策建议**：无性能救火需求时，迁移动机应明确为可观测性/策略能力/技术演进，并接受迁移风险。

## 2. 原理：迁移为什么分阶段

```text
Phase 0：试点（单节点/非关键 ns 装 Cilium，与 Calico 双栈共存验证）
   ↓ 验证 eBPF 数据面、策略语义、Hubble
Phase 1：窗口期全量切换（节点逐个：卸 Calico 装 Cilium）
   ↓ 每节点验证：endpoint list / connectivity / 业务探针
Phase 2：kube-proxy 移除（KPR 接管 Service LB）
Phase 3：收尾（leftover 清理、旧资源核对、文档基线更新）
```

**双栈共存**是安全垫：Calico 与 Cilium 可短暂共存（不同节点集），避免"一刀切"网络中断。

## 3. 本集群执行实录（2026-11-08~09）

| 阶段 | 内容 | 结果 |
|---|---|---|
| 窗口与就绪评估 | 迁移窗口、依赖检查、回滚预案 | ✅ readiness 报告 |
| Phase 0 | felix/IPIP 深度分析（Calico 数据面基线） | ✅ ipip-deep-dive |
| 全量切换 | 节点逐个 Calico→Cilium | ✅ 2026-11-09 完成 |
| kube-proxy 移除 | KPR 启用、kube-proxy 删除 | ✅ 线 3 完成（01 章升级线 3） |
| 收尾 | leftover 清理、metallb speaker → Cilium L2 替代 | ✅ |

**配套**：CNI 切换与 K8s 版本升级解耦（01 章五线方法论：线 2 CNI / 线 3 kube-proxy / 线 4 版本）。

## 4. 迁移期运维实践

```bash
# 每节点切换后验证（只读）
cilium endpoint list
cilium bpf lb list
cilium connectivity test          # cilium-cli 机器
kubectl get pods -A | grep -v Running   # 业务 Pod 全恢复

# 双栈期共存检查
kubectl -n kube-system get ds            # calico/cilium 分别在哪些节点
# 回滚：节点重装 Calico（保留 manifests），网络秒级回退
```

**风险控制**：迁移窗口选业务低峰；每节点验证完再下一个；metallb speaker（L2 公告）同步换成 Cilium L2 announcement——否则 LoadBalancer IP 公告断。

## 5. 推荐规范

- **迁移前基线留档**：Calico 策略清单、网络拓扑、性能指标——回滚与对比的锚点
- **双栈共存期**：策略语义差异（Cilium identity vs Calico IP/标签）逐条核对，尤其 L7 策略
- **L7 能力按需**：`l7Proxy=true` 才有 HTTP 可见性——默认不开，按可观测需求开
- **收尾清单**：旧 CNI CRD/ConfigMap 清理、文档基线更新、告警规则核对

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [cilium-calico-migration-analysis-20261107.md](../notes/cilium-calico-migration-analysis-20261107.md) | 决策分析：代价/收益/性能对比（900+ 行） |
| [calico-cilium-window-and-migration-readiness-20261108.md](../notes/calico-cilium-window-and-migration-readiness-20261108.md) | 迁移窗口与就绪评估 |
| [calico-phase0-felix-ipip-deep-dive-20261108.md](../notes/calico-phase0-felix-ipip-deep-dive-20261108.md) | Phase 0：Calico felix/IPIP 数据面深拆 |
| [calico-to-cilium-full-cutover-20261109.md](../notes/calico-to-cilium-full-cutover-20261109.md) | 全量切换实录 |
| [cilium-kubeproxy-replacement-20261109.md](../notes/cilium-kubeproxy-replacement-20261109.md) | KPR 启用与 kube-proxy 移除 |
| [cilium-leftover-cleanup-20261109.md](../notes/cilium-leftover-cleanup-20261109.md) | 收尾清理 |
