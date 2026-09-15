# CRYPTO_PROJECT - Project File Index

> Last updated: 2026-07-19 KST
> Purpose: classify repository files and folders so new sessions do not treat historical docs, generated artifacts, or backups as active implementation truth.

---

## New Session Read Order

1. `AGENTS.md` for behavior, safety, scope, and reporting rules.
2. `PHASE.md` for the product roadmap and current milestone.
3. `01_flow_V3/PLAN.md` and the layer plan named by its cursor.
4. Latest relevant `pipeline/results/session_*` evidence.
5. This file only when classifying a path.

---

## Active Authority Files

> ⭐ 2026-07-19: 현 운영 계획 = `PHASE.md` + `01_flow_V3/`; 신규 doc 배치·가지치기 규칙 =
> [DOC_PLACEMENT.md](../../docs/governance/DOC_PLACEMENT.md).
> ⛔ `project_brain/state·knowledge`(자율 OODA 뇌·CHARTER·MISSION·306 ideas) = 2026-06-27 **은퇴**(`~/CRYPTO_project_brain_archive_20260627.tar.gz`). `docs/research/2026-08-08-frozen-surfaces/project_brain/engine`(도리)만 유지.

| File | Role |
|---|---|
| `PHASE.md` | 제품 전체 로드맵·현재 Phase·큰 다음 작업. |
| `01_flow_V3/PLAN.md` | V3 중앙 실행 큐·횡단 계약·완료 원장. |
| `01_flow_V3/CHECKLIST.md` | 대표님 지시별 수행 여부 파생 view(계획 권위 아님). |
| `01_flow_V3/<NN_*>/{Goal,plan,research}.md` | 목표형·계층 실행계약·채택 근거. |
| `docs/governance/DOC_PLACEMENT.md` | 신규 doc 배치 + 가지치기 규칙(증식 방지). |
| `~/aibrain/` | 교차프로젝트 지식·스킬·도구 + 흡수원장. |
| `docs/research/2026-08-08-frozen-surfaces/project_brain/engine/POLICY.md` · `APPROVAL.md` · `docs/research/2026-08-08-frozen-surfaces/project_brain/CHECKS.md` | 범용 가드레일·승인경계·검증(휴면 kit 中 유지 도리). |
| `AGENTS.md` | Active agent operating instructions. |
| `pipeline/board/PROJECT_FILE_INDEX.md` | File/folder role map and cleanup triage. |
| `pipeline/results/SESSION_RESULT_TEMPLATE.md` | Required session-result structure. |
| `pipeline/results/ROLE_OUTPUT_CONTRACT.md` | Required output contract for specialist role results. |
| `pipeline/material_intake/README.md` | Required workflow for source-based idea extraction. |
| `pipeline/material_intake/TEMPLATE.md` | Required template for material intake records. |
| Latest `pipeline/results/session_*` | Saved implementation/test evidence from recent sessions. |

---

## Runtime Source

| Path | Treatment |
|---|---|
| `00_auto_trade/src/auto_trade/**` | **V3 production package and app composition (라이브 SSOT).** CLI = `python3 -m auto_trade.app run --data-dir data/auto_trade_runtime` (commands: `run`/`scan-once`/`kill-manual`/`kill-clear`). |
| `config/**` | Settings and config retained after V2 purge. Do not edit `.env` values from here. |
| `~~main.py~~`, `~~bot.py~~`, `~~backtest.py~~` | **삭제됨** — V2 루트 엔트리포인트, 커밋 `5dbc104`(2026-07-20)로 purge. V3 엔트리 = `auto_trade.app`. |
| `~~trade/**~~`, `~~bot_app/**~~` | **삭제됨** — V2 라이브 트리, `5dbc104`로 purge(대표님 "V2 지워버리자"). 역사 문서만 `docs/research/2026-08-08-flow-v2-archive/flow_V2/`. |
| `scripts/**` | Operational and research scripts. Inspect script behavior before treating a script as production. |
| `scripts/markdown_to_notion_blocks.py` | Converts reviewed blog Markdown drafts into Notion block JSON plans before publishing. |
| `scripts/diagnostics/prompt_drift_audit.py` | Audits active agent, prompt, and orchestrator files for stale prompt patterns. |
| `scripts/impact_scope.py` | Classifies changed files into impact scopes, required roles, and recommended checks. |
| `scripts/research/task_packet.py` | Generates a standard work-start task packet from goal, target files, active Phase, and impact scope. |
| `scripts/safety_invariant_check.py` | Scans execution-sensitive changes for mainnet endpoint, live flag, precision, and LLM action safety hints. |
| `scripts/research/session_bootstrap.py` | Prints current Phase, next task, latest session results, and standard preflight checks for new sessions. |
| `scripts/llm_action_ledger.py` | Validates and summarizes AI Native action journal records. |
| `pipeline/prompts/**` | Reusable prompts for specialized agent roles and workflows. |
| `tests/**` | Regression and feature tests. Prefer targeted tests plus relevant safety tests after edits. |
| `utils/**` | Small shared helpers. |

---

## Current Documentation

| Path | Treatment |
|---|---|
| `README.md` | Current high-level project entrypoint. |
| `docs/architecture/trading_pipeline_diagram.html` | V3 visual system map (detail). Not a Phase or CLI authority. Supersedes removed V2 HTMLs (2026-07-25). |
| `~/aibrain/domains/invest/crypto/{references,research}` | 재사용 지식(참고문헌·리서치) — 2026-07-04 docs/에서 aibrain 백과사전 이관. 프로젝트엔 포인터만. |
| `docs/strategy/**` | Strategy/design reference. |
| `docs/reviews/**` | Historical implementation reviews. Verify current code before acting on old findings. |
| `pipeline/material_intake/**` | Source-based idea extraction records. Use as intake evidence; promote concrete ideas to `REGISTRY.md` before treating them as backlog. |
| `pipeline/prompts/material_idea_analyst.md` | Prompt to analyze user-provided materials against current code and extract Phase-routed ideas. |
| `pipeline/prompts/researcher.md` | Read-only prompt for codebase/source research before implementation. |
| `pipeline/prompts/execution_safety_auditor.md` | Read-only prompt for broker/order/risk/TP-SL/Binance endpoint/LLM action safety review. |
| `pipeline/prompts/documentation_curator.md` | Prompt for Phase, REGISTRY, orchestrator, prompt, file-index, and session-result consistency cleanup. |
| `pipeline/prompts/blog_writer.md` | Prompt for CRYPTO_PROJECT blog draft generation. |
| `pipeline/prompts/blog_reviewer.md` | Prompt for blog draft review before publication. |
| `pipeline/prompts/media_planner.md` | Prompt for blog diagrams, screenshots, charts, and media planning. |
| `pipeline/prompts/notion_publisher.md` | Prompt for explicit user-approved Notion publishing. |
| `pipeline/orchestrator.md` | Role routing guide for choosing Researcher, Coder, QA, Backtester, Material Idea Analyst, Execution/Safety Auditor, and Documentation Curator passes. |

---

## Historical / Reference Only

| Path | Treatment |
|---|---|
| `docs/HANDOFF_CODEX.md` | Technical handoff snapshot. Actionable backlog has been imported into `PHASE.md`; do not infer active Phase from it. |
| `CLAUDE.md` | Historical Claude context. Active instructions live in `AGENTS.md`. |
| `docs/LEAD.md` | Historical lead notes. |
| `pipeline/results/_archive/briefs/**` | Historical round briefs. |
| `pipeline/blog/*.md` | Historical root-level blog drafts. New drafts should go under `pipeline/blog/drafts/`. |
| `pipeline/blog/drafts/**` | Active blog draft workspace. |
| `pipeline/blog/published/**` | Published or publication-ready blog copies. |
| `pipeline/blog/drafts/assets/**` | Blog media assets generated or collected for drafts. |
| `pipeline/results/_archive/rounds/**` | Historical round reports. |
| `pipeline/results/_archive/session_reports/**` | Historical session reports. |
| `pipeline/results/session_20260525_phase_board_audit.md` | Superseded report preserved for audit history. |
| `pipeline/results/session_20260525_phase_sequence_correction.md` | Superseded report preserved for audit history. |

---

## Runtime / Generated Data

| Path | Treatment |
|---|---|
| `data/backtest_cache/**` | Cached backtest market data. Large and generated; do not delete unless rebuilding cache is the task. |
| `data/state/**` | Runtime state. Do not delete during ordinary code work. |
| `data/*.jsonl`, `data/*.json` | Runtime logs, action history, queues, and state. Empty JSONL files can be valid placeholders. |
| `reports/**` | Backtest, order, and journal outputs. Use for evidence; avoid deleting unless archive/retention cleanup is requested. |
| `pets/**` | Generated Codex pet assets and work directories. Not part of trading runtime. |
| `.pytest_cache/**` | Test cache. Generated; not a source of truth. |
| `.claude/**` | Local Claude config. Not a project runtime source. |

---

## Sensitive / Do Not Auto-Edit

| Path | Rule |
|---|---|
| `.env` | Do not change values unless the user explicitly asks. Comments may be edited only when requested or required by the active Phase. |
| `.env.bak.*` | Sensitive backups. Do not delete or modify without explicit approval. |
| API keys, credentials, private tokens | Never log, copy, or rewrite. |

---


## Cleanup Rules

1. Prefer classification over deletion when a file may contain evidence, credentials, runtime state, or backtest data.
2. Delete only generated noise that is clearly not project evidence, such as `.DS_Store`.
3. Do not merge historical session reports into active docs; import only actionable status into `PHASE.md` and keep the source report as evidence.
4. Do not rewrite broad docs just for formatting. Fix stale operational facts, Phase conflicts, and unsafe examples.
5. When a cleanup changes active guidance, create a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`.
