#!/usr/bin/env bash
# 清理 add-conversation-persistence 的 3 个 worktree 与轨道分支。
# 安全模式（默认）：仅当分支已合并进 BASE_BRANCH 且 worktree 无未提交/未跟踪改动时才删除；
# 先移除本套脚本创建的运行环境 symlink（只删链接本身，不动主仓库真实目标）。
# 用法: bash cleanup-worktrees.sh [--force]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R="$(cd "$SCRIPT_DIR/../../../../.." && pwd)"
WT="${WT_DIR:-$(dirname "$R")/wt-conversation-persistence}"
BASE_BRANCH="${BASE_BRANCH:-feat/conversation-persistence}"
FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

TRACKS=(
  "B2|feat/conv-persist-b2"
  "B3|feat/conv-persist-b3"
  "F|feat/conv-persist-f"
)

git -C "$R" rev-parse --verify --quiet "$BASE_BRANCH^{commit}" >/dev/null \
  || { echo "错误: 基分支不存在: $BASE_BRANCH" >&2; exit 1; }

for entry in "${TRACKS[@]}"; do
  IFS='|' read -r track branch <<< "$entry"
  wt="$WT/$track"
  echo "==> 清理轨道 ${track}（${branch}）"

  if [[ -d "$wt" ]]; then
    if [[ "$FORCE" == 0 ]]; then
      if [[ -n "$(git -C "$wt" status --porcelain)" ]]; then
        echo "错误: $wt 有未提交改动或未跟踪文件；先处理，或确认后使用 --force" >&2
        exit 1
      fi
      if ! git -C "$R" branch --merged "$BASE_BRANCH" --format='%(refname:short)' | grep -Fqx "$branch"; then
        echo "错误: 分支 $branch 尚未合并进 ${BASE_BRANCH}；先合并，或确认后使用 --force" >&2
        exit 1
      fi
    fi

    # 只删除 symlink 本身，绝不触碰主仓库真实目标
    for link in "$wt/backend/.venv" "$wt/backend/.env" "$wt/frontend/node_modules"; do
      if [[ -L "$link" ]]; then
        rm "$link"
      fi
    done

    if [[ "$FORCE" == 1 ]]; then
      git -C "$R" worktree remove --force "$wt"
    else
      git -C "$R" worktree remove "$wt"
    fi
  else
    echo "    worktree 目录不存在，跳过移除: $wt"
  fi

  if git -C "$R" show-ref --verify --quiet "refs/heads/$branch"; then
    if [[ "$FORCE" == 1 ]]; then
      git -C "$R" branch -D "$branch"
    else
      git -C "$R" branch -d "$branch"
    fi
  fi
done

git -C "$R" worktree prune
echo
echo "==> 当前 worktree:"
git -C "$R" worktree list