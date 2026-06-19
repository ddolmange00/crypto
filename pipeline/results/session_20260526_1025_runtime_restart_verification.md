# Session 2026-05-26 10:25 KST - Runtime Restart Verification

## Priority Snapshot

- **✅ 완료/정상**: 기존 pre-patch bot PID 43213은 종료됐고, 새 bot PID 24712가 `/Users/ljm/CRYPTO_PROJECT`에서 `bot.py`로 실행 중이다.
- **✅ 완료/정상**: 재시작 boot audit과 ledger audit 모두 orphan/stale/duplicate/mode/size issue 0을 보고했다.
- **⚠️ 중요 문제/리스크**: 기본 `/usr/bin/python3` HTTPS 경로가 Binance mainnet public ping/Deribit/Telegram에서 `Connection reset by peer`를 반복했고, safety monitor가 kill switch를 `entry_only`에서 `all_block`으로 승격했다.
- **⛔ 차단/대표님 결정 필요**: 현재 `data/kill_switch.json`은 `active=true`, `mode=all_block`, `reason=binance_outage_consecutive_fails_5`다. 신규 진입과 자동 청산이 모두 차단되는 긴급정지 상태이므로, 원인 조치 없이 수동 해제하면 안 된다.
- **➡️ 다음 단계**: Python HTTPS runtime 경로 또는 exchange incident monitor ping 대상/구현을 먼저 고친 뒤, 대표님 승인으로 kill switch 해제와 재시작 검증을 진행한다.

1. Work goal:
   - 대표님이 재시작한 `binance_virtual` runtime이 pre-patch PID에서 새 프로세스로 교체됐는지 확인한다.
   - Phase 3 evidence collection을 계속해도 되는 장부/상태인지 읽기 전용으로 확인한다.

2. Changed files:
   - `pipeline/results/session_20260526_1025_runtime_restart_verification.md`
   - `pipeline/improvements/PHASE_STATUS.md`

3. Summary:
   - `bash scripts/restart_bot.sh --status` reported one running bot: `PID=24712`.
   - `ps -p 43213` returned no process, confirming the old pre-patch PID is no longer alive.
   - `ps -p 24712 -o pid,lstart,etime,command` reported:
     - `24712 Tue May 26 10:23:53 2026 ... Python -u bot.py`
   - `/tmp/cryptobot.out` showed:
     - stale singleton lock cleanup for dead PID 43213
     - lock acquired by PID 24712
     - Binance demo/virtual broker initialized
     - exchange returned no open positions
     - boot audit issue counts all 0
     - bot started in `binance_virtual mode, execute=True`
     - scenario worker, scan loop, position monitor, safety monitor, WebSocket client, and WS kline consumer started
   - Log search for `[ENTRY-FLOOR]`, fatal errors, and order/fill markers showed only the bot-start marker. No `[ENTRY-FLOOR]` line exists yet because no new filled entry was observed after restart.
   - Warnings observed in boot logs were external network/notification failures:
     - Telegram send SSL handshake timeout
     - public/basis/cross-exchange fetch connection resets
     These did not stop the bot startup, boot audit, WebSocket startup, or ledger audit in the initial check.
   - After several safety-monitor cycles, Binance mainnet public REST ping failures reached the configured incident thresholds:
     - `binance_unstable_consecutive_fails_3` at 10:26:24 KST -> `entry_only`
     - `binance_unstable_consecutive_fails_4` at 10:27:24 KST -> `entry_only`
     - `binance_outage_consecutive_fails_5` at 10:30:28 KST -> `all_block`
   - Current `kill_switch` state:
     - `active=true`
     - `mode=all_block`
     - `reason=binance_outage_consecutive_fails_5`
     - `should_block_entry=True`
     - `should_block_exit=True`
   - Root-cause evidence:
     - `curl https://fapi.binance.com/fapi/v1/ping` returned HTTP 200 in 0.112s.
     - `/usr/bin/python3` urllib and requests failed against Binance mainnet public ping, Binance spot ping, and Deribit with `Connection reset by peer`.
     - `/usr/bin/python3` uses `LibreSSL 2.8.3`; requests/urllib3 emits a NotOpenSSL warning in this environment.
     - `/opt/homebrew/bin/python3.11` uses `OpenSSL 3.6.2` and passed Binance mainnet public ping, but lacks the `websocket` module required by the current bot runtime.
     - `/usr/bin/python3` can reach `https://testnet.binancefuture.com/fapi/v1/ping`; the failing monitor endpoint is the Binance mainnet public health ping used by `ExchangeIncidentMonitor`.

4. Tests run and result:
   - `sed -n '65,112p' pipeline/improvements/PHASE_STATUS.md`
     - Result: passed; active Phase remains Phase 3 and runtime baseline remains `binance_virtual`.
   - `bash scripts/restart_bot.sh --status`
     - Result: passed; `PID=24712`.
   - `ps -p 43213 -o pid=,etime=,command=`
     - Result: old PID not found.
   - `tail -n 220 /tmp/cryptobot.out`
     - Result: restart and boot sequence verified.
   - `ps -p 24712 -o pid=,lstart=,etime=,command=`
     - Result: new `bot.py` process verified.
   - `python3 scripts/crypto_ledger_audit.py --json`
     - Result: passed; `open_positions=0`, `position_state_records=0`, `broker_position_records=0`, all issue counts 0.
   - `python3 scripts/ai_native_shadow_readiness.py --json`
     - Result: passed as diagnostic; evidence floor still not met.
     - Current active evidence mode: `binance_virtual_applied`.
     - Regime-metadata-qualified management evidence: `14/30`, remaining `16`.
     - Testnet applied management records: `27/30`, remaining `3`.
     - Current issue: `no_open_position`.
     - Next action reported by script: `wait_for_or_create_testnet_position_before_collection`.
   - `rg -n "\\[ENTRY-FLOOR\\]|Bot started|Traceback|CRITICAL|ERROR|RuntimeError|execute_signal|진입|filled|FILLED|order" /tmp/cryptobot.out | tail -80`
     - Result: no fatal error markers found in this search; only `Bot started in binance_virtual mode, execute=True` matched.
   - `python3 -c 'from engine.risk.risk.kill_switch import get_kill_info, should_block_entry, should_block_exit, format_kill_status; ...'`
     - Result after escalation: `mode=all_block`, `should_block_entry=True`, `should_block_exit=True`, status `매매 전면 차단 (긴급정지)`.
   - `curl -sS -m 8 -w ... https://fapi.binance.com/fapi/v1/ping`
     - Result: HTTP 200, body `{}`, total time 0.112s.
   - Python HTTPS comparison:
     - `/usr/bin/python3` urllib failed Binance mainnet public ping and Deribit with `Connection reset by peer`.
     - `/usr/bin/python3` requests failed Binance mainnet public ping and Deribit with `Connection reset by peer`.
     - `/opt/homebrew/bin/python3.11` urllib passed Binance mainnet public ping but failed Deribit.
     - `/opt/homebrew/bin/python3.11` imports `dotenv`, `requests`, `numpy`, and `pandas`, but `websocket` is missing.
   - `python3 - <<'PY' ... testnet.binancefuture.com/fapi/v1/ping ...`
     - Result: `/usr/bin/python3` passed Binance Futures testnet ping but failed Binance mainnet public ping.
   - `python3 scripts/prompt_drift_audit.py`
     - Result: PASS.
   - Trailing whitespace check with `rg -n "[ \t]+$" ...`
     - Result: no matches.

5. Checks before next task:
   - Do not mark Phase 3 done. Evidence floor remains unmet.
   - Do not claim the entry distance floor has protected a live/testnet entry yet. The restart is verified, but post-restart entry evidence is still needed.
   - Do not reset kill switch just to resume trading. The current `all_block` came from repeated Python HTTPS monitor failures and should be cleared only after the root runtime/network path is corrected or explicitly accepted by 대표님.
   - If using `/opt/homebrew/bin/python3.11` as `CRYPTO_PYTHON`, install/verify missing runtime dependencies first; current check shows `websocket` is missing.
   - If keeping `/usr/bin/python3`, fix or reroute the exchange incident monitor so Binance testnet/public health checks do not falsely trip `all_block` while the testnet order path is healthy.
   - After the kill-switch root cause is handled and reset is approved, watch next new entry for `[ENTRY-FLOOR] applied ...` in `/tmp/cryptobot.out`.
   - After the next new entry, compare `data/trade_log.json` entry/SL/TP distances against the configured floor.

6. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - The previous runtime-restart blocker for the entry distance floor is resolved.
   - Phase 3 evidence collection is now blocked by `all_block` kill switch until the Python HTTPS/monitor root cause is handled and the kill switch is explicitly reset.
   - Post-entry verification remains required before treating the floor as proven on a new runtime trade.
   - Phase 4, Phase 5, Phase 6, and Phase 7 statuses are unchanged.

7. Ideas found:
   - None.

8. Applied now:
   - Verified restart from pre-patch PID 43213 to current PID 24712.
   - Verified boot audit and ledger audit issue counts are 0.
   - Identified the restart-time blocker as Python HTTPS monitor failures causing persistent kill switch escalation to `all_block`.
   - Updated Phase board runtime/evidence wording from this saved result.

9. Deferred to phase:
   - Phase 3: fix the exchange incident monitor/runtime HTTPS path or explicitly choose a safe reset procedure before resuming evidence collection.
   - Phase 3: verify `[ENTRY-FLOOR]` and trade-log SL/TP distances on the next new testnet entry.
   - Phase 3: continue collecting regime-metadata-qualified management actions until `30/30` floor is met.

10. Blocked items requiring 대표님 decision:
   - Decide whether to keep the current `all_block` until the Python HTTPS issue is fixed, or approve a controlled kill-switch reset after accepting the monitor false-positive risk. The safer recommendation is not to reset yet.

11. Roles/agents used:
   - Lead/Researcher: inspected Phase board, process state, boot log, readiness, and ledger audit.
   - Lead/Execution-Safety Reviewer: verified the running runtime remains `binance_virtual` and no ledger issue is present.
   - Lead/Documentation Curator: recorded the restart verification and updated Phase board evidence text.
