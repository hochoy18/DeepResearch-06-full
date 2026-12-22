#!/usr/bin/env bash
# 从 dispatch/agent-*.md 提取自包含 prompt，改写为 worktree 版本并输出到 stdout。
# 用法:
#   bash gen-prompt.sh B2 | pbcopy
#   bash gen-prompt.sh B3 | pbcopy
#   bash gen-prompt.sh F  | pbcopy
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R="$(cd "$SCRIPT_DIR/../../../../.." && pwd)"
DISPATCH_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CHANGE="$(basename "$(cd "$SCRIPT_DIR/../.." && pwd)")"
WT="${WT_DIR:-$(dirname "$R")/wt-conversation-persistence}"
BASE_BRANCH="${BASE_BRANCH:-feat/conversation-persistence}"

track="${1:-}"
case "$track" in
  B2)
    branch="feat/conv-persist-b2"
    prompt_file="agent-B2-backend-write.md"
    ;;
  B3)
    branch="feat/conv-persist-b3"
    prompt_file="agent-B3-backend-read.md"
    ;;
  F)
    branch="feat/conv-persist-f"
    prompt_file="agent-F-frontend.md"
    ;;
  *)
    echo "用法: bash $(basename "$0") <B2|B3|F>" >&2
    exit 1
    ;;
esac

src="$DISPATCH_DIR/$prompt_file"
[[ -f "$src" ]] || { echo "错误: 找不到 prompt 源文件 $src" >&2; exit 1; }

wt="$WT/$track"
if [[ ! -d "$wt" ]]; then
  echo "警告: worktree 目录尚未创建: ${wt}（请先运行 setup-worktrees.sh）" >&2
fi

printf '【worktree 说明】你在独立 git worktree（不是主仓库）中工作。\n'
printf -- '- worktree 根目录：%s\n' "$wt"
printf -- '- 当前分支：%s（只在本分支提交，不切换分支、不 push、不 cd 回主仓库）\n' "$branch"
printf -- '- 若运行后端命令（B2/B3）：backend/.venv 是指向主仓库的符号链接，所有 pytest/校验一律用 `PYTHONPATH=src .venv/bin/python -m pytest ...`；开工先确认 `PYTHONPATH=src .venv/bin/python -c "import agent; print(agent.__file__)"` 输出在本 worktree 路径下；不要往共享 .venv 安装依赖。\n'
printf -- '- 质量门禁：遵守 openspec/changes/%s/dispatch/README.md §4（TDD 纵向切片、每任务运行「验证：」、轨道收尾 Standards+Spec 双轴 code-review、冲突即停）。原 prompt 中“同仓库还有两个终端并行”的共享目录并发纪律不再适用（已用 worktree 隔离），但【文件所有权（红线）】仍然有效。\n' "$CHANGE"
printf -- '- 完成后按原 prompt 的报告格式输出，附本分支 commit hash 与 `git log --oneline %s..HEAD`。\n\n' "$BASE_BRANCH"

# 提取 4 反引号围栏内的正文，并把主仓库路径/基分支改写为本 worktree 路径/分支
awk '/^````$/{f=!f;next} f' "$src" \
  | sed -e "s#${R}#${wt}#g" \
        -e "s#${BASE_BRANCH} 分支#${branch} 分支#g"