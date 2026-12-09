# 06-storage-ceph 文档重构报告（Phase 6 产出）

> **日期**：2026-12-09 ｜ **对应规划**：[documentation-refactor-plan.md](documentation-refactor-plan.md)
> **结果**：guides/ 九篇正式教程落地，README 重定位为入口，原始 notes 全部保留

---

## 1. 新增文档

| 文档 | 说明 |
|---|---|
| `guides/01-storage-basics.md` | 存储基础大教程（由章根 10 迁入，修复内嵌历史数字的引用方式） |
| `guides/02-ceph-cluster-ops.md` | Ceph 集群运维（容量阈值规范为联网核实 D 级证据） |
| `guides/03-storage-pv-lifecycle.md` | 存储卷生命周期与 Released 清理 |
| `guides/04-ceph-csi-operator.md` | CSI 与 Operator 模式 |
| `guides/05-cnpg-architecture.md` | CNPG 架构与连接认证 |
| `guides/06-pg-backup-system.md` | PostgreSQL 备份体系 |
| `guides/07-pg-daily-ops.md` | PG 日常运维 cookbook |
| `guides/08-object-storage-sso.md` | 对象存储与 Dashboard SSO |
| `guides/09-ceph-csi-image-pull-failure.md` | CSI 镜像拉取事故案例 |
| `README.md`（重写） | 入口：知识地图/学习路线/guide 索引/故障案例速查/资产脚本索引 |
| 本报告 + 规划 | 重构过程留痕 |

## 2. 修改文档（引用同步）

- `docs/12-proxmox-pve/README.md`、`docs/14-containers/05-container-storage.md`、`docs/15-interview-cheatsheet/04-storage.md`、`docs/15-interview-cheatsheet/labs/README.md`：4 处引用改指 `guides/01-storage-basics.md`
- `docs/19-audit/findings/g6-storage-pve.md`、`g8-cheatsheet-readme.md`：路径引用更新（g8 顺带修复一处既有坏链）
- `assets/storage-basics/README.md`：索引改指 guides
- guides 内部：notes/assets 链接加层级前缀，guide 互链改新编号

## 3. 整合的原始资料（22 篇 notes → 9 篇 guides，无整篇复制）

见 README guides 索引表"覆盖的 notes"列：02←3 篇、03←3 篇、04←3 篇、05←3 篇、06←2 篇、07←5 篇、08←3 篇；`10`/`20` 两篇章根成熟教程直接迁入 01/09。每篇 guide 末尾"原篇索引"给出逐篇对应与关键结论。

## 4. 保留的历史资料

- `notes/` 22 篇全部原位保留（含三篇历史快照：csi-restart-analysis / disk-optimization / cnpg-upgrade-postmortem，README 已加"历史快照警示"）
- `notes/ceph-audit/` 与 `assets/ceph-audit/` 互为副本，按"原始记录原则"双份保留，README 注明
- `scripts/` 9 个脚本行为未改动，README 建立索引
- 旧文件名引用已全部清除（全仓库 grep 验证）

## 5. 真实环境验证情况（2026-12-09）

| 证据 | 级别 | 用于 |
|---|---|---|
| PV/PVC 33/33 全 Bound、SC 配方、CNPG healthy/-4 主/-3 备、async、超管无密码、备份 451MB/3541 对象、failed_count=1、m01 92% 磁盘 | A（本次实测） | 02–07 |
| PVE 主机 `teacher`（192.168.67.156）8.4.13，K8s 六节点 VM running，local-lvm 62.5% | A（本次实测，只读） | 01/02 |
| Ceph 容量阈值 0.85/0.90/0.95、70–72% 水位线 | D（联网核实） | 02 |
| Ceph 实时状态（`ceph -s`/`osd dump`） | **未验证**（ceph-01 SSH 密钥失效），以 2026-11-24 审计为 B 级 | 02 |

## 6. 尚未解决的问题

1. **ceph-01 SSH 密钥失效**——Ceph 侧实时采集受阻（PVE 主机可达，VM 凭据模式已确认，如需恢复可经 PVE 跳板）
2. **WAL 归档 failed_count=1**（2026-11-20）——PITR 能力受损，sidecar 日志未查
3. **`pg-secret` 弱口令**（app123 级）——轮换计划未执行
4. **快照能力缺失**（VolumeSnapshotClass 未装）、PgBouncer 未配、`pg_stat_statements` 未加载——guide 已给启用建议，未执行
5. labs/ 目录不存在——scripts/ 承担实验角色（guide References 已索引），未新建

## 7. 需要后续补充的知识

- ceph-01 恢复后的实时容量/阈值采集（补齐 02 的 A 级证据）
- 备份失败原因排查结果回填 06 guide
- 其余 13 章按本模式重构（本次仅 06 章，用户确认后扩展）

## 8. 质量检查结果

| 检查项 | 结果 |
|---|---|
| README/guides 链接 | ✅ 0 坏链（python 全量检查，含外部引用方） |
| notes 原始文件存在 | ✅ 22+3 全部在位 |
| scripts/assets 未误删 | ✅ 9 脚本 + 11 资产目录在位 |
| 重复正式教程 | ✅ 无（9 guide 主题互斥） |
| 失效旧路径 | ✅ 全仓库 grep 清零 |
| git diff --check | ✅ 通过 |
| 历史状态误写当前 | ✅ 历史快照三篇加警示；动态数字全部引 current-state |
| 证据分级标注 | ✅ A/B/C/D/E/F 分级写入 guide（02/05/06） |
