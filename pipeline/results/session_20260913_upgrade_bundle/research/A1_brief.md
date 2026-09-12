# Adversarial plan review (REFUTE) — CRYPTO_PROJECT upgrade campaign, 2026-09-13

You are gpt-6-astra acting as an independent, adversarial reviewer (model-independent from the Claude lead). Sandbox is read-only on the repo at the working directory. Your job is to REFUTE the plan below: find flaws, missing pieces, wrong ordering, hidden lookahead/PIT risks, double-counting, and anything that would make the resulting trading system worse or its measurements dishonest. Read the referenced files yourself (they are in the repo) before judging. Do not praise. Do not restate the plan.

## Inputs (read these files)
- `pipeline/results/session_20260913_0400_upgrade_takeover.md` — goal contract, 착수 게이트, current state.
- `pipeline/results/session_20260913_upgrade_bundle/research/R1_data_features_gpt_luna.md` — data expansion / change-rate features / liquidation heatmap research.
- `pipeline/results/session_20260913_upgrade_bundle/research/R2_pipeline_strategy_gpt_luna.md` — pipeline/strategy/management roadmap (12 items).
- `pipeline/results/session_20260913_upgrade_bundle/maps/desk_chart_map.md` — Desk chart wiring map.
- `pipeline/results/session_20260911_algorithm_research.md` §4 (internal audit findings the roadmap builds on).
- `01_flow_V3/PLAN.md` section `desk-exposure-goal` (DX00~DX09) and `01_flow_V3/01_observe/plan.md` DX01/DX02 sections.
- Code you consider necessary under `00_auto_trade/src/auto_trade/` (observe/, scenario/, risk/, manage/, learn/, infra/).

## The plan under review (lead's intended slice order after the regression is green and the bot restarted)
S1 Data integrity & expansion: receipt/PIT gate audit of current collectors; per-TF level/velocity/acceleration feature block (OI, funding, LSR, taker ratio, CVD, depth imbalance, price returns, ATR/RV, basis) persisted with schema version and exposed to Desk; Binance spot aggTrade CVD + spot–perp basis; estimated liquidation heatmap v1 from public data (ΔOI probabilistic long/short attribution with taker-flow prior, leverage-tier priors per symbol class, Binance maintenance-margin brackets, decay/consumption when price crosses, calibration against `!forceOrder@arr`), labelled ESTIMATE and never treated as realized liquidations; candle windows widened (engine fetch map and Desk chart).
S2 Desk chart: direction-aware trade markers, regression-slope line + swing-pivot trendlines, more candles (in progress).
S3 Pipeline fixes from R2 roadmap 1→5: campaign cash-path capture ratio, trigger-time premise revalidation (source_state_digest + premise_revision), FVG birth-fact vs live-fact separation, funding-aware breakeven, full mark-path MFE/MAE.
S4 Scenario/exposure: bounded log-odds scenario weights with correlated-evidence dedup and hysteresis; target-exposure controller with deadband feeding the existing risk engine as a cap (not a new order path).
S5 Shadow-trade analytics + self-improvement page: per family/regime/scenario/layer expectancy, PF, avg R, MAE/MFE quantiles, capture ratio on cash path, fee/funding/slippage decomposition, drift detection, hypothesis→experiment registry→promotion receipts, "next actions" board.
S6 Desk UI pass (impeccable): 5 pages restructured around judgment → evidence → sources.
Constraints: paper-shadow only; no order/signing code; kill switch/risk gate/duplicate guard untouched; PIT (available_at ≤ decision time) everywhere; no paid APIs.

## Deliver
1. Findings ranked by severity S0 (would corrupt learning/measurement or bypass safety) → S1 → S2, each: claim, evidence (file:line or document section), why it matters, concrete fix. Mark each `accepted-by-you / uncertain` with a one-line reason.
2. Specific challenges to: (a) the ΔOI long/short attribution + leverage prior heatmap (identifiability, calibration leakage, how forceOrder sampling bias breaks the calibration), (b) velocity/acceleration features on irregular 45 s REST snapshots (aliasing, stale-repeat, z-score windows), (c) log-odds scenario updating with dedup (double counting between CVD/taker/OBI; hysteresis interaction with TTL), (d) target-exposure controller vs the existing joint allocation/heat caps (double sizing), (e) capture ratio on a cash path with adds/partials (denominator choice), (f) self-improvement automation (what must never auto-change).
3. Missing items the plan should include, and items that should be cut or postponed, with reasons.
4. A 10-line "minimum verification set" — the tests/experiments that would most cheaply expose the plan's biggest risks.
Write in Korean. Be concrete and terse.
