# Proposal

## Why

当前对话消息没有任何可靠持久化：历史消息只存在于前端 React state（每次提交全量回传）和 Redis LangGraph checkpoint（TTL 7 天、易失）；PostgreSQL 仅有 `users` / `user_threads` 两张表，且 `user_threads` 只写不读、无消息内容。用户刷新页面即丢失全部会话，无会话列表、无法回看历史研究报告。按项目优先级需要补齐基础业务表（Tenants / Users / Conversations / Messages），端到端跑通用户对话、消息持久化和 Conversation History。

## What Changes

- **BREAKING**（仅限开发环境，已确认可接受）：删除 `user_threads` 表，由 `conversations` 取代；全部表通过 `init_db --drop` 原地重建，存量开发数据不迁移。
- 新增 `tenants` 表；`users` 表增加 `tenant_id`（FK，非空）、`email`、`display_name` 列；种子默认租户，现有/新建用户均归属它（租户 MVP：仅建模 + 外键，业务查询仍按 user_id）。
- 新增 `conversations` 表（`thread_id` 直接作主键，即 task_id = LangGraph thread_id；状态机 running/paused/completed/failed）与 `messages` 表（role 仅 human/ai 两类对话消息；JSONB `metadata` 存来源/模型/耗时；`(conversation_id, client_message_id)` 与 `(conversation_id, seq)` 唯一约束；FK 级联删除）。
- 提交入口 `POST /api/research`：enqueue 成功后幂等落库 conversation 行与新增 human 消息（替换原 user_threads 写入块）；写库失败降级 warning，MUST NOT 阻断任务提交。
- LangGraph worker（task_queue）：finalize 时落库 AI 最终报告并把消息 id 对齐 checkpoint（顺带修复现存缺陷——前端用计数器 id 回传 AI 消息导致 add_messages 无法按 id 去重、报告在上下文中重复累积）；task_paused 时落库 plan 气泡消息（metadata.kind=plan，保证刷新后「需求确认」流程不断链）；error 时标记 failed。`finalize_answer` SSE 事件扩展 `id` + `metadata` 字段（向后兼容，只增不改）。
- 新增历史查询 API：`GET /api/conversations`（分页列表，updated_at 倒序）、`GET /api/conversations/{thread_id}/messages`（会话详情 + 消息数组）、`DELETE /api/conversations/{thread_id}`（级联删消息）；鉴权复用 AuthMiddleware，非本人与不存在统一 404。
- 前端：会话列表侧栏（桌面 md+ 常驻；移动端 PanelLeft 按钮唤出抽屉 + 遮罩；分页用「加载更多」按钮）；点击加载历史（含 messageIdCounter 恢复防 id 碰撞、竞态守卫）；刷新页面经 sessionStorage 恢复当前会话；进行中会话自动 SSE 重连续播（reconnectStream）。
- 测试：新增 aiosqlite 内存库 fixture（dev 依赖 + PRAGMA foreign_keys=ON），覆盖数据模型、持久化写入、历史 API、提交链路、worker 落库时序。
- README API 说明段补充 3 个新端点。
- 明确不做（本期范围外）：中间步骤（搜索/反思等）落 messages 表、LLM 生成会话标题、AI 消息底部来源折叠展示（P2）、react-router 路由化会话地址（P2）、删除 Redis checkpoint、租户级数据隔离。

## Capabilities

### New Capabilities

- `conversation-persistence`: 会话与消息持久化——基础业务表（tenants/users/conversations/messages）数据模型与重建种子、提交时幂等落库、worker 端 AI/plan 消息落库与会话状态机、消息 id 与 LangGraph checkpoint 对齐、数据库故障降级语义。
- `conversation-history`: 会话历史查询与浏览——会话列表/历史消息/删除三个 API 的行为契约（归属校验、分页、排序、404 语义），前端会话侧栏、历史加载、刷新恢复、进行中会话 SSE 重连。

### Modified Capabilities

无——`openspec/specs/` 当前为空，本 change 不修改任何既有 spec。

## Impact

- 后端代码：`backend/src/agent/db/models.py`（四表定义）、`db/init_db.py`（重建 + 种子）、`db/persistence.py`（新增）、`app.py`（submit 写入点替换 + 路由注册）、`task_queue.py`（worker 落库 + 事件扩展）、`history/`（新增包：service + routes）。
- 前端代码：`frontend/src/lib/conversations.ts`（新增）、`lib/useResearchStream.ts`（枢纽改造）、`components/ConversationSidebar.tsx`（新增）、`App.tsx`（侧栏集成）。
- 依赖：backend dev extra 新增 `aiosqlite`；无新运行时依赖。
- 数据库：需要执行 `python -m agent.db.init_db --drop` 重建；`user_threads` 表废弃（显式 DROP）。
- API 兼容性：`POST /api/research` 响应体不变；`finalize_answer` / `task_paused` SSE 事件仅新增字段；旧 `useStream` fallback 通道行为不变（其消息不落库，属已废弃通道）。
- 不受影响：Redis checkpoint / 事件流机制、Milvus 知识库、登录认证方式（bcrypt + Cookie + Redis session）、LangGraph 图逻辑。
