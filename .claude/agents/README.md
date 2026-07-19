# .claude/agents — CRYPTO_PROJECT native sub-agents

Project-scoped Claude Code sub-agents. Each is a thin native wrapper around the
canonical role spec in `pipeline/prompts/<role>.md` (SSOT) — the body summarizes
the role and points back to the prompt so content never drifts.

> **🔗 aibrain 통일 표준 상속(2026-07-02):** 규율·원형·소환·검수·파이프라인 = `~/aibrain/main/agents/`(DOCTRINE·ROLES·DISPATCH·REVIEW·deep-review.js) + `~/aibrain/main/instructions/PIPELINE.md`. **전역 에이전트**(모든 프로젝트 자동 소환) `~/.claude/agents/`: `code-reviewer`·`test-auditor`(범용 검수) — CRYPTO 11개 도메인 에이전트와 병용. ⚠️ **전역 `researcher` ↔ 본 프로젝트 `researcher` 이름충돌 → 프로젝트가 오버라이드**(의도적: CRYPTO researcher=코드전용 no-Bash, 웹조사는 agent-reach 직접). CRYPTO 도메인 에이전트(safety-auditor·backtester 등)는 전역이 대체 못 함(보존).

**Shared doctrine (always-on).** Every wrapper references
`pipeline/prompts/_SHARED_DOCTRINE.md` (§⓪ owner-intent/architecture-before-example · §① fact-discipline 0-A/0-D · §② role-division
breadth-vs-independent-S0/S1 · §③ safety boundary: mainnet *public* market-data GET
allowed, real *orders* blocked · §④ ROLE_OUTPUT_CONTRACT · §⑤ authority files · §⑥
style). The SSOT role prompts reference it rather than duplicating, so the doctrine
has one source. The role prompts were enriched (2026-06-09) to be precise + current —
drift-prone data (dataclass fields, file lists, CLI snippets) is now "read it live"
rather than hardcoded, and `python3 scripts/diagnostics/prompt_drift_audit.py` must stay at 0
errors (honorific = 대표님; active prompts cite AGENTS.md / PHASE.md / 01_flow_V3 sections).

**Design principle — read-only by construction.** Investigation/verification
roles have a `tools:` allowlist of `Read, Grep, Glob` (± `Bash` only where they
must *run* tests/backtests). With no Edit/Write/Bash, "real trading is
permanently blocked" is true at the tool layer for those agents, not just by
prose.

| Agent | Tools | Role |
|---|---|---|
| `researcher` | Read/Grep/Glob/Web | Map facts before implementation (read-only) |
| `safety-auditor` | Read/Grep/Glob (opus) | Breadth safety audit on execution/risk (구 safety-reviewer, 2026-07-11 개명 — VERIFY -auditor 계약) |
| `quant-reviewer` | Read/Grep/Glob | Adversarial REFUTE lens: formula/sign/lookahead/fee/sample-size/attribution/NaN — 2-lens standard pair with safety-auditor |
| `onchain-analyst` | Read/Grep/Glob (opus) | Interpret on-chain/derivatives signals (funding/OI/LSR/CVD/liquidation) — reflexivity/noise/provenance lens. Interprets only; never pulls data or trades (aibrain domains/invest 템플릿 각색) |
| `backtester` | +Bash | **[DORMANT — V2 backtest.py purged 2026-07-20, no V3 backtest CLI yet]** Numeric proof (no edits). Today only `pytest tests/auto_trade` runs; realized economics = post-hoc `learn/attribution.py` on paper-shadow data (not a backtest). Reactivates when a V3 backtest/replay tool is built |
| `qa` | +Bash | Run pytest/imports/kill-switch checks (no edits). Use after any implementation for regression confirmation (or lead runs directly) |
| `coder` | +Edit/Write/Bash | Narrow-scope implementation from lead's file list |
| `doc-curator` | Read/Edit/Write/Grep/Glob | Reconcile active docs (not PHASE.md status) |
| `material-analyst` | +Write(intake)/Web | Mine source material → intake record |
| `blog-writer` | +Write/Edit/Web | Draft posts from verified files |
| `blog-reviewer` | Read/Grep/Glob | Fact-check a draft (read-only) |
| `media-planner` | Read/Grep/Glob/Web | Plan visuals for a post |
| `notion-publisher` | Read/Grep/Glob | Prep + verify; lead uploads after approval |

## Doctrine (do not break)

- **Examples are not implementation targets by default.** 대표님 examples/strategy names/cases
  must be generalized into the system layer and common contract first. Strategies
  produce opinion/evidence for Thesis; they do not submit orders or create execution paths.
- **Skill-aware by default.** Use installed skills/plugins/connectors before custom
  workflows. 현행 스킬 지도 SSOT = `~/aibrain/main/skills/README.md`(핵심 6무브 + 2군 +
  승격 스킬 + §프로젝트 배포 매핑) — 여기 목록을 복제하지 않는다(드리프트 방지).
  자주 쓰는 라우팅: 외부 웹/소셜 조사 -> `investigate`(+`agent-reach`); 버그 ->
  `systematic-debugging`/`root-cause-trace`; 검수 finding 판별 -> `fp-check`; 동류 버그
  전수 -> `variant-analysis`; 목표 계약 -> `goal-lock`. (구 Codex-시대 스킬 서술은
  2026-07-11 제거 — 해당 도구들은 은퇴/미설치.)
- **Claude sub-agents = breadth/parallelism.** They share Claude's blind spots,
  so adversarial S0/S1 verification goes to the **independent review stack**
  (`/deep-review` + `/indie-review` — local non-Claude model). See
  `.claude/rules/review_stack.md §1·§6`.
- The lead session owns integration and `PHASE.md`/`01_flow_V3/PLAN.md` status; never run two
  writing agents on the same file.
- All agents inherit `CLAUDE.md` + `AGENTS.md` doctrine automatically and are
  additionally guarded by the PreToolUse safety hook.
