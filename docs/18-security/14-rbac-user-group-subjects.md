# 12 · RBAC 主体全景：cluster-admin 绑定、User/Group 主体、kubelet 认证授权与 kubeconfig 身份

> 范围：`cluster-admin` 的全部绑定主体；**非 ServiceAccount 的 Subject（User / Group）**
> 实测清单与全链路拆解；kubelet 的认证/授权机制；`super-admin.conf` 与 `~/.kube/config`
> 的区别与联系。
> 集群：kubeadm `v1.35.9`，3 control-plane + 3 worker，`--authorization-mode=Node,RBAC`。
> 数据均为 `kubectl` 实测，采集时间 2026-12-04。
> 证据：[`assets/evidence/rbac-subjects.txt`](../assets/evidence/rbac-subjects.txt)。
> 相关：[11 号 ServiceAccount 审计](11-serviceaccount-rbac-audit.md)、
> [12 号 RBAC 全景分析](12-rbac-role-binding-subject-analysis.md)（Role/ClusterRole/Binding/Subject 盘点）、
> [13 号身份与绑定对比](13-rbac-identity-binding-comparison.md)（工作负载身份 vs 访问类身份）。

## 一、cluster-admin 的绑定主体

```bash
kubectl get clusterrolebinding -o json | jq -r '
  .items[] | select(.roleRef.name=="cluster-admin") |
  "\(.metadata.name) => " + ([.subjects[]?|"\(.kind):\(.name)"]|join(","))'
```

实测（2026-12-04，3 个 ClusterRoleBinding，无命名空间级 RoleBinding 引用它）：

| ClusterRoleBinding | Subject | 身份来源 | 权限通道 |
|---|---|---|---|
| `cluster-admin` | `Group: system:masters` | 内置 | apiserver **硬编码绕过 RBAC** |
| `kubeadm:cluster-admins` | `Group: kubeadm:cluster-admins` | kubeadm ≥1.29 生成 | **RBAC**（可审计、可回收） |
| `headlamp-root-cluster-admin` | `ServiceAccount: headlamp/headlamp-root` | ArgoCD 下发（tracking-id: `platform-headlamp:rbac.authorization.k8s.io/ClusterRoleBinding:headlamp/headlamp-root-cluster-admin`） | RBAC |

### 1.1 `system:masters`：硬编码，不走 RBAC

- 证书 **O 字段**即组名。控制面实测：

  ```text
  /etc/kubernetes/super-admin.conf  →  subject=O=system:masters, CN=kubernetes-super-admin
  ```

- 授权链里命中特权组直接 allow，**不进入 RBAC authorizer**。因此：

  | 操作 | 效果 |
  |---|---|
  | 删除 `cluster-admin` 这个 CRB | 该组成员仍然全权 |
  | 修改 `cluster-admin` ClusterRole | 该组成员仍然全权 |
  | 调整 `--authorization-mode` | 仍然全权（与 RBAC 配置无关） |
  | 审计 reason | 不是 `RBAC: allowed by ...`，看不到 binding |

- 实测（模拟一个无任何绑定的用户，仅挂该组）：

  ```bash
  $ kubectl auth can-i '*' '*' --as=nobody --as-group=system:masters
  yes
  $ kubectl auth can-i delete nodes --as=nobody --as-group=system:masters
  yes
  $ kubectl auth can-i '*' '*' --as=nobody
  no
  ```

- 内置 CRB 带 `kubernetes.io/bootstrapping=rbac-defaults` +
  `rbac.authorization.kubernetes.io/autoupdate=true`，删除后会被 bootstrap
  policy 控制器自动重建。

- **等价边界**：控制面上 `/etc/kubernetes/pki/ca.key` 存在，持有它即可签发
  `O=system:masters` 的证书——"谁能读 ca.key"等价于"谁是超级管理员"。

### 1.2 `kubeadm:cluster-admins`：kubeadm 1.29+ 的可审计管理员

kubeadm 1.29 起把日常管理员与应急通道分开：

| 文件 | 证书 Subject | 权限来源 |
|---|---|---|
| `admin.conf` | `O=kubeadm:cluster-admins, CN=kubernetes-admin` | RBAC：CRB `kubeadm:cluster-admins` → 内置 `cluster-admin` |
| `super-admin.conf` | `O=system:masters, CN=kubernetes-super-admin` | apiserver 硬编码特权 |

实测授权 reason（可审计、可回收）：

```json
{"allowed":true,
 "reason":"RBAC: allowed by ClusterRoleBinding \"kubeadm:cluster-admins\"
           of ClusterRole \"cluster-admin\" to Group \"kubeadm:cluster-admins\""}
```

注意三点：

- 该 CRB **没有** `autoupdate` 注解，不会被 apiserver 自动重建；
- 它绑的还是内置 `cluster-admin`（`*/*/*` + 所有 nonResourceURL），**权限上等价于
  system:masters，只是走 RBAC 通道**——要真正降权需换成自定义 ClusterRole；
- `cluster-admin` ClusterRole 规则为纯通配、无 `aggregationRule`：

  ```json
  [{"apiGroups":["*"],"resources":["*"],"verbs":["*"]},
   {"nonResourceURLs":["*"],"verbs":["*"]}]
  ```

### 1.3 `headlamp/headlamp-root`：业务侧引入的第 3 个全权入口

Headlamp 控制台用的高权限 SA（ArgoCD 管理）。SA token 泄露面比证书更大，
应评估降权或收敛到专用命名空间。

---

## 二、User / Group 主体：类型、查询与"组里有哪些人"

### 2.1 三种 Subject

`subjects[].kind` 只有三种：`User`、`Group`、`ServiceAccount`。

- **User / Group 不是 API 资源**：`kubectl get users` 不存在。它们是**认证器的产出**
  （x509 的 CN/O、OIDC claims、Webhook 响应），集群里没有对象可枚举；
- 同名不同源的组会合并进同一个 `user.Groups` 集合；
- `system:authenticated` / `system:unauthenticated` 由 apiserver 自动附加。

### 2.2 查询命令

列出全部 User/Group 主体（一条命令）：

```bash
kubectl get clusterrolebinding,rolebinding -A -o json | jq -r '
  .items[] | . as $b | ($b.metadata.namespace // "cluster") as $ns |
  (.subjects // [])[] | select(.kind=="User" or .kind=="Group") |
  [$ns, $b.metadata.name, .kind, .name, $b.roleRef.name] | @tsv' | column -t
```

或 custom-columns（不想记 jq 时）：

```bash
kubectl get clusterrolebinding \
  -o custom-columns='NAME:.metadata.name,KIND:.subjects[*].kind,SUBJECT:.subjects[*].name,ROLE:.roleRef.name'
```

看单个主体原始定义：

```bash
kubectl get clusterrolebinding system:kube-scheduler -o yaml
kubectl describe clusterrolebinding kubeadm:cluster-admins
```

反查身份能力：

```bash
kubectl auth can-i --list --as=system:kube-scheduler
kubectl auth can-i get pods --as=system:node:m01 --as-group=system:nodes
```

### 2.3 "组里有哪些人"：API 查不到，只能从认证源反查

```bash
# ① 本机所有 kubeconfig 的证书身份（CN=用户，O=组）
for f in /etc/kubernetes/*.conf /root/.kube/config; do
  d=$(kubectl config view --kubeconfig="$f" --raw -o jsonpath='{.users[0].user.client-certificate-data}' 2>/dev/null)
  [ -n "$d" ] && printf "%-42s %s\n" "$f" "$(echo "$d" | base64 -d | openssl x509 -noout -subject | sed 's/subject=//')"
done
```

实测：

```text
/etc/kubernetes/admin.conf                 O=kubeadm:cluster-admins, CN=kubernetes-admin
/etc/kubernetes/super-admin.conf           O=system:masters, CN=kubernetes-super-admin
/etc/kubernetes/controller-manager.conf    CN=system:kube-controller-manager
/etc/kubernetes/scheduler.conf             CN=system:kube-scheduler
/root/.kube/config                        O=kubeadm:cluster-admins, CN=kubernetes-admin
```

```bash
# ② CSR 里带请求者的 user/groups（本集群当时为空）
kubectl get csr -o json | jq -r '.items[] | "\(.metadata.name)\t\(.spec.username)\t\(.spec.groups|join(","))"'

# ③ 外置认证：看 apiserver 启动参数（OIDC/Webhook）
kubectl -n kube-system get pod -l component=kube-apiserver \
  -o jsonpath='{.items[0].spec.containers[0].command}' | tr ',' '\n' | grep -i oidc

# ④ 审计日志按用户名过滤（开了 audit 时）
grep '"username":"system:masters"' /var/log/kubernetes/audit.log
```

### 2.4 本集群非 SA 主体清单（实测节选）

**User 主体**：

| User | 绑定 | 说明 |
|---|---|---|
| `system:kube-controller-manager` | CRB `system:kube-controller-manager`；RB `system::leader-locking-kube-controller-manager`、`system::extension-apiserver-authentication-reader` | 控制器管理器 |
| `system:kube-scheduler` | CRB `system:kube-scheduler`、`system:volume-scheduler`；RB `system::leader-locking-kube-scheduler`、`system::extension-apiserver-authentication-reader` | 调度器 |
| `system:kube-proxy` | CRB `system:node-proxier` | kube-proxy |
| `kube-apiserver-kubelet-client` | CRB `kubeadm:apiserver-kubelet-client` → `system:kubelet-api-admin` | apiserver 访问 kubelet 的客户端证书 |
| `system:anonymous` | RB（kube-public）`kubeadm:bootstrap-signer-clusterinfo` | 匿名读 cluster-info ConfigMap |
| `system:node:m01` | **无显式 CRB** | kubelet，由 Node authorizer 特殊放行 |

**Group 主体**：

| Group | 绑定 | 用途/风险点 |
|---|---|---|
| `system:authenticated` | `system:discovery`、`system:basic-user`、`system:public-info-viewer`、Tekton 只读等 | 所有认证通过者；只给发现类权限（`list pods` 实测为 no） |
| `system:unauthenticated` | `system:public-info-viewer` | 匿名可读 `/version`、`/healthz` 等 |
| `system:nodes` | `kubeadm:node-autoapprove-certificate-rotation`、`kubeadm:kubelet-config` 等 | kubelet 证书轮换自动批准 |
| `system:bootstrappers:kubeadm:default-node-token` | `kubeadm:kubelet-bootstrap`、`kubeadm:get-nodes`、nodeclient CSR | bootstrap token join |
| `system:serviceaccounts` | `system:service-account-issuer-discovery` | 所有 SA 的公共组 |
| `system:monitoring` | `system:monitoring` | 健康检查端点 |
| `system:masters` | `cluster-admin` | **硬编码绕过 RBAC** |
| `kubeadm:cluster-admins` | `kubeadm:cluster-admins` | 日常管理员（RBAC 通道） |

---

## 三、案例详解：`system:kube-scheduler`（User 主体全链路）

### 3.1 绑定定义（CRB 原文）

```yaml
kind: ClusterRoleBinding
metadata:
  annotations: {rbac.authorization.kubernetes.io/autoupdate: "true"}
  labels: {kubernetes.io/bootstrapping: rbac-defaults}
  name: system:kube-scheduler
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: system:kube-scheduler}
subjects:
- {apiGroup: rbac.authorization.k8s.io, kind: User, name: system:kube-scheduler}
```

五列含义：`cluster`（作用域）｜`system:kube-scheduler`（绑定名）｜`User`（主体类型）｜
`system:kube-scheduler`（认证后的 username）｜roleRef（最终授予的 ClusterRole）。

### 3.2 身份来源

`/etc/kubernetes/scheduler.conf` 的客户端证书：

```text
CN=system:kube-scheduler    ← username（无 O 字段，只自动属于 system:authenticated）
```

### 3.3 ClusterRole 规则（挑代表性条目）

```bash
kubectl get clusterrole system:kube-scheduler -o json | jq -c '.rules[]'
```

| 规则 | 调度器的哪个动作 |
|---|---|
| `create` on `bindings`,`pods/binding` | 把 Pod 绑定到节点（调度最后一步） |
| `patch/update` on `pods/status` | 写 `PodScheduled` condition |
| `get/list/watch` on `nodes`,`pods`,`pvcs`,`pvs`,`csinodes` | 调度决策输入 |
| `create` on `events` | 记录 `FailedScheduling` 等事件 |
| `create` on `leases`；`get/update` on `leases` **resourceNames=kube-scheduler** | 选主（只允许操作自己那把锁） |
| `create` on `tokenreviews` / `subjectaccessreviews` | 给外部组件做鉴权判断 |
| `get/list/watch` on `deviceclasses`/`resourceslices`/`resourceclaims` | DRA 动态资源 |

`resourceNames: ["kube-scheduler"]` 说明 RBAC 有 resourceNames 维度：同一资源
只能操作指定名字的对象。

### 3.4 同一身份还有一条 kube-system RoleBinding（选主租约）

```yaml
kind: RoleBinding
metadata: {name: system::leader-locking-kube-scheduler, namespace: kube-system}
roleRef: {kind: Role, name: system::leader-locking-kube-scheduler}
subjects:
- {kind: User, name: system:kube-scheduler}
- {kind: ServiceAccount, name: kube-scheduler, namespace: kube-system}   # 同一 binding 混了 SA
```

该 Role 只允许 `watch configmaps`、`get,update configmaps names=kube-scheduler`、
`leases`/`leasecandidates` 全套。实测 `get configmaps -n kube-system` 为 **no**——
只对名字叫 `kube-scheduler` 的那一个 ConfigMap 有 get/update，不是整个命名空间。

### 3.5 一次真实请求的完整旅程

调度器把 `prod/web-1` 放到 m01：

```text
POST /api/v1/namespaces/prod/pods/web-1/binding
```

| 阶段 | 结果 |
|---|---|
| RequestInfo 解析 | `verb=create, group="", resource=pods, subresource=binding, ns=prod, name=web-1` |
| 授权链 | Node 不管；RBAC 命中 CRB 的 `pods/binding: create` → allow |
| 换成 alice | `403 Forbidden: User "alice" cannot create resource "pods/binding" ...` |

### 3.6 坑：`can-i` 里的斜杠不是子资源

```bash
$ kubectl auth can-i update pods/status --as=system:kube-scheduler
no                       # pods/status 被当成 resource=pods, resourceName=status
$ kubectl auth can-i update pods --subresource=status --as=system:kube-scheduler
yes
```

凡是对 `xxx/yyy` 的规则，测试都要用 `--subresource=yyy`。

---

## 四、kubelet 的认证与授权

### 4.1 认证：不用 `~/.kube/config`

kubelet 进程参数实测 `--kubeconfig=/etc/kubernetes/kubelet.conf`，内容：

```json
{"users":[{"name":"system:node:m01","user":{
   "client-certificate":"/var/lib/kubelet/pki/kubelet-client-current.pem",
   "client-key":"/var/lib/kubelet/pki/kubelet-client-current.pem"}}],
 "clusters":[{"cluster":{"server":"https://127.0.0.1:6443", ...}}]}
```

证书实测：

```text
subject=O=system:nodes, CN=system:node:m01
notAfter=Oct  2 22:21:29 2027 GMT
```

身份 = `CN=system:node:<节点名>` + `O=system:nodes`。证书过期前 kubelet 自己发 CSR
续期，被 `kubeadm:node-autoapprove-certificate-rotation`（绑定 `Group:system:nodes`）
自动批准——这就是 `kubelet-client-current.pem` 是符号链接、旁边有历史文件的原因。

### 4.2 授权：Node authorizer + RBAC 并集，不是纯 RBAC

`--authorization-mode=Node,RBAC`，两者**并集**（任一 allow 即放行）：

| Authorizer | 负责谁 | 依据 |
|---|---|---|
| **Node** | `system:nodes` 组 + `system:node:<nodeName>` | 该节点上被分配的 Pod：读写本节点 Pod、读这些 Pod 引用的 Secret/ConfigMap/PVC、读自己的 Node、写 events、更新 node status |
| RBAC | 其他身份 | CRB/RoleBinding |

证据：`system:node` 这个 ClusterRole 存在但 **subjects 为空**——kubelet 的 Pod
读写权限完全不来自 RBAC，而是 Node authorizer 的动态判断。

`can-i` 局限（SSAR/SSRR 没有 node 上下文，Node authorizer 无法评估）：

```bash
$ kubectl auth can-i get pods --as=system:node:m01 --as-group=system:nodes
no - No Object name found
Warning: the list may be incomplete: node authorizer does not support user rule resolution
```

**用 can-i 判断 kubelet 真实权限会低估**，不能作为 kubelet 权限的唯一依据。

### 4.3 还有第三层：NodeRestriction admission

`--enable-admission-plugins=NodeRestriction`：授权通过后再限制 kubelet 不能改
别的节点上的 Pod、不能乱设 label/ownerReferences 等。**授权 ≠ 准入**。

准确表述：

> kubelet 认证 = `/etc/kubernetes/kubelet.conf` 的客户端证书
> （CN=system:node:<node>，O=system:nodes）；
> kubelet 授权 = RequestInfo 解析后走 **Node authorizer（主）+ RBAC（辅）** 的并集，
> 再叠加 NodeRestriction 准入。

---

## 五、`super-admin.conf` 与 `~/.kube/config`：区别与联系

### 5.1 结构完全一样，区别只在证书身份

两个文件均为 kubeconfig（同一 schema），集群地址、CA 完全相同
（`https://10.0.0.61:6443`）。去掉证书内容 diff，只有名字不同：

```diff
-      "name": "kubernetes-super-admin",
+      "name": "kubernetes-admin",
-      "name": "kubernetes-super-admin@kubernetes",
+      "name": "kubernetes-admin@kubernetes",
-  "current-context": "kubernetes-super-admin@kubernetes"
+  "current-context": "kubernetes-admin@kubernetes"
```

| | `/etc/kubernetes/super-admin.conf` | `/root/.kube/config` |
|---|---|---|
| 用户 | `kubernetes-super-admin` | `kubernetes-admin` |
| 证书 Subject | `O=system:masters` | `O=kubeadm:cluster-admins` |
| 权限通道 | 硬编码绕过 RBAC | RBAC（CRB `kubeadm:cluster-admins`） |
| 可审计/可回收 | 否 | 是 |
| 来源 | kubeadm 1.29+ 应急通道 | 从 `admin.conf` 复制的日常配置 |
| 证书到期 | 2027-10-03 | **2027-01-16** |

### 5.2 kubeconfig 定义了什么（只三件事）

```text
连哪台 apiserver（cluster.server + CA）
用什么身份证明自己（user 证书/令牌）
用哪套组合（context）
```

**kubeconfig 不定义权限**。权限 100% 来自证书里的 CN/O（或 token 映射）→ 认证 →
授权。因此：复制 kubeconfig = 复制身份；`chmod 600` 只是防本机其他用户读取；
集群内组件（kubelet/scheduler/controller-manager）都不读 `~/.kube/config`，
各有 `/etc/kubernetes/*.conf`。

### 5.3 实测发现：home 副本证书没跟着续期（已修复）

**修复前**（2026-12-04 复查）两份 kubeconfig 的证书**不是同一张**：

| | `/etc/kubernetes/admin.conf` | `~/.kube/config`（修复前） |
|---|---|---|
| 证书指纹 SHA256 | `24:80:86:9E:95:38:D6:C3:6D:D2:E1:B2:64:CF:98:BB:...` | `C4:8B:51:A2:B1:64:B2:F2:9A:60:52:4D:27:2B:DE:FF:...` |
| notAfter | 2027-10-03（10-03 续过） | **2027-01-16** |
| 指向服务器 | `https://10.0.0.168:6443`（VIP） | `https://10.0.0.61:6443`（m01 直连） |

2026-10-03 那次 `kubeadm certs renew` 只更新了 `/etc/kubernetes/admin.conf`，
没同步 home 副本。当时约剩 43 天就会 401（certificate expired），而
admin.conf 还能用大半年；同时 home 副本直连 m01，m01 维护时会连不上。

**修复**（2026-12-05 已执行）：

```bash
cp /etc/kubernetes/admin.conf ~/.kube/config && chmod 600 ~/.kube/config
```

**修复后验证**（2026-12-05 实测）：

```text
证书指纹：两份完全一致（24:80:86:9E...）
指向服务器：https://10.0.0.168:6443（VIP）
kubectl get nodes → 3 control-plane Ready
kubectl auth whoami → kubernetes-admin / [kubeadm:cluster-admins system:authenticated]
```

口诀：**集群内组件各自读 `/etc/kubernetes/*.conf`；人员日常用 `~/.kube/config`，
证书续期后必须同步它，且最好指向 VIP 而不是某台控制面直连 IP。**

### 5.4 使用方式

```bash
kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes   # 单次指定
export KUBECONFIG=/etc/kubernetes/admin.conf               # 环境变量
kubectl config use-context kubernetes-admin@kubernetes    # 切 context
```

`kubectl config view` 默认把证书打码成 `DATA+OMITTED`，看真实内容要加 `--raw`。

---

## 六、风险清单与整改建议

| # | 项 | 风险 | 建议 |
|---|---|---|---|
| 1 | `super-admin.conf` 在控制面节点上 | 谁拿到文件谁就是超级管理员，删 CRB 无效 | 离线保管；收紧 `/etc/kubernetes/pki/ca.key` 权限 |
| 2 | `kubeadm:cluster-admins` 仍绑内置 `cluster-admin` | 名义可审计，实际没降权 | 换成自定义 ClusterRole |
| 3 | `headlamp/headlamp-root` SA 全权 | 业务侧第 3 个全权入口，token 泄露面大 | 评估降权或收敛命名空间 |
| 4 | ~~home kubeconfig 证书 2027-01-16 到期~~ **已修复（2026-12-05）**：同步 admin.conf 并指向 VIP，见 5.3 | ~~43 天后 401~~ 已消除 | 续期后记得同步 home 副本 |
| 5 | `impersonate` 权限（当前 admin 可 `impersonate users/serviceaccounts`） | `--as-group=system:masters` 可抬任意身份 | 对 impersonate 调用单独审计告警 |
| 6 | 无 audit policy（见 10 号文档） | 特权组使用不可追溯 | 开 audit 并对 `system:masters`/`impersonate`/CRB 变更告警 |

### 命令速查

```bash
# cluster-admin 绑定主体
kubectl get clusterrolebinding -o json | jq -r '.items[] | select(.roleRef.name=="cluster-admin") | "\(.metadata.name) => " + ([.subjects[]?|"\(.kind):\(.name)"]|join(","))'

# 全部 User/Group 主体
kubectl get clusterrolebinding,rolebinding -A -o json | jq -r '.items[] | . as $b | ($b.metadata.namespace // "cluster") as $ns | (.subjects // [])[] | select(.kind=="User" or .kind=="Group") | [$ns, $b.metadata.name, .kind, .name, $b.roleRef.name] | @tsv' | column -t

# 反查组员（证书）
for f in /etc/kubernetes/*.conf /root/.kube/config; do
  d=$(kubectl config view --kubeconfig="$f" --raw -o jsonpath='{.users[0].user.client-certificate-data}' 2>/dev/null)
  [ -n "$d" ] && printf "%-42s %s\n" "$f" "$(echo "$d" | base64 -d | openssl x509 -noout -subject | sed 's/subject=//')"
done

# 身份与能力
kubectl auth whoami
kubectl auth can-i --list
kubectl auth can-i get pods --as=someone --as-group=system:masters
kubectl auth can-i update pods --subresource=status --as=system:kube-scheduler

# 分清 401 / 403
#   Unauthorized / x509 expired          → 认证失败：证书过期、CA 不匹配、token 失效
#   Forbidden: User "x" cannot ...        → 认证成功、授权失败：用 can-i 复现
```
