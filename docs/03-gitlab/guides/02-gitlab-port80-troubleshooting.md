# 02 · GitLab 端口 80 故障排查：Cilium 残留规则

> **主题**：GitLab 监听 80 但本地访问超时的根因与修复——k3s/Cilium 删除后的清理
> **实测**：历史实测（B 级）；根因模式可复用
> **原篇索引**：见 §4

---

## 1. 概念：现象与根因链

**现象**：GitLab Nginx 正确监听 `0.0.0.0:80`，但 `http://127.0.0.1:80` 连接超时；其他端口（8060/8088）正常。

**根因链**：

```text
环境中曾部署 k3s + Cilium → k3s 被删除
   → Cilium 清理不完整，遗留：
     ① iptables/nftables 规则（约 42 条 CILIUM 相关 mangle/nat 规则仍在生效）
     ② /etc/cni/net.d/05-cilium.conflist CNI 配置残留
     ③ 可能还有 bpf 残留文件
   → 遗留规则把发往 80 的流量劫持/丢弃 → 本地访问超时
```

**为什么只有 80**：Cilium 规则按端口/网段配置，80 恰好被遗留规则命中——其他端口不受影响。

## 2. 排查路径（可复用方法论）

```bash
# 1. 确认服务本身正常
ss -tlnp | grep :80                  # Nginx 在听
curl -v --max-time 3 http://127.0.0.1:8060   # 其他端口正常 → 服务没坏

# 2. 查 iptables/nftables 遗留规则
iptables-save | grep -i cilium       # 遗留 CILIUM 规则
nft list ruleset | grep -i cilium

# 3. 查 CNI 残留
ls /etc/cni/net.d/                   # 05-cilium.conflist 残留

# 4. 逐层剥离验证
iptables -t nat -D <rule>            # 临时删一条测一次（谨慎）
```

**方法论**："服务监听正常 + 特定端口不通" → 先怀疑**包路径上的中间层**（防火墙/代理/CNI 残留），而不是服务本身。

## 3. 修复实录（port80 系列四篇）

1. 定位 42 条 CILIUM 遗留规则 → 清理 iptables/nftables
2. 删除 `/etc/cni/net.d/05-cilium.conflist`
3. 验证 80 端口恢复 + GitLab 页面正常
4. 收尾：记录清理清单防复发

**教训**：删除 k3s/Cilium 必须按官方 uninstall 流程——手工删 manifests 会留包管理之外的残留（iptables/CNI/bpf）。

## 4. 推荐规范

- **CNI 卸载走官方流程**：`cilium uninstall` / k3s 卸载脚本——不手工删 manifests
- **"服务正常但端口不通"排障树**：服务监听 → 本机防火墙 → 中间层规则（iptables/nft/conntrack）→ 路由
- **环境清理清单化**：删组件前列残留面（iptables/CNI/bpf/系统dirs），删后逐项核对

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [gitlab-port80-explanation.md](../gitlab-port80-explanation.md) | 根因解释（Cilium 残留规则） |
| [gitlab-port-80-troubleshooting.md](../gitlab-port-80-troubleshooting.md) | 排查过程 |
| [gitlab-fix-port80.md](../gitlab-fix-port80.md) | 修复执行 |
| [gitlab-port80-cleanup-final.md](../gitlab-port80-cleanup-final.md) | 收尾清理清单 |
