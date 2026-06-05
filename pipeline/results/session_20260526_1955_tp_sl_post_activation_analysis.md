# Session 2026-05-26 19:55 KST - TP/SL Post-Activation Data Analysis

## Priority Snapshot

- **✅ 완료/정상**: TP/SL env activation 이후 실제 linked decision 7건의 초기 SL/TP 거리는 모두 floor 기준을 통과했다. 평균 거리: SL 0.2271%, TP1 0.3406%, TP2 0.5696%.
- **⚠️ 중요 문제/리스크**: 14:23 dynamic-management patch는 현재 runtime에 아직 로드되지 않았다. 실행 중인 bot PID 81849는 13:29:35 KST 시작이라, 14:23 이후 체결도 코드상으로는 pre-patch runtime이다.
- **⚠️ 중요 문제/리스크**: stale runtime이 `ai_native_entry_params_links.jsonl`에 trade-log id가 아니라 `cpv-...` broker order id를 기록했다. 이 때문에 analytics가 linked rows 7개를 `linked_trade_id_not_found`로 버리고 있었다.
- **✅ 완료/정상**: `llm_entry_param_analytics.py`를 보정해 stale link id가 trade_log에 없을 때 같은 심볼/시간창 fallback으로 attribution을 복구하도록 했다. 7개 linked rows가 모두 closed trade로 복구됐다.
- **⛔ 차단/대표님 결정 필요**: 14:23/16:14 이후 코드가 실제 runtime에 반영되려면 controlled restart가 필요하다. 이 세션에서는 runtime을 재시작하지 않았다.
- **➡️ 다음 단계**: 대표님 승인 후 restart/reload를 수행하고, 새 PID 기준으로 entry link가 실제 trade-log id를 쓰는지, TP1 secured BE/TRAIL/Telegram ROE 표시가 실시간으로 작동하는지 다시 검증한다.

1. Work goal:
   - 대표님 요청대로 TP/SL 반영 이후 실제 데이터를 분석한다.
   - 단순 누적 성과가 아니라 env activation 이후, dynamic patch 시각 이후, 현재 runtime 적용 여부를 분리해 확인한다.
   - 분석 중 발견된 attribution 결함은 원인을 확인하고 재발 방지 패치를 적용한다.

2. Changed files:
   - `scripts/llm_entry_param_analytics.py`
   - `tests/test_imp119_to_123_p0_patch.py`
   - `pipeline/results/session_20260526_1955_tp_sl_post_activation_analysis.md`
   - `pipeline/improvements/PHASE_STATUS.md`

3. Summary:
   - Current Phase board says Phase 3 remains ACTIVE/PARTIAL and current runtime baseline is `binance_virtual`.
   - Latest ledger audit:
     - `total_trades=145`
     - `open_positions=0`
     - `position_state_records=0`
     - `broker_position_records=0`
     - all issue counts 0
   - Current running bot:
     - screen command started at `2026-05-26 13:29:35 KST`
     - bot PID 81849
     - this is after 13:27 env activation, but before 14:23 dynamic-management patch
   - Therefore:
     - 13:27 env activation is runtime-relevant.
     - 14:23 dynamic patch and 16:14 Telegram display patch are not proven live in the current process.
   - `llm_entry_param_analytics.py --json` before patch:
     - total decisions 1745
     - applied true 1533
     - links loaded 7
     - matched closed 22
     - unmatched 1511
   - Root cause of link gap:
     - `data/ai_native_entry_params_links.jsonl` rows contain `trade_id=cpv-...`.
     - `data/trade_log.json` entry ids are 8-character trade-log ids such as `051479bf`.
     - Existing analytics expected link `trade_id` to equal `trade_log` opener id, so all 7 linked rows failed direct matching.
     - The current bot started before the 14:23 code patch that was intended to provide explicit `trade_log_id`.
   - Applied fix:
     - Analytics now still prefers explicit link id.
     - If the linked id is missing from trade_log, it records that condition in the match reason and falls back to bounded same-symbol time-window matching.
     - This turns the 7 stale-runtime linked rows into `linked_trade_id_not_found_time_window_closed` instead of dropping them.
   - Latest `llm_entry_param_analytics.py --json --max-rows 5` after patch while runtime continued writing decision records:
     - total decisions 1781
     - applied true 1567
     - parsed/available LLM responses 1594
     - `llm_unavailable` 187
     - matched closed increased from the initial 22 to 29
     - matched open 0
     - unmatched 1538
     - linked stale rows recovered: 7/7
     - aggregate linked/outcome summary now includes those 7 closed trades

4. Tests run and result:
   - `sed -n '1,180p' pipeline/improvements/PHASE_STATUS.md`
     - Result: passed; Phase 3 remains ACTIVE/PARTIAL.
   - `python3 scripts/crypto_ledger_audit.py --json`
     - Result: passed; total_trades=145, open_positions=0, all issue counts 0.
   - `python3 scripts/llm_entry_param_analytics.py --json --max-rows 10`
     - Result before patch: passed execution; links_loaded=7 but matched_closed only 22 because stale `cpv-...` link ids did not match trade_log opener ids.
   - `python3 scripts/llm_tp_sl_outcome_analytics.py --json --max-rows 10`
     - Result: passed; management actions analyzed=32, closed_matches=29, open_matches=0, unmatched_actions=3.
   - Custom read-only trade-log analysis:
     - Result: env activation 이후 7 closed entries, dynamic-patch timestamp 이후 5 closed entries, but dynamic-patch timestamp subset is not post-patch runtime evidence because current bot was started before the patch.
   - `python3 -m py_compile scripts/llm_entry_param_analytics.py tests/test_imp119_to_123_p0_patch.py`
     - Result: passed.
   - `python3 -m pytest tests/test_imp119_to_123_p0_patch.py -q`
     - Result: passed, 27 tests.
   - `python3 scripts/safety_invariant_check.py --paths scripts/llm_entry_param_analytics.py tests/test_imp119_to_123_p0_patch.py`
     - Result: PASS.
   - `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5`
     - Result after patch/latest rerun: passed; total_decisions=1781, applied_true=1567, matched_closed=29, matched_open=0, unmatched=1538, links_loaded=7.
   - `python3 scripts/llm_tp_sl_outcome_analytics.py --json --max-rows 5`
     - Result latest rerun: passed; management_actions_analyzed=32, closed_matches=29, open_matches=0, unmatched_actions=3.
   - Link recovery check using script internals:
     - Result: match reasons now include 7 `linked_trade_id_not_found_time_window_closed` rows, mapped to actual trade_log openers `b6431dce`, `4e0b0b98`, `b03a4350`, `56f79da0`, `a5466180`, `4c929075`, and `051479bf`.
   - `python3 scripts/ai_native_shadow_readiness.py --json`
     - Result: active evidence mode `binance_virtual_applied`; management records with regime metadata 19/30, remaining 11; current issue `no_open_position`.
   - `python3 scripts/prompt_drift_audit.py`
     - Result: PASS.
   - `python3 scripts/safety_invariant_check.py --paths scripts/llm_entry_param_analytics.py tests/test_imp119_to_123_p0_patch.py pipeline/improvements/PHASE_STATUS.md pipeline/results/session_20260526_1955_tp_sl_post_activation_analysis.md`
     - Result: PASS.

5. Checks before next task:
   - Do not classify 14:23 dynamic-management patch as runtime-proven until the bot is restarted after that patch.
   - Do not use mutable `trade_log` entry `stop_loss` alone as initial TP/SL evidence. Entry rows can be updated later by add-on/SL-management paths, so initial distances should come from linked `ai_native_entry_params` decision rows or immutable entry snapshots.
   - For the current 7 linked rows, initial decision-level distances are reliable enough for a floor-distance check, but outcome attribution still uses time-window fallback because stale runtime wrote broker order ids.
   - After reload, verify new `ai_native_entry_params_links.jsonl` rows use actual trade-log opener ids, not `cpv-...`.
   - Watch next post-reload entry for Telegram leverage/ROE display and `[IMP-122] linked entry_params ...` with a trade-log id.

6. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - TP/SL floor distance behavior improved in the actual post-activation samples, but outcome sample size is too small for promotion.
   - Phase 3 evidence quality improved because analytics no longer drops stale-runtime linked rows.
   - Runtime reload remains required before claiming the 14:23 dynamic-management patch is operationally proven.

7. Ideas found:
   - Add an explicit `match_reason` distribution field to `llm_entry_param_analytics.py` JSON output so stale-link recovery counts are visible without custom script internals.
   - Add immutable initial SL/TP snapshot fields to trade-log entry records, or stop mutating the original entry row for managed SL updates, so future distance analysis does not need to reconstruct from journals.

8. Applied now:
   - Recomputed post-activation TP/SL and outcome evidence.
   - Identified stale runtime as the reason 14:23 patch was not live.
   - Patched analytics stale-link fallback.
   - Added regression coverage for stale link id plus time-window recovery.

9. Deferred to phase:
   - Phase 3: controlled restart/reload, then verify post-reload link ids, TP1 secured BE, TRAIL ATR ratchet, and Telegram ROE display.
   - Phase 3: collect at least 20-30 post-reload linked closed pairs before performance conclusions.
   - Phase 3/6: add match-reason distribution and immutable initial-distance fields before using analytics for policy tuning.

10. Blocked items requiring 대표님 decision:
   - Controlled bot restart/reload is needed to make 14:23 and 16:14 code active in runtime. This was not performed without 대표님 approval.

11. Data readout:
   - Linked decision initial distances across 7 recovered rows:
     - avg SL 0.2271%, median SL 0.2179%, min SL 0.2047%, max SL 0.2755%
     - avg TP1 0.3406%, median TP1 0.3268%, min TP1 0.3070%, max TP1 0.4132%
     - avg TP2 0.5696%, median TP2 0.5011%, min TP2 0.4707%, max TP2 0.7389%
     - all 7/7 pass the later floor check: SL >= 0.20%, TP1 >= 0.30%, TP2 >= 0.45%
   - Outcomes across those 7 recovered rows:
     - total 7 closed
     - wins 2, losses 5
     - avg PnL -0.1081%
     - avg R +0.0431
     - avg MFE 0.0888%
     - avg MAE -0.1095%
     - exit reasons: 4 `HARD_SL_HIT`, 3 `TRAILING_SL_HIT`
   - Signal split:
     - `Day15m`: 4 trades, 2 wins, avg PnL -0.1152%, avg R +0.1314
     - `Breakdown`: 2 trades, 0 wins, avg PnL -0.1002%, avg R -0.0883
     - `Scalp3m`: 1 trade, 0 wins, avg PnL -0.0956%, avg R -0.0474
   - AI Native management evidence:
     - total action records 98
     - executed 90
     - management actions analyzed 32
     - `TIGHTEN_SL`: 26 total, 23 closed, 2 wins, 21 losses, avg PnL -0.0980%, avg R +0.0079
     - `TRAIL_LOOSE`: 6 total, 6 closed, 6 wins, avg PnL +0.0465%, avg R +0.3095
