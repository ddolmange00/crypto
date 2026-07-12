# Quant / Backtest Methodology Checklist (CRYPTO_PROJECT)

> Methodology-hygiene companion to `backtester.md`. It does **not** replace the
> project's pass thresholds (PF/WR/MDD/Sharpe) — it guards the *validity* of any
> number before it is trusted.
>
> Sources: standard quant practice cross-checked against the `wshobson/agents`
> `quantitative-trading` skill (`backtesting-frameworks`, `risk-metrics-calculation`)
> — **read as reference, not installed** (2026-06-08 review; see AGENTS.md
> §External Skill / Plugin / MCP Vetting Gate). Integrated with project doctrine.

## 0. Project doctrine first (these override generic quant advice)

- **Backtest validity = swing / higher-TF only.** Low-TF (scalp/1m–5m) backtest
  metrics are invalid here → do not promote from them; testnet/paper observation
  is the validation path. (memory: backtest-vs-testnet separation, IMP-352.)
- **Performance SSOT = net R via the position reconstructor**, not close-row
  hand-join gross R (gross +3.44 flipped to net −0.34 once). Always report
  fee/slippage-aware `net_r`. (memory: cohort stats use reconstructor.)
- **Simulator must stay zero-lookahead** (`engine/infra/backtest/simulator.py`).

## 1. Bias prevention (must verify before trusting a result)

- [ ] **Look-ahead / lookahead bias** — only point-in-time data; no future bar,
      no future indicator value, no future close used in the same-bar decision.
- [ ] **Survivorship bias** — include delisted/expired symbols where relevant;
      don't test only on currently-listed survivors.
- [ ] **Data-snooping / selection bias** — pre-register the hypothesis; don't
      cherry-pick the preset/symbol/period that happened to win.
- [ ] **Repainting indicators** — confirm no indicator (VWAP, ZigZag, pivots,
      Supertrend) silently uses future bars.

## 2. Train / validate / test discipline

- [ ] Three distinct periods: **Training** (build), **Validation** (pick params,
      no peeking at test), **Test** (final, untouched).
- [ ] Always reserve out-of-sample data; never optimize on full history.
- [ ] **Walk-forward analysis** (rolling train→test windows advancing in time)
      preferred over a single static split for any tuned parameter.
- [ ] **Holdout reuse budget (pipeline-level p-hacking)** — the test/holdout set
      is a consumable, not reusable. Track how many times a strategy has been
      adjusted → re-evaluated on the *same* holdout this cycle. Each look burns
      it: after N adjust→re-test loops one variant passes by luck and "test
      passed" becomes false comfort — §1 data-snooping guards a single run, this
      guards the *iteration loop*. Keep a touch-count per holdout segment; when
      the budget is spent, rotate to a fresh untouched segment (or nested
      walk-forward), and treat a pass on an over-touched holdout as `uncertain`,
      not confirmed.

## 3. Cost & execution realism

- [ ] Transaction **fees** modeled with realistic taker/maker rates.
- [ ] **Slippage** and market impact included (esp. thin-liquidity / KST 02–06).
- [ ] **Funding cost** treatment explicit in net-R for perp holds.
- [ ] Fills respect symbol precision / tick / step / minQty / minNotional.

## 4. Overfitting & robustness

- [ ] **Limit parameters** — fewer knobs = less curve-fit. Justify each.
- [ ] **Parameter stability** — result holds across nearby param values and
      across sub-periods (not a single fragile peak).
- [ ] **Monte Carlo / trade-shuffle** to bound outcome uncertainty.
- [ ] **Sample size** — total trades ≥ 30 for any statistical claim; below that,
      report numbers as `BASELINE_ESTABLISHED`, not pass/fail.

## 5. Risk metrics (compute correctly)

- [ ] Use **multiple** metrics — no single measure suffices.
- [ ] Sharpe / Sortino: consistent return frequency + annualization + stated
      risk-free assumption; Sortino uses downside deviation.
- [ ] Max Drawdown (peak-to-trough) + Calmar (return/MDD).
- [ ] VaR / CVaR (expected shortfall) for tail risk.
- [ ] **Do not assume normality** — crypto returns are fat-tailed; lookback long
      enough to span regime changes.

## 6. Before promotion (gate)

- [ ] Independent quant review via **`/deep-review` + `/indie-review`** (look-ahead, formula,
      fee/slippage, over-fit — review_stack.md) — Claude/backtester is breadth, not the verifier.
- [ ] Any threshold/leverage/TP-SL/universe change stays review-only until its
      sample floor + Phase 4/5 gates pass (AGENTS.md Candidate Evaluation).
