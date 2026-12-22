#!/usr/bin/env bash
# 为 add-conversation-persistence 的 3 条并行轨道创建独立 worktree + 分支，
# 并补齐被 gitignore 的运行环境 symlink（backend/.venv、backend/.env、frontend/node_modules）。
# 可重复执行：已就绪的轨道跳过创建，只检查/补 symlink。
# 用法: bash setup-worktrees.sh [--dry-run]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R="$(cd "$SCRIPT_DIR/../../../../.." && pwd)"
WT="${WT_DIR:-$(dirname "$R")/wt-conversation-persistence}"
BASE_BRANCH="${BASE_BRANCH:-feat/conversation-persistence}"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

die() { echo "错误: $*" >&2; exit 1; }
info() { echo "==> $*"; }
run() {
  if [[ "$DRY_RUN" == 1 ]]; then
    printf '[dry-run]'
    printf " %s" "$@"
    printf '\n'
  else
    "$@"
  fi
}

link_if_missing() {
  local link="$1" target="$2"
  [[ -e "$target" ]] || die "目标不存在: $target"
  if [[ -L "$link" ]]; then
    local cur
    cur="$(readlink "$link")"
    if [[ "$cur" != "$target" ]]; then
      die "symlink $link 已存在但指向 ${cur}（期望 ${target}）"
    fi
    echo "    symlink 已就绪: $link"
  elif [[ -e "$link" ]]; then
    die "$link 已存在且不是 symlink，请人工检查"
  else
    run ln -s "$target" "$link"
  fi
}

[[ -d "$R/.git" ]] || die "未找到 git 仓库: $R"
git -C "$R" rev-parse --verify --quiet "$BASE_BRANCH^{commit}" >/dev/null \
  || die "基分支不存在: $BASE_BRANCH"
BASE_SHA="$(git -C "$R" rev-parse --short "$BASE_BRANCH")"
info "主仓库: $R"
info "基分支: $BASE_BRANCH @ $BASE_SHA"
info "worktree 根目录: $WT"

run mkdir -p "$WT"

# 轨道定义: "目录名|分支名|原 prompt 文件名"
TRACKS=(
  "B2|feat/conv-persist-b2|agent-B2-backend-write.md"
  "B3|feat/conv-persist-b3|agent-B3-backend-read.md"
  "F|feat/conv-persist-f|agent-F-frontend.md"
)

for entry in "${TRACKS[@]}"; do
  IFS='|' read -r track branch _prompt_file <<< "$entry"
  wt="$WT/$track"
  info "轨道 $track -> 分支 ${branch}，目录 $wt"

  if git -C "$R" worktree list --porcelain | grep -Fqx "worktree $wt"; then
    actual_branch="$(git -C "$wt" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    [[ "$actual_branch" == "$branch" ]] || die "$wt 已存在但分支是 '$actual_branch'（期望 ${branch}），请人工检查"
    echo "    worktree 已存在，跳过创建"
  elif [[ -e "$wt" ]]; then
    die "$wt 已存在但不是已注册的 worktree，请先移走/清理"
  else
    if git -C "$R" show-ref --verify --quiet "refs/heads/$branch"; then
      die "本地分支 $branch 已存在但没有对应 worktree；请先删除该分支或手工挂载"
    fi
    run git -C "$R" worktree add -b "$branch" "$wt" "$BASE_BRANCH"
  fi

  if [[ "$track" == "B2" || "$track" == "B3" ]]; then
    link_if_missing "$wt/backend/.venv" "$R/backend/.venv"
    link_if_missing "$wt/backend/.env"  "$R/backend/.env"
  else
    link_if_missing "$wt/frontend/node_modules" "$R/frontend/node_modules"
  fi

  if [[ "$DRY_RUN" == 0 ]]; then
    [[ -f "$wt/.claude/settings.json" ]] || die "$wt 缺少 .claude/settings.json"
  fi
done

if [[ "$DRY_RUN" == 0 ]]; then
  echo
  info "worktree 列表:"
  git -C "$R" worktree list

  echo
  info "后端导入路径自检（必须指向各自 worktree 的 src，而不是主仓库）:"
  for t in B2 B3; do
    (
      cd "$WT/$t/backend"
      out="$(PYTHONPATH=src .venv/bin/python -c 'import agent; print(agent.__file__)')"
      echo "    $t: $out"
      [[ "$out" == "$WT/$t/"* ]] || die "$t 的 import agent 指向了 ${out}，未指向本 worktree"
    )
  done
fi

echo
info "就绪。下一步："
echo "  1) 开 3 个终端，分别 cd 到 $WT/B2、$WT/B3、$WT/F 后运行 claude"
echo "  2) 每个终端粘贴对应 prompt："
echo "     bash \"$SCRIPT_DIR/gen-prompt.sh\" B2 | pbcopy"
echo "     bash \"$SCRIPT_DIR/gen-prompt.sh\" B3 | pbcopy"
echo "     bash \"$SCRIPT_DIR/gen-prompt.sh\" F  | pbcopy"
echo "  3) 三份报告回来后，回主仓库验证/合并；集成通过后运行 cleanup-worktrees.sh"