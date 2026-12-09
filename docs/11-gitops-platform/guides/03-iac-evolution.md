# 03 · IaC 演进：Ansible、Terraform 与不可变基础设施

> **主题**：配置管理三代演进（雪花→Ansible→Terraform→GitOps）、Terraform state 与云防火墙实践
> **实测**：本环境实测（assets/iac-evolution、terraform-lighthouse-firewall）
> **原篇索引**：见 §4

---

## 1. 概念：每一代解决什么痛点

```text
雪花服务器（手工 SSH 改，无追溯）
  → Ansible（进程内配置管理：幂等剧本，VM 还在但可重建）
  → Terraform（声明式基础设施：云资源 API 声明，state 记事实）
  → GitOps/不可变基础设施（镜像+声明，进化终点：机器可弃）
```

**选型判据**：改文件系统/进程配置 → Ansible；创建云资源/网络 → Terraform；应用部署 → GitOps。**不是替代关系，是分层**。

## 2. Terraform 要点（11-terraform-state-cloud-firewall）

- **state 是事实源**：`terraform plan` 读 state + 真实云——state 丢 = 资源不可管理（state 备份是 P0）
- **state 漂移**：手工改云资源 → plan 显示 diff——漂移要么回 Git 要么 import，**别 plan/apply 掩盖**
- **cloud firewall 实践**（lighthouse-firewall 实测）：防火墙规则 IaC 化的收益（变更可追溯 + 漂移检测）

## 3. 本环境 IaC 现状

- Ansible：节点级操作（k3s 升级 playbook、containerd 重启——01 章 assets/ansible）
- Terraform：云防火墙（lighthouse）——有限但真实
- GitOps：应用层主力（ArgoCD，guides/01）

## 4. 推荐规范

- **state 备份纳入备份体系**：Terraform state（S3/加密）丢 = 云资源失联
- **漂移定期审计**：`terraform plan` 进巡检——发现漂移先判断谁改的
- **分层不混用**：Ansible 管机器内、Terraform 管云外、GitOps 管集群——边界写进团队约定
- **不可变方向**：能重建的都别手工改——手工改的每一处都是未来的事故谜题

## 5. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [10-iac-evolution.md](../10-iac-evolution.md) | 三代演进详解与判据（根目录文档） |
| [11-terraform-state-cloud-firewall.md](../11-terraform-state-cloud-firewall.md) | Terraform state 与云防火墙实践（根目录文档） |
| [assets/iac-evolution/](../assets/iac-evolution/) / [assets/terraform-lighthouse-firewall/](../assets/terraform-lighthouse-firewall/) | 实测证据 |
