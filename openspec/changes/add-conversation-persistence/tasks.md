# Tasks

## 1. 数据模型与建表

- [x] 1.1 重写 `backend/src/agent/db/models.py`：删除 UserThread；新增 Tenant / Conversation（thread_id 主键、status 默认 running）/ Message（uuid 主键、FK CASCADE、meta=Column("metadata", JSONB with_variant JSON/sqlite)、两条唯一约束）；User 增加 tenant_id(FK)/email/display_name；统一 DateTime(timezone=True)。验证：`python -c "from agent.db.models import Base; print(sorted(Base.metadata.tables))"` 输出 conversations/messages/tenants/users，无 user_threads。
- [x] 1.2 重构 `backend/src/agent/db/init_db.py`：`_create_indexes()` 换成 conversations(user_id, updated_at DESC) 与 messages(conversation_id, seq) 索引；`--drop` 分支追加显式 `DROP TABLE IF EXISTS user_threads CASCADE`；种子逻辑抽为可导入的 `seed_defaults(session_factory)`（upsert 默认租户 slug=default → zhangsan/lisi 带 tenant_id，已存在跳过）。验证：本地 PG 可用时 `python -m agent.db.init_db --drop` 成功且 psql 见 4 表、tenants 1 行、users 2 行 tenant_id 非空；PG 不可用则由 1.4 的 SQLite 测试覆盖并记录缺口。
- [x] 1.3 `backend/pyproject.toml` dev extra 加 `aiosqlite>=0.20` 并安装；`backend/test/conftest.py` 新增 `sqlite_factory` fixture（内存库 + StaticPool + connect 时 PRAGMA foreign_keys=ON + create_all，不动 autouse mock_env）。验证：现有测试套件仍全绿（fixture 未被使用前无副作用）。
- [x] 1.4 新增 `backend/test/test_db_models.py`：四表 create_all；seed_defaults 产出默认租户与归属种子用户；username 重复 / (conversation_id, client_message_id) / (conversation_id, seq) 违反均抛 IntegrityError；meta JSON round-trip；删 conversation 级联删 messages。验证：`python -m pytest test/test_db_models.py -v` 通过。

## 2. 持久化层与写入点

- [ ] 2.1 新增 `backend/src/agent/db/persistence.py`：`persist_submit`（查 users.tenant_id → conversation upsert（已存在只更新 status/reasoning_model/updated_at，不重建不改 title）→ 先查已存在 client_message_id 集合、只插新 human、seq=MAX+1 递增）；`persist_ai_message`（kind=final/plan，metadata 组装，final 时置 completed；conversation 缺失 warning 返回 False）；`mark_conversation_status`。全部自开 session、异常捕获记 warning 后返回（D8 降级），UPDATE 显式 updated_at=func.now()。验证：由 2.4 测试覆盖。
- [ ] 2.2 替换 `backend/src/agent/app.py::submit_research` L161-192 的 UserThread 写入块为 `persist_submit(...)`（函数内延迟 import，外层 try/except warning），响应体保持 `{task_id, stream_url}` 不变。验证：由 2.5 测试覆盖。
- [ ] 2.3 改造 `backend/src/agent/task_queue.py::_process_one_task`：开头记 started 时间戳；astream 循环捕获 last_sources（node_output 含 sources_gathered）与 last_plan（generate_plan 事件的 plan 字段）；finalize 分支先 `aget_state` 取最后一条 ai 消息 id（失败 fallback uuid4）→ `persist_ai_message(kind="final", sources/model/elapsed_ms)` → 再 xadd 扩展事件（messages[0] 附 id+metadata）；task_paused 分支同法落 plan 消息（kind="plan"）+ `mark_conversation_status(paused)`，事件附 id；except 分支 `mark_conversation_status(failed)`。持久化 import 均延迟到函数内。验证：由 2.6 测试覆盖。
- [ ] 2.4 新增 `backend/test/test_persistence.py`：首建会话（status/title/tenant_id/seq=1）；同请求重放幂等；Plan 确认二次提交（ai 消息被忽略、新 human seq+1、状态回 running）；persist_ai_message final（metadata round-trip、completed）与 plan（kind 标记）；会话缺失返回 False 不抛；无 id 的 human 正常落库；mark paused/failed。验证：`python -m pytest test/test_persistence.py -v` 通过。
- [ ] 2.5 新增 `backend/test/test_research_persist_flow.py`：TestClient + mock 认证 session + monkeypatch `agent.app.enqueue_task`。断言：提交 200 且会话 running、human 已落库；enqueue 抛异常 → 503 且无会话行；persist_submit 抛异常 → 仍 200（不阻断）。验证：`python -m pytest test/test_research_persist_flow.py -v` 通过。
- [ ] 2.6 `backend/test/test_task_queue.py` 追加 worker 持久化用例：monkeypatch `_get_graph` 为假图（astream 产出 write 事件含 messages+sources_gathered；aget_state 返回带 id 的 snapshot）+ mock redis + monkeypatch persistence 三函数。断言：finalize 时 persist_ai_message 收到 lc id/sources/model/elapsed_ms 且 xadd payload 含 id+metadata；仅 generate_plan 时 plan 落库 + mark(paused) + 事件附 id；astream 抛异常 → mark(failed) + error 事件。验证：`python -m pytest test/test_task_queue.py -v` 通过（含存量用例）。

## 3. 历史查询 API

- [ ] 3.1 新增 `backend/src/agent/history/{__init__,service,routes}.py`：service 纯查询函数（签名带 session）；routes 实现 `GET /api/conversations`（limit 默认 50 上限 100、updated_at DESC、total + message_count 相关子查询）、`GET /api/conversations/{thread_id}/messages`（会话摘要 + seq 升序消息，type=role 直出，含 client_id/metadata）、`DELETE /api/conversations/{thread_id}`；不存在与非本人统一 404 `{"error":"会话不存在"}`。验证：由 3.3 测试覆盖。
- [ ] 3.2 `backend/src/agent/app.py` 注册 history router（紧邻 auth_router）。验证：由 3.3 测试覆盖（路由可达）。
- [ ] 3.3 新增 `backend/test/test_history_api.py`：monkeypatch `agent.auth.middleware.get_session` 绕 Redis + history 取 factory 指向 sqlite。断言：列表仅本人、DESC 排序、limit/offset 与 total 正确；messages 结构（type/client_id/metadata.sources）；他人/不存在 404；DELETE 本人成功且级联、他人 404；未登录 401。验证：`python -m pytest test/test_history_api.py -v` 通过。
- [ ] 3.4 README API 说明段补充 3 个新端点（方法、路径、参数、响应示例、404 语义、checkpoint 不随删除清理的说明）。验证：README 段落与 routes.py 实际契约逐项一致。

## 4. 前端数据层与 hook

- [ ] 4.1 新增 `frontend/src/lib/conversations.ts`：ConversationSummary / ConversationDetail / HistoryMessage 类型 + fetchConversations / fetchConversationMessages / deleteConversation（credentials:"include"，模式对齐 lib/auth.ts）。验证：`npm run build` 过 tsc。
- [ ] 4.2 改造 `frontend/src/lib/useResearchStream.ts`：es.onmessage 内联逻辑抽为具名 `handleStreamEvent`；新增导出 `currentThreadId`；finalize_answer 用事件 id（fallback 计数器）+ metadata、按 id 去重（存在则替换）；task_paused 同样按 id 去重；新增 `loadConversation(detail)`（恢复 messages/taskIdRef/计数器=max 数字型 client_id+1、loadSeq 竞态守卫）、`resetConversation()`、`reconnectStream(threadId)`（仅挂 EventSource 不 POST）；提交 body 剥离 metadata 字段。验证：`npm run build` 过 tsc。

## 5. 前端侧栏与 App 集成

- [ ] 5.1 新增 `frontend/src/components/ConversationSidebar.tsx`：新建会话按钮、列表条目（标题单行截断 + 相对时间 + 状态徽标 running蓝/paused黄/failed红、completed 无徽标）、hover 删除（confirm）、「加载更多」按钮（offset 递增追加，无更多时隐藏）；md+ 常驻（w-64 暗色系），小屏隐藏、由 PanelLeft 按钮唤出抽屉 + 遮罩（点遮罩/选中会话收起）。验证：`npm run build` 过 tsc。
- [ ] 5.2 `frontend/src/App.tsx` 集成：conversations/sidebarLoading/activeThreadId state + refreshConversations（mount、currentThreadId 变化、isLoading true→false、删除后刷新）；handleSelectConversation（加载历史 + 清 timeline + sessionStorage 写 dr_active_thread + status=running 时 reconnectStream）、handleNewConversation、handleDeleteConversation（删激活会话则回欢迎屏）；mount 读 sessionStorage 自动恢复；布局：flex 容器内 main 前插入侧栏（欢迎屏下同样可见），main 改 flex-1 min-w-0；handleSubmit 四场景零改动。验证：`npm run build` 过 tsc。

## 6. 集成验证（自动化层）

- [ ] 6.1 后端全量测试：`cd backend && python -m pytest test/ -v` 全绿（存量 22 文件无回归 + 新增 5 处）。
- [ ] 6.2 本地 PG 可用时执行 `python -m agent.db.init_db --drop` 并 psql 断言：4 表、无 user_threads、messages 两唯一约束 + FK CASCADE、tenants 1 行、users 2 行 tenant_id=1；PG 不可用则明确报告缺失的环境项。
- [ ] 6.3 前端构建：`cd frontend && npm run build` 成功（tsc 严格检查通过）。
- [ ] 6.4 产出人工验证②清单交用户：登录→提问→plan 确认→报告→刷新→侧栏加载→追问→paused 恢复→用户隔离→删除→新建→停 PG 降级，每步附 psql 断言 SQL 与预期结果。

## Workflow follow-up

- 用户人工验证②通过后，走 openspec-archive-change 归档本 change（specs 落入 openspec/specs/）。
- ADR 已提前起草：docs/adr/013-conversation-persistence-write-model.md（Proposed，记录去重策略/worker 落库时序/plan 持久化/thread_id 主键四项决策）+ 根目录 CONTEXT.md 术语表；归档时将 013 状态转 Accepted 并同步 ADR_README。
- 全程在分支 feat/conversation-persistence 上按任务组小步提交（hochoy18 身份 + Co-Authored-By）；验证通过后 gh 开 PR（含 attribution），用户审阅合并。
- 不建 GitHub issue；docs/项目工作量.md 不动。
