# Session Result - Scalping Research Candidates

1. Work goal:
   - Research GitHub/report/paper-style scalping ideas, route candidate ideas into the algorithm lab, and implement one safe default-off candidate that can be verified with the current simulator.

2. Files inspected:
   - `AGENTS.md`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/ALGORITHM_CANDIDATES.md`
   - `pipeline/results/session_20260525_1739_crowded_squeeze_candidate.md`
   - `engine/decide/signal/volatility_contraction.py`
   - `engine/decide/signal/momentum_burst_signal.py`
   - `engine/decide/signal/crowded_squeeze_signal.py`
   - `engine/decide/signal/keltner_rsi_signal.py`
   - `engine/decide/signal/multi_tf/scalp_1m_alma_signal.py`
   - `engine/decide/signal/liquidity_gap_signal.py`
   - `engine/infra/backtest/simulator.py`
   - `engine/infra/backtest/engine_presets.py`
   - `tests/test_crowded_squeeze_signal.py`
   - `tests/test_b1_b2_b3_runtime_registration.py`
   - `tests/test_engine_presets.py`

3. Files changed:
   - `engine/decide/signal/donchian_volume_breakout_signal.py`
   - `bot.py`
   - `engine/infra/backtest/simulator.py`
   - `engine/infra/backtest/engine_presets.py`
   - `tests/test_donchian_volume_breakout_signal.py`
   - `tests/test_b1_b2_b3_runtime_registration.py`
   - `tests/test_engine_presets.py`
   - `pipeline/improvements/ALGORITHM_CANDIDATES.md`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/results/session_20260525_1755_scalping_research_candidates.md`

4. Summary of implementation:
   - Added default-off `DonchianVolumeBreakoutSignalEngine`.
   - The engine requires prior Donchian channel close breakout, volume confirmation, 1h EMA trend alignment, RSI overextension guard, confluence allow, ATR stop, and R-based TP.
   - Added optional runtime registration behind `CRYPTO_DONCHIAN_VOLUME_ENABLED=1`.
   - Added simulator registration and `BREAKOUT_LAB` preset.
   - Added focused tests for default-off behavior, env enablement, long/short breakout, volume rejection, wick-only rejection, confluence block, runtime optional registration, and preset integrity.

5. External research checked:
   - Binance USD-M partial depth stream docs: 100ms/250ms/500ms depth streams exist, so orderbook gap/OFI candidates need WS freshness before promotion.
   - Binance OI and long/short ratio docs: OI/LSR history exists but is limited to recent windows, so squeeze validation needs enriched capture or shadow logs.
   - Order-flow imbalance papers support OFI/multi-level book ideas, but those require replay/fresh orderbook infrastructure.
   - Crypto technical-trading papers support testing moving-average/channel-breakout families while guarding against data snooping.
   - Freqtrade/GitHub strategy docs were used only as lab-process and indicator-idea inspiration, not execution authority.

6. Tests run:
   - `python3 -m py_compile engine/decide/signal/donchian_volume_breakout_signal.py bot.py engine/infra/backtest/simulator.py engine/infra/backtest/engine_presets.py tests/test_donchian_volume_breakout_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py`
   - `python3 -m pytest tests/test_donchian_volume_breakout_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py tests/test_preset_safety.py -q`
   - Synthetic simulator smoke with `CRYPTO_DONCHIAN_VOLUME_ENABLED=1` and `enabled_engines={ENGINE_DONCHIAN_VOLUME}`
   - `python3 scripts/safety_invariant_check.py --paths engine/decide/signal/donchian_volume_breakout_signal.py bot.py engine/infra/backtest/simulator.py engine/infra/backtest/engine_presets.py tests/test_donchian_volume_breakout_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py pipeline/improvements/ALGORITHM_CANDIDATES.md pipeline/improvements/PHASE_STATUS.md`
   - `python3 scripts/prompt_drift_audit.py`

7. Exact test results:
   - `py_compile`: PASS
   - Targeted pytest: `29 passed`
   - Synthetic simulator smoke: `{'trades': 2, 'by_engine': {'DonchianVolumeBreakoutSignalEngine': {'win': 1.0, 'loss': 1.0, 'pnl': 28.608310679611854}}, 'exits': {'tp1': 1, 'sl': 1}}`
   - `safety_invariant_check`: PASS
   - `prompt_drift_audit`: PASS

8. Risk/safety checks:
   - No `.env`, API key, credential, secret, or local machine config values changed.
   - No live/mainnet execution path, order endpoint, broker path, risk-gate bypass, duplicate-guard bypass, or kill-switch bypass added.
   - Candidate is default-off and only produces `TradeSignal`; actual execution remains controlled by existing preset, grade, risk, executor, and runtime guards.
   - Historical downloader-backed backtest was not used as promotion evidence in this session; candidate promotion still needs real backtest/shadow evidence after Phase 4 gating improves.

9. Checks before next task:
   - For continued algorithm work, inspect `pipeline/improvements/ALGORITHM_CANDIDATES.md`, `engine/infra/backtest/simulator.py`, `engine/infra/backtest/engine_presets.py`, and the candidate signal file first.
   - For Phase 3 work, continue from `scripts/ai_native_shadow_readiness.py --json`, `data/ai_native_actions.jsonl`, and `scripts/llm_tp_sl_outcome_analytics.py`.
   - Do not promote `BREAKOUT_LAB` without simulator `alt_gate` integration and real backtest/shadow review.

10. Phase impact:
   - Phase 3 remains `ACTIVE/PARTIAL`; this session did not change AI Native management-action evidence.
   - Phase 4 Algorithm candidate lab remains `PARTIAL`, but now has a second default-off candidate: `DonchianVolumeBreakoutSignalEngine` with `BREAKOUT_LAB`.

11. Ideas found:
   - Multi-level OFI / microprice candidate should be deferred until WS depth replay and stale-data guards exist.

12. Applied now:
   - Implemented default-off Donchian volume breakout candidate.
   - Updated runtime optional registration, simulator, preset registry, tests, candidate tracker, and Phase board.

13. Deferred items and target Phase:
   - Phase 4: real `BREAKOUT_LAB` historical/walk-forward review after simulator `alt_gate` integration.
   - Phase 4/7: multi-level OFI / microprice candidate after WS depth replay and stale-data guards.
   - Phase 5/4: depth-walk slippage rejection candidate remains deferred.

14. Blocked items requiring 대표님 decision:
   - None.
