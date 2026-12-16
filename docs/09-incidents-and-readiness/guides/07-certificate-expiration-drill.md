# 07 · kubeadm 证书过期演练：观察组件表现与修复

> **主题**：证书到期对组件的影响、误导性错误的识别、renew 修复全流程
> **实测**：2026-12-16 演练（master01，A 级：真实注入过期证书 + renew 修复 + 重启验证）；runbook 见 [notes/fault-lab/w4/](../notes/fault-lab/w4/w4-01-cert-expiration-drill.md)
> **配套**：注入脚本 [w4-expire-cert.py](../assets/fault-lab/w4-expire-cert.py) + renew 脚本 [w4-renew-cert.py](../assets/fault-lab/w4-renew-cert.py)

---

## 1. 概念：证书体系与到期语义

```text
kubeadm 证书三层：
  CA（ca/etcd-ca/front-proxy-ca，10 年）
    → 叶子证书（apiserver/apiserver-kubelet-client/etcd/front-proxy…，1 年）
      → kubeconfig（admin.conf/scheduler.conf/controller-manager.conf，内嵌客户端证书）
```

**到期语义**：kubeadm **不自动 renew**——叶子证书 1 年到期即故障；CA 到期是灾难级（全部重签）。证书在**静态 Pod 启动时**加载——**renew 后必须重启对应组件**（apiserver/etcd/scheduler/controller-manager），不热加载。

## 2. 原理：不同证书的故障面（通道分断法）

| 证书 | 过期后果 | 通道 |
|---|---|---|
| `apiserver.crt` | 全部客户端 TLS 失败——**连 kubectl 都进不来** | 管理面全断 |
| `apiserver-kubelet-client` | exec/logs/attach/port-forward 断，**get/create 正常** | apiserver→kubelet 单向断 |
| `apiserver-etcd-client` | apiserver 读不了 etcd——**集群状态全断** | apiserver→etcd |
| `etcd-server/peer` | etcd 集群自断 | etcd 内部 |
| `front-proxy-client` | 聚合 API/部分路径断 | front proxy |
| `scheduler/controller-manager.conf` | 对应组件认证失败重启循环 | 组件→apiserver |

**定位法**：故障按**通道**分断——先测 `kubectl get`（管理通道）再测 `exec/logs`（kubelet 通道），两通道状态差异直接指向证书。

## 3. 关键配置：演练构造（实测过的路径）

**注入**（assets/w4-expire-cert.py）：同主体 + CA 签发 + notAfter 在过去——python cryptography（`openssl x509 -not_after` 在部分版本不可用）；**crt+key 成对替换**（密钥对必须匹配）；替换后 `crictl stop` 重启 apiserver。

**修复**（assets/w4-renew-cert.py）：

```text
kubeadm certs renew apiserver-kubelet-client
  → error: must specify at least one ExtKeyUsage   ← kubeadm 此版本已知 bug（CSR 无 ExtKeyUsage）
手动 renew：ca 签发 + 正常日期（+365d）+ clientAuth 扩展（OID 1.3.6.1.5.5.7.3.2）
  → crictl stop 重启 apiserver 加载新证书
```

## 4. 本集群真实实践（2026-12-16 演练实录）

| 阶段 | 实测结果 |
|---|---|
| 基线 | 11 张叶子证书 2027-10-03 到期（290d）；3 CA 到 2036 |
| 注入 | apiserver-kubelet-client 过期（2020-01-02）→ crictl stop 重启 apiserver |
| 观察 | `kubectl get` ✅ 6 节点 / `exec` ❌ `unable to upgrade connection: Unauthorized` / `logs` ❌ `You must be logged in...` |
| 误导性 | **两条错误都是认证措辞，真实原因是 TLS 证书过期**——apiserver 把 kubelet 侧 x509 错误翻译成"未登录" |
| 修复 | kubeadm renew 撞 ExtKeyUsage bug → 手动 renew（补 clientAuth）+ 重启 |
| 验证 | exec `hello` ✅ / logs 错误消失 ✅ / check-expiration 显示 2027-12-16（364d）✅ |

## 5. 故障排查要点

- **证书过期的表象是"认证失败"**——exec/logs 报 Unauthorized/logged in 错误时，先怀疑证书（x509）不是凭据
- **通道分断定位**：get 正常 + exec 断 = apiserver-kubelet-client（或 kubelet 侧）；全断 = apiserver.crt/CA
- **`kubeadm certs check-expiration` 是巡检入口**：叶子证书 <30d 告警；CA <90d 紧急
- **renew ≠ 生效**：证书文件换了，组件不重启就还用旧证书——静态 Pod 全部要重启

## 6. 推荐规范

- **到期监控**：check-expiration 进 cron/巡检（叶子 <30d 告警，CA <90d 紧急告警）
- **到期前 renew**：kubeadm certs renew（撞 bug 时手动 renew 补 ExtKeyUsage）；renew 顺序：先叶子后重启，逐组件滚动
- **滚动重启**：apiserver 逐节点（先非关键节点验证）、etcd 逐成员（quorum 保护）、scheduler/controller-manager 单实例直停
- **备份先行**：renew 前备份 /etc/kubernetes/pki（CA 丢了全集群重做）
- **演练常态化**：证书过期演练半年一次——到期时的错误措辞（误导性）要靠演练记住

## 7. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [w4-01-cert-expiration-drill.md](../notes/fault-lab/w4/w4-01-cert-expiration-drill.md) | 完整演练七步（基线/注入/观察/修复/验证/总结） |
| [assets/fault-lab/w4-expire-cert.py](../assets/fault-lab/w4-expire-cert.py) | 过期证书生成脚本（演练注入） |
| [assets/fault-lab/w4-renew-cert.py](../assets/fault-lab/w4-renew-cert.py) | 手动 renew 脚本（kubeadm bug 绕行） |
