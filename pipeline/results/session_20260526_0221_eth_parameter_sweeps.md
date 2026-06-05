# Session 2026-05-26 02:21 KST - ETH Parameter Sweeps

## Priority Snapshot

- **✅ 완료/정상**: ETH 후보 7개 parameter-sensitivity checks를 local-cache-only로 실행/정리했다.
- **⚠️ 중요 문제/리스크**: 첫 병렬 Donchian 실행 중 parameter variant가 raw report filename에 반영되지 않아 report collision 위험을 발견했다. 해당 실행은 신뢰하지 않고 중단했으며, filename과 verdict 로직을 고쳤다.
- **⛔ 차단/대표님 결정 필요**: 후보 promotion은 없음. XRP/SOL 추가 캐시 수집이나 monitored A/B shadow 활성화는 여전히 대표님 승인 필요.
- **➡️ 다음 단계**: ETH Donchian/SessionRange는 promotion이 아니라 rework 단계다. 다음 후보 작업은 false-break/drawdown 제어 아이디어를 새로 설계하거나, 승인 후 XRP/SOL cache/shadow evidence로 넘어가는 것이다.

1. Work goal:
Run the next Phase 4 step: actual ETH parameter sensitivity for default-off `DonchianVolumeBreakout` and `SessionRangeBreakout`, without changing `.env`, runtime policy, risk gates, broker paths, or Binance endpoint policy.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/results/session_20260526_0140_candidate_parameter_sensitivity.md`
- `scripts/algorithm_candidate_lab.py`
- `tests/test_algorithm_candidate_lab.py`
- `reports/candidate_lab/`
- `data/backtest_cache/`

3. Files changed:
- `scripts/algorithm_candidate_lab.py`
- `tests/test_algorithm_candidate_lab.py`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `reports/candidate_lab/phase4_eth_donchian_strict_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_donchian_faster_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_donchian_wider_stop_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_session_strict_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_session_us_window_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_session_wider_stop_20260526_0200.json`
- `reports/candidate_lab/phase4_eth_donchian_strict_4h_4y_20260526_0223.json`
- `reports/candidate_lab/phase4_eth_parameter_sensitivity_20260526_0200.json`
- `pipeline/results/session_20260526_0221_eth_parameter_sweeps.md`

4. Implementation summary:
- Ran Donchian parameter sweeps:
  - `donchian_strict_breakout`: 15m/4h/1d, 1y.
  - `donchian_faster_breakout`: 15m/4h/1d, 1y.
  - `donchian_wider_stop`: 15m/4h/1d, 1y.
- Ran SessionRange parameter sweeps:
  - `session_strict_breakout`: 15m, 1y.
  - `session_us_window`: 15m, 1y.
  - `session_wider_stop_closer_tp`: 15m, 1y.
- Checked ETH 4h cache depth and confirmed local-cache-only was valid through 4y.
- Ran `donchian_strict_4h_4y_depth_check` to test whether the 1y 4h result survived a deeper sample.
- Fixed candidate lab raw report collisions by adding a parameter-variant slug/hash to `report_path_for()`.
- Fixed multi-timeframe verdict leakage: a run can no longer pass by combining one timeframe's PF/MDD/Sharpe with another timeframe's core-engine count. Verdict thresholds now use the best timeframe's own trade count and core contribution.
- Recomputed the affected summary JSON verdicts from the raw reports after the verdict fix.

5. Tests run and exact results:
- `python3 scripts/task_packet.py --goal "Run ETH Phase 4 candidate parameter sensitivity sweeps" --paths scripts/algorithm_candidate_lab.py pipeline/improvements/ALGORITHM_CANDIDATES.md pipeline/improvements/PHASE_STATUS.md reports/candidate_lab data/backtest_cache` - PASS.
- `python3 -m py_compile scripts/algorithm_candidate_lab.py tests/test_algorithm_candidate_lab.py` - PASS.
- `python3 -m pytest tests/test_algorithm_candidate_lab.py -q` - PASS, 19 tests passed.
- `python3 scripts/safety_invariant_check.py --paths scripts/algorithm_candidate_lab.py` - PASS.
- `python3 scripts/prompt_drift_audit.py` - PASS.
- `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols ETHUSDT --timeframes 15m,4h,1d --years 1 --local-cache-only --timeout-sec 1800 --out reports/candidate_lab/phase4_eth_donchian_strict_20260526_0200.json --env-override CRYPTO_DONCHIAN_VOLUME_LOOKBACK=30 --env-override CRYPTO_DONCHIAN_VOLUME_VOL_MULT=1.8 --env-override CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX=72 --env-override CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN=28` - PASS after collision fix; corrected verdict `insufficient_data`.
- `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols ETHUSDT --timeframes 15m,4h,1d --years 1 --local-cache-only --timeout-sec 1800 --out reports/candidate_lab/phase4_eth_donchian_faster_20260526_0200.json --env-override CRYPTO_DONCHIAN_VOLUME_LOOKBACK=14 --env-override CRYPTO_DONCHIAN_VOLUME_VOL_MULT=1.6 --env-override CRYPTO_DONCHIAN_VOLUME_RR_TARGET=1.5` - PASS, `reject_or_rework`.
- `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols ETHUSDT --timeframes 15m,4h,1d --years 1 --local-cache-only --timeout-sec 1800 --out reports/candidate_lab/phase4_eth_donchian_wider_stop_20260526_0200.json --env-override CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT=1.5 --env-override CRYPTO_DONCHIAN_VOLUME_RR_TARGET=1.3` - PASS; corrected verdict `insufficient_data`.
- `python3 scripts/algorithm_candidate_lab.py --candidate session_range_lab --symbols ETHUSDT --timeframes 15m --years 1 --local-cache-only --timeout-sec 1200 --out reports/candidate_lab/phase4_eth_session_strict_20260526_0200.json --env-override CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT=1.6 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS=2.5 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_MAX_ATR=2.0 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_RSI_LONG_MAX=72 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_RSI_SHORT_MIN=28` - PASS, `reject_or_rework`.
- `python3 scripts/algorithm_candidate_lab.py --candidate session_range_lab --symbols ETHUSDT --timeframes 15m --years 1 --local-cache-only --timeout-sec 1200 --out reports/candidate_lab/phase4_eth_session_us_window_20260526_0200.json --env-override CRYPTO_SESSION_RANGE_BREAKOUT_START_UTC=12 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_END_UTC=16 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_START_UTC=16 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_END_UTC=23` - PASS, `reject_or_rework`.
- `python3 scripts/algorithm_candidate_lab.py --candidate session_range_lab --symbols ETHUSDT --timeframes 15m --years 1 --local-cache-only --timeout-sec 1200 --out reports/candidate_lab/phase4_eth_session_wider_stop_20260526_0200.json --env-override CRYPTO_SESSION_RANGE_BREAKOUT_ATR_SL_MULT=1.4 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_RR_TARGET=1.2 --env-override CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS=2.0` - PASS, `reject_or_rework`.
- `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols ETHUSDT --timeframes 4h --years 4 --local-cache-only --timeout-sec 1800 --out reports/candidate_lab/phase4_eth_donchian_strict_4h_4y_20260526_0223.json --env-override CRYPTO_DONCHIAN_VOLUME_LOOKBACK=30 --env-override CRYPTO_DONCHIAN_VOLUME_VOL_MULT=1.8 --env-override CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX=72 --env-override CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN=28` - PASS, `reject_or_rework`.

6. Parameter results:

| Label | Verdict | Best TF | Verdict trades | Verdict core trades | PF | MDD | Sharpe | Decision |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `donchian_strict_breakout` | `insufficient_data` | `4h` | 15 | 6 | 1.622 | 4.505 | 2.524 | 1y 4h looked good but sample/core too small. |
| `donchian_strict_4h_4y_depth_check` | `reject_or_rework` | `4h` | 64 | 33 | 1.146 | 12.481 | 1.815 | Longer sample failed PF/MDD thresholds. |
| `donchian_faster_breakout` | `reject_or_rework` | `15m` | 352 | 245 | 0.989 | 11.184 | -0.587 | Faster channel increased trades but not quality. |
| `donchian_wider_stop` | `insufficient_data` | `4h` | 26 | 20 | 1.316 | 8.710 | 0.907 | Closer but still below trade floor and MDD threshold. |
| `session_strict_breakout` | `reject_or_rework` | `15m` | 317 | 0 | 0.839 | 17.758 | -1.257 | Strict filters removed core engine contribution. |
| `session_us_window` | `reject_or_rework` | `15m` | 319 | 6 | 0.865 | 17.132 | -1.151 | US window did not improve quality. |
| `session_wider_stop_closer_tp` | `reject_or_rework` | `15m` | 332 | 26 | 0.946 | 12.014 | -0.933 | More core trades, still poor PF/MDD/Sharpe. |

7. Risk/safety checks:
- No `.env` values, credentials, trading mode, runtime policy, broker adapter, risk gate, kill switch, or Binance endpoint policy changed.
- All parameter changes were child-process-only via `--env-override`.
- All runs used `--local-cache-only`; no new OHLCV public kline fetch was allowed.
- No candidate was promoted.
- Initial collision-prone Donchian runs were killed and not used as evidence.

8. Checks before next task:
- Do not promote ETH Donchian or SessionRange candidates from these results.
- Do not treat `donchian_strict_breakout` 1y 4h as promotion evidence; 4y depth check failed PF/MDD.
- Candidate lab verdicts are now safer for multi-timeframe results, but older summary files generated before this session may contain older verdict semantics unless recomputed.

9. Phase impact:
- Phase 4 remains PARTIAL.
- Candidate lab quality improved through parameter-variant report filenames and best-timeframe-scoped verdict thresholds.
- ETH parameter sensitivity did not produce a promotion-ready candidate.
- Phase 3 remains ACTIVE/PARTIAL.

10. Ideas found:
- A future Donchian rework should target false-break/drawdown control, not only lookback/volume/RR tweaks.
- A future SessionRange rework likely needs a different range definition or additional context filter; the tested minor parameter routes did not rescue it.

11. Applied now:
- Ran ETH parameter sensitivity.
- Fixed report collision root cause.
- Fixed multi-timeframe verdict leakage.
- Updated candidate tracker and Phase board.

12. Deferred to phase:
- Phase 4: design a new false-break/drawdown filter for Donchian before another sweep.
- Phase 4: decide whether to collect missing XRP/SOL caches or enable default-off A/B shadow evidence collection.

13. Blocked items requiring 대표님 decision:
- Whether to collect missing XRP/SOL local caches for additional offline robustness checks.
- Whether to enable default-off A/B shadow preset evidence collection in monitored runtime.

14. Roles/agents used:
- Lead/Researcher: inspected Phase status, candidate queue, cache depth, and generated reports.
- Lead/Backtester: ran local-cache-only parameter sweeps and 4h 4y depth check.
- Lead/Coder: fixed report filename collision and verdict threshold leakage.
- Lead/Documentation Curator: updated `ALGORITHM_CANDIDATES.md`, `PHASE_STATUS.md`, and saved this result.
- Lead/QA: ran py_compile, targeted tests, safety invariant, prompt drift, and process checks.
