# Design

## Context

动机见 proposal.md - Why。当前状态与约束：

- checkpointer 在 `backend/src/agent/task_queue.py:_get_graph()` 懒初始化（首个研究任务到达时），单例 `AsyncRedisSaver`（TTL 7 天、`refresh_on_read`），编译 `build_graph(checkpointer=...)`
- 生产链路为 FastAPI **单进程**内 asyncio worker，`astream(..., subgraphs=True)`；lifespan（`app.py:_app_lifespan`）目前只启动 worker 协程、关闭时释放业务库引擎
- 业务库已用 PostgreSQL（SQLAlchemy 2.x + asyncpg，`DATABASE_URL`，池 10+20），初始化入口 `python -m agent.db.init_db`
- `.env.example` 预留过 `POSTGRES_URI` 占位符但代码从未引用
- `aget_state` 唯一消费点是 `_resolve_lc_message_id()`（ADR-013 D5：AI 消息 id 对齐）
- HITL 不用 `interrupt()`，靠死端节点结束图 + 同 task_id 重新入队续接 checkpoint（ADR-002/008）
- eval 链路（`backend/eval/evaluator.py`）同步 `invoke`、无 checkpointer，不在本次范围
- langgraph 1.3.5 / langgraph-checkpoint 4.4.1；`langgraph-checkpoint-postgres` 尚未引入
- 无 docker-compose（`docs/项目工作量.md` 列为待做）

## Goals / Non-Goals

**Goals:**

- checkpoint 读写、续接、状态读回行为与 Redis saver 语义等价（对 worker/HITL/前端不可见）
- 启动期暴露存储故障（fail fast），配置错误不流入运行期
- 初始化一条命令完成（init_db 建库建表），手工路径有文档
- 用集成测试钉住最高风险路径（`aget_state` 消息 id 对齐、同 thread 续接）

**Non-Goals:**

- 不动 Redis 的队列/SSE/session/缓存职责，不动 eval 链路，不动 `langgraph dev` 入口
- 不做 Redis → PG 的存量 checkpoint 数据迁移
- 不实现容量清理/TTL（后续 issue），不实现多 worker 扩展（消费者名冲突是已知独立问题）
- 不引入 pgbouncer，不做跨库 join 视图/FDW

## Decisions

### D1: 官方 `AsyncPostgresSaver`，不自研 saver

用 `langgraph-checkpoint-postgres` 的 `AsyncPostgresSaver` + psycopg3 `AsyncConnectionPool`。自研 SQLAlchemy/asyncpg 版 saver 需自行实现序列化、pending writes、list/get 全部语义并随 langgraph 升级维护，成本与风险远超"统一驱动"的收益。代价是项目并存两个 PG 驱动（asyncpg 管业务表、psycopg3 管 checkpoint），可接受。

### D2: 独立数据库 `deepresearch_cp_v1` + 专用环境变量 `DATABASE_CHECK_POINT_URL`

与业务库同实例、不同数据库。理由：checkpoint 表由官方 `setup()` 管理 DDL，与业务库的 Alembic/create_all 演进解耦；容量增长互不影响；审计查询边界清晰。变量命名对齐现有 `DATABASE_URL` 风格（用户指定），废弃 `.env.example` 中从未接线的 `POSTGRES_URI` 占位符。

### D3: 连接串宽容归一化

读取 `DATABASE_CHECK_POINT_URL` 后用正则剥离 scheme 中的 `+asyncpg`/`+psycopg` 等方言后缀，再交给 psycopg3。备选方案是强制标准格式、配错报错，但"从 `DATABASE_URL` 复制改库名"是最自然的配置动作，归一化三行代码消除一整类启动失败。百分号编码密码由 libpq URI 解析自动解码，集成测试钉住（用户实际密码含 `#`）。变量缺失本身仍硬失败（无默认值），符合 Q8 决议。

### D4: 硬替换，无后端切换开关

删除 `AsyncRedisSaver` 代码路径与 `langgraph-checkpoint-redis` 依赖。备选"env 开关双后端"被否：本仓库是教学/直播项目，双路径意味着双份测试与维护；回滚策略靠版本回退（见 Migration Plan），Redis 内旧 checkpoint 在 TTL 内仍在，回退即可恢复。

### D5: lifespan eager 初始化 + 关闭时释放

checkpointer 初始化（建池 → `setup()` → `build_graph`）从 `_get_graph()` 懒加载移到 `_app_lifespan` 启动段，任何一步失败让异常冒出、uvicorn 启动中止（fail fast，健康检查天然覆盖存储可用性）。模块级单例保留，`_get_graph()` 退化为返回已初始化单例（若未初始化——如测试直接调用——抛明确错误）。关闭段在现有 `close_engine()` 旁增加 `pool.close()`。`test_run.py` 等单测 mock uvicorn，不触发 lifespan，不受影响。

### D6: 连接池参数

`AsyncConnectionPool(conninfo, max_size=20, kwargs={"autocommit": True, "prepare_threshold": 0})`，按官方文档推荐值。`prepare_threshold=0` 关闭服务端预备语句缓存，官方示例默认如此，单进程下性能影响可忽略；无 pgbouncer 亦安全。进程内 PG 总连接上限 ≈ 业务池 30 + checkpoint 池 20 = 50，低于 PG 默认 `max_connections=100`。

### D7: init_db 幂等建库，应用启动幂等建表

`init_db.py` 新增：解析 `DATABASE_CHECK_POINT_URL` → 以同凭据连 `postgres` 管理库 → 查 `pg_database` 不存在则 `CREATE DATABASE deepresearch_cp_v1` → 调 `AsyncPostgresSaver.setup()` 建表。应用 lifespan 启动时仍调 `setup()`（幂等），因此"库已手工建好、没跑过 init_db"的环境也能直接起服务。前提：账号需 CREATEDB 权限，否则走 README 手工 `createdb` 路径（文档记录两种方式）。

### D8: 不迁移存量 Redis checkpoint

切换后旧 thread_id 在 PG 无 checkpoint，重新提交等价于新会话（前端全量回传消息可重建上下文，行为不劣于 TTL 过期）。迁移工具成本远大于开发阶段数据价值。

### D9: 无 TTL，清理后置

放弃 Redis 的 7 天 TTL 语义，checkpoint 长期保留（与 ADR-013 "DB 是事实源"分工更一致）。开 GitHub issue（label `ready-for-agent` 之外的待做项）记录后续清理任务：按 thread 最后写入时间用官方 `adelete_thread` 批量清理。

### D10: 测试策略——env 门控集成测试 + 手工清单

新增 `backend/test/test_checkpoint_postgres.py`：检测到 `DATABASE_CHECK_POINT_URL` 才跑（否则整文件 skip，CI 无 PG 不红）。thread_id 用 `pytest-checkpoint-{uuid}` 前缀，teardown 调 `adelete_thread` 清理。覆盖：① 连接串归一化（含 `%23` 密码解码）；② 写入 checkpoint → `aget_state` 读回、AI 消息 id 一致（钉住 ADR-013 D5）；③ 同 thread_id 二次 `astream` 续接（含 subgraphs 状态）。手工清单（写入 tasks 验证段）：完整研究一次、计划暂停/确认/恢复、SSE 断线重连、重启服务后续接。

### D11: 依赖变更

增 `langgraph-checkpoint-postgres`、`psycopg[binary,pool]`（binary 轮子适配 mac 开发与常见 linux 部署；Alpine 类环境需换 `psycopg[c]`，记录在 ADR）；删 `langgraph-checkpoint-redis`；`redis` 包保留（队列/session/缓存仍用）。

### D12: 文档与 ADR

新增 `docs/adr/014-checkpoint-storage-postgres.md`：记录 D1–D9 决策，标注与 ADR-004/008 的关系（checkpoint 移出 Redis；Streams 队列、Plan 暂停/继续机制本身不变，仅底层存储变更——非 Contradicts，属 Partially Supersedes）、与 ADR-013 的关系（`aget_state` 语义不变；checkpoint 从"7 天易失"变为长期保留，生命周期分工表述更新）；附按 thread_id 查询 checkpoint 的 SQL 示例（满足审计动机的最小交付）。README 更新初始化章节；`.env.example` 替换占位符为必填 `DATABASE_CHECK_POINT_URL`。

## Risks / Trade-offs

- [Postgres saver 的 `aget_state` 返回结构/序列化与 Redis saver 有差异，破坏 D5 消息对齐] → 集成测试 ② 直接断言 AI 消息 id 路径；手工清单跑完整 HITL 流程
- [eager 初始化使本地起服务强依赖 PG 可用] → README 写清 `init_db` 一条命令准备环境；这是 Q14=A 的自觉取舍（部署期暴露配置错误优于运行期 500）
- [checkpoint 无 TTL 无限增长] → 已开 issue 跟踪清理任务；单研究任务 checkpoint 体量小，短期无压力
- [双驱动双连接池抬高 PG 连接数] → D6 已核算上限 50 < 默认 100；多实例扩展时需重新核算（记录在 ADR）
- [`subgraphs=True` 的子图 namespace checkpoint 在新 saver 下续接异常] → 集成测试 ③ 覆盖同 thread 续接；手工清单含计划确认恢复
- [init_db 建库账号无 CREATEDB 权限] → 建库失败时报明确错误并提示手工 `createdb` 命令；README 双路径
- [psycopg binary 轮子与目标部署平台不兼容] → ADR 记录替换为 `psycopg[c]` 的条件与方式

## Migration Plan

1. `uv add langgraph-checkpoint-postgres 'psycopg[binary,pool]'` && `uv remove langgraph-checkpoint-redis`
2. `.env` 增加 `DATABASE_CHECK_POINT_URL=postgresql+asyncpg://pgdr:...@127.0.0.1:5432/deepresearch_cp_v1`
3. `python -m agent.db.init_db`（建业务表 + checkpoint 库表）
4. 部署新代码重启服务；启动日志确认 checkpoint 池就绪
5. 手工清单验证（完整研究、HITL、SSE 重连、重启续接）
6. 回滚策略：回退代码版本重启即可——本 change 不删除 Redis 中旧 checkpoint，TTL（7 天）内回滚可无缝续接旧会话
