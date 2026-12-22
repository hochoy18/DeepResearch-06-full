# 终端C 派发 Prompt — F 前端全量（tasks 4.1–4.2、5.1–5.2）

````
你在仓库 /Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full 的
feat/conversation-persistence 分支上实施「会话持久化」变更的前端全链路（会话侧栏 +
历史加载 + 刷新恢复 + 进行中续播）。本终端代号 F。后端并行开发中，你只依赖下面冻结的
API 契约，不需要等后端。开工前通读：

【必读】
- openspec/changes/add-conversation-persistence/tasks.md（任务 4.1、4.2、5.1、5.2 含验收标准）
- openspec/changes/add-conversation-persistence/specs/conversation-history/spec.md
  （前端相关 4 条 Requirement 就是验收剧本：侧栏/加载追问/刷新恢复/续播）
- openspec/changes/add-conversation-persistence/design.md（D10/D11/D13）
- CONTEXT.md（领域术语）
- 现状代码：frontend/src/App.tsx（重点 handleSubmit 四场景 L160-237 与布局 L244-293）、
  frontend/src/lib/useResearchStream.ts（messageIdCounter/taskIdRef/es.onmessage）、
  frontend/src/lib/auth.ts（fetch 风格）、frontend/src/components/（现有组件与暗色样式）

【API 契约（后端按此实现，已冻结）】
- GET /api/conversations?limit=50&offset=0 → {total, items:[{thread_id,title,status,
  reasoning_model,message_count,created_at,updated_at}]}（updated_at DESC，仅本人）
- GET /api/conversations/{thread_id}/messages → {thread_id, conversation:{title,status,
  reasoning_model,created_at,updated_at}, messages:[{id,client_id,type,content,seq,
  created_at,metadata}]}（seq 升序；type 即 human/ai）
- DELETE /api/conversations/{thread_id} → {deleted:true, thread_id}
- 未登录 401；越权/不存在统一 404 {"error":"会话不存在"}
- 全部 fetch 带 credentials:"include"（模式照抄 lib/auth.ts）
- 消息渲染取 id 的规则：const id = m.client_id || m.id

【任务清单】
4.1 新建 frontend/src/lib/conversations.ts：ConversationSummary / ConversationDetail /
    HistoryMessage 类型 + fetchConversations / fetchConversationMessages /
    deleteConversation。
4.2 改造 frontend/src/lib/useResearchStream.ts：
  - es.onmessage 内联逻辑抽成具名 handleStreamEvent(raw)，submit 与重连共用；
  - 新增导出 currentThreadId（与 taskIdRef 同步的 state）；
  - finalize_answer 事件现在会带 messages[0].id 与 metadata（后端扩展字段，可能缺失）：
    取 const id = fm?.id || String(++messageIdCounter.current)，气泡携带 metadata，
    并按 id 去重（该 id 已存在→替换，不存在→追加）；task_paused 同样按 id 去重；
  - 新增 loadConversation(detail)：stop() → setMessages(detail.messages.map(...)) →
    taskIdRef/currentThreadId = thread_id → messageIdCounter 恢复为「可解析为数字的
    client_id 最大值 + 1」→ 清 events；带 loadSeqRef 竞态守卫（快速连点只认最后一次）；
  - 新增 resetConversation()：stop + 清空 messages/events/taskIdRef/currentThreadId/counter；
  - 新增 reconnectStream(threadId)：仅建 EventSource 挂 handleStreamEvent，不 POST；
  - 提交 body 时剥离 messages 元素的 metadata 字段（减重）。
5.1 新建 frontend/src/components/ConversationSidebar.tsx：
  - 「新建会话」按钮（lucide Plus）；条目：标题单行截断 + 相对时间 + 状态徽标
    （running蓝 / paused黄 / failed红 / completed 无徽标）；hover 出 Trash2，点击
    window.confirm 后删除；底部「加载更多」（offset 递增追加，无更多时隐藏按钮）；
  - md+ 常驻 w-64 暗色系（bg-neutral-900，active 项 bg-neutral-700 + border-l-2）；
    小屏隐藏，顶栏 PanelLeft 按钮唤出抽屉 + 遮罩，点遮罩或选中会话收起。
5.2 改 frontend/src/App.tsx：
  - state：conversations/sidebarLoading/activeThreadId + refreshConversations
    （触发时机：mount、currentThreadId 变化、isLoading true→false、删除后）；
  - handleSelectConversation(threadId)：fetchConversationMessages →
    researchStream.loadConversation(detail) → 清 processedEventsTimeline/
    historicalActivities → setAwaitingPlanConfirmation("unconfirmed") →
    sessionStorage.setItem("dr_active_thread", threadId) → status==="running" 时
    reconnectStream(threadId)；
  - handleNewConversation()：resetConversation + 清 timeline + activeThreadId="" +
    sessionStorage.removeItem；
  - handleDeleteConversation(threadId)：API 删除 → refresh；删的是激活会话 → 回欢迎屏；
  - mount 时读 sessionStorage "dr_active_thread" 自动恢复选中会话；
  - 布局：flex 容器内 <main> 前插侧栏（欢迎屏分支下同样可见），main 改 flex-1 min-w-0；
  - ★handleSubmit 四场景零改动（场景 2 依赖"加载历史后最后一条 AI 消息即 plan"，
    这由后端 plan 落库保证，你只管把历史原样装进 messages）。

【文件所有权（红线）】
你只能新建/修改 frontend/ 下：lib/conversations.ts、lib/useResearchStream.ts、
components/ConversationSidebar.tsx、App.tsx（如需微调现有组件样式，仅限侧栏显示必需的
最小改动并在报告注明）。禁止写：backend/**（含 README）、openspec/**、docs/**、
CONTEXT.md、package.json（不加新依赖——lucide-react/Tailwind 均已有）。

【并发纪律】同仓库另有两个终端在写后端：
- git 只按显式路径 add + commit（建议三个提交："feat(ui): 会话 API 数据层（tasks 4.1）" /
  "feat(ui): useResearchStream 历史加载与续播（tasks 4.2）" /
  "feat(ui): 会话侧栏与 App 集成（tasks 5.1-5.2）"）；commit 信息结尾空行加
  "Co-Authored-By: Claude Code <noreply@anthropic.com>"。
- 禁止 git add -A / git add . / commit -a / push / stash / clean / checkout 覆盖 /
  切分支。index.lock 冲突等 2 秒重试一次。
- 不跑后端任何测试；你的验证只有 cd frontend && npm run build（tsc 严格检查必须过）。

【完成标准】npm run build 通过；四个任务的文件齐备。
注意：联调（真实后端行为）由集成阶段与你的人工验证负责，不要试图起后端服务自测 e2e。
最后输出报告：完成任务 / 提交 / 构建证据 / 与设计的偏差 / 未决问题。
````
