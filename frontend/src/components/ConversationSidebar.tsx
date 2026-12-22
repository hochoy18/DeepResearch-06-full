// ConversationSidebar — 会话历史侧栏（tasks 5.1）
// md+ 常驻 w-64 暗色系；小屏隐藏，由 PanelLeft 按钮唤出抽屉 + 遮罩，
// 点遮罩或选中会话后收起。含新建会话 / 状态徽标 / hover 删除 / 加载更多。

import { useState } from "react";
import { Plus, Trash2, PanelLeft, X, MessageSquare, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import type { ConversationSummary } from "@/lib/conversations";

/** 状态徽标（completed 无徽标） */
const STATUS_BADGES: Record<string, { label: string; className: string }> = {
  running: { label: "进行中", className: "bg-blue-500/15 text-blue-400" },
  paused: { label: "待确认", className: "bg-yellow-500/15 text-yellow-400" },
  failed: { label: "失败", className: "bg-red-500/15 text-red-400" },
};

/** 相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前 / 本地日期 */
function relativeTime(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const minutes = Math.floor((Date.now() - t) / 60_000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  return new Date(t).toLocaleDateString();
}

interface ConversationSidebarProps {
  conversations: ConversationSummary[];
  /** 首页加载/刷新中 */
  loading: boolean;
  /** 「加载更多」请求中 */
  loadingMore: boolean;
  activeThreadId: string;
  /** 是否还有未加载的会话（total > 已加载数） */
  hasMore: boolean;
  onLoadMore: () => void;
  onSelect: (threadId: string) => void;
  onNew: () => void;
  onDelete: (threadId: string) => void;
}

export function ConversationSidebar({
  conversations,
  loading,
  loadingMore,
  activeThreadId,
  hasMore,
  onLoadMore,
  onSelect,
  onNew,
  onDelete,
}: ConversationSidebarProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  // 小屏：选中会话 / 新建会话后收起抽屉
  const handleSelect = (threadId: string) => {
    onSelect(threadId);
    setMobileOpen(false);
  };
  const handleNew = () => {
    onNew();
    setMobileOpen(false);
  };
  const handleDelete = (threadId: string, title: string) => {
    if (window.confirm(`删除会话「${title || "未命名"}」？删除后不可恢复。`)) {
      onDelete(threadId);
    }
  };

  const content = (
    <>
      <div className="border-b border-neutral-700 p-3">
        <Button
          onClick={handleNew}
          className="w-full justify-center bg-neutral-700 text-neutral-100 hover:bg-neutral-600"
        >
          <Plus className="mr-1 h-4 w-4" />
          新建会话
        </Button>
      </div>

      <div className="flex-1 overflow-y-auto">
        {loading && conversations.length === 0 ? (
          <div className="flex items-center justify-center py-8 text-neutral-500">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            <span className="text-sm">加载中...</span>
          </div>
        ) : conversations.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-10 text-neutral-500">
            <MessageSquare className="h-6 w-6" />
            <span className="text-xs">暂无历史会话</span>
          </div>
        ) : (
          <ul>
            {conversations.map((c) => {
              const active = c.thread_id === activeThreadId;
              const badge = STATUS_BADGES[c.status];
              return (
                <li key={c.thread_id}>
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => handleSelect(c.thread_id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleSelect(c.thread_id);
                    }}
                    className={cn(
                      "group relative flex cursor-pointer flex-col gap-0.5 border-l-2 border-transparent px-3 py-2 hover:bg-neutral-800",
                      active && "border-l-blue-500 bg-neutral-700"
                    )}
                  >
                    <div className="flex items-center gap-2 pr-6">
                      <span
                        className="flex-1 truncate text-sm text-neutral-200"
                        title={c.title}
                      >
                        {c.title || "（未命名）"}
                      </span>
                      {badge && (
                        <span
                          className={cn(
                            "shrink-0 rounded px-1 py-0.5 text-[10px] leading-none",
                            badge.className
                          )}
                        >
                          {badge.label}
                        </span>
                      )}
                    </div>
                    <span className="text-xs text-neutral-500">
                      {relativeTime(c.updated_at)}
                    </span>
                    {/* hover 出删除按钮 */}
                    <button
                      type="button"
                      aria-label="删除会话"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(c.thread_id, c.title);
                      }}
                      className="absolute right-1.5 top-1/2 hidden h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-neutral-400 hover:bg-neutral-600/60 hover:text-red-400 group-hover:flex"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* 加载更多：offset 递增追加由 App 层处理；无更多时隐藏按钮 */}
      {hasMore && (
        <div className="border-t border-neutral-700 p-2">
          <Button
            variant="ghost"
            onClick={onLoadMore}
            disabled={loadingMore}
            className="w-full justify-center text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200"
          >
            {loadingMore && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
            加载更多
          </Button>
        </div>
      )}
    </>
  );

  return (
    <>
      {/* 小屏顶栏唤出按钮 */}
      <button
        type="button"
        aria-label="打开会话列表"
        onClick={() => setMobileOpen(true)}
        className="fixed left-3 top-3 z-30 flex h-9 w-9 items-center justify-center rounded-lg bg-neutral-700/90 text-neutral-200 shadow hover:bg-neutral-600 md:hidden"
      >
        <PanelLeft className="h-5 w-5" />
      </button>

      {/* md+ 常驻侧栏 */}
      <aside className="hidden h-full w-64 shrink-0 flex-col border-r border-neutral-700 bg-neutral-900 md:flex">
        {content}
      </aside>

      {/* 小屏抽屉 + 遮罩（点遮罩收起） */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div
            className="absolute inset-0 bg-black/60"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="absolute inset-y-0 left-0 flex h-full w-64 flex-col border-r border-neutral-700 bg-neutral-900 shadow-xl">
            <div className="flex items-center justify-between px-3 pt-3">
              <span className="text-sm font-medium text-neutral-300">
                历史会话
              </span>
              <button
                type="button"
                aria-label="关闭会话列表"
                onClick={() => setMobileOpen(false)}
                className="flex h-7 w-7 items-center justify-center rounded text-neutral-400 hover:bg-neutral-700 hover:text-neutral-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {content}
          </aside>
        </div>
      )}
    </>
  );
}
