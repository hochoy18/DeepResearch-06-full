# ADR-014: LangGraph Checkpoint 存储迁移至 PostgreSQL

## 状态
Accepted（已通过 OpenSpec change `migrate-checkpointer-to-postgres` 实现；端到端验证结果与归档见该 change tasks 6.1）

## 背景
LangGraph checkpoint 此前存于 Redis（`AsyncRedisSaver`，TTL 7 天、读时刷新），而业务数据（tenants/users/conversations/messages）已持久化在 PostgreSQL（ADR-013）。问题有三：

1. **职责混杂**：Redis 同时承担易失职责（Streams 队列、SSE 事件流、session、搜索缓存，ADR-004/008）与持久职责（checkpoint），语义相反的两类数据共用一套存储与运维策略。
2. **7 天易失**：超过 TTL 的会话无法恢复续接；ADR-013 虽以 DB 为历史事实源，但"paused 会话确认计划""追问续接"依赖 checkpoint 存活，7 天是硬上限。
3. **不可 SQL 审计**：checkpoint 是研究过程状态（计划、中间消息、子图状态）的唯一载体，存 Redis 无法用 SQL 直接查询分析。

## 决策
checkpoint 存储迁移至 PostgreSQL 独立数据库，Redis 回归纯易失职责。九项定案（对应 OpenSpec design.md D1–D9）：

1. **官方 `AsyncPostgresSaver`**（`langgraph-checkpoint-postgres`，psycopg3 `AsyncConnectionPool`），不自研 saver。
2. **独立数据库**（`deepresearch_cp_v1`），与业务库同实例不同库；专用环境变量 `DATABASE_CHECK_POINT_URL`，废弃 `.env.example` 中从未接线的 `POSTGRES_URI` 占位符。
3. **连接串宽容归一化**：自动剥离 `+asyncpg` 等 SQLAlchemy 方言前缀；百分号编码密码（`%23`→`#`）由 libpq URI 解析解码。变量缺失即硬失败（无默认值）。
4. **硬替换**：删除 `AsyncRedisSaver` 代码路径与 `langgraph-checkpoint-redis` 依赖，无后端切换开关；`redis` 包从传递依赖改为显式声明（队列/session/缓存仍用）。
5. **lifespan eager 初始化**：`init_checkpointer()`（建池 → `setup()` 幂等建表）在应用启动期执行，失败则服务不启动（fail fast）；关闭时 `close_checkpointer()` 释放连接池。
6. **池参数**：`max_size=20`、`autocommit=True`、`prepare_threshold=0`（官方推荐值，无 pgbouncer 亦安全）。单进程连接数上限 ≈ 业务池 30 + checkpoint 池 20 = 50，低于 PG 默认 `max_connections=100`；多实例部署时需重新核算。
7. **init_db 幂等建库建表**：`python -m agent.db.init_db` 连 `postgres` 管理库查 `pg_database` 后 `CREATE DATABASE`；账号无 CREATEDB 权限时报明确错误并给出手工 `createdb` 命令（README 记录双路径）。
8. **不迁移存量数据**：切换后 Redis 内旧 checkpoint 不迁移，旧会话失效（开发阶段数据，TTL 内本会自然过期）；回滚窗口内旧数据仍在 Redis。
9. **无 TTL、暂不清理**：checkpoint 长期保留，容量清理（按 thread 最后写入时间用 `adelete_thread` 批量删除）作为后续独立工作跟踪（GitHub issue）。

## 理由

### 放弃的方案：
- **基于 SQLAlchemy/asyncpg 自研 saver**：需自行实现序列化、pending writes、list/get 全部语义并随 langgraph 升级维护；"统一驱动"收益不抵成本。双驱动并存（asyncpg 管业务、psycopg3 管 checkpoint）是可接受代价。
- **checkpoint 与业务同库**：官方 `setup()` 的 DDL 演进与业务表迁移耦合；容量增长互相影响；审计边界不清。
- **env 开关双后端（redis|postgres）**：双路径意味着双份测试与维护；回滚靠版本回退即可（Redis 旧数据 TTL 内仍在）。
- **懒初始化（首个研究任务时建 saver）**："服务起来了但一提交研究就 500"是最差故障形态；eager 让部署期暴露配置错误，健康检查天然覆盖存储可用性。
- **跨库审计视图（postgres_fdw）**：独立数据库排除了简单 join；官方表结构 + 本 ADR 的 SQL 示例已满足当前审计需求，不为假想需求上 FDW。
- **TTL 等价清理（复刻 7 天语义）**：与"迁移动机是摆脱易失性"矛盾；先上线观察数据量，清理独立演进。

### 与既有 ADR 的关系：
- **ADR-004/008（Partially Supersedes）**：checkpoint 存储移出 Redis；Redis Streams 队列、SSE 事件流回放、session、搜索缓存设计**不变**。Plan 暂停/继续机制（死端节点 + 同 task_id 重新入队续接 checkpoint）行为不变，仅底层存储变更，且不再受 7 天 TTL 限制。
- **ADR-013（关系更新，非替代）**：`aget_state` 消息 id 对齐路径（D5）语义不变，集成测试钉住；"DB 是历史事实源、Redis checkpoint 7 天易失"的生命周期分工表述更新为"业务库与 checkpoint 库均为 PostgreSQL 持久存储，checkpoint 长期保留"。删除会话仍不删 checkpoint（原依 TTL 过期，现清理策略后置）。
- **ADR-007（一致）**：全链路异步，checkpoint 读写走 `AsyncPostgresSaver`。

## 后果

### 正面：
- 持久化存储统一为 PostgreSQL；Redis 职责纯化（队列/事件流/session/缓存）。
- paused/completed 会话恢复不再受 7 天上限；服务重启、跨天续接均可用。
- checkpoint 可 SQL 审计（示例见下）。
- 部署期 fail fast：配置缺失/存储不可达时服务拒绝启动，故障不流入运行期。

### 负面 / 代价：
- 双 PG 驱动（asyncpg + psycopg3）、双连接池并存；连接数核算见决策 6。
- 本地起服务强依赖 PG 可用（含 eval 之外的所有启动路径）。
- checkpoint 无限增长，清理任务落地前需关注容量（issue 跟踪中）。
- `psycopg[binary]` 为预编译轮子：Alpine/裸源码部署需改 `psycopg[c]` 或 `psycopg[pool]` 自编译。

### 审计 SQL 示例（checkpoint 库内）：
```sql
-- 某会话（thread_id = task_id）的 checkpoint 时间线
SELECT thread_id, checkpoint_ns, checkpoint_id, (checkpoint->>'ts') AS ts
FROM checkpoints
WHERE thread_id = '<task_id>'
ORDER BY checkpoint_id;

-- 当前活跃 thread 数与最近写入时间（容量巡检）
SELECT count(DISTINCT thread_id) AS threads, max(checkpoint->>'ts') AS last_write
FROM checkpoints;

-- 清理某 thread 的全部数据（等价官方 adelete_thread，手工应急用）
DELETE FROM checkpoint_writes WHERE thread_id = '<task_id>';
DELETE FROM checkpoint_blobs  WHERE thread_id = '<task_id>';
DELETE FROM checkpoints       WHERE thread_id = '<task_id>';
```
