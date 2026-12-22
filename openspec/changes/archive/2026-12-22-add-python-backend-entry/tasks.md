# Tasks

## 1. Python 启动入口与依赖

- [x] 1.1 在 `backend/pyproject.toml` 的 `dependencies` 中显式添加 `uvicorn`；验证：`grep -n 'uvicorn' backend/pyproject.toml` 命中依赖声明，且 `backend/.venv/bin/python -c "import uvicorn"` 成功。
- [x] 1.2 新增 `backend/run.py`：按 design D1/D2/D3 实现 `main()`（定位 `BACKEND_DIR`、`os.chdir`、将 `backend/src` 插入 `sys.path`、在导入 `agent.app` 前 `load_dotenv(BACKEND_DIR / ".env")`、读取 `HOST`/`PORT` 默认 `127.0.0.1:2024`、以 `reload=False` 调用 `uvicorn.run(app, ...)`），并仅在 `__main__` 下执行；验证：`backend/.venv/bin/python -m py_compile backend/run.py` 通过且顶层导入无启动副作用。
- [x] 1.3 新增 `backend/test/test_run.py`：按 design D6 用 `importlib` 加载 `backend/run.py` 并 mock `uvicorn.run`、`uvicorn`、`agent.app`，覆盖默认地址、`HOST`/`PORT` 覆盖、`reload=False`、cwd/src 路径以及 `load_dotenv` 先于 `agent.app` 导入；验证：`cd backend && .venv/bin/python -m pytest test/test_run.py -q` 全部通过。

## 2. 启动脚本与文档

- [x] 2.1 更新 `run_backend.sh` 与 `run_backend.bat` 为定位 `backend/` 后执行 `python run.py`，不再调用 `langgraph dev`；验证：`bash -n run_backend.sh` 通过，审查两个脚本内容包含 `run.py` 且不含 `langgraph dev`。
- [x] 2.2 更新 `README.md`：后端 Quick Start 改为 `python backend/run.py`，补充 PyCharm Run/Debug Configuration（Script path、Interpreter、Working directory、环境变量）以及 Python 入口不提供 `/threads`、`/runs`、`/assistants` 和 Studio、仍可选用 `langgraph dev` 的说明；验证：README 中可检索到上述命令、配置项与差异说明，步骤与 `backend/run.py` 实际行为一致。

## 3. 集成验证

- [x] 3.1 从仓库根目录执行 `backend/.venv/bin/python backend/run.py` 启动后端；验证：`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:2024/api/whoami` 返回 200；未登录请求 `/threads` 返回 401（既有认证中间件拦截）；以种子用户登录后请求 `/threads`、`/runs`、`/assistants` 均返回 404；Ctrl+C 后进程正常退出且无 DB engine 关闭异常。
- [x] 3.2 在 PyCharm 以 Debug 运行 `backend/run.py`，在路由与 worker 代码设置断点并触发请求/任务；验证：调试器能停在断点处（设计 D3 的 `reload=False` 生效），且继承的 `.env` 中 `DATABASE_URL`/`REDIS_URL` 生效。
- [x] 3.3 回归检查既有后端测试；验证：`cd backend && .venv/bin/python -m pytest -q`（不依赖外部服务的现有用例全部通过，需外部服务的用例按现状跳过/记录），并确认 `/api/research` + SSE 主链路行为无变化。

## Workflow follow-up

- 人工验证通过、review 完成后再执行 OpenSpec 归档。
- 归档后按仓库约定提交并创建 PR（push 由用户执行）。