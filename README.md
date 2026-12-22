# DeepResearch Quick Start

当前项目展示了如何使用Langgraph搭建一个DeepResearch的应用
<img src="./app.png" title="Use Langgraph to build an DeepResearch" alt="如何使用Langgraph搭建一个DeepResearch的应用" width="90%">

## 项目结构
当前项目目录分为以下两个结构
-   `frontend/`: 项目前端
-   `backend/`: 包含了核心的后端逻辑，所有的Agent体系的后端逻辑都在当前目录下

## 项目目录结构
```bash
deep research/
├── backend/                          # 后端服务目录
│   ├── src/
│   │   ├── agent/                    # 核心代理模块
│   │   │   ├── __init__.py
│   │   │   ├── app.py               # FastAPI 应用入口
│   │   │   ├── base_agent.py        # 基础代理类定义
│   │   │   ├── configuration.py     # 系统配置管理
│   │   │   ├── graph.py             # LangGraph 工作流定义
│   │   │   ├── state.py             # 状态数据结构定义
│   │   │   ├── tools_and_schemas.py # 工具和模式定义
│   │   │   ├── prompts.py           # 提示词模板
│   │   │   ├── post.py              # 后处理工具
│   │   │   ├── utils.py             # 工具函数
│   │   │   └── llm/                 # LLM 集成模块
│   │   │       ├── __init__.py
│   │   │       └── llm.py           # 大语言模型接口
│   │   └── main.py                  # 主程序入口
│   ├── run.py                       # Python 启动入口（uvicorn，默认 127.0.0.1:2024）
│   ├── langgraph.json               # LangGraph 配置文件
│   ├── pyproject.toml               # Python 项目配置
├── frontend/                        # 前端应用目录
│   ├── src/
│   │   ├── components/              # React 组件
│   │   │   ├── ActivityTimeline.tsx # 活动时间线组件
│   │   │   ├── ChatMessagesView.tsx # 聊天消息视图
│   │   │   ├── InputForm.tsx        # 输入表单组件
│   │   │   ├── WelcomeScreen.tsx    # 欢迎界面组件
│   │   │   └── ui/                  # UI 组件库
│   │   ├── App.tsx                  # 主应用组件
│   │   ├── main.tsx                 # 应用入口
│   │   └── global.css               # 全局样式
│   ├── package.json                 # Node.js 依赖配置
│   └── vite.config.ts               # Vite 构建配置
├── README.md                        # 项目说明文档，即本文档
└── run.sh                           # 启动脚本
```
## Quick Start
**1. 前期准备:**
- Node.js and npm (or yarn/pnpm)
- Python 3.11+
- miniconda或anaconda
- API Key，可以从[百炼](https://bailian.console.aliyun.com/)官网注册登录获取

**2. Install Dependencies:**

**Backend:**

```bash
cd backend
pip install .

# 以下可以不用，如果运行时发现缺失包，可以执行补充
pip install langgraph>=0.2.6
pip install langchain>=0.3.19
pip install openai
pip install python-dotenv>=1.0.1
pip install langgraph-sdk>=0.1.57
pip install langgraph-cli
pip install langgraph-api
pip install fastapi
```

**Frontend:**

```bash
cd frontend
npm install
```

**3. 数据库初始化（首次启动前必做）：**

后端依赖同一 PostgreSQL 实例上的**两个数据库**（在 `backend/.env` 中配置）：

| 环境变量 | 用途 | 缺失后果 |
|---|---|---|
| `DATABASE_URL` | 业务库（tenants/users/conversations/messages） | 历史/认证功能不可用 |
| `DATABASE_CHECK_POINT_URL` | LangGraph checkpoint 库（独立数据库，如 `deepresearch_cp_v1`） | **服务启动即失败（硬失败）** |

`DATABASE_CHECK_POINT_URL` 兼容 SQLAlchemy 方言前缀（`postgresql+asyncpg://` 会自动归一化）；密码含特殊字符须百分号编码（如 `pgdr#123` 写作 `pgdr%23123`）。

一条命令完成全部初始化（业务建表/种子 + checkpoint 建库建表，幂等可重复执行）：

```bash
cd backend && python -m agent.db.init_db
```

账号无 CREATEDB 权限时脚本会报错并给出手工命令，此时请管理员先手工建 checkpoint 库再重跑：

```bash
createdb -h 127.0.0.1 -p 5432 -U <管理员> -O <应用账号> deepresearch_cp_v1
# 或 SQL: CREATE DATABASE deepresearch_cp_v1 OWNER <应用账号>;
# Docker 部署示例: docker exec <pg容器> psql -U <超级用户> -d postgres \
#   -c "CREATE DATABASE deepresearch_cp_v1 OWNER <应用账号>"
```

（checkpoint 数据表无需手工创建：服务启动与 init_db 都会幂等执行官方 `setup()` 建表。）

**4. Run Development Servers:**
配置好相关的APIKey（可写入 `backend/.env`，或在进程中显式导出；显式环境变量优先于 `.env`）后，在仓库根目录运行以下命令启动后端服务：
```bash
python backend/run.py
```
Python 入口默认监听 `127.0.0.1:2024`（可用 `HOST`/`PORT` 环境变量覆盖）：导入应用前自动加载 `backend/.env`、把 `backend/src` 加入模块搜索路径，并以 `reload=False` 启动应用。Windows 下也可执行 `run_backend.bat`，Mac/Linux 下可执行 `sh run_backend.sh`，两个脚本都会定位 `backend/` 后执行 `python run.py`。

运行以下命令启动前端服务
```bash
run_fontend.bat
```
MAC（linux）下可以参考run.sh，run.sh属于整体的运行和部署脚本
```bash
sh run.sh
```

**PyCharm Run/Debug Configuration**（后端断点调试，与命令行启动共用同一入口）：

| 配置项 | 值 |
|---|---|
| Run kind | Python（Script path 模式，而非 Module name） |
| Script path | `<仓库根>/backend/run.py` |
| Interpreter | `backend/.venv` 的 Python 解释器（或自己的 conda 环境） |
| Working directory | `<仓库根>/backend`（脚本也会自动 chdir，填仓库根亦可） |
| 环境变量 | 无需手动配置：脚本在导入应用前自动加载 `backend/.env`，PyCharm/进程显式设置的环境变量优先于 `.env`；按需追加 `HOST`/`PORT` |
| PYTHONPATH | 无需配置：脚本自动把 `backend/src` 加入 `sys.path` |

以 Debug 方式启动后，可直接在 `app.py` 路由、worker 与图节点命中断点：入口固定 `reload=False`，不会派生使断点失效的热重载子进程。需要热重载时继续使用 `run_uvicorn_backend.bat` 或 `uvicorn agent.app:app --reload`。

**5. 启动后的接口**

默认通过 Python 入口（`python backend/run.py`）启动，此时后端仅提供自定义 FastAPI 应用的路由：

1. API: http://127.0.0.1:2024  
用途：后端服务的根地址  
功能：提供登录认证、`/api/whoami`、`/api/models`（获取模型列表）、`/api/conversations`（会话历史）、`/api/research`（研究任务提交）与 SSE 事件流等自定义端点；研究任务由同进程 worker 执行 Agent 工作流（graph.py 定义的研究流程）

> **Python 入口的差异**：不提供 LangGraph Platform 自动生成的 `/threads`、`/runs`、`/assistants` 端点（登录后请求这些路径返回 404；未登录时由既有认证中间件先行拦截返回 401），也不提供 LangSmith Studio；FastAPI 应用以 `docs_url=None` 创建，`/docs` 同样不可用；前端已废弃的 `useStream` fallback 通道在该入口下不可用（主流程 `/api/research` + SSE 不受影响）。

需要 Platform 端点或 Studio 可视化调试时，仍可选用 LangGraph CLI（`backend/langgraph.json` 保留）：执行 `cd backend && langgraph dev` 后，后端服务在启动时会提供三个访问链接：
1. API: http://127.0.0.1:2024  
用途：LangGraph 后端服务的根地址  
功能：提供所有 LangGraph 自动生成的标准端点（如 /runs/stream、/threads 等）、处理前端的流式通信请求、执行 Agent 工作流（graph.py 定义的研究流程）、包含自定义的 /api/models 接口（获取模型列表），前端应用通过 LangGraph SDK 调用

2. Studio UI: https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024  
用途：LangSmith Studio 可视化调试界面  
功能：  
📊 可视化监控：实时查看 Agent 的执行流程和状态  
🔍 调试工具：追踪每个节点（generate_search、web_search、critique、final_answer）的执行情况  
📝 日志查看：查看每次运行的详细日志和中间结果  
🎯 性能分析：分析各阶段的耗时和 token 使用情况  
💾 历史记录：保存和回放历史运行记录  
开发者用于调试和优化 Agent

3. API Docs: http://127.0.0.1:2024/docs  
用途：FastAPI 自动生成的 Swagger UI 文档  
功能：  
📖 API 文档：展示所有可用的 API 端点及其参数  
🧪 在线测试：可以直接在浏览器中测试 API 接口  
📋 Schema 查看：查看请求/响应的数据结构定义  

**4. 基础版参考查询请求**
```bash
DeepSeek资深研究员陈德里近日在社交媒体发布信息证实：DeepSeek正在组织一个新的Harness团队做Harness方向的产品和研究，并直言：简单来说就是对标Claude Code，做DeepSeek Code Harness。如何评价DeepSeek成立Harness团队？
```

```bash
规范驱动开发SDD和AGENTS.md的关系是什么？
```

```bash
目前AICoding的工具有Claude Code（以及Claude Code插件）、Codex、Curosr、Trae、CodeBuddy、Qoder、通义灵码插件等等。现在请仔细分析这些工具，给出一份详细的报告
```
**5. 电商版参考查询请求:**
```bash
制作一份荔枝产品电商行业市场洞察报告
```

## 会话历史 API

历史会话的查询与管理接口（后端 `agent/history/`，只读路径）。三个端点均由认证中间件（AuthMiddleware）保护：需携带登录后的 `session_id` Cookie，未登录返回 401。

**统一 404 语义**：会话不存在、或会话不属于当前登录用户，一律返回 `404 {"error": "会话不存在"}`——两种情况响应完全一致、不可区分（防枚举探测）。

**时间戳格式**：所有 `created_at` / `updated_at` 为 ISO 8601 字符串（应用层写 UTC，PostgreSQL 下带 `+00:00` 偏移）。

### 1. 会话列表

```
GET /api/conversations?limit=50&offset=0
```

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `limit` | int | 50 | 每页条数；上限 100，超出钳到 100（不报错）；小于 1 钳到 1 |
| `offset` | int | 0 | 跳过的条数；负数钳到 0 |

仅返回本人会话，按 `updated_at` 倒序（并列时按 `thread_id` 升序）；`total` 为本人会话全量数（与分页无关）；`message_count` 为该会话消息条数。

响应示例（200）：

```json
{
  "total": 2,
  "items": [
    {
      "thread_id": "6f1e8c2a-9b7d-4e51-8a3f-2c7d9e0b1a44",
      "title": "分析AI芯片市场趋势",
      "status": "completed",
      "reasoning_model": "qwen-plus-latest",
      "message_count": 4,
      "created_at": "2026-12-20T09:30:00+00:00",
      "updated_at": "2026-12-20T09:41:12+00:00"
    }
  ]
}
```

`status` 四态：`running`（执行中）/ `paused`（等待计划确认）/ `completed`（已产出最终报告）/ `failed`（执行出错）。

### 2. 历史消息

```
GET /api/conversations/{thread_id}/messages
```

返回会话摘要与全部消息，消息按会话内序号 `seq` 升序。`type` 由存储的 role 直出（`human` / `ai`）；`client_id` 为消息在产生侧的稳定标识（human=前端计数器 id，ai=checkpoint 消息 id）；`metadata` 为元数据列内容原样透出（human 消息通常为 `null`；plan 消息形如 `{"kind": "plan"}`；最终报告含 `kind/sources/model/elapsed_ms/sources_count`）。

响应示例（200）：

```json
{
  "thread_id": "6f1e8c2a-9b7d-4e51-8a3f-2c7d9e0b1a44",
  "conversation": {
    "title": "分析AI芯片市场趋势",
    "status": "completed",
    "reasoning_model": "qwen-plus-latest",
    "created_at": "2026-12-20T09:30:00+00:00",
    "updated_at": "2026-12-20T09:41:12+00:00"
  },
  "messages": [
    {
      "id": "0b7f…uuid",
      "client_id": "1",
      "type": "human",
      "content": "分析AI芯片市场趋势",
      "seq": 1,
      "created_at": "2026-12-20T09:30:00+00:00",
      "metadata": null
    },
    {
      "id": "9c2a…uuid",
      "client_id": "lc-run--xxx-0",
      "type": "ai",
      "content": "# AI芯片市场研究报告……",
      "seq": 2,
      "created_at": "2026-12-20T09:41:12+00:00",
      "metadata": {
        "kind": "final",
        "sources": [{"url": "https://example.com/1", "title": "来源1"}],
        "model": "qwen-plus-latest",
        "elapsed_ms": 672341,
        "sources_count": 1
      }
    }
  ]
}
```

会话不存在或非本人：`404 {"error": "会话不存在"}`。

### 3. 删除会话

```
DELETE /api/conversations/{thread_id}
```

删除本人会话，其全部消息靠外键 `ON DELETE CASCADE` 级联删除。对进行中（`running`）会话的删除同样允许：删除立即生效，任务完成时执行端落库跳过（仅告警），进行中的事件流直播不受影响。

响应示例（200）：

```json
{"deleted": true, "thread_id": "6f1e8c2a-9b7d-4e51-8a3f-2c7d9e0b1a44"}
```

会话不存在或非本人：`404 {"error": "会话不存在"}`。

> **注意**：删除会话不会清理其 checkpoint（会话执行态快照，存于 PostgreSQL checkpoint 库），checkpoint 长期保留（容量清理独立跟踪，见 ADR-014）；删除后同一 `thread_id` 不再可寻址，残留快照无副作用。