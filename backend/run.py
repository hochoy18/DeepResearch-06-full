"""DeepResearch 后端 Python 启动入口（设计 D1/D2/D3）.

定位 backend/ 目录并准备 cwd、sys.path 与 .env，然后通过 uvicorn 启动
agent.app:app。默认监听 127.0.0.1:2024，可用 HOST/PORT 环境变量覆盖；
固定 reload=False，保证 PyCharm Debugger 能直接附加到本进程命中断点。

用法：在仓库根目录执行 `python backend/run.py`，或在 backend/ 下执行
`python run.py`；需要 LangGraph Platform 端点/Studio 时仍可选用 `langgraph dev`。
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent


def main() -> None:
    """准备运行环境后启动服务；步骤顺序固定，见设计 D2."""
    # 1. 切换工作目录到 backend/，使 logs/ 等相对路径与既有启动方式一致
    os.chdir(BACKEND_DIR)

    # 2. 将 backend/src 插到模块搜索路径最前，不依赖 editable 安装或 PYTHONPATH，
    #    也避免被 sys.path 上更靠前的同名模块遮蔽（设计 D2：无条件 insert(0)）
    sys.path.insert(0, str(BACKEND_DIR / "src"))

    # 3. 先于任何 agent 模块导入加载 .env；override 默认 False，
    #    保证进程/PyCharm 中显式设置的环境变量优先于 .env
    load_dotenv(BACKEND_DIR / ".env")

    # 4. 导入放在 main() 内：模块顶层无启动副作用，便于测试 monkeypatch
    import uvicorn

    from agent.app import app

    # 5. reload=False：热重载会派生 reloader 子进程，调试器无法命中其中断点；
    #    需要热重载时继续使用 run_uvicorn_backend.bat 或 uvicorn ... --reload
    uvicorn.run(
        app,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "2024")),
        reload=False,
    )


if __name__ == "__main__":
    main()
