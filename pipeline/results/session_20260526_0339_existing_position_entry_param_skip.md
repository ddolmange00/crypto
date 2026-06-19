# Session 2026-05-26 03:39 KST - Existing-Position Entry Parameter Skip

## Priority Snapshot

- **✅ 완료/정상**: 기존 포지션이 있는 심볼의 반복 신호에서는 entry-parameter LLM 호출을 스킵하도록 패치했다.
- **⚠️ 중요 문제/리스크**: 재시작 전 SOLUSDT 포지션은 이미 `TIME_STOP`으로 닫혀서, 새 코드의 `existing_position` 스킵 로그를 런타임에서 새로 관찰할 조건은 없었다. 코드 경로와 테스트로는 검증했다.
- **⛔ 차단/대표님 결정 필요**: 없음.
- **➡️ 다음 단계**: 새 포지션이 열린 뒤 같은 심볼 반복 신호가 오면 `reason=existing_position` 로그와 entry journal 증가 억제를 확인한다.

1. Work goal:
Reduce wasted 12-18 second LLM entry-parameter calls on repeat signals for symbols that already have an open broker position and cannot produce a new/add-on entry.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0330_entry_param_check.md`
- `bot.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_imp088_pyramiding.py`
- `data/ai_native_entry_params.jsonl`
- `data/trade_log.json`
- `/tmp/cryptobot.log`

3. Files changed:
- `bot.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0339_existing_position_entry_param_skip.md`

4. Implementation summary:
- In the normal scan path, the code now captures `broker.positions.get(signal.symbol)` after persona routing.
- Add-on eligibility still runs first for existing positions.
- The entry-parameter LLM policy is now called only when there is no existing broker position for the signal symbol.
- Existing-position repeat signals log `reason=existing_position` instead of calling the LLM.
- WS scalp path now performs the same existing-position check before `_apply_llm_entry_parameters_to_signal()`.
- No broker, risk gate, kill switch, endpoint, `.env`, or execution permission was changed.

5. Tests run and exact results:
- `python3 scripts/session_bootstrap.py` - PASS.
- `python3 scripts/task_packet.py --goal "Skip bounded LLM entry parameter calls for existing-position repeat signals until add-on eligibility is known" --paths bot.py engine/learn/ai_native/entry_parameter_policy.py tests/test_b1_b2_b3_runtime_registration.py tests/test_ai_native_entry_parameter_policy.py tests/test_imp088_pyramiding.py scripts/llm_entry_param_analytics.py pipeline/improvements/PHASE_STATUS.md` - PASS.
- `python3 -m py_compile bot.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_ai_native_entry_parameter_policy.py tests/test_llm_entry_param_analytics.py -q` - PASS, 16 tests passed.
- `python3 scripts/safety_invariant_check.py --paths bot.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
- `python3 -m pytest tests/test_imp087_persona_router.py tests/test_executor.py tests/test_b1_b2_b3_runtime_registration.py tests/test_ai_native_entry_parameter_policy.py tests/test_llm_entry_param_analytics.py tests/test_imp088_pyramiding.py -q` - PASS, 56 tests passed.
- `bash scripts/restart_bot.sh --force` - PASS; new bot PID 43213.
- `bash scripts/restart_bot.sh --status` after 70-second observation - PASS; one running bot PID 43213.
- `python3 scripts/crypto_ledger_audit.py --json` after 70-second observation - PASS; `total_trades=121`, `open_positions=0`, `position_state_records=0`, `broker_position_records=0`, all issue counts 0.
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` - PASS; no analytics issues.
- `python3 scripts/prompt_drift_audit.py` after Phase board/session-result updates - PASS.
- `python3 scripts/session_bootstrap.py` after updates - PASS; latest result is this session and active Phase remains Phase 3.
- `bash scripts/restart_bot.sh --status` final check - PASS; one running bot PID 43213, uptime 03:34.
- `python3 scripts/crypto_ledger_audit.py --json` final check - PASS; `total_trades=121`, `open_positions=0`, `position_state_records=0`, `broker_position_records=0`, all issue counts 0.

6. Runtime findings:
- Before restart, the prior SOLUSDT long closed at `2026-05-26T03:36:15+09:00` by `TIME_STOP`, `pnl_pct=-0.3002`, `r_multiple=-0.447`.
- After restart, there were no open positions, so the new existing-position skip path did not get a fresh runtime trigger during the short observation window.
- Entry-parameter analytics remained at 66 decisions, 11 `applied=true`, 28 `llm_unavailable`, and no matched new/add-on entry outcomes.
- Runtime log still shows repeated yfinance `^TNX` errors; these are pre-existing external-data noise and unrelated to this patch.

7. Risk/safety checks:
- No mainnet/live execution path was added.
- No order path bypasses risk gate.
- LLM still cannot submit orders directly.
- Existing add-on gating, tier policy, and executor duplicate guard remain intact.
- The patch reduces LLM latency on impossible repeat-entry paths; it does not relax entry, add-on, or risk rules.

8. Checks before next task:
- Watch for `reason=existing_position` after a new open position exists and same-symbol repeat signals arrive.
- Do not claim entry-parameter PnL impact until `applied=true` rows match real new/add-on trade outcomes.
- Consider a later v2 if repeated no-position entry calls still spend too much latency.

9. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL.
- Entry-parameter policy is still active, but now avoids known no-order existing-position repeat calls.

10. Ideas found:
- If duplicate executor rejects remain noisy after this patch, add an early continue for existing-position non-add-on repeat signals after verifying no reverse-exit/add-on behavior is lost.

11. Applied now:
- Added scan-path and WS-path existing-position LLM skip.
- Added source-level runtime-order tests.
- Restarted the monitored `binance_virtual` bot and verified clean ledger.

12. Deferred to phase:
- Phase 3: outcome-match applied entry-parameter rows once new/add-on entries occur.
- Phase 3/5: optionally suppress duplicate executor attempts for existing-position non-add-on repeat signals.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Lead/Researcher: inspected runtime logs, trade log, existing add-on flow, and tests.
- Lead/Coder: moved/skipped LLM entry-parameter call for existing-position paths.
- Lead/Execution/Safety reviewer: verified risk/execution boundaries and ledger health.
- Lead/QA: ran compile, targeted tests, regression tests, safety invariant, restart, and ledger audit.
- Lead/Documentation Curator: updated Phase board and saved this result.
