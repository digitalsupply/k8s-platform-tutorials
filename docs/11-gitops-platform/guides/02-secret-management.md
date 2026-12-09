# 02 · Secret 管理：Sealed Secrets 与 Vault/ESO 决策

> **主题**：Secret 进 Git 的方案谱系、Sealed Secrets 迁移实录、Vault+ESO 可行性决策
> **实测**：2026-11-08 历史实测（B 级）
> **原篇索引**：见 §4

---

## 1. 概念：Secret 进 Git 的方案谱系

```text
明文 Secret（反模式：Git 泄露 = 凭据泄露）
  → Sealed Secrets（Controller 加密，私有 Git 可存）← 本集群已落地
  → SOPS（多 KMS/ PGP 加密）
  → External Secrets Operator + Vault（动态凭据 + 审计）← 评估后未上
```

**Sealed Secrets 机制**：`kubectl create secret ... --dry-run ... -o yaml | kubeseal` → 加密的 SealedSecret 进 Git → Controller 解密成 Secret。**私钥在集群里**——Git 仓库泄露 ≠ 凭据泄露（需要集群私钥才能解）。

## 2. 本集群落地（sealed-secrets-openwebui）

- Sealed Secrets Controller v0.41.2 安装
- open-webui 3 个明文 Secret 迁移：**3 个 SealedSecret 全部 Synced，控制器创建的 Secret 数据哈希与迁移前完全一致**（业务无差异验证）
- 验证方法：迁移前后 Secret data 哈希比对

## 3. Vault + ESO 可行性决策（vault-eso-feasibility）

**结论**：技术上可行、资源充足；**真正的决策点是两个**：
1. **能否接受 Vault 的 unseal 运维**（多 key 分片、恢复演练——Vault 自身成了新的 HA 难题）
2. **是否真的需要审计/动态凭据**（Sealed Secrets 已解决"进 Git"问题；动态凭据的价值在轮换自动化）

**决策**：本集群维持 Sealed Secrets，Vault 记为"有明确需求再上"的条件性建议——**不为用而用**。

## 4. 推荐规范

- **Sealed Secrets 是私有 Git 的务实解**：Controller 私钥备份（PVC/备份体系）——私钥丢 = 所有 SealedSecret 不可解
- **明文 Secret 零容忍**：CI 变量、GitOps 仓库都不进明文——审计按此查
- **Vault 上车的条件**：动态凭据/审计合规/多集群共享——单集群小环境不值
- **迁移验证**：哈希比对 + 业务验证双确认

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [sealed-secrets-openwebui-2026-11-08.md](../notes/sealed-secrets-openwebui-2026-11-08.md) | Sealed Secrets 安装 + 3 Secret 迁移实录 |
| [vault-eso-feasibility-2026-11-08.md](../notes/vault-eso-feasibility-2026-11-08.md) | Vault+ESO 可行性与决策 |
