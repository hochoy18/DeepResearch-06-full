# Worktree 并行派发（B2 / B3 / F 三轨道）

> 本目录是 [`../README.md`](../README.md) 的 worktree 模式补充。原 README §1/§2/§4/§5/§6 仍然适用；
> **§3「共享工作目录的并发纪律（同一目录、同一分支，不建 worktree）」被本模式取代**。
> 每条轨道在自己的 git worktree + 分支上工作，主仓库 `feat/conversation-persistence` 只做集成主线。

## 文件清单

| 文件 | 作用 |
|---|---|
| `setup-worktrees.sh` | 从 `feat/conversation-persistence` 创建 B2/B3/F 三个 worktree + 分支，并补齐 `.venv` / `.env` / `node_modules` 的 ignored symlink；可重复执行，支持 `--dry-run` |
| `gen-prompt.sh` | 从 `../agent-*.md` 提取自包含 prompt，替换为主仓库路径/分支对应的 worktree 版本，并前置 worktree 运行说明与质量门禁提醒，输出到 stdout |
| `cleanup-worktrees.sh` | 集成通过后清理三个 worktree 与轨道分支；默认安全模式（要求已合并、工作区干净），`--force` 才强制 |

## 快速开始

以下命令都在**主仓库**执行（`R=/Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full`）。

### 1) 创建 worktree 与运行环境

```bash
cd "/Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full"
bash openspec/changes/add-conversation-persistence/dispatch/worktree/setup-worktrees.sh
```

可先 `--dry-run` 看将执行的命令。默认 worktree 根目录在主仓库外的兄弟目录：

```
../wt-conversation-persistence/{B2,B3,F}
```

创建的分支：

- B2 → `feat/conv-persist-b2`（tasks 2.1–2.6）
- B3 → `feat/conv-persist-b3`（tasks 3.1 / 3.3 / 3.4）
- F  → `feat/conv-persist-f`（tasks 4.1–4.2 / 5.1–5.2）

脚本会自动：

- 每个 worktree 从 `feat/conversation-persistence` 当前 HEAD 切出独立分支
- B2/B3：`backend/.venv`、`backend/.env` symlink 到主仓库
- F：`frontend/node_modules` symlink 到主仓库
- 校验每个 worktree 的 `PYTHONPATH=src .venv/bin/python -c "import agent"` 指向本 worktree 的 `src`

### 2) 开 3 个终端触发

```bash
WT="/Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/wt-conversation-persistence"

# 终端 A（B2）
cd "$WT/B2" && git rev-parse --abbrev-ref HEAD && claude
# 终端 B（B3）
cd "$WT/B3" && git rev-parse --abbrev-ref HEAD && claude
# 终端 C（F）
cd "$WT/F"  && git rev-parse --abbrev-ref HEAD && claude
```

复制对应 worktree 版 prompt 到剪贴板（在任意终端的主仓库目录执行）：

```bash
bash openspec/changes/add-conversation-persistence/dispatch/worktree/gen-prompt.sh B2 | pbcopy
bash openspec/changes/add-conversation-persistence/dispatch/worktree/gen-prompt.sh B3 | pbcopy
bash openspec/changes/add-conversation-persistence/dispatch/worktree/gen-prompt.sh F  | pbcopy
```

粘贴到对应终端的 Claude 会话即可。生成内容已包含：

- worktree 根目录与分支（原 prompt 第 4–5 行的主仓库路径/分支已替换）
- 后端测试一律用 `PYTHONPATH=src .venv/bin/python -m pytest ...` 的说明（规避共享 `.venv` editable `.pth` 指回主仓库）
- 质量门禁引用 `../README.md §4`（TDD 竖切片、每任务「验证：」、双轴 code-review、冲突即停）
- 文件所有权红线仍然有效；原「同目录并行」纪律不再适用

### 3) 报告回来后：验证 → 合并 → 集成

```bash
cd "/Users/cai.he/Desktop/AI/202607_智泊/直播/DeepResearch/codes/DeepResearch-06-full"

# 检查每个轨道只改了自己名下的文件
for b in feat/conv-persist-b2 feat/conv-persist-b3 feat/conv-persist-f; do
  echo "== $b"
  git log --oneline feat/conversation-persistence..$b
  git diff --name-only feat/conversation-persistence...$b
done
```

确认无越界改动后合并回集成分支：

```bash
git merge --no-ff feat/conv-persist-b2 -m "merge: B2 后端写入路径（tasks 2.1-2.6）"
git merge --no-ff feat/conv-persist-b3 -m "merge: B3 历史查询 API（tasks 3.1/3.3/3.4）"
git merge --no-ff feat/conv-persist-f  -m "merge: F 前端会话侧栏与历史（tasks 4.x-5.x）"
```

随后由主会话执行原 README §6：3.2 注册 router → 6.1 全量 pytest → 6.2 PG 建表断言 → 6.3 `npm run build` → 勾 tasks.md → 全量 code-review → 6.4 人工清单 → 归档 / ADR / push + PR。

### 4) 清理

集成验证通过后：

```bash
bash openspec/changes/add-conversation-persistence/dispatch/worktree/cleanup-worktrees.sh
```

安全模式会在以下任一情况拒绝删除：分支未合并进 `feat/conversation-persistence`、worktree 有未提交或未跟踪文件。确认无误后才用 `--force`。

## 注意事项

- **worktree 必须放仓库外**：仓库 `.gitignore` 没有忽略 `.worktrees/`、`worktrees/`、`.claude/worktrees/`。
- **共享 `.venv` 只读**：不要把依赖装进 symlink 的 `.venv`；若后续 change 改依赖，给对应 worktree 单独 `uv venv && uv sync --extra dev`（`uv.lock` 被 ignore，需从主仓库复制）。
- **`PYTHONPATH=src` 不能省**：editable `.pth` 指向主仓库 `backend/src`；pytest 的 `pythonpath=["src"]` 会优先 worktree 的 `src`，但显式加 `PYTHONPATH=src` 最稳。
- **共享 `node_modules` 仅适合单个前端 worktree**：同时开多个前端 worktree 时各跑各的 `npm ci`。
- **`notes/` 等未跟踪文件不会出现在 worktree**：worktree 只检出已提交内容。
- **`.claude/settings.json` 与危险 git 钩子已被跟踪**：各 worktree 自动具备，无需额外复制。
- **不要在 worktree 里 push / 切分支 / 改 `openspec/**`、`docs/**`、`CONTEXT.md`**：这些仍是主会话独占；tasks.md checkbox 由集成阶段统一勾。