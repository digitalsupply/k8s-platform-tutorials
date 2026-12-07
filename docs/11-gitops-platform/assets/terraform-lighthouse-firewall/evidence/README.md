# 真实执行证据：Lighthouse 防火墙 9 → 21

## 环境

| 项 | 值 |
|---|---|
| 日期 | 2026-11-23 |
| 云 | 腾讯云 Lighthouse，`ap-beijing` |
| 实例 | `lhins-xxxxxxxx`（文档保留值；原始记录在内网资产） |
| Terraform | 1.17.2 |
| provider | `tencentcloudstack/tencentcloud` 1.83.44 |
| tccli | 3.1.206.1 |

## 实际发生了什么

1. 用 Terraform 写了 12 条新增规则的配置，`init`/`validate` 通过；
2. 读 provider 源码发现资源是**整表独占**，且 Read 不返回 `Ipv6CidrBlock`；
3. 线上原有 9 条规则中有 6 条 IPv6，apply 会删除它们并锁死 SSH；
4. **放弃 Terraform apply**，保留配置作为迁移基线；
5. 改用 `tccli lighthouse CreateFirewallRules`（追加语义）写入 12 条；
6. 规则总数 9 → 21，原有规则（含 6 条 IPv6）完整保留；
7. 从外部网络验证 TCP 端口和 DERP HTTPS。

> 没有实际执行 `terraform plan`（当时缺凭证，随后就因 provider 限制中止）。
> 因此本目录不提供 tfplan 证据；教程里出现的 `Plan: ... destroy` 是按资源语义推导的示意，
> 已明确标注“示意”，不是伪造的执行输出。

## 变更前：9 条

见 [`before-rules.json`](before-rules.json)。

| 协议 | 端口 | CIDR | 说明 |
|---|---|---|---|
| TCP | 22 | `::/0` | SSH（IPv6） |
| TCP | 22 | `0.0.0.0/0` | SSH（IPv4） |
| TCP | 80 | `::/0` / `0.0.0.0/0` | HTTP |
| TCP | 443 | `::/0` / `0.0.0.0/0` | HTTPS |
| TCP | 3389 | `::/0` / `0.0.0.0/0` | RDP |
| UDP | 3389 | `::/0` / `0.0.0.0/0` | RDP |
| ICMP | ALL | `0.0.0.0/0` | Ping |
| ICMPV6 | ALL | `::/0` | IPv6 Ping |

其中 IPv6 规则 6 条。provider 1.83.44 读不到它们，这是不能 apply 的根本原因。

## 本次追加：12 条

见 [`append-rules.json`](append-rules.json)。

| 协议 | 端口 | 用途 |
|---|---|---|
| TCP | 8443 | DERP over HTTPS |
| UDP | 3478 | DERP STUN |
| TCP | 8080 | derper HTTP |
| TCP | 21115 | RustDesk NAT 测试 |
| TCP/UDP | 21116 | RustDesk ID 注册/心跳 |
| TCP | 21117 | RustDesk 中继 |
| TCP | 21118 / 21119 | RustDesk WebSocket |
| TCP | 7000 | frp 控制 |
| TCP | 8089 / 8449 | frp vhost |

## 变更后：21 条

见 [`after-rules.json`](after-rules.json)（API 原始输出，`TotalCount=21`）。

关键校验：

- 规则总数：`9 + 12 = 21`；
- 原有 9 条全部还在；
- 6 条 IPv6 规则全部还在；
- 新增的 12 条全部为 `ACCEPT`。

## 外部验证

```bash
nc -zv 198.51.100.10 8443
nc -zv 198.51.100.10 7000
curl -k https://198.51.100.10:8443/derp/latency-check   # HTTP 200
```

验证从**另一台公网机器**发起，不只看目标机 `ss -lntup`；防火墙/安全组在链路上，
本机监听正常不代表外部可达。

## 回滚

```bash
tccli lighthouse DeleteFirewallRules \
  --InstanceId lhins-xxxxxxxx \
  --FirewallRules "$(cat append-rules.json)" \
  --region ap-beijing
```

只删本次新增的 12 条，原有 9 条不受影响。

## 结论

- **能不用 Terraform 的场景**：资源模型不匹配、爆炸半径不可接受、有更安全的追加型 API；
- **仍然保留 Terraform 的价值**：配置、import 流程、快照、闸门都是未来迁移的基线；
- **最重要的教训**：provider 读不到的字段，在 state 里就是不存在；
  对整表独占资源，下一次 apply 就可能把它删掉。
