# Session 2026-05-26 03:21 KST - Entry Parameter Analytics and Apply Prompt Correction

## Priority Snapshot

- **✅ 완료/정상**: LLM entry-parameter decision을 read-only로 요약하는 `scripts/llm_entry_param_analytics.py`를 추가했고, 현재 journal 상태를 숫자로 확인했다.
- **⚠️ 중요 문제/리스크**: `20s timeout + compact JSON` 이후 LLM 응답 파싱은 살아났지만, 최종 확인 기준 52건 중 `applied=true`는 0건이다. 현재 병목은 호출 실패보다 `llm_apply_false` 또는 20초 timeout이 계속 나오는 보수적 prompt/계약/latency 쪽이다.
- **⛔ 차단/대표님 결정 필요**: 없음. 다만 `applied=true`가 계속 0이면 다음 조치는 LLM의 `apply` veto를 계속 hard gate로 둘지, 테스트넷 전용 numeric-selection contract로 바꿀지 판단해야 한다.
- **➡️ 다음 단계**: 새 prompt가 더 쌓인 뒤 `python3 scripts/llm_entry_param_analytics.py --json`으로 `applied_true` 변화를 확인한다. 계속 0이면 Phase 3 entry policy contract를 재설계한다.

1. Work goal:
Proceed after bounded testnet LLM entry-parameter activation by making the result readable and actionable, then correct the prompt that was causing the model to treat an already-approved entry signal as something it could veto too easily.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0253_bounded_llm_entry_params_testnet.md`
- `engine/learn/ai_native/entry_parameter_policy.py`
- `scripts/llm_tp_sl_outcome_analytics.py`
- `scripts/llm_action_ledger.py`
- `data/ai_native_entry_params.jsonl`
- `data/trade_log.json`
- `/tmp/cryptobot.log`

3. Files changed:
- `scripts/llm_entry_param_analytics.py`
- `tests/test_llm_entry_param_analytics.py`
- `engine/learn/ai_native/entry_parameter_policy.py`
- `tests/test_ai_native_entry_parameter_policy.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0321_entry_param_analytics_and_prompt.md`

4. Implementation summary:
- Added `scripts/llm_entry_param_analytics.py`, a read-only Phase 3 tool.
- The tool reads `data/ai_native_entry_params.jsonl` and `data/trade_log.json`.
- It reports:
  - total decisions
  - `applied_true` / `applied_false`
  - parsed/available LLM responses
  - unavailable/fallback reasons
  - symbol distribution
  - latency and confidence summary
  - future `applied=true` rows matched to later trade outcomes.
- Added tests for summary counts, applied-entry outcome matching, and malformed JSON issue collection.
- Updated `engine/learn/ai_native/entry_parameter_policy.py` prompt:
  - The LLM is told entry eligibility is already decided by non-LLM logic.
  - The LLM's job is bounded numeric SL/TP selection, not broad trade veto.
  - `apply=false` is reserved for unusable, stale, severely contradictory, or non-credible numeric contexts.
- Restarted the monitored `binance_virtual` bot after prompt correction. New PID: 36421.

5. Tests run and exact results:
- `python3 scripts/task_packet.py --goal "Build read-only analytics for LLM entry parameter decisions" --paths engine/learn/ai_native/entry_parameter_policy.py data/ai_native_entry_params.jsonl data/trade_log.json scripts tests pipeline/improvements/PHASE_STATUS.md` - PASS.
- `python3 -m py_compile scripts/llm_entry_param_analytics.py tests/test_llm_entry_param_analytics.py` - PASS.
- `python3 -m pytest tests/test_llm_entry_param_analytics.py -q` - PASS, 3 tests passed.
- `python3 scripts/safety_invariant_check.py --paths scripts/llm_entry_param_analytics.py tests/test_llm_entry_param_analytics.py` - PASS.
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` - PASS.
- `python3 -m py_compile engine/learn/ai_native/entry_parameter_policy.py tests/test_ai_native_entry_parameter_policy.py scripts/llm_entry_param_analytics.py tests/test_llm_entry_param_analytics.py` - PASS.
- `python3 -m pytest tests/test_ai_native_entry_parameter_policy.py tests/test_llm_entry_param_analytics.py tests/test_b1_b2_b3_runtime_registration.py -q` - PASS, 15 tests passed.
- `python3 scripts/safety_invariant_check.py --paths engine/learn/ai_native/entry_parameter_policy.py scripts/llm_entry_param_analytics.py tests/test_ai_native_entry_parameter_policy.py tests/test_llm_entry_param_analytics.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
- `python3 -m pytest tests/test_imp087_persona_router.py tests/test_executor.py tests/test_b1_b2_b3_runtime_registration.py tests/test_ai_native_entry_parameter_policy.py tests/test_llm_entry_param_analytics.py -q` - PASS, 34 tests passed.
- `bash scripts/restart_bot.sh --force` - PASS; new bot PID 36421.
- `bash scripts/restart_bot.sh --status` after observation - PASS; one running bot PID 36421.
- `python3 scripts/crypto_ledger_audit.py --json` after observation - PASS; `total_trades=120`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.
- `python3 scripts/prompt_drift_audit.py` after Phase board/session-result updates - PASS.
- `python3 scripts/session_bootstrap.py` after updates - PASS; latest result is this session and active Phase remains Phase 3.

6. Runtime analytics:
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` at the final check:
  - Total decisions: 52
  - Applied true: 0
  - Applied false: 52
  - LLM parsed/available: 27
  - LLM unavailable: 25
  - Reasons: `llm_apply_false=27`, `llm_unavailable=25`
  - Symbols: `SOLUSDT=29`, `BTCUSDT=10`, `BNBUSDT=5`, `XRPUSDT=5`, `ETHUSDT=3`
  - Latency avg/p50/p95 ms: 12287.4 / 14883.0 / 20004.2
  - Confidence avg/p50/p95: 0.6359 / 0.57 / 0.85
  - Status: `llm_path_alive_but_no_applied_adjustment`
- The newest post-restart observation did not yet prove `applied=true`.

7. Risk/safety checks:
- No `.env` values, secrets, credentials, Binance endpoints, broker adapter, risk gate, kill switch, duplicate guard, or execution permissions were changed.
- The new analytics script is read-only.
- The prompt correction does not let the LLM submit orders, bypass risk, or widen execution scope.
- Mainnet/live remains blocked.

8. Checks before next task:
- Re-run `python3 scripts/llm_entry_param_analytics.py --json` after more runtime records.
- If `applied_true` remains 0 after enough parsed records with the new prompt, treat `apply` as an over-conservative contract field and redesign the entry-parameter contract rather than waiting indefinitely.
- Do not claim PnL impact until an `applied=true` row is matched to a trade outcome.

9. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL.
- Phase 3 now has read-only entry-parameter decision analytics.
- The current bottleneck is narrowed to no `applied=true` evidence despite parsed LLM responses.

10. Ideas found:
- If `applied_true` stays 0, a safer v2 contract may remove broad `apply` veto and instead require the LLM to provide bounded numeric parameters plus confidence, while deterministic code decides whether to apply.
- Entry-parameter calls are still high latency for scan flow; a future pass should consider TTL/caching or style-specific deadlines once the contract is producing useful decisions.

11. Applied now:
- Added read-only entry-parameter analytics.
- Added targeted tests.
- Corrected the entry prompt to frame the task as bounded numeric SL/TP selection for an already-approved signal.
- Restarted the `binance_virtual` bot and verified process/ledger health.

12. Deferred to phase:
- Phase 3: contract v2 if new prompt still yields 0 `applied=true`.
- Phase 3/5: latency guard such as per-symbol TTL or trade-style-specific timeout if LLM calls slow scan/execution flow.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Lead/Researcher: inspected Phase board, previous session result, entry journal, trade log, and existing analytics scripts.
- Lead/Coder: implemented the read-only analytics script and prompt correction.
- Lead/Execution/Safety reviewer: verified no broker/risk/mainnet path was changed.
- Lead/QA: ran compile, targeted tests, regression tests, safety invariant, ledger audit, and runtime status check.
- Lead/Documentation Curator: updated Phase board and saved this result.
