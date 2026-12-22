// 会话历史 API 调用（tasks 4.1）
// 模式对齐 lib/auth.ts：相对路径 + credentials:"include"
// 契约：GET/DELETE /api/conversations*，未登录 401；越权/不存在统一 404 {"error":"会话不存在"}
import { API_BASE_URL } from "./api";

/** 会话生命周期四态（见 CONTEXT.md「会话状态」） */
export type ConversationStatus = "running" | "paused" | "completed" | "failed";

/** 会话列表条目摘要 */
export interface ConversationSummary {
  thread_id: string;
  title: string;
  status: ConversationStatus;
  reasoning_model: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

/** GET /api/conversations 响应（updated_at DESC，仅本人） */
export interface ConversationListResponse {
  total: number;
  items: ConversationSummary[];
}

/** 历史消息（seq 升序；type 即 human/ai） */
export interface HistoryMessage {
  /** 服务端消息 id（uuid） */
  id: string;
  /** 客户端消息标识（client_message_id），可能为 null */
  client_id: string | null;
  type: string;
  content: string;
  seq: number;
  created_at: string;
  /** 扩展元数据（如最终报告 sources / plan 标记），可能为 null */
  metadata: Record<string, any> | null;
}

/** messages 接口内嵌的会话摘要 */
export interface ConversationInfo {
  title: string;
  status: ConversationStatus;
  reasoning_model: string;
  created_at: string;
  updated_at: string;
}

/** GET /api/conversations/{thread_id}/messages 响应 */
export interface ConversationDetail {
  thread_id: string;
  conversation: ConversationInfo;
  messages: HistoryMessage[];
}

/** DELETE /api/conversations/{thread_id} 响应 */
export interface DeleteConversationResponse {
  deleted: boolean;
  thread_id: string;
}

/** 从错误响应体提取 {"error": ...} 消息，非 JSON 时回退默认文案 */
async function toApiError(res: Response, fallback: string): Promise<Error> {
  let message = `${fallback} (HTTP ${res.status})`;
  try {
    const err = await res.json();
    if (err?.error) message = err.error;
  } catch {
    // 响应体不是 JSON，保留默认错误消息
  }
  return new Error(message);
}

/** 分页拉取本人会话列表（limit 默认 50，后端上限 100） */
export async function fetchConversations(
  limit = 50,
  offset = 0
): Promise<ConversationListResponse> {
  const res = await fetch(
    `${API_BASE_URL}/api/conversations?limit=${limit}&offset=${offset}`,
    { credentials: "include" }
  );
  if (!res.ok) {
    throw await toApiError(res, "获取会话列表失败");
  }
  return res.json();
}

/** 拉取会话摘要与全部历史消息（seq 升序；不存在/越权统一 404） */
export async function fetchConversationMessages(
  threadId: string
): Promise<ConversationDetail> {
  const res = await fetch(
    `${API_BASE_URL}/api/conversations/${encodeURIComponent(threadId)}/messages`,
    { credentials: "include" }
  );
  if (!res.ok) {
    throw await toApiError(res, "加载会话失败");
  }
  return res.json();
}

/** 删除本人会话（消息级联删除；不存在/越权统一 404） */
export async function deleteConversation(
  threadId: string
): Promise<DeleteConversationResponse> {
  const res = await fetch(
    `${API_BASE_URL}/api/conversations/${encodeURIComponent(threadId)}`,
    { method: "DELETE", credentials: "include" }
  );
  if (!res.ok) {
    throw await toApiError(res, "删除会话失败");
  }
  return res.json();
}
