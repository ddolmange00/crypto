# .claude/agents — CRYPTO_PROJECT native sub-agents

Project-scoped Claude Code sub-agents. Each is a thin native wrapper around the
canonical role spec in `pipeline/prompts/<role>.md` (SSOT) — the body summarizes
the role and points back to the prompt so content never drifts.

**Shared doctrine (always-on).** Every wrapper references
`pipeline/prompts/_SHARED_DOCTRINE.md` (§① fact-discipline 0-A/0-D · §② role-division
breadth-vs-independent-S0/S1 · §③ safety boundary: mainnet *public* market-data GET
allowed, real *orders* blocked · §④ ROLE_OUTPUT_CONTRACT · §⑤ authority files · §⑥
style). The SSOT role prompts reference it rather than duplicating, so the doctrine
has one source. The role prompts were enriched (2026-06-09) to be precise + current —
drift-prone data (dataclass fields, file lists, CLI snippets) is now "read it live"
rather than hardcoded, and `python3 scripts/prompt_drift_audit.py` must stay at 0
errors (honorific = 대표님; no `CLAUDE.md §N` citations in active prompts).

**Design principle — read-only by construction.** Investigation/verification
roles have a `tools:` allowlist of `Read, Grep, Glob` (± `Bash` only where they
must *run* tests/backtests). With no Edit/Write/Bash, "real trading is
permanently blocked" is true at the tool layer for those agents, not just by
prose.

| Agent | Tools | Role |
|---|---|---|
| `researcher` | Read/Grep/Glob/Web | Map facts before implementation (read-only) |
| `safety-reviewer` | Read/Grep/Glob | Breadth pre-pass on execution/risk (NOT a Codex replacement) |
| `backtester` | +Bash | Run backtest.py/pytest, return numbers (no edits) |
| `qa` | +Bash | Run pytest/imports/kill-switch checks (no edits) |
| `coder` | +Edit/Write/Bash | Narrow-scope implementation from lead's file list |
| `doc-curator` | Read/Edit/Write/Grep/Glob | Reconcile active docs (not PHASE_STATUS) |
| `material-analyst` | +Write(intake)/Web | Mine source material → intake record |
| `blog-writer` | +Write/Edit/Web | Draft posts from verified files |
| `blog-reviewer` | Read/Grep/Glob | Fact-check a draft (read-only) |
| `media-planner` | Read/Grep/Glob/Web | Plan visuals for a post |
| `notion-publisher` | Read/Grep/Glob | Prep + verify; lead uploads after approval |

## Doctrine (do not break)

- **Claude sub-agents = breadth/parallelism.** They share Claude's blind spots,
  so adversarial S0/S1 verification stays with **Codex** (`/codex-safety`,
  `/codex-review`, `/codex-quant`) — an independent 2nd model. See
  `.claude/rules/codex_delegation.md §2.3–§2.4`.
- The lead session owns integration and `PHASE_STATUS.md`; never run two
  writing agents on the same file.
- All agents inherit `CLAUDE.md` + `AGENTS.md` doctrine automatically and are
  additionally guarded by the PreToolUse safety hook.
