# CRYPTO_PROJECT - Project File Index

> Last updated: 2026-05-25 KST
> Purpose: classify repository files and folders so new sessions do not treat historical docs, generated artifacts, or backups as active implementation truth.

---

## New Session Read Order

1. `AGENTS.md` for behavior, safety, scope, and reporting rules.
2. `pipeline/board/PHASE_STATUS.md` for current Phase and next task.
3. `pipeline/board/PHASE_FILE_INDEX.md` when old Phase labels conflict.
4. This file when deciding whether a file is active source, reference-only, generated output, or cleanup candidate.
5. Latest `pipeline/results/session_*` report when another session may have changed status.
6. `pipeline/material_intake/**` when the task starts from user-provided source material.

---

## Active Authority Files

> ⭐ 2026-06-27: 현 운영 = `PHASE_STATUS` + `flow/` + memory + `~/aibrain/library`. **신규 doc 배치·가지치기 규칙 = [DOC_PLACEMENT.md](DOC_PLACEMENT.md)**(쓰기측; 이 파일은 읽기측 분류).
> ⛔ `project_brain/state·knowledge`(자율 OODA 뇌·CHARTER·MISSION·306 ideas) = 2026-06-27 **은퇴**(`~/CRYPTO_project_brain_archive_20260627.tar.gz`). `project_brain/engine`(도리)만 유지.

| File | Role |
|---|---|
| `pipeline/board/PHASE_STATUS.md` | **현 운영 권위** — Phase 보드·다음작업·컴포넌트 상태. |
| `flow/<layer>/<pkg>.md` | 슬라이스 작업 SSOT(조사·계획·구현, 날짜 누적). |
| `pipeline/board/DOC_PLACEMENT.md` | 신규 doc 배치 + 가지치기 규칙(증식 방지). |
| `~/aibrain/library/` | 교차프로젝트 지식·스킬·도구 + 흡수원장. |
| `project_brain/engine/POLICY.md` · `APPROVAL.md` · `project_brain/CHECKS.md` | 범용 가드레일·승인경계·검증(휴면 kit 中 유지 도리). |
| `AGENTS.md` | Active agent operating instructions. |
| `pipeline/board/PHASE_STATUS.md` | Only active Phase board and next-task source. |
| `pipeline/board/PHASE_FILE_INDEX.md` | Legacy Phase label mapping and Phase-document authority order. |
| `pipeline/board/PHASE_GATE_CHECKLISTS.md` | Phase completion checklist companion; not a replacement for `PHASE_STATUS.md`. |
| `pipeline/board/PROJECT_FILE_INDEX.md` | File/folder role map and cleanup triage. |
| `pipeline/results/SESSION_RESULT_TEMPLATE.md` | Required session-result structure. |
| `pipeline/results/ROLE_OUTPUT_CONTRACT.md` | Required output contract for specialist role results. |
| `pipeline/material_intake/README.md` | Required workflow for source-based idea extraction. |
| `pipeline/material_intake/TEMPLATE.md` | Required template for material intake records. |
| `pipeline/tasks/<date>_<slug>.md` | 지시 1건 in-flight 작업 스크래치(설계계획→구현). 임시 — 완료시 distill(설계→flow·증거→results·Phase→board) 후 삭제. README=lifecycle. |
| Latest `pipeline/results/session_*` | Saved implementation/test evidence from recent sessions. |

---

## Runtime Source

| Path | Treatment |
|---|---|
| `main.py` | CLI smoke/health entrypoint. Actual parser currently has `--health`, `--once`, `--no-execute`, `--live-data`, and `--daily-bias`; no `--mode` flags. |
| `bot.py` | Long-running bot/runtime loop. |
| `backtest.py` | Backtest entrypoint. |
| `config/**` | Settings, profiles, universe, and trading-mode config. Do not edit `.env` values from here. |
| `engine/**` | Core scanner, analysis, signal, risk, execution, review, AI-native, state, and monitor modules. |
| `scripts/**` | Operational and research scripts. Inspect script behavior before treating a script as production. |
| `scripts/markdown_to_notion_blocks.py` | Converts reviewed blog Markdown drafts into Notion block JSON plans before publishing. |
| `scripts/prompt_drift_audit.py` | Audits active agent, prompt, and orchestrator files for stale prompt patterns. |
| `scripts/impact_scope.py` | Classifies changed files into impact scopes, required roles, and recommended checks. |
| `scripts/task_packet.py` | Generates a standard work-start task packet from goal, target files, active Phase, and impact scope. |
| `scripts/safety_invariant_check.py` | Scans execution-sensitive changes for mainnet endpoint, live flag, precision, and LLM action safety hints. |
| `scripts/session_bootstrap.py` | Prints current Phase, next task, latest session results, and standard preflight checks for new sessions. |
| `scripts/phase_gate_checklist.py` | Prints completion gate checklists from `PHASE_GATE_CHECKLISTS.md`. |
| `scripts/llm_action_ledger.py` | Validates and summarizes AI Native action journal records. |
| `pipeline/prompts/**` | Reusable prompts for specialized agent roles and workflows. |
| `tests/**` | Regression and feature tests. Prefer targeted tests plus relevant safety tests after edits. |
| `utils/**` | Small shared helpers. |

---

## Current Documentation

| Path | Treatment |
|---|---|
| `README.md` | Current high-level project entrypoint. |
| `docs/architecture/SYSTEM_ARCHITECTURE.md` | Long-lived architecture map. Keep CLI examples synchronized with `main.py --help`. |
| `docs/architecture/system_overview.html` | Visual architecture reference only. Not a Phase or CLI authority. |
| `system_architecture.html` | Root visual architecture reference preserved for historical handoff links. Not a Phase or CLI authority. |
| `docs/research/**` | Research reference. |
| `docs/strategy/**` | Strategy/design reference. |
| `docs/reviews/**` | Historical implementation reviews. Verify current code before acting on old findings. |
| `pipeline/material_intake/**` | Source-based idea extraction records. Use as intake evidence; promote concrete ideas to `REGISTRY.md` before treating them as backlog. |
| `pipeline/prompts/material_idea_analyst.md` | Prompt to analyze user-provided materials against current code and extract Phase-routed ideas. |
| `pipeline/prompts/researcher.md` | Read-only prompt for codebase/source research before implementation. |
| `pipeline/prompts/execution_safety_reviewer.md` | Read-only prompt for broker/order/risk/TP-SL/Binance endpoint/LLM action safety review. |
| `pipeline/prompts/documentation_curator.md` | Prompt for Phase, REGISTRY, orchestrator, prompt, file-index, and session-result consistency cleanup. |
| `pipeline/prompts/blog_writer.md` | Prompt for CRYPTO_PROJECT blog draft generation. |
| `pipeline/prompts/blog_reviewer.md` | Prompt for blog draft review before publication. |
| `pipeline/prompts/media_planner.md` | Prompt for blog diagrams, screenshots, charts, and media planning. |
| `pipeline/prompts/notion_publisher.md` | Prompt for explicit user-approved Notion publishing. |
| `pipeline/orchestrator.md` | Role routing guide for choosing Researcher, Coder, QA, Backtester, Material Idea Analyst, Execution/Safety Reviewer, and Documentation Curator passes. |

---

## Historical / Reference Only

| Path | Treatment |
|---|---|
| `docs/HANDOFF_CODEX.md` | Technical handoff snapshot. Actionable backlog has been imported into `PHASE_STATUS.md`; do not infer active Phase from it. |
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

## Cleanup Findings From 2026-05-25 Audit

| Item | Decision |
|---|---|
| Stale `--mode`, `--paper-execute`, and `--binance-virtual-execute` examples in current docs | Replace with the actual `main.py --help` CLI. |
| `pipeline/board/README.md` next-task text still pointing to Phase 2-C | Update to Phase 2-D. |
| `pipeline/board/REGISTRY.md` top status still pointing to Phase 2C-C | Update from the saved Phase 2-C session result. |
| `.DS_Store` files | Safe generated metadata cleanup candidate. |
| `.env.bak.*` | Preserve unless the user explicitly approves secret-backup cleanup. |
| `data/backup_2026-05-18` | Preserve unless a dedicated data-retention cleanup is requested. |
| Empty `data/*_history.jsonl` files | Preserve as valid log/history placeholders. |
| Pet generated run folders | Preserve unless a pet asset cleanup task is requested. |

---

## Cleanup Rules

1. Prefer classification over deletion when a file may contain evidence, credentials, runtime state, or backtest data.
2. Delete only generated noise that is clearly not project evidence, such as `.DS_Store`.
3. Do not merge historical session reports into active docs; import only actionable status into `PHASE_STATUS.md` and keep the source report as evidence.
4. Do not rewrite broad docs just for formatting. Fix stale operational facts, Phase conflicts, and unsafe examples.
5. When a cleanup changes active guidance, create a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`.
