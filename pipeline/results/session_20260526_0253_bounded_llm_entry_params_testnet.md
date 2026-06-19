# Session 2026-05-26 02:53 KST - Bounded LLM Entry Parameters on Testnet

## Priority Snapshot

- **✅ 완료/정상**: `binance_virtual`에서만 동작하는 LLM 진입 SL/TP 파라미터 정책을 추가했고, 최종 재시작 후 PID 32051 단일 프로세스에서 실행 중임을 확인했다.
- **⚠️ 중요 문제/리스크**: 이것은 자유형 LLM 매매가 아니다. LLM은 이미 승인된 진입 신호의 초기 SL/TP 모양만 제안하며, deterministic clamp 실패/저신뢰/파싱 실패/ATR 부족 시 원 신호를 그대로 사용한다. 초기 3초 timeout은 실제 entry prompt에 너무 짧아 3초 fallback record만 만들었고, 이를 20초 timeout/96 token cap/compact JSON prompt로 조정했다.
- **⛔ 차단/대표님 결정 필요**: 없음. 최종 확인 시 `data/ai_native_entry_params.jsonl`에는 22건이 생겼지만 모두 `applied=false`라 SL/TP 조정은 아직 적용되지 않았다. 최종 재시작 뒤에는 20초 timeout 코드로 5건이 기록됐고, 그중 3건은 LLM 응답 파싱 후 `llm_apply_false`로 안전하게 원 신호를 유지했다.
- **➡️ 다음 단계**: `applied=true` entry record가 생긴 뒤 `data/ai_native_entry_params.jsonl`, `data/trade_log.json`, action journal을 함께 보면서 LLM 조정값이 PnL/MFE/MAE를 개선했는지 검증한다.

1. Work goal:
Apply the user's direction to move faster on poor current testnet PnL, but do it as a bounded `binance_virtual`-only LLM entry-parameter policy instead of letting the LLM bypass signal, risk, execution, or endpoint controls.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0221_eth_parameter_sweeps.md`
- `bot.py`
- `engine/execute/execution/persona_classifier.py`
- `engine/learn/ai_native/llm_client.py`
- `engine/learn/ai_native/schemas.py`
- `engine/learn/ai_native/context_builder.py`
- `engine/learn/ai_native/llm_reviewer.py`
- `engine/learn/ai_native/action_executor.py`
- `scripts/session_bootstrap.py`
- `scripts/task_packet.py`
- `/tmp/cryptobot.log`
- `/tmp/cryptobot.out`

3. Files changed:
- `engine/learn/ai_native/entry_parameter_policy.py`
- `bot.py`
- `tests/test_ai_native_entry_parameter_policy.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0253_bounded_llm_entry_params_testnet.md`
- `data/ai_native_entry_params.jsonl` (runtime-generated evidence row)

4. Implementation summary:
- Added `engine/learn/ai_native/entry_parameter_policy.py`.
- The policy is enabled only when runtime mode is exactly `binance_virtual` and `CRYPTO_AINC_ENTRY_PARAMS_ENABLED` is not false.
- The LLM call uses the existing Ollama path through `generate_json(ModelRole.REALTIME_A, ...)`.
- Required response keys are `apply`, `confidence`, `sl_atr_mult`, `tp1_r`, `tp2_r`, `horizon_min`.
- Default confidence floor is `CRYPTO_AINC_ENTRY_PARAMS_MIN_CONF=0.65`.
- Confidence values over 1 and up to 100 are normalized as percentages, so model output like `65` is treated as `0.65`, not high-confidence `65.0`.
- Default clamps:
  - `CRYPTO_AINC_ENTRY_SL_ATR_MIN/MAX=0.8/1.8`
  - `CRYPTO_AINC_ENTRY_TP1_R_MIN/MAX=1.0/2.0`
  - `CRYPTO_AINC_ENTRY_TP2_R_MIN/MAX=1.5/4.0`
  - `CRYPTO_AINC_ENTRY_MAX_SL_PCT=0.05`
  - `CRYPTO_AINC_ENTRY_PARAMS_TIMEOUT_SEC=20.0`
  - `CRYPTO_AINC_ENTRY_PARAMS_NUM_PREDICT=96`
- On missing snapshot, ATR shortage, LLM failure, malformed output, low confidence, invalid ordering, or invalid numeric values, the original signal is returned unchanged.
- When applied, the policy appends `+LLM_ENTRY_PARAMS` to the preset name, adds a compact context summary, and writes JSONL evidence to `data/ai_native_entry_params.jsonl` by default.
- Wired the policy into both scan and WS scalp paths after persona routing and before `Executor.execute_signal()`.
- Existing executor, risk gate, kill switch, duplicate guard, and Binance virtual adapter remain the final authority.

5. Tests run and exact results:
- `python3 scripts/session_bootstrap.py` - PASS; active board loaded, runtime baseline `binance_virtual`, mainnet blocked.
- `python3 scripts/task_packet.py --goal "Evaluate direct testnet bounded LLM entry parameter application" --paths bot.py engine/learn/ai_native engine/execute/execution engine/decide/signal config tests pipeline/improvements/PHASE_STATUS.md` - PASS.
- `python3 -m py_compile bot.py engine/learn/ai_native/entry_parameter_policy.py tests/test_ai_native_entry_parameter_policy.py tests/test_b1_b2_b3_runtime_registration.py` - PASS after final timeout/prompt/confidence changes.
- `python3 -m pytest tests/test_ai_native_entry_parameter_policy.py tests/test_b1_b2_b3_runtime_registration.py -q` - PASS, 12 tests passed after final timeout/prompt/confidence changes.
- `python3 scripts/safety_invariant_check.py --paths bot.py engine/learn/ai_native/entry_parameter_policy.py tests/test_ai_native_entry_parameter_policy.py tests/test_b1_b2_b3_runtime_registration.py` - PASS after final timeout/prompt/confidence changes.
- `python3 -m pytest tests/test_imp087_persona_router.py tests/test_executor.py tests/test_b1_b2_b3_runtime_registration.py tests/test_ai_native_entry_parameter_policy.py -q` - PASS, 31 tests passed after final timeout/prompt/confidence changes.
- `python3 scripts/crypto_ledger_audit.py --json` before restart - PASS; `total_trades=120`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.
- `bash scripts/restart_bot.sh --status` before restart - PASS; one running bot PID 2884.
- `bash scripts/restart_bot.sh --force` - PASS; old bot stopped, new bot started as PID 26327.
- `bash scripts/restart_bot.sh --status` after first restart - PASS; one running bot PID 26327.
- `python3 scripts/crypto_ledger_audit.py --json` after restart - PASS; `total_trades=120`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.
- 20-second post-restart stability check - PASS; PID 26327 remained the only running bot and ledger issue counts stayed 0.
- `python3 scripts/prompt_drift_audit.py` after process-doc update - PASS.
- `python3 scripts/session_bootstrap.py` after Phase board update - PASS; latest result is this session and active Phase remains Phase 3.
- Direct Ollama smoke with full entry prompt and 20-second timeout - PASS for parse/availability path; qwen2.5:7b returned `apply=false`, `confidence=0.75`, `latency_ms=18194.2`.
- `bash scripts/restart_bot.sh --force` after final timeout/prompt/confidence changes - PASS; new bot started as PID 32051.
- `bash scripts/restart_bot.sh --status` final check - PASS; one running bot PID 32051, uptime 03:06.
- `python3 scripts/crypto_ledger_audit.py --json` final check - PASS; `total_trades=120`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.

6. Runtime evidence:
- `/tmp/cryptobot.log` showed `Bot started in binance_virtual mode, execute=True`.
- Runtime reconciled one exchange position, `SOLUSDT`, into local state.
- Position ledger and broker-position records matched after restart.
- `data/ai_native_entry_params.jsonl` contains 22 runtime-generated decision rows at the final check.
- The first 17 rows came from the initial 3-second timeout code and are all `applied=false`, `reason=llm_unavailable`.
- After the final restart to PID 32051, five new rows were recorded:
  - `SOLUSDT` and `BNBUSDT`: `applied=false`, `reason=llm_unavailable`, about 20s timeout.
  - `BTCUSDT`: `applied=false`, `reason=llm_apply_false`, `confidence=0.85`, `latency_ms=17314.7`.
  - `SOLUSDT`: `applied=false`, `reason=llm_apply_false`, `confidence=0.54`, `latency_ms=14680.1`.
  - `BNBUSDT`: `applied=false`, `reason=llm_apply_false`, `confidence=0.75`, `latency_ms=17404.6`.
- No `applied=true` entry-parameter adjustment record existed at the final check, so there is no PnL/MFE/MAE benefit claim yet.
- Repeated yfinance `^TNX` errors were visible after restart. They are external-data fetch noise in the current runtime logs and were not introduced by the LLM entry-parameter patch.

7. Risk/safety checks:
- No `.env` values, credentials, API keys, Binance endpoint policy, risk gate, kill switch, broker adapter, or execution permissions were changed.
- Mainnet/live execution remains blocked.
- The new policy cannot submit orders and cannot bypass `Executor.execute_signal()`.
- The new policy is disabled outside `binance_virtual`.
- Low-confidence and LLM-failure tests verify fallback to the original signal.
- Safety invariant check passed on changed execution-adjacent files.

8. Checks before next task:
- Inspect `data/ai_native_entry_params.jsonl` after the next entry-parameter decision, especially the first `applied=true` row.
- Compare the policy's applied SL/TP/R values against later `data/trade_log.json` outcome fields, especially PnL, MFE, MAE, and exit reason.
- If no entries occur, do not infer benefit from uptime alone; this patch needs actual entry/outcome evidence.
- Keep yfinance `^TNX` noise separate from entry-parameter policy validation unless it starts blocking scan context or signal production.

9. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL, but a bounded applied-testnet entry-parameter path now exists.
- This adds a faster evidence route for the LLM-driven dynamic TP/SL objective while preserving deterministic risk controls.
- Phase 4 candidate promotion status is unchanged; no algorithm candidate was promoted.

10. Ideas found:
- Add a read-only entry-parameter outcome analytics script or extend the existing TP/SL outcome analytics so LLM-adjusted entry SL/TP records can be matched to trade outcomes.

11. Applied now:
- Implemented the bounded `binance_virtual` LLM entry-parameter policy.
- Wired it into scan and WS scalp entry paths.
- Added targeted tests for disabled mode, clamp application, low confidence fallback, and LLM failure fallback.
- Restarted the monitored `binance_virtual` bot and verified ledger consistency.

12. Deferred to phase:
- Phase 3: after enough `data/ai_native_entry_params.jsonl` records exist, especially `applied=true` rows, evaluate whether LLM-shaped initial SL/TP improves PnL/MFE/MAE over static defaults.
- Phase 6: any automatic threshold or policy update remains blocked until enough paired trade evidence exists.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Lead/Researcher: inspected Phase status, AI Native modules, persona routing, runtime entry paths, and current runtime logs.
- Lead/Coder: added the entry-parameter policy and runtime wiring.
- Lead/Execution/Safety reviewer: verified testnet-only gating, no direct order submission, risk-gate preservation, and safety invariant pass.
- Lead/QA: ran compile, targeted tests, regression tests, ledger audits, restart, and stability checks.
- Lead/Documentation Curator: saved this session result and updated the Phase board from verified evidence.
