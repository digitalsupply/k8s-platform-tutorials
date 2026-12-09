# 01 · 流量路径：Traefik、IngressRoute 与 LoadBalancer

> **主题**：入口流量路径（External LB → Traefik → Service → Pod）、IngressRoute 修复、cloudflared 排障
> **实测**：2026-11 历史实测（B 级）；入口架构以 current-state 为准
> **原篇索引**：见 §5

---

## 1. 概念：入口流量五段式

```text
Client → LoadBalancer IP（MetalLB L2 / cloudflared 隧道）
  → Traefik（IngressRoute 规则匹配 → 服务）
  → Service（ClusterIP → endpoints）
  → Pod
```

**IngressRoute**（Traefik CRD）：比 K8s Ingress 更强的路由（中间件链、权重、TCP/UDP）——本集群入口的事实标准。

## 2. 本集群入口架构（traefik-routing-architecture）

- Traefik（entrypoint 80/443）+ IngressRoute 声明路由
- MetalLB L2 提供 ExternalIP（07 章 loadbalancer-ip-summary）
- cloudflared（隧道）：部分入口走 Cloudflare 隧道——**排障先确认走哪条路径**（直连 LB 还是隧道）

## 3. ingressroute-fix-summary 修复结论

路由修复模式：规则优先级/中间件顺序/命名空间引用错位的典型修复——**IngressRoute 的 priority 字段决定匹配顺序**，多规则共存时的头号坑。

## 4. 日常运维实践

```bash
# 入口健康
kubectl get ingressroute -A
kubectl -n <ingress-ns> get pods | grep traefik
# 路由验证（从外部 curl 各域名）
curl -v http://<domain>/health
# Traefik dashboard（只读查看路由表）
kubectl -n <ingress-ns> port-forward svc/traefik 9000:9000
```

## 5. 推荐规范

- **路由 as code**：IngressRoute 进 Git（ArgoCD 同步）
- **优先级显式声明**：多规则共存必写 priority——依赖默认序是隐患
- **入口双路径排障**：LB 直连与 cloudflared 隧道分别验证——别混着测

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [traefik-routing-architecture.md](../notes/traefik-routing-architecture.md) | 入口架构与路由设计 |
| [ingressroute-fix-summary.md](../notes/ingressroute-fix-summary.md) | IngressRoute 修复汇总 |
| [loadbalancer-ip-summary.md](../notes/loadbalancer-ip-summary.md) | LB IP 分配摘要 |
| [cloudflared-troubleshooting.md](../notes/cloudflared-troubleshooting.md) | cloudflared 排障 |
