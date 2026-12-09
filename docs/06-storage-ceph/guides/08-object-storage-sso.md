# 36 · 对象存储与 Ceph Dashboard SSO

> **主题**：Ceph RGW 对象存储 + SAML/OIDC 集成（云原生访问层知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §6

---

## 1. 概念：对象存储在云原生里的位置

```
块存储（RBD）── 有状态应用（CNPG 实例卷、数据库）
文件存储（NFS）── 共享挂载（测试类）
对象存储（RGW/S3）── 无状态数据（备份归档、静态资源、大文件）
```

**本集群的"MinIO"是命名错误**：`10.0.0.31:7480` 上跑的是 **Ceph RGW（RADOS Gateway）**——Ceph 自带的 S3 兼容网关。排查方法：7480 端口 banner、`radosgw` 进程、RGW 特有端点（`/admin`）。

**S3 API 的两种访问路径**：

| 路径 | 工具 | 用途 |
|---|---|---|
| radosgw-admin | 集群运维命令 | 建用户、配 bucket、配 caps、配额 |
| S3 API | s3cmd/aws-cli/boto | 应用接入、备份读写 |

**SSO 两种协议**：SAML 2.0（企业级、断言签名）与 OIDC（现代、轻量）——Ceph Dashboard 只支持 SAML，GitLab 是 OIDC IdP，协议不匹配需要桥。

## 2. 原理：RGW 架构与 Keycloak 协议转换

**RGW 架构**：`radosgw` 进程（ceph-01/02/03 部署）监听 S3 API → 数据落 RADOS（对象以 pool+index 组织）→ 用户/桶/配额是 RGW 自己的元数据（radosgw-admin 管理）。

**Keycloak 协议转换桥**（本集群实战方案）：

```
GitLab（OIDC IdP）←── OIDC ──→ Keycloak（broker 身份代理）── SAML 2.0 ──→ Ceph Dashboard
                   认证                    协议转换+断言签名         消费端
```

Keycloak 侧配 GitLab OIDC broker（导入 GitLab OIDC 客户端元数据）→ 配 SAML client 指向 Dashboard（导出 Dashboard 的 SP metadata）→ 用户登录链：Dashboard → Keycloak → GitLab 登录 → 回跳。

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| RGW | `10.0.0.31:7480`（ceph-01），Ceph Reef 18.2.8 自带 |
| 备份目标 | `pg-backups` bucket（独立 RGW 用户 + 配额 + bucket policy） |
| SSO | Keycloak 桥接 GitLab OIDC → Dashboard SAML（实战记录见原篇） |
| 节点客户端 | ceph-common + s3cmd 已装（2026-10-06 实测） |

## 4. 推荐规范

**RGW 治理最小权限三件套**（本集群备份体系实测设计）：
- **独立用户**：每个应用一个 RGW 用户（不是 admin），凭据进独立 K8s Secret
- **bucket policy**：只授目标 bucket 的对象读写，不给桶管理权
- **配额**：user/bucket 级配额，防备份无限膨胀

```bash
# 用户与配额管理（radosgw-admin，ceph-01 上）
radosgw-admin user create --uid=<app> --display-name=<app>
radosgw-admin quota set --uid=<app> --quota-scope=user --max-size=10G
radosgw-admin bucket policy set --uid=<app> --bucket=<bucket> --policy-file=policy.json
```

**SSO 运维规范**：
- Keycloak realm/客户端配置变更后，Dashboard 会话可能残留（stale session）——用户切换账号时注意
- Dashboard 的 SAML metadata URL 保持可达；GitLab OIDC 回调地址与 Keycloak broker 一致
- 证书：Keycloak 与 Dashboard 的 SAML signing cert 轮换要同步，否则登录链断

## 5. 日常运维实践（可执行）

**节点侧双通道验证**（备份巡检、容量排查、运维直连）

```bash
# RBD 侧
rbd ls k8s-rbd; rbd info k8s-rbd/<镜像>; rbd du k8s-rbd/<镜像>
# S3 侧（凭据从 secret/配置文件取，不落命令行）
s3cmd ls s3://<bucket>/
```

**备份体系联动**：RGW 是 [06-pg-backup-system](../guides/06-pg-backup-system.md) 的存储后端——对象存储可用性直接决定备份成败，巡检要覆盖 RGW（`s3cmd ls` + 对象数核对）。

**SSO 登录链排障顺序**：Dashboard 登录页 → Keycloak 认证 URL 可达 → GitLab 回调 → 断言签名证书匹配 → Dashboard 会话——按链路逐段验证。

## 6. 原篇索引

| 原篇 | 内容 |
|---|---|
| [minio-vs-ceph-rgw-analysis.md](../notes/minio-vs-ceph-rgw-analysis.md) | "MinIO 命名错误"完整排查过程、RGW 两种访问路径 |
| [ceph-s3-rbd-client-setup-20261006.md](../notes/ceph-s3-rbd-client-setup-20261006.md) | 节点装 ceph-common/s3cmd 验证 RBD 与对象存储双通道 |
| [keycloak-gitlab-ceph-saml-sso.md](../notes/keycloak-gitlab-ceph-saml-sso.md) | Keycloak 接 GitLab OIDC → Dashboard SAML 实战全流程（含踩坑） |
