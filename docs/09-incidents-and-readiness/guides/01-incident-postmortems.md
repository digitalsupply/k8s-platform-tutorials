# 01 · 事故复盘索引：周报、Headlamp 事件与下线记录

> **主题**：运行态故障排查（Headlamp 6 警告事件）与组件下线清理记录
> **实测**：2026-10~11 历史实测（B 级）
> **原篇索引**：见 §4

---

## 1. 案例：Headlamp 集群页 6 个 Warning 事件（2026-11-19）

**现象**：Headlamp 集群页显示 6 个警告——面板拉的是集群 **Warning 类型 K8s 事件**（前端 `useEventWarningList`）。

**排查路径**：

```bash
# Warning 事件直接查（Headlamp 显示的就是这些）
kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp
# 逐条看 involvedObject 与 message → 定位 6 条事件的具体对象
```

**方法论**：**"仪表盘报警先还原仪表盘的数据源"**——Headlamp 的警告 = K8s Warning 事件，不是应用健康检查；查 events 而不是查应用。

## 2. 下线与清理记录（removal records）

| 记录 | 内容 | 教训 |
|---|---|---|
| knative-removal | Knative 下线 | 组件链清理（ Serving/Eventing/controller） |
| tekton-demo-cicd | Tekton demo 流水线清理 | demo 资源与生产资源隔离命名 |
| root-artifact-cleanup | 根目录工件清理 | 一次性产物不进仓库 |

**下线纪律**（与 05 章 guides/01 呼应）：资源全链路清理 + 命名隔离（demo-* 前缀）+ 记录留痕。

## 3. 周报复盘索引（2026-11-09 weekly-postmortem-index）

周级 postmortem 索引——按周归档事故/变更/验证，滚动复盘的知识库。

## 4. 推荐规范

- **Warning 事件巡检**：`kubectl get events -A --field-selector type=Warning` 纳入日常巡检——事件是集群的自我报告
- **下线走清单**：CRD/controller/webhook/证书逐项打勾
- **周报归档**：事故/变更按周索引——复盘知识不随时间丢失

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [2026-11-19-headlamp-6-warnings-incident.md](../notes/2026-11-19-headlamp-6-warnings-incident.md) | 6 警告事件排查根因与修复 |
| [2026-11-09-weekly-postmortem-index.md](../notes/2026-11-09-weekly-postmortem-index.md) | 周报复盘索引 |
| [knative-removal-record-20261013.md](../notes/knative-removal-record-20261013.md) | Knative 下线记录 |
| [root-artifact-cleanup-20261113.md](../notes/root-artifact-cleanup-20261113.md) | 工件清理 |
| [tekton-demo-cicd-removal-record-20261028.md](../notes/tekton-demo-cicd-removal-record-20261028.md) | Tekton demo 清理 |
