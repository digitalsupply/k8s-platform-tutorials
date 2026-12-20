# GitLab 主机磁盘 99%：不是「100 次提交」，是 Docker 镜像和 containerd 内容库

> 2026-12-20，`ubuntu01`（GitLab 主机，`192.168.67.201`）根分区 77G 用到 76G，
> 只剩 1.1G，`df` 显示 99%。
>
> 第一反应是「好几个仓库都提交了 100 次左右，是不是提交历史把盘写满了」。
> 结论：**提交历史和这次爆盘没有关系**。GitLab 全部仓库加起来只有 758MB，
> 其中提交 178 次的教程仓库只占 4.7MB。真正的 46G 在 `/var/lib/containerd`，
> 是 87 个没人用的 Docker 镜像（0 个容器）留下的层。
>
> 清理后：**76G → 28G，99% → 37%**，单次 `docker system prune` 回收 48.58GB。

## 1. 现象

```text
$ df -h /
Filesystem      Size  Used Avail Use% Mounted on
/dev/sda1        77G   76G  1.1G  99% /
```

`gitlab-ctl status` 里 gitaly 是 `down`，看起来像「仓库服务被磁盘打挂」：

```text
down: gitaly: 113888s, normally up, want up; run: log: (pid 310314) 630717s
```

但实际进程在跑，日志里也一直在正常响应 `InfoRefsUploadPack`：

```text
$ ps -o pid,etime,cmd -p 3215353
    PID     ELAPSED CMD
3215353    23:54:13 /opt/gitlab/embedded/bin/gitaly serve /var/opt/gitlab/gitaly/config.toml
```

> **坑**：这里的 `down` 是 runit supervise 状态失真（进程 23 小时前被带外拉起，
> `sv` 的 supervise 目录没跟上），不是真的挂了。看到 `down` 先 `ps` + 看
> `/var/log/gitlab/gitaly/current`，别急着 `restart`——磁盘只剩 1G 时重启
> 一堆服务反而容易把状态写坏。

## 2. 先算清「100 次提交」到底占多少

GitLab 侧仓库总量（`project_statistics`）：

```bash
sudo -u gitlab-psql /opt/gitlab/embedded/bin/psql \
  -h /var/opt/gitlab/postgresql -d gitlabhq_production -At -F'|' -c \
  "select p.name, pr.commit_count, pg_size_pretty(pr.repository_size)
     from projects p join project_statistics pr on pr.project_id=p.id
    order by pr.repository_size desc limit 10;"
```

```text
openwebui|19312|462 MB
deeptutor|3863|245 MB
ChinaStudyFree|42|14 MB
k8s-platform-tutorials|178|4777 kB
compassio|160|2820 kB
platform-gitops|133|1800 kB
deeptutor-gitops|78|34 kB
china-study-free-gitops|11|15 kB
openwebui-gitops|14|14 kB
tekton-platform-gitops|1|9535 bytes
```

```text
$ du -sh /var/opt/gitlab/git-data
758M    /var/opt/gitlab/git-data
```

对比很直接：

| 仓库 | 提交数 | 仓库大小 | 平均每次提交 |
|---|---|---|---|
| k8s-platform-tutorials | 178 | 4.7MB | ~27KB |
| ChinaStudyFree | 42 | 14MB | ~340KB |
| deeptutor | 3863 | 245MB | ~65KB |
| openwebui | 19312 | 462MB | ~25KB |

**Git 是按对象增量存储的**：一次提交只新增「变化的 blob + 目录树 + commit 对象」，
文本文件 100 次提交通常就是个位数 MB。100 次提交 ≈ 几 MB，和 46G 差 4 个数量级。

真正会让仓库变大的从来不是「提交次数」，而是：

- 提交了**二进制大文件**（镜像 tar、模型权重、视频、`node_modules`、`.venv`）；
- 大文件**进了历史**，后来删掉也还在 `.git` 里（只能 `filter-repo` 清）；
- LFS / artifacts / packages / uploads 这些 GitLab 侧存储。

这套环境里 462MB 的 openwebui 和 245MB 的 deeptutor 也是「文件大 + 提交多」，
但仍然只占 758MB，跟 46G 的容器镜像不是一个量级。

## 3. 真正吃硬盘的大户

清理前的账本：

| 路径 | 大小 | 是什么 |
|---|---|---|
| `/var/lib/containerd/io.containerd.content.v1.content` | **34G** | 镜像层 blob（395 个 sha256） |
| `/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs` | **12G** | 解压后的镜像快照（overlay 层） |
| `/var/opt/gitlab/prometheus/data` | 4.4G | GitLab 自带 Prometheus TSDB |
| `/root` | 14G | 工作副本 + `node_modules`/`.venv` + 包缓存 |
| `/var/log/journal` | 848M | systemd journal |
| `/var/log/gitlab` | 391M | Omnibus 各组件日志（含 430 个 `.gz`） |
| `/var/opt/gitlab/backups` | 726M | GitLab 备份 |
| `/var/opt/gitlab/git-data` | 758M | **全部 Git 仓库** |

`/var/lib/containerd` 46G 的构成：

```text
$ docker system df
TYPE            TOTAL     ACTIVE    SIZE      RECLAIMABLE
Images          87        0         47.7GB    14.21GB (29%)
Containers      0         0         0B        0B
Local Volumes   0         0         0B        0B
Build Cache     12        0         1.037GB   0B
```

**87 个镜像、0 个容器**——全是构建/拉取残留，没有一个在用。

为什么能堆到 47.7G：

1. 每次 `docker build` / `docker pull` 都往 content store 写 blob，镜像重建后
   旧层失去引用变成悬空层，但不会自动删；
2. 镜像清单里有大量 `<none>:<none>`、创建时间显示 `57 years ago` 的 1GB 级条目
   ——典型的 Harbor/Trivy 扫描反复拉层 + 构建中断留下的半成品；
3. overlayfs 快照目录是这些层的解压副本，content 存一份、快照再存一份，
   所以「34G blob + 12G snapshot」是同一批镜像的两次计费。

> **坑**：`docker system df` 报的 `RECLAIMABLE 14.21GB (29%)` 是**严重低估**。
> 实际 `docker system prune -a` 回收了 **48.58GB**。它按「共享层不重复计」估算，
> 0 容器时又不敢把共享层算进可回收。判断能不能清，看的是「容器数」而不是这个数字。

## 4. 清理动作（已执行）

按「可重新生成、无引用」的标准只删垃圾：

| # | 动作 | 回收 |
|---|---|---|
| 1 | `docker system prune -a -f --volumes` | **48.58GB** |
| 2 | `journalctl --vacuum-size=200M` | 655MB |
| 3 | `apt-get clean` | ~200MB |
| 4 | 删 7 天前的轮转日志 `find /var/log -name '*.gz' -mtime +7 -delete` | ~100MB |
| 5 | `rm -rf ~/.bun/install/cache/*`（纯包缓存，可重下） | 1.5GB |

清理前后：

```text
BEFORE  /dev/sda1  77G  76G  1.1G  99%
AFTER   /dev/sda1  77G  28G   49G  37%
```

执行前确认过安全性：

- `docker ps -a` 为空、`docker volume ls` 为空、无本地 gitlab-runner、无 systemd 单元依赖 docker；
- Harbor registry `192.168.67.202:8443` 可达（`/v2/` 返回 401 = 需认证，属正常），
  镜像需要时可以重新 pull；
- 仓库本体（758M）和 GitLab 备份（726M）**没动**。

## 5. 缓解思路（防复发）

按「先止血、再监控、最后改架构」三层：

**立刻能加的两条**

```bash
# 1) 每周清一次悬空镜像与构建缓存（0 容器时更狠，可 -a）
docker image prune -f && docker builder prune -f

# 2) 限制 journal 上限，写进 /etc/systemd/journald.conf
SystemMaxUse=500M
```

**配置层**

- GitLab 自带 Prometheus 默认保留 15 天，4.4G。只当本机监控用的话降到 7 天：
  ```ruby
  # /etc/gitlab/gitlab.rb
  prometheus['flags'] = { 'storage.tsdb.retention.time' => '7d' }
  ```
  改完 `gitlab-ctl reconfigure`（**要挑业务低峰，别在磁盘告急时做**）。
- `/var/log/gitlab` 交给自带 logrotate，确认 `daily` + `rotate 7` + `compress` 生效，
  别只留默认的 30 天。
- 备份只留最近 2~3 份，`gitlab_rails['backup_keep_time'] = 604800`。

**仓库层（和「100 次提交」真正相关的部分）**

- 二进制不进 git：镜像 tar、模型权重、`node_modules`、`.venv` 一律 `.gitignore`；
- 必须存的大文件走 Git LFS；
- 历史里的大文件用 `git filter-repo` 清，再让 GitLab 跑 Housekeeping / `git gc --prune=now`；
- 定期看 `project_statistics`，谁突然涨到几百 MB 就去查是不是又提交了产物。

**架构层**

- 容器运行时数据是「写放大」最狠的一类：条件允许就把
  `/var/lib/containerd`、`/var/lib/docker` 放到独立数据盘/独立分区，
  爆的时候只伤镜像缓存，不连带 GitLab 和系统盘；
- 构建和运行分开：CI 的 BuildKit 缓存不该和 GitLab 主机共用一块盘；
- 加容量告警（node_exporter 已有，`node_filesystem_avail_bytes / size < 15%` 触发），
  别等 `df` 到 99% 才发现。

## 6. 这次没动的东西，以及为什么

| 对象 | 大小 | 不删的理由 |
|---|---|---|
| `/var/opt/gitlab/prometheus/data` | 4.4G | 服务正在写，直接删 TSDB 会损坏；正确做法是改 retention 后由 TSDB 自己淘汰 |
| `/var/opt/gitlab/backups/*.tar` | 726M | 唯一一份 19.5.0 全量备份，属于「不可再生」 |
| `/root/*/node_modules`、`.venv` | 5.6G | 可再生，但属于开发工作副本，删了会打断正在做的事；磁盘已回到 37%，没必要 |
| `/var/opt/gitlab/git-data` | 758M | 全部仓库，业务数据 |
| `/opt/gitlab`、`/usr` | 7.9G | 程序本体 |

## 7. 复现命令（只读诊断）

```bash
# 1) 先看整体，再看谁大
df -h /; df -i /
du -x -h -d1 / | sort -hr | head

# 2) 容器运行时账本（注意 RECLAIMABLE 会低估）
docker system df -v
docker ps -a; docker volume ls

# 3) GitLab 仓库真实占用
du -sh /var/opt/gitlab/git-data
sudo -u gitlab-psql /opt/gitlab/embedded/bin/psql \
  -h /var/opt/gitlab/postgresql -d gitlabhq_production -At -F'|' -c \
  "select p.name, pr.commit_count, pg_size_pretty(pr.repository_size)
     from projects p join project_statistics pr on pr.project_id=p.id
    order by pr.repository_size desc limit 10;"

# 4) 别漏了「已删除但仍被进程占着」的空间
lsof -nP +L1 | awk 'NR>1{s+=$7} END{printf "%.0f MB\n", s/1048576}'
```

## 8. 一句话结论

**100 次提交撑不爆盘（几 MB 而已），撑爆盘的是 87 个没人用的 Docker 镜像。
看到 `df` 满，先 `du` 定位到目录，再看 `docker system df` 和 journal/prometheus 这三类
「自动增长、从不自动回收」的东西。**
