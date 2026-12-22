# backend-runtime Specification

## Purpose

定义后端服务的 Python 启动入口及其环境变量加载、监听配置、调试兼容行为与启动后运行能力，使开发者可通过脚本直接启动并与 PyCharm Debug 配合使用。

## Requirements

### Requirement: Python 脚本启动后端服务

系统 SHALL 提供 `backend/run.py` 作为后端启动入口：无论从仓库根目录还是 `backend/` 目录执行，脚本 MUST 能定位 `backend/` 目录、将 `backend/src` 加入模块搜索路径，并通过 uvicorn 启动 `agent.app:app`。默认监听 `127.0.0.1:2024`，MUST 支持通过 `HOST` 与 `PORT` 环境变量覆盖。

#### Scenario: 默认地址启动

- **WHEN** 开发者在未设置 `HOST`、`PORT` 的情况下执行 `python backend/run.py`
- **THEN** 后端应用启动并监听 `127.0.0.1:2024`

#### Scenario: 自定义监听地址

- **WHEN** 开发者设置 `HOST=0.0.0.0`、`PORT=3000` 后执行 `python backend/run.py`
- **THEN** 后端应用启动并监听 `0.0.0.0:3000`

#### Scenario: 从 backend 目录启动

- **WHEN** 开发者在 `backend/` 目录执行 `python run.py`
- **THEN** 后端应用正常导入 `agent.app` 并启动

### Requirement: 导入应用前加载 `.env`

系统 SHALL 在导入任何 `agent` 模块之前加载 `backend/.env`，使在模块导入时读取的环境变量（如 `DATABASE_URL`、`REDIS_URL`）使用 `.env` 中的值。脚本 MUST NOT 覆盖进程中已显式设置的环境变量。

#### Scenario: `.env` 提供关键连接配置

- **WHEN** 进程环境未设置 `REDIS_URL` 与 `DATABASE_URL`，而 `backend/.env` 中定义了二者
- **THEN** 应用导入 `agent.auth.session`、`agent.task_queue` 与 `agent.db.engine` 后读到的是 `.env` 中的值

#### Scenario: 进程环境变量优先

- **WHEN** 进程环境已设置 `REDIS_URL` 且 `backend/.env` 中也有不同值
- **THEN** 应用使用进程环境中的值，不被 `.env` 覆盖

### Requirement: 调试兼容的启动模式

Python 入口 SHALL 默认以关闭热重载的方式启动应用，避免 reload 子进程导致调试器无法附加或断点失效；需要在应用代码中命中断点的 PyCharm Debug 会话 MUST 可使用该入口。

#### Scenario: PyCharm Debug 命中应用断点

- **WHEN** 开发者以 PyCharm Debug 运行 `backend/run.py` 并在路由或 worker 代码中设置断点
- **THEN** 请求到达对应代码时调试器停在断点处

### Requirement: Python 入口保持既有研究主链路

通过 Python 入口启动后，应用 MUST 通过 lifespan 启动同进程研究 worker，并在关闭时释放数据库引擎；既有认证、历史会话、研究任务提交与 SSE 事件流接口行为 MUST NOT 因启动方式改变而变化。

#### Scenario: 研究任务按原链路运行

- **WHEN** 已登录用户通过 Python 入口启动的后端提交研究任务
- **THEN** 后端按既有契约返回 `task_id` 与 `stream_url`，任务由同进程 worker 执行并通过 SSE 推送事件

### Requirement: 记录 LangGraph Platform 端点差异

Python 入口 SHALL 仅提供自定义 FastAPI 应用路由，不提供 LangGraph Platform 自动生成的 `/threads`、`/runs`、`/assistants` 端点；项目启动文档 MUST 说明该差异，并保留 `langgraph dev` 作为可选的 Studio/Platform 调试方式。

#### Scenario: 访问 Platform 端点

- **WHEN** 服务仅通过 `backend/run.py` 启动后，已登录用户请求 `/threads`
- **THEN** 后端返回 404，而非 LangGraph Platform 的线程接口响应；未登录请求由既有认证中间件先行拦截返回 401，认证行为不因启动方式改变

#### Scenario: 文档说明启动方式差异

- **WHEN** 开发者查阅 `README.md` 与启动脚本说明
- **THEN** 可以找到 Python 启动入口、PyCharm 配置说明，以及 `langgraph dev` 可选保留的说明
