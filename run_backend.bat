:: set APP_TOKEN=你的LLM API Key
:: set LLM_BASE_URL=你的LLM服务URL

:: set MCP_APP_ID=你的MCP工具ID
:: 明确禁用 LangSmith/LangChain 追踪
@REM set LANGCHAIN_TRACING_V2=false
@REM set LANGCHAIN_ENDPOINT=
@REM set LANGCHAIN_API_KEY=
@REM set LANGCHAIN_PROJECT=
:: LANGSMITH_API_KEY=你的LangSmith API
:: 说明：以上变量也可写入 backend\.env；backend\run.py 会在导入应用前加载，
::      进程显式设置的环境变量优先于 .env。可选 HOST/PORT 覆盖监听地址（默认 127.0.0.1:2024）。

cd /d "%~dp0backend"
pip install -e .
python run.py
