# Algorithm Candidate Lab

> Purpose: track default-off entry algorithm candidates while Phase 3 evidence
> accumulates. Candidates here are not runtime policy approvals.

## Rules

- Candidate engines must be default-off unless the active Phase explicitly
  promotes them.
- Candidate engines may be wired for local tests, backtest presets, and shadow
  comparison, but must not bypass `alt_gate`, tier policy, risk gate, duplicate
  guard, kill switch, or Binance testnet boundaries.
- Promotion requires backtest/shadow evidence and Phase board update from a
  saved session result.
- Legacy or speculative ideas stay here or in `REGISTRY.md`; they do not change
  live/testnet execution policy by themselves.
- Offline candidate validation should use `scripts/algorithm_candidate_lab.py`.
  This runner enables default-off candidate engines only in the child backtest
  process, preserves `.env`, and never marks promotion as allowed.
- Candidate review must check the candidate engine's own contribution, not only
  aggregate preset PF. Supporting/meta engines can make a preset look good while
  the candidate contributed no trades.
- `CrowdedSqueeze` candle-only zero-trade results are classified as enriched
  OI/LSR/funding data missing, not as a strategy failure.
- A failed default-parameter result blocks promotion but is not final retirement.
  Before retiring a candle-only candidate, run or queue bounded parameter
  sensitivity using the numeric knobs exposed by the engine code.

## Offline Lab Runner

```bash
python3 scripts/algorithm_candidate_lab.py --list --json
python3 scripts/algorithm_candidate_lab.py --candidate all --symbols BTCUSDT --timeframes 15m --years 1 --dry-run --json
```

Use `--local-cache-only` for evidence runs that must not trigger Binance public
kline downloads or create new OHLCV cache files. The runner checks primary,
higher-timeframe, and BTC `alt_gate` reference caches before starting the child
backtest, and the child process also refuses kline fetches while the guard is
enabled.

Use `--env-override KEY=VALUE` for child-process-only parameter sensitivity.
The runner records these values in the JSON result and rejects runtime toggles,
secret-like keys, and non-candidate prefixes.

```bash
python3 scripts/algorithm_candidate_lab.py \
  --candidate breakout_lab \
  --symbols ETHUSDT \
  --timeframes 15m,4h,1d \
  --years 1 \
  --local-cache-only \
  --env-override CRYPTO_DONCHIAN_VOLUME_LOOKBACK=30 \
  --env-override CRYPTO_DONCHIAN_VOLUME_VOL_MULT=1.8 \
  --json
```

Verdicts are review-only:

| Verdict | Meaning |
|---|---|
| `dry_run` | Command/env matrix was built; no backtest was run. |
| `blocked_enriched_data_missing` | Candidate needs enriched OI/LSR/funding history and candle-only output cannot judge it. |
| `insufficient_data` | Backtest ran but total trades are below the candidate threshold. |
| `reject_or_rework` | Aggregate metrics or core candidate-engine contribution failed under the current parameter set; promotion is blocked, but the candidate may still enter bounded parameter sensitivity before retirement. |
| `review_candidate` | Backtest thresholds passed; manual review and shadow evidence are still required. |
| `raw_research_only` | `--no-alt-gate` was used; result cannot be promotion evidence. |

Current default thresholds are PF >= 1.20, MDD <= 8.0%, Sharpe >= 0.50, plus
candidate-specific total-trade and core-engine-trade floors.

## A/B Shadow Runtime Hook

Alternate candidate presets can be evaluated in the live/testnet scan loop as
ledger-only shadow entries. This path is default-off, never submits orders, and
does not change the active preset.

```bash
CRYPTO_AB_SHADOW_ENABLED=1
CRYPTO_AB_SHADOW_PRESETS=BREAKOUT_LAB,SESSION_RANGE_LAB
CRYPTO_AB_SHADOW_MIN_SCORE=55
CRYPTO_AB_SHADOW_HORIZON_MIN=90
CRYPTO_AB_SHADOW_DEDUP_MIN=30
```

When enabled, `engine/review/shadow_preset_runtime.py` evaluates alternate
presets for the current `MarketSnapshot`, skips the active preset, applies
`alt_gate`, and records only passing would-enter signals to
`data/shadow_trades.jsonl` with `shadow_kind=ab_preset` and
`source=ab_shadow_preset`. Rows include SL/TP, horizon, engine name, and
context metadata such as funding, OI change, long/short ratio, liquidation,
mark price, and regime. Default-off candidate engines used by the shadow path
are forced on inside the shadow-only evaluator so live runtime env flags do not
need to be changed.

`CrowdedSqueeze` remains blocked for historical promotion until enriched
OI/LSR/funding data exists. The A/B hook can start collecting live/testnet
shadow rows for later review, but those rows are not policy approval by
themselves.

## Enriched Historical Validation

Phase 4 now has a separate enriched cache for OI, long/short ratio, and funding
history:

```bash
python3 scripts/collect_enriched_history.py --symbol BTCUSDT --period 15m --days 29 --json
python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols BTCUSDT --timeframes 15m --years 1 --json
```

The simulator reads cached rows from `data/backtest_enriched/` and injects only
the latest point at or before the current candle timestamp. It does not look
ahead, does not fetch enriched data during a normal backtest, and records a
row-level `enriched_validation` summary in the JSON report.

Latest checked outputs:

| Symbol | Cache | Report | Verdict | Promotion |
|---|---|---|---|---|
| BTCUSDT | `data/backtest_enriched/BTCUSDT_15m.jsonl` | `reports/candidate_lab/20260525_134826_crowded_squeeze_BTCUSDT.json` | `insufficient_data` with 0 trades and usable enriched context | Not allowed |
| ETHUSDT | `data/backtest_enriched/ETHUSDT_15m.jsonl` | `reports/candidate_lab/20260525_134951_crowded_squeeze_ETHUSDT.json` | `insufficient_data`; 1 non-core `LongShortRatioExtremeEngine` trade, 0 `CrowdedSqueezeSignalEngine` trades | Not allowed |

## 1h Candidate Matrix - 2026-05-26

Report summary: `reports/candidate_lab/phase4_1h_candidate_matrix_20260525_2358.json`.
All rows are review-only and `promotion_allowed=false`.

| Candidate | Symbol | Verdict | Trades | PF | MDD | Sharpe | Core trades | Report |
|---|---|---|---:|---:|---:|---:|---:|---|
| `breakout_lab` | BTCUSDT | `reject_or_rework` | 138 | 0.988 | 6.142 | -1.682 | 80 | `reports/candidate_lab/20260525_150104_breakout_lab_BTCUSDT_1h_1y.json` |
| `breakout_lab` | ETHUSDT | `review_candidate` | 121 | 1.241 | 6.487 | 1.241 | 80 | `reports/candidate_lab/20260525_150442_breakout_lab_ETHUSDT_1h_1y.json` |
| `breakout_lab` | SOLUSDT | `reject_or_rework` | 128 | 0.958 | 7.134 | 0.030 | 85 | `reports/candidate_lab/20260525_150628_breakout_lab_SOLUSDT_1h_1y.json` |
| `breakout_lab` | XRPUSDT | `review_candidate` | 101 | 1.376 | 7.653 | 2.151 | 59 | `reports/candidate_lab/20260525_150815_breakout_lab_XRPUSDT_1h_1y.json` |
| `session_range_lab` | BTCUSDT | `reject_or_rework` | 137 | 0.999 | 6.246 | -1.565 | 33 | `reports/candidate_lab/20260525_150956_session_range_lab_BTCUSDT_1h_1y.json` |
| `session_range_lab` | ETHUSDT | `review_candidate` | 115 | 1.280 | 5.501 | 1.397 | 33 | `reports/candidate_lab/20260525_151036_session_range_lab_ETHUSDT_1h_1y.json` |
| `session_range_lab` | SOLUSDT | `reject_or_rework` | 127 | 1.023 | 7.239 | 0.521 | 30 | `reports/candidate_lab/20260525_151123_session_range_lab_SOLUSDT_1h_1y.json` |
| `session_range_lab` | XRPUSDT | `review_candidate` | 103 | 1.424 | 7.493 | 2.335 | 24 | `reports/candidate_lab/20260525_151206_session_range_lab_XRPUSDT_1h_1y.json` |

Interpretation: ETHUSDT and XRPUSDT 1h are candidates for deeper review, not
policy approval. Promotion remains blocked until multi-timeframe robustness,
shadow rows, and manual review support the same candidate core-engine behavior.

## Robustness Follow-up - 2026-05-26

Report summaries:

- `reports/candidate_lab/phase4_eth_breakout_robustness_20260526_0016.json`
- `reports/candidate_lab/phase4_eth_session_range_15m_20260526_0020.json`

| Candidate | Symbol | Follow-up | Verdict | Evidence |
|---|---|---|---|---|
| `breakout_lab` | ETHUSDT | `15m,4h,1d` local-cache-only | `reject_or_rework` | Best timeframe was `4h`, but PF 1.162 < 1.20, MDD 12.682 > 8.0, Sharpe 0.102 < 0.50. `15m` had PF 0.947 and MDD 12.006; `1d` had 0 trades. |
| `session_range_lab` | ETHUSDT | `15m` local-cache-only | `reject_or_rework` | PF 0.939 < 1.20, MDD 12.141 > 8.0, Sharpe -1.002 < 0.50, despite 15 core `SessionRangeBreakoutSignalEngine` trades. |
| `breakout_lab` | XRPUSDT | `4h,1d` local-cache-only preflight | `local_cache_unavailable` | Blocked before subprocess because `data/backtest_cache/XRPUSDT_1w.jsonl` is missing. |
| `session_range_lab` | XRPUSDT | `15m` local-cache-only preflight | `local_cache_unavailable` | Blocked before subprocess because `data/backtest_cache/XRPUSDT_15m.jsonl` is missing. |

Interpretation: the ETH 1h `review_candidate` rows failed robustness under the
current default parameters. That blocks promotion, but it is not final candidate
retirement. ETH should move to bounded parameter sensitivity before any
permanent rejection. XRP remains unproven outside the 1h matrix until the
missing local caches are intentionally collected. No candidate is
promotion-ready.

## Parameter Sensitivity Queue - 2026-05-26

These are hypotheses to test, not claimed improvements. All runs must stay
review-only, use child-process env overrides, and keep promotion blocked until
core-engine contribution, robustness, shadow evidence, and manual review agree.

### Donchian Volume Breakout

Current defaults from `engine/signal/donchian_volume_breakout_signal.py`:

| Parameter | Current | What changing it tests |
|---|---:|---|
| `CRYPTO_DONCHIAN_VOLUME_LOOKBACK` | 20 | Shorter channels may catch earlier breakouts; longer channels may reduce false breaks. |
| `CRYPTO_DONCHIAN_VOLUME_VOL_MULT` | 1.4 | Higher values should reduce low-quality breakouts but may cut trade count below evidence floors. |
| `CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT` | 1.2 | Wider stops may reduce noise stop-outs but can increase drawdown per failed trade. |
| `CRYPTO_DONCHIAN_VOLUME_RR_TARGET` | 1.6 | Lower TP1 can improve hit rate; higher TP1 requires stronger continuation. |
| `CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX` / `CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN` | 78 / 22 | Stricter RSI filters may avoid overextended entries but reduce opportunity count. |

Suggested first sweeps:

| Label | Overrides | Expected effect to test | Risk |
|---|---|---|---|
| `donchian_strict_breakout` | `LOOKBACK=30`, `VOL_MULT=1.8`, `RSI_LONG_MAX=72`, `RSI_SHORT_MIN=28` | Fewer, higher-quality breakouts; check whether MDD falls below 8% and PF rises above 1.20. | May drop core-engine trades below 10. |
| `donchian_faster_breakout` | `LOOKBACK=14`, `VOL_MULT=1.6`, `RR_TARGET=1.5` | More responsive channel; check whether 15m PF improves without MDD expansion. | May increase chop/false-break losses. |
| `donchian_wider_stop` | `ATR_SL_MULT=1.5`, `RR_TARGET=1.3` | Fewer noise stop-outs with closer TP1; check win rate and expectancy, not PF alone. | Wider SL can worsen drawdown if false breaks persist. |

### Session Range Breakout

Current defaults from `engine/signal/session_range_breakout_signal.py`:

| Parameter | Current | What changing it tests |
|---|---:|---|
| `CRYPTO_SESSION_RANGE_BREAKOUT_START_UTC` / `END_UTC` | 0 / 6 | Which range-building session fits the symbol. |
| `CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_START_UTC` / `TRADE_END_UTC` | 7 / 16 | Which post-range expansion window has usable continuation. |
| `CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT` | 1.3 | Higher confirmation threshold may reduce failed breaks. |
| `CRYPTO_SESSION_RANGE_BREAKOUT_MIN_ATR` / `MAX_ATR` | 0.35 / 3.0 | Filters ranges that are too narrow or too wide relative to ATR. |
| `CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS` | 1.0 | Larger breakout buffer may reduce wick-only false breaks. |
| `CRYPTO_SESSION_RANGE_BREAKOUT_ATR_SL_MULT` / `RR_TARGET` | 1.1 / 1.5 | Tests stop survivability versus reward distance. |

Suggested first sweeps:

| Label | Overrides | Expected effect to test | Risk |
|---|---|---|---|
| `session_strict_breakout` | `VOL_MULT=1.6`, `BREAK_BPS=2.5`, `MAX_ATR=2.0`, `RSI_LONG_MAX=72`, `RSI_SHORT_MIN=28` | Reduce false breakouts that caused PF < 1 and MDD > 12%. | Trade count may become too low. |
| `session_us_window` | `START_UTC=12`, `END_UTC=16`, `TRADE_START_UTC=16`, `TRADE_END_UTC=23` | Test whether ETH responds better to US-session range expansion than the default 00-06 UTC range. | Window may overlap lower-liquidity or news-heavy periods; review session split. |
| `session_wider_stop_closer_tp` | `ATR_SL_MULT=1.4`, `RR_TARGET=1.2`, `BREAK_BPS=2.0` | Test whether current stop is too tight for ETH 15m while keeping TP1 reachable. | Lower RR can hide poor entry quality; require expectancy/R review. |

## Parameter Sensitivity Results - 2026-05-26

Combined report: `reports/candidate_lab/phase4_eth_parameter_sensitivity_20260526_0200.json`.

Important evaluator correction: an initial parallel sweep exposed that
parameter variants needed unique raw report filenames. That was fixed by adding
the parameter variant to the raw report path. The verdict logic was also
tightened so a multi-timeframe run cannot pass by combining one timeframe's
PF/MDD/Sharpe with another timeframe's core-engine trade count. Verdict
thresholds now use the best timeframe's own trade count and core contribution.

All rows below are review-only and `promotion_allowed=false`.

| Label | Verdict | Best TF | Verdict trades | Verdict core trades | PF | MDD | Sharpe | Interpretation |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `donchian_strict_breakout` | `insufficient_data` | `4h` | 15 | 6 | 1.622 | 4.505 | 2.524 | 4h quality improved, but sample/core count is too small; 15m still does not pass. Keep as a deeper-review idea, not promotion evidence. |
| `donchian_strict_4h_4y_depth_check` | `reject_or_rework` | `4h` | 64 | 33 | 1.146 | 12.481 | 1.815 | Longer 4h sample resolves the sample issue but fails PF and MDD thresholds. The 1-year 4h edge did not hold over 4 years. |
| `donchian_faster_breakout` | `reject_or_rework` | `15m` | 352 | 245 | 0.989 | 11.184 | -0.587 | Faster channel increased opportunity count but did not improve quality. |
| `donchian_wider_stop` | `insufficient_data` | `4h` | 26 | 20 | 1.316 | 8.710 | 0.907 | 4h is closer, but trades are below 30 and MDD still exceeds 8.0. |
| `session_strict_breakout` | `reject_or_rework` | `15m` | 317 | 0 | 0.839 | 17.758 | -1.257 | Strict filters eliminated core `SessionRangeBreakout` contribution. |
| `session_us_window` | `reject_or_rework` | `15m` | 319 | 6 | 0.865 | 17.132 | -1.151 | US window did not rescue PF/MDD and core contribution stayed below floor. |
| `session_wider_stop_closer_tp` | `reject_or_rework` | `15m` | 332 | 26 | 0.946 | 12.014 | -0.933 | More core trades, but still negative quality and drawdown remains too high. |

Disposition:

- `DonchianVolumeBreakout`: do not promote. The strict 4h idea looked promising
  on 1 year but failed over a 4-year 4h depth check, so the next step is not
  minor threshold promotion. It needs rework around drawdown/false-break
  control or a different symbol/timeframe hypothesis.
- `SessionRangeBreakout`: do not promote. Current three parameter routes failed
  enough that the next useful work is either a new session definition idea or
  shadow-only evidence, not minor RR/SL tweaking.

## Candidates

| Candidate | File | Default | Evidence Route | Status | Notes |
|---|---|---:|---|---|---|
| Keltner + RSI | `engine/signal/keltner_rsi_signal.py` | OFF | Phase 4 backtest/shadow | Implemented | Optional runtime registration exists. |
| ALMA + Stochastic | `engine/signal/multi_tf/scalp_1m_alma_signal.py` | OFF | Phase 4 backtest/shadow | Implemented | Optional runtime and WS kline registration exists. |
| Liquidity Gap | `engine/signal/liquidity_gap_signal.py` | OFF | Phase 4 WS/backtest/shadow | Implemented | Needs fresh orderbook/fast path evidence before promotion. |
| Crowded Squeeze | `engine/signal/crowded_squeeze_signal.py` | OFF | `SQUEEZE_LAB` preset + shadow | Candidate | Requires funding, long/short ratio, OI expansion, volume, and price confirmation. Enriched BTC/ETH 15m validation is wired and currently returns insufficient data/no promotion. |
| Donchian Volume Breakout | `engine/signal/donchian_volume_breakout_signal.py` | OFF | `BREAKOUT_LAB` preset + backtest/shadow | Candidate | Candle-only channel breakout candidate with 1h trend, volume confirmation, RSI overextension guard, and ATR SL/TP. Added because the current simulator can validate it before WS/OI replay is ready. |
| Session Range Breakout | `engine/signal/session_range_breakout_signal.py` | OFF | `SESSION_RANGE_LAB` preset + backtest/shadow | Candidate | Candle-only UTC session range breakout candidate. Defaults to 00:00-06:00 UTC range and 07:00-16:00 UTC trade window with volume, range/ATR, RSI, and 1h trend filters. |

## Candidate Lab Specs

| Lab candidate | Preset | Child env overrides | Core engine floor | Data caveat |
|---|---|---|---:|---|
| `crowded_squeeze` | `SQUEEZE_LAB` | `CRYPTO_CROWDED_SQUEEZE_ENABLED=1` | 5 | Requires enriched OI/LSR/funding history. |
| `breakout_lab` | `BREAKOUT_LAB` | `CRYPTO_DONCHIAN_VOLUME_ENABLED=1`, `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED=1` | 10 | Candle-only validation allowed. |
| `session_range_lab` | `SESSION_RANGE_LAB` | `CRYPTO_DONCHIAN_VOLUME_ENABLED=1`, `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED=1` | 10 | Candle-only validation allowed, but session split review required. |

## Local Cache Matrix - 2026-05-26

Current local OHLCV cache supports these no-fetch Phase 4 evidence runs:

| Candidate | Symbols | Timeframes | Command shape | Notes |
|---|---|---|---|---|
| `crowded_squeeze` | `BTCUSDT,ETHUSDT` | `15m` | `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols BTCUSDT,ETHUSDT --timeframes 15m --years 1 --local-cache-only --json` | Enriched cache exists only for BTC/ETH 15m; current result is no-promotion. |
| `breakout_lab` | `BTCUSDT,ETHUSDT` | `15m,1h,4h,1d` | `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols BTCUSDT,ETHUSDT --timeframes 15m,1h,4h,1d --years 1 --local-cache-only --json` | Candle-only candidate; check core-engine trades, not aggregate PF alone. |
| `breakout_lab` | `SOLUSDT,XRPUSDT` | `1h` | `python3 scripts/algorithm_candidate_lab.py --candidate breakout_lab --symbols SOLUSDT,XRPUSDT --timeframes 1h --years 1 --local-cache-only --json` | `15m` is absent, and `4h/1d` currently need missing SOL/XRP `1w` higher-TF cache. |
| `session_range_lab` | `BTCUSDT,ETHUSDT` | `15m,1h` | `python3 scripts/algorithm_candidate_lab.py --candidate session_range_lab --symbols BTCUSDT,ETHUSDT --timeframes 15m,1h --years 1 --local-cache-only --json` | Higher TFs are poor evidence for the default 00:00-06:00 UTC range window. |

No-go without explicit cache collection: SOL/XRP `15m`, SOL/XRP `4h/1d`
local-cache-only runs, ETH `5m/30m`, and BNB candidate matrices, because
current local caches do not cover those inputs. For SOL/XRP `4h/1d`, the
blocking file is the symbol's `1w` higher-timeframe cache.

## External Research Intake - 2026-05-25

Sources used for idea extraction only; execution behavior stays governed by local
`binance_virtual`, risk gate, and test rules.

| Source | Local Routing |
|---|---|
| Binance USD-M Futures partial depth streams document 5/10/20-level depth updates at 250ms/500ms/100ms: <https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Partial-Book-Depth-Streams> | Keep liquidity-gap and OFI candidates behind WS/fast-path validation. |
| Binance Open Interest Statistics and Long/Short Ratio endpoints expose OI and positioning history but only recent windows: <https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics>, <https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Long-Short-Ratio> | Crowded-squeeze validation needs enriched historical capture or shadow logs. |
| Multi-level order-flow imbalance paper: <https://arxiv.org/abs/1907.06230> | Add WS/replay-backed multi-level OFI candidate after simulator data fidelity improves. |
| High-frequency OFI modeling paper: <https://arxiv.org/abs/1410.1900> | Treat order queue build/depletion as a microstructure candidate, not a candle-only entry. |
| Crypto technical-trading studies: <https://www.sciencedirect.com/science/article/pii/S1544612319308852>, <https://link.springer.com/article/10.1007/s10479-019-03357-1> | Prioritize testable moving-average/channel-breakout families with multiple-hypothesis/backtest caution. |
| Freqtrade project docs/repo emphasize strategy customization, dry/backtest workflows, and OHLCV indicator-driven strategies: <https://github.com/freqtrade/freqtrade>, <https://github.com/freqtrade/freqtrade/blob/develop/docs/strategy-customization.md> | Use only as strategy-lab inspiration, not as execution authority. |
| Intraday crypto predictability and high-frequency crypto pattern papers: <https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4080253>, <https://arxiv.org/abs/2009.04200> | Add session-aware candidates only as default-off backtest/shadow items until local evidence exists. |
| Session/opening-range breakout references: <https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5805443>, <https://github.com/SC4RECOIN/simple-crypto-breakout-strategy> | Implemented a local UTC session-range breakout candidate without copying external execution code. |

## Next Candidate Ideas

| Idea | Route | Reason |
|---|---|---|
| Depth-walk slippage rejection signal | Phase 5/4 | Uses existing orderbook depth to skip bad entries or size down before execution. |
| Cross-symbol lead/lag confirmation | Phase 4 | BTC/ETH lead move can confirm or reject alt entries without changing order flow. |
| Multi-level OFI / microprice candidate | Phase 4/7 | Needs WS depth replay and stale-data guards before it can be honestly tested. |
| Session-specific walk-forward acceptance thresholds | Phase 4 | `SESSION_RANGE_LAB` needs per-symbol/session PF, MDD, trade-count, and regime split checks before promotion. |
