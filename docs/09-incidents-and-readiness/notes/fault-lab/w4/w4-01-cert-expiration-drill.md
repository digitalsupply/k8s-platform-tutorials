# 演练 W4-1：kubeadm 证书过期——观察组件表现与自动修复

> 2026-12-16 实测（master01，演练后已修复清理）。目标证书：`apiserver-kubelet-client`（apiserver→kubelet 通道客户端证书）。

---

## 1. 基线：全量证书盘点

```bash
# 控制面节点上执行
kubeadm certs check-expiration
```

实测输出（2026-12-16 master01）：

```text
CERTIFICATE                  EXPIRES             RESIDUAL   AUTHORITY
admin.conf                   Oct 03, 2027       290d       ca
apiserver                   Oct 03, 2027       290d       ca
apiserver-etcd-client       Oct 03, 2027       290d       etcd-ca
apiserver-kubelet-client    Oct 03, 2027       290d       ca
controller-manager.conf     Oct 03, 2027       290d       ca
etcd-healthcheck-client     Oct 03, 2027       290d       etcd-ca
etcd-peer                   Oct 03, 2027       290d       etcd-ca
etcd-server                 Oct 03, 2027       290d       etcd-ca
front-proxy-client          Oct 03, 2027       290d       ca/front-proxy-ca
scheduler.conf              Oct 03, 2027       290d       ca
ca / etcd-ca / front-proxy-ca   Jan 14, 2036   9y
```

**读法**：11 张叶子证书 2027-10 到期（kubeadm 默认 1 年）；3 张 CA 到 2036。**kubeadm 不自动 renew**——到期即故障，需人工/自动化。

## 2. 演练目标选择与证书主体

```bash
openssl x509 -in /etc/kubernetes/pki/apiserver-kubelet-client.crt -noout -subject -issuer -dates
# subject=O=kubeadm:cluster-admins, CN=kube-apiserver-kubelet-client
# issuer=CN=kubernetes（ca 签发）
```

**为什么选它**：过期后**只断 apiserver→kubelet 通道**（exec/logs/port-forward），**管理通道（kubectl get/create）不受影响**——故障可观测且不失控。

## 3. 注入：签发过期证书（python cryptography）

```python
# 同主体、ca 签发、notAfter 设在过去（2020-01-02）
# 关键：crt 和 key 必须同时替换（密钥对匹配）
cp apiserver-kubelet-client.crt /tmp/backup-*.crt && cp apiserver-kubelet-client.key /tmp/backup-*.key
# 生成过期证书（见 assets/w4-expire-cert.py）
cp /tmp/expired.crt /etc/kubernetes/pki/apiserver-kubelet-client.crt
cp /tmp/expired.key /etc/kubernetes/pki/apiserver-kubelet-client.key
```

**重启 apiserver 加载新证书**（静态 Pod 读证书在启动时）：

```bash
crictl ps --name kube-apiserver | tail -1 | awk '{print $1}' | xargs -r crictl stop
```

## 4. 观察：各组件表现（实测）

| 通道 | 命令 | 表现 |
|---|---|---|
| 管理通道（不经过 kubelet） | `kubectl get nodes` | ✅ 正常（6 节点） |
| apiserver→kubelet | `kubectl exec <pod> -- echo hello` | ❌ `unable to upgrade connection: Unauthorized` |
| 同通道 | `kubectl logs <pod>` | ❌ `You must be logged in to the server...` |

**关键发现——误导性错误**：两条错误都是**认证措辞**，真实原因是 **TLS 证书过期**——apiserver 把 kubelet 侧的 x509 错误翻译成"未登录"。**证书过期的表象是"认证失败"，排查时别被措辞带偏**。

## 5. 修复：renew + 重启

**官方路径撞坑**：

```text
kubeadm certs renew apiserver-kubelet-client
→ error: failed to renew certificate: must specify at least one ExtKeyUsage
（kubeadm 此版本对无 ExtKeyUsage 的 CSR 的已知 bug）
```

**等效手动 renew**（assets/w4-renew-cert.py）：ca 签发 + 正常日期（+365d）+ **clientAuth 扩展**（OID 1.3.6.1.5.5.7.3.2）——补上 kubeadm 缺的 ExtKeyUsage：

```bash
python3 /tmp/w4-renew.py     # 写回 /etc/kubernetes/pki/
crictl stop <apiserver 容器>  # 重启加载新证书
```

## 6. 验证：全通道恢复

```text
kubectl exec sleep-test -- echo hello   → hello ✓
kubectl logs sleep-test                → 错误消失 ✓
kubectl get nodes                      → 6 节点 ✓
kubeadm certs check-expiration         → apiserver-kubelet-client Dec 16, 2027（364d）✓
```

## 7. 演练总结

| 阶段 | 关键认知 |
|---|---|
| 基线 | kubeadm 证书 1 年到期、CA 10 年——**到期不自动续** |
| 注入 | crt+key 必须成对替换；apiserver 启动时读证书 |
| 观察 | **证书过期 → 误导性"认证失败"错误**（exec/logs 断，get 正常）——按通道分断是定位法 |
| 修复 | kubeadm renew 的 ExtKeyUsage bug → 手动 renew 补 clientAuth 扩展 |
| 验证 | 重启后全通道恢复 + check-expiration 确认新到期时间 |

**生产规范**：证书到期监控（check-expiration 进巡检，<30d 告警）；到期前 renew（kubeadm certs renew 或等效手动）+ 重启对应静态 Pod；**renew 后必须重启**——apiserver 不热加载证书。
