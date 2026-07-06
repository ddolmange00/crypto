# .claude/agents — CRYPTO_PROJECT native sub-agents

Project-scoped Claude Code sub-agents. Each is a thin native wrapper around the
canonical role spec in `pipeline/prompts/<role>.md` (SSOT) — the body summarizes
the role and points back to the prompt so content never drifts.

> **🔗 aibrain 통일 표준 상속(2026-07-02):** 규율·원형·소환·검수·파이프라인 = `~/aibrain/main/agents/`(DOCTRINE·ROLES·DISPATCH·REVIEW·deep-review.js) + `~/aibrain/main/instructions/PIPELINE.md`. **전역 에이전트**(모든 프로젝트 자동 소환) `~/.claude/agents/`: `code-reviewer`·`test-auditor`(범용 검수) — CRYPTO 11개 도메인 에이전트와 병용. ⚠️ **전역 `researcher` ↔ 본 프로젝트 `researcher` 이름충돌 → 프로젝트가 오버라이드**(의도적: CRYPTO researcher=코드전용 no-Bash, 웹조사는 agent-reach 직접). CRYPTO 도메인 에이전트(safety-reviewer·backtester 등)는 전역이 대체 못 함(보존).

**Shared doctrine (always-on).** Every wrapper references
`pipeline/prompts/_SHARED_DOCTRINE.md` (§⓪ owner-intent/architecture-before-example · §① fact-discipline 0-A/0-D · §② role-division
breadth-vs-independent-S0/S1 · §③ safety boundary: mainnet *public* market-data GET
allowed, real *orders* blocked · §④ ROLE_OUTPUT_CONTRACT · §⑤ authority files · §⑥
style). The SSOT role prompts reference it rather than duplicating, so the doctrine
has one source. The role prompts were enriched (2026-06-09) to be precise + current —
drift-prone data (dataclass fields, file lists, CLI snippets) is now "read it live"
rather than hardcoded, and `python3 scripts/diagnostics/prompt_drift_audit.py` must stay at 0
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
| `quant-reviewer` | Read/Grep/Glob | Adversarial REFUTE lens: formula/sign/lookahead/fee/sample-size/attribution/NaN — 2-lens standard pair with safety-reviewer |
| `backtester` | +Bash | Run backtest.py/pytest, return numbers (no edits). Use after signal/risk/param changes needing numeric proof (PF/win rate/MDD) — distinct from quant-reviewer's formula REFUTE |
| `qa` | +Bash | Run pytest/imports/kill-switch checks (no edits). Use after any implementation for regression confirmation (or lead runs directly) |
| `coder` | +Edit/Write/Bash | Narrow-scope implementation from lead's file list |
| `doc-curator` | Read/Edit/Write/Grep/Glob | Reconcile active docs (not phase/PROGRESS) |
| `material-analyst` | +Write(intake)/Web | Mine source material → intake record |
| `blog-writer` | +Write/Edit/Web | Draft posts from verified files |
| `blog-reviewer` | Read/Grep/Glob | Fact-check a draft (read-only) |
| `media-planner` | Read/Grep/Glob/Web | Plan visuals for a post |
| `notion-publisher` | Read/Grep/Glob | Prep + verify; lead uploads after approval |

## Doctrine (do not break)

- **Examples are not implementation targets by default.** 대표님 examples/strategy names/cases
  must be generalized into the system layer and common contract first. Strategies
  produce opinion/evidence for Thesis; they do not submit orders or create execution paths.
- **Skill-aware by default.** Use installed skills/plugins/connectors before custom workflows:
  OpenAI/Codex questions -> `openai-docs`; browser/UI -> Browser or `playwright`;
  external web/social/video/RSS research -> `agent-reach` plus `agent-reach doctor --json`;
  public blocked/WAF URL diagnostics -> guarded `insane-search`;
  `/goal` / bounded execution contracts -> `qiaomu-goal-meta-skill` plus `.claude/commands/goal.md`;
  docs/slides/sheets/PDF -> Documents/Presentations/Spreadsheets/pdf; security -> security skills;
  bugs -> `systematic-debugging`; completion claims -> `verification-before-completion`;
  testable behavior changes -> `test-driven-development`; public prose cleanup -> `humanizer-zh`.
  Installed Superpowers-derived skills are individual Codex skills only. Agent-Reach is installed
  core-only; cookie/login channels stay task-gated. Insane Search is installed only as a guarded
  Codex skill; full Claude plugin/marketplace flow, automatic dependency install, browser-cookie
  import, and login/paywall bypass stay gated. Qiaomu Goal Meta Skill is installed only as a guarded
  Codex skill and upgrades `/goal` preflight contracts without replacing project execution rules.
  claude-mem, GitNexus, and Superpowers full plugin/hooks
  remain reference-only until vetted and explicitly approved for install under `AGENTS.md`.
- **Claude sub-agents = breadth/parallelism.** They share Claude's blind spots,
  so adversarial S0/S1 verification goes to the **independent review stack**
  (`/deep-review` + `/indie-review` — local non-Claude model). See
  `.claude/rules/review_stack.md §1·§6`.
- The lead session owns integration and `pipeline/board/phase/PROGRESS.md`; never run two
  writing agents on the same file.
- All agents inherit `CLAUDE.md` + `AGENTS.md` doctrine automatically and are
  additionally guarded by the PreToolUse safety hook.
