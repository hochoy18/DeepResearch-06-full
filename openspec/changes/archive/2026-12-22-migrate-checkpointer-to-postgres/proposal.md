# Proposal

## Why

LangGraph checkpoint 目前存储在 Redis（`AsyncRedisSaver`，TTL 7 天、读时刷新），而业务数据（tenants/users/conversations/messages）已持久化在 PostgreSQL。存储职责分散带来三个问题：checkpoint 7 天后易失，更早的会话无法恢复；无法用 SQL 直接审计/分析研究过程状态；Redis 同时承担易失（队列/缓存）与持久（checkpoint）两类语义相反的职责。本次将 checkpoint 迁移到 PostgreSQL 独立数据库，统一持久化存储，Redis 只保留队列/SSE/session/缓存等易失职责。

## What Changes

- **BREAKING** 硬替换 checkpointer：`task_queue.py:_get_graph()` 从 `AsyncRedisSaver` 改为官方 `langgraph-checkpoint-postgres` 的 `AsyncPostgresSaver`（psycopg3 `AsyncConnectionPool`，`max_size=20`、`autocommit=True`），删除 Redis checkpoint 代码路径与 7 天 TTL 配置；不迁移现存 Redis checkpoint 数据，切换后旧会话无法续接（开发阶段数据，TTL 内本会自然过期）
- 新增环境变量 `DATABASE_CHECK_POINT_URL`，指向同实例独立数据库 `deepresearch_cp_v1`；未配置即硬失败；代码对连接串做宽容归一化（自动剥离 `+asyncpg` 等 SQLAlchemy 方言后缀，兼容百分号编码密码）
- checkpointer 初始化从"首个研究任务懒加载"提前到 app lifespan 启动阶段（eager）：`DATABASE_CHECK_POINT_URL` 缺失、PG 不可达或建表失败时服务不启动；lifespan 关闭时 `pool.close()`
- `init_db.py` 扩展：幂等创建 checkpoint 数据库（查 `pg_database` 后 `CREATE DATABASE`）并调用 `setup()` 建表；README 同时记录手工 `createdb` 步骤备查
- checkpoint 无 TTL、暂不清理；开 GitHub issue 跟踪"按 thread 最后写入时间清理"的后续任务
- 依赖变更（`backend/pyproject.toml`）：增 `langgraph-checkpoint-postgres`、`psycopg[binary,pool]`；删 `langgraph-checkpoint-redis`（`redis` 包保留）
- 删除 `.env.example` 中从未被代码引用的 `POSTGRES_URI` 占位符，替换为必填的 `DATABASE_CHECK_POINT_URL`
- 验证：新增环境变量门控的集成测试（覆盖写入 → `aget_state` 读回 → 同 thread_id 续接，钉住 ADR-013 D5 消息 id 对齐路径）+ 手工验证清单（完整研究、HITL 计划暂停/确认/恢复、SSE 断线重连）
- 新增 ADR-014 记录本决策，标注与 ADR-004/008（checkpoint 移出 Redis，队列与缓存职责不变）、ADR-013（`aget_state` 语义不变，checkpoint 不再 7 天易失）的关系；ADR 附按 thread_id 查询 checkpoint 的 SQL 示例

明确不变的范围：Redis Streams 任务队列、SSE 事件流回放、登录 session、搜索缓存、eval 同步链路（无 checkpointer）、`langgraph dev` 入口（平台自注入存储）。

## Capabilities

### New Capabilities

- `checkpoint-storage`: LangGraph checkpoint 的 PostgreSQL 持久化——连接配置与归一化、启动期 eager 初始化与失败语义、checkpoint 库/表的创建、连接池生命周期、保留策略（暂不清理）

### Modified Capabilities

- `conversation-history`: "会话删除" requirement 中 checkpoint 条款原文为"缓存中的对话检查点不主动删除（依 TTL 过期）"；迁移后 checkpoint 不再依 TTL 过期，修正为"删除会话不主动删除 checkpoint，清理策略为后续独立工作"

## Impact

- `backend/src/agent/task_queue.py` — checkpointer 构造、`AsyncRedisSaver` import 移除、连接串归一化
- `backend/src/agent/app.py` — lifespan：启动期初始化 checkpointer（失败阻断启动）、关闭时释放连接池
- `backend/src/agent/db/init_db.py` — 幂等建 checkpoint 库 + `setup()` 建表
- `backend/pyproject.toml` / `uv.lock` — 依赖增删
- `backend/.env.example` — `POSTGRES_URI` 占位符 → `DATABASE_CHECK_POINT_URL` 必填项
- `README.md` — 初始化步骤（含手工 `createdb` 备查）
- `backend/test/` — 新增门控集成测试
- `docs/adr/014-checkpoint-storage-postgres.md` — 新 ADR
- 部署前提：目标 PG 实例可建库（`init_db` 使用的账号需 CREATEDB 权限，或库已手工建好）
