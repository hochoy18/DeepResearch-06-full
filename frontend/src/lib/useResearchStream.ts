// 基于 SSE 的研究流 hook
// 与 @langchain/langgraph-sdk 的 useStream 并存，用于异步任务场景
// 支持：提交研究 / 历史会话加载（D10）/ 进行中会话重连续播（D11）/ 清空重开

import { useState, useRef, useCallback } from "react";
import type { ConversationDetail } from "./conversations";

const API_BASE_URL = "";

interface ResearchEvent {
  generate_plan?: { plan: string };
  generate_query?: { search_query: string[] };
  web_research?: { sources_gathered: any[] };
  reflection?: any;
  finalize_answer?: any;
  /** 旧格式为 true；后端扩展后可能为携带消息 id 的对象（字段可能缺失） */
  task_paused?: any;
  token?: { text: string; node: string };
  error?: string;
}

/** hook 内统一消息结构（历史加载与 SSE 实时产生共用） */
export interface StreamMessage {
  type: string;
  content: string;
  id: string;
  /** 扩展元数据（最终报告 sources/model/elapsed_ms 或 plan 标记等），无则为 null */
  metadata?: Record<string, any> | null;
}

interface UseResearchStreamReturn {
  events: ResearchEvent[];
  messages: StreamMessage[];
  isLoading: boolean;
  /** 当前正在流式输出的节点名称（null 表示非流式状态） */
  streamingNode: string | null;
  /** 当前节点已流式输出的累计文本 */
  streamingContent: string;
  /** 当前会话标识（thread_id，与 taskIdRef 同步；"" 表示尚无会话） */
  currentThreadId: string;
  submit: (input: string, effort: string, model: string, extra?: { plan?: string; planStatus?: string }) => Promise<void>;
  stop: () => void;
  /** 加载历史会话：恢复 messages/会话标识/消息计数器，带竞态守卫（D10） */
  loadConversation: (detail: ConversationDetail) => void;
  /** 清空会话状态回到欢迎屏，下次提交生成新会话 */
  resetConversation: () => void;
  /** 重连进行中会话的事件流续播：仅挂 EventSource，不 POST（D11） */
  reconnectStream: (threadId: string) => void;
}

/** 从 task_paused 事件宽松提取消息 id/content/metadata（兼容对象形态与顶层字段） */
function extractPausedExtras(raw: any): {
  id: string | null;
  metadata: Record<string, any> | null;
  content: string | null;
} {
  const tp = raw?.task_paused;
  const container = tp && typeof tp === "object" ? tp : {};
  const messages = Array.isArray(container.messages)
    ? container.messages
    : Array.isArray(raw?.messages)
      ? raw.messages
      : [];
  const msg = messages[0];
  return {
    id: msg?.id || container.id || raw?.message_id || raw?.id || null,
    metadata: msg?.metadata ?? container.metadata ?? raw?.metadata ?? null,
    content: typeof msg?.content === "string" ? msg.content : null,
  };
}

export function useResearchStream(): UseResearchStreamReturn {
  const [events, setEvents] = useState<ResearchEvent[]>([]);
  const [messages, setMessages] = useState<StreamMessage[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [streamingNode, setStreamingNode] = useState<string | null>(null);
  const [streamingContent, setStreamingContent] = useState("");
  const [currentThreadId, setCurrentThreadId] = useState("");
  const eventSourceRef = useRef<EventSource | null>(null);
  const messageIdCounter = useRef(0);
  const planRef = useRef("");  // 缓存 generate_plan 中的计划内容
  const taskIdRef = useRef<string>("");  // 保存首次任务响应的 task_id，后续提交复用
  /** messages 的同步镜像：供 submit 闭包与终态去重读取最新值（避免 stale closure） */
  const messagesRef = useRef<StreamMessage[]>([]);
  /** loadConversation 竞态守卫序号：连续调用只认最后一次（D10） */
  const loadSeqRef = useRef(0);

  // 流式状态 refs（避免闭包过期问题）
  const streamingNodeRef = useRef<string | null>(null);
  const streamingContentRef = useRef("");

  /** 重置流式状态 */
  const _resetStreaming = useCallback(() => {
    streamingNodeRef.current = null;
    streamingContentRef.current = "";
    setStreamingNode(null);
    setStreamingContent("");
  }, []);

  /** messages 唯一写入口：ref 镜像与 state 同步更新 */
  const applyMessages = useCallback((next: StreamMessage[]) => {
    messagesRef.current = next;
    setMessages(next);
  }, []);

  /** thread_id 双写：ref 供提交闭包复用，state 供 App 感知（触发侧栏刷新等） */
  const setThreadId = useCallback((threadId: string) => {
    taskIdRef.current = threadId;
    setCurrentThreadId(threadId);
  }, []);

  /** 关闭当前 EventSource */
  const closeEventSource = useCallback(() => {
    eventSourceRef.current?.close();
    eventSourceRef.current = null;
  }, []);

  /**
   * 按 id 去重写入消息（D11 回放去重）：
   * id 已存在 → 原位替换（incoming metadata 为 null 时保留原有），返回 true；
   * 不存在 → 追加，返回 false。返回值用于识别「陈旧轮次回放」。
   */
  const upsertMessageById = useCallback((msg: StreamMessage): boolean => {
    const prev = messagesRef.current;
    const idx = prev.findIndex(m => m.id === msg.id);
    if (idx === -1) {
      applyMessages([...prev, msg]);
      return false;
    }
    const next = [...prev];
    next[idx] = { ...msg, metadata: msg.metadata ?? next[idx].metadata ?? null };
    applyMessages(next);
    return true;
  }, [applyMessages]);

  /**
   * SSE 事件统一处理入口（submit 与 reconnectStream 共用，D11）。
   * raw 为解析后的事件对象。
   */
  const handleStreamEvent = useCallback((raw: any) => {
    // ── 处理 token 流式事件 ──────────────────────────
    if (raw.token) {
      const { text, node } = raw.token as { text: string; node: string };
      if (node !== streamingNodeRef.current) {
        // 新节点开始流式
        streamingNodeRef.current = node;
        streamingContentRef.current = text;
        setStreamingNode(node);
        setStreamingContent(text);
      } else {
        // 同一节点继续追加
        streamingContentRef.current += text;
        setStreamingContent(prev => prev + text);
      }
      return; // token 事件不需要进一步处理
    }

    const event: ResearchEvent = raw;

    if (event.error) {
      setIsLoading(false);
      setEvents(prev => [...prev, event]);
      _resetStreaming();
      closeEventSource();
      return;
    }

    setEvents(prev => [...prev, event]);

    // 节点完成事件到达 → 清空对应节点的流式 buffer
    if (event.generate_plan) {
      planRef.current = event.generate_plan.plan || "";
      if (streamingNodeRef.current === "generate_plan") {
        _resetStreaming();
      }
    }

    // finalize_answer 终态（事件可能携带后端扩展的 messages[0].id 与 metadata，可能缺失）
    if (event.finalize_answer) {
      // 使用后端 Post.extract_pattern 清洗后的内容（不含 markdown fence）
      const fm = (event.finalize_answer as any)?.messages?.[0];
      const finalContent: string = fm?.content || "";
      const id: string = fm?.id || String(++messageIdCounter.current);
      const existed = upsertMessageById({
        type: "ai",
        content: finalContent,
        id,
        metadata: fm?.metadata ?? null,
      });
      if (!existed) {
        // 全新终态消息 → 本轮结束
        setIsLoading(false);
        _resetStreaming();
        closeEventSource();
      }
      // existed=true：重连回放的陈旧终态（id 已落库/已在列表），
      // 气泡已按 id 替换去重，不再触发终态副作用（D11）
      return;
    }

    // task_paused 终态（等待 Plan 确认，后续继续用本 hook 提交确认）
    if (event.task_paused) {
      // 优先取缓存的 generate_plan；回放中 generate_plan 可能已被 maxlen 裁剪，
      // 此时回退到 task_paused 事件携带的 plan 内容（m1），再回退到已有气泡
      const { id: pausedId, metadata, content: pausedContent } = extractPausedExtras(raw);
      const id: string = pausedId || String(++messageIdCounter.current);
      const existing = messagesRef.current.find(m => m.id === id);
      const planContent = planRef.current || pausedContent || existing?.content || "";
      const existed = upsertMessageById({
        type: "ai",
        content: planContent,
        id,
        metadata: metadata ?? existing?.metadata ?? null,
      });
      if (!existed) {
        setIsLoading(false);
        _resetStreaming();
        closeEventSource();
      }
      return;
    }
  }, [_resetStreaming, closeEventSource, upsertMessageById]);

  /** 建立 EventSource 并挂载共享处理器（submit 与 reconnectStream 共用接线） */
  const openEventSource = useCallback((url: string) => {
    const es = new EventSource(url);
    eventSourceRef.current = es;

    es.onmessage = (e) => {
      try {
        handleStreamEvent(JSON.parse(e.data));
      } catch {
        // 忽略解析错误
      }
    };

    es.onerror = () => {
      setIsLoading(false);
      _resetStreaming();
      closeEventSource();
    };
  }, [handleStreamEvent, _resetStreaming, closeEventSource]);

  const submit = useCallback(
    async (input: string, effort: string, model: string, extra?: { plan?: string; planStatus?: string }) => {
      if (!input.trim()) return;

      // 停止之前的连接
      stop();

      setIsLoading(true);
      setEvents([]);
      planRef.current = "";
      _resetStreaming();

      // 首次提交时清空会话标识，让后端生成新 task_id
      const isFirstSubmit = messagesRef.current.length === 0;
      if (isFirstSubmit) {
        setThreadId("");
      }

      const humanMsg: StreamMessage = {
        type: "human",
        content: input,
        id: String(++messageIdCounter.current),
      };
      applyMessages([...messagesRef.current, humanMsg]);

      let initial_search_query_count: number;
      let max_research_loops: number;
      switch (effort) {
        case "low":
          initial_search_query_count = 1;
          max_research_loops = 1;
          break;
        case "medium":
        default:
          initial_search_query_count = 3;
          max_research_loops = 3;
          break;
        case "high":
          initial_search_query_count = 5;
          max_research_loops = 10;
          break;
      }

      try {
        // 构建请求体（包含完整对话历史和 plan 状态；剥离 metadata 字段减重）
        const body: any = {
          messages: [...messagesRef.current].map(m => ({
            type: m.type,
            content: m.content,
            id: m.id,
          })),
          initial_search_query_count,
          max_research_loops,
          reasoning_model: model,
        };
        if (extra?.plan || extra?.planStatus) {
          if (extra.plan) body.plan = extra.plan;
          body.plan_status = extra.planStatus || "confirmed";
        }
        // 后续提交回传同一个 task_id，使后端复用 LangGraph checkpoint
        if (taskIdRef.current) {
          body.task_id = taskIdRef.current;
        }

        // 1. 提交任务，立即拿到 task_id
        const res = await fetch(`${API_BASE_URL}/api/research`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify(body),
        });

        if (!res.ok) {
          const err = await res.json();
          throw new Error(err.error || `HTTP ${res.status}`);
        }

        const { stream_url, task_id } = await res.json();

        // 保存 task_id 供后续提交复用（ref + state 双写）
        if (task_id) {
          setThreadId(task_id);
        }

        // 2. 建立 SSE 连接接收事件
        openEventSource(`${API_BASE_URL}${stream_url}`);
      } catch (err: any) {
        setIsLoading(false);
        _resetStreaming();
        setEvents(prev => [
          ...prev,
          { error: err.message || "提交失败" } as ResearchEvent,
        ]);
      }
    },
    [_resetStreaming, applyMessages, setThreadId, openEventSource]
  );

  const stop = useCallback(() => {
    closeEventSource();
    setIsLoading(false);
    _resetStreaming();
  }, [_resetStreaming, closeEventSource]);

  /**
   * 加载历史会话（D10）：
   * stop → 恢复 messages（渲染 id 取 client_id || id）→ 恢复会话标识 →
   * 计数器恢复为「可解析为数字的 client_id 最大值 + 1」（新消息 id 不与已落库历史碰撞）→ 清 events。
   * loadSeqRef 竞态守卫：连续调用只认最后一次（App 层另有 fetch 前的序列守卫）。
   */
  const loadConversation = useCallback((detail: ConversationDetail) => {
    const seq = ++loadSeqRef.current;

    stop();

    const loaded: StreamMessage[] = detail.messages.map(m => ({
      type: m.type,
      content: m.content,
      // 渲染/去重 id 优先取 client_id：与 SSE 事件携带的 D5 消息 id 天然对齐
      id: m.client_id || m.id,
      metadata: m.metadata ?? null,
    }));

    // 计数器恢复：已加载消息中可解析为数字的 client_id 最大值 + 1
    let maxNumericClientId = 0;
    for (const m of detail.messages) {
      if (!m.client_id) continue;
      const n = Number(m.client_id);
      if (Number.isInteger(n) && n > maxNumericClientId) {
        maxNumericClientId = n;
      }
    }

    if (seq !== loadSeqRef.current) return; // 已有更新的加载发起，放弃本次结果

    messageIdCounter.current = maxNumericClientId + 1;
    setThreadId(detail.thread_id);
    applyMessages(loaded);
    setEvents([]);
    planRef.current = "";
  }, [stop, setThreadId, applyMessages]);

  /** 清空会话状态：下次提交生成新会话（回欢迎屏） */
  const resetConversation = useCallback(() => {
    stop();
    applyMessages([]);
    setEvents([]);
    setThreadId("");
    messageIdCounter.current = 0;
    planRef.current = "";
  }, [stop, applyMessages, setThreadId]);

  /**
   * 重连进行中会话的事件流续播（D11）：仅建 EventSource 挂 handleStreamEvent，不 POST。
   * 服务端从 0 回放整个事件流，终态事件按消息 id 去重（已存在则替换不追加）。
   */
  const reconnectStream = useCallback((threadId: string) => {
    if (!threadId) return;
    stop();
    setIsLoading(true);
    setEvents([]);
    planRef.current = "";
    _resetStreaming();
    setThreadId(threadId);
    openEventSource(`${API_BASE_URL}/api/research/${encodeURIComponent(threadId)}/stream`);
  }, [stop, _resetStreaming, setThreadId, openEventSource]);

  return {
    events,
    messages,
    isLoading,
    streamingNode,
    streamingContent,
    currentThreadId,
    submit,
    stop,
    loadConversation,
    resetConversation,
    reconnectStream,
  };
}
