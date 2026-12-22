"""Tests for task_queue — Redis Streams 任务队列模块.

测试覆盖：
  - 导入验证（无导入错误）
  - enqueue_task 入队逻辑（mock Redis）
  - read_task_events 事件读取（mock Redis）
  - 终止事件检测（error / finalize_answer / task_paused）
  - worker 持久化（_process_one_task：finalize / plan 暂停 / 失败状态流转，tasks 2.6）
"""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ═══════════════════════════════════════════════════════════════════════
# 导入验证
# ═══════════════════════════════════════════════════════════════════════

class TestTaskQueueImport:
    def test_import_succeeds(self):
        """验证 task_queue 模块可以正常导入。"""
        from agent.task_queue import (
            enqueue_task,
            start_worker,
            read_task_events,
            TASK_STREAM,
            EVENT_STREAM_PREFIX,
            CONSUMER_GROUP,
        )
        assert TASK_STREAM == "research:tasks"
        assert EVENT_STREAM_PREFIX == "research:events"
        assert CONSUMER_GROUP == "research-workers"


# ═══════════════════════════════════════════════════════════════════════
# enqueue_task 测试
# ═══════════════════════════════════════════════════════════════════════

class TestEnqueueTask:
    @pytest.mark.asyncio
    async def test_enqueue_returns_task_id(self):
        """验证入队返回有效的 task_id。"""
        from agent.task_queue import enqueue_task, _get_redis

        mock_redis = MagicMock()
        mock_redis.xadd = AsyncMock()

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            task_id = await enqueue_task(
                messages=[{"type": "human", "content": "测试"}],
                initial_search_query_count=2,
                max_research_loops=2,
                reasoning_model="test-model",
            )

        # 验证返回的是有效的 UUID 格式
        assert isinstance(task_id, str)
        assert len(task_id) == 36  # UUID 标准长度

    @pytest.mark.asyncio
    async def test_enqueue_calls_xadd_with_payload(self):
        """验证入队时正确调用 Redis XADD。"""
        from agent.task_queue import enqueue_task, _get_redis, TASK_STREAM

        mock_redis = MagicMock()
        mock_redis.xadd = AsyncMock()

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            await enqueue_task(
                messages=[{"type": "human", "content": "分析AI芯片"}],
                initial_search_query_count=3,
                max_research_loops=5,
                reasoning_model="qwen-test",
            )

        # 验证 xadd 被调用
        mock_redis.xadd.assert_called_once()
        call_args = mock_redis.xadd.call_args
        # xadd(stream_name, {"task": payload}, maxlen=...)
        # call_args = ((stream_name, {"task": payload}), {"maxlen": ...})
        assert call_args[0][0] == TASK_STREAM
        payload = json.loads(call_args[0][1]["task"])
        assert payload["initial_search_query_count"] == 3
        assert payload["max_research_loops"] == 5
        assert payload["reasoning_model"] == "qwen-test"
        assert "task_id" in payload

    @pytest.mark.asyncio
    async def test_reused_task_id_clears_stale_event_stream_before_xadd(self):
        """复用 task_id 提交新一轮前必须清空旧事件流，避免 SSE 从 0 回放陈始终态。

        场景：Plan 确认 / 追问 / failed 会话重新提问都以同一 task_id 提交，
        服务端 SSE 从 "0" 回放并以首个终态事件（finalize_answer/task_paused/error）
        结束；若不清空，会立即回放上一轮终态并关闭连接，新一轮流无法送达。
        """
        from agent.task_queue import enqueue_task, EVENT_STREAM_PREFIX, TASK_STREAM

        calls = []
        mock_redis = MagicMock()

        async def fake_delete(key):
            calls.append(("delete", key))
            return 1

        async def fake_xadd(stream, fields, **kwargs):
            calls.append(("xadd", stream))
            return "1-0"

        mock_redis.delete = AsyncMock(side_effect=fake_delete)
        mock_redis.xadd = AsyncMock(side_effect=fake_xadd)

        reused = "11111111-1111-4111-8111-111111111111"
        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            task_id = await enqueue_task(
                messages=[{"type": "human", "content": "需求确认"}],
                initial_search_query_count=3,
                max_research_loops=3,
                reasoning_model="qwen-test",
                plan_status="confirmed",
                plan="旧计划",
                task_id=reused,
            )

        assert task_id == reused
        assert calls == [
            ("delete", f"{EVENT_STREAM_PREFIX}:{reused}"),
            ("xadd", TASK_STREAM),
        ]

    @pytest.mark.asyncio
    async def test_new_task_id_does_not_delete_events(self):
        """新生成 task_id 不应额外执行 DEL。"""
        from agent.task_queue import enqueue_task

        mock_redis = MagicMock()
        mock_redis.delete = AsyncMock()
        mock_redis.xadd = AsyncMock(return_value="1-0")

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            await enqueue_task(
                messages=[{"type": "human", "content": "新问题"}],
                initial_search_query_count=3,
                max_research_loops=3,
                reasoning_model="qwen-test",
            )

        mock_redis.delete.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════
# read_task_events 测试
# ═══════════════════════════════════════════════════════════════════════

class TestReadTaskEvents:
    @pytest.mark.asyncio
    async def test_read_events_yields_from_stream(self):
        """验证从 Stream 读取事件并 yield。"""
        from agent.task_queue import read_task_events, _get_redis

        mock_redis = MagicMock()
        # 模拟一次 xread 返回一个事件
        mock_redis.xread = AsyncMock(return_value=[
            [
                b"research:events:test-id",
                [
                    (b"1234567890-0", {"event": json.dumps({"generate_plan": {"plan": "test plan"}})}),
                ],
            ]
        ])

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            gen = read_task_events("test-id")
            results = []
            async for event_str in gen:
                results.append(event_str)
                break  # 只取第一个事件

        assert len(results) == 1
        event = json.loads(results[0])
        assert "generate_plan" in event

    @pytest.mark.asyncio
    async def test_error_event_stops_generator(self):
        """验证 error 事件会终止 generator。"""
        from agent.task_queue import read_task_events, _get_redis

        mock_redis = MagicMock()
        mock_redis.xread = AsyncMock(return_value=[
            [
                b"research:events:test-id",
                [
                    (b"1234567890-0", {"event": json.dumps({"error": "测试错误"})}),
                ],
            ]
        ])

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            gen = read_task_events("test-id")
            results = []
            async for event_str in gen:
                results.append(event_str)

        assert len(results) == 1
        event = json.loads(results[0])
        assert event["error"] == "测试错误"

    @pytest.mark.asyncio
    async def test_finalize_answer_stops_generator(self):
        """验证 finalize_answer 事件会终止 generator。"""
        from agent.task_queue import read_task_events, _get_redis

        mock_redis = MagicMock()
        mock_redis.xread = AsyncMock(return_value=[
            [
                b"research:events:test-id",
                [
                    (b"1234567890-0", {"event": json.dumps({"finalize_answer": {"messages": []}})}),
                ],
            ]
        ])

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            gen = read_task_events("test-id")
            results = []
            async for event_str in gen:
                results.append(event_str)

        assert len(results) == 1

    @pytest.mark.asyncio
    async def test_task_paused_stops_generator(self):
        """验证 task_paused 事件会终止 generator。"""
        from agent.task_queue import read_task_events, _get_redis

        mock_redis = MagicMock()
        mock_redis.xread = AsyncMock(return_value=[
            [
                b"research:events:test-id",
                [
                    (b"1234567890-0", {"event": json.dumps({"task_paused": True})}),
                ],
            ]
        ])

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            gen = read_task_events("test-id")
            results = []
            async for event_str in gen:
                results.append(event_str)

        assert len(results) == 1

    @pytest.mark.asyncio
    async def test_non_terminal_events_continue(self):
        """验证非终止事件不会停止 generator（但测试中我们手动 break）。"""
        from agent.task_queue import read_task_events, _get_redis

        call_count = [0]
        mock_redis = MagicMock()

        async def mock_xread(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                return [
                    [
                        b"research:events:test-id",
                        [(b"1234567890-0", {"event": json.dumps({"reflection": {}})})],
                    ]
                ]
            elif call_count[0] == 2:
                # 第二次调用时返回终止事件
                return [
                    [
                        b"research:events:test-id",
                        [(b"1234567890-1", {"event": json.dumps({"finalize_answer": {}})})],
                    ]
                ]
            return None

        mock_redis.xread = mock_xread

        with patch("agent.task_queue._get_redis", return_value=mock_redis):
            gen = read_task_events("test-id")
            results = []
            async for event_str in gen:
                results.append(event_str)

        # 应该收到两个事件：reflection + finalize_answer
        assert len(results) == 2


# ═══════════════════════════════════════════════════════════════════
# _process_one_task worker 持久化测试（tasks 2.6，设计 D3/D4/D5）
# ═══════════════════════════════════════════════════════════════════

def _make_task_payload(task_id="task-persist-001", **overrides):
    """构造 worker 任务负载（与 enqueue_task 的 xadd 结构一致）."""
    payload = {
        "task_id": task_id,
        "messages": [{"type": "human", "content": "分析AI芯片市场趋势", "id": "1"}],
        "initial_search_query_count": 2,
        "max_research_loops": 2,
        "reasoning_model": "qwen-test",
        "plan_status": "confirmed",
        "plan": "",
    }
    payload.update(overrides)
    return payload


def _make_mock_redis(payload):
    """Mock Redis：xreadgroup 返回一条任务，xadd/xack/expire 全为 AsyncMock."""
    r = MagicMock()
    r.xreadgroup = AsyncMock(return_value=[
        [
            b"research:tasks",
            [(b"1700000000000-0", {"task": json.dumps(payload, ensure_ascii=False)})],
        ]
    ])
    r.xadd = AsyncMock()
    r.xack = AsyncMock()
    r.expire = AsyncMock()
    return r


class _FakeGraph:
    """假 LangGraph 编译图.

    astream 回放预置的 (namespace, data) 二元组事件，Exception 条目就地抛出；
    aget_state 返回带 messages 的 snapshot（state_error 非空则抛出，模拟
    checkpoint 缺失/过期）。
    """

    def __init__(self, events, state_messages=None, state_error=None):
        self._events = events
        self._state_messages = state_messages or []
        self._state_error = state_error

    async def astream(self, initial_state, config, subgraphs=True):
        for event in self._events:
            if isinstance(event, Exception):
                raise event
            yield event

    async def aget_state(self, config):
        if self._state_error is not None:
            raise self._state_error
        snapshot = MagicMock()
        snapshot.values = {"messages": self._state_messages}
        return snapshot


def _streamed_events(mock_redis):
    """解析事件流上全部 xadd 的 event JSON，返回 dict 列表."""
    events = []
    for call in mock_redis.xadd.await_args_list:
        events.append(json.loads(call.args[1]["event"]))
    return events


def _install_persistence_mocks(monkeypatch):
    """持久化三函数换为 AsyncMock（task_queue 函数内延迟 import，补丁模块属性即生效）."""
    mocks = {
        "persist_submit": AsyncMock(),
        "persist_ai_message": AsyncMock(return_value=True),
        "mark_conversation_status": AsyncMock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(f"agent.db.persistence.{name}", mock)
    return mocks


class TestProcessOneTaskPersistence:
    """worker 持久化：finalize 落库 / plan 暂停 / 失败状态流转."""

    @pytest.mark.asyncio
    async def test_finalize_persists_and_extends_event(self, monkeypatch):
        """finalize：persist_ai_message 收到 lc id/sources/model/elapsed_ms，且 xadd 事件附 id+metadata."""
        from langchain_core.messages import AIMessage, HumanMessage

        from agent import task_queue

        sources = [
            {"short_url": "https://s.com/0", "value": "https://real.com/1", "label": "Source 1"},
            {"short_url": "https://s.com/1", "value": "https://real.com/2", "label": "Source 2"},
        ]
        report = AIMessage(content="# 最终报告", id="lc-final-001")
        graph = _FakeGraph(
            events=[
                ((), {"write": {"messages": [report], "sources_gathered": sources}}),
            ],
            state_messages=[HumanMessage(content="分析AI芯片市场趋势", id="1"), report],
        )
        mock_redis = _make_mock_redis(_make_task_payload())
        mocks = _install_persistence_mocks(monkeypatch)
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        # ① 落库参数：checkpoint 对齐 id（D5）/ 来源 / 模型 / 耗时
        mocks["persist_ai_message"].assert_awaited_once()
        kwargs = mocks["persist_ai_message"].await_args.kwargs
        assert kwargs["thread_id"] == "task-persist-001"
        assert kwargs["content"] == "# 最终报告"
        assert kwargs["lc_message_id"] == "lc-final-001"
        assert kwargs["kind"] == "final"
        assert kwargs["sources"] == sources
        assert kwargs["model"] == "qwen-test"
        assert isinstance(kwargs["elapsed_ms"], int) and kwargs["elapsed_ms"] >= 0

        # finalize 路径不单独 mark（completed 由 persist_ai_message 置）
        mocks["mark_conversation_status"].assert_not_awaited()

        # ② 先落库后发事件（D3）：扩展版 finalize_answer 附 id + metadata
        events = _streamed_events(mock_redis)
        finalize = [e for e in events if "finalize_answer" in e]
        assert len(finalize) == 1
        msg0 = finalize[0]["finalize_answer"]["messages"][0]
        assert msg0["content"] == "# 最终报告"
        assert msg0["id"] == "lc-final-001"
        assert msg0["metadata"] == {
            "kind": "final",
            "sources": sources,
            "model": "qwen-test",
            "elapsed_ms": kwargs["elapsed_ms"],
            "sources_count": 2,
        }

        # ③ 任务照常 ACK
        mock_redis.xack.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_plan_only_persists_plan_and_marks_paused(self, monkeypatch):
        """仅 generate_plan：plan 落库（kind=plan）+ mark(paused) + task_paused 事件附 id."""
        from langchain_core.messages import AIMessage, HumanMessage

        from agent import task_queue

        plan_text = "# 研究计划\n1. 市场规模\n2. 竞争格局"
        plan_msg = AIMessage(content=plan_text, id="lc-plan-001")
        graph = _FakeGraph(
            events=[
                ((), {"generate_plan": {
                    "messages": [plan_msg],
                    "plan": plan_text,
                    "plan_status": "unconfirmed",
                    "plan_messages": [plan_msg],
                }}),
            ],
            state_messages=[HumanMessage(content="分析AI芯片市场趋势", id="1"), plan_msg],
        )
        mock_redis = _make_mock_redis(_make_task_payload(plan_status="unconfirmed"))
        mocks = _install_persistence_mocks(monkeypatch)
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        # plan 以 ai 消息落库（D4：刷新恢复后确认流程不断链）
        mocks["persist_ai_message"].assert_awaited_once()
        kwargs = mocks["persist_ai_message"].await_args.kwargs
        assert kwargs["thread_id"] == "task-persist-001"
        assert kwargs["kind"] == "plan"
        assert kwargs["content"] == plan_text
        assert kwargs["lc_message_id"] == "lc-plan-001"

        # 会话置 paused
        mocks["mark_conversation_status"].assert_awaited_once_with(
            "task-persist-001", "paused"
        )

        # task_paused 事件附 id（D11：回放按 id 去重）
        events = _streamed_events(mock_redis)
        paused = [e for e in events if "task_paused" in e]
        assert len(paused) == 1
        assert paused[0]["task_paused"] is True
        assert paused[0]["id"] == "lc-plan-001"
        assert paused[0]["messages"][0]["id"] == "lc-plan-001"
        assert paused[0]["messages"][0]["content"] == plan_text
        assert paused[0]["messages"][0]["metadata"] == {"kind": "plan"}

    @pytest.mark.asyncio
    async def test_astream_failure_marks_failed_and_emits_error(self, monkeypatch):
        """图执行抛异常（astream）：mark(failed) + error 事件 + 任务仍 ACK."""
        from agent import task_queue

        graph = _FakeGraph(events=[RuntimeError("LLM 调用超时")])
        mock_redis = _make_mock_redis(_make_task_payload())
        mocks = _install_persistence_mocks(monkeypatch)
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        mocks["mark_conversation_status"].assert_awaited_once_with(
            "task-persist-001", "failed", unless_completed=True
        )
        mocks["persist_ai_message"].assert_not_awaited()
        events = _streamed_events(mock_redis)
        assert any(e.get("error") == "LLM 调用超时" for e in events)
        mock_redis.xack.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_checkpoint_id_failure_falls_back_to_uuid4(self, monkeypatch):
        """aget_state 失败：fallback uuid4 落库并发事件（D5 / spec：检查点标识获取失败）."""
        from langchain_core.messages import AIMessage

        from agent import task_queue

        report = AIMessage(content="# 最终报告", id="lc-final-001")
        graph = _FakeGraph(
            events=[
                ((), {"write": {"messages": [report], "sources_gathered": []}}),
            ],
            state_error=ValueError("checkpoint 不存在"),
        )
        mock_redis = _make_mock_redis(_make_task_payload())
        mocks = _install_persistence_mocks(monkeypatch)
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        # 落库与事件使用同一个 fallback uuid，流程不中断
        mocks["persist_ai_message"].assert_awaited_once()
        lc_id = mocks["persist_ai_message"].await_args.kwargs["lc_message_id"]
        uuid.UUID(lc_id)  # 合法 UUID，不抛
        assert lc_id != "lc-final-001"  # 并非来自（失败的）checkpoint

        events = _streamed_events(mock_redis)
        finalize = [e for e in events if "finalize_answer" in e]
        assert len(finalize) == 1
        assert finalize[0]["finalize_answer"]["messages"][0]["id"] == lc_id

    @pytest.mark.asyncio
    async def test_persist_failure_still_emits_finalize_event(self, monkeypatch):
        """落库返回 False：完成事件照发（D8 / spec：落库失败时事件照发）."""
        from langchain_core.messages import AIMessage

        from agent import task_queue

        report = AIMessage(content="# 最终报告", id="lc-final-001")
        graph = _FakeGraph(
            events=[
                ((), {"write": {"messages": [report], "sources_gathered": []}}),
            ],
            state_messages=[report],
        )
        mock_redis = _make_mock_redis(_make_task_payload())
        mocks = _install_persistence_mocks(monkeypatch)
        mocks["persist_ai_message"].return_value = False
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        events = _streamed_events(mock_redis)
        finalize = [e for e in events if "finalize_answer" in e]
        assert len(finalize) == 1
        assert finalize[0]["finalize_answer"]["messages"][0]["id"] == "lc-final-001"
        mock_redis.xack.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_error_event_xadd_failure_still_marks_failed(self, monkeypatch):
        """错误事件推送失败（Redis 异常）：仍标记 failed 且任务 ACK（m5）."""
        from agent import task_queue

        graph = _FakeGraph(events=[RuntimeError("LLM 调用超时")])
        mock_redis = _make_mock_redis(_make_task_payload())
        mock_redis.xadd = AsyncMock(side_effect=RuntimeError("redis 不可用"))
        mocks = _install_persistence_mocks(monkeypatch)
        monkeypatch.setattr("agent.task_queue._get_graph", AsyncMock(return_value=graph))

        await task_queue._process_one_task(mock_redis)

        mocks["mark_conversation_status"].assert_awaited_once_with(
            "task-persist-001", "failed", unless_completed=True
        )
        mock_redis.xack.assert_awaited_once()
