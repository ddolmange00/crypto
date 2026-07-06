# CRYPTO_PROJECT - Phase Gate Checklists

Use this file before marking a Phase item `DONE`. `pipeline/board/phase/PROGRESS.md` remains the
active Phase board; this file is a checklist companion.

## Universal Done Gate

- Session result exists under `pipeline/results/session_*`.
- Changed files are listed.
- Files inspected are listed.
- Relevant tests ran and exact results are recorded.
- Risk/safety checks are recorded.
- Prompt/process changes ran `python3 scripts/prompt_drift_audit.py`.
- Execution/risk/LLM/config/runtime changes ran
  `python3 scripts/safety_invariant_check.py --paths <changed files>`.
- Fixable errors, risks, and safety issues are resolved.
- Any unresolved item is a blocker requiring 대표님 decision, external
  credentials/data, or scope decision.

## Phase 2-D - Small-Alt Event-Momentum Hard Gate

- Extends existing `alt_gate` / `alt_score`; no parallel gate.
- Small-alt entries require RVOL evidence.
- Small-alt entries require quote-volume evidence.
- Small-alt entries require spread stability evidence.
- Small-alt entries require orderbook or TFI alignment evidence.
- Liquidation-risk check is part of approval/rejection.
- Symbol-tier policy approval is required.
- Rejection cases are schema-tested.
- No policy relaxation without saved evidence.

## Phase 2-E - Small-Alt Promotion Workflow

- Shadow winner record exists.
- Backtest queue item is created from shadow evidence.
- Reviewed candidate record is created.
- Manual approval is required before policy relaxation.
- Promotion cannot edit live/mainnet behavior.

## Phase 3-A - LLM Signal-Score Context Hook

- `evaluate_position()` receives fresh same-direction signal score.
- `evaluate_position()` receives fresh opposite-direction signal score.
- Stale/missing signal scores fall back safely.
- LLM input context records score freshness.
- Parser/schema tests cover malformed or stale score context.
- ActionExecutor and safety clamps remain final authority.

## Phase 3 Paper-Shadow Action Outcome Validation

- AI Native action journal exists and validates required schema fields.
- Journal actions are restricted to the allowed LLM action enum.
- Dry-run records exist for the observation window.
- Dry-run records never mark broker execution as true and do not include broker order metadata.
- Fallback, risk flags, action mix, and latest dry-run timestamp are summarized.
- Observation evidence is not used to relax policy or promote live/mainnet behavior.
- ActionExecutor/risk tests and safety invariant checks pass.

## Phase 4-A - Simulator `alt_gate` Integration

- Simulator applies live-equivalent `alt_gate` logic.
- Backtest output records gate rejection reasons.
- Existing backtest metrics remain reproducible.
- At least one regression test proves gated opportunities are not overcounted.

## Phase 5-A - Exchange-Native Protective Orders

- Binance Futures testnet only.
- No mainnet fallback.
- Native STOP/TP orders are reduce-only.
- Local SL/TP metadata reconciles with broker/testnet state.
- Partial fill, reject, timeout, disconnect, and duplicate submission cases are tested.
- Restart/recovery checks broker/testnet truth before taking management action.
