# 05 · 网络与配置层故障排查实战实验室：9 故障演练

> **主题**：Service/Ingress/ConfigMap/Secret/探针/滚动更新九类故障的注入、排查与修复
> **实测**：2026-12-13/14 故障实验室（故障注入 A 级：本人逐项注入验证；学员排查输出 B 级：会话实录）；方法论见 [notes/fault-lab/w2/00](../notes/fault-lab/w2/00-W2网络配置层故障方法论.md)
> **配套**：9 个故障 YAML（`../assets/fault-lab/w2-01..09.yaml`）+ 9 个 runbook（`../notes/fault-lab/w2/`）

---

## 1. 概念：流量不通时的分层模型

```text
客户端报错
  ├─ 404 → Ingress 路由层：后端 Service 不存在
  ├─ 502 → 后端层：Service 存在但不应答（端口错/应用挂）
  └─ 无响应 → Service 层
      ├─ endpoints 空：没有后端（Pod 不存在）/ selector 对不上
      └─ endpoints 空但 Pod Running：探针失败被摘（Ready=False）
```

**与 W1（Pod 生命周期）的分工**：W1 管"Pod 起不来"（调度/镜像/进程层）；W2 管"Pod 起来了但流量/配置/更新出问题"——两层合起来是 Pod 故障的完整面。

## 2. 原理：配置类故障的契约模型

```text
K8s 资源 = 数据 + 契约（type/selector/probe/strategy）
  ├─ Secret type：数据的使用说明书——控制器只按说明书格式读数据
  ├─ Service selector：字符串全等匹配——一个字符之差 endpoints 断
  ├─ volumeMounts：资源存在 ≠ 已挂载——声明层与资源层分离
  └─ 探针：readiness 摘流量 / liveness 杀容器——后果差异是语义核心
```

## 3. 关键配置：故障注入的构造法

| 故障 | 构造要点 | 实测注记 |
|---|---|---|
| Service 无 endpoints | selector 指向不存在的 app | 命名空间无 Pod 时是双因叠加（后端不存在 × selector 错） |
| selector 错 | Pod 在跑（app=web）但 Service 要 app=web-wrong | 字符串全等，经典重构事故形态 |
| Ingress 404 | backend 指向不存在的 Service | /etc/hosts 指 Traefik LB IP 可端到端验证 |
| Ingress 502 | targetPort 写错（8080 vs nginx 80） | endpoints 非空但端口错——get svc 的 PORT(S) 不显示 targetPort |
| ConfigMap 未挂载 | 命令依赖配置文件但 volumeMounts 没挂 | ConfigMap 存在（资源层）vs 没挂（声明层）——崩的是依赖配置的进程 |
| Secret 类型错 | type: Opaque 当 TLS 用 | 数据（tls.crt/key）都在，契约不对控制器不认 |
| Readiness 失败 | 探针 path 写错（/not-exist） | Pod Running 0/1——流量被摘不重启 |
| Liveness 过激 | initialDelaySeconds 5s 但应用 sleep 30s | Killing 事件是 liveness 专属签名——慢启动应用保护：startupProbe |
| 滚动更新卡住 | maxUnavailable=0 × PDB minAvailable=1 × 新 Pod 探针失败 | 三约束锁死——Deployment conditions 的 ProgressDeadlineExceeded 是官方诊断书 |

## 4. 本集群真实实践（2026-12-13/14 实测，A 级注入 + B 级排查）

| # | 故障 | 表象 | 定位层 | 决定性证据 | 修复 |
|---|---|---|---|---|---|
| 1 | Service 无 endpoints | 访问不通 | Service 层 | selector 无匹配 + 命名空间无 Pod（双因） | delete svc |
| 2 | selector 错 | 访问不通 | Service 层 | Pod `app=web` vs selector `app=web-wrong` 对照 | delete svc+pod |
| 3 | Ingress 404 | 404 page not found | 路由层 | backend `svc-not-exist` 不存在 + curl 实测 | delete ingress |
| 4 | Ingress 502 | Bad Gateway | 后端层 | endpoints 非空但端口 8080（targetPort 错） | delete 三件套 |
| 5 | ConfigMap 未挂载 | CrashLoopBackOff | 声明层 | volumeMounts 核对缺失 + ConfigMap 存在 | delete pod |
| 6 | Secret 类型错 | TLS 起不来 | 契约层 | type=Opaque vs kubernetes.io/tls 契约 | delete secret+ingress |
| 7 | Readiness 失败 | Running 0/1 无流量 | 探针层 | 探针 404 ×63 + EndpointSlice ready:false | delete pod |
| 8 | Liveness 过激 | 重启死循环 | 探针层 | Killing 事件 + Exit 137 + logs 时间点印证 | delete pod |
| 9 | 滚动更新卡住 | 更新超时 | 更新层 | ProgressDeadlineExceeded + PDB allowed=0 + 双 Pod 并存 | delete 三件套 |

**学员排查质量实录**：9 个故障全部定位到正确根因；两个"不会"时刻（targetPort 三端口关系、双 Pod 滚动更新机制）成为最佳教学——**概念困惑本身就是学习点**。

## 5. 故障排查决策树（9 故障浓缩）

```text
客户端报错
├─ 404 → Ingress 后端 Service 不存在（get ingress 对照 get svc）
├─ 502 → 后端不应答（endpoints 非空？查 targetPort vs Pod 监听）
└─ 无响应 → Service endpoints 空？
    ├─ Pod 不在 → 无后端
    ├─ Pod 在 + selector 对不上 → label 对照
    └─ Pod Running 0/1 → 探针失败（describe 的 Readiness/Liveness 事件）

Pod 配置类
├─ CrashLoop Exit 1 + 命令依赖文件 → volumeMounts 挂载核对
├─ CrashLoop Exit 137 + Killing 事件 → liveness 探针过激
└─ 更新卡住 → Deployment conditions（ProgressDeadlineExceeded）+ PDB allowed
```

**同表象区分表**：

| 表象 | 区分器 |
|---|---|
| Service 无流量 ×2 | Pod 在不在 × selector 对不对 |
| 404 vs 502 | 后端 Service 存不存在 × endpoints 是否为空 |
| endpoints 空 ×2 | Pod 在不在 + Ready 没有 |
| CrashLoop ×2 | Exit 1（挂载依赖）vs Exit 137（探针杀） |
| 更新卡住 | conditions 的 ProgressDeadlineExceeded + PDB allowed=0 |

## 6. 推荐规范

- **流量不通先分层**：404（路由）→ 502（后端）→ endpoints（Service）→ 探针（Ready）——按客户端报错类型选入口
- **targetPort 必须 describe 看**：get svc 的 PORT(S) 只显示 port——转发端口错是最隐蔽的 Service 故障
- **selector 字符串全等**：重构改 label 时 Service/Deployment 同步改——一个字符之差全链路断
- **资源存在 ≠ 已挂载**：应用 CrashLoop 且命令依赖文件 → 先查 volumeMounts 再查 ConfigMap 存在性
- **Secret type 是契约**：有控制器按格式读 → 用对应类型；答不上谁读 → Opaque
- **readiness/liveness 后果差异**：readiness 摘流量（Alive 不重启）；liveness 杀容器（Killing 事件）——慢启动应用用 startupProbe 保护
- **滚动更新三锁检查**：maxUnavailable=0 × 新 Pod 不 Ready × PDB——replicas=1 的服务别叠这三层

## 7. 原篇索引

| 原篇（notes/fault-lab/w2/） | 整合内容 |
|---|---|
| [00-W2网络配置层故障方法论.md](../notes/fault-lab/w2/00-W2网络配置层故障方法论.md) | 决策树、区分表、Secret type 契约体系、8 知识点、命令速查 |
| [w2-01~09](../notes/fault-lab/w2/) | 9 个故障 runbook（注入 YAML、排查命令、修复、实测注记） |
| [assets/fault-lab/](../assets/fault-lab/) | W1+W2 全部 17 个故障注入 YAML |
