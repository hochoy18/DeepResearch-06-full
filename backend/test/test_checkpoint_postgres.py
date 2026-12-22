"""PostgreSQL checkpoint 集成测试（门控：DATABASE_CHECK_POINT_URL）。

spec: checkpoint-storage「按 thread_id 续接与状态读回」「启动期初始化与失败语义」。

未配置 DATABASE_CHECK_POINT_URL（含 backend/.env）时整文件 skip，CI 无 PG 不红。
thread_id 统一使用 pytest-checkpoint-{uuid} 前缀，teardown 经 adelete_thread
清理，不污染开发库（design D10）。

迷你图刻意复刻生产 HITL 语义（ADR-002/008）：
  START → plan → 条件路由 ─ confirmed → research(子图) → END
                          └ 未确认   → awaiting（死端节点，图自然结束）
同 thread_id 二次 astream 从 checkpoint 续接。与生产 generate_plan 一致：
恢复时 plan 节点函数会被重新调度，但因状态中 planned=True 提前返回 {}，
计划工作（生产中为 LLM 调用）不重跑——断言的是"工作不重做 + 状态读回"。
"""

import os
import uuid
from typing import Annotated, TypedDict

import pytest
import pytest_asyncio
from dotenv import load_dotenv

load_dotenv()  # 本地跑测试时读取 backend/.env；不覆盖已存在的进程环境变量

_HAS_PG = bool(os.getenv("DATABASE_CHECK_POINT_URL", "").strip())

pytestmark = pytest.mark.skipif(
    not _HAS_PG,
    reason="未配置 DATABASE_CHECK_POINT_URL，跳过 PostgreSQL checkpoint 集成测试",
)

# 迷你图导入同样门控：无 PG 环境不收集（避免依赖缺失时误报）
if _HAS_PG:
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages


def _new_thread_id() -> str:
    return f"pytest-checkpoint-{uuid.uuid4()}"


if _HAS_PG:

    class MiniState(TypedDict):
        messages: Annotated[list, add_messages]
        confirmed: bool
        planned: bool

    def _build_mini_graph(checkpointer, counters: dict):
        """构建带子图与死端节点的迷你研究图，counters 记录各节点执行次数。"""

        async def plan_node(state: MiniState):
            # 镜像生产 generate_plan：plan_status != unconfirmed 时提前返回
            counters["plan_entry"] += 1
            if state.get("planned"):
                return {}
            counters["plan_work"] += 1
            return {
                "messages": [AIMessage(content="研究计划草案", id="ai-plan-001")],
                "planned": True,
            }

        async def awaiting_node(state: MiniState):
            counters["awaiting"] += 1
            return {"messages": [AIMessage(content="等待计划确认", id="ai-await-001")]}

        # 子图：模拟 research_agent 内部节点（生产以 subgraphs=True 流式消费）
        sub = StateGraph(MiniState)

        async def web_search_node(state: MiniState):
            counters["research"] += 1
            return {
                "messages": [AIMessage(content="最终研究报告", id="ai-final-001")]
            }

        sub.add_node("web_search", web_search_node)
        sub.add_edge(START, "web_search")
        sub.add_edge("web_search", END)

        graph = StateGraph(MiniState)
        graph.add_node("plan", plan_node)
        graph.add_node("awaiting", awaiting_node)
        graph.add_node("research", sub.compile())
        graph.add_edge(START, "plan")
        graph.add_conditional_edges(
            "plan",
            lambda s: "research" if s.get("confirmed") else "awaiting",
            ["research", "awaiting"],
        )
        graph.add_edge("research", END)
        graph.add_edge("awaiting", END)
        return graph.compile(checkpointer=checkpointer)


@pytest_asyncio.fixture
async def checkpointer():
    """初始化 checkpoint 单例（建池 + setup() 幂等建表），teardown 释放。"""
    from agent.db.checkpoint_db import (
        close_checkpointer,
        get_checkpointer,
        init_checkpointer,
    )

    await init_checkpointer()
    yield get_checkpointer()
    await close_checkpointer()


@pytest.mark.asyncio
async def test_state_readback_ai_message_id(checkpointer):
    """①写入 checkpoint → aget_state 读回，最后一条带 id 的 AI 消息可取（ADR-013 D5 路径）。"""
    thread_id = _new_thread_id()
    counters = {"plan_entry": 0, "plan_work": 0, "awaiting": 0, "research": 0}
    graph = _build_mini_graph(checkpointer, counters)
    config = {"configurable": {"thread_id": thread_id}}
    try:
        await graph.ainvoke(
            {"messages": [HumanMessage(content="研究一下 X", id="hm-1")], "confirmed": True},
            config,
        )
        snapshot = await graph.aget_state(config)
        ai_messages = [
            m
            for m in (snapshot.values or {}).get("messages", [])
            if getattr(m, "type", None) == "ai" and getattr(m, "id", None)
        ]
        assert ai_messages, "checkpoint 状态中应存在带 id 的 AI 消息"
        assert ai_messages[-1].id == "ai-final-001"
    finally:
        await checkpointer.adelete_thread(thread_id)


@pytest.mark.asyncio
async def test_same_thread_resumes_without_rerunning_plan(checkpointer):
    """②HITL 语义：死端结束后同 thread_id 二次 astream 续接，plan 不重跑、子图状态落库。"""
    thread_id = _new_thread_id()
    counters = {"plan_entry": 0, "plan_work": 0, "awaiting": 0, "research": 0}
    graph = _build_mini_graph(checkpointer, counters)
    config = {"configurable": {"thread_id": thread_id}}
    try:
        # 第一轮：未确认 → 停在 awaiting 死端（等价生产的 task_paused）
        async for _ in graph.astream(
            {"messages": [HumanMessage(content="研究一下 Y", id="hm-1")], "confirmed": False},
            config,
            subgraphs=True,
        ):
            pass
        assert counters == {"plan_entry": 1, "plan_work": 1, "awaiting": 1, "research": 0}

        # 第二轮：同 thread_id 确认计划 → 从 checkpoint 续接直达 research 子图
        async for _ in graph.astream(
            {"confirmed": True}, config, subgraphs=True
        ):
            pass
        assert counters["plan_work"] == 1, "续接时计划工作不得重做（生产 LLM 不重调）"
        assert counters["plan_entry"] == 2, "节点函数会被重新调度（与生产 generate_plan 一致）"
        assert counters["research"] == 1, "确认后应进入 research 子图执行"

        snapshot = await graph.aget_state(config)
        contents = [m.content for m in snapshot.values["messages"]]
        assert "研究计划草案" in contents and "等待计划确认" in contents
        assert "最终研究报告" in contents, "两轮消息应在同一 thread 状态中累积"
    finally:
        await checkpointer.adelete_thread(thread_id)


@pytest.mark.asyncio
async def test_delete_thread_clears_state(checkpointer):
    """③adelete_thread 清理后 aget_state 无残留（teardown 清理机制自身有效）。"""
    thread_id = _new_thread_id()
    counters = {"plan_entry": 0, "plan_work": 0, "awaiting": 0, "research": 0}
    graph = _build_mini_graph(checkpointer, counters)
    config = {"configurable": {"thread_id": thread_id}}

    await graph.ainvoke(
        {"messages": [HumanMessage(content="研究一下 Z", id="hm-1")], "confirmed": True},
        config,
    )
    assert (await graph.aget_state(config)).values

    await checkpointer.adelete_thread(thread_id)
    snapshot = await graph.aget_state(config)
    assert not snapshot.values, "删除 thread 后状态应为空"
