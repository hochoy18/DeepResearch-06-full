# Design

## Context

动机见 proposal.md - Why。塑造本设计的现状与约束：

- **存储现状**：消息历史只在前端 React state（每次提交全量回传，消息 id 是前端自增计数器字符串）与 Redis LangGraph checkpoint（`AsyncRedisSaver`，TTL 7 天）；PostgreSQL 已有 `users` / `user_threads` 两表（`user_threads` 只在提交时写入、从未被读取）。
- **执行链路**：`POST /api/research`（app.py）→ Redis Streams 队列 → worker（task_queue.py，与 API 同进程）执行 LangGraph 图 → 事件写 Redis Stream → SSE 推前端。worker 手里有最终报告、来源、耗时，但没有 `request.state.user_id`。
- **DB 设施**：SQLAlchemy 2.0 async + asyncpg（db/engine.py），建表靠 `init_db.py` 的 create_all + 手写索引 + 种子，无 Alembic；开发库只有种子数据。
- **前端耦合点**：App.tsx handleSubmit 场景 2（Plan 确认）依赖 messages state 中最后一条 AI 消息作为 plan 内容；场景 3（追问）依赖 taskIdRef 复用 checkpoint。历史加载必须恢复这两个前提。
- **测试设施**：pytest + conftest autouse `mock_env`；无 db/auth 测试；测试需与 PG 解耦。

## Goals / Non-Goals

**Goals:**
- 四张基础业务表落地，写路径（提交/完成/暂停/失败）全覆盖且幂等、可降级。
- 历史读路径（3 个 API）+ 前端侧栏全链路，刷新不丢会话、可继续追问。
- 消息标识与 LangGraph checkpoint 对齐，顺带修复 AI 消息在上下文中重复累积的现存缺陷。

**Non-Goals:**
- 不做租户级数据隔离逻辑（tenant_id 仅建模与冗余携带）。
- 不迁移/保留 `user_threads` 存量数据；不引入 Alembic。
- 不落库中间步骤（搜索/反思/token 流）；不做 LLM 标题摘要；不做来源折叠展示（P2）；不做路由化会话地址（P2）。
- 不动旧 `useStream` fallback 通道与认证机制。

## Decisions

### D1. 原地重建，不引入 Alembic
开发库仅有种子数据，用户已确认可丢。`init_db --drop` 重建四表，并显式 `DROP TABLE IF EXISTS user_threads CASCADE`（模型删除后 drop_all 清不掉存量旧表）。备选 Alembic：更规范但为开发期项目引入迁移维护成本，收益不匹配。

### D2. 消息去重：唯一约束 + 「先查后插」幂等写入
`(conversation_id, client_message_id)` 唯一约束；提交时先查该会话已存在的 client_message_id 集合，只插集合之外的 human 消息。备选一「按已落库条数 n 只落第 n 条之后」：对重试/多标签页不幂等，且 plan/追问场景下前端回传序列与库内行数易错位，弃用。备选二原生 `INSERT ... ON CONFLICT DO NOTHING`：需为 PG/SQLite 写两套方言 insert，「先查后插」纯 ORM 双方言共用一套代码，唯一约束仍建、作并发兜底（IntegrityError 捕获降级 warning）。

### D3. AI 消息由 worker 落库，先落库后发事件
SSE/app.py 层落库依赖前端保持连接（关页即丢），且最终内容/来源/耗时只在 worker 手里；worker 与 API 同进程，DB 会话工厂直接可用。user 关联由「提交时先建 conversation 行」解决，worker 只需 thread_id。时序：提交 upsert 会话（running）+ 落新 human → finalize 落 ai + completed →（先落库，后 xadd 扩展事件）；落库失败事件照发（直播可用性优先），降级见 D8。

### D4. Plan 气泡必须持久化（对初版设计的关键修正）
初版方案 plan 不落库、paused 会话恢复依赖 SSE 事件流回放（Redis 24h 过期）。核实 App.tsx 场景 2 后否决：Plan 确认用 messages 里最后一条 AI 消息作 plan 内容，plan 不落库则刷新重载后确认流程断链。定案：task_paused 时 worker 将 plan 内容落库为 ai 消息（metadata `{"kind": "plan"}`），paused 恢复不再依赖 Redis 存活。

### D5. AI 消息 id 对齐 checkpoint（aget_state）
finalize/pause 后 `graph.aget_state(config)` 取 checkpoint 内最后一条 AI 消息的 `.id`，作为 messages 表 `client_message_id` 与 SSE 事件下发的 `id`。收益：前端追问全量回传时 `add_messages` reducer 按 id 正确去重，**修复现存缺陷**（今天前端用计数器 id 回传 AI 消息，checkpoint 对不上号，报告在上下文中重复累积）；同时使刷新前后消息 id 稳定、重连回放可按 id 去重。取 id 失败 fallback `uuid4()`，不劣于现状。备选「前端生成 uuid」：无法解决 checkpoint 对齐，弃用。

### D6. conversations 主键 = thread_id
task_id == LangGraph thread_id == Redis 事件流 key == 前端会话标识，天然 1:1，所有链路按它寻址；设代理键只会多一次映射。messages FK 指向它，ON DELETE CASCADE。

### D7. tenant_id 反范式冗余，不改认证会话
Redis session 加 tenant_id 需处理旧会话兼容，收益为零（本期无租户隔离逻辑）。定案：落库时 `SELECT tenant_id FROM users` 一次带出写入 conversations。

### D8. 降级语义：写库失败绝不阻断研究链路
所有持久化函数自捕获异常记 warning 后返回；提交接口照常 200，finalize 事件照常推送（缺 id 时前端 fallback 本地计数器）。conversation 行缺失时 worker 落库跳过（支持「删除进行中会话」场景）。

### D9. metadata 列名与 SQLite 兼容
`metadata` 是 SQLAlchemy Declarative 保留属性：列名保持 `metadata`（DB 层），Python 属性名 `meta`；类型 `JSONB().with_variant(JSON(), "sqlite")` 同时解决测试库兼容。

### D10. 前端 id 碰撞防线：计数器恢复
历史 API 返回每条消息的 `client_id`；loadConversation 时将 messageIdCounter 置为「已加载消息中可解析为数字的 client_id 最大值 + 1」，新消息 id 物理上不可能与本会话已落库 id 冲突。加载带 loadSeq 竞态守卫（防快速连点串台）。

### D11. 重连回放去重
reconnectStream 复用抽出的 `handleStreamEvent`；EventSource 从 0 回放整个事件流（maxlen 500、24h，可接受）。finalize_answer 与 task_paused 事件均携带 D5 的消息 id，前端按 id 去重（已存在则替换不追加），回放不产生重复气泡。

### D12. 历史 API 归属语义
不存在与非本人统一 404（防枚举探测）；鉴权完全复用 AuthMiddleware（新路径不在白名单）；分页 limit 默认 50、上限 100，列表 `updated_at DESC`，message_count 用相关子查询一次取回。写路径与事件流同理：客户端回传 `task_id` 必须存在且归属当前用户（否则 404，不复活已删除会话），`POST /api/research` 先落会话再入队（入队失败补偿清理新会话），SSE 订阅校验归属（会话行缺失的「删除进行中会话」场景放行直播）。

### D13. 刷新恢复用 sessionStorage，不上路由
`dr_active_thread` 键恢复当前会话，改动最小；react-router 路由化（`/c/:threadId`）留 P2（main.tsx 已是 BrowserRouter，后续改造面小）。

### D14. 测试用 SQLite + aiosqlite 内存库，不 mock session
mock session 无法验证唯一约束/级联/seq 排序等本任务核心正确性；D9 的 with_variant 已做双方言兼容。fixture 需 `PRAGMA foreign_keys=ON`（SQLite 默认关，级联测试必需）。API 测试 monkeypatch 认证中间件的 Redis session 读取绕过登录。

## Risks / Trade-offs

- [aget_state 取 id 失败] → fallback uuid4，行为不劣于现状；该消息在后续追问中会在 checkpoint 重复注入一次（与今天一致）。
- [并发提交算出相同 seq] → `UNIQUE(conversation_id, seq)` 兜底 + IntegrityError 降级 warning。
- [ORM update() 不触发 onupdate] → 所有 UPDATE 显式 `updated_at=func.now()`。
- [重建丢开发数据] → 已确认可接受；`--drop` 才重建，普通启动仅 create_all + 种子补齐。
- [加载超长历史后追问请求体过大] → 现状即全量回传，无新增风险；提交时剥离 metadata 字段减重；截断策略留 P2。
- [时区混用（旧列 naive、新列 tz-aware）] → 新表统一 `DateTime(timezone=True)`，应用层写 UTC，排序全部在 DB 侧。
- [DELETE 后 Redis checkpoint 残留] → 接受，7 天 TTL 自然过期；文档注明。
- [worker 与请求处理共用连接池（10+20）] → 同进程 asyncio、均为短事务，无独立进程竞争问题。
- [事件流回放上限] → Redis Stream maxlen 500，超长任务重连可能丢最早期 token 事件；终态消息已落库，不影响最终一致性。

## Migration Plan

1. 合入分支后执行 `python -m agent.db.init_db --drop`（开发环境一次性动作；显式 DROP user_threads）。
2. 重启后端（langgraph dev / uvicorn），前端重新构建。
3. 回滚策略：开发期直接回退分支 + 重跑 `init_db --drop` 即可恢复旧表结构；无生产数据迁移负担。
