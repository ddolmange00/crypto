# Research brief R2 — Strategy / scenario / position-management pipeline upgrade for a crypto perp bot

You are a senior systematic crypto derivatives trader and quant researcher. Use live web search and cite primary sources (papers, exchange docs, reputable practitioner write-ups) with URLs. Be concrete: formulas, parameter ranges, decision tables. Mark unverified claims as "unverified". Do not recommend anything that requires private/paid data or live order placement.

## Context (existing architecture — we extend it, not replace it)
Single decision path: Observe → Evidence/MarketState → Scenario distribution → Strategy router → Setup/Trigger → Target exposure → Campaign (layers: scout / confirmation / conviction, partial reduce, re-add, hedge) → Risk engine (final veto: budget, gross/net, margin, liquidation buffer, kill switch) → Execution (paper-shadow, maker/taker model) → Management → Learning.
- Two independent axes: TrendStrength ∈ [-1,1] and ReversalPressure ∈ [-1,1], with hysteresis (activate/maintain/invalidate thresholds).
- Scenarios held simultaneously as a weight distribution (continuation / countertrend / reversal / range), each with invalidation and TTL.
- Timeframes: 4H regime, 1H structure, 15m setup, 5m trigger, 1m/tick execution. Symbols: BTC, ETH, SOL, XRP, BNB perps. Holding horizon minutes to ~2 days.
- Known internal weaknesses found by audit: capture-ratio measured in inconsistent R units after adds; scenario premises checked at creation not re-verified at trigger; invalidation checks only the last closed bar (a breach then recovery survives); FVG "freshness" is a birth fact reused as a live fact; breakeven ignores paid funding; conviction score mixes direction with evidence sufficiency; management excursion stats come from decision samples not the full price path.

## Questions (answer each with concrete, implementable designs)
1. Estimators for TrendStrength and ReversalPressure across 4H/1H/15m: candidate inputs (EMA stack slope in ATR units, HH/HL structure, ADX, CVD divergence, OI-price divergence, funding extremes, liquidation cascades, failed breakouts), how to normalize and combine (bounded, robust), hysteresis values, and evidence for each input at 15m–4h horizons.
2. Scenario-weight updating: a bounded, explainable update rule (e.g., log-odds with capped evidence, decay, dedup of correlated evidence), transition regimes, and how to avoid churn. How to calibrate weights into probabilities later (reliability diagrams, isotonic/Platt, Brier) with minimum sample sizes.
3. Trigger quality using microstructure at 1m–5m: order-book imbalance, CVD confirmation, absorption, sweep-and-reclaim; give rules with numeric thresholds and cite evidence (Cont-Kukanov-Stoikov, crypto-specific studies).
4. Campaign layering that is not martingale: rules for scout/confirm/conviction allocations, "add only on new evidence", campaign RR on weighted entry, max campaign loss fixed at first entry, re-add after partial reduce, and when hedging beats reducing.
5. Management: structure-based trailing vs ATR trailing, partial TP ladders, time stops, funding-aware holding, give-back caps; evidence on which improves expectancy vs. hurts it for trend vs mean-reversion families.
6. Target-exposure controller: mapping scenario weights + axes + volatility + event risk → target net exposure; deadband/rebalance thresholds; gross/net/margin caps; how to evaluate churn vs tracking error.
7. Evaluation & self-improvement loop: metrics per family/regime/scenario (expectancy, PF, avg R, MAE/MFE, capture ratio on a cash path, target-tracking error), walk-forward + regime-conditioned tests, PBO/DSR to avoid selection bias, drift detection on live paper results, and a safe automated hypothesis→experiment→promotion pipeline (what may auto-change, what needs human approval).
8. Pitfalls specific to Binance perps: funding settlement timing, mark vs last price for stops, liquidation-buffer sizing, maker fill realism, time-of-day/US-session effects, weekend regimes.

## Output format
Markdown, sections 1–8, each with: design, formulas, parameter ranges, evidence (URLs), implementation cost (S/M/L), expected impact (H/M/L), pitfalls. Finish with a prioritized 12-item roadmap ordered by expected impact ÷ cost.
