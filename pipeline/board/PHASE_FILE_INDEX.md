# CRYPTO_PROJECT - Phase File Index

> Last updated: 2026-05-25 KST
> Purpose: prevent old Claude/round/registry Phase labels from overriding the current v2 execution board.

---

## Authority Order

| Rank | File | Role |
|---|---|---|
| 0 | `project_brain/AUTHORITY.md` + `project_brain/state/backlog/` | ⭐ 2026-06-06 신규 운영층. **활성 backlog SSOT = `project_brain/state/backlog/` (AB-####)**; AUTHORITY.md 가 Phase 권위로 phase/PROGRESS 를 가리킨다. |
| 1 | `pipeline/board/phase/PROGRESS.md` | Current v2 execution Phase, next work, and legacy label mapping. This is the only active Phase authority. |
| 2 | `pipeline/results/session_*` | Saved evidence from other sessions. Use to update `phase/PROGRESS.md`. |
| 3 | `pipeline/board/REGISTRY.md` | Detailed IMP backlog and historical status. Phase numbers here are backlog labels. |
| 4 | `pipeline/board/PROJECT_FILE_INDEX.md` | Repository file/folder role map and cleanup triage. Use it to avoid stale docs, generated files, and secret backups. |
| 5 | `HANDOFF_CODEX.md`, `CLAUDE.md`, `LEAD.md`, `pipeline/rounds/**` | Historical/context references. Do not infer active Phase from these files. |

---

## Current Execution Phases v2

| Phase | Status | Notes |
|---|---|---|
| Phase 0 | DONE | Runtime safety and testnet baseline. Regression guard only. |
| Phase 1 | DONE | Entry signal, tier, risk, and logging foundation. |
| Phase 2 | DONE | Policy evidence and tier quality. Keep as regression guard while Phase 3 uses the evidence. |
| Phase 3 | ACTIVE | LLM dynamic position manager operationalization. Next task: Phase 3 AI Native action evidence collection in explicit paper-shadow mode or current `binance_virtual_applied` mode, as reported by `phase/PROGRESS.md`. |
| Phase 4 | PARTIAL | Backtest/shadow fidelity and validation pipeline. |
| Phase 5 | PARTIAL | Execution hardening and exchange-native protection on Binance virtual/testnet only. |
| Phase 6 | BLOCKED | Data-driven self-evolution and policy tuning; blocked on data and Phase 4/5 validation. |
| Phase 7 | DEFERRED | Cleanup, OpenAI API adoption, WS execution, and other later infrastructure. |

---

## Legacy Label Mapping

| Legacy Label | Current Treatment |
|---|---|
| `Phase 2C` | Now Phase 2. Old 2C-A/B/C/D/E are Phase 2-A/B/C/D/E and Phase 2 is DONE in the v2 board. |
| `Phase 7` | Split mainly into Phase 3 for AI Native operations and Phase 6 for self-evolution/data tuning. |
| `Registry Phase 8` | Hook backlog. Map each item to Phase 3, Phase 4, Phase 5, or Phase 7 by runtime target. |
| `Registry Phase 9` | Now Phase 6 and still blocked until data/backtest prerequisites are met. |
| `OpenAI API adoption` | Phase 7 deferred decision. |

---

## Processed / Reference Phase Files

These files may contain the word "Phase", but they are not active execution boards.

| File | Treatment | Reason |
|---|---|---|
| `HANDOFF_CODEX.md` | Reference only | Technical snapshot. Remaining actionable items have been imported into `phase/PROGRESS.md`. |
| `CLAUDE.md` | Reference only | Historical Claude context. Use only for evidence, not current phase order. |
| `LEAD.md` | Reference only | Older lead notes and phase language. Do not use for active order. |
| `pipeline/rounds/**` | Processed history | Round reports are historical evidence. |
| `pipeline/session_reports/**` | Processed history | Session KPI reports are historical evidence. |
| `pipeline/results/session_20260525_phase_board_audit.md` | Superseded | Preserved but superseded by v2 roadmap rebuild. |
| `pipeline/results/session_20260525_phase_sequence_correction.md` | Superseded | Preserved as the correction that led to the v2 mapping. |
| `pipeline/results/session_20260525_phase_roadmap_rebuild.md` | Current rebuild record | Documents the v2 phase reconstruction. |
| `pipeline/board/PROJECT_FILE_INDEX.md` | File-role index | Separates active authorities, runtime code, historical docs, generated artifacts, and cleanup candidates. |

---

## Backlog / Idea Phase Files

| File group | Treatment | How to use |
|---|---|---|
| `pipeline/board/REGISTRY.md` | Backlog registry | Use IMP details and status, but do not copy its Phase number into active Phase automatically. |
| `~/aibrain/domains/invest/crypto/ideas/*.md` | Idea detail | Use only when the active work needs that IMP. |
| `~/aibrain/domains/invest/crypto/projects/IMP-075_MASTER_REDESIGN.md` | Reference design | Processed design record; pull only relevant implementation details. |
| `pipeline/board/IMP-200_AI_NATIVE_CORE.md` | Reference design | AI Native roadmap reference; map actionable items to Phase 3 or later. |

---

## Research / Strategy Phase Files

| File group | Treatment | How to use |
|---|---|---|
| `~/aibrain/domains/invest/crypto/{references,research}` | 재사용 지식 — 2026-07-04 aibrain 이관(docs/research 삭제) | Not project execution Phase. |
| `docs/strategy/**` | Strategy/design reference | Not active Phase. |
| `pipeline/briefs/**` | Historical brief | Not active Phase. |
| `pipeline/blog/**` | Historical narrative | Not active Phase. |

---

## Update Rule

When a new session report mentions a Phase:

1. Check whether it refers to the current v2 execution sequence or to a legacy/registry label.
2. If it is a legacy/registry label, map it through `phase/PROGRESS.md`.
3. If it changes implementation status, update `phase/PROGRESS.md` first.
4. Update `REGISTRY.md` only for IMP-level status changes or detailed backlog evidence.
