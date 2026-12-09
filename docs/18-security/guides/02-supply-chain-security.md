# 02 · 软件供应链安全：SBOM、Cosign、SLSA、Kyverno 与 Falco

> **主题**：镜像供应链（签名/来源/漏洞）、运行时检测——18 章 guides/01 的供应链与运行时两域展开
> **实测**：Kyverno/Falco 集群内无（F 级）；Harbor Trivy 扫描器存在（B 级，03 章 guides/03）；镜像签名无（F 级）
> **知识来源**：SLSA 规范 + 官方文档消化（D 级）

---

## 1. 概念：供应链安全的信任链

```text
源码（commit 签名）→ 构建（可复现）→ 镜像（digest 固定 + 签名）
  → 仓库（Harbor：扫描 + 准入）→ 集群（准入校验签名）→ 运行时（Falco 检测异常）
```

**核心问题**：集群拉到的镜像**是谁构建的、有没有漏洞、能不能信**——默认"能信"是供应链攻击面。

## 2. SBOM（软件物料清单）

**概念**：镜像的"成分表"（依赖树 + 版本）——漏洞命中（Log4Shell 类）时**秒答"我中没中"**而非翻代码。

**生成**：Syft（构建时生成，镜像层内）/ Trivy（`trivy image --format cyclonedx`）。

**重要性**：**推荐**——Harbor Trivy 已存在（03 章 guides/03），**SBOM 生成是配置级改动**（扫描时附带生成）——漏洞应急响应的最低成本投资。

## 3. Cosign 签名 + SLSA 等级

**Cosign**（sigstore）：镜像签名（keyless 模式走 OIDC——与 13 章 SSO 同生态）；** admission 校验**：只允许已签名镜像进集群。

**SLSA 等级**（构建溯源强度）：

| 等级 | 证明 |
|---|---|
| SLSA 1 | 构建脚本固定 |
| SLSA 2 | 构建服务托管 |
| SLSA 3 | 构建隔离 + 可复现 |
| SLSA 4 | 双人审核 + 全固化 |

**重要性**：**条件性**——签名+准入防"镜像被换"；**单人实验环境的威胁模型弱**（拉镜像的通道都受控）——**合规/多人协作环境才需要 SLSA 级投入**。本集群：**SBOM（低门槛）→ 签名（团队扩大后）**。

## 4. Kyverno（集群内无，11 章 guides/04 §1 的策略展开）

**镜像来源限制**（策略示例）：

```yaml
# 只允许 Harbor 的镜像进集群（策略即代码）
apiVersion: kyverno.io/v1
kind: ClusterPolicy
metadata:
  name: require-harbor-registry
spec:
  validationFailureAction: Enforce
  rules:
    - name: check-registry
      match: { any: [{ resources: { kinds: [Pod] } }] }
      validate:
        message: "镜像必须来自 Harbor"
        pattern:
          spec: { containers: [ { image: "harbor.local:8443/*" } ] }
```

**重要性**：**条件性**（11 章 guides/04 结论）——原生能力不够时的合规自动化。

## 5. Falco（集群内无）

**概念**：内核级运行时检测——syscall 规则（"shell 出现在容器里"="容器逃逸信号"），eBPF/probe 采集。

**重要性**：**条件性**——运行时检测的价值在**有真实威胁面**（多租户/公网入口）；本集群 PSA 未全覆盖（18 章 guides/01 坑 2）是更基础的缺口——**先 PSA 后 Falco**。

## 6. 重要性总评与落地顺序

```text
本集群供应链安全的正确顺序：
1. Harbor Trivy 扫描强制化（scan on push，CI 门禁 10 章 guides/03）← 成本最低
2. SBOM 生成（Trivy CycloneDX）← 漏洞应急的秒答能力
3. PSA restricted 全覆盖（18 章 guides/01）← 运行时基座
4. Kyverno 镜像来源限制（策略即代码）
5. Cosign 签名 + admission 校验（多人/合规时）
6. Falco 运行时检测（威胁面真实化后）
```

## 7. 延伸

- 策略引擎选型 → [11 章 guides/04](../../11-gitops-platform/guides/04-policy-as-code-multicluster.md)
- Harbor 扫描现状 → [03 章 guides/03](../../03-gitlab/guides/03-harbor-registry.md)
- 运行时基座（PSA）→ [18 章 guides/01](01-security-overview.md)
