import { useStream } from "@langchain/langgraph-sdk/react";
import { useResearchStream } from "@/lib/useResearchStream";
import type { Message } from "@langchain/langgraph-sdk";
import { useState, useEffect, useRef, useCallback } from "react";
import { ProcessedEvent } from "@/components/ActivityTimeline";
import { WelcomeScreen } from "@/components/WelcomeScreen";
import { ChatMessagesView } from "@/components/ChatMessagesView";
import { ResearchStreamChatView } from "@/components/ResearchStreamChatView";
import { ConversationSidebar } from "@/components/ConversationSidebar";
import { Button } from "@/components/ui/button";
import {
  fetchConversations,
  fetchConversationMessages,
  deleteConversation,
  type ConversationSummary,
} from "@/lib/conversations";

/** 侧栏分页大小（后端 limit 上限 100） */
const SIDEBAR_PAGE_SIZE = 50;
/** 刷新恢复用的 sessionStorage 键（D13：会话级记忆，不上路由） */
const ACTIVE_THREAD_STORAGE_KEY = "dr_active_thread";

/** 从消息列表挑选计划内容：优先 metadata.kind==="plan" 的历史 plan 消息，回退最后一条 AI 消息 */
function pickPlanContent(
  messages: Array<{ type: string; content: string; metadata?: Record<string, any> | null }>
): string {
  const planMsg = [...messages]
    .reverse()
    .find(m => m.type === "ai" && m.metadata?.kind === "plan");
  if (planMsg) return planMsg.content;
  const lastAiMsg = [...messages].reverse().find(m => m.type === "ai");
  return lastAiMsg?.content || "";
}

export default function App() {
  const [processedEventsTimeline, setProcessedEventsTimeline] = useState<
    ProcessedEvent[]
  >([]);
  const [historicalActivities, setHistoricalActivities] = useState<
    Record<string, ProcessedEvent[]>
  >({});
  const [awaitingPlanConfirmation, setAwaitingPlanConfirmation] = useState("unconfirmed");
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const hasFinalizeEventOccurredRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [savedEffort, setSavedEffort] = useState("medium");
  const [savedModel, setSavedModel] = useState("qwen-plus-latest");

  // ── 会话侧栏 state（tasks 5.2）─────────────────────────────
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationsTotal, setConversationsTotal] = useState(0);
  const [sidebarLoading, setSidebarLoading] = useState(false);
  const [sidebarLoadingMore, setSidebarLoadingMore] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState("");
  /** 当前激活会话状态（历史加载时写入；决定是否允许展示需求确认按钮） */
  const [activeConversationStatus, setActiveConversationStatus] = useState("");
  /** 会话选择竞态守卫：快速连点只认最后一次（与 hook 内 loadSeqRef 双层防护） */
  const selectSeqRef = useRef(0);
  /** researchStream.isLoading 前值：探测 true→false 跳变触发列表刷新 */
  const prevStreamLoadingRef = useRef(false);
  /** 刷新恢复只在 mount 执行一次（StrictMode 双执行保护） */
  const restoredRef = useRef(false);
  /** 已汇入 timeline 的 researchStream.events 数量（防重连回放/重复渲染导致 O(n²) 重复条目） */
  const processedStreamEventsRef = useRef(0);
  const thread = useStream<{
    messages: Message[];
    initial_search_query_count: number;
    max_research_loops: number;
    reasoning_model: string;
    plan_status: string;
  }>({
    apiUrl: "",
    assistantId: "agent",
    messagesKey: "messages",
    onUpdateEvent: (event: any) => {
      let processedEvent: ProcessedEvent | null = null;
      if (event.generate_plan){
        processedEvent = {
          title: "生成计划",
          data: event.generate_plan?.plan || "No Plan to generate"
        }
        setAwaitingPlanConfirmation("unconfirmed");
        hasFinalizeEventOccurredRef.current = true;
      }
      else if (event.generate_query) {
        processedEvent = {
          title: "生成搜索查询",
          data: event.generate_query?.search_query?.join(", ") || "",
        };
      } else if (event.web_research) {
        const sources = event.web_research.sources_gathered || [];
        const numSources = sources.length;
        const uniqueLabels = [
          ...new Set(sources.map((s: any) => s.label).filter(Boolean)),
        ];
        const exampleLabels = uniqueLabels.slice(0, 3).join(", ");
        processedEvent = {
          title: "网络研究",
          data: `Gathered ${numSources} sources. Related to: ${
            exampleLabels || "N/A"
          }.`,
        };
      } else if (event.reflection) {
        processedEvent = {
          title: "反思和分析",
          data: "Analysing Web Research Results",
        };
      } else if (event.finalize_answer) {
        processedEvent = {
          title: "最终确定答案",
          data: "Composing and presenting the final answer.",
        };
        hasFinalizeEventOccurredRef.current = true;
      }
      if (processedEvent) {
        setProcessedEventsTimeline((prevEvents) => [
          ...prevEvents,
          processedEvent!,
        ]);
      }
    },
    onError: (error: any) => {
      setError(error.message);
    },
  });

  // 异步任务通道（首次提交走此通道，Plan 确认后切回 useStream）
  const researchStream = useResearchStream();

  useEffect(() => {
    if (scrollAreaRef.current) {
      const scrollViewport = scrollAreaRef.current.querySelector(
        "[data-radix-scroll-area-viewport]"
      );
      if (scrollViewport) {
        scrollViewport.scrollTop = scrollViewport.scrollHeight;
      }
    }
  }, [thread.messages]);

  useEffect(() => {
    if (
      hasFinalizeEventOccurredRef.current &&
      !thread.isLoading &&
      thread.messages.length > 0
    ) {
      const lastMessage = thread.messages[thread.messages.length - 1];
      if (lastMessage && lastMessage.type === "ai" && lastMessage.id) {
        setHistoricalActivities((prev) => ({
          ...prev,
          [lastMessage.id!]: [...processedEventsTimeline],
        }));
      }
      hasFinalizeEventOccurredRef.current = false;
    }
  }, [thread.messages, thread.isLoading, processedEventsTimeline]);

  // 同步当前会话状态（submit 置 running；终态事件到达时更新，避免历史加载后状态过期）
  useEffect(() => {
    const events = researchStream.events;
    if (events.length === 0) return;
    const last = events[events.length - 1];
    if (last.task_paused) {
      setActiveConversationStatus("paused");
    } else if (last.finalize_answer) {
      setActiveConversationStatus("completed");
    } else if (last.error) {
      setActiveConversationStatus("failed");
    }
  }, [researchStream.events]);

  // 将异步通道的事件汇入 ActivityTimeline（与 useStream 的 onUpdateEvent 逻辑一致）
  useEffect(() => {
    const events = researchStream.events;
    if (events.length < processedStreamEventsRef.current) {
      processedStreamEventsRef.current = 0; // 事件流被重置（新提交/重连/切换会话）
    }
    const newEvents = events.slice(processedStreamEventsRef.current);
    processedStreamEventsRef.current = events.length;
    for (const event of newEvents) {
      let processedEvent: ProcessedEvent | null = null;
      if (event.generate_plan) {
        processedEvent = {
          title: "生成计划",
          data: event.generate_plan.plan || "No Plan to generate",
        };
        setAwaitingPlanConfirmation("confirmed");
        hasFinalizeEventOccurredRef.current = true;
      } else if (event.generate_query) {
        processedEvent = {
          title: "生成搜索查询",
          data: (event.generate_query as any)?.search_query?.join(", ") || "",
        };
      } else if (event.web_research) {
        const sources = (event.web_research as any)?.sources_gathered || [];
        const uniqueLabels = [
          ...new Set(sources.map((s: any) => s.label).filter(Boolean)),
        ];
        processedEvent = {
          title: "网络研究",
          data: `Gathered ${sources.length} sources. Related to: ${uniqueLabels.slice(0, 3).join(", ") || "N/A"}.`,
        };
      } else if (event.reflection) {
        processedEvent = {
          title: "反思和分析",
          data: "Analysing Web Research Results",
        };
      } else if (event.finalize_answer) {
        processedEvent = {
          title: "最终确定答案",
          data: "Composing and presenting the final answer.",
        };
        hasFinalizeEventOccurredRef.current = true;
      }
      if (processedEvent) {
        setProcessedEventsTimeline(prev => [...prev, processedEvent]);
      }
    }
  }, [researchStream.events]);

  const handleSubmit = useCallback(
    (submittedInputValue: string, effort: string, model: string) => {
      console.log('handleSubmit exectued.....', submittedInputValue, effort, model);
      if (!submittedInputValue.trim()) return;
      setProcessedEventsTimeline([]);
      hasFinalizeEventOccurredRef.current = false;
      setActiveConversationStatus("running");

      // 保存 effort/model 以备后续使用
      if (effort) setSavedEffort(effort);
      if (model) setSavedModel(model);

      // 场景 1: 首次提交 → 走 task queue / SSE 通道
      if (thread.messages.length === 0 && researchStream.messages.length === 0) {
        researchStream.submit(submittedInputValue, effort, model);
        return;
      }

      // 场景 2: Plan 确认（用户点击"需求确认"或输入"需求确认"）→ 传递 "confirmed" 让后端进入研究
      if (researchStream.messages.length > 0
          && (submittedInputValue.includes("需求确认") || submittedInputValue.includes("开始研究"))
          && researchStream.messages.some(m => m.type === "ai")) {
        const planContent = pickPlanContent(researchStream.messages);
        researchStream.submit(submittedInputValue, savedEffort, savedModel, {
          plan: planContent,
          planStatus: "confirmed",
        });
        return;
      }

      // 场景 3: 后续追问/需求补充 → 传递已有 plan + confirmed，跳过 generate_plan，进入 confirm_plan 评估
      if (researchStream.messages.length > 0) {
        const planContent = pickPlanContent(researchStream.messages);
        researchStream.submit(submittedInputValue, savedEffort, savedModel, {
          plan: planContent,
          planStatus: "confirmed",
        });
        return;
      }

      // 场景 4: thread 通道的后续对话（已废弃，保留作为 fallback）
      let initial_search_query_count = 0;
      let max_research_loops = 0;
      switch (savedEffort) {
        case "low":
          initial_search_query_count = 1;
          max_research_loops = 1;
          break;
        case "medium":
          initial_search_query_count = 3;
          max_research_loops = 3;
          break;
        case "high":
          initial_search_query_count = 5;
          max_research_loops = 10;
          break;
      }

      const newMessages: Message[] = [
        ...(thread.messages || []),
        {
          type: "human",
          content: submittedInputValue,
          id: Date.now().toString(),
        },
      ];
      console.log('handleSubmit submit:', newMessages);
      thread.submit({
        messages: newMessages,
        initial_search_query_count: initial_search_query_count,
        max_research_loops: max_research_loops,
        reasoning_model: savedModel,
        plan_status: awaitingPlanConfirmation,
      } as any);
    },
    [thread, researchStream, savedEffort, savedModel, awaitingPlanConfirmation]
  );

  const handleCancel = useCallback(() => {
    thread.stop();
    window.location.reload();
  }, [thread]);

  // ── 会话侧栏 handlers（tasks 5.2）──────────────────────────

  /** 重拉会话列表第一页（mount / currentThreadId 变化 / isLoading 落回 / 删除后触发） */
  const refreshConversations = useCallback(async () => {
    setSidebarLoading(true);
    try {
      const data = await fetchConversations(SIDEBAR_PAGE_SIZE, 0);
      setConversations(data.items);
      setConversationsTotal(data.total);
    } catch (err) {
      console.error("刷新会话列表失败:", err);
    } finally {
      setSidebarLoading(false);
    }
  }, []);

  /** 加载更多：offset 递增追加（按 thread_id 去重，防刷新导致的页间重复） */
  const handleLoadMoreConversations = useCallback(async () => {
    setSidebarLoadingMore(true);
    try {
      const data = await fetchConversations(SIDEBAR_PAGE_SIZE, conversations.length);
      setConversations(prev => {
        const seen = new Set(prev.map(c => c.thread_id));
        return [...prev, ...data.items.filter(c => !seen.has(c.thread_id))];
      });
      setConversationsTotal(data.total);
    } catch (err) {
      console.error("加载更多会话失败:", err);
    } finally {
      setSidebarLoadingMore(false);
    }
  }, [conversations.length]);

  /** 新建会话：清空对话状态回欢迎屏，下次提交生成新会话 */
  const handleNewConversation = useCallback(() => {
    selectSeqRef.current++; // 使在途的会话加载失效
    researchStream.resetConversation();
    setProcessedEventsTimeline([]);
    setHistoricalActivities({});
    setActiveThreadId("");
    setActiveConversationStatus("");
    sessionStorage.removeItem(ACTIVE_THREAD_STORAGE_KEY);
  }, [researchStream]);

  /** 点击侧栏会话：加载历史 → 清 timeline → 记忆 → running 时重连续播 */
  const handleSelectConversation = useCallback(async (threadId: string) => {
    const seq = ++selectSeqRef.current;
    try {
      const detail = await fetchConversationMessages(threadId);
      if (seq !== selectSeqRef.current) return; // 已有更新的选择，放弃本次结果
      researchStream.loadConversation(detail);
      setProcessedEventsTimeline([]);
      setHistoricalActivities({});
      setAwaitingPlanConfirmation("unconfirmed");
      setActiveThreadId(threadId);
      setActiveConversationStatus(detail.conversation.status);
      sessionStorage.setItem(ACTIVE_THREAD_STORAGE_KEY, threadId);
      // 进行中会话 → 重连事件流续播；终态会话仅展示历史，不建连接
      if (detail.conversation.status === "running") {
        researchStream.reconnectStream(threadId);
      }
    } catch (err) {
      if (seq !== selectSeqRef.current) return;
      console.error("加载会话失败:", err);
    }
  }, [researchStream]);

  /** 删除会话：API 删除 → 刷新列表；删的是激活会话 → 回欢迎屏（删除失败不改动当前状态） */
  const handleDeleteConversation = useCallback(async (threadId: string) => {
    try {
      await deleteConversation(threadId);
    } catch (err) {
      console.error("删除会话失败:", err);
      return;
    }
    if (threadId === activeThreadId) {
      handleNewConversation();
    }
    refreshConversations();
  }, [activeThreadId, handleNewConversation, refreshConversations]);

  // ── 会话侧栏 effects ──────────────────────────────────────

  // 列表刷新触发点①②：mount + currentThreadId 变化（新会话产生/切换/清空）
  useEffect(() => {
    refreshConversations();
  }, [refreshConversations, researchStream.currentThreadId]);

  // 列表刷新触发点③：researchStream.isLoading true→false（任务到达终态）
  useEffect(() => {
    if (prevStreamLoadingRef.current && !researchStream.isLoading) {
      refreshConversations();
    }
    prevStreamLoadingRef.current = researchStream.isLoading;
  }, [researchStream.isLoading, refreshConversations]);

  // 激活会话同步：侧栏高亮 + sessionStorage 记忆（覆盖点击切换与首次提交新会话两条路径）
  useEffect(() => {
    const tid = researchStream.currentThreadId;
    setActiveThreadId(tid);
    if (tid) {
      sessionStorage.setItem(ACTIVE_THREAD_STORAGE_KEY, tid);
    }
  }, [researchStream.currentThreadId]);

  // 刷新恢复：mount 时读 sessionStorage 自动重载刷新前正在查看的会话（D13）
  useEffect(() => {
    if (restoredRef.current) return;
    restoredRef.current = true;
    const saved = sessionStorage.getItem(ACTIVE_THREAD_STORAGE_KEY);
    if (saved) {
      handleSelectConversation(saved);
    }
  }, [handleSelectConversation]);

  return (
    <div className="flex h-screen bg-neutral-800 text-neutral-100 font-sans antialiased">
      <ConversationSidebar
        conversations={conversations}
        loading={sidebarLoading}
        loadingMore={sidebarLoadingMore}
        activeThreadId={activeThreadId}
        hasMore={conversationsTotal > conversations.length}
        onLoadMore={handleLoadMoreConversations}
        onSelect={handleSelectConversation}
        onNew={handleNewConversation}
        onDelete={handleDeleteConversation}
      />
      <main className="h-full flex-1 min-w-0">
          {thread.messages.length === 0 && researchStream.messages.length === 0 ? (
            <WelcomeScreen
              handleSubmit={handleSubmit}
              isLoading={thread.isLoading}
              onCancel={handleCancel}
            />
          ) : thread.messages.length > 0 ? (
            error ? (
              <div className="flex flex-col items-center justify-center h-full">
                <div className="flex flex-col items-center justify-center gap-4">
                  <h1 className="text-2xl text-red-400 font-bold">错误：</h1>
                  <p className="text-red-400">{JSON.stringify(error)}</p>
                  <Button
                    variant="destructive"
                    onClick={() => window.location.reload()}
                  >
                    重试，或请联系你的系统管理员
                  </Button>
                </div>
              </div>
            ) : (
              <ChatMessagesView
                messages={thread.messages}
                isLoading={thread.isLoading}
                scrollAreaRef={scrollAreaRef}
                onSubmit={handleSubmit}
                onCancel={handleCancel}
                liveActivityEvents={processedEventsTimeline}
                historicalActivities={historicalActivities}
              />
            )
          ) : (
            // researchStream 通道显示（首次 plan 生成 + plan 确认后的后续流程）
            <ResearchStreamChatView
              messages={researchStream.messages}
              isLoading={researchStream.isLoading}
              liveActivityEvents={processedEventsTimeline}
              streamingNode={researchStream.streamingNode}
              streamingContent={researchStream.streamingContent}
              onSubmit={handleSubmit}
              onCancel={handleCancel}
              scrollAreaRef={scrollAreaRef}
              conversationId={activeThreadId}
              conversationStatus={activeConversationStatus}
            />
          )}
      </main>
    </div>
  );
}
