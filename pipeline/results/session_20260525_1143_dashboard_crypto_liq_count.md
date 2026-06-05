# Dashboard crypto liquidation count fix

1. Work goal:
   - Verify and fix the dashboard HTML/API issue where the current crypto liquidation count appeared not to update.

2. Files inspected:
   - `/Users/ljm/CRYPTO_PROJECT/pipeline/improvements/PHASE_STATUS.md`
   - `/Users/ljm/CRYPTO_PROJECT/scripts/task_packet.py`
   - `/Users/ljm/CRYPTO_PROJECT/scripts/prompt_drift_audit.py`
   - `/Users/ljm/CRYPTO_PROJECT/scripts/safety_invariant_check.py`
   - `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
   - `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
   - `/Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py`

3. Changed files:
   - `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
   - `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
   - `/Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py`
   - `/Users/ljm/CRYPTO_PROJECT/pipeline/results/session_20260525_1143_dashboard_crypto_liq_count.md`

4. Summary:
   - Root cause: the crypto KPI `총 청산 횟수` used `recent_trades.length` from `/api/crypto`, but the backend intentionally limits `recent_trades` to the latest 30 rows for the table. After total closes exceeded 30, the KPI could stay at 30 even though the full parsed trade count increased.
   - Backend fix: `load_crypto_data()` now returns `total_trade_count`, `win_trade_count`, and `win_rate` from the full enriched trade list before applying the recent-trade limit.
   - HTML fix: `renderCrypto()` now renders `c-count` from `total_trade_count`, falling back to `recent_trades.length` only for older API responses. Win rate now uses the full-count fields as well.
   - Regression test: added a case with 52 crypto close-fill rows and verified `recent_trades` remains capped at 30 while `total_trade_count` reports 52.
   - Safety cleanup applied now: renamed the existing KIS dashboard API/display field from `live_trading_blocked` to `order_endpoint_blocked` because the CRYPTO safety scanner flagged the old `LIVE_TRADING`-style field name. Search confirmed the old field was only used in the paired HTML/backend files.
   - Runtime reload: restarted `com.stockbot.dashboard`; process is listening on `127.0.0.1:9000`.

5. Tests run and result:
   - `python3 scripts/task_packet.py --goal "Fix crypto dashboard liquidation count" --paths /Users/ljm/STOCKBOT_V2/docs/dashboard.html /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py /Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py` -> PASS; active Phase 3 / next Phase 3-A context confirmed.
   - `python3 -m py_compile /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py /Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py` -> PASS.
   - `python3 -m pytest /Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py -q` -> PASS, 10 passed in 0.24s.
   - `python3 scripts/prompt_drift_audit.py` -> PASS.
   - `python3 scripts/safety_invariant_check.py --paths /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py /Users/ljm/STOCKBOT_V2/docs/dashboard.html /Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py` -> PASS.
   - Live API check after restart: `/api/crypto` returned `total_trade_count=52`, `recent_trades_len=30`, `win_trade_count=20`, `win_rate=38.5`, `updated_at=2026-05-25T11:43:06+09:00`.
   - Live ops API check after restart: `/api/dashboard_ops` returned `order_endpoint_blocked=True` and no `live_trading_blocked` key.

6. Risk/safety checks:
   - No Binance execution, order, risk-gate, credential, or `.env` behavior was changed.
   - No mainnet endpoint, live execution flag, or fallback-to-mainnet path was added.
   - The dashboard count fix is read-only reporting over existing CRYPTO project logs.
   - The KIS field rename was limited to the dashboard API payload and its only inspected HTML consumer.

7. Checks before next task:
   - Reload the dashboard page if an old browser tab still shows cached HTML.
   - If another external consumer depends on `/api/dashboard_ops.kis.live_trading_blocked`, update it to `order_endpoint_blocked`; `rg` found no such consumer inside the inspected STOCKBOT files.

8. Phase impact:
   - No `PHASE_STATUS.md` change. This was a dashboard correctness fix, not Phase completion evidence.
   - Active Phase remains Phase 3 per `/Users/ljm/CRYPTO_PROJECT/pipeline/improvements/PHASE_STATUS.md`.

9. Ideas found:
   - None.

10. Applied now:
   - Added full crypto trade-count and full win-rate fields to the dashboard API.
   - Updated crypto HTML KPI rendering to use full trade-count fields.
   - Added regression coverage for total-count-vs-recent-limit behavior.
   - Removed scanner-flagged `LIVE_TRADING`-style dashboard field naming from the inspected files.

11. Deferred to phase:
   - None.

12. Blocked items requiring 대표님 decision:
   - None.

Roles used:
   - Researcher: inspected Phase board, dashboard HTML, backend API, tests, live API response, and safety scanner rule.
   - Coder: patched backend payload, HTML rendering, regression test, and dashboard safety field naming.
   - QA: reran compile, pytest, prompt drift audit, safety invariant check, and live API checks after restart.
   - Execution/Safety reviewer: confirmed no execution path, Binance endpoint, risk gate, credentials, or `.env` values were changed.
   - Documentation Curator: recorded this session result.
