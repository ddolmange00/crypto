# Session 2026-05-26 03:30 KST - Entry Parameter Runtime Check

## Priority Snapshot

- **✅ 완료/정상**: `applied_true`가 10건 생겼다. 새 prompt가 LLM의 `apply=false` 고착을 일부 풀었다.
- **⚠️ 중요 문제/리스크**: 10건 모두 `SOLUSDT` 기존 롱 포지션이 열린 상태에서 나온 반복 신호였다. 바로 뒤의 add-on 평가가 `should_add=False`, 예: `r=-0.21<1.00`, 로 막아 실제 신규/추매 체결에는 연결되지 않았다.
- **⛔ 차단/대표님 결정 필요**: 없음.
- **➡️ 다음 단계**: 기존 포지션이 있는 심볼에서는 entry-parameter LLM 호출을 add-on 가능성 판단 뒤로 늦추거나 스킵해 12~18초 latency 낭비를 줄이는 패치를 검토한다.

1. Work goal:
Check whether the bounded LLM entry-parameter policy started producing `applied=true` records and whether those records reached actual testnet entries.

2. Files inspected:
- `data/ai_native_entry_params.jsonl`
- `data/trade_log.json`
- `/tmp/cryptobot.log`
- `/tmp/cryptobot.out`
- `bot.py`
- `pipeline/improvements/PHASE_STATUS.md`

3. Files changed:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_0330_entry_param_check.md`

4. Runtime findings:
- Bot status: one running bot, PID 36421.
- Ledger audit: `total_trades=120`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.
- Entry-parameter analytics:
  - Total decisions: 64
  - `applied_true`: 10
  - `applied_false`: 54
  - LLM parsed/available: 37
  - LLM unavailable: 27
  - Reasons: `ok=10`, `llm_apply_false=27`, `llm_unavailable=27`
  - Applied symbol distribution: `SOLUSDT=10`
  - Status: `applied_records_ready_for_outcome_review`
- Applied rows changed SOLUSDT levels from roughly `tp1R=1.0`, `tp2R=1.8519` to `tp1R=1.5`, `tp2R=2.3`, with tighter risk distance.
- No applied row matched a later trade entry yet. Analytics match reason: `no_entry_after_decision`.

5. Root-cause evidence:
- Runtime log around 03:29 KST:
  - Persona router adjusted SOLUSDT first.
  - Entry parameter policy applied: `conf=0.85`, SL/TP changed.
  - Immediately after, IMP-088 add-on evaluation reported `existing=long should_add=False reason=r=-0.21<1.00 persona=SCALP_BURST`.
- `data/trade_log.json` shows an existing open SOLUSDT long entry at `2026-05-26T02:36:10+09:00`.
- Therefore the policy is now producing applied decisions, but they are being generated on same-symbol repeat signals while an existing position prevents a new/add-on order.

6. Tests/checks run:
- `bash scripts/restart_bot.sh --status` - PASS, one bot PID 36421.
- `python3 scripts/crypto_ledger_audit.py --json` - PASS, all issue counts 0.
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 10` - PASS, no analytics issues.
- Log inspection with `rg` - PASS, confirmed AINC applied rows followed by IMP-088 add-on block.

7. Risk/safety checks:
- No broker, risk gate, kill switch, Binance endpoint, `.env`, credentials, or live/mainnet behavior changed.
- Mainnet/live remains blocked.
- The current issue is latency/noise, not a risk-gate bypass.

8. Checks before next task:
- Do not claim PnL impact yet; no `applied=true` row has matched a real new/add-on trade outcome.
- Before more runtime waiting, consider moving/skipping entry-parameter calls for already-open same-symbol positions that are not add-on eligible.

9. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL.
- Entry-parameter policy has moved from `no applied rows` to `applied rows exist but no trade outcome match`.

10. Ideas found:
- Add a guard so entry-parameter LLM is skipped for an existing same-direction position unless add-on evaluation is eligible or explicitly being evaluated for add-on parameters.

11. Applied now:
- Updated Phase board and saved this runtime check.

12. Deferred to phase:
- Phase 3: reduce wasted entry-parameter LLM calls on existing-position repeat signals.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Lead/Researcher: inspected runtime journal, trade log, bot logs, and scan flow.
- Lead/Execution/Safety reviewer: confirmed executor/risk gate remained intact and ledger is clean.
- Lead/Documentation Curator: updated Phase board and saved this result.
