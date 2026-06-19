# Session 2026-05-26 16:14 KST - Telegram Leverage ROE Display

## Priority Snapshot

- **✅ 완료/정상**: entry Telegram alert now labels SL/TP percentages as price movement and, when leverage is available, also shows approximate leverage-adjusted ROE.
- **⚠️ 중요 문제/리스크**: Existing TP/SL policy is not leverage-targeted; leverage affects position sizing, not the displayed price-distance calculation.
- **⛔ 차단/대표님 결정 필요**: 없음.
- **➡️ 다음 단계**: Next real entry alert should show `레버리지: Nx` plus `가격 ... | Nx≈...% ROE`, preventing price-percent vs ROE confusion.

1. Work goal:
Clarify whether Telegram entry alert `SL/TP +0.x%` means price movement or leverage-adjusted return, and patch the alert so 대표님 can see applied leverage and approximate ROE directly.

2. Changed files:
- `engine/infra/notify/telegram.py`
- `tests/test_telegram_notifier.py`
- `pipeline/results/session_20260526_1614_telegram_leverage_roe_display.md`

3. Summary:
- Verified the existing alert percentage is raw price movement:
  - LONG: `(level - entry) / entry * 100`
  - SHORT: `(entry - level) / entry * 100`
- Verified entry execution returns applied leverage in `ExecutionReport.leverage`.
- Fixed the notifier to prefer `report.leverage` over `signal.leverage`, because the runtime signal passed to the notifier can still be the pre-executor signal.
- Alert now labels percentages as `가격 ...%` and adds `Nx≈...% ROE` when leverage is known.
- Added a regression test proving a filled report with `leverage=10` produces `레버리지: 10x` and approximate ROE text.

4. Tests run and result:
- `python3 -m py_compile engine/infra/notify/telegram.py tests/test_telegram_notifier.py` — PASS.
- `python3 -m pytest tests/test_telegram_notifier.py -q` — PASS (`4 passed`).
- `python3 scripts/safety_invariant_check.py --paths engine/infra/notify/telegram.py tests/test_telegram_notifier.py` — PASS.
- `python3 scripts/crypto_ledger_audit.py --json` — PASS: `open_positions=0`, broker/local records `0`, all issue counts `0`.

5. Checks before next task:
- On the next real `binance_virtual` entry, inspect Telegram alert text and confirm it includes applied leverage and ROE estimate.
- If 대표님 wants TP/SL levels themselves to be leverage-targeted, patch `engine/execute/execution/entry_distance_floor.py` or the entry-parameter policy separately; this session only fixed display ambiguity.

6. Phase impact:
- Phase 3 runtime observability improved. No Phase promotion status changed.

7. Ideas found:
- Leverage-aware TP/SL targeting could be added as a separate policy if the desired target is ROE-based rather than price-movement-based.

8. Applied now:
- Telegram entry alert leverage display from `ExecutionReport.leverage`.
- Explicit price-percent and approximate ROE-percent display.
- Regression test for the alert behavior.

9. Deferred to phase:
- Phase 3/5 policy decision: whether entry SL/TP distance should target minimum ROE after leverage, not only ATR/R/floor price distance.

10. Blocked items requiring 대표님 decision:
- 없음.
