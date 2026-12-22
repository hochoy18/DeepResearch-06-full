# 人工验证②清单（tasks 6.4）

> 目的：在真实 PG + Redis + LLM 环境下走通 `add-conversation-persistence` 的端到端行为。
> 自动化层（6.1–6.3）已通过；本清单用于归档前的人工验收。

## 0. 环境准备

- PostgreSQL 已按 `python -m agent.db.init_db --drop` 重建（6.2 已完成：4 表、无 `user_threads`、种子租户 `default`、用户 `zhangsan` / `lisi` 密码同用户名）。
- Redis 运行中（登录 session、任务队列、LangGraph checkpoint 均依赖）。
- 后端：`cd backend && PYTHONPATH=src .venv/bin/python -m uvicorn agent.app:app --host 127.0.0.1 --port 2024`
- 前端：`cd frontend && npm run dev -- --host`，浏览器打开 Vite 输出的地址（`base=/app/`）。
- 数据库客户端：本地未安装 `psql` 时可用任意 SQL 客户端（DataGrip / pgAdmin 等）执行下面的 SQL；有 `psql` 时可用：

```bash
# 从 backend/.env 读取 DATABASE_URL（去掉 SQLAlchemy 的 +asyncpg 驱动后缀）
PSQL_URL="$(grep '^DATABASE_URL=' backend/.env | cut -d= -f2- | sed 's/+asyncpg//')"
psql "$PSQL_URL"
```

> 下文中 `<TID>` 替换为对应会话的 `thread_id`（UUID，可从侧栏对应的数据库行或 `/api/conversations` 响应拿到）。

## 1. 登录

1. 打开前端登录页，用 `zhangsan / zhangsan` 登录。
2. **预期**：进入主界面，左侧可见会话侧栏（空列表），主区域为欢迎屏。

**SQL（psql）/ 预期**

```sql
SELECT id, username, tenant_id FROM users ORDER BY id;
-- 预期：zhangsan(id=1, tenant_id=1)、lisi(id=2, tenant_id=1)
```

## 2. 提问 → plan 生成

1. 在欢迎屏输入一个需要检索的问题并提交，等待进入「需求确认」暂停态。

**SQL / 预期**

```sql
SELECT thread_id, user_id, tenant_id, status, title, reasoning_model
FROM conversations ORDER BY created_at DESC LIMIT 1;
-- 预期：status='paused'；user_id=1；tenant_id=1；title=首条用户消息（截断 256 字符）

SELECT seq, role, client_message_id, content, metadata
FROM messages WHERE conversation_id = '<TID>' ORDER BY seq;
-- 预期：
-- seq=1 role='human' client_message_id='1' metadata IS NULL content=用户输入
-- seq=2 role='ai'    metadata->>'kind'='plan' content=计划内容
```

3. **预期 UI**：plan 气泡出现，下方显示「需求确认」按钮；侧栏该会话状态徽标为 `paused`（黄色）。

## 3. Plan 确认 → 最终报告

1. 点击「需求确认」按钮（或输入「需求确认」）。
2. **预期**：新一轮研究正常推进（生成查询 → 网络研究 → 反思 → 最终答案），**不会**一连接就立刻回到旧 paused 状态（旧事件流已在新一轮入队前清空）。

**SQL / 预期**

```sql
SELECT status, title, updated_at > created_at AS touched
FROM conversations WHERE thread_id = '<TID>';
-- 预期：status='completed'；title 未变（仍为首条 human 内容）

SELECT seq, role, metadata->>'kind' AS kind, metadata->>'model' AS model,
       metadata->>'elapsed_ms' AS elapsed_ms
FROM messages WHERE conversation_id = '<TID>' ORDER BY seq;
-- 预期：新增 seq=3 human（需求确认）、seq=4 ai kind='final'，model/elapsed_ms 有值
```

## 4. 报告展示

1. **预期 UI**：最终报告以 Markdown 渲染；气泡有复制按钮；最终答案后**不再**出现「需求确认」按钮。

**SQL / 预期**

```sql
SELECT jsonb_typeof(metadata->'sources') AS sources_type,
       jsonb_array_length(COALESCE(metadata->'sources', '[]'::jsonb)) AS sources_count,
       (metadata->>'elapsed_ms')::int > 0 AS elapsed_positive
FROM messages
WHERE conversation_id = '<TID>' AND metadata->>'kind' = 'final'
ORDER BY seq DESC LIMIT 1;
-- 预期：sources_type='array'；elapsed_positive=true
```

## 5. 刷新恢复

1. 在会话页按浏览器刷新。
2. **预期**：通过 sessionStorage 记忆自动恢复该会话，消息完整渲染，无重复气泡；`completed` 会话**不**建立 `/stream` 连接（DevTools Network 可验证）；侧栏高亮当前会话。

**SQL / 预期**

```sql
SELECT COUNT(*) AS msg_count FROM messages WHERE conversation_id = '<TID>';
-- 预期：刷新前后条数不变
```

## 6. 侧栏加载

1. 观察侧栏列表：标题单行截断、相对时间、completed 不显示状态徽标；点击当前会话可重新加载。
2. （可选分页）若历史会话超过 50 条，列表底部出现「加载更多」，点击追加下一页且无重复。

**SQL / 预期**

```sql
SELECT thread_id, title, status, updated_at
FROM conversations WHERE user_id = 1 ORDER BY updated_at DESC;
-- 预期：与侧栏顺序一致（updated_at 倒序）
```

## 7. 已完成会话追问

1. 在当前已完成会话继续输入一个追问并提交。
2. **预期**：沿用原 `thread_id` 提交；旧最终事件不会导致 SSE 立刻结束；新研究完成并追加回答；旧消息保留。

**SQL / 预期**

```sql
SELECT COUNT(*) AS conv_count FROM conversations WHERE user_id = 1;
-- 预期：不因追问新增会话行

SELECT seq, role, metadata->>'kind' AS kind
FROM messages WHERE conversation_id = '<TID>' ORDER BY seq;
-- 预期：在原 seq 之后追加新的 human + final ai，seq 连续递增、无重复行
```

## 8. Paused 会话恢复

1. 点击「新建会话」，提交一个会停在 plan 的问题，等待出现「需求确认」→ 此时会话 `paused`。
2. 刷新页面，或在侧栏点击另一个会话后点回该 paused 会话。
3. **预期**：plan 气泡从数据库恢复，底部重新出现可点击的「需求确认」按钮（切换会话后按钮状态不残留错误隐藏）；点击后研究正常继续并完成。

**SQL / 预期**

```sql
SELECT thread_id, status FROM conversations WHERE status = 'paused' ORDER BY updated_at DESC;
-- 预期：刷新/切换前后该行 status 仍为 paused，plan 消息 metadata->>'kind'='plan'

-- 点击确认完成后：
SELECT status FROM conversations WHERE thread_id = '<PAUSED_TID>';
-- 预期：completed
```

## 9. 用户隔离

1. 退出登录，用 `lisi / lisi` 登录。
2. **预期**：侧栏只显示 lisi 自己的会话，看不到 zhangsan 的会话。
3. 用 lisi 的 Cookie 直接请求 zhangsan 的会话详情/删除，应统一返回 404：

```bash
# 先登录 lisi 保存 cookie
curl -s -c /tmp/lisi.cookies -H 'Content-Type: application/json' \
  -d '{"username":"lisi","password":"lisi"}' http://127.0.0.1:2024/api/login
# 访问 zhangsan 的会话
curl -s -o /dev/null -w 'messages=%{http_code}\n' -b /tmp/lisi.cookies \
  http://127.0.0.1:2024/api/conversations/<ZHANGSAN_TID>/messages
# 预期：messages=404（响应体 {"error":"会话不存在"}）
curl -s -o /dev/null -w 'delete=%{http_code}\n' -b /tmp/lisi.cookies -X DELETE \
  http://127.0.0.1:2024/api/conversations/<ZHANGSAN_TID>
# 预期：delete=404
# 写路径与事件流同样不可越权（复用 zhangsan 的 task_id 提交 / 订阅其事件流）
curl -s -o /dev/null -w 'submit=%{http_code}\n' -b /tmp/lisi.cookies \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"type":"human","content":"越权追问","id":"99"}],"task_id":"<ZHANGSAN_TID>"}' \
  http://127.0.0.1:2024/api/research
# 预期：submit=404（响应体 {"error":"会话不存在"}），且 zhangsan 会话无新增消息
curl -s -o /dev/null -w 'stream=%{http_code}\n' -b /tmp/lisi.cookies \
  http://127.0.0.1:2024/api/research/<ZHANGSAN_TID>/stream
# 预期：stream=404
```

**SQL / 预期**

```sql
SELECT c.thread_id, c.user_id, u.username
FROM conversations c JOIN users u ON u.id = c.user_id
ORDER BY c.updated_at DESC;
-- 预期：zhangsan 的会话 user_id=1，lisi 可见列表只含 user_id=2 的行
```

## 10. 删除会话

1. 切回 `zhangsan`，在侧栏对某会话触发删除并确认。
2. **预期**：条目从侧栏消失；若删除的是当前激活会话，主区域回到欢迎屏。

**SQL / 预期**

```sql
DELETE 后：
SELECT COUNT(*) FROM conversations WHERE thread_id = '<TID>';   -- 0
SELECT COUNT(*) FROM messages WHERE conversation_id = '<TID>';  -- 0（FK CASCADE）
```

3. **（建议补测）删除进行中的会话**：提交长任务后，任务仍 `running` 时删除该会话。
   - **预期**：UI 立即移除；研究直播继续；worker 完成时持久化跳过并仅记录 warning（看后端日志），数据库中该会话与消息仍为 0 行（不复活）。
   - 注意：Redis 中 checkpoint 不主动删除，依 7 天 TTL 过期。

## 11. 新建会话

1. 点击侧栏「新建会话」。
2. **预期**：回到欢迎屏，侧栏保持可见；sessionStorage 的 `dr_active_thread` 已清除；提交新问题后生成新的 `thread_id`，侧栏顶部新增该会话。

**SQL / 预期**

```sql
SELECT COUNT(*) AS total, COUNT(DISTINCT thread_id) AS distinct_threads
FROM conversations WHERE user_id = 1;
-- 预期：total = distinct_threads；新会话行 status 由 running→paused/completed
```

## 12. 停 PostgreSQL 降级

1. 停止本地 PostgreSQL（按你的安装方式，如 `brew services stop postgresql@<ver>` / 容器 `docker stop <pg-container>`）。
2. 在前端提交一个新问题，等待到 plan / 最终报告。
3. **预期**：
   - `POST /api/research` 仍返回 200（含 `task_id` 与 `stream_url`），研究直播不中断，plan/报告正常显示；
   - 后端日志出现持久化 warning（如 `[持久化] 写入会话失败 ...` / 写入消息失败），不影响事件推送；
   - 因没有发送 `console.error`/500，UI 不报错。
4. 重启 PostgreSQL 后恢复正常提交，新会话正常落库。

**SQL / 预期**

```sql
-- 重启 PG 后：
SELECT COUNT(*) FROM conversations WHERE title = '<停库期间提交的问题标题>';
-- 预期：0（降级期间不落库；恢复后新提交才落库）
```

---

## 验收签名

- [x] 1–8 主链路通过
- [x] 9–11 隔离/删除/新建通过
- [x] 12 降级通过
- [x] 通过后执行归档（openspec-archive-change）→ ADR-013 Accepted → push + PR → 清理 worktree
