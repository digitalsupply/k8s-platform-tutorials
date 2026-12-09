# 01 · API Server 内存治理与 HA 架构

> **主题**：apiserver 内存分析（watch 分布不均）、HA 架构问题（kube-vip 单点）
> **实测**：2026-10~11 历史实测（B 级）
> **原篇索引**：见 §4

---

## 1. 概念：apiserver 的内存模型

apiserver 内存 = 对象缓存（etcd watch 缓存）+ watch 连接数 + CRD OpenAPI 缓存 + Go 堆。**不是泄漏**——是负载的函数。

**watch 分布不均**（本集群实测结论）：三个 apiserver 的 watch 连接分布严重不均——某台 apiserver 扛了不成比例的 watch → 内存差异大。**负载不均比总量超标更值得治理**。

## 2. 治理实践（apiserver-memory-analysis + remediation）

```bash
# watch 分布（谁扛了多少 watch）
kubectl get --raw /metrics | grep apiserver_storage_watchers
# 按请求类型拆（Prometheus）
sum by (instance) (rate(apiserver_request_total[5m]))
# 内存水位
container_memory_working_set_bytes{pod=~"kube-apiserver.*"}
```

**remediation 结论**：watch 不均的源头（聚合端点/CRD controller 的 watch 集中）+ 内存 limit 按 watch 量重设。

## 3. HA 架构问题（kube-vip-apiserver-analysis）

**结论**：功能上能跑，但**架构上是单点**——与"3 控制面 + kube-vip VIP"的 HA 目标不一致。

**正确形态**：worker 的 kubelet 与全集群 kube-proxy 统一指向 **VIP `10.0.0.168:6443`**——apiserver 直连 IP（绕过 VIP）= 单点 + 切换不生效。

## 4. 推荐规范

- **apiserver 访问统一走 VIP**：kubelet `--kubeconfig` 里的 server 地址 = VIP——切换才生效
- **watch 负载均衡**：聚合端点/CRD controller 的 watch 分散——定期查 watch 分布
- **内存 limit 按 watch 量**：不是拍脑袋值
- **HA 验证**：主动停一台 apiserver → kubelet 自动重连其余（切换演练）

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [apiserver-memory-analysis-20261109.md](../notes/apiserver-memory-analysis-20261109.md) | 内存拆解（watch/CRD/缓存/堆） |
| [apiserver-remediation-20261109/](../notes/apiserver-remediation-20261109/) | 治理执行 |
| [kube-vip-apiserver-analysis.md](../notes/kube-vip-apiserver-analysis.md) | HA 架构分析（VIP 单点结论） |
