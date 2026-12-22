# ADR-013: 会话持久化写模型 — 幂等去重与 worker 落库

## 状态
Accepted（已实现并通过 OpenSpec change `add-conversation-persistence` 人工验证）

## 背景
此前对话消息没有任何可靠持久化：历史只存在于前端 React state（每次提交**全量回传**）和 Redis LangGraph checkpoint（TTL 7 天、易失）；PostgreSQL 的 `user_threads` 表只写不读。用户刷新页面即丢会话，无法回看历史报告。

补齐 messages 表时，四个问题必须先定死，否则写模型会互相打架：

1. **全量回传 vs 落库**：前端每次提交携带全部历史，直接入库必然重复。
2. **AI 消息由谁落库**：API 入口、SSE 转发层还是执行 worker？只有 worker 手里同时有最终内容、来源与耗时；而 SSE 层落库依赖前端保持连接，关页即丢。
3. **Plan 气泡是否入库**：初版设计认为 plan 是过程产物、不落库，靠 Redis 事件流回放恢复。但 Plan 确认流程（App.tsx 场景 2）取"消息列表中最后一条 AI 消息"作为 plan 内容——plan 不落库，用户刷新后再确认就断链。
4. **AI 消息上下文重复缺陷**：前端用本地自增计数器充当 AI 消息 id 回传，与 checkpoint 内的消息 id 对不上号，`add_messages` reducer 无法按 id 去重，报告在模型上下文中重复累积。这是现存缺陷，持久化时机正好是修复点。

## 决策
会话持久化写模型四项定案（对应设计文档 D2–D6）：

1. **会话主键 = thread_id**：task_id = LangGraph thread_id = 事件流 key = 会话标识天然 1:1，所有链路按它寻址，不设代理键；messages 外键指向它并级联删除。
2. **提交侧幂等去重**：`UNIQUE(conversation_id, client_message_id)` 唯一约束 + 「先查已落库集合、只插新 human 消息」；AI 消息一律不由提交入口落库。
3. **worker 落库、先落库后发事件**：finalize 落 ai 最终报告 + 状态 completed；task_paused 落 plan 消息（`metadata.kind=plan`）+ 状态 paused；异常置 failed。落库/建会话失败只记 warning，**绝不阻断研究链路**（事件照发、提交照 200）。
4. **AI 消息 id 对齐 checkpoint**：落库前 `aget_state` 取 checkpoint 内该消息 id，作为库内 client_message_id 并随 SSE 事件下发；取不到 fallback `uuid4()`。一次投入同时达成：追问回传时 reducer 按 id 去重（**修复缺陷 4**）、重连回放按 id 去重、刷新前后消息标识稳定。

## 理由

### 放弃的方案：
- **按已落库条数 n 只插第 n 条之后**：对重试/多标签页不幂等，plan/追问场景下回传序列与库内行数易错位。
- **`INSERT ... ON CONFLICT DO NOTHING`**：需为 PG/SQLite 各写一套方言 insert；「先查后插」纯 ORM 双方言共用一套代码，唯一约束仍保留作并发兜底。
- **SSE 层 / API 层落库 AI 消息**：依赖前端连接存活；内容、来源、耗时只在 worker 手里。
- **plan 不落库、靠 Redis 事件流回放恢复**：paused 会话刷新后确认流程断链（见背景 3），且受事件流 24h 过期限制。
- **前端为 AI 消息生成 uuid**：解决不了与 checkpoint id 的对齐，重复累积缺陷仍在。
- **代理主键 + thread_id 唯一列**：多一次无收益的映射。

### 降级语义（与 ADR-006 异常分类的可用性取向一致）：
持久化是研究链路的旁路而非前置条件：数据库故障时研究照常执行、直播照常推送，仅历史能力临时缺失。删除进行中的会话后 worker 落库找不到会话行 → 跳过并告警，属预期路径而非错误。

## 后果

### 正面：
- 刷新不丢会话、历史可回看、paused/completed 会话均可继续追问，恢复不再依赖 Redis 存活。
- 顺带修复 AI 报告在模型上下文中重复累积的缺陷（省 token、防污染）。
- 会话状态机为前端侧栏徽标与后续功能（如断线续播判定）提供单一事实源。

### 负面：
- worker 增加三处落库写入点（finalize / paused / error），任务执行路径与持久化逻辑耦合（经 `persistence.py` 收口缓解）。
- DB 落库与 Redis checkpoint 生命周期不一致：checkpoint 7 天过期后，历史仍可完整回看，但继续追问将失去旧上下文（以全量回传消息重建，可接受）。
- "先查后插"非原子，并发同刻提交相同 client_message_id 时靠唯一约束兜底（捕获 IntegrityError 降级）。

## 相关文档
- OpenSpec change：`openspec/changes/add-conversation-persistence/`（proposal / design D1–D14 / tasks）
- 行为规格：`specs/conversation-persistence/spec.md`、`specs/conversation-history/spec.md`（归档后落入 `openspec/specs/`）
- 代码：`backend/src/agent/db/models.py`、`db/persistence.py`、`app.py`、`task_queue.py`
- 术语：`CONTEXT.md`（会话 / 消息 / 计划 / 检查点 / 会话状态）
- [ADR-008: Redis Streams 任务队列](008-redis-streams-task-queue.md)（worker 与事件流的来源）
- [ADR-006: 异常分类与重试体系](006-exception-classification-retry.md)（降级语义的取向）

## 变更记录
- 2026-12-22: 初始决策提案 — 会话持久化写模型四项定案 by @hochoy18
- 2026-12-22: 实现并通过人工验证，状态转为 Accepted by @hochoy18
