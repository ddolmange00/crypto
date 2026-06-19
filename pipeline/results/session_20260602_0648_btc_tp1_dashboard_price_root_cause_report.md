# BTCUSDT TP1 / Dashboard Price Root-Cause Report

## Scope

대표님 요청에 따라 코드 변경 없이 원인 분석만 수행했다.

Investigated:

- BTCUSDT 2026-06-02 06:10 add-on, 06:17 TP1 partial close, 06:23 time-stop full close.
- Position monitor trigger path.
- Binance virtual/testnet order path.
- `trade_log.json` persistence path.
- Dashboard recent-trades path.
- Telegram position-update path.
- Binance plugin USD-M Futures public market data around 06:17 KST.

No runtime code was changed in this analysis round.

## Executive Summary

### Verified Facts

- The bot's TP1 decision log at `2026-06-02 06:17:45 KST` was:
  - `Position monitor: ✅ TP1 집행 [SCALP] ... BTCUSDT 숏 @ 71100.0000 (TP1=71101.1636)`
- Binance plugin USD-M Futures public 1m kline for `2026-06-02 06:17 KST` showed:
  - `open=71121.20`
  - `high=71134.60`
  - `low=71080.10`
  - `close=71093.00`
- Therefore, on Binance public USD-M Futures data, `TP1=71101.1636` being crossed is plausible.
- The dashboard `71192.10` close price came from `reports/binance_virtual_orders.jsonl` fill price, not from the monitor trigger price.
- Both close orders were real distinct testnet/demo order responses:
  - TP1 partial close order id `cpv-e6716bbeb30a`, raw Binance order id `13731540128`, updateTime `1780348664356`, avgPrice `71192.100000`.
  - TIME_STOP close order id `cpv-db22ebfa1694`, raw Binance order id `13731959378`, updateTime `1780349025449`, avgPrice `71192.100000`.
- The two dashboard close prices are identical because the testnet/demo order responses returned identical `avgPrice`, not because the dashboard copied the first row into the second row.

### Primary Root Cause

The system mixes two different market sources in one runtime flow:

1. TP/SL trigger decision price uses `BinanceLiveClient`, which reads public Binance USD-M Futures market data from `https://fapi.binance.com`.
2. Actual order fill price in `binance_virtual` uses signed Binance demo/testnet execution at `https://demo-fapi.binance.com`.
3. Dashboard recent trades display the demo/testnet order fill price.
4. Telegram position update displays the monitor trigger/current price.

This produces an unavoidable split:

- Telegram: "why the bot acted" price.
- Dashboard: "what the demo/testnet order response filled at" price.

When public futures data and demo/testnet orderbook data diverge, Telegram and dashboard will look inconsistent even if each component is faithfully displaying its own source.

## Evidence

### Phase / Runtime Boundary

`pipeline/improvements/PHASE_STATUS.md` confirms:

- Runtime baseline is `binance_virtual`.
- Mainnet/live trading is permanently blocked.
- Phase 3 is active and dynamic position management is under operationalization.

### Trigger Price Path

`bot.py` monitor loop builds the price map used by `PositionMonitor`:

- `bot.py:3091` creates `live = BinanceLiveClient()`.
- `bot.py:3100-3104` calls `resolve_trigger_price(last_price=live.get_last_price(sym), mark_price=live.get_mark_price(sym), ...)`.
- `bot.py:3107-3110` writes the resolved trigger price into `mark_prices[sym]`.

`engine/observe/scanner/binance_live_client.py` is public market data:

- `engine/observe/scanner/binance_live_client.py:20` sets `BINANCE_FAPI_BASE = "https://fapi.binance.com"`.
- `engine/observe/scanner/binance_live_client.py:134-144` gets last price from `/fapi/v1/ticker/price`.
- `engine/observe/scanner/binance_live_client.py:407-415` builds the URL from `BINANCE_FAPI_BASE` and performs unauthenticated public REST calls.

Conclusion:

- The TP/SL monitor is not using demo/testnet execution endpoint prices for trigger decisions.
- It is using public Binance Futures price data.

### TP1 Decision Path

`engine/execute/execution/position_monitor.py`:

- `position_monitor.py:501-503` defines TP1 hit:
  - long: `mark >= take_profit_1`
  - short: `mark <= take_profit_1`
- `position_monitor.py:519` calls `_close_partial(..., mark, ..., exit_reason="TP1_HIT")`.
- `position_monitor.py:533-536` builds the Telegram/log action text using `@ {mark:.4f}`.
- `position_monitor.py:550-562` sends `PositionUpdate(current_price=mark)` to Telegram.

Telegram formatting:

- `engine/infra/notify/telegram.py:282` reads `cur = update.current_price`.
- `engine/infra/notify/telegram.py:291-292` formats the footer as `현재가 ${cur}`.

Conclusion:

- Telegram's "현재가" in the TP1 update is the monitor trigger/current price, not the later dashboard fill price and not a refreshed chart price after the message.

### Order Execution / Fill Price Path

`config/settings.py`:

- `settings.py:14` sets `BINANCE_VIRTUAL_BASE_URL = "https://demo-fapi.binance.com"`.
- `settings.py:15` allowlists only that demo/testnet URL.
- `settings.py:201-203` rejects any non-approved Binance virtual URL.

`engine/execute/execution/binance_virtual.py`:

- `binance_virtual.py:75-98` creates a Binance Futures testnet client and refuses non-testnet base URLs.
- `binance_virtual.py:365-373` requires `binance_virtual` mode and uses the configured demo/testnet URL.
- `binance_virtual.py:877-881` builds order params and calls `self._client.new_order(order_params)`.
- `binance_virtual.py:895-903` builds a fill from the exchange response.
- `binance_virtual.py:1329-1331` chooses fill quantity and price from response fields:
  - `quantity = executedQty`
  - `price = avgPrice` if present, else fallback trigger price

Conclusion:

- Dashboard/trade_log close price is the Binance demo/testnet response `avgPrice`.
- The fallback trigger price is used only if `avgPrice` is missing/invalid.
- In the incident, `avgPrice` was present, so `71192.10` was trusted and persisted.

### Incident Order Evidence

From `reports/binance_virtual_orders.jsonl`:

#### 06:10 add-on

- ts: `2026-06-02T06:10:57.561871+09:00`
- order id: `cpv-1d2ba05f4f1d`
- side: `sell`
- reduce_only: `false`
- qty: `0.015`
- fill_price: `71314.4`
- raw avgPrice: `71314.400000`
- realized_pnl in old fill: `-4.4880000000001745`

Interpretation:

- This was a short add-on, not a close.
- The negative realized PnL was a fill-attribution bug in the old code path: non-reduce SELL was treated as realized PnL against an existing position.

#### 06:17 TP1 partial close

- ts: `2026-06-02T06:17:44.381040+09:00`
- order id: `cpv-e6716bbeb30a`
- raw Binance order id: `13731540128`
- side: `buy`
- reduce_only: `true`
- qty: `0.023`
- raw avgPrice: `71192.100000`
- fill_price persisted: `71192.1`

#### 06:23 TIME_STOP full close

- ts: `2026-06-02T06:23:45.471814+09:00`
- order id: `cpv-db22ebfa1694`
- raw Binance order id: `13731959378`
- side: `buy`
- reduce_only: `true`
- qty: `0.023`
- raw avgPrice: `71192.100000`
- fill_price persisted: `71192.1`

Interpretation:

- The two close rows are two distinct orders.
- Both returned the same `avgPrice` from demo/testnet.
- The dashboard did not invent the duplicate price; it read it from the order log / trade log pipeline.

### Trade Log Evidence

From `data/trade_log.json`:

#### Active opener after add-on merge

- opener id: `5b54cb5e`
- ts: `2026-06-02T05:23:37+09:00`
- direction: `SHORT`
- qty after add-on merge: `0.046`
- average entry price: `71516.0348`
- initial entry price: `71613.6`
- TP1: `71101.1636`
- TP2: `70654.3273`
- add-on count: `1`
- last add-on price: `71314.4`

#### Partial close

- id: `7cca25c6`
- ts: `2026-06-02T06:17:44+09:00`
- note: `partial_close`
- exit_reason: `TP1_HIT`
- qty: `0.023`
- price: `71192.1`

#### Final close

- id: `dd598059`
- ts: `2026-06-02T06:23:45+09:00`
- note: `full_close`
- exit_reason: `TIME_STOP`
- qty: `0.023`
- price: `71192.1`

Interpretation:

- The opener and both close rows are internally consistent with the order log fill prices.
- The historical close rows did not store trigger price separately at the time of the incident.

### Dashboard Path

`engine/infra/ops/crypto_dashboard_state.py`:

- `_parse_order_log` reads each order-log fill.
- `crypto_dashboard_state.py:431-441` reads `fill`, `side`, `realized_pnl`, `timestamp`, `symbol`, `price`, `quantity`, `fee`.
- `crypto_dashboard_state.py:448-465` includes only `realized_pnl != 0` fills in recent trade rows.
- `_enrich_trades_with_pairs` then matches those recent trade rows to close records by symbol/minute and price/qty/time proximity.
- `crypto_dashboard_state.py:1084-1095` sets:
  - `exit_price = t["price"]`
  - direction/signal/close type from matched close record
- `crypto_dashboard_state.py:1232` returns `recent_trades`.

Important:

- `crypto_dashboard_state.py` currently does not consume/display `trigger_price` or `fill_vs_trigger_bps`.
- `rg` only finds those fields in `trade_logger.py` and `position_monitor.py`, not in dashboard state construction.

Conclusion:

- Dashboard is fill-price-centric.
- It does not currently show both "trigger price" and "fill price".
- For this incident, because both demo/testnet fills returned `71192.10`, both dashboard rows display `71192.10`.

## Why 대표님's Observation Makes Sense

대표님 said:

- Telegram said TP1 around `71100`.
- The Binance screen did not appear to go there.
- Final close said `71165`.
- Average close/fill should be somewhere between those trigger points, not both `71192`.

The code/data answer:

1. If the screen was Binance demo/testnet, it can differ from the bot's trigger source because the bot's trigger source is public Binance Futures `fapi.binance.com`, not demo/testnet chart data.
2. Binance plugin public USD-M Futures data shows `71101` was crossed at 06:17 KST, so the trigger itself is plausible against public futures data.
3. But both close fills at `71192.10` came from demo/testnet order `avgPrice`, which can diverge from public futures candles and did diverge here.
4. The dashboard shows fill price, not trigger price.
5. Telegram position update shows trigger/current price, not fill price.

Therefore the inconsistency is real, but it is not best explained as a simple dashboard formatting bug.

The stronger explanation is:

> The bot uses public futures market data for decisions and demo/testnet order responses for fills. The dashboard and Telegram expose different sides of that split without labeling them clearly.

## Severity Assessment

### S0 / real-money leak

Not found in inspected execution path.

- `binance_virtual` signed order client rejects non-testnet base URLs.
- Mainnet/live execution remains blocked by settings and allowlist.

### S1 / risk or execution correctness

Present as a testnet execution-fidelity risk:

- TP/SL decisions are made on public market data.
- Fills are taken from demo/testnet execution data.
- If those sources diverge, realized PnL, R-multiple, dashboard close price, and future learning data can be contaminated by demo/testnet fill artifacts.

This is not a live-money leak, but it is material because this project uses `binance_virtual` evidence for Phase 3+ validation.

### S2 / observability and operator confusion

Present:

- Dashboard does not display trigger price vs fill price.
- Telegram says "현재가" for the monitor trigger/current price; after a bounce or if user is viewing another venue/source, this can look false.
- `slippage_bps` in `binance_virtual._build_fill()` is hardcoded `0.0`, so abnormal trigger-vs-fill divergence is not surfaced as slippage.

## Recommended Fix Direction for Claude

No code was changed in this analysis round. Recommended implementation work for Claude:

### Option A — Source Consistency

Choose one authoritative market source for `binance_virtual` runtime evidence.

If `binance_virtual` means Binance demo/testnet execution:

- TP/SL trigger price should use demo/testnet ticker/mark/trade data, or
- the system must explicitly label that trigger decisions are based on public main futures while fills come from demo/testnet.

If public Binance Futures is the intended chart/price authority:

- Do not treat demo/testnet `avgPrice` as quality execution evidence without a slippage/divergence warning.

### Option B — Trigger/Fill Dual Audit

Persist and display both:

- `trigger_price`
- `trigger_source`
- `fill_price`
- `fill_source`
- `fill_vs_trigger_bps`
- raw order id/updateTime

Current code now has `trigger_price` / `fill_vs_trigger_bps` in `position_monitor.py` and `trade_logger.py`, but dashboard does not consume them yet.

### Option C — Slippage / Divergence Guard

Before accepting a demo/testnet close fill as normal evidence:

- compute `abs(fill_price / trigger_price - 1) * 10000`
- if above a threshold, label it `testnet_fill_divergence`
- exclude or separately bucket it in learning metrics / dashboard win-rate / R-multiple evidence

For this incident:

- TP1 trigger approx `71100`
- fill `71192.1`
- divergence is about `+12.95 bps` for a BUY close, unfavorable for a short.

### Option D — Dashboard UX

Dashboard close rows should not show only one "청산" price when trigger and fill can differ.

Suggested labels:

- `발동가`: monitor trigger price
- `체결가`: exchange/demo avgPrice
- `차이`: bps and sign
- `source`: public futures vs demo/testnet

### Option E — Telegram Wording

For position-update messages, rename or clarify:

- Current `현재가` is monitor trigger/current price.
- It is not necessarily the exchange fill price.

Possible wording:

- `판단가`
- `모니터 기준가`
- or `현재가(판단)` with separate `체결가` when available.

## Final Classification

### Confirmed

- TP1 trigger against public Binance USD-M Futures data is plausible.
- Dashboard `71192.10` is the demo/testnet fill avgPrice.
- Both close rows used distinct testnet orders but received identical `avgPrice`.
- Dashboard currently presents fill price, not trigger price.
- Telegram currently presents monitor trigger/current price, not fill price.
- The system mixes public futures trigger data with demo/testnet execution fill data.

### Not proven

- Whether 대표님's visible Binance screen was public futures, demo/testnet futures, spot, or another venue at the exact second.
- Whether demo/testnet orderbook actually had stale best ask at `71192.10` or Binance demo returned a synthetic/stale avgPrice. The local evidence only proves the raw response contained that avgPrice.

### Most likely root cause

Market-source mismatch plus insufficient observability:

> Public Binance Futures price triggered the bot, while Binance demo/testnet returned fill avgPrice. Dashboard and Telegram each showed only one side of that split, so the operator saw contradictory prices.

## Rollback / Safety Note

This report is read-only analysis. It changes no order logic, risk policy, `.env`, or runtime state.
