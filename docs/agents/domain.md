# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`CONTEXT.md`** at the repo root (not created yet — it is created lazily when terms actually get resolved).
- **`docs/架构决策ADR/`**: this repo's ADRs, numbered `NNN-kebab-case.md`
  (e.g. `001-langgraph-mcp-stack.md` … `010-robust-json-extraction.md`).
  Read the ones that touch the area you're about to work in.
  **New ADRs continue in this directory with the next number** — do not create `docs/adr/`.
- **`openspec/`**: this repo also uses the OpenSpec workflow (`openspec/specs/`, `openspec/changes/`);
  check there for behavioral specs before inventing new ones.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

## File structure

Single-context repo (this one):

```
/
├── AGENTS.md
├── CONTEXT.md                       ← lazily created by /domain-modeling
├── docs/架构决策ADR/                 ← ADRs live here, NOT docs/adr/
│   ├── 001-langgraph-mcp-stack.md
│   └── … 010-robust-json-extraction.md
├── openspec/
│   ├── specs/
│   └── changes/
├── backend/src/agent/
└── frontend/src/
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `CONTEXT.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-008 (redis-streams task queue), but worth reopening because…_
