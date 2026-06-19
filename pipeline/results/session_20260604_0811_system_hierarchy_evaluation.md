# Session Result - System Hierarchy Evaluation

- Date: 2026-06-04 KST
- Mode: read-only evaluation, except this session-result record
- Goal: inspect the current CRYPTO_PROJECT file hierarchy, runtime evidence, and recent session outputs; provide a cold architecture/ops assessment.

## Files / Areas Inspected

- Authority docs: `AGENTS.md`, `pipeline/improvements/PHASE_STATUS.md`, `pipeline/improvements/PHASE_FILE_INDEX.md`, `pipeline/improvements/PROJECT_FILE_INDEX.md`.
- Latest session results: `pipeline/results/session_20260604_binance_virtual_ssot_gaps.md`, `pipeline/results/session_20260604_reduce_only_sell_ghost_short.md`, `pipeline/results/session_20260604_place_protective_disaster_orphan_cancel.md`, `pipeline/results/session_20260604_protective_writeback_no_retreat.md`, `pipeline/results/session_20260603_phase3_promotion_review.md`.
- Runtime/source structure: root entrypoints, `config/**`, `engine/**`, `scripts/**`, `tests/**`, `data/**`, `reports/**`, `pipeline/**`, `docs/**`.
- Key runtime code: `bot.py`, `engine/execute/execution/binance_virtual.py`, `engine/execute/execution/executor.py`, `engine/execute/execution/position_monitor.py`, `engine/learn/ai_native/action_executor.py`, `engine/learn/review/trade_logger.py`, `scripts/restart_bot.sh`, `scripts/cryptobot_healthcheck.py`, `scripts/session_bootstrap.py`.

## Commands / Results

- `python3 scripts/session_bootstrap.py`: PASS, but latest-session list was stale relative to actual `pipeline/results/session_20260604_*` files.
- `bash scripts/restart_bot.sh --status`: PASS, one real bot process, PID 63264.
- `python3 scripts/phase_3r_validate.py --json`: PASS, verdict `partial`; single post-patch bot process and clean ledger, but post-reload `ENTRY-FLOOR`, entry link, secured-BE, and trail-ratchet evidence not yet seen.
- `python3 scripts/crypto_ledger_audit.py --json`: PASS, `total_trades=358`, `open_positions=1`, issue counts all 0.
- `python3 scripts/ai_native_shadow_readiness.py --json`: PASS, controls ready, runtime prerequisites met, `active_evidence_count=440`.
- `python3 scripts/paired_trade_status.py --json`: PASS, `n_paired=151`, `avg_net_r=-0.3119`, `profit_factor=0.386`, no self-evolution engine cell eligible for `n>=50`.
- `python3 scripts/fill_divergence_report.py --json`: PASS, close coverage 17.1%, median absolute divergence 3.486 bps, max 100.016 bps.
- `python3 -m pytest tests/test_imp203_action_executor.py -q`: PASS, 50 passed.

## Structural Findings

1. The project has a usable source hierarchy and explicit authority chain, but the operational truth is distributed across code, runtime JSON/JSONL, reports, and session results. Treating source files alone as truth is unsafe.
2. Core behavior is concentrated in large files: `bot.py` 4453 lines, `engine/execute/execution/binance_virtual.py` 2436 lines, `engine/infra/ops/crypto_dashboard_state.py` 2649 lines, `engine/learn/review/trade_logger.py` 1152 lines, `engine/execute/execution/position_monitor.py` 1032 lines. This is the main maintainability risk.
3. Current runtime health is better than the old dashboard/healthcheck path suggests. `restart_bot.sh` uses a strict Python command regex and correctly identifies PID 63264; `cryptobot_healthcheck.py` can match unrelated Codex helper processes because it scans any `ps` line containing `bot.py` and `python`.
4. Recent 2026-06-04 execution work shows the right engineering direction: multiple pre-existing broker/SSOT race and orphan-order issues were fixed with tests and safety review. The negative signal is that these critical issues were still concentrated in one adapter, so the adapter is carrying too many responsibilities.
5. `engine/learn/ai_native/action_executor.py` contains the `IMP-ADDON-SLWB` add-on post-call SL write-back guard and tests now pass. The latest session result found during this pass still describes that issue as a separate follow-up, so documentation/session evidence is behind current disk state.
6. Phase 3 promotion is correctly deferred. Count gates are met, but quality/causal evidence is not sufficient: paired-trade net-R is negative, TP/SL outcome attribution remains confounded, and post-reload Phase 3-R evidence is still partial.
7. `data/**` is large and operationally central: 175M versus 2.9M for `engine/**`. Generated/runtime files, backups, logs, caches, and critical state coexist, so cleanup or repair must be evidence-preserving and targeted.

## Risk / Safety Assessment

- No current mainnet/live-trading leak was found in this read-only pass. The active authority board and runtime baseline remain `binance_virtual`, and `binance_virtual.py` rejects non-testnet Binance futures URLs.
- Current ledger audit is clean, but there is one open BNBUSDT short position. Any runtime-changing fix must preserve broker/state/trade-log consistency.
- The highest current risks are architectural and data-quality risks, not an immediate execution leak:
  - core execution adapter responsibility overload,
  - stale or lagging session/phase docs,
  - weak healthcheck process matching,
  - low causal quality of LLM/action attribution,
  - fill divergence coverage still too sparse for strong threshold conclusions.

## Phase Impact

- Phase status unchanged.
- Phase 3 remains ACTIVE/PARTIAL.
- Phase 5 remains PARTIAL.
- Phase 6 self-evolution remains blocked from activation despite paired-count threshold because net-R quality and per-engine sample gates are not sufficient.

## Applied Now

- Created this session result only. No runtime, `.env`, code, data ledger, or report artifact was modified.

## Ideas Found / Deferred

1. Fix `scripts/cryptobot_healthcheck.py` process matching to reuse the strict `restart_bot.sh` pattern or inspect argv tokens instead of raw substring matching. Target: 7-Q observability.
2. Update `scripts/session_bootstrap.py` / session evidence workflow so newest actual session files cannot be hidden by naming-pattern sorting or missing current-date results. Target: 7-Q cleanup/observability.
3. Add a lightweight architecture invariant report for oversized critical modules and broker responsibility boundaries. Target: 7-Q cleanup or Phase 5 hardening.
4. Record a follow-up session result for the already-present `IMP-ADDON-SLWB` action-executor guard if no dedicated result exists. Target: documentation curator / Phase evidence hygiene.
