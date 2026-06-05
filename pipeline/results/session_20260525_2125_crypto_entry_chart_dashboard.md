# Session Result - Crypto Entry Chart Dashboard

## Work goal

Add a read-only crypto dashboard chart that shows where long/short entries and exits occurred, while handling multiple traded symbols without hardcoding one coin.

## Changed files

- `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
- `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
- `/Users/ljm/STOCKBOT_V2/tests/test_dashboard_ops_api.py`

## Summary

- Added `/api/crypto/chart`, a read-only crypto chart endpoint.
- The endpoint auto-discovers symbols from `/Users/ljm/CRYPTO_PROJECT/data/trade_log.json` and `/Users/ljm/CRYPTO_PROJECT/data/backtest_cache`.
- The default symbol prefers a recently traded symbol with local candle cache, preventing first-load blocking on remote data.
- `interval=auto` selects the finest available local cache among `15m`, `5m`, `30m`, `1h`, `4h`, and `1d`.
- Entry/exit records are converted into chart markers:
  - LONG entry: green upward marker below the bar.
  - SHORT entry: red downward marker above the bar.
  - Exit/partial exit: blue/yellow circle marker.
- Added a TradingView Lightweight Charts candlestick panel to the crypto dashboard with symbol selector, interval controls, and a marker list.
- Remote kline fill-in uses Binance Futures testnet public `/fapi/v1/klines` only, asynchronously, with no order or signing path.
- Follow-up fix: BTCUSDT local `15m` cache ended on 2026-05-15 while trade markers were 2026-05-24 to 2026-05-25, causing markers to render at the far right/outside the candle range. The chart API now separates all trade markers from chart-visible markers, refreshes klines when markers are newer than the cache, and the UI auto-focuses the marker time window instead of fitting all 900 candles.
- Chart marker labels were shortened to LONG/SHORT/PART/EXIT while prices remain in the side panel, reducing label overlap.

## Research / context checked

- `pipeline/improvements/PHASE_STATUS.md`: confirmed Phase 3 active, `binance_virtual` baseline, mainnet permanently blocked, and crypto dashboard sections may be updated.
- `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`: confirmed existing crypto tab and Chart.js PnL charts.
- `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`: confirmed existing crypto log readers and paired `trade_log.json` enrichment.
- `/Users/ljm/CRYPTO_PROJECT/data/trade_log.json`: confirmed symbol, side, direction, price, pair_id, SL/TP fields exist.
- `/Users/ljm/CRYPTO_PROJECT/data/backtest_cache`: confirmed local candle cache for BTC/ETH/SOL/XRP intervals.
- Follow-up diagnosis: `/Users/ljm/CRYPTO_PROJECT/data/backtest_cache/BTCUSDT_15m.jsonl` latest loaded candle was 2026-05-15 UTC, while BTCUSDT trade markers in `/Users/ljm/CRYPTO_PROJECT/data/trade_log.json` extended to 2026-05-25 UTC.
- Playwright skill used for browser verification.

## Roles / passes used

- Researcher pass: mapped dashboard API, trade log shape, candle cache coverage, and Phase safety boundaries.
- Coder pass: implemented the endpoint, chart UI, and focused test.
- QA pass: ran compile, pytest, JS syntax check, API smoke checks, and Playwright visual verification.
- Multi-agent tool was not used because this session did not have explicit 대표님 instruction to spawn sub-agents.

## Tests run and result

- `python3 -m py_compile web/backend/pnl_server.py tests/test_dashboard_ops_api.py`
  - Result: PASS.
- `python3 -m pytest tests/test_dashboard_ops_api.py -q`
  - Result: PASS, `12 passed`.
- `node` inline dashboard script syntax check for `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
  - Result: PASS, `script 1 syntax ok`.
- API smoke through module import:
  - Result: PASS, `BTCUSDT`, `15m`, `cache`, `80` candles, `37` markers.
- Local API smoke on temporary `127.0.0.1:9010` server:
  - Result: PASS, `/api/crypto/chart?interval=auto&limit=80` returned `BTCUSDT 15m cache 80 37`.
  - Non-cached `BNBUSDT` returned `source=missing`, no blocking crash; upstream testnet response was `http_418`.
- Playwright browser verification:
  - Result: PASS.
  - Dashboard loaded from local static server with API base `http://localhost:9010`.
  - Chart meta observed: `BTCUSDT · 15m · 900 candles · 37 markers · cache`.
  - Marker panel rendered LONG/SHORT/EXIT rows.
  - Chart container rendered one Lightweight Charts child.
  - Screenshot saved at `/Users/ljm/STOCKBOT_V2/output/playwright/crypto-entry-chart-dashboard.png`.
- Follow-up API smoke on operational dashboard server:
  - Result: PASS, `http://127.0.0.1:9000/api/crypto/chart?symbol=BTCUSDT&interval=auto&limit=900` returned `source=testnet_klines`, `candle_count=900`, `marker_count=37`, `chart_marker_count=37`, and `alignment.status=aligned`.
- Follow-up Playwright browser verification:
  - Result: PASS.
  - Chart meta observed: `BTCUSDT · 15m · 900 candles · 37/37 markers · testnet`.
  - Visible chart window auto-focused around the 2026-05-24 to 2026-05-25 marker region instead of the full 900-candle history.
  - Screenshot saved at `/Users/ljm/STOCKBOT_V2/output/playwright/crypto-entry-chart-dashboard-fixed-zoom.png`.

## Risk / safety checks

- Binance mainnet/live order path added or enabled: `no`.
- Risk gate bypass added: `no`.
- Order submission, cancel, amend, leverage, margin, or position mutation code changed: `no`.
- API keys, `.env` values, credentials, or private tokens changed: `no`.
- Remote chart fallback uses unauthenticated testnet public kline read only; no signing, no order endpoint.
- Stock trading behavior intentionally unchanged; edits are limited to shared dashboard API/HTML and dashboard tests.

## Checks before next task

- Operational dashboard service on port 9000 was restarted and `/api/crypto/chart` was verified after the alignment fix.
- For symbols without local candle cache, the chart will show the marker panel but will hide out-of-range chart markers if testnet public klines are unavailable.
- If representative wants full coverage for every traded coin, add a background candle-cache refresh for symbols discovered from `trade_log.json`.

## Phase impact

- Phase affected: Phase 3 observability / evidence review.
- Status change: none.
- This does not count as AI Native action evidence and does not promote Phase 3.

## Ideas found

- Add a small read-only candle-cache warmer that follows `trade_log.json` symbols and stores `15m/1h` klines under `data/backtest_cache` so new traded symbols render without relying on live testnet availability.

## Applied now

- Implemented symbol auto-discovery.
- Implemented local-cache-first interval auto-selection.
- Implemented async testnet read-only fallback without blocking the dashboard event loop.
- Added Lightweight Charts marker visualization and marker side panel.
- Implemented candle/marker alignment metadata, stale-cache kline refresh, out-of-range marker hiding, and marker-window auto zoom.

## Deferred to phase

- Deferred idea: candle-cache warmer for all traded symbols.
- Target Phase: Phase 4 backtest/shadow fidelity or Phase 7 deferred infrastructure, depending on whether it is tied to validation data or dashboard-only operations.
- Reason for deferral: requires a small scheduled/background data workflow and retention policy, outside this dashboard-only patch.

## Blocked items requiring 대표님 decision

- None.
