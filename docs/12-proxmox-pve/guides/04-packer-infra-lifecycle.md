# 04 · Packer 与基础设施生命周期自动化

> **主题**：Golden Image（Packer）、基础设施生命周期（构建→部署→更新→退役）
> **实测**：Packer 集群内无（F 级）；golden image 方法论已有实践（B 级，12 章 guides/02 的 cloud-init 金镜像）
> **知识来源**：HashiCorp 文档消化（D 级）

---

## 1. 概念：Golden Image 与基础设施即镜像

**问题**：手工装机的机器"各自漂移"（每一台都手工改，长此以往无法重建）——**镜像化的机器可弃可换**。

```text
手工装机（漂移）→ cloud-init 首启（12 章 guides/02 已达成）
  → Packer 金镜像（build 一次，批量部署）——镜像固化 OS 层状态
  → 机器 = 镜像 + 声明（cloud-init/Ansible）
```

**Packer 的位置**：build 流水线产出**可部署的虚拟磁盘**（qcow2/raw）——与 Terraform（部署）+ Ansible（持续配置）构成三层（12 章 guides/02）。

## 2. Packer 架构

```text
Packer builder（qemu/virtualbox/vmware）
  → provisioner（shell/ansible/chef——装机时配置）
  → post-processor（vagrant/容器转换）
  → 产物：golden image（模板 VM 磁盘）
```

**与 PVE 的集成**：Packer 产出 qcow2 → PVE import（`qm importdisk`）→ 模板 VM → clone 批量部署（12 章 guides/02 的批量链路）。

## 3. 本集群现状（如实）

| 项 | 现状 |
|---|---|
| Packer | 无（模板 VM 手工构建） |
| 金镜像实践 | **cloud-init 注入已达成**（12 章 guides/02：openEuler 批量部署）——"声明式首启"有了，"固化 OS 层"没有 |
| 模板 VM 更新 | 手工（OS 补丁靠 VM 内手工更新）——**漂移源** |

**差距**：当前模板 VM 是"手工装好的一次性快照"——**不可复现**（谁装的、装的什么版本无记录）；Packer 把"装机"变成代码（可 review 可重复）。

## 4. 重要性分析

| 级别 | 判断 |
|---|---|
| 批量 VM 持续运维 | **推荐**——模板 VM 数量 >3 或 OS 补丁频繁时，Packer 的"装机即代码"收益明确 |
| 本集群（19 VM，实验定位） | **条件性**：openEuler 三台批量部署已走通 cloud-init 链路（12 章 guides/02）——**Packer 的边际价值在模板 VM 的可复现性** |
| 触发条件 | 模板 VM 重建（OS 大版本/安全补丁）→ 手工重建不可复现时 |

**务实判断**：本集群 VM 生命周期长（K8s 六节点 250d+）——**模板 VM 更新频率低**，Packer 优先级低于其他章建议项（灾备演练/供应链扫描）。

## 5. 基础设施生命周期自动化（全景）

```text
构建（Packer 金镜像）→ 部署（Terraform/clone）→ 配置（Ansible/cloud-init）
  → 更新（镜像重建 + 滚动替换）→ 退役（12 章 guides/02 的下线清单）
```

**本集群生命周期现状**：部署层 IaC 化 ✅（Terraform Proxmox）；构建层手工 ⬜（Packer）；退役层清单化 ✅（05/09 章 guides）；**更新层最弱**（VM 内手工补丁）——漂移的主要来源。

## 6. 推荐规范

- **构建进代码**：模板 VM 的构建过程 Packer 化——重建可复现
- **更新走镜像**：VM 更新 = 新镜像 + 替换（不可变方向，11 章 guides/03 §4）
- **生命周期四段检查**：构建/部署/配置/退役每段有 owner——**更新段补位**（当前最弱）
- **优先级判断**：实验环境先"可复现部署"（已达成），再"可复现构建"（Packer）
