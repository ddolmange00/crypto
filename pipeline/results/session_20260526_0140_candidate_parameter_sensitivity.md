# Session 2026-05-26 01:40 KST - Candidate Parameter Sensitivity

## Priority Snapshot

- **✅ 완료/정상**: 후보 기본값 실패를 최종 탈락으로 보지 않도록 Phase 4 평가 규칙을 보강했다.
- **⚠️ 중요 문제/리스크**: 이전 ETH 보고는 promotion 차단과 후보 최종 폐기를 구분하지 못했다.
- **⛔ 차단/대표님 결정 필요**: 실제 파라미터 sweep 실행은 다음 단계이며, 런타임/A-B shadow 활성화나 캐시 수집은 여전히 대표님 승인 필요.
- **➡️ 다음 단계**: ETH `DonchianVolumeBreakout` / `SessionRangeBreakout`를 child-process-only `--env-override`로 민감도 검증한다.

1. Work goal:
Correct Phase 4 candidate evaluation so failed default-parameter robustness blocks promotion but does not become final candidate retirement before bounded parameter sensitivity is considered.

2. Files inspected:
- `AGENTS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0123_phase4_robustness_followup.md`
- `scripts/algorithm_candidate_lab.py`
- `engine/decide/signal/donchian_volume_breakout_signal.py`
- `engine/decide/signal/session_range_breakout_signal.py`
- `tests/test_algorithm_candidate_lab.py`

3. Files changed:
- `AGENTS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0123_phase4_robustness_followup.md`
- `scripts/algorithm_candidate_lab.py`
- `tests/test_algorithm_candidate_lab.py`
- `pipeline/results/session_20260526_0140_candidate_parameter_sensitivity.md`

4. Implementation summary:
- Added candidate evaluation guidance: current-default failure means promotion is blocked, not final retirement.
- Added `--env-override KEY=VALUE` to `scripts/algorithm_candidate_lab.py` for child-process-only candidate parameter sensitivity.
- Restricted extra overrides to candidate parameter prefixes:
  - `CRYPTO_CROWDED_SQUEEZE_`
  - `CRYPTO_DONCHIAN_VOLUME_`
  - `CRYPTO_SESSION_RANGE_BREAKOUT_`
- Rejected enable-flag overrides and secret-like keys.
- Recorded merged child env overrides and separate `parameter_env_overrides` in candidate-lab JSON output.
- Added ETH parameter sensitivity queues for Donchian and session-range candidates in `ALGORITHM_CANDIDATES.md`.
- Reworded Phase 4 status and the prior robustness session so ETH is described as current-default failure requiring sensitivity, not final candidate retirement.

5. Tests run and exact results:
- `python3 scripts/task_packet.py --goal "Phase 4 candidate evaluation should include parameter sensitivity before final retirement" --paths AGENTS.md pipeline/improvements/ALGORITHM_CANDIDATES.md pipeline/improvements/PHASE_STATUS.md pipeline/results/session_20260526_0123_phase4_robustness_followup.md` - PASS.
- `python3 -m py_compile scripts/algorithm_candidate_lab.py tests/test_algorithm_candidate_lab.py` - PASS.
- `python3 -m pytest tests/test_algorithm_candidate_lab.py -q` - PASS, 16 tests passed.
- `python3 scripts/safety_invariant_check.py --paths scripts/algorithm_candidate_lab.py` - PASS.
- `python3 scripts/prompt_drift_audit.py` - PASS.
- `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols ETHUSDT --timeframes 15m --years 1 --dry-run --env-override CRYPTO_DONCHIAN_VOLUME_LOOKBACK=30 --env-override CRYPTO_DONCHIAN_VOLUME_VOL_MULT=1.8 --json` - PASS; dry-run JSON recorded both parameter overrides and did not run a backtest.

6. Risk/safety checks:
- No `.env` values, credentials, trading mode, runtime policy, broker adapter, risk gate, kill switch, or Binance endpoint policy changed.
- Candidate parameter overrides apply only to the child backtest process.
- Runtime toggles like `CRYPTO_AB_SHADOW_ENABLED` are not accepted by the new `--env-override` path.
- Promotion remains blocked; no candidate was promoted.

7. Checks before next task:
- Treat ETH `reject_or_rework` rows as default-parameter failures, not final retirement.
- Run bounded sensitivity sweeps before deciding whether to retire, rework, or keep a candidate.
- Compare tuned results by PF, MDD, Sharpe, total trades, core-engine trades, expectancy/R, and robustness across timeframes.
- Keep any tuned success as review-only until shadow evidence and manual review support it.

8. Phase impact:
- Phase 4 remains PARTIAL.
- Phase 4 candidate lab now supports evidence-grade parameter sensitivity.
- Phase 3 remains ACTIVE/PARTIAL.

9. Ideas found:
- None net-new unresolved. The parameter sensitivity correction was applied now.

10. Applied now:
- Added child-process-only parameter override support.
- Added tests for safe parameter override parsing and result recording.
- Added candidate sensitivity queue and corrected reporting language.

11. Deferred to phase:
- Phase 4: execute the ETH Donchian/session-range parameter sweeps listed in `ALGORITHM_CANDIDATES.md`.
- Phase 4: if a tuned row passes, run multi-timeframe robustness and A/B shadow collection before any promotion review.

12. Blocked items requiring 대표님 decision:
- Whether to collect missing XRP/SOL caches for additional offline robustness checks.
- Whether to enable default-off A/B shadow preset evidence collection in monitored runtime.

13. Roles/agents used:
- Lead/Researcher: inspected candidate engine numeric parameters and candidate-lab behavior.
- Lead/Coder: added safe child-process parameter override support.
- Lead/Documentation Curator: corrected Phase board, candidate tracker, and prior session wording.
- Lead/QA: ran targeted tests, safety invariant check, prompt drift audit, and dry-run CLI verification.
