# 2026-12-30 · Redis 主从+Sentinel / Cluster、三大缓存病、连接池与诊断实验记录

> 原始事实记录（只增不删）。实验全部在独立 namespace `redis-lab` 中完成，未修改 `argocd/argocd-redis`、`deeptutor/redis`、`compassio/compassio-redis`；实验结束后已于 `2026-12-30T08:14Z` 删除 `redis-lab`，配置、清单与原始结果保留在本章 `assets/`。

## 1. 环境与约束

- 集群：kubeadm Kubernetes `v1.35.9`，3 control-plane + `worker01/02/03`；节点容器运行时均为 `containerd://2.3.2`。
- Chaos Mesh：`2.7.0`，ArgoCD 托管（`platform-chaos-mesh`，selfHeal）；`chaos-daemon` DaemonSet 运行在 3 个 worker 上。
- 既有 Redis（只读盘点，证据见 [`../assets/results/existing-redis-inventory.txt`](../assets/results/existing-redis-inventory.txt) 与 [`../assets/configs/existing-redis/`](../assets/configs/existing-redis/)）：
  - `deeptutor/redis`：`192.168.67.202:8443/deeptutor/redis:7.4-alpine`（7.4.12），`maxmemory 400mb` + `noeviction`，`appendonly yes` + `appendfsync everysec` + RDB save，PVC `redis-data`（2Gi，`ceph-rbd-sc`），3 keys；
  - `compassio/compassio-redis`：`redis:7-alpine`（7.4.12），`maxmemory 384mb` + `allkeys-lru`，`appendonly no`，无 PVC，2 keys（均带 TTL）；
  - `argocd/argocd-redis`：`ecr-public.aws.com/docker/library/redis:8.6.4-alpine`（8.6.4），无 `maxmemory`、`noeviction`、`appendonly no`、`save ""`，有 `requirepass`，142 keys（均带 TTL）。
- 三套均为单实例 standalone，无高可用；实验以 `redis:7.4-alpine`（7.4.12）为版本基线，在 `redis-lab` 中独立部署，不改生产实例。
- 实验镜像：Harbor 当时因内置 Redis `MISCONF` 不可推送，改用集群可拉取的官方 `redis:7.4-alpine` 与 `python:3.12-alpine`，Python 代码通过 ConfigMap 挂载；未用私有镜像，不阻塞实验。
- 配额：namespace `redis-lab` 设置 `requests.cpu 4 / limits.cpu 8`、`requests.memory 4Gi / limits.memory 8Gi`、`pods 30`、`persistentvolumeclaims 20`；Pod 通过 `nodeAffinity` 排除 control-plane，Sentinel 数据/Sentinel Pod 用 required podAntiAffinity 分散到 3 个 worker。
- 实验密码：`RedisLabPass2026`，存于 `Secret redis-auth`（仅 lab 用）。

## 2. 部署与基线（07:48–07:51 UTC）

按清单部署：

1. `00-namespace.yaml`：Namespace、Secret、ResourceQuota；
2. `01-sentinel-stack.yaml`：`redis-sentinel-0/1/2`（初始 master 为 `redis-sentinel-0`，另外两个 `--replicaof` 以 FQDN 跟随）+ `sentinel-0/1/2`（配置模板 `resolve-hostnames yes`、`announce-hostnames yes`、quorum 2、down-after 5000ms、failover-timeout 60000ms、parallel-syncs 1；initContainer 仅在 PVC 为空时生成 `/data/sentinel.conf`，之后保留运行态配置）；
3. `02-cluster-stack.yaml`：`redis-cluster-0..5` 6 个 StatefulSet Pod（3 主 3 从），`--cluster-enabled yes`、`--cluster-announce-ip $POD_IP`、`nodes.conf` 放 PVC、headless Service `publishNotReadyAddresses: true`；init Job 等待 6 个 PING 后执行 `redis-cli --cluster create ... --cluster-replicas 1 --cluster-yes`，并通过 `cluster_state=ok` / `cluster_known_nodes=1` 做幂等保护；
4. `03-cache-lab-configmap.yaml` + `04-cache-lab.yaml`：`cache-lab` Deployment（`python:3.12-alpine`，CPU limit `2`，挂载 `app.py`、`loadgen.py`、`seed_bigkeys.py`、`cluster_probe.py`）。

基线证据 [`../assets/results/00-baseline-lab.txt`](../assets/results/00-baseline-lab.txt)：

- 13 个 Pod（3 Sentinel 数据 + 3 Sentinel + 6 Cluster + cache-lab + 完成后的 init Job）全部 Running/Completed，分布 worker01/02/03；12 个 PVC（数据 64Mi ×3、sentinel 64Mi ×3、cluster 128Mi ×6）均为 Bound（`nfs-sc`）。
- Redis 版本均为 `7.4.12`，Python `3.12.14`。
- Sentinel 初始：`redis-sentinel-0` role master，`redis-sentinel-1/2` slave 且 `master_link_status:up`；`SENTINEL get-master-addr-by-name mymaster` 返回 `redis-sentinel-0.redis-sentinel-headless...` 6379；`num-slaves=2`、`num-other-sentinels=2`、`quorum=2`。
- Cluster 初始：`cluster_state:ok`、`cluster_slots_assigned:16384`、`cluster_slots_ok:16384`、`cluster_known_nodes:6`、`cluster_size:3`；槽位 0-5460 = `redis-cluster-0`（node `f9a5e046...`），5461-10922 = `redis-cluster-1`，10923-16383 = `redis-cluster-2`；副本为 3→2、4→0、5→1。
- Redis 参数：`maxmemory 200mb`、`noeviction`、`appendonly no`、`save ""`、`slowlog-log-slower-than 10000`、`slowlog-max-len 256`、`tcp-backlog 511`、`min-replicas-to-write 0`（明确用于暴露“只持久化拓扑不持久化数据”和异步复制的问题）。

## 3. 应用与压测工具修正

实验过程中对自写应用/压测器做了几轮修正（源码在 [`../assets/app/`](../assets/app/)，ConfigMap 与源码内容一致，已用脚本比对）：

- `loadgen.py`：改为每线程 HTTP keep-alive 复用（避免短连接开销），支持 `--key-mode same|random`，`probe` 模式把 HTTP 200 且 `source` 在 `cache/db/db_miss/null_cache` 才算成功；`parallel_requests` 只让首批 `concurrency` 线程过 barrier，避免 500 个线程同时起跑放大偏差。
- `app.py`：修复 `ConnectionPool.execute()` 获取/释放连接和异常标记；Sentinel 客户端连接加 `AUTH` 与 `CLIENT SETNAME`；HTTP handler 设置 `disable_nagle_algorithm = True`（TCP_NODELAY），消除 HTTP keep-alive 下响应分两次写造成的约 40ms delayed-ACK 抖动；`cache-lab` CPU limit 设为 `2`，避免 0.3/1 核导致测试自身调度成为瓶颈。
- `cluster_probe.py`：纯标准库 RESP 客户端，直连 seed 节点 `redis-cluster-1`，解析并跟随 `MOVED`/`ASK`，校验 `lab:key:3` 的值是否等于 `v-before-failover`，区分 `connection_refused`/`clusterdown`/`unexpected_value` 等错误类别。

## 4. 连接池实验与 NetworkChaos 故障（07:59 UTC 前后）

- 计划用 `NetworkChaos` 对 `cache-lab ↔ redis-sentinel-0` 注入 `300ms ± 50ms` 延迟（清单 [`../assets/manifests/chaos/02-network-delay-sentinel-master.yaml`](../assets/manifests/chaos/02-network-delay-sentinel-master.yaml)），使延迟超过 `wait_timeout=200ms` 触发连接池耗尽。
- 实测注入失败：CR 状态 `AllInjected: "False"`，消息 `failed to apply for pod redis-lab/redis-sentinel-0: unable to flush ip sets for pod redis-sentinel-0`；chaos-daemon 报错 `error while getting PID ... expected docker:// but got container`。核对发现节点是 `containerd://2.3.2`，而 ArgoCD 托管的 `chaos-daemon` 启动参数为 `--runtime docker --runtime-socket-path /host-run/docker.sock`。该 DaemonSet 由 `platform-chaos-mesh`（selfHeal）管理，本次没有修改平台配置。完整证据：[`../assets/results/06-networkchaos-injection-failure.txt`](../assets/results/06-networkchaos-injection-failure.txt)、[`../assets/results/chaos/02-network-delay-applied.yaml`](../assets/results/chaos/02-network-delay-applied.yaml)、[`../assets/results/chaos/05-pool-during-failed-networkchaos.json`](../assets/results/chaos/05-pool-during-failed-networkchaos.json)（无效结果，已从有效结果目录移入 `chaos/` 避免误用）。
- 替代方案：用 Redis 真实服务端阻塞 `CLIENT PAUSE 1000 ALL` / `CLIENT PAUSE 2500 ALL` 触发连接池等待超时（200ms）和 socket 超时（1.5s）。结果：
  - baseline（500 请求 / 并发 50）：500/500 成功，wall 338.5ms，avg 29.83ms，p99 143.20ms；
  - `CLIENT PAUSE 1000 ALL`（500 / 50）：365 成功、135 个 503 `No connection available.`（`pool_wait_timeouts=135`），wall 969.2ms，avg 92.65ms，p99 243.03ms；
  - recovery（500 / 50）：500/500 成功，wall 351.0ms；
  - `CLIENT PAUSE 2500 ALL`（20 / 并发 5）：15 成功、5 个 503 `Timeout reading from socket`（`pool_socket_timeouts=5`），p99 1508ms。
- 原始文件：[`05-pool-baseline.json`](../assets/results/05-pool-baseline.json)、[`05-pool-chaos-server-pause-1000.json`](../assets/results/05-pool-chaos-server-pause-1000.json)、[`05-pool-recovery.json`](../assets/results/05-pool-recovery.json)、[`05-pool-socket-timeout.json`](../assets/results/05-pool-socket-timeout.json)。
- 注意：`cache-lab` 的连接池直连的是初始 master `redis-sentinel-0` 的 FQDN，因此池实验安排在 Sentinel failover 之前完成；failover 后 `redis-sentinel-0` 成为 replica，直连它写会 READONLY。

## 5. 缓存三大病实验

测量口径与完整表格见 guide 02。记录核心数字：

- **穿透**（key 均不存在，`ttl=60`）：
  - `naive` 同 key 1000 请求 / 并发 50，两波均 `db_calls=1000`；随机 1000 key 也是 1000 次 DB；
  - `null` 同 key 串行 200 请求：wave1 `db_calls=1`、`null_hits=199`，wave2 `db_calls=0`、`null_hits=200`；
  - `null` 同 key 并发 50 / 1000 请求：wave1 `db_calls=50`、`null_hits=950`（并发回源窗口），wave2 `db_calls=0`、`null_hits=1000`；
  - `null` 随机 1000 key 并发 50：wave1 `db_calls=999`（随机序列中 1 个重复 key 命中 null），wave2 `db_calls=0`；
  - `bloom`（2,000,000 bits、8 hashes、约 250KB；构建 100,000 key 用时 7.945s / 8.317s）：同 key 两波各 `bloom_reject=1000`、`db_calls=0`；随机 20,000 key 并发 50：`bloom_reject=19996`、`db_miss=3`、`null_cache=1`、`db_calls=3`，wall 13177ms，avg 32.82ms。
- **击穿**（热 key，DB 延迟 150ms，并发 50，预热后等过期再同时请求）：
  - `naive`：`db_calls=50`，客户端 avg 170.59ms / p99 182.20ms，app avg 153.02ms；
  - `mutex`：`db_calls=1`、`lock_waits=49`、`cache_hits=49`，客户端 avg 171.42ms / p99 186.02ms（DB 压力降为 1/50，但等待延迟没降）；
  - `logical`（logical_ttl=1s，physical_ttl=600s）：`stale_served=50`、`stale_refresh_started=1`、`stale_refresh_done=1`、`db_calls=1`，客户端 avg 42.27ms，app avg 6.73ms / p99 24.73ms。
- **雪崩**（200 keys，base_ttl=3s，等待 3.6s，并发 20）：
  - `fixed`：TTL 分桶 `{3:200}`，200/200 全部回源 DB，客户端 avg 58.74ms / p99 89.23ms；
  - `jitter`（+0~3s）：分桶 `{3:31,4:74,5:62,6:33}`，169 命中缓存、31 次回源 DB，客户端 avg 34.47ms / p50 16.74ms / p95 127.90ms / p99 156.28ms。
- 原始文件：[`03-penetration-*.json`](../assets/results/)、[`04-hot-*.json`](../assets/results/)、[`04-avalanche-*.json`](../assets/results/)。

## 6. Sentinel failover 实验（08:02 UTC）

- 注入：[`../assets/manifests/chaos/01-podkill-sentinel-master.yaml`](../assets/manifests/chaos/01-podkill-sentinel-master.yaml)（`PodChaos action: pod-kill`，`gracePeriod: 0`，目标 `redis-sentinel-0`）。CR 创建时间 `2026-12-30T08:02:11Z`，`injectedCount=1`。
- 过程（[`06-sentinel-failover-timeline.txt`](../assets/results/06-sentinel-failover-timeline.txt)、[`06-sentinel-failover-after.txt`](../assets/results/06-sentinel-failover-after.txt)）：
  - `08:02:12.270`：`redis-sentinel-0` 新 Pod 启动（新 IP `10.244.3.200`）。此时 Sentinel 尚未完成切换，启动脚本问 Sentinel 得到旧 master FQDN（即自己），于是以 **master** 身份启动，形成临时脑裂窗口；
  - `08:02:16.723`：`sentinel-2` 记录 `+sdown master`；
  - `08:02:17.618`：`sentinel-0` 选出 `10.244.4.200:6379`（`redis-sentinel-1`）并发送 `SLAVEOF NO ONE`；`08:02:17.873` `sentinel-2` 记录 `+odown ... #quorum 2/2`；
  - `08:02:18.438`：`+promoted-slave`（config-epoch=1）；`08:02:18.831`：`+switch-master ... -> 10.244.4.200 6379`，其余 Sentinel 同步；
  - `08:02:23.892`：旧 `redis-sentinel-0` 的 FQDN 被标记 sdown；`08:02:44.086`：Sentinel 发送 `+convert-to-slave` 给旧节点；`08:02:44.093`：旧节点完成全量 RDB 同步（`keys loaded: 1`），成为 `redis-sentinel-1` 的 replica；
  - 切换后角色：`redis-sentinel-1` master（run_id `fa4d2790...`，两个 online slave），`redis-sentinel-0/2` slave 且 `master_link_status:up`；`sentinel-1` 的 `num-slaves=3`，但按 `runid` 去重后只有 2 个真实 replica——重启后的 `redis-sentinel-0` 同时以 IP `10.244.3.200:6379` 和 FQDN `redis-sentinel-0...:6379` 两个条目出现（同一 runid `7baa5dbd...`）。
- 探针（[`06-sentinel-failover-probe.json`](../assets/results/06-sentinel-failover-probe.json)，`loadgen.py probe --duration 45 --interval 0.2`，GET `/cache/12345`）：220 请求、198 成功、22 错误（10.0%）；首次错误在探针启动后 3.14s（HTTP 500 `connection closed by server`）；客户端 avg 5.13ms、p50 1.70ms、p95 5.49ms、p99 46.75ms、max 556.3ms。
- 解释：22 个错误只覆盖约 4.4s（3.14s → 约 7.5s），之后探针又能返回 200——因为重启的旧节点在 `08:02:44` 前仍是临时 master，app 经 Sentinel 重新发现/重试可能连到它，GET miss 触发 DB→SETEX 也会返回 200。**所以探针 GET 200 不能证明写路径已切到新 master**；`08:08:26` 补做的写路径验证（[`06-sentinel-failover-write-check.txt`](../assets/results/06-sentinel-failover-write-check.txt)）显示 app `/stats.redis_master=10.244.4.200`，`cache:4242` 同时出现在新 master 和已是 replica 的 `redis-sentinel-0` 上，首次 `/cache/4242` 返回 `source:db`、第二次 `source:cache`。
- Sentinel 切换时间：从 `08:02:11` 注入到 `08:02:18.831` `+switch-master` 约 7–8s（sdown 5s + 选举/提升约 2s）。

## 7. Cluster failover 实验（08:04–08:06 UTC）

集群节点初始/master 关系见第 2 节；实验 key `lab:key:3` 属 slot 1898（由 `redis-cluster-0` 负责，replica 为 `redis-cluster-4`）。

### 7.1 PodKill（`03-podkill-cluster-master.yaml`）

- CR 创建 `2026-12-30T08:04:48Z`，`injectedCount=1`；PodChaos 删除 `redis-cluster-0`。
- 新 Pod 进程在 `08:04:50.003` 启动（约 2s 后），新 IP `10.244.3.201`；因 PVC 保留 `nodes.conf`，它加载原 node ID `f9a5e046...`，继续持有槽位 0-5460；B 时间线在 `08:04:50.384` 已显示新 IP 为 master 0-5460，`cluster_slots_pfail/fail` 始终为 0。
- 因为 Pod 重启（~2s）快于 `cluster-node-timeout 5000ms`，replica `redis-cluster-4` 没有感知到超时，**没有被提升**，始终是 slave；同时数据节点 `appendonly no` + `save ""` 没有数据持久化，旧 master 内存里的数据随 Pod 删除丢失，重启后以原 node ID/槽位服务空数据。
- 探针（[`08-cluster-failover-probe.json`](../assets/results/08-cluster-failover-probe.json)，35s，每 0.1s）：336 请求、19 成功、317 错误（**94.35%**）；错误分类 `unexpected_value:297`（GET 返回 nil，数据丢）、`clusterdown:16`、`connection_refused:3`、`connection closed by server:1`；首次错误 1.929s；`GET lab:key:3` 一直为空，切换前写入的 `v-before-failover` 丢失。
- 证据：[`08-cluster-failover-before.txt`](../assets/results/08-cluster-failover-before.txt)、[`08-cluster-failover-timeline.txt`](../assets/results/08-cluster-failover-timeline.txt)、[`08-cluster-failover-after.txt`](../assets/results/08-cluster-failover-after.txt)、[`chaos/03-podkill-cluster-applied.yaml`](../assets/results/chaos/03-podkill-cluster-applied.yaml)。

### 7.2 PodFailure 20s（`04-podfailure-cluster-master.yaml`）

- 为验证“真正触发切换”，追加 `PodChaos action: pod-failure`，duration `20s`，让 `redis-cluster-0` 持续不可用超过 `cluster-node-timeout=5000ms`。CR 创建 `2026-12-30T08:05:51Z`，`injectedCount=1`。
- 时间线（[`08-cluster-podfailure-timeline.txt`](../assets/results/08-cluster-podfailure-timeline.txt)）：
  - `08:05:57.651`：`cluster_slots_pfail:5461`，原 master 标记 `master,fail?`；
  - `08:05:58.775`：`cluster_slots_fail:5461`，标记 `master,fail`；
  - `08:05:59.968`：`redis-cluster-4`（`10.244.4.56`）成为 master 接管 0-5460，`cluster_slots_ok` 恢复 16384；
  - `08:06:11` 左右：故障结束后 `redis-cluster-0` 重启（4 次重启计数，最后进程 `08:06:11.190` 启动），从 `nodes.conf` 读到新配置，`08:06:11.201` 转为 `redis-cluster-4` 的 replica，并从新 master 同步到 key（`keys loaded: 1`）。
- 探针（[`08-cluster-podfailure-probe.json`](../assets/results/08-cluster-podfailure-probe.json)，32s）：316 请求、238 成功、78 错误（**24.68%**）；`connection_refused:77`、`connection closed by server:1`；首错 2.026s、末错 9.820s（中断窗口约 7.8s，与 pfail/fail/提升过程吻合）；`GET lab:key:3` 最终返回 `v-before-failover`，数据保留。
- 切换后（[`08-cluster-podfailure-after.txt`](../assets/results/08-cluster-podfailure-after.txt)）：`cluster_state:ok`、`cluster_slots_ok:16384`、6 节点 3 主；`redis-cluster-0` slave of `10.244.4.56`，`redis-cluster-4` master 负责 0-5460，其余不变。
- 结论：Cluster 自动切换成立，但前提是故障持续超过 node timeout 且副本在线；快速 PodKill 会因节点快速带原 ID 回归而被“掩盖”为无切换 + 数据丢失。事件中还观察到 `cluster-require-full-coverage no` 下 `cluster_state` 在故障期间仍显示 `ok`，必须同时监控 `cluster_slots_pfail/fail/slots_ok` 和逐槽位探针。

## 8. 诊断实验（08:03–08:08 UTC）

- `seed_bigkeys.py`：3.094s 写入 20,005 keys；`MEMORY USAGE`：string 1,310,776B、hash 4,386,544B、list 2,914,224B、set 2,786,544B、zset 5,085,088B；另有 20,000 个小 key。证据 [`07-diagnostics-seed.json`](../assets/results/07-diagnostics-seed.json)。
- `INFO`：`used_memory_human` 19.56M、`used_memory_rss_human` 27.01M、`mem_fragmentation_ratio` 1.38、`maxmemory 200.00M/noeviction`、`appendonly no`、`connected_clients 8/blocked_clients 0`、`role:master connected_slaves:2`、`db0 keys=20005,expires=0`、`keyspace_hits 40069/keyspace_misses 2`；完整输出 [`07-diagnostics-info.txt`](../assets/results/07-diagnostics-info.txt)。
- `SLOWLOG`（阈值 `10000` 微秒 = 10ms，`slowlog-max-len 256`，先 `SLOWLOG RESET`）：
  - `EVAL`（500 万次循环）耗时 393.560ms（commandstats avg 391.756ms）；
  - `HGETALL lab:big:hash` 111.678ms（cmdstat avg 108.830ms）；
  - `LRANGE lab:big:list 0 -1` 98.809ms（cmdstat avg 60.950ms）；
  - `KEYS lab:small:*`（20,000 keys）cmdstat avg 9.606ms，低于 10ms **未进 SLOWLOG**；
  - `ZRANGE lab:big:zset 0 -1` cmdstat avg 9.758ms，低于阈值未进 SLOWLOG；
  - `SLOWLOG LEN=3`，`SLOWLOG GET 10` 返回上述 3 条；证据 [`07-diagnostics-slowlog.txt`](../assets/results/07-diagnostics-slowlog.txt)。
- `--bigkeys`：扫描 20,005 keys，准确报告 5 类大 key：`lab:big:string` 1,048,576 bytes、`lab:big:list` 100,000 items、`lab:big:hash` 50,000 fields、`lab:big:set` 50,000 members、`lab:big:zset` 50,000 members；宿主机侧耗时 2109ms（含 kubectl exec 开销）。证据 [`07-diagnostics-bigkeys.txt`](../assets/results/07-diagnostics-bigkeys.txt)。
- 另在 failover 后再次运行了 seed 并重采 INFO（`07-diagnostics-info.txt` 为最终版本）；`07-diagnostics-stats.json` 记录当时的 app `/stats` 快照（包含前期实验累计计数）。

## 9. 收尾、清理与既有实例复核（08:14 UTC）

- 清理前最终状态 [`09-lab-final-state.txt`](../assets/results/09-lab-final-state.txt)：13 个 Pod Running/Completed、3 个 PodChaos（`injectedCount=1`）、Sentinel master 为 `redis-sentinel-1`（10.244.4.200）、Cluster 完成切换（`redis-cluster-4` master 0-5460，`redis-cluster-0` slave）、`cluster_state:ok`。
- 既有三套 Redis 复核 [`09-existing-redis-after.txt`](../assets/results/09-existing-redis-after.txt)：`deeptutor/redis`、`compassio/compassio-redis`、`argocd/argocd-redis` 均 1/1 Running、role:master、connected_slaves:0；key 数分别为 3、3（运行中应用写入增加 1）、140（ArgoCD TTL 正常变化），部署镜像与配置未被修改。
- 执行 `scripts/cleanup.sh --yes`（[`../scripts/cleanup.sh`](../scripts/cleanup.sh)）：先删 `redis-lab` 下 PodChaos，再 `kubectl delete namespace redis-lab --wait=true --timeout=180s`；结果见 [`09-cleanup.txt`](../assets/results/09-cleanup.txt)：namespace 删除成功，三套既有 Redis 仍 Running；`kubectl get ns redis-lab` 返回 NotFound。Chaos Mesh 平台（controller-manager 3/3、chaos-daemon 3/3）未受影响。
- 未解决/保留限制：
  1. NetworkChaos 仍因平台 `chaos-daemon --runtime docker` 与 `containerd` 不匹配不可用；本次未修改 ArgoCD 托管组件，仅保留失败 CR/日志并用 `CLIENT PAUSE` 替代；
  2. Harbor 推送失败未修复（实验改用官方镜像 + ConfigMap）；
  3. 实验结束后 `redis-lab` 已清理；复现需先执行 deploy 脚本重新部署，且 `run-cluster-failover.sh`、`run-pool-experiment.sh` 需要新部署的初始拓扑（顺序见章 README）。
