# Proposal

## Why

当前后端日常通过 `langgraph dev` 启动：LangGraph CLI 负责加载 `langgraph.json`、注入 `.env` 并拉起运行环境，开发者在 PyCharm 中难以直接附加调试器到自定义 FastAPI 应用与同进程 worker。后端 `agent/app.py` 已经是完整的 FastAPI 应用，`uvicorn agent.app:app` 路径也已在人工验证中使用过；需要提供一个一等公民的 Python 启动脚本，使日常启动与 PyCharm Debug 共用同一入口。

## What Changes

- 新增 `backend/run.py`：定位 `backend/` 工作目录、将 `backend/src` 加入 `sys.path`，在导入 `agent.app` 之前显式加载 `backend/.env`，通过 `uvicorn` 启动 `agent.app:app`；默认监听 `127.0.0.1:2024`，支持 `HOST`/`PORT` 环境变量覆盖，默认 `reload=False` 以兼容 PyCharm Debugger。
- `backend/pyproject.toml` 显式声明 `uvicorn` 运行时依赖（此前仅靠传递依赖安装）。
- 更新 `run_backend.sh` / `run_backend.bat` 为调用 `backend/run.py`，并更新 `README.md` 启动说明与 PyCharm Run Configuration 指引。
- 保留 `backend/langgraph.json` 与 `langgraph dev` 作为可选的 LangGraph Studio/Platform 调试方式；文档明确 Python 入口不提供 `/threads`、`/runs`、`/assistants` 等 Platform 端点。
- 不改变现有 `/api/*` 路由行为、认证、研究任务队列、SSE 事件格式与 worker 落库逻辑。
- 不在本期内删除或改造前端遗留的 `useStream` fallback 通道（场景 4），仅在文档中注明其在 Python 入口下不可用。

## Capabilities

### New Capabilities

- `backend-runtime`: 后端服务的 Python 启动入口——环境变量加载顺序、默认监听地址与端口、debug 友好的 reload 行为、以及通过该入口启动时同进程 worker 与研究主链路的可用性。

### Modified Capabilities

无——`openspec/specs/` 中现有 `conversation-persistence` 与 `conversation-history` 的行为契约不变。

## Impact

- 后端：新增 `backend/run.py`；`backend/pyproject.toml` 增加 `uvicorn` 依赖。
- 启动脚本与文档：`run_backend.sh`、`run_backend.bat`、`README.md`；可选补充测试说明或开发文档。
- 运行方式：默认端口仍为 `2024`，`frontend/vite.config.ts` 代理无需改动；`langgraph.json` 保留。
- 兼容性：Python 入口不提供 LangGraph Platform 生成端点与 Studio；现有认证、history、research、SSE 与数据库/Redis 行为保持不变。
