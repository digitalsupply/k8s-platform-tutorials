# 02 · 缓存三大病：穿透、击穿、雪崩实测与治理

> **实测时间**：2026-12-30（UTC）  
> **实测环境**：`redis-lab` namespace；Redis `7.4.12`（`redis:7.4-alpine`）主从 + Sentinel；`cache-lab` 使用 `python:3.12-alpine` + ConfigMap，CPU limit `2`；通过 3 个 Sentinel FQDN 发现 master。  
> **实验代码**：纯标准库 RESP 客户端、HTTP keep-alive、`TCP_NODELAY`（`disable_nagle_algorithm = True`），见 [`../assets/app/app.py`](../assets/app/app.py) 与 [`../assets/app/loadgen.py`](../assets/app/loadgen.py)。  
> **原始结果**：[`../assets/results/03-*.json`](../assets/results/)、[`../assets/results/04-*.json`](../assets/results/)。

---

## 1. 实验平台与测量口径

三组实验共用同一个 `cache-lab` 服务（[`04-cache-lab.yaml`](../assets/manifests/04-cache-lab.yaml)）：

| 配置 | 值 | 说明 |
|---|---|---|
| `DB_LATENCY_MS` | `50` | 普通 key 的模拟 DB 延迟，用来把“打 DB”与“命中缓存”区分开 |
| `HOT_DB_LATENCY_MS` | `150` | 热 key 重建的模拟 DB 延迟 |
| `BLOOM_BITS` / `BLOOM_HASHES` | `2000000` / `8` | Redis bitmap Bloom filter 参数 |
| Redis 连接 | Sentinel 发现 + 有界连接池（64） | 读写都走当前 master，不读 replica |
| 压测客户端 | `ThreadPoolExecutor` + 每线程 HTTP keep-alive | 避免短连接建连成本淹没毫秒级差异 |
| 客户端 TCP | `TCP_NODELAY` | 消除 HTTP 响应分两次写导致的 ~40ms delayed-ACK 抖动 |

**口径说明**：

- 每个实验先 `POST /reset?flush=1` 清空 Redis 与统计；同一实验的多 wave 之间只 `reset?flush=0`（清统计、保留上一波写入的缓存），用来观察“第二波是否被缓存挡住”。
- 文中 `latency_ms` 是压测客户端看到的总耗时，`app_latency_ms` 是应用 `/stats` 记录的处理耗时。两者包含的排队/调度开销不同，**同一实验内横向对比**即可，不要跨环境直接比绝对值。
- 所有数字来自单次真实运行（随机 key 使用固定 seed `20261230`），原始 JSON 保留在仓库，可复跑对照。

```bash
# 在 cache-lab Pod 内执行，HTTP 监听 127.0.0.1:8080
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py penetration --strategy naive --count 1000 \
  --concurrency 50 --key-mode same --waves 2 --ttl 60
```

---

## 2. 缓存穿透（Cache Penetration）

### 2.1 原理

请求查询**数据库里不存在的 key**：

1. 缓存中没有 → 回源 DB；
2. DB 也查不到 → 每次都重复“缓存 miss → DB 查询”；
3. 若攻击者/异常客户端用大量随机不存在的 key 持续请求，DB 会被打满；
4. 同一个不存在 key 在高并发下还有**并发回源窗口**：多个线程同时 miss，在第一个回填之前都去打 DB。

常见对策：

- **缓存空值**：DB 返回 null 时也写入一个短 TTL 的占位值（本实验 `__LAB_NULL__`）；
- **Bloom filter**：在访问缓存/DB 前先判断 key“可能存在吗”，不存在直接拒绝；
- **单飞（singleflight）/分布式互斥**：同一个 key 只允许一个线程回源；
- **参数校验 + 限流**：拦截明显非法的 key 和突发流量。

### 2.2 实测结果

| 策略 | key 模式 | 请求数 / 并发 | Wave | DB 调用 | 来源分布 | Wall (ms) | 客户端 avg / p99 (ms) |
|---|---|---|---:|---:|---|---:|---|
| `naive` | 同一个不存在 key | 1000 / 50 | 1 | **1000** | `db_miss:1000` | 1142.2 | 54.11 / 102.49 |
| `naive` | 同一个不存在 key | 1000 / 50 | 2 | **1000** | `db_miss:1000` | 1137.8 | 53.81 / 88.85 |
| `naive` | 1000 个随机不存在 key | 1000 / 50 | 1 | **1000** | `db_miss:1000` | 1131.4 | 53.47 / 88.73 |
| `null` | 同一个 key | 200 / 1 | 1 | 1 | `db_miss:1, null_cache:199` | 207.0 | 1.00 / 1.18 |
| `null` | 同一个 key | 200 / 1 | 2 | **0** | `null_cache:200` | 163.9 | 0.78 / 1.45 |
| `null` | 同一个 key | 1000 / 50 | 1 | **50** | `db_miss:50, null_cache:950` | 671.9 | 31.51 / 105.25 |
| `null` | 同一个 key | 1000 / 50 | 2 | **0** | `null_cache:1000` | 642.8 | 30.30 / 89.06 |
| `null` | 1000 个随机 key | 1000 / 50 | 1 | 999 | `db_miss:999, null_cache:1` | 1129.6 | 53.43 / 92.42 |
| `null` | 1000 个随机 key | 1000 / 50 | 2 | **0** | `null_cache:1000` | 682.3 | 32.00 / 100.78 |
| `bloom` | 同一个不存在 key | 1000 / 50 | 1 | **0** | `bloom_reject:1000` | 690.8 | 32.43 / 88.95 |
| `bloom` | 同一个不存在 key | 1000 / 50 | 2 | **0** | `bloom_reject:1000` | 687.2 | 32.44 / 169.25 |
| `bloom` | 20000 个随机 key | 20000 / 50 | 1 | **3** | `bloom_reject:19996, db_miss:3, null_cache:1` | 13177.2 | 32.82 / 81.05 |

原始数据：非 Bloom 行见 [`03-penetration-naive-same.json`](../assets/results/03-penetration-naive-same.json)、[`03-penetration-naive-random.json`](../assets/results/03-penetration-naive-random.json)、[`03-penetration-null-same-conc1.json`](../assets/results/03-penetration-null-same-conc1.json)、[`03-penetration-null-same-conc50.json`](../assets/results/03-penetration-null-same-conc50.json)、[`03-penetration-null-random.json`](../assets/results/03-penetration-null-random.json)；Bloom 行见 [`03-penetration-bloom-same.json`](../assets/results/03-penetration-bloom-same.json)、[`03-penetration-bloom-random.json`](../assets/results/03-penetration-bloom-random.json)。

**Bloom filter 构建代价**（`POST /bloom/build?n=100000`，bitmap 2,000,000 bits ≈ 250 KB，8 个 hash）：

- 构建 100,000 个 key 用时 **7.945 s**（同 key 实验）～ **8.317 s**（随机 key 实验），包含约 80 万次 `SETBIT` 的 pipeline 往返；
- 随机 20,000 个不存在 key 查询：**19,996 次 Bloom 拒绝（99.98%）**，其余 4 个是 Bloom 误判放行的请求：3 次进入 DB 查询（`db_miss:3`），1 次命中已写入的空值缓存（`null_cache:1`）；
- 理论误判率估算：`p ≈ (1 - e^(-kn/m))^k = (1 - e^(-8×100000/2000000))^8 ≈ 1.4×10^-4`（0.014%），与实测 4/20000 = 0.02% 同量级。

### 2.3 关键结论

1. **什么都不做必然穿透**：`naive` 无论同 key 还是随机 key，1000 个请求就是 1000 次 DB 调用，两波也不会收敛。
2. **空值缓存对“重复同一个 key”非常有效**：串行（并发 1）时 200 个请求只打 1 次 DB，后续 199 次在 ~0.7ms 返回；第二波 0 次 DB。
3. **空值缓存挡不住并发穿透窗口**：同一个 key 并发 50 时，第一波仍有 **50 次 DB 调用**——50 个线程在第一个 `SETEX` 完成前都 miss；第二波才变成 0 次。生产上要叠加 **singleflight / 分布式锁**，或前置 Bloom（对确定不存在的 key 直接拒绝）。
4. **随机 key 穿透必须加 Bloom/参数校验/限流**：空值缓存对随机 key 的收益只在第二波（第一波 1000 个随机 key 中只有 1 个因随机碰撞命中上一请求写的 null）；Bloom 把 20000 个随机请求中的 DB 调用压到 **3 次**。
5. **Bloom 有成本**：每次请求要执行 8 个 `GETBIT`（pipeline 一次 RTT），同 key 场景客户端 avg ~32ms，比串行空值缓存（~0.8ms）慢；构建 10 万 key 约 8 秒。它适合“大量不同不存在 key”的场景，不适合用 Bloom 替代所有简单空值缓存。
6. **空值 TTL 要短**：真实业务中不存在的数据之后可能出现，负缓存 TTL 建议 30–60s（本实验 60s），并在数据创建时主动删除负缓存；同时限制负缓存 key 的数量/长度防内存滥用。

---

## 3. 缓存击穿（Hot Key Breakdown）

### 3.1 原理

某个**热点 key 过期**的瞬间，大量并发请求同时 miss，一起回源 DB。与穿透的区别：

- 穿透是“key 根本不存在”，击穿是“key 存在但刚好过期”；
- 击穿的核心是**并发重建**，不是负缓存。

三种实验策略：

| 策略 | 做法 | 代价 |
|---|---|---|
| `naive` | 过期后所有请求直接回源 | DB 压力 = 并发数 |
| `mutex` | 抢 `SET NX PX` 锁，只有锁持有者回源，其余等待缓存出现 | DB 只打 1 次，但所有请求等待重建 |
| `logical` | 物理 TTL 很长（600s），logical 过期后先返回旧值，异步单飞刷新 | 延迟最低，但允许短期不一致 |

### 3.2 实测结果

热 key 的 DB 模拟延迟 `HOT_DB_LATENCY_MS=150`；预热带入后等待逻辑/TTL 过期，再以并发 50 同时请求 `/hot`：

| 策略 | 预热返回 | 并发请求来源 | DB 调用 | Wall (ms) | 客户端 avg / p99 (ms) | 应用 avg / p99 (ms) |
|---|---|---|---:|---:|---|---|
| `naive` | `db` | `db:50` | **50** | 213.6 | 170.59 / 182.20 | 153.02 / 159.36 |
| `mutex` | `db_with_lock` | `db_with_lock:1, cache_after_lock_wait:49` | **1** | 211.9 | 171.42 / 186.02 | 150.17 / 174.10 |
| `logical` | `logical_miss_rebuild` | `logical_stale:50` | **1**（异步刷新） | 101.2 | 42.27 / 76.18 | 6.73 / 24.73 |

原始数据：[`04-hot-naive.json`](../assets/results/04-hot-naive.json)、[`04-hot-mutex.json`](../assets/results/04-hot-mutex.json)、[`04-hot-logical.json`](../assets/results/04-hot-logical.json)。

补充计数：

- `mutex`：`lock_acquired:1`、`lock_waits:49`、`cache_hits:49`；49 个等待线程轮询 20ms 后命中缓存。
- `logical`：`stale_served:50`、`stale_refresh_started:1`、`stale_refresh_done:1`、`db_calls:1`；其余 49 个请求虽然也触发了刷新线程，但抢锁失败直接返回。

### 3.3 关键结论

1. **DB 侧：mutex/logical 都把 50 次回源压到 1 次**；naive 直接把 50 并发打到 DB（如果 DB 慢，会雪崩）。
2. **延迟侧：mutex 只是把并发转成等待**：锁持有者耗时 ~150ms，其余 49 个线程也要等 ~150ms 才拿到缓存，所以 p99 仍 ~186ms，与 naive 的 p99 接近；它的价值是**保护 DB**，不是降低用户等待。
3. **logical expiration 最快**：50 个请求立即拿旧值（应用侧 avg 6.7ms），只有一个后台刷新打 DB。代价是 **stale read**：刷新完成前读到的是过期值，需要业务能接受短期不一致（如商品详情、排行榜）；对余额/库存等强一致场景不适用。
4. **实现细节的坑**：
   - mutex 锁要有 TTL（`PX 5000`）和 token 校验的 Lua 释放，防止锁持有者崩溃导致死锁、或误删别人的锁；
   - 等待线程应使用合理 sleep/退避，本实验 20ms 轮询属于简化实现；
   - logical expiration 的“每个请求 spawn 一个后台线程再抢锁”在本实验 50 并发下可接受，但生产高并发应改为有界线程池/队列或消息触发，避免线程风暴；
   - 热点 key 还可以配合本地缓存、多副本读、key 拆散/分片等方案。

---

## 4. 缓存雪崩（Cache Avalanche）

### 4.1 原理

大量 key 在**同一时间集中过期**（或 Redis 整体宕机），请求同时回源，DB 瞬时被打满。常见触发：

- 批量预热时统一 `SETEX` 相同 TTL；
- 整点定时刷新/活动开始前批量加载；
- Redis 实例挂掉导致所有缓存同时失效。

本实验用 200 个同时预热的 key 对比 **固定 TTL** 与 **TTL 加随机抖动**，在基础 TTL 刚过期时发起并发查询。

### 4.2 实测结果

参数：`count=200`、`base_ttl=3s`、`jitter=3s`、等待 `3.6s` 后以并发 20 请求全部 key；预加载返回的 `ttl_buckets` 记录整数取整后的 TTL 分布。

| 策略 | 预加载 TTL 分布 | 查询来源 | DB 调用 | Wall (ms) | 客户端 avg / p50 / p95 / p99 (ms) |
|---|---|---|---:|---:|---|
| `fixed` | `{3: 200}` | `db:200` | **200** | 286.7 | 58.74 / 54.22 / 79.12 / 89.23 |
| `jitter` | `{3: 31, 4: 74, 5: 62, 6: 33}` | `cache:169, db:31` | **31** | 219.7 | 34.47 / 16.74 / 127.90 / 156.28 |

原始数据：[`04-avalanche-fixed.json`](../assets/results/04-avalanche-fixed.json)、[`04-avalanche-jitter.json`](../assets/results/04-avalanche-jitter.json)。

应用侧延迟（`/stats`）：

- `fixed`：avg 53.13ms，p99 62.30ms，max 68.03ms；
- `jitter`：avg 13.84ms，p50 5.83ms，p95 62.27ms，p99 67.56ms，max 68.11ms。

### 4.3 关键结论

1. **固定 TTL 200 个 key 同时过期**：200 个请求全部 miss、全部回源，DB 调用 200/200，客户端 avg 58.7ms、p99 89.2ms。
2. **TTL 加抖动后同一时刻只有 31 个 key 过期**：169 个命中缓存，DB 调用从 200 降到 **31（减少 84.5%）**；整体 avg 降到 34.5ms。
3. **抖动只平滑、不消灭雪崩**：其余 169 个 key 会在后续 3 秒内陆续过期，DB 压力被摊开而不是消失；若业务无法接受“所有 key 每 3–6 秒轮转一遍”，还需要配合多级缓存、批量回源合并、预热、限流和降级。
4. **p95/p99 的混合分布现象**：jitter 组 p50 只有 16.7ms（缓存命中），p95 却到 127.9ms（31 个慢请求叠加客户端并发/调度），所以评估时要同时看命中率与慢请求分位，不能只看 avg。
5. **生产中还要防“Redis 整体故障导致的雪崩”**：TTL 抖动只解决集中过期；还需要 Sentinel/Cluster 高可用（见 guide 01）、本地缓存/降级兜底、DB 连接池与限流、启动预热（避免重启后冷缓存瞬间穿透）。

---

## 5. 三大病治理速查

| 问题 | 本质 | 本实验证据 | 首选治理 | 注意点 |
|---|---|---|---|---|
| 缓存穿透 | 查询不存在数据，缓存不命中且 DB 也没有 | naive 1000 请求 = 1000 DB；Bloom 让 20000 随机请求只剩 3 次 DB | 参数校验 + 短 TTL 空值缓存 + Bloom + singleflight | 并发 50 时空值缓存仍有 50 次回源；负缓存 TTL 要短、要防 key 膨胀 |
| 缓存击穿 | 热 key 过期瞬间并发回源 | naive 50 DB / mutex & logical 1 DB | 互斥重建 / 逻辑过期异步刷新 / 本地缓存 | mutex 牺牲延迟；logical 允许 stale；锁要防死锁、异步要有界 |
| 缓存雪崩 | 大量 key 同时过期或缓存整体失效 | fixed 200 DB / jitter 31 DB | TTL 抖动 + 预热 + 多级缓存 + 限流降级 + 高可用 | 抖动只是摊平；还要防 Redis 故障、重启冷启动 |

**观测建议**：

- 业务侧：记录 `cache_hit/miss`、回源 QPS、回源耗时、负缓存命中、锁等待/超时、stale 比例；
- Redis 侧：`INFO stats` 的 `keyspace_hits/keyspace_misses`、`INFO keyspace` 的 `expires`、`INFO clients`、`SLOWLOG`；
- 对热点 key 的判定：`redis-cli --hotkeys`（需 `maxmemory-policy allkeys-lfu`）或业务埋点，不要用 `KEYS`；
- 告警：回源 QPS 突增、DB 连接池等待、缓存命中率骤降、大量 key 同时过期（可通过 TTL 分布巡检）。

---

## 6. 复现命令

```bash
# 1) 穿透：naive 同 key 两波
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py penetration --strategy naive --count 1000 \
  --concurrency 50 --key-mode same --waves 2 --ttl 60

# 2) 穿透：空值缓存，串行 vs 并发 50
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py penetration --strategy null --count 200 \
  --concurrency 1 --key-mode same --waves 2 --ttl 60
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py penetration --strategy null --count 1000 \
  --concurrency 50 --key-mode same --waves 2 --ttl 60

# 3) 穿透：Bloom 随机 20000 key（构建 10 万 key 的 bitmap）
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py penetration --strategy bloom --count 20000 \
  --concurrency 50 --key-mode random --waves 1 --ttl 60

# 4) 击穿：三种策略（与原始结果参数一致）
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py hot --strategy naive --concurrency 50 --ttl 1 --logical-ttl 2
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py hot --strategy mutex --concurrency 50 --ttl 1 --logical-ttl 2
kubectl exec -n redis-lab deploy/cache-lab -- \
  python /app/loadgen.py hot --strategy logical --concurrency 50 --ttl 2 --logical-ttl 1

# 5) 雪崩：固定 TTL vs 抖动 TTL
for p in fixed jitter; do
  kubectl exec -n redis-lab deploy/cache-lab -- \
    python /app/loadgen.py avalanche --policy "$p" --count 200 \
    --base-ttl 3 --jitter 3 --concurrency 20
done
```

脚本化复现参见 [`../scripts/run-cache-experiments.sh`](../scripts/run-cache-experiments.sh)。

---

## 7. 资产索引

| 类型 | 路径 |
|---|---|
| 实验代码 | [`../assets/app/app.py`](../assets/app/app.py)、[`../assets/app/loadgen.py`](../assets/app/loadgen.py) |
| 部署清单 | [`../assets/manifests/03-cache-lab-configmap.yaml`](../assets/manifests/03-cache-lab-configmap.yaml)、[`../assets/manifests/04-cache-lab.yaml`](../assets/manifests/04-cache-lab.yaml) |
| 原始结果 | [`../assets/results/03-penetration-*.json`](../assets/results/)、[`../assets/results/04-hot-*.json`](../assets/results/)、[`../assets/results/04-avalanche-*.json`](../assets/results/) |
| 背景/高可用 | [`01-redis-ha-sentinel-vs-cluster.md`](01-redis-ha-sentinel-vs-cluster.md) |
| 连接池与诊断 | [`03-pool-exhaustion-and-redis-diagnostics.md`](03-pool-exhaustion-and-redis-diagnostics.md) |
