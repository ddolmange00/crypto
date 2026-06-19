# Session Result — IMP-C2/C3 Runtime Connection and Wording Fix

> Superseded note (2026-05-25): the C3 absence claim in this result was later
> found incomplete. Existing `SocialMonitorClient` already implements
> NewsAPI/CryptoPanic/Nitter ingestion, and current `bot.py` bridges
> `MarketSnapshot.social_events` into `NewsSentimentGate`. Use current
> `REGISTRY.md` and later session results as the active C3 status source.

1. Work goal:
- Correct IMP-C2/C3 claims so documentation matches runtime behavior, and connect IMP-C3 News/Sentiment gate to the actual bot entry path.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `bot.py`
- `engine/risk/risk/live_drawdown_monitor.py`
- `engine/risk/risk/news_sentiment_gate.py`
- `tests/test_imp_c2_live_drawdown_monitor.py`
- `tests/test_imp_c3_news_sentiment_gate.py`
- `tests/test_command_smoke_2026_05_18.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_risk_engine.py`
- `tests/test_kill_switch.py`
- `tests/test_shadow_runner.py`
- `tests/test_shadow_policy_lab.py`
- `tests/test_backtest_queue.py`

3. Changed files:
- `bot.py`
- `engine/risk/risk/live_drawdown_monitor.py`
- `tests/test_imp_c3_news_sentiment_gate.py`
- `pipeline/improvements/REGISTRY.md`
- `pipeline/results/session_20260525_1055_c2_c3_runtime_wording_fix.md`

4. Summary:
- Researcher pass verified that IMP-C2 was already connected to `bot.py` through `_live_dd_monitor_loop`, but its 10% threshold callback only sends a warning. It does not reduce positions or change exchange leverage.
- Corrected IMP-C2 wording in code comments/docstring and REGISTRY: DD 10% is a warning/deleverage-intent callback; DD 15% activates entry-only kill switch.
- Researcher pass verified that IMP-C3 had a working `NewsSentimentGate` module and tests, but no `bot.py` runtime entry hook.
- Added `bot._evaluate_news_entry_gate(signal)` and called it in `_run_scan_once()` after deterministic signal gates and before signal accounting/order execution.
- When `CRYPTO_NEWS_GATE_ENABLED=1`, active high-impact events registered in the module singleton now block entries before `executor.execute_signal()` and record a shadow blocked opportunity.
- If the news gate is explicitly enabled and evaluation fails, the hook fails closed for entry safety.
- Initial REGISTRY wording from this pass understated the C3 data path. Follow-up audit `pipeline/results/session_20260525_1104_news_api_bridge_audit.md` verified existing NewsAPI/CryptoPanic/Nitter polling in `SocialMonitorClient` and connected scanner `social_events` into the gate.

5. Tests run and result:
- `python3 -m py_compile bot.py engine/risk/risk/live_drawdown_monitor.py engine/risk/risk/news_sentiment_gate.py tests/test_imp_c2_live_drawdown_monitor.py tests/test_imp_c3_news_sentiment_gate.py` — PASS
- `python3 -m pytest tests/test_imp_c2_live_drawdown_monitor.py tests/test_imp_c3_news_sentiment_gate.py -q` — 39 PASS
- `python3 -m pytest tests/test_command_smoke_2026_05_18.py tests/test_b1_b2_b3_runtime_registration.py tests/test_imp_c2_live_drawdown_monitor.py tests/test_imp_c3_news_sentiment_gate.py -q` — 56 PASS
- `python3 -m pytest tests/test_risk_engine.py tests/test_kill_switch.py tests/test_shadow_runner.py tests/test_shadow_policy_lab.py tests/test_backtest_queue.py -q` — 71 PASS
- `python3 scripts/safety_invariant_check.py --paths bot.py engine/risk/risk/live_drawdown_monitor.py engine/risk/risk/news_sentiment_gate.py tests/test_imp_c2_live_drawdown_monitor.py tests/test_imp_c3_news_sentiment_gate.py pipeline/improvements/REGISTRY.md` — PASS
- `python3 scripts/prompt_drift_audit.py` — PASS

6. Risk/safety checks:
- No live/mainnet execution path, order endpoint, or risk-gate bypass was added.
- IMP-C3 blocks before `executor.execute_signal()`, so no order can be emitted on a news-gate block.
- IMP-C2 still does not emit orders for deleverage; it only warns at the lower threshold and activates entry-only kill at the higher threshold.
- Binance runtime boundary remains `binance_virtual`.
- `.env` was not edited.

7. Phase impact:
- Phase 2 status is unchanged.
- C2/C3 registry claims now match verified runtime behavior.
- C3 is no longer logic-only; the bot entry path now checks the singleton news gate.

8. Ideas found:
- None net-new.

9. Applied now:
- C3 `bot.py` runtime entry hook.
- C3 helper tests for registered-event blocking, other-symbol pass-through, and fail-closed behavior when enabled.
- C2 wording correction from auto-deleverage to warning/entry-kill.

10. Deferred to phase:
- Phase 5/Execution hardening: real auto-deleverage order flow would require explicit risk-gated partial-exit policy and testnet recovery tests.
- Superseded by `pipeline/results/session_20260525_1104_news_api_bridge_audit.md`: existing NewsAPI/CryptoPanic/Nitter polling now feeds C3 through scanner `social_events`.

11. Blocked items requiring 대표님 decision:
- None.
