# AGENTS.md

## Git 提交身份

本仓库所有 commit / PR 使用以下身份（已写入本仓库 local git config）：

- **user.name**: `hochoy18`
- **user.email**: `hochoy18@sina.com`

注意：全局 git config 的 user.name 是 `hochoy`，与本仓库约定不同。提交前先 `git config user.name && git config user.email` 校验；若缺失，用 `git config user.name hochoy18 && git config user.email hochoy18@sina.com` 补 **local** 配置，不要改动全局。

## Agent skills

### Issue tracker

Issues live in GitHub Issues (`hochoy18/DeepResearch-06-full`, via `gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (`needs-triage` / `needs-info` / `ready-for-agent` / `ready-for-human` / `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `CONTEXT.md` at repo root, ADRs in `docs/架构决策ADR/`. See `docs/agents/domain.md`.
