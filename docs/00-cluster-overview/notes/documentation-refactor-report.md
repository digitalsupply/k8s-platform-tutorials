# 全仓库文档重构报告（20 章 guides 化）

> **日期**：2026-12-09 ｜ **范围**：`docs/` 全部 20 章（00~19）
> **模式**：每章 `guides/` 正式教程（概念→原理→配置→日常实践→本集群实践→故障排查→推荐规范→原篇索引）+ README 重定位为入口；notes 原始记录全部保留

---

## 1. 各章 guides 落地清单

| 章 | guides | 覆盖 notes/根目录文档 |
|---|---|---|
| 00 集群全景 | 4 篇（架构/etcd 恢复/生产化差距/工具链版本） | 7 篇 notes |
| 01 K8s 核心 | 3 篇（升级全程/核心对象/运维） | 10 篇 notes + 升级五线执行报告（历史文档纳入 git 保全） |
| 02 Cilium/eBPF | 3 篇（原理/迁移/策略对比） | 19 篇 notes + 根目录 13 篇教程 + labs/experiment |
| 03 GitLab | 4 篇（安装访问/端口80/Harbor/CI-CD 集成） | 3 篇 notes + 根目录 8 篇 |
| 04 可观测性 | 5 篇（三支柱/监控栈/Loki/Tempo/告警治理） | 31 篇 notes + tempo3 5 篇 + 根目录 4 篇历史文档 |
| 05 Linux | 1 篇（实战案例） | 3 篇 notes（根目录 11 篇教程保留） |
| 06 存储/Ceph | 9 篇（基础→Ceph→PV→CSI→CNPG→备份→运维→对象存储→案例） | 22 篇 notes（首章试点，规划+报告见本章 notes/） |
| 07 网络 | 3 篇（流量路径/Service 数据面/隧道 DNS） | 9 篇 notes + 根目录 3 篇排障 |
| 08 控制面 HA | 3 篇（apiserver/kube-vip/etcd） | 8 篇 notes |
| 09 事故与不可逆 | 2 篇（事故复盘/三个不可逆） | 5 篇 notes + 根目录 1 篇 |
| 10 CI/CD | 2 篇（架构落地/OpenWebUI 案例） | 12 篇 notes + 根目录 1 篇 |
| 11 GitOps 平台化 | 3 篇（覆盖/Secret/IaC） | 4 篇 notes + platform-gitops-repo |
| 12 PVE | 3 篇（存储布局/批量部署/KVM） | 6 篇 notes + iac/ 六篇 |
| 13 SSO/OIDC | 1 篇集成索引 | 20 篇 notes（编号序列保留） |
| 14 容器 | 1 篇集成索引 | 根目录 8 篇教程保留 |
| 15 面试速查 | 1 篇集成索引 | 根目录 16 篇保留 |
| 16 中间件 OS | 1 篇 | 根目录 1 篇 |
| 17 SRE | 1 篇 | 根目录 1 篇 |
| 18 安全 | 1 篇 | 根目录 5 篇 |
| 19 审计 | 1 篇 | 审计报告/fix-log/专项 6 篇 + findings/ |

## 2. 同步修改

- 外部引用：`12/14/15/19` 章对 06 章 guides/01 的引用改链（4+2 处）
- 坏链修复：00 章 guides/03（层级）、18 章 14-rbac（证据路径）
- 历史文档保全：01 章升级五线执行报告、04 章 CHANGE-RECORD/DEAD-RULES/MCRUN/REPORT 纳入 git（原 untracked）

## 3. 质量检查（最终）

| 检查 | 结果 |
|---|---|
| 全仓库 448+ 篇文档链接 | ✅ 0 坏链 |
| notes 原始记录 | ✅ 197 篇全保留 |
| git diff --check | ✅ 通过 |
| 三端一致 | ✅ GitLab = GitHub = 本地（678c2e0） |

## 4. 证据分级（全仓库执行）

A 实测（本次/PVE/ceph-01 直采）、B 历史实测（notes 记录）、C 历史配置、D 官方规范（联网核实）、E 工程建议、F 未验证（ceph-01 SSH 恢复前）——指南内已标注。

## 5. 遗留问题

1. ceph-01 SSH 已恢复可达（2026-12-09 经 PVE 凭据直采成功）——历史"未验证"项已闭环为 A 级
2. WAL 归档 failed_count=1（2026-11-20）待查（06 章 guides/06）
3. `pg-secret` 弱口令待轮换（06 章 guides/07）
4. VolumeSnapshotClass/PgBouncer/pg_stat_statements 未启用（06 章建议在）
5. 01/04 章历史 untracked 文档已纳入 git——仓库内不再有游离文件
