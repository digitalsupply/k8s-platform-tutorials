# 36 · 对象存储与 Ceph Dashboard SSO

> **主题**：Ceph RGW 对象存储 + SAML/OIDC 集成（云原生访问层知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[minio-vs-ceph-rgw-analysis.md](notes/minio-vs-ceph-rgw-analysis.md)、[ceph-s3-rbd-client-setup-20261006.md](notes/ceph-s3-rbd-client-setup-20261006.md)、[keycloak-gitlab-ceph-saml-sso.md](notes/keycloak-gitlab-ceph-saml-sso.md)

---

## 1. "MinIO" 是一场命名错误

本集群 `10.0.0.31:7480` 上跑的是 **Ceph RGW（RADOS Gateway）**——Ceph 自带的 S3 兼容网关，不是 MinIO。排查方法：`7480` 端口服务 banner、`radosgw` 进程、RGW 特有端点（`/admin`）。

**RGW 两种访问路径**：
- `radosgw-admin`：集群运维管理（建用户、配 bucket、配 caps）
- S3 API：应用接入（s3cmd/aws-cli/boto）

## 2. 节点侧客户端（2026-10-06 实测，可执行）

在节点装 `ceph-common` + `s3cmd`，验证 RBD 与对象存储双通道：

```bash
# RBD 侧
rbd ls k8s-rbd; rbd info k8s-rbd/<镜像>; rbd du k8s-rbd/<镜像>
# S3 侧（凭据从 secret 或配置文件取，不落命令行）
s3cmd ls s3://<bucket>/
```

**用途**：备份体系的对象存储验证（[34-pg-backup-system.md](34-pg-backup-system.md) §6）、容量排查、运维直连。

## 3. Ceph Dashboard SSO：协议转换桥

**问题**：Ceph Dashboard（Reef 18.2.8）只支持 SAML 2.0；GitLab 是 OIDC IdP——协议不匹配。

**方案**：Keycloak 做桥梁：

```
GitLab（OIDC IdP）←── OIDC ──→ Keycloak（协议转换）── SAML 2.0 ──→ Ceph Dashboard
```

Keycloak 侧配 GitLab OIDC broker + 发 SAML assertion 给 Dashboard；用户登录链：Dashboard → Keycloak → GitLab 登录 → 回跳。

## 4. 推荐规范：RGW 治理

**最小权限三件套**（本集群备份体系实测设计）：
- **独立用户**：每个应用一个 RGW 用户（不是 admin），凭据进独立 K8s Secret
- **bucket policy**：只授目标 bucket 的对象读写，不给全桶管理权
- **配额**：`radosgw-admin user quota` 设 user/bucket 配额，防备份无限膨胀

```bash
# 用户与配额管理（radosgw-admin，ceph-01 上）
radosgw-admin user create --uid=<app> --display-name=<app>
radosgw-admin quota set --uid=<app> --quota-scope=user --max-size=10G
radosgw-admin bucket policy set --uid=<app> --bucket=<bucket> --policy-file=policy.json
```

**S3 API 版本对齐**：应用接入用与 RGW 兼容的 S3 API 版本；s3cmd/aws-cli 的 `--signature` 二选一按服务端支持定。

## 5. SSO 运维提醒

- Keycloak realm/客户端配置变更后，Dashboard 会话可能残留（用户切换账号时 stale session 问题，见原篇）
- Dashboard 的 SAML metadata URL 要保持可达（Keycloak 侧变更后核对）
- GitLab OIDC 应用回调地址与 Keycloak broker 一致
- 证书：Keycloak 与 Dashboard 双方的 SAML signing cert 轮换要同步，否则登录链断

## 6. 与备份体系的关系

RGW 是 [34-pg-backup-system.md](34-pg-backup-system.md) 的存储后端：`pg-backups` bucket、独立 RGW 用户 + 最小权限 bucket policy + 配额。对象存储的可用性直接决定备份体系成败——这也是巡检要覆盖 RGW 的原因。
