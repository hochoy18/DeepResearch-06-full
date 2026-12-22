# 终端A 派发 Prompt — B2 后端写入路径（tasks 2.1–2.6）

````
你在仓库 /Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full 的
feat/conversation-persistence 分支上实施「会话持久化」变更的后端写入路径。
本终端代号 B2。开工前先 git log --oneline -3 确认地基 commit 存在（models.py 已有
tenants/users/conversations/messages 四表），并通读以下文件建立上下文：

【必读】
- openspec/changes/add-conversation-persistence/tasks.md（任务 2.1–2.6 含验收标准）
- openspec/changes/add-conversation-persistence/design.md（D2/D3/D4/D5/D8/D9 是你的决策依据）
- openspec/changes/add-conversation-persistence/specs/conversation-persistence/spec.md（行为合同）
- CONTEXT.md（领域术语）
- 现状代码：backend/src/agent/db/{models,engine,init_db}.py、backend/src/agent/app.py、
  backend/src/agent/task_queue.py、backend/test/conftest.py、backend/test/test_task_queue.py

【任务清单】（验收细节以 tasks.md 为准）
2.1 新建 backend/src/agent/db/persistence.py，三个函数（全部接受可选 session_factory，
    默认 get_session_factory()；全部自开 session、异常捕获记 logger.warning 后返回——
    写库失败绝不阻断研究链路）：
  - persist_submit(user_id, thread_id, messages, reasoning_model, session_factory=None)：
    ① SELECT tenant_id FROM users WHERE id=user_id；
    ② conversation upsert：不存在→INSERT（status=running、title=首条 human 内容
       strip[:256]、tenant_id、user_id、reasoning_model）；已存在→只 UPDATE
       status='running'、reasoning_model、updated_at（显式 func.now()），不重建、不改 title；
    ③ 先查该会话已存在的 client_message_id 集合，只插集合之外的 type==human 消息，
       seq=该会话 MAX(seq)+1 起递增；AI 消息一律不落；无 id 的 human 正常落、不参与判重。
  - persist_ai_message(thread_id, content, lc_message_id, kind, sources=None,
      model="", elapsed_ms=0, session_factory=None) -> bool：
    插入 ai 消息（client_message_id=lc_message_id；kind="final" 时 meta={"sources":...,
    "model":..., "elapsed_ms":..., "sources_count":len(...)} 并将会话置 completed；
    kind="plan" 时 meta={"kind":"plan"}）。conversation 不存在→warning 返回 False 不抛。
  - mark_conversation_status(thread_id, status, session_factory=None)：UPDATE 状态 +
    显式 updated_at=func.now()。
  注意：meta 属性名是 meta（列名 metadata，SQLAlchemy 保留字）；ORM update() 不触发
  onupdate，所有 UPDATE 必须显式 updated_at。

2.2 改 backend/src/agent/app.py::submit_research：把现有 UserThread 写入块（约
    L161-192，select-then-insert UserThread 那段）整体替换为 persist_submit(...) 调用；
    函数内延迟 import（from agent.db.persistence import persist_submit），外层保留
    try/except warning。响应体 {task_id, stream_url} 保持不变。
    ★不要注册 history router（那是别的终端的产物，3.2 由集成阶段做）。

2.3 改 backend/src/agent/task_queue.py::_process_one_task：
  - 函数开头 started = time.monotonic()；
  - astream 循环内捕获：node_output 含 "sources_gathered" 时更新 last_sources；
    事件为 generate_plan（node_output 带 "plan" 字段）时记 last_plan；
  - finalize 分支（现约 L272-279）：try: graph.aget_state(config) 取状态里最后一条
    ai 消息的 .id，except fallback str(uuid4()) → await persist_ai_message(task_id,
    最终内容, lc_id, kind="final", sources=last_sources,
    model=task 里的 reasoning_model, elapsed_ms=int((time.monotonic()-started)*1000))
    → 再 xadd 扩展版 finalize_answer 事件：messages[0] 增加 "id": lc_id 与
    "metadata": {"sources","model","elapsed_ms","sources_count"}（只增字段，向后兼容；
    落库失败时事件照发、可无 id/metadata）；
  - task_paused 分支（现约 L280-287）：aget_state 取 id（同法 fallback）→
    persist_ai_message(kind="plan", content=last_plan) → mark_conversation_status(
    task_id, "paused") → xadd 原 task_paused 事件（messages/payload 附 id）；
  - except 分支（error 事件后）：mark_conversation_status(task_id, "failed")；
  - 持久化 import 全部函数内延迟导入，便于测试 monkeypatch。

2.4 新建 backend/test/test_persistence.py（用 conftest 的 sqlite_factory fixture，
    @pytest.mark.asyncio，中文 docstring，风格对齐现有测试）。覆盖 tasks.md 2.4 全部
    用例：首建会话（status/title[:256]/tenant_id/seq=1）；同请求重放幂等（零新行）；
    Plan 确认二次提交（body 含 ai-plan + 新 human → ai 不落、新 human seq+1、状态回
    running、title 不变）；persist_ai_message final（meta round-trip、completed）与
    plan（kind 标记）；会话缺失返回 False 不抛；无 id human 正常落库；
    mark paused/failed。

2.5 新建 backend/test/test_research_persist_flow.py：TestClient 挂 app，
    monkeypatch agent.auth.middleware.get_session 伪造已登录、monkeypatch
    agent.app.enqueue_task、把 persistence 的 session_factory 指到 sqlite_factory。
    断言：提交 200 且会话 running、human 已落库；enqueue 抛异常 → 503 且无会话行；
    persist_submit 抛异常 → 仍 200（降级不阻断）。

2.6 backend/test/test_task_queue.py 追加 worker 用例：monkeypatch _get_graph 为假图
    （astream 产出含 messages+sources_gathered 的 write 事件 / 或仅 generate_plan；
    aget_state 返回带 id 的 snapshot）+ mock redis + monkeypatch persistence 三函数。
    断言：finalize → persist_ai_message 收到 lc id/sources/model/elapsed_ms 且 xadd
    payload 含 id+metadata；仅 generate_plan → plan 落库 + mark(paused) + 事件附 id；
    astream 抛异常 → mark(failed) + error 事件。存量用例必须保持全绿。

【文件所有权（红线）】
你只能新建/修改：persistence.py、app.py、task_queue.py、test_persistence.py、
test_research_persist_flow.py、test_task_queue.py。
禁止写：models.py / init_db.py / conftest.py / history/ / README.md / openspec/** /
docs/** / CONTEXT.md / frontend/**。发现设计或地基有 bug → 停下在报告里提，不要擅改。

【并发纪律】同仓库还有两个终端并行工作：
- git 只按显式路径 add + commit（每组一个提交，如 "feat(db): 持久化层 persistence.py
  （tasks 2.1）" / "feat: worker 落库与提交写入点（tasks 2.2-2.3）" /
  "test: 持久化与 worker 落库用例（tasks 2.4-2.6）"）；commit 信息结尾空行加
  "Co-Authored-By: Claude Code <noreply@anthropic.com>"。
- 禁止 git add -A / git add . / commit -a / push / stash / clean / checkout 覆盖文件 /
  切分支。index.lock 冲突等 2 秒重试一次。
- 只跑自己的测试：python -m pytest test/test_persistence.py
  test/test_research_persist_flow.py test/test_task_queue.py -v（在 backend/ 下）。
  不跑全量套件。

【完成标准】上述三个测试文件全绿 + 存量 test_task_queue.py 用例无回归。
最后输出报告：完成任务 / 提交（hash+标题）/ 测试证据 / 与设计的偏差 / 未决问题。
````
