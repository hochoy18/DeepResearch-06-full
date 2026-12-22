# 终端B 派发 Prompt — B3 后端读取路径（tasks 3.1、3.3、3.4；3.2 不做）

````
你在仓库 /Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full 的
feat/conversation-persistence 分支上实施「会话持久化」变更的历史查询 API（只读路径）。
本终端代号 B3。开工前先 git log --oneline -3 确认地基 commit 存在（models.py 已有四表），
并通读：

【必读】
- openspec/changes/add-conversation-persistence/tasks.md（任务 3.1、3.3、3.4 含验收标准）
- openspec/changes/add-conversation-persistence/specs/conversation-history/spec.md（行为合同）
- openspec/changes/add-conversation-persistence/design.md（D12、D8 相关）
- CONTEXT.md（领域术语）
- 现状代码：backend/src/agent/db/{models,engine}.py、backend/src/agent/auth/{middleware,routes}.py
  （鉴权与路由风格参照）、backend/src/agent/app.py（只读！看 auth_router 注册方式与
  response 风格）、backend/test/conftest.py（sqlite_factory fixture）

【API 契约（与前端并行终端共用，不得偏移）】
- GET /api/conversations?limit=50&offset=0
  → 200 {"total": N, "items": [{"thread_id","title","status","reasoning_model",
    "message_count","created_at","updated_at"}]}
  仅本人（WHERE user_id = request.state.user_id），ORDER BY updated_at DESC, thread_id；
  limit 默认 50、上限 100（超出钳到 100）；message_count 用相关子查询一次取回。
- GET /api/conversations/{thread_id}/messages
  → 200 {"thread_id", "conversation": {"title","status","reasoning_model",
    "created_at","updated_at"}, "messages": [{"id","client_id","type","content",
    "seq","created_at","metadata"}]}
  消息按 seq 升序；type 由 role 直出（human/ai）；client_id=client_message_id；
  metadata 输出 meta 列内容（JSONB/JSON 原样）。
- DELETE /api/conversations/{thread_id}
  → 200 {"deleted": true, "thread_id"}；messages 靠 FK ON DELETE CASCADE；
  不删 Redis checkpoint（文档注明 7 天 TTL 自然过期）。
- 会话不存在 或 不属于当前用户 → 统一 404 {"error": "会话不存在"}（防枚举，两者不可区分）。
- 鉴权完全复用现有 AuthMiddleware（/api/conversations* 不在白名单，自动要求登录；
  你不需要写任何鉴权代码）。

【任务清单】
3.1 新建 backend/src/agent/history/ 包：
  - __init__.py：导出 router；
  - service.py：纯查询函数，签名带 session 参数（便于单测直调），不含 HTTP 逻辑；
  - routes.py：APIRouter，三个端点；session 来源设计成可注入
    （如模块级 get_session_factory 调用点或依赖），保证测试能指向 sqlite。
3.3 新建 backend/test/test_history_api.py：
  - 测试内自行组装 FastAPI() + include_router(history.router)（★不要改 app.py 挂载，
    3.2 路由注册由集成阶段统一做）；
  - monkeypatch agent.auth.middleware.get_session 伪造已登录（参照 auth 中间件的
    返回结构），并给 request.state 注入 user_id；
  - DB 用 conftest 的 sqlite_factory；
  - 断言：列表仅本人、updated_at DESC、limit/offset 与 total 正确；messages 结构
    （type/client_id/metadata.sources 透出）；他人会话 404 与不存在 404 同形；
    DELETE 本人成功且消息级联清空、他人 404；未登录 401。
3.4 更新 README.md：在 API 说明段补充 3 个新端点（方法、路径、参数、响应示例、
    404 统一语义、"删除会话不会清理 Redis checkpoint（TTL 自然过期）"说明）。
    与 routes.py 实际行为逐项一致。

【文件所有权（红线）】
你只能新建/修改：backend/src/agent/history/**、backend/test/test_history_api.py、README.md。
禁止写：app.py（只读！）、persistence.py、task_queue.py、models.py、init_db.py、
conftest.py、test_persistence.py 等他人名下文件、openspec/** / docs/** / CONTEXT.md /
frontend/**。地基有 bug → 停下在报告里提，不要擅改。

【并发纪律】同仓库另有终端在写 persistence/app.py/task_queue.py 和前端：
- git 只按显式路径 add + commit（建议两个提交："feat(history): 会话历史查询 API
  （tasks 3.1）" / "test+docs: history API 用例与 README 补充（tasks 3.3-3.4）"）；
  commit 信息结尾空行加 "Co-Authored-By: Claude Code <noreply@anthropic.com>"。
- 禁止 git add -A / git add . / commit -a / push / stash / clean / checkout 覆盖 /
  切分支。index.lock 冲突等 2 秒重试一次。
- 只跑自己的测试：cd backend && python -m pytest test/test_history_api.py -v。不跑全量。

【完成标准】test_history_api.py 全绿 + README 段与代码契约一致。
最后输出报告：完成任务 / 提交 / 测试证据 / 与设计的偏差 / 未决问题。
````
