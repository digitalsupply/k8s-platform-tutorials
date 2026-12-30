# 03 · 连接池打满与 Redis 诊断：INFO / SLOWLOG / --bigkeys

> **实测时间**：2026-12-30（UTC）  
> **实测环境**：`redis-lab` namespace；Redis `7.4.12`；`cache-lab`（`python:3.12-alpine`，CPU limit `2`）通过有界连接池直连初始 master `redis-sentinel-0`。  
> **原始结果**：[`../assets/results/05-pool-*.json`](../assets/results/)、[`../assets/results/07-diagnostics-*`](../assets/results/)、Chaos Mesh 证据 [`../assets/results/06-networkchaos-injection-failure.txt`](../assets/results/06-networkchaos-injection-failure.txt) 与 [`../assets/results/chaos/`](../assets/results/chaos/)。

---

## 1. 连接池实验

### 1.1 实验设计

`cache-lab` 里有两套客户端：

1. `SentinelClient`：通过 3 个 Sentinel 发现 master，给 `/cache`、`/hot`、`/avalanche` 使用；
2. `direct_pool`：模拟业务里常见的“指向固定 Redis 地址的有界连接池”，给 `/pool/ping` 使用。

`direct_pool` 参数（见 [`../assets/manifests/04-cache-lab.yaml`](../assets/manifests/04-cache-lab.yaml) 与 [`../assets/app/app.py`](../assets/app/app.py)）：

| 参数 | 值 | 含义 |
|---|---|---|
| `max_connections` | `5` | 池内最多 5 个连接 |
| `wait_timeout_s` | `0.2` | 拿不到连接时最多等 200ms，超时抛 `PoolTimeoutError` |
| `socket_timeout_s` | `1.5` | 命令发出后等响应最多 1.5s，超时抛 `RedisTimeoutError` |
| `direct_host` | `redis-sentinel-0.redis-sentinel-headless.redis-lab.svc.cluster.local` | 初始 master 的 FQDN（连接池实验在 Sentinel failover 实验**之前**执行） |

> 注意：`direct_pool` 不做 Sentinel 发现，sentinel failover 后仍指向旧节点（已变成 replica，写会 READONLY）；所以池实验顺序安排在 Sentinel failover 之前完成，生产客户端应使用 Sentinel/Cluster 拓扑感知方案。

### 1.2 故障注入方式：NetworkChaos 未生效，改用真实服务端阻塞

**原本计划**：用 Chaos Mesh `NetworkChaos` 对 `cache-lab ↔ redis-sentinel-0` 注入 300ms ± 50ms 延迟（[`../assets/manifests/chaos/02-network-delay-sentinel-master.yaml`](../assets/manifests/chaos/02-network-delay-sentinel-master.yaml)），延迟大于 `wait_timeout 200ms`，理论上会耗尽 5 个连接。

**实际结果（失败记录）**：

- CR 创建后 `status.conditions` 中 `AllInjected: "False"`，事件为：
  `failed to apply for pod redis-lab/redis-sentinel-0: unable to flush ip sets for pod redis-sentinel-0`；
- `chaos-daemon` 日志：
  `error while getting PID ... expected docker:// but got container`；
- 根因：节点实际运行时是 **containerd 2.3.2**（`kubectl get nodes` 的 `containerRuntimeVersion` 全为 `containerd://2.3.2`），但 ArgoCD 托管的 `chaos-daemon` DaemonSet 启动命令是：
  `--runtime docker --runtime-socket-path /host-run/docker.sock`，它按 Docker 格式解析容器 ID，遇到 containerd ID 直接报错，导致 ipset/iptables 规则刷新失败；
- 该 DaemonSet 由 ArgoCD（`platform-chaos-mesh`，selfHeal）管理，属于平台组件，本次实验**没有直接改 DaemonSet**；完整证据见 [`06-networkchaos-injection-failure.txt`](../assets/results/06-networkchaos-injection-failure.txt)、[`chaos/02-network-delay-applied.yaml`](../assets/results/chaos/02-network-delay-applied.yaml)；当时跑出的无效池结果保存在 [`chaos/05-pool-during-failed-networkchaos.json`](../assets/results/chaos/05-pool-during-failed-networkchaos.json)，不能当成故障注入数据使用。

**替代方案**：用 Redis 自己的服务端阻塞命令模拟“Redis 处理不过来/卡住”的真实场景：

```bash
# 让 Redis 阻塞 1000ms，所有命令（ALL）暂停处理
kubectl exec -n redis-lab redis-sentinel-0 -- \
  env REDISCLI_AUTH=RedisLabPass2026 redis-cli CLIENT PAUSE 1000 ALL
```

`CLIENT PAUSE` 是 Redis 真实特性（在故障演练中也常用于模拟服务端卡顿）；它让 5 个已取出连接都卡在 `GET` 上，其余请求只能在池外等待并触发 `wait_timeout`。为了单独验证 `socket_timeout`，再用 `CLIENT PAUSE 2500 ALL`（大于 1.5s socket timeout）配合恰好 5 并发。

### 1.3 实测结果

| 阶段 | 请求 / 并发 | HTTP 结果 | 错误信息 | 客户端 avg / p50 / p99 (ms) | Wall (ms) | 池终态 |
|---|---|---|---:|---|---:|---|
| baseline（无故障） | 500 / 50 | `200: 500` | `{}` | 29.83 / 23.45 / 143.20 | 338.5 | created 5，in_use 0，available 5 |
| `CLIENT PAUSE 1000 ALL` | 500 / 50 | `200: 365, 503: 135` | `No connection available.: 135` | 92.65 / 42.98 / 243.03 | 969.2 | `pool_wait_timeouts=135` |
| recovery（阻塞结束后） | 500 / 50 | `200: 500` | `{}` | 30.60 / 22.14 / 152.87 | 351.0 | created 5，available 5 |
| `CLIENT PAUSE 2500 ALL` | 20 / 5 | `200: 15, 503: 5` | `Timeout reading from socket: 5` | 560.17 / 365.74 / 1508.05 | 2244.5 | `pool_socket_timeouts=5` |

原始数据：[`05-pool-baseline.json`](../assets/results/05-pool-baseline.json)、[`05-pool-chaos-server-pause-1000.json`](../assets/results/05-pool-chaos-server-pause-1000.json)、[`05-pool-recovery.json`](../assets/results/05-pool-recovery.json)、[`05-pool-socket-timeout.json`](../assets/results/05-pool-socket-timeout.json)。

关键细节：

- baseline 500 请求全部成功，但 50 并发超过池大小 5，靠 `wait_timeout=200ms` 排队轮转；p99 达到 143ms，说明即使没有故障，连接池太小 + 高并发也会带来排队长尾。
- `CLIENT PAUSE 1000 ALL` 期间：5 个连接拿住 `GET` 等待 Redis 恢复，其余线程在 `acquire()` 等 200ms 后失败，共 **135 次 `PoolTimeoutError`（HTTP 503，`No connection available.`）**；`pool_wait_timeouts=135`。1000ms 阻塞结束后剩余 365 个请求成功。
- 恢复后立即重跑 500/50 又全部成功，池连接仍然可用（`available=5`），说明 wait timeout 场景只是“没拿到连接”，不会破坏既有连接。
- `CLIENT PAUSE 2500 ALL`（20 请求 / 并发 5）时：5 个连接都已建立并卡在 `GET` 上，1.5s 后触发 **`Timeout reading from socket`（5 次）**；随后池重建连接，阻塞在 2.5s 结束后其余 15 个成功。客户端 p99 1508ms 正好对应 1.5s socket timeout。

### 1.4 两类超时的区别与调优

| 现象 | 触发位置 | 本实验数据 | 处理方向 |
|---|---|---|---|
| `No connection available.` / `PoolTimeoutError` | 池里没有空闲连接，**还没拿到连接**就等待超时 | 200ms wait timeout，135/500 失败 | 池太小/等待太短/Redis 卡住；按并发×RT+余量调大池，或快速失败保护上游 |
| `Timeout reading from socket` / `RedisTimeoutError` | 已拿到连接，命令发出后等 Redis 响应超时 | 1.5s socket timeout，5/20 失败 | 慢命令/服务端阻塞/网络故障；定位慢源，设置合理 socket timeout 并断连重试 |

**生产建议**：

- 池大小估算参考 Little's Law：`并发连接数 ≈ QPS × 平均占用时间`，再留 20%–50% 余量；不要盲目设大，否则打爆 Redis `maxclients`/内存；
- `wait_timeout` 应小于上游 SLA，常见 50–200ms；超时快速失败，避免请求堆积雪崩；
- `socket_timeout` 要大于正常最慢命令，但明显小于上游超时；不要在业务高峰设置过短导致误杀；
- 监控：应用侧记录 pool active/idle/waiters/wait timeout/socket timeout；Redis 侧看 `INFO clients`（`connected_clients`、`blocked_clients`、`rejected_connections`）和 `CLIENT LIST`；
- 不同业务/命令使用独立连接池，避免慢查询占满核心缓存连接池；
- 重试要有上限和退避，避免池打满时重试风暴。

---

## 2. Redis 诊断三件套：INFO / SLOWLOG / `--bigkeys`

### 2.1 构造测试数据

使用 [`../assets/app/seed_bigkeys.py`](../assets/app/seed_bigkeys.py) 通过 Sentinel 发现当前 master，执行 `FLUSHDB` 并生成 5 类典型大 key + 20,000 个小 key：

```bash
kubectl exec -n redis-lab deploy/cache-lab -- python /app/seed_bigkeys.py
```

实测输出（[`07-diagnostics-seed.json`](../assets/results/07-diagnostics-seed.json)）：

- 写入 **20,005 keys**，耗时 **3.094 s**；
- 大 key：

| key | 内容 | `MEMORY USAGE` 字节 | 约 |
|---|---|---:|---:|
| `lab:big:string` | 1 MiB string | 1,310,776 | 1.25 MiB |
| `lab:big:hash` | 50,000 fields | 4,386,544 | 4.18 MiB |
| `lab:big:list` | 100,000 elements | 2,914,224 | 2.78 MiB |
| `lab:big:set` | 50,000 members | 2,786,544 | 2.66 MiB |
| `lab:big:zset` | 50,000 members | 5,085,088 | 4.85 MiB |

- 小 key：`lab:small:0..19999`（20,000 个）。

随后再次运行 seed（数据一致，用于让 INFO 快照稳定），`DBSIZE=20005`，`used_memory_human` 约 **19.56M**、`used_memory_rss_human` 27.01M，`maxmemory 200MB` + `noeviction`（[`07-diagnostics-info.txt`](../assets/results/07-diagnostics-info.txt)）。

### 2.2 INFO：先看全局健康

采集命令（本次采集时 Sentinel master 已切换到 `redis-sentinel-1`；复现脚本 [`run-diagnostics.sh`](../scripts/run-diagnostics.sh) 会自动发现当前 master）：

```bash
kubectl exec -n redis-lab redis-sentinel-1 -- sh -c '
  export REDISCLI_AUTH=$REDIS_PASSWORD
  redis-cli INFO server  | tr -d "\r" | grep -E "^(redis_version|redis_mode|os|process_id|tcp_port|uptime_in_seconds|config_file):"
  redis-cli INFO memory  | tr -d "\r" | grep -E "^(used_memory_human|used_memory_peak_human|used_memory_rss_human|mem_fragmentation_ratio|maxmemory_human|maxmemory_policy):"
  redis-cli INFO clients | tr -d "\r" | grep -E "^(connected_clients|blocked_clients|rejected_connections):"
  redis-cli INFO persistence | tr -d "\r" | grep -E "^(loading|rdb_last_bgsave_status|aof_enabled|aof_last_bgrewrite_status|aof_last_write_status):"
  redis-cli INFO replication | tr -d "\r" | grep -E "^(role|connected_slaves|master_host|master_link_status|master_repl_offset):"
  redis-cli INFO keyspace | tr -d "\r" | grep -E "^db"
  redis-cli INFO stats | tr -d "\r" | grep -E "^(total_commands_processed|instantaneous_ops_per_sec|keyspace_hits|keyspace_misses|expired_keys|evicted_keys):"
'
```

本次采集到的主要字段（完整见 [`07-diagnostics-info.txt`](../assets/results/07-diagnostics-info.txt)）：

| 段落 | 字段 | 实测值 | 解读 |
|---|---|---|---|
| server | `redis_version` / `redis_mode` | `7.4.12` / `standalone` | 主从+Sentinel 仍是 standalone 模式（不是 Cluster） |
| memory | `used_memory_human` / `used_memory_rss_human` | `19.56M` / `27.01M` | 数据 + 内部开销；rss 含分配器与进程开销 |
| memory | `mem_fragmentation_ratio` | `1.38` | 健康范围内（>1.5 需关注碎片；小内存实例波动大，不能只看单点） |
| memory | `maxmemory_human` / `maxmemory_policy` | `200.00M` / `noeviction` | 达上限后写入会报 OOM，不会驱逐，缓存场景通常应评估 `allkeys-lru`/`allkeys-lfu` 或容量告警 |
| clients | `connected_clients` / `blocked_clients` | `8` / `0` | 当前连接数正常，无阻塞客户端 |
| persistence | `loading` / `rdb_last_bgsave_status` | `0` / `ok` | 无正在加载；RDB 最近成功 |
| persistence | `aof_enabled` | `0` | **本 lab 数据节点未开 AOF**（仅在实验里 `save ""`），所以 PodKill 会丢数据（见 guide 01） |
| replication | `role` / `connected_slaves` | `master` / `2` | failover 后 `redis-sentinel-1` 为 master，两个 replica 在线 |
| keyspace | `db0` | `keys=20005,expires=0` | 大 key 种子数据无 TTL；业务缓存一般应设置 TTL |
| stats | `keyspace_hits` / `keyspace_misses` | `40069` / `2` | 之前的缓存实验命中占优；诊断时看 hit ratio 变化 |
| stats | `expired_keys` / `evicted_keys` | `32` / `0` | 无驱逐（`noeviction`），过期 key 正常清理 |
| stats | `total_commands_processed` / `instantaneous_ops_per_sec` | `5,871,598` / `65,122` | 大 key 写入期间 ops 瞬时高 |

**INFO 排查顺序**：`clients`（连不上/被打满？）→ `memory`（是否到 maxmemory、碎片、淘汰？）→ `stats`（命中率、evicted、rejected）→ `persistence`（fork/AOF/RDB 是否异常）→ `replication`（角色、复制延迟/断链）→ `keyspace`（key 数、TTL 分布）。

### 2.3 SLOWLOG：10ms 阈值下哪些命令被抓到

先把慢查询阈值临时设为 10ms（10000 微秒），清空日志，再各执行一次：

```bash
redis-cli CONFIG GET slowlog-log-slower-than slowlog-max-len
# slowlog-log-slower-than = 10000 (10ms), slowlog-max-len = 256
redis-cli SLOWLOG RESET

# 1) 500 万次循环 Lua（纯 CPU，阻塞单线程）
redis-cli EVAL "local s=0 for i=1,5000000 do s=s+i end return s" 0
# 2) 遍历 20,000 个小 key
redis-cli KEYS "lab:small:*"
# 3) 一次取回 50,000 字段的大 hash
redis-cli HGETALL lab:big:hash
# 4) 一次取回 100,000 元素的大 list
redis-cli LRANGE lab:big:list 0 -1
# 5) 一次取回 50,000 成员的大 zset
redis-cli ZRANGE lab:big:zset 0 -1

redis-cli SLOWLOG LEN
redis-cli SLOWLOG GET 10
redis-cli INFO commandstats | grep -E 'cmdstat_(eval|keys|hgetall|lrange|zrange)'
```

实测数据（[`07-diagnostics-slowlog.txt`](../assets/results/07-diagnostics-slowlog.txt)）：

| 命令 | 参数/数据规模 | SLOWLOG 记录（单次） | `INFO commandstats` 平均 | 是否进入 SLOWLOG（阈值 10ms） |
|---|---|---:|---:|---|
| `EVAL` | Lua 5,000,000 次循环 | **393.560 ms** | 391.756 ms | 是 |
| `HGETALL` | `lab:big:hash`（50,000 fields） | **111.678 ms** | 108.830 ms | 是 |
| `LRANGE` | `lab:big:list 0 -1`（100,000 elements） | **98.809 ms** | 60.950 ms | 是（commandstats 含此前一次 23ms 左右的历史调用，平均被拉低） |
| `KEYS` | `lab:small:*`（20,000 keys） | — | **9.606 ms** | **否（略低于 10ms 阈值）** |
| `ZRANGE` | `lab:big:zset 0 -1`（50,000 members） | — | **9.758 ms** | **否（略低于 10ms 阈值）** |

`SLOWLOG LEN` = **3**，`SLOWLOG GET 10` 返回 `EVAL`、`HGETALL`、`LRANGE` 三条（含时间戳、耗时微秒、参数、客户端地址），与表一致。

**SLOWLOG 使用要点**：

- 阈值可动态 `CONFIG SET slowlog-log-slower-than 10000`（仅影响新命令）；默认 10ms 是常见起点，压测/排障可临时下调（如 1ms）观察；
- SLOWLOG 只记录**执行超过阈值**的命令，且会受参数和阈值影响：`KEYS`、`ZRANGE` 这次刚好低于 10ms，**不能因为 SLOWLOG 里没有就认为没问题**；
- 生产禁用 `KEYS`（用 `SCAN` 分页）、禁止对大集合做全量 `HGETALL/LRANGE/ZRANGE`（用 `HSCAN/SSCAN/ZSCAN` 或分页/只取必要字段）；
- Lua 脚本必须限制循环/数据量；Redis 单线程执行 Lua 期间会阻塞所有其他请求（本实验 EVAL 阻塞近 400ms）；
- 配合 `SLOWLOG GET`、`LATENCY LATEST/HISTORY`、`INFO commandstats` 和客户端埋点交叉定位，别只依赖一个指标。

### 2.4 `--bigkeys`：全量扫描找出五类大 key

```bash
kubectl exec -n redis-lab redis-sentinel-1 -- sh -c \
  'REDISCLI_AUTH=$REDIS_PASSWORD redis-cli --bigkeys'
```

实测输出（[`07-diagnostics-bigkeys.txt`](../assets/results/07-diagnostics-bigkeys.txt)）：

```text
Sampled 20005 keys in the keyspace!
Total key length in bytes is 288951 (avg len 14.44)

Biggest   list found "lab:big:list" has 100000 items
Biggest   hash found "lab:big:hash" has 50000 fields
Biggest string found "lab:big:string" has 1048576 bytes
Biggest    set found "lab:big:set" has 50000 members
Biggest   zset found "lab:big:zset" has 50000 members
```

- 扫描 **20,005 keys**，准确找出 5 种类型各自最大的 key；宿主机测量耗时约 **2,109 ms**（包含 `kubectl exec` 开销，实际扫描在 Redis 内执行）；
- `--bigkeys` 用 `SCAN` 遍历，不是一次 `KEYS *`，但全库扫描仍会消耗 CPU/内存带宽，**生产建议加 `-i 0.1` 限制速率，低峰执行**；
- 对 string 报告字节数，对 hash/list/set/zset 报告元素个数——**元素多不等于内存一定最大**（例如 50k field 的 hash 4.39MB 比 100k 元素的 list 2.91MB 更大），要结合 `MEMORY USAGE key` 和字节数判断；
- Big key 的危害：网络包大、序列化/反序列化慢、单线程阻塞（HGETALL/LRANGE/ZRANGE 全量）、集群槽位倾斜、删除时阻塞（用 `UNLINK` 替代 `DEL`）；
- 进阶：`redis-cli --hotkeys`（需要 LFU 淘汰策略）、`MEMORY USAGE`、`MEMORY DOCTOR`、`MEMORY STATS`、`DEBUG SLEEP` 等工具按场景配合；Cluster 模式需要对每个 master 分片执行或使用支持 cluster 的扫描方式。

---

## 3. 排障实战顺序（速查）

```text
现象：请求慢 / 超时 / 报错
  ├─ 1. 看应用：pool 等待超时(No connection available.) 还是 socket 超时(Timeout reading from socket)？错误率、p99、重试次数
  ├─ 2. 看 INFO：
  │     clients(connected/blocked/rejected) → memory(used/maxmemory/evicted/碎片)
  │     → stats(命中率/evicted/keyspace) → persistence(loading/rdb/aof)
  │     → replication(role/链路) → keyspace
  ├─ 3. 看慢命令：SLOWLOG GET 10；INFO commandstats；LATENCY LATEST
  ├─ 4. 看数据：--bigkeys / MEMORY USAGE / --hotkeys；检查大 key、热 key、过期时间分布
  ├─ 5. 看连接：INFO clients、CLIENT LIST TYPE normal；是否有长连接泄漏/大量空闲/阻塞
  └─ 6. 看基础设施：CPU throttling、网络延迟、磁盘 fork、节点故障、Chaos 注入状态
```

**常见误判**：

- 只看到 `connected_clients` 不高就以为连接池没问题——应用侧等待/超时和连接池上限才是第一现场；
- SLOWLOG 没记录就以为没有慢查询——阈值之上的才记录，`KEYS` 这类“刚好 10ms 以内”的命令仍可能在高 QPS 下压垮实例；
- `--bigkeys` 只看元素个数——集合元素数与内存占用不成正比；
- 把 `maxmemory` 设成上限但用 `noeviction`——缓存实例写满后直接拒绝写入，需要结合淘汰策略和容量告警；
- 用 `DEL` 删大 key——会阻塞主线程，生产用 `UNLINK`（异步释放）；
- 在 Redis 卡住时只调大应用超时/重试——会放大积压，先定位慢命令/阻塞源并做限流降级。

---

## 4. 资产索引

| 类型 | 路径 |
|---|---|
| 池实验代码 | [`../assets/app/app.py`](../assets/app/app.py)（`ConnectionPool`、`/pool/ping`）、[`../assets/app/loadgen.py`](../assets/app/loadgen.py)（`pool` 模式） |
| 部署清单 | [`../assets/manifests/04-cache-lab.yaml`](../assets/manifests/04-cache-lab.yaml)、[`../assets/manifests/chaos/02-network-delay-sentinel-master.yaml`](../assets/manifests/chaos/02-network-delay-sentinel-master.yaml) |
| 连接池原始结果 | [`05-pool-baseline.json`](../assets/results/05-pool-baseline.json)、[`05-pool-chaos-server-pause-1000.json`](../assets/results/05-pool-chaos-server-pause-1000.json)、[`05-pool-recovery.json`](../assets/results/05-pool-recovery.json)、[`05-pool-socket-timeout.json`](../assets/results/05-pool-socket-timeout.json) |
| NetworkChaos 失败证据 | [`06-networkchaos-injection-failure.txt`](../assets/results/06-networkchaos-injection-failure.txt)、[`chaos/02-network-delay-applied.yaml`](../assets/results/chaos/02-network-delay-applied.yaml)、[`chaos/05-pool-during-failed-networkchaos.json`](../assets/results/chaos/05-pool-during-failed-networkchaos.json) |
| 诊断原始结果 | [`07-diagnostics-seed.json`](../assets/results/07-diagnostics-seed.json)、[`07-diagnostics-info.txt`](../assets/results/07-diagnostics-info.txt)、[`07-diagnostics-slowlog.txt`](../assets/results/07-diagnostics-slowlog.txt)、[`07-diagnostics-bigkeys.txt`](../assets/results/07-diagnostics-bigkeys.txt)、[`07-diagnostics-stats.json`](../assets/results/07-diagnostics-stats.json)（含此前实验遗留计数，仅作快照，不用于诊断结论） |
| 复现脚本 | [`../scripts/run-pool-experiment.sh`](../scripts/run-pool-experiment.sh)、[`../scripts/run-cache-experiments.sh`](../scripts/run-cache-experiments.sh)、[`../scripts/run-diagnostics.sh`](../scripts/run-diagnostics.sh) |
| 相关 guide | [`01-redis-ha-sentinel-vs-cluster.md`](01-redis-ha-sentinel-vs-cluster.md)、[`02-cache-penetration-breakdown-avalanche.md`](02-cache-penetration-breakdown-avalanche.md) |
