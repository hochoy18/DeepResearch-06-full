# 并行开发派发总览（3 Agent）

> 本目录是 `add-conversation-persistence` 的实现派发工件。三份 prompt 自包含，粘贴到各自终端即可开工，终端里的 Claude 没有本会话上下文。

## 0. 前置：任务组 1（地基）必须先落地

任务组 2/3 的测试都要 `import models.py` 四表和 `conftest.py` 的 `sqlite_factory` fixture。**地基（1.1–1.4）由主会话先行完成并提交**，三个终端在见到地基 commit 后才开工。

开工前每个终端自检：

```bash
git branch --show-current          # 必须是 feat/conversation-persistence
git log --oneline -3               # 应看到地基 commit（feat(db): 四表模型...）
python -c "from agent.db.models import Base; print(sorted(Base.metadata.tables))"
# 期望：['conversations', 'messages', 'tenants', 'users']
```

## 1. 形状与分工

```
[地基 1.1-1.4：主会话串行，先行提交]
        ├─► 终端A = B2 后端写入路径：tasks 2.1–2.6
        ├─► 终端B = B3 后端读取路径：tasks 3.1、3.3、3.4（3.2 不做，留集成）
        └─► 终端C = F  前端全量：tasks 4.1–4.2、5.1–5.2
[集成：主会话] 3.2 路由注册 + 全量测试 + 勾 tasks.md + 分组提交收尾 + 人工清单 6.4
```

规模参考：B2 最大（~1.5 人日），F 次之（~1 人日），B3 最小（~0.5 人日）。

## 2. 文件所有权矩阵（红线）

| 文件/目录 | 归属 | 其他终端 |
|---|---|---|
| `backend/src/agent/db/models.py` `init_db.py` `test/conftest.py` `pyproject.toml` | 地基（已提交） | 只读 |
| `backend/src/agent/db/persistence.py` `app.py` `task_queue.py` `test/test_persistence.py` `test_research_persist_flow.py` `test_task_queue.py` | **终端A** | 禁止写 |
| `backend/src/agent/history/` `test/test_history_api.py` `README.md` | **终端B** | 禁止写 |
| `frontend/src/lib/conversations.ts` `useResearchStream.ts` `src/components/ConversationSidebar.tsx` `src/App.tsx` | **终端C** | 禁止写 |
| `openspec/**`（含 tasks.md checkbox） `docs/**` `CONTEXT.md` | 主会话 | 任何终端禁止写 |

## 3. 共享工作目录的并发纪律（三个终端都适用）

1. **同一目录、同一分支**运行（不建 worktree）——靠上表文件不重叠保证安全。
2. git 只许：`git status/log/diff`、按**显式路径** `git add <file>`、`git commit`。
   禁止：`git add -A` / `git add .` / `commit -a`（会把别的终端写到一半的文件卷进来）、`push`（钩子也会拦）、`stash`、`clean`、`checkout -- <file>`（会覆盖别的终端未提交内容）、切分支、rebase、reset。
3. 并发 `commit` 偶发 `index.lock` 报错 → 等 2 秒重试一次即可。
4. 只跑自己名下的测试；**不跑全量 pytest**（别的轨道半成品会干扰判定）。全量归集成阶段。
5. 提交信息：中文 conventional 风格，结尾空行 + `Co-Authored-By: Claude Code <noreply@anthropic.com>`；身份已是 hochoy18（local config），若异常不要改全局配置，停下来报告。
6. 依据冲突时以 `design.md` D1–D14 为准；设计没覆盖的自行决策要在报告里写明。

## 4. 每个终端的完成报告格式（贴回主会话）

```
## 轨道：B2/B3/F
- 完成任务：<任务号列表>
- 提交：<hash + 标题>（逐条）
- 测试证据：<命令 + 通过/失败摘要行>
- 与设计的偏差：<无 | 具体项与理由>
- 未决/求助：<无 | 具体问题>
```

## 5. 集成阶段（回主会话做，不派发）

- 3.2 `app.py` 注册 history router（一行 + import）
- 6.1 `cd backend && python -m pytest test/ -v` 全量
- 6.2 本地 PG `python -m agent.db.init_db --drop` + psql 断言（PG 不可用则报告环境缺口）
- 6.3 `cd frontend && npm run build`
- 勾 tasks.md checkbox（只有主会话有写权限）
- 6.4 产出人工验证清单（含 psql 断言 SQL）交你手测
- 你验证②通过后：归档 → ADR-013 转 Accepted → push + PR
