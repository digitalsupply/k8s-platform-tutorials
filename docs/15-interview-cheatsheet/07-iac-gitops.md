# 07 · IaC / Terraform / Ansible / GitOps 面试题

> 详细证据：[11 GitOps 10-iac-evolution](../11-gitops-platform/10-iac-evolution.md)。
> 云上资源与 state 的完整实战（Lighthouse 防火墙 9→21、为什么最终不 apply）：
> [11 GitOps 11-terraform-state-cloud-firewall](../11-gitops-platform/11-terraform-state-cloud-firewall.md)。

## 1. Ansible 幂等性

**一句话**：幂等 = 执行 1 次和 N 次结果一样；用模块描述最终状态，不用裸 `shell`。

**本环境**：`idempotency-handlers.yml` 第一次 `changed=1`，第二次 `changed=0`。

## 2. Ansible handlers

**一句话**：handler 只在 notify 任务 changed 时触发，play 结束统一执行。

**本环境**：第一次触发 `debug`，第二次不触发；`baseline.yml`/`k8s-node.yml` 有 restart sshd/sysctl/containerd/kubelet handlers。

## 3. `--check --diff`

**一句话**：只预演 + 显示文件差异；check 模式不真正装包/起服务，依赖链可能假失败。

**本环境**：worker03 check 发现 `/etc/hosts` 漂移、chrony 待安装；`Enable time sync` 在 check 下假失败，已加 `when: not ansible_check_mode`。

## 4. delegate_to

**一句话**：把某一步委托给另一台主机，常用于“在控制机跑 kubectl/调 API”。

**本环境**：worker play 中 delegate_to localhost 输出 `control node: teacher` / `target node: worker03`。

## 5. inventory 动态化

**一句话**：从 K8s/PVE/云 API 实时生成 inventory，避免手工维护 IP。

**本环境**：`inventory_k8s.py` 读 `kubectl get nodes`，生成 3 cp + 3 worker。

## 6. roles 复用

**一句话**：role 打包 tasks/defaults/handlers/templates/files，playbook 只引用角色。

**本环境**：`roles/preflight` 被 `roles-demo.yml` 复用，输出 kernel/files/swap。

## 7. 什么时候不该用 Ansible

**一句话**：大规模、频繁重建、强一致场景，SSH 推送式配置管理太慢，转不可变镜像/Packer。

**本环境**：6 节点 Ansible 合适；1000 节点默认 forks=10 要分批，且无法保证从干净状态构建。

## 8. Terraform state

**一句话**：state 是 HCL 与真实资源的映射，也是依赖图和敏感数据的载体；生产必须**远端 backend + 锁 + 加密 + 版本**，不能放本地或 Git。

**展开**：

- 后端：腾讯云用 COS（原生锁），AWS 用 S3（`use_lockfile`）或 DynamoDB；自建 GitLab 可用 HTTP backend；
- 锁：同一时刻只允许一个 apply；卡住先确认没有并发，再 `force-unlock`；
- 拆分：按爆炸半径拆 state（network/compute/data），不要一个 state 管全公司；
- 敏感：state 里可能有密码/私钥，权限按密钥级别管；`sensitive=true` 只影响输出，不影响 state 明文。

**本环境**：Proxmox 是 `terraform state list` 3 台 VM；无 backend、本地 `terraform.tfstate`、有 backup 文件（反面教材）。Lighthouse 案例则完整走了一遍“快照 → import → plan 闸门 → 放弃 apply”，见 [11 章](../11-gitops-platform/11-terraform-state-cloud-firewall.md)。

## 9. plan 审查

**一句话**：`plan -out=tfplan` + `show` 是变更审批核心，不要直接 apply；看到 `destroy`/`must be replaced` 先停。

**本环境**：plan 发现 3 台 VM `started=false -> true` 漂移，未 apply。云上防火墙案例里，按资源语义推导的 plan 会 `9 to destroy`（含 SSH 和 6 条 IPv6），因此中止。

## 10. drift 检测

**一句话**：`terraform plan` 带 refresh 才对比真实资源；`-refresh=false` 只看 state。

**本环境**：`-refresh=false` 显示 No changes；带 refresh 显示 3 台 VM 漂移。

## 11. 模块化

**一句话**：模块封装一类资源的参数/输出，root module 组合。

**本环境**：Terraform 单模块；生产建议 `modules/proxmox-vm` + `envs/prod`。

## 12. import 存量资源

**一句话**：`terraform import` 把已有资源纳入 state，再补 HCL 对齐；不能先 apply 再 import。

**本环境**：文档给出 `terraform import '...node["k8s-lab-w01"]' teacher/130`；未实际 import 生产资源。

## 13. ArgoCD vs Flux

**一句话**：都是声明式 GitOps；ArgoCD 有强 UI/Application 模型，Flux 更控制器化。

**本环境**：ArgoCD 31 App 全 Synced/Healthy；Flux 未部署。

## 14. 单一事实源 + drift 自动纠正

**一句话**：Git 是唯一事实源，selfHeal 自动纠正漂移，prune 控制删除。

**本环境**：app-of-apps `prune=false/selfHeal=true`；31 App 全 Synced/Healthy。

## 15. PR 即变更审批

**一句话**：MR/PR 是审批入口，合并后自动同步；变更可审计是 GitOps 的免费副产品。

**本环境**：每次提交都有 commit/author/time/diff，ArgoCD 追踪 Git；回滚=revert commit。

## 16. 演进逻辑

| 阶段 | 解决 |
|---|---|
| 雪花服务器 | 每台不一样、重建靠记忆 |
| 配置管理 | 手工改易漂移，用幂等 playbook |
| 不可变基础设施 | 配置漂移/环境不一致，镜像构建一次 |
| GitOps | 变更不可审计/部署靠人，Git 单一事实源 |

**一句话**：后一代不取代前一代；Terraform 管生命周期、cloud-init 管首启、Ansible 管长生命周期 VM、GitOps 管 K8s 工作负载。

## 17. state 丢了 / 锁卡住 / 敏感值泄露

**一句话**：丢了先恢复版本或备份，再重新 import；锁卡住先确认没有并发 apply，再 `force-unlock`；泄露先轮换凭据。

**展开**：

- 恢复优先级：backend 对象版本 → `state pull` 备份 → 按资源 ID 重新 import → 最后才手改 JSON；
- 不要用“重新 apply”恢复：没有 state 会尝试新建重复资源；
- `state rm` 只移除账本，不删真实资源；`destroy` 才删；
- state 里的密码/私钥泄露，先轮换，再查访问日志，最后才考虑清历史。

## 18. 云上放行端口为什么不能直接 apply

**一句话**：先看资源模型是**逐条追加**还是**整表独占**；整表独占时，配置里没写的规则会被删。

**本环境（真实案例）**：`tencentcloud_lighthouse_firewall_rule` 是整表独占，且 provider 1.83.44 读不到 `Ipv6CidrBlock`。线上 9 条规则（含 SSH 和 6 条 IPv6）会被清空，所以没有 apply；改用 `tccli CreateFirewallRules` 追加 12 条，规则 9 → 21，IPv6 全保留。

**关键句**：provider 读不到的字段，在 state 里就是不存在；对整表独占资源，下一次 apply 就可能把它删掉。

## 19. state 里的敏感数据怎么处理

**一句话**：state 当密钥管；backend 加密 + 最小权限 + 访问审计；敏感值尽量放 Vault/云 Secrets，用 data source 引用。

**纠偏**：`sensitive = true` 只隐藏 CLI 输出，不改变 state 里的明文。

## 20. Terraform 与 K8s / GitOps 的边界

**一句话**：Terraform 管集群外的基础设施（VPC、LB、DNS、节点池、防火墙），ArgoCD 管集群内工作负载；两边都管会双写和漂移。

**本环境**：Terraform 建 PVE VM / 云资源；ArgoCD app-of-apps 管 31 个应用。

## 21. 什么时候不该用 Terraform

**一句话**：资源模型不匹配、爆炸半径不可接受、有更安全的追加型 API 时，正确做法是**不用**，并保留迁移基线。

**本环境**：Lighthouse 防火墙案例。面试时重点讲“怎么判断”和“怎么安全退出”，而不是“Terraform 不行”。
