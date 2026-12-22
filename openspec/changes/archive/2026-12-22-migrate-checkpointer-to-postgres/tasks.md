# Tasks

## 1. 依赖与配置

- [x] 1.1 在 `backend/` 执行 `uv add langgraph-checkpoint-postgres 'psycopg[binary,pool]'` 与 `uv remove langgraph-checkpoint-redis`；验证：`uv sync` 成功、`uv.lock` 更新，且 `grep -rn "checkpoint.redis\|AsyncRedisSaver" backend/src` 仅剩待改的 `task_queue.py` 两处（import + 构造）
- [x] 1.2 更新 `backend/.env.example`：删除 `POSTGRES_URI` 占位段，新增必填 `DATABASE_CHECK_POINT_URL`（示例值 `postgresql+asyncpg://pgdr:pgdr%23123@127.0.0.1:5432/deepresearch_cp_v1`，注明可带方言前缀、缺失服务无法启动）；验证：文件 diff 符合约定，本地 `.env` 已配置同名变量

## 2. 连接串归一化（TDD，无需真实 PG）

- [x] 2.1 先写单测 `backend/test/test_checkpoint_url.py`：① `postgresql+asyncpg://` → `postgresql://`；② 无方言前缀原样通过；③ 变量缺失时抛异常且消息含 `DATABASE_CHECK_POINT_URL`；④ `%23` 密码解码后正确（可断言解析结果）；验证：`pytest test_checkpoint_url.py` 全红（实现不存在）
- [x] 2.2 实现 `backend/src/agent/db/checkpoint_db.py` 的归一化与读取函数（正则剥离 `+dialect`，缺失硬失败）；验证：2.1 单测全绿

## 3. Checkpointer 替换与 lifespan（TDD，集成测试门控于 `DATABASE_CHECK_POINT_URL`）

- [x] 3.1 先写集成测试 `backend/test/test_checkpoint_postgres.py`（无 `DATABASE_CHECK_POINT_URL` 时整文件 skip）：① 建 saver → 写入 checkpoint → `aget_state` 读回，断言最后一条带 id 的 AI 消息可取到（ADR-013 D5 路径）；② 同 thread_id（`pytest-checkpoint-{uuid}` 前缀）二次 `astream` 续接不重跑首节点；③ teardown `adelete_thread` 清理；验证：本地 PG 就绪时 `pytest test_checkpoint_postgres.py` 先红（ saver 未接入）
- [x] 3.2 在 `checkpoint_db.py` 实现池与 saver 构建（`AsyncConnectionPool` `max_size=20`、`autocommit=True`、`prepare_threshold=0`）、模块级单例 `init_checkpointer()` / `close_checkpointer()` / `get_checkpointer()`（未初始化抛明确错误）；`task_queue.py:_get_graph()` 改用该单例编译图，删除 `AsyncRedisSaver` import 与 TTL 配置；验证：3.1 集成测试绿 + `grep AsyncRedisSaver backend/src` 无结果
- [x] 3.3 `app.py:_app_lifespan` 启动段调用 `init_checkpointer()`（异常不捕获，PG 不可达/变量缺失则服务启动失败），关闭段在 `close_engine()` 旁调用 `close_checkpointer()`；验证：手动停掉 PG 后 `python run.py` 启动即报错退出；恢复 PG 后启动成功且日志显示 checkpoint 池就绪；服务停止后 PG 侧无残留 idle 连接（`SELECT * FROM pg_stat_activity` 抽查）

## 4. init_db 扩展与 README

- [x] 4.1 `init_db.py` 增加 checkpoint 库初始化：解析 `DATABASE_CHECK_POINT_URL` → 连 `postgres` 管理库查 `pg_database` → 不存在则 `CREATE DATABASE`（无 CREATEDB 权限时报错并提示手工 `createdb` 命令）→ 调 saver `setup()` 建表，全程幂等；验证：`DROP DATABASE deepresearch_cp_v1` 后 `python -m agent.db.init_db` 一条命令重建库表，重复执行第二次输出"已存在，跳过"
- [x] 4.2 更新 `README.md` 初始化章节：`DATABASE_CHECK_POINT_URL` 配置说明、`init_db` 一站式初始化、手工 `createdb` 备查路径；验证：按文档从零走一遍命令可复制执行

## 5. ADR 与 issue

- [x] 5.1 新增 `docs/adr/014-checkpoint-storage-postgres.md`（Accepted）：记录 design.md D1–D9 决策、与 ADR-004/008 的 Partially Supersedes 关系、与 ADR-013 的关系（`aget_state` 语义不变、checkpoint 不再 7 天易失）、按 thread_id 查询 checkpoint 的 SQL 审计示例、`psycopg[binary]` 平台替换说明、连接数上限核算；验证：文件编号正确（014）、ADR 索引/命名符合 `docs/agents/domain.md` 约定
- [x] 5.2 用 `gh issue create` 开"checkpoint 容量清理任务"issue（按 thread 最后写入时间用 `adelete_thread` 定期清理，引用本 change 与 ADR-014）；验证：issue 创建成功并记录编号（已建：#3）

## 6. 端到端手工验证

- [x] 6.1 按手工清单逐项验证并记录结果：① 提交完整研究任务跑通（SSE 事件流正常）；② HITL 计划暂停 → 确认 → 同 task_id 恢复续接；③ SSE 断线重连（`Last-Event-ID` 回放）；④ 重启后端服务后以暂停中的 thread_id 恢复；⑤ 历史会话列表/详情不受影响；验证：清单五项全部通过并在 PR 描述中附结果
  - 结果（2026-12-22，经 API 实测，任务 `2ecb5558` / `3d051c0a`）：①✓ 完整研究跑通，514 事件含 `finalize_answer` 终态，最终报告落库；②✓ 暂停→确认→同 task_id 续接（含 replan 分支与【需求确认】显式确认分支）；③✓ 带 `Last-Event-ID` 重连从指定 id 之后回放至终态事件；④✓ paused 任务跨进程重启恢复（重启后确认→研究→completed，6 条消息跨重启累积）；⑤✓ 列表 total=7 含迁移前旧会话，旧会话详情正常。备注：本次重启用二次 SIGINT 强制退出（浏览器 keep-alive 挂住优雅关闭等待），优雅关池路径已由组3 验证与集成测试④覆盖

## Workflow follow-up

- 全部任务完成且 code-review 通过后归档：`openspec archive migrate-checkpointer-to-postgres`（specs delta 合入主 specs，`checkpoint-storage` 成为新主 spec，`conversation-history` 的"会话删除"条款被更新）
- 归档后验证 `openspec list --specs` 出现 `checkpoint-storage`，并抽查 `openspec/specs/conversation-history/spec.md` 已无"依 TTL 过期"表述
