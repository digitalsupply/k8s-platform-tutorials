# 02 · openEuler 批量部署：Terraform + cloud-init + Ansible 全链路

> **主题**：批量 VM 部署的完整工程链路（Proxmox provider + cloud-init 金镜像 + Ansible 基线）
> **实测**：2026-11 历史实测（B 级，web01/sweb01/lb01 三台落地）
> **原篇索引**：见 §5

---

## 1. 概念：批量部署为什么要三层

```text
Terraform（Proxmox provider）  → 批量创建/克隆 VM（基础设施声明）
  + cloud-init                 → 首启配置（用户/网络/SSH/hostname）
    + Ansible                  → 基线加固（后续配置管理）
```

单层都不够：Terraform 建完是裸机（cloud-init 补首启）；cloud-init 只做首启（Ansible 管持续）；**三层叠加 = 可重复、可 review、可销毁**。

## 2. 本集群落地实录（openeuler-batch-deploy）

**目标**：teacher 上批量 3 台 openEuler（web01/ sweb01/ lb01，2C/2Gi，user hao）。

**链路**：Terraform `proxmox` provider（API Token 认证）→ clone 模板 VM → cloud-init 注入（IP/用户/SSH key）→ Ansible 基线（主机名/加固）→ 验证 SSH。

**踩坑记录**（batch-ops/troubleshooting 资产）：cloud-init 网络配置与 PVE 网络桥接匹配、user-data 语法、模板 VM 的 cloud-init 种子清理。

## 3. 金镜像方法论（iac/02 cloudinit-golden-template）

**Golden image**：模板 VM + Packer 固化 → 批量 clone。**镜像里不留秘密**（user-data 注入）——镜像可共享，秘密在声明里。

## 4. 日常运维实践

```bash
# Terraform 侧
cd assets/xceuler/terraform && terraform plan && terraform apply
# cloud-init 验证（首启后）
ssh hao@<ip> 'cloud-init status --long'
# Ansible 基线
ansible-playbook -i inventory baseline.yml
```

## 5. 推荐规范

- **API Token 最小权限**：Terraform Proxmox Token 只给 VM 管理权限——不root
- **cloud-init 只做出声明基座**：持续配置全走 Ansible——两层职责不混
- **模板 VM 定期重建**：金镜像随 OS 补丁更新——不长期挂旧模板
- **批量变更先 plan**：Terraform plan 进 review——批量 apply 前看清 diff

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [openeuler-batch-deploy-2026-11.md](../notes/openeuler-batch-deploy-2026-11.md) | 三台 openEuler 批量部署实录 |
| [vm-110-115-archive.md](../notes/vm-110-115-archive.md) | VM 档案（历史 VM 记录） |
| [xceuler-repo-readme.md](../notes/xceuler-repo-readme.md) | xceuler 仓库说明 |
| [iac/](../iac/) | IaC 六篇（terraform-proxmox/cloudinit/golden/ansible/baseline/batch-ops/troubleshooting）+ labs |
