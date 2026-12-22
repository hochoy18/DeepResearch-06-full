# Design

## Context

动机见 `proposal.md` - Why。当前启动方式与代码事实：

- 根目录 `run_backend.sh` / `run_backend.bat` 执行 `langgraph dev`，LangGraph CLI 读取 `backend/langgraph.json`，把 `http.app` 指向 `./src/agent/app.py:app`，并从 `"env": ".env"` 注入环境变量。
- `backend/src/agent/app.py` 自身是完整 FastAPI 应用：挂载 `AuthMiddleware`、auth/history 路由与 `/api/research`、SSE；`_app_lifespan` 用 `asyncio.create_task(start_worker())` 启动同进程 worker，关闭时调用 `close_database_engine`。
- `task_queue.py` 的 worker 自行创建 `AsyncRedisSaver` 并调用 `build_graph(checkpointer=...)`，不依赖 `langgraph dev` 注入 checkpointer。
- 多个模块在**导入时**读取环境变量：`agent/task_queue.py`、`agent/auth/session.py`、`agent/search_cache.py` 读取 `REDIS_URL`；`agent/db/engine.py` 读取 `DATABASE_URL`。`graph.py` 顶部虽有 `load_dotenv()`，但发生在导入链副作用里，不能作为启动入口的依赖。
- 根目录已有 `run_uvicorn_backend.bat`（`uvicorn agent.app:app --host 0.0.0.0 --port 2024 --reload`）；人工验证清单也使用 uvicorn 启动，主链路不依赖 LangGraph Platform 端点。
- Python 环境已有 editable 安装，但脚本不应依赖这一点；PyCharm 调试需要可预测的 `src` 路径与工作目录。
- `frontend/vite.config.ts` 代理 `/api` 等路径到 `http://127.0.0.1:2024`；App.tsx 仍有已废弃的 `useStream` fallback（场景 4，仅 `thread.messages.length > 0` 时可达），当前主流程均走 `/api/research` + SSE。

## Goals / Non-Goals

**Goals:**
- 提供单一 Python 入口 `backend/run.py`：无需激活额外环境变量或手动设置 `PYTHONPATH`，在 PyCharm Debug 下可命中 `app.py` / worker / 图节点断点。
- 保持端口 2024 与既有 `/api/*`、SSE、worker 生命周期行为不变。
- 保留 `langgraph dev` 作为可选方式，不破坏现有 `langgraph.json`。

**Non-Goals:**
- 不实现 LangGraph Platform 端点兼容层，不模拟 Studio。
- 不清理前端遗留 `useStream` 场景 4，不删除 `langgraph-cli` / `langgraph-api` 依赖。
- 不引入热重载开关（脚本固定 `reload=False`；热重载继续使用 `run_uvicorn_backend.bat` 或 `uvicorn ... --reload`）。
- 不改动认证、历史 API、会话持久化、worker 落库或 SSE 事件契约。

## Decisions

### D1. 入口放在 `backend/run.py`，而非 `src/main.py` 或 PyCharm 模块配置

脚本位于 `backend/` 根目录，与 `backend/.env`、`backend/pyproject.toml` 同级，PyCharm 只需把 Script path 指向它；脚本内部用 `Path(__file__).resolve().parent` 定位 `BACKEND_DIR`，不依赖启动时的当前目录。

备选：
- PyCharm 直接配置模块 `uvicorn` + 参数 `agent.app:app --port 2024`：可行，但每次需额外配 `PYTHONPATH=src` / 工作目录，且 `.env` 依赖 `graph.py` 的导入副作用，新成员容易踩坑。
- 新增 `src/agent/run.py` / console script：需要包安装后才可运行，且 `python -m` 形式在 PyCharm 中配置更绕。

### D2. 先准备环境再导入 `agent.app`

`run.py` 的 `main()` 顺序固定为：切换工作目录到 `BACKEND_DIR` → `sys.path.insert(0, "src")` → `load_dotenv(BACKEND_DIR / ".env")`（默认 `override=False`）→ 导入 `uvicorn` 与 `agent.app` → `uvicorn.run(app, ...)`。

- 必须在导入 `agent.app` 前 `load_dotenv`，否则 `REDIS_URL` / `DATABASE_URL` 会以默认值固化在模块常量里。
- `override=False` 保证进程/PyCharm 中显式设置的环境变量优先于 `.env`。
- `os.chdir(BACKEND_DIR)` 让 `setup_logger()` 的 `logs/` 相对路径仍指向 `backend/logs`，与现有启动方式一致。
- 导入放在 `main()` 内，模块顶层无副作用，便于测试用 importlib 加载后 monkeypatch `uvicorn.run` 与 `agent.app`。

### D3. `uvicorn.run(app 对象, reload=False)`，HOST/PORT 可覆盖

使用 `uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "2024")), reload=False)`。

- 传 app 对象而非 import string：`reload=False` 下等价，且导入错误会直接在入口处暴露，便于 PyCharm 定位。
- `reload=False`：uvicorn 的热重载会派生 reloader 子进程，PyCharm Debugger 通常无法命中子进程中的断点；调试入口必须默认关闭。热重载继续使用已有 `uvicorn ... --reload` 命令。
- 默认 host 用 `127.0.0.1` 而非 `0.0.0.0`：本地开发与前端 Vite 代理只需本机访问，更安全；需要局域网访问时用 `HOST=0.0.0.0`。
- 默认端口保持 2024，前端代理无需调整。

### D4. 显式声明 `uvicorn` 依赖

当前 `uvicorn` 只是由 `langgraph-api` 等间接带入，卸载 langgraph 依赖或构建最小环境时会缺失。`backend/pyproject.toml` 的 `dependencies` 增加 `uvicorn`，使其成为 Python 启动入口的一等依赖；`langgraph-cli` / `langgraph-api` 暂保留以支持可选的 `langgraph dev`。

### D5. 启动脚本与文档切换到 Python 入口，保留 `langgraph.json`

- `run_backend.sh` / `run_backend.bat` 改为定位 `backend/` 后执行 `python run.py`（Windows 用 `%~dp0backend`），不再调用 `langgraph dev`。
- `README.md` 的 Quick Start 更新默认启动命令，并补充 PyCharm Run/Debug Configuration 表格（Script path、Interpreter、Working directory、环境变量）。
- 文档注明：Python 入口不提供 `/threads`、`/runs`、`/assistants` 与 LangSmith Studio；需要时仍可手动执行 `langgraph dev`（`langgraph.json` 保留）；前端已废弃的 `useStream` fallback 不再可用。
- 现有 `run_uvicorn_backend.bat` 作为热重载示例保留或并入文档说明，不删除。

### D6. 测试策略：轻量单元测试 + 手工 smoke

- 新增 `backend/test/test_run.py`：通过 `importlib.util.spec_from_file_location` 加载 `backend/run.py`（不触发服务器），monkeypatch `uvicorn.run`、`sys.modules["agent.app"]` 与 `sys.modules["uvicorn"]`，断言：
  - 默认 `host=127.0.0.1`、`port=2024`、`reload=False`；
  - `HOST`/`PORT` 环境变量覆盖生效；
  - `main()` 切换 cwd 到 `backend`、将 `backend/src` 放入 `sys.path`，且 `load_dotenv` 调用发生在导入 `agent.app` 之前（用记录顺序的 mock 验证）。
- 手工 smoke：`python backend/run.py` 启动后 `curl /api/whoami`（未登录返回 200 `{"logged_in": false}`）确认路由可达，再按需走 PyCharm Debug 断点。

## Risks / Trade-offs

- **[Platform 端点/Studio 不可用]** → 当前主流程不依赖；`langgraph.json` 保留，可随时切回 `langgraph dev`；README 明确差异。
- **[遗漏 `load_dotenv` 顺序导致连到默认 Redis/PG]** → 入口固定顺序 + 单元测试用调用顺序断言 + 文档强调；`graph.py` 的 `load_dotenv()` 仍兜底但不作为依赖。
- **[PyCharm 断点不命中]** → `reload=False`、不启用多 worker；工作目录设为 `backend` 或依赖脚本自动 chdir。
- **[全局 `HOST`/`PORT` 环境变量冲突]** → 这两个变量在常见开发环境中少见；需要时可改用项目前缀，但为小改动保持简单。
- **[脚本从仓库根目录运行日志路径偏移]** → 脚本内部 `os.chdir(BACKEND_DIR)`，在导入 `agent.app`（触发 `setup_logger`）之前完成。
- **[Windows/Unix 脚本差异]** → 两个启动脚本都只负责切到 `backend` 并执行 `python run.py`，平台差异收敛在脚本入口。

## Migration Plan

1. 合入后新增/更新 `run.py`、`pyproject.toml`、启动脚本与 README。
2. 开发环境停掉 `langgraph dev`，改用 `python backend/run.py`（或 PyCharm Debug）；Redis/PostgreSQL 配置来源不变（`.env`）。
3. 回滚：停止 `run.py` 进程后执行 `cd backend && langgraph dev`；`langgraph.json` 未改动，无需数据迁移。
