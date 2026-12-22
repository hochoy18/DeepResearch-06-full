"""会话历史查询 API（只读路径）.

导出 router 供 app.py 挂载（3.2 路由注册由集成阶段统一做）。
"""
from agent.history.routes import router

__all__ = ["router"]
