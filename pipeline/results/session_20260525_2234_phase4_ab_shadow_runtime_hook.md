# Session Result - Phase 4 A/B Shadow Runtime Hook

1. Work goal:
Phase 4 remaining work: connect A/B shadow preset validation to the runtime scan loop without changing active execution policy, and preserve enough context for later candidate review.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/PHASE_FILE_INDEX.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/results/session_20260525_2110_algorithm_candidate_lab.md`
- `pipeline/results/session_20260525_2040_nightly_backtest_runner.md`
- `pipeline/results/session_20260525_1848_simulator_alt_gate_integration.md`
- `bot.py`
- `engine/learn/review/shadow_runner.py`
- `engine/learn/review/shadow_preset_runtime.py`
- `engine/infra/backtest/engine_presets.py`
- `engine/decide/signal/crowded_squeeze_signal.py`
- `engine/decide/signal/donchian_volume_breakout_signal.py`
- `engine/decide/signal/session_range_breakout_signal.py`
- `engine/decide/signal/long_short_ratio_signal.py`
- `engine/observe/scanner/market_data.py`
- `tests/test_shadow_runner.py`
- `tests/test_shadow_preset_runtime.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_backtest_alt_gate_integration.py`

3. Files changed:
- `bot.py`
- `engine/learn/review/shadow_runner.py`
- `engine/learn/review/shadow_preset_runtime.py`
- `tests/test_shadow_runner.py`
- `tests/test_shadow_preset_runtime.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/results/session_20260525_2234_phase4_ab_shadow_runtime_hook.md`

4. Summary of implementation:
- Added a default-off Phase 4 A/B shadow preset hook in `bot.py`.
- Added `engine/learn/review/shadow_preset_runtime.py` to load `CRYPTO_AB_SHADOW_ENABLED`, `CRYPTO_AB_SHADOW_PRESETS`, score floor, horizon, and dedup settings.
- The hook evaluates alternate presets per snapshot, skips the active preset, applies `alt_gate`, and records only would-enter rows through `shadow_runner`.
- The hook never appends shadow candidates to the live `candidates` list and never calls executor, broker, risk submit, or order placement.
- Default-off candidate engines for `SQUEEZE_LAB`, `BREAKOUT_LAB`, and `SESSION_RANGE_LAB` are forced on only inside the shadow evaluator, so `.env` live runtime flags do not need to be enabled.
- Extended shadow rows with `engine_name` and `context_meta` containing funding rate, OI change, long/short ratio, liquidation, mark price, regime, and selected microstructure values.
- Added `compute_summary(shadow_kind=...)` so A/B preset rows and blocked-opportunity rows can be separated during review.
- Updated Phase and candidate docs to document the runtime hook, default-off controls, evidence limits, and remaining enriched OI/LSR validation gap.

5. Tests run:
- `python3 -m py_compile bot.py engine/learn/review/shadow_runner.py engine/learn/review/shadow_preset_runtime.py tests/test_shadow_runner.py tests/test_shadow_preset_runtime.py`
- `python3 -m pytest tests/test_shadow_runner.py tests/test_shadow_preset_runtime.py -q`
- `python3 -m pytest tests/test_shadow_runner.py tests/test_shadow_preset_runtime.py tests/test_b1_b2_b3_runtime_registration.py tests/test_backtest_alt_gate_integration.py -q`
- `python3 scripts/safety_invariant_check.py --paths bot.py engine/learn/review/shadow_runner.py engine/learn/review/shadow_preset_runtime.py tests/test_shadow_runner.py tests/test_shadow_preset_runtime.py pipeline/improvements/PHASE_STATUS.md pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `python3 scripts/prompt_drift_audit.py`
- `python3 scripts/crypto_ledger_audit.py --json`
- `python3 scripts/ai_native_shadow_readiness.py --json`
- `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols BTCUSDT --timeframes 15m --years 1 --dry-run --json`
- Conflict-marker scan on changed files.

6. Exact test results:
- `py_compile`: PASS
- Shadow runner/runtime tests: `18 passed`
- Extended Phase 4 regression set: `28 passed`
- `safety_invariant_check`: PASS
- `prompt_drift_audit`: PASS
- `crypto_ledger_audit.py --json`: `orphan_position=0`, `stale_position=0`, `duplicate_active_position=0`, `mode_mismatch=0`, `size_mismatch=0`
- `ai_native_shadow_readiness.py --json`: controls ready, no open broker/local positions, Phase 3 evidence still below floor with `16/30` raw applied management records and `3/30` regime-metadata-qualified applied management records.
- `algorithm_candidate_lab.py --candidate crowded_squeeze --dry-run --json`: `verdict=dry_run`, `requires_enriched_data=true`, `promotion_allowed=false`
- Conflict-marker scan: no matches.

7. Risk/safety checks:
- No `.env` value, credential, API key, or secret file was edited.
- No Binance mainnet/live execution path was added.
- Runtime hook is default-off and requires explicit `CRYPTO_AB_SHADOW_ENABLED=1` plus a valid preset list.
- Shadow preset evaluation is ledger-only and cannot emit orders.
- `alt_gate` must pass before a shadow row is recorded.
- Open shadow rows are deduplicated by kind, preset, symbol, side, and source.
- Candidate engines are forced on only inside the shadow evaluator, preventing live runtime candidate activation through shadow setup.

8. Checks before next task:
- For Phase 4, inspect `data/shadow_trades.jsonl` after enabling `CRYPTO_AB_SHADOW_ENABLED=1` to confirm `shadow_kind=ab_preset`, `source=ab_shadow_preset`, `engine_name`, and `context_meta` fields are being recorded.
- For `CrowdedSqueeze`, do not treat candle-only backtests as promotion evidence; collect enriched OI/LSR/funding history or enough A/B shadow rows first.
- For Phase 3, run `python3 scripts/crypto_ledger_audit.py --json` and `python3 scripts/ai_native_shadow_readiness.py --json` before interpreting action evidence.

9. Phase impact:
- Phase 4 remains `PARTIAL`.
- `IMP-098-B shadow runner runtime hook` is now `DONE`.
- Remaining Phase 4 gap is enriched OI/LSR historical validation for squeeze candidates.
- Phase 3 remains `ACTIVE/PARTIAL`; this work did not change AI Native action evidence counts or runtime execution mode.

10. Net-new unresolved ideas found:
- None. The only unresolved item is the existing Phase 4 enriched OI/LSR/funding validation gap, now made easier to collect through A/B shadow context metadata.

11. Applied now:
- Implemented the A/B shadow preset runtime hook.
- Forced default-off candidate engines on only inside the shadow evaluator.
- Added enriched snapshot context to A/B shadow rows.
- Added shadow-kind summary filtering.
- Updated tests and Phase/candidate docs.

12. Deferred items and target Phase:
- Phase 4: build or collect enriched OI/LSR/funding historical data for `CrowdedSqueeze` validation.
- Phase 4: collect enough `ab_preset` rows before any candidate promotion review.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Researcher: inspected Phase board, latest Phase 4 results, candidate lab docs, runtime signal path, shadow runner, and candidate engines.
- Explorer agent `019e5f4e-4b27-74a1-81de-dd30d2992ab3`: independently mapped the A/B shadow runtime hook path and identified the need for shadow-only engine activation and no executor coupling.
- Explorer agent `019e5f4e-6152-7330-bd3c-7a0519645a82`: independently verified local enriched OI/LSR/funding historical data is not available for immediate `CrowdedSqueeze` validation and recommended shadow/context capture.
- Coder: implemented the runtime hook, shadow row schema extensions, and tests.
- Execution/Safety reviewer: verified no order path, mainnet path, `.env` mutation, or risk bypass was added.
- QA: ran compile, unit/regression tests, safety invariant, prompt drift, ledger audit, readiness audit, candidate dry-run, and conflict-marker scan.
- Documentation Curator: updated Phase board, candidate tracker, and this session result.
