# Session Result - Crypto dashboard engine inventory

## Priority Snapshot

- ✅ Completed: Crypto dashboard now shows all implemented entry engines, not only active or historically observed engines.
- ✅ Verified: Backend returns 28 implemented engines, 8 currently reflected engines, and 6 engines with trade-log performance records in the current local data.
- ⚠️ Important: `진입 n` counts opener rows and `청산 n` counts paired close rows; partial closes can make close rows exceed opener rows for an engine.
- ⛔ Blocked: None.
- ➡️ Next: Use the table to decide which inactive/candidate engines need backtest, shadow, or promotion review.

1. Work goal:
   - Fix the dashboard gap where engine-level performance did not show the full implemented engine list.
   - Show simple descriptions, implementation status, current reflection status, applied symbols, preset/source, entry count, close count, win rate, average PnL, and latest activity.

2. Changed files:
   - `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
   - `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`

3. Summary:
   - Added a read-only crypto entry-engine inventory built from inspected local facts:
     - runtime engine pool constants based on `bot.py`
     - optional engine env flags
     - candidate/backtest-only engine classes from `engine/infra/backtest/engine_presets.py`
     - current `.env` `PRESET_PER_SYMBOL`
     - `data/trade_log.json` opener/paired-close records
   - The API now includes inactive implemented engines, candidate/off engines, and backtest-only engines instead of dropping them from the table.
   - The dashboard table now displays:
     - `엔진`, `구현`, `반영`, `적용 심볼`, `프리셋/출처`, `진입 n`, `청산 n`, `승률`, `평균 PnL%`, `최근`
   - Current local API verification returned:
     - implemented engines: 28
     - currently reflected engines: 8
     - engines with observed performance records: 6
   - Current reflected engines from the local `.env`/preset state include:
     - `Scalp1m`, `Scalp3m`, `Day5m`, `Day15m`, `Breakdown`, `TrendPullback`, `WyckoffSpring`, `AlBrooks2ndEntry`
   - Candidate/off examples now visible:
     - `CrowdedSqueeze`, `DonchianVolumeBreakout`, `SessionRangeBreakout`
   - Backtest-only examples now visible:
     - `HTFSwingFailure`, `LongShortRatioExtreme`, `FearGreedExtreme`

4. Tests run and result:
   - `python3 -m py_compile /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
     - Result: passed.
   - `perl -0ne 'while (/<script[^>]*>(.*?)<\\/script>/sg) { print "$1\\n" }' /Users/ljm/STOCKBOT_V2/docs/dashboard.html | node --check -`
     - Result: passed.
   - Direct API import smoke with `_fetch_testnet_usdt_balance` stubbed to avoid network dependency:
     - Result: passed.
     - Returned `implemented_count=28`, `active_count=8`, `observed_count=6`, `row_count=28`.
   - Playwright CLI verification:
     - Temporary API server: `PNL_SERVER_PORT=9010 python3 /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
     - Temporary static server: `python3 -m http.server 9011 --bind 127.0.0.1`
     - Opened `http://127.0.0.1:9011/dashboard.html`, set `pnl_api_base=http://127.0.0.1:9010`, reloaded, and captured a snapshot.
     - Result: passed; rendered summary showed `구현 28 · 반영 8 · 성과기록 6` and the table rows included active, candidate/off, inactive, and backtest-only engines.
   - Cleanup:
     - Temporary 9010/9011 servers and Playwright browser were stopped.

5. Checks before next task:
   - If the regular dashboard server on port 9000 is still running from an older process, restart it to load the new backend/frontend files.
   - Treat the table's `반영` as current signal-engine inclusion by preset/env flag, not as a guarantee that every downstream risk gate will allow entry.
   - Review engine promotion only from backtest/shadow/trade-log evidence, not from implementation presence alone.

6. Phase impact:
   - No `PHASE_STATUS.md` status change.
   - This is a read-only observability/dashboard improvement aligned with the Phase 3/4 need to understand active entry-engine behavior while evidence accumulates.

7. Ideas found:
   - Add a future `게이트/차단` column only after deciding the exact producer path for dynamic suppression, alt gate, and risk-gate outcomes. This was not implemented in this session because it would mix signal inventory with downstream eligibility diagnostics.

8. Applied now:
   - Full implemented-engine inventory in the dashboard API.
   - Engine descriptions for all currently found signal engine classes.
   - Current reflected/inactive/candidate/backtest-only status labels.
   - Entry count, close count, win rate, average PnL, and latest activity per engine.
   - Playwright visual verification of the rendered table.

9. Deferred to phase:
   - Gate-level per-engine rejection analytics: Phase 4/6 evidence workflow.
   - Promotion/deprecation decisions based on the new table: Phase 4 candidate lab or Phase 6 policy tuning, depending on evidence volume.

10. Blocked items requiring 대표님 decision:
   - None.

## Addendum - PnL combo chart readability

- Follow-up goal:
  - Reduce visual overlap between the period PnL bars and cumulative PnL line.
- Changed file:
  - `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
- Applied now:
  - Increased the PnL chart height from 260px to 300px.
  - Changed period PnL bars to thin rounded bars with dynamic width by daily/weekly/monthly view.
  - Reduced bar visual weight by removing bar borders and using transparent fills.
  - Kept the cumulative PnL as the primary line, with a stronger yellow line, smaller points for dense data, and a cleaner left axis.
  - Hid the right bar axis so the chart reads as one primary cumulative curve with period bars as supporting context.
- Tests run and result:
  - `perl -0ne 'while (/<script[^>]*>(.*?)<\\/script>/sg) { print "$1\\n" }' /Users/ljm/STOCKBOT_V2/docs/dashboard.html | node --check -`
    - Result: passed.
  - Playwright CLI reload and console check against temporary `9010/9011` servers.
    - Result: passed, 0 console errors/warnings after reload.
  - Playwright element screenshot of `#chart-crypto-pnl`.
    - Result: passed; visual check confirmed the bars are thinner and less dominant while the cumulative line remains readable.

## Addendum - 9000 API stale-process fix

- Follow-up symptom:
  - 대표님 reported that the engine inventory/performance table was still not visible on the current dashboard.
- Verified root cause:
  - Port 9000 was still served by an old `pnl_server.py` process, PID `24470`.
  - `curl http://127.0.0.1:9000/api/crypto` returned no `entry_algorithms` key, so the frontend had no engine inventory data to render.
- Applied now:
  - Stopped the stale PID `24470`.
  - Started the updated API server on port 9000 in detached `screen` session `pnl_dashboard_9000`.
- Verification:
  - `lsof -nP -iTCP:9000 -sTCP:LISTEN` shows updated server PID `68897` listening on `127.0.0.1:9000`.
  - `curl http://127.0.0.1:9000/api/crypto` now returns `entry_algorithms=28`, `implemented=28`, `active=8`, `observed=6`.
  - Playwright check through temporary static server `9011` with API base `http://127.0.0.1:9000` rendered:
    - `구현 28 · 반영 8 · 성과기록 6`
    - table headers `엔진`, `구현`, `반영`, `적용 심볼`, `프리셋/출처`, `진입 n`, `청산 n`, `승률`, `평균 PnL%`, `최근`
    - visible rows including `Scalp3m`, `TrendPullback`, `Scalp1m`, `Breakdown`, `Day15m`, `Day5m`, `AlBrooks2ndEntry`, `WyckoffSpring`, and candidate/off rows.
  - Playwright console after load: 0 errors, 0 warnings.
- Cleanup:
  - Temporary static server `9011` and Playwright browser were stopped.
  - The `pnl_dashboard_9000` screen session remains running intentionally so the normal dashboard can use the updated API.
