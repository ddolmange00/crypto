대표님, 아래는 2026-09-13 기준 공식 문서와 원문 논문을 확인해 정리한 R1입니다. 핵심 결론은 다음과 같습니다.

- Liquidation heatmap은 실제 포지션 원장이 아니라 `OI + 가격 + 거래방향 + 레버리지 가정`으로 만든 잠재 분포입니다.
- `ΔOI`만으로 신규 롱·숏을 식별할 수 없습니다. taker flow는 확률적 방향 prior로만 사용해야 합니다.
- 5m–4h에서 가장 근거가 강한 것은 order flow와 LOB 단기 예측입니다. OI·long/short ratio의 독립적인 예측력은 아직 제한적입니다.
- 현재 호스트에서 Binance `aggTrade/kline`이 0 frame이라면 “거래가 없음”이 아니라 “coverage 0”으로 처리해야 합니다.

# 1. Public-data liquidation heatmap

## 1.1 Vendor methodology

CoinGlass와 Hyblock은 공개 문서에서 가격, 시장 데이터, 여러 레버리지 수준을 이용해 예상 청산 가격을 가격 구간에 누적한다고 설명합니다.

- [CoinGlass Model 1 liquidation heatmap API](https://docs.coinglass.com/reference/liquidation-heatmap)
- [CoinGlass heatmap explanation](https://www.coinglass.com/learn/coinglass-intro-en)
- [Hyblock liquidation levels](https://academy.hyblockcapital.com/tools/liquidation-levels-1)
- [Hyblock liquidation levels API](https://docs.hyblockcapital.com/liquidation-levels)

공개 문서에서 확인되는 구조는 다음과 같습니다.

1. 현재 또는 과거 가격을 기준으로 가상의 포지션을 생성합니다.
2. 100x, 50x, 25x 등 레버리지 tier별 청산 가격을 계산합니다.
3. OI 또는 OI 변화량을 포지션 규모 proxy로 사용합니다.
4. 가격 bin에 예상 청산 notional을 누적합니다.
5. 가격이 상승·하락하면서 도달 가능한 청산 집중 구간을 표시합니다.

그러나 다음은 공개 문서에서 확인하지 못했습니다.

- CoinGlass Model 1의 정확한 포지션 분해식
- Hyblock의 실제 leverage weight
- Coinalyze의 내부 liquidation-level 추정식
- 청산된 포지션과 신규 포지션을 vendor가 어떻게 구분하는지

따라서 vendor heatmap은 “예상 cluster”이지 실제 청산 주문 원장이 아닙니다. Hyblock도 예상 level은 포지션이 열리는 위치를 추정할 뿐, 포지션 종료까지 정확히 추적하지 않는다고 설명합니다.

## 1.2 `ΔOI`의 롱·숏 귀속

Binance USD-M에서 사용할 기본 변수는 다음과 같습니다.

```text
M_t       = mark price
OI_t      = open interest in contracts
N_t       = OI_t × M_t              # quote-notional proxy
ΔN_t      = N_t - N_(t-1)
r_t       = ln(M_t / M_(t-1))
```

Binance aggregate trade의 `m` 필드는 “buyer is market maker”입니다. 따라서:

```text
signed_trade_notional_i =
    + price_i × qty_i, if m_i = false  # aggressive buyer
    - price_i × qty_i, if m_i = true   # aggressive seller

CVD_t = Σ signed_trade_notional_i
```

공식 필드 정의는 [Binance Spot WebSocket aggregate trade docs](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams)와 USD-M market-data 문서에서 확인할 수 있습니다.

중요한 제약:

> OI가 1계약 증가하면 롱 1계약과 숏 1계약이 동시에 존재할 수 있습니다. 따라서 `ΔOI > 0`만으로 “롱이 늘었다”고 말할 수 없습니다.

권장 probabilistic attribution:

```text
u_t = (buy_volume_t - sell_volume_t)
      / (buy_volume_t + sell_volume_t + ε)

p_long_t =
    sigmoid(
        α0
      + α1 × z(CVD_t / quote_volume_t)
      + α2 × z(r_t)
      + α3 × z(funding_t)
      + α4 × z(log(top_long_short_ratio_t))
    )
```

초기 해석은 다음과 같습니다.

```text
if ΔN_t > 0:
    new_long_notional  = ΔN_t × p_long_t
    new_short_notional = ΔN_t × (1 - p_long_t)

if ΔN_t < 0:
    treat as position reduction;
    consume existing long/short inventory probabilistically
```

실무적인 sign prior:

| 관측 조합 | 해석 prior |
|---|---|
| 가격 상승 + CVD 상승 + OI 상승 | 신규 롱 우세 가능성 |
| 가격 하락 + CVD 하락 + OI 상승 | 신규 숏 우세 가능성 |
| 가격 상승 + OI 하락 | 숏 청산 또는 숏 감소 가능성 |
| 가격 하락 + OI 하락 | 롱 청산 또는 롱 감소 가능성 |
| funding 양수 | 롱 crowded 가능성, 방향 증거가 아님 |
| funding 음수 | 숏 crowded 가능성, 방향 증거가 아님 |

Funding sign은 낮은 가중치로 두십시오. Funding은 거래 방향이 아니라 포지션 불균형과 비용의 결과이기 때문입니다. 또한 결정 시점 이전에 확정된 funding만 사용해야 합니다.

## 1.3 Leverage priors

공개된 Binance 데이터만으로 실제 trader별 leverage를 알 수 없으므로 아래 수치는 경험적 초기 prior일 뿐이며 검증되지 않았습니다.

초기 engineering prior:

```text
BTC/ETH:
  2–5x     40%
  10–25x   40%
  50–100x  20%

SOL/XRP/BNB:
  2–5x     55%
  10–25x   35%
  50–100x  10%
```

개별 leverage grid:

```text
BTC/ETH: 2, 3, 5, 10, 20, 25, 50, 100
alts:    2, 3, 5, 10, 20, 25, 50
```

이 값은 고정값으로 사용하지 말고 `Dirichlet` 또는 logit weight로 학습해야 합니다.

```text
w_L ≥ 0
Σ_L w_L = 1

expected_liq_cluster =
    Σ_L w_L × inferred_position_size × level_density_L
```

우선 Binance `!forceOrder@arr`로 calibration합니다. 다만 이 stream은 모든 청산 주문을 완전하게 전달하는 tape가 아닙니다. Binance는 symbol별로 1000ms 구간 내 최신 liquidation order 하나만 push한다고 설명합니다. [Binance all-market liquidation stream](https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/All-Market-Liquidation-Order-Streams)

따라서 forceOrder는 다음 용도로만 사용합니다.

- 실제 청산 방향과 가격의 부분 관측
- 예상 cluster의 calibration label
- 예상 notional 대비 실제 관측 notional의 편향 측정

## 1.4 Maintenance-margin liquidation price

Binance는 유지증거금을 bracket 방식으로 계산합니다.

```text
MM(N) = maintenance_margin_rate × N - maintenance_amount
```

공식 설명은 [Binance USDⓈ-M liquidation-price FAQ](https://www.binance.com/en/support/faq/detail/b3c689c1f50a44cabb3a84e663b81d93)에 있습니다.

가상의 isolated position에 대해:

```text
entry_price = E
mark_price  = P
quantity     = q
leverage     = L
initial_margin = q × E / L
```

일반식은 side별로 다음처럼 두고 수치해석으로 푸는 것이 안전합니다.

```text
equity_long(P)  = margin + q × (P - E) - fees - accrued_funding
equity_short(P) = margin + q × (E - P) - fees - accrued_funding

liquidation condition:
equity_side(P_liq) = MM(q × P_liq)
```

`P_liq`가 bracket 경계를 넘으면 maintenance rate가 달라질 수 있으므로, 다음 절차를 권장합니다.

1. 후보 `P_liq`를 계산합니다.
2. 해당 notional이 속한 Binance maintenance bracket을 선택합니다.
3. bracket 식으로 다시 계산합니다.
4. 결과가 다른 bracket에 들어가면 해당 bracket으로 반복합니다.
5. cross-margin은 알 수 없는 wallet balance와 다른 포지션이 필요하므로 `isolated-equivalent hypothetical position`으로 명시합니다.

현재 공개 no-key 환경에서 trader-specific bracket을 실시간 조회하는 공식 경로는 확인하지 못했습니다. 따라서 bracket table은 버전과 수집시각을 포함한 로컬 cache로 관리해야 하며, exact public endpoint availability는 **unverified**입니다.

## 1.5 Price-bin × time-grid data structure

```text
LiquidationCell {
    venue,
    symbol,
    side,                 # long_liq or short_liq
    price_bin_low,
    price_bin_high,
    leverage_bucket,
    expected_notional,
    confidence,
    created_at,
    available_at,
    asof_decision_time,
    source_receipt_ids[],
    decay_half_life,
    consumed_notional,
    status
}
```

가격 bin은 고정 bin과 adaptive bin을 함께 보관하는 편이 좋습니다.

```text
bin_width =
    max(
        1–3 ticks,
        0.10–0.25 × ATR_1h
    )
```

위 비율은 초기 engineering range이며 검증되지 않았습니다. 고정 퍼센트 bin도 병행하십시오.

```text
BTC/ETH: 0.05%–0.20%
alts:    0.10%–0.50%
```

## 1.6 Decay와 consumption

권장 규칙:

```text
H_b,t+Δ =
    H_b,t × exp(-Δ / τ_decay)
```

초기 decay half-life는 다음 범위로 A/B 검증할 수 있습니다. 모두 engineering prior이며 검증되지 않았습니다.

```text
1m/5m clusters: 4h–12h
15m/1h clusters: 12h–48h
4h regime clusters: 2d–7d
```

가격이 cluster를 통과하면:

```text
crossed_fraction =
    overlap(price_bar_range, price_bin) / bin_width

consumed =
    min(
        expected_notional,
        expected_notional × crossed_fraction
        + observed_force_order_notional
    )
```

실제 forceOrder가 cluster에서 관측되면 관측 notional만큼 줄입니다. 단순히 가격이 닿았다고 100% 소진시키면 과대소진됩니다.

## 1.7 Validation metrics

각 decision time에서 생성된 cluster만 평가해야 합니다.

```text
hit = realized liquidation event occurs within:
      |realized_price - predicted_bin| ≤ ε
      and
      event_time ∈ [creation_time, creation_time + horizon]
```

권장 지표:

- Top-k cluster precision
- Top-k cluster recall
- realized liquidation notional 중 예측 cluster가 포착한 비중
- 가격 오차: `|P_realized - P_cluster| / ATR`
- volume-weighted capture ratio
- event-level precision/recall
- predicted intensity와 realized count의 Brier score
- cluster rank와 향후 liquidation notional의 rank correlation
- `forceOrder` sampling bias를 고려한 lower-bound / upper-bound 범위

가장 중요한 비교는 다음입니다.

```text
capture_ratio =
    realized_liq_notional_within_ε
    / total_observed_force_order_notional
```

단, 분모 자체가 Binance의 sampled stream이므로 “실제 전체 청산량”으로 표현하면 안 됩니다.

# 2. Per-timeframe change-rate features

## 2.1 공통 변환

level, velocity, acceleration을 분리하십시오.

```text
level_t      = normalized(x_t)
velocity_t   = (x_t - x_(t-h)) / h
acceleration = velocity_t - velocity_(t-1)
```

권장 결합식:

```text
feature_score =
    β0 × level_z
  + β1 × clip(velocity_z, -3, 3)
  + β2 × clip(acceleration_z, -3, 3)
  + β3 × level_z × velocity_z
```

초기값으로 `β = [0.50, 0.30, 0.15, 0.05]`를 둘 수 있으나 이는 검증되지 않은 시작값입니다. Walk-forward로 추정하고 ridge penalty를 적용하십시오.

| 변수 | 권장 변환 |
|---|---|
| OI | `log(OI_value)`의 변화율, 이후 rolling z-score |
| Funding | funding interval당 rate, prior funding과 current estimate 분리 |
| Long/short ratio | `log(ratio)` |
| Taker ratio | `(buy-sell)/(buy+sell)` 또는 `log(buy/sell)` |
| CVD | `CVD / rolling quote volume`, 이후 slope |
| Depth imbalance | `I_D=(Σw_iB_i-Σw_iA_i)/(Σw_iB_i+Σw_iA_i)` |
| Price | log return, ATR-normalized return |
| ATR | `ATR / close` |
| Realized vol | `sqrt(Σr_i²)` |
| Basis | `(perp_mark-index)/index`, 필요 시 annualize |

Depth imbalance는 가격 거리 가중치를 쓰십시오.

```text
w_i = exp(-distance_i / λ)
```

`λ`은 spread의 2–10배를 초기 범위로 둘 수 있으나, 검증되지 않은 engineering parameter입니다.

## 2.2 Timeframe별 horizon

Binance의 공식 OI-history 및 ratio endpoints는 주로 5m 이상 period를 제공합니다. 1m OI feature는 45초 REST snapshot을 억지로 1m 데이터처럼 만들지 말고 “irregular snapshot”으로 표시해야 합니다.

| Decision TF | velocity horizon | normalization window | 주요 목적 |
|---|---:|---:|---|
| 1m | 3, 5, 15 bars | 60–240분 | execution/microstructure |
| 5m | 1, 3, 6, 12 bars | 4–24시간 | trigger |
| 15m | 1, 2, 4, 8 bars | 1–4일 | setup |
| 1h | 1, 2, 4, 8 bars | 1–4주 | structure |
| 4h | 1, 2, 3, 6 bars | 30–90일 | regime |

위 horizon은 연구 시작점이며 **unverified**입니다. 각 symbol과 volatility regime별로 재추정해야 합니다.

## 2.3 변수별 권장 사용

### OI

```text
oi_velocity = Δlog(OI_value)
oi_accel    = Δoi_velocity
```

사용법:

- 가격과 OI가 함께 상승: 신규 risk 추가 가능성
- 가격 상승, OI 하락: short covering 가능성
- 가격 하락, OI 하락: long liquidation 가능성
- OI 급증 자체는 방향성이 아니라 crowding/energy proxy

OI는 거래량과 일관되지 않게 보고될 수 있다는 연구가 있습니다. [Reconciling Open Interest with Traded Volume in Perpetual Swaps](https://arxiv.org/abs/2310.14973)

### Funding

Funding은 raw rate보다 다음이 적합합니다.

```text
funding_level = rate / rolling_std(rate)
funding_velocity = rate_t - rate_(t-1)
funding_crowding = funding_level × z(OI)
```

양의 funding은 롱 보유자가 숏 보유자에게 지급하는 구조의 crowded-long proxy입니다. 방향 signal로 단독 사용하지 마십시오.

한 Binance 기반 관련 perpetual 연구는 funding이 5m, 15m, 30m 수익률과 연관될 수 있지만 효과가 작고 거래비용 후 수익성이 제한적이라고 보고합니다. 이는 XAUUSDT perpetual 연구이므로 crypto transfer는 **unverified**입니다. [SSRN study](https://papers.ssrn.com/sol3/Delivery.cfm/6872638.pdf?abstractid=6872638&mirid=1)

### Long/short ratios

```text
ls_level = z(log(long_short_ratio))
ls_velocity = Δls_level
```

이 값은 실제 aggregate positioning의 일부 proxy일 뿐입니다. Binance top-trader ratio는 상위 margin-balance 20% 사용자 기반으로 정의되므로 전체 시장 ratio와 혼동하지 마십시오. [Binance futures data docs](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Top-Trader-Long-Short-Ratio)

### Taker ratio와 CVD

```text
taker_imbalance =
    (buy_volume - sell_volume)
    / (buy_volume + sell_volume)

cvd_slope = CVD_t - CVD_(t-h)
```

CVD는 가격과 결합해야 합니다.

```text
price ↑ + CVD ↑ = aggressive demand confirmation
price ↑ + CVD ↓ = absorption/divergence
price ↓ + CVD ↓ = aggressive supply confirmation
price ↓ + CVD ↑ = absorption/divergence
```

Binance aggregate trade는 single taker order 단위로 aggregate될 수 있으므로, raw trade count보다 notional-based CVD를 사용하십시오. [Binance aggregate trade stream](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams)

### Depth imbalance

상위 `k` levels에서:

```text
I_D =
    (Σ_i w_i bid_qty_i - Σ_i w_i ask_qty_i)
    / (Σ_i w_i bid_qty_i + Σ_i w_i ask_qty_i)
```

단기 trigger에는 level보다 다음이 더 유용합니다.

```text
ΔI_D
book_slope
spread_bps
depth_replenishment
cancel_to_add_ratio
```

다만 depth feed가 gap을 가진 상태라면 feature을 null 처리해야 합니다.

### Price, ATR, realized volatility

```text
atr_pct = ATR_n / close
rv_n    = sqrt(Σ_(i=1..n) r_i²)
rv_pct  = percentile_rank(rv_n, lookback)
```

가격 변화율은 raw percent보다 ATR-normalized return을 권장합니다.

```text
normalized_return_h =
    ln(close_t / close_(t-h)) / ATR_pct
```

### Basis

```text
basis = (perp_mark - spot_or_index) / spot_or_index
basis_velocity = basis_t - basis_(t-h)
```

basis와 funding이 동시에 상승하면 leverage demand가 증가했을 가능성이 있습니다. 그러나 spot index 구성과 venue timing 차이를 먼저 검증해야 합니다.

## 2.4 실무형 TF 역할 프레임워크

이는 연구·운영에서 유용한 desk-style decomposition입니다. 논문이 이 정확한 4H/1H/15m/5m/1m rule을 표준으로 확립했다는 뜻은 아닙니다.

| TF | 역할 | 구체 규칙 |
|---|---|---|
| 4h | regime | EMA slope, 4h realized-vol percentile, funding/basis regime으로 `trend/range/stress` 분류 |
| 1h | structure | swing high/low, OI-price divergence, 1h basis persistence로 directional prior 생성 |
| 15m | setup | liquidation cluster, ATR zone, CVD divergence, volume expansion이 함께 나타나는지 확인 |
| 5m | trigger | taker imbalance, CVD slope, depth imbalance, breakout/reclaim을 closed-bar 기준 확인 |
| 1m | execution | spread, book replenishment, slippage, micro-price, short-lived liquidity 확인 |

권장 gating:

```text
4h regime = trend-up
AND 1h structure = bullish
AND 15m setup = valid
AND 5m trigger = confirmed
THEN 1m execution may be evaluated
```

1m이 4h regime과 반대라는 이유만으로 1m 진입을 금지하기보다는, 1m은 진입 timing과 execution quality만 담당하게 하는 편이 구조적으로 깔끔합니다.

## 2.5 문헌상 predictive evidence

상대적으로 근거가 강한 순서는 다음입니다.

1. **Order flow / limit-order-book**
   - Hawkes 및 LOB 연구는 crypto short-horizon return sign 예측 가능성을 보고합니다.
   - [Multivariate Hawkes processes and crypto LOB](https://arxiv.org/abs/2312.16190)
   - [Short-term order-book predictability](https://arxiv.org/abs/2211.13777)
   - [Forecasting Bitcoin movements using LOB data](https://link.springer.com/article/10.1007/s10203-026-00570-z)

2. **Perpetual/futures venue flow**
   - Bitcoin minute-level price discovery 연구는 perpetual/futures venue의 trading flow가 가격발견에 중요한 역할을 한다고 보고합니다.
   - [Price Discovery in Bitcoin: Impact of Unregulated Markets](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3583843)

3. **Funding**
   - 5m–30m 예측 가능성을 보인 연구가 있으나 crypto USD-M 전체에 일반화하기 어렵고 비용 후 효과가 작습니다.
   - [Funding rates and conditional informativeness of order flow](https://papers.ssrn.com/sol3/Delivery.cfm/6872638.pdf?abstractid=6872638&mirid=1)

4. **OI**
   - positioning/liquidation-state feature로 유용할 가능성은 있으나, 보고 지연·거래소별 정의 차이가 큽니다.
   - [OI and traded volume reconciliation study](https://ledger.pitt.edu/ojs/ledger/article/download/325/265)

5. **Long/short ratio, CVD**
   - 이 프로젝트의 정확한 Binance symbols와 5m–4h horizon에 대해 독립적인 primary evidence는 조사 범위에서 확인하지 못했습니다. 따라서 “검증된 alpha”가 아니라 walk-forward test 대상입니다.

# 3. 추가 무료 public data

## 3.1 우선순위 표

| 순위 | 데이터 | Endpoint / auth | Rate limit | Update | PIT caveat | 사용처 | 비용 |
|---:|---|---|---|---|---|---|---|
| 1 | Binance spot trades | `GET /api/v3/aggTrades`, no auth; [official docs](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints) | endpoint weight 1로 문서화된 버전 확인 | REST recent; WS real-time | trade ID dedupe, REST lookback 제한 | spot CVD, spot-perp basis | S |
| 2 | Bybit OI/funding | [`/v5/market/open-interest`](https://bybit-exchange.github.io/docs/v5/market/open-interest), [`/v5/market/history-fund-rate`](https://bybit-exchange.github.io/docs/v5/market/history-fund-rate) | IP global 600 req/5s; endpoint-specific public limit은 문서 범위에서 미확인 | OI 5m 이상; funding symbol-dependent | linear OI unit은 base coin; extreme volatility latency 경고 | cross-venue crowding | M |
| 3 | OKX OI/funding | [`/api/v5/public/open-interest`](https://app.okx.com/docs-v5/en/#rest-api-public-data-get-open-interest), [`/api/v5/public/funding-rate-history`](https://app.okx.com/docs-v5/en/#rest-api-public-data-get-funding-rate-history) | OI 20 req/2s; funding history 10 req/2s | REST/history; WS funding near-real-time | alt funding interval은 8h가 아닐 수 있음 | venue divergence | S/M |
| 4 | Bitget OI/funding/ticker | [`/api/v3/market/tickers`](https://www.bitget.com/docs/catalog/market/market-data), [`/api/v3/market/open-interest`](https://www.bitget.com/zh-CN/api-doc/uta/public/Get-Open-Interest) | 20 req/sec/IP | ticker 300–400ms on change; REST/history varies | UTA v3와 classic v2 route 혼용 금지 | third venue confirmation | S |
| 5 | Binance options | [`/eapi/v1/mark`](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-options/api/rest-api/market-data), `/eapi/v1/openInterest`, `/eapi/v1/depth` | mark weight 5; depth weight 1/5/10/20 by limit | mark/greeks updates; exact cadence unverified | BTC/ETH 중심; option OI는 expiry별 | IV, gamma, GEX, event risk | M |
| 6 | Stablecoin supply | DefiLlama `/stablecoins`, `/stablecoincharts/all`; [API docs](https://github.com/DefiLlama/api-docs/blob/main/llms-pro.txt) | free endpoint exact limit unverified | daily/periodic | historical backfill/revision; current supply를 과거 PIT 값으로 사용 금지 | 4h/1h liquidity regime | S |
| 7 | ETF flows | Farside BTC table [Farside](https://farside.co.uk/btc/); official holdings [iShares](https://www.ishares.com/us/products/overview-v3-ishares-fund-data?portfolioId=333011), [SEC ETP disclosure](https://www.sec.gov/file/34-98607) | public API/rate limit unverified | daily, usually US market schedule | flow publication delay; Farside는 non-primary aggregator | 4h/daily macro regime | S |
| 8 | Fear & Greed | `https://api.alternative.me/fng/?limit=10000&format=json`; [API description](https://alternative.me/crypto/fear-and-greed-index/#api) | exact public rate limit unverified | daily | BTC-centric, publication time lag | slow regime filter | XS |
| 9 | Bitcoin on-chain | mempool `/api/mempool`, `/api/v1/fees/recommended`, `/api/blocks/tip/height`; [REST docs](https://mempool.space/docs/api/rest), [WS docs](https://mempool.space/docs/api/websocket) | 429/ban enforcement; exact numeric limit unverified | live blocks/mempool | BTC only; no direct exchange ownership | stress/liquidity context | S |
| 10 | Exchange netflows | no robust no-key endpoint verified | unverified | unverified | public address labels are incomplete and revised | avoid initially | M/L |

## 3.2 Recommended additions

### A. Binance spot CVD and basis

가장 높은 value/cost 비율입니다.

```text
spot_basis_t =
    (spot_mid_t - perp_mark_t) / perp_mark_t

basis_spread_t =
    spot_basis_t - rolling_median(spot_basis)
```

Perp와 spot의 symbol mapping, timestamp, quote asset을 맞춰야 합니다. Spot trade는 `aggTrade` REST보다 WebSocket을 주 수집기로 사용하고 REST는 gap repair에 사용하십시오.

### B. Cross-exchange OI/funding

각 venue의 raw 값을 먼저 표준화합니다.

```text
OI_notional_usd =
    OI_contracts × contract_multiplier × reference_price

funding_z =
    (funding - rolling_median)
    / rolling_MAD
```

Venue spread:

```text
oi_dispersion = percentile(OI_z across venues)
funding_dispersion = max(funding_z) - min(funding_z)
```

Bybit, OKX, Bitget은 Binance와 계약단위와 funding schedule이 다르므로 raw OI를 직접 합산하면 안 됩니다.

### C. Binance options

추천 feature:

```text
put_call_oi_ratio
ATM_IV
25Δ_skew
gamma_by_strike
distance_to_max_gamma
```

Option mark endpoint는 mark IV와 delta/gamma/vega/theta를 제공합니다. 다만 GEX는 contract multiplier, open interest side convention, expiry별 aggregation을 정확히 확인한 뒤 계산해야 합니다.

### D. Stablecoin supply

Stablecoin data는 1m/5m trigger가 아니라 1h/4h regime용입니다.

```text
stablecoin_growth_7d =
    log(total_supply_t / total_supply_(t-7d))
```

API 응답의 observation time과 실제 수신시간을 분리하여 저장하십시오. DefiLlama는 과거 값을 수정할 수 있으므로 현재 API 응답을 과거 decision에 재사용하면 lookahead가 됩니다.

### E. ETF flow와 Fear & Greed

둘 다 느린 feature입니다.

```text
ETF_flow_5d_z
FNG_percentile
```

4h/1h feature의 약한 prior로 사용하고 5m trigger에 직접 연결하지 않는 것을 권장합니다.

### F. Exchange netflow

무료·무인증·PIT-safe exchange netflow endpoint는 조사 범위에서 확인하지 못했습니다. Blockchain explorer의 “거래소 주소” 분류는 주소 label 품질과 사후 수정 문제가 있어, 초기 구현 대상에서 제외하는 편이 낫습니다.

# 4. Data-integrity practices

## 4.1 Depth delta sequence validation

Binance depth stream은 `U`와 `u` update ID를 제공합니다. [Binance depth stream docs](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/ws-streams/~)

로컬 order book 절차:

1. WebSocket delta를 먼저 buffer합니다.
2. REST depth snapshot을 가져옵니다.
3. snapshot의 `lastUpdateId` 이후 delta부터 적용합니다.
4. 각 이벤트의 update range가 이전 이벤트와 연속인지 확인합니다.
5. gap, duplicate, reverse sequence가 있으면 order book을 invalid 처리합니다.
6. 새 snapshot으로 재동기화합니다.

검증 규칙:

```text
event.U <= lastUpdateId + 1 <= event.u
next_event range must overlap/continue previous range
event.u must be monotonic
```

USD-M futures payload에서 `pu` 필드가 제공되는 stream variant라면 다음도 적용하십시오.

```text
event.pu == previous_event.u
```

조건 위반 시 depth imbalance와 execution feature을 즉시 null 처리해야 합니다. `bookTicker`만 정상이라고 해서 full depth가 정상이라는 뜻은 아닙니다.

## 4.2 Kline revision handling

Kline key:

```text
(source, venue, symbol, interval, open_time)
```

각 bar에 다음 상태를 둡니다.

```text
provisional
closed
revised
invalid
```

규칙:

- close time 이전의 kline은 provisional
- `close_time < decision_time`인 bar만 decision에 사용
- 동일 `open_time`의 재수신 값은 overwrite하지 말고 `revision_no` 증가
- final REST 재조회 값과 최초 closed value가 다르면 revised 기록
- revision 발생 시 해당 bar에서 파생된 feature을 재계산
- 과거 decision log는 변경하지 않음

Binance kline stream은 현재 bar를 반복적으로 push하므로, 마지막 frame을 final truth로 즉시 간주하면 안 됩니다. [Binance kline stream docs](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/ws-streams/~)

## 4.3 Clock skew

Binance server time endpoint:

```text
GET /fapi/v1/time
```

[Binance USD-M market-data docs](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Check-Server-Time)

권장 계산:

```text
t0 = local send
t1 = local receive
server = exchange server time

rtt = t1 - t0
offset ≈ server - (t0 + rtt / 2)
```

각 receipt에 다음을 저장합니다.

```text
exchange_event_time
local_received_at
estimated_clock_offset_ms
network_rtt_ms
available_at
```

결정 cutoff는 exchange-aligned time과 local monotonic clock을 함께 사용하십시오. 임계값은 환경별로 정해야 하며, `250ms` 또는 `1s`는 검증되지 않은 engineering starting point입니다.

## 4.4 Silently stale feed detection

각 source/symbol에 대해 다음을 감시하십시오.

```text
event_age = now - latest_event_time
receive_age = now - latest_received_at
```

stale 조건:

- event timestamp가 일정 시간 갱신되지 않음
- 동일 payload hash가 비정상적으로 반복됨
- sequence가 진행되지 않음
- REST snapshot과 WS 상태가 불일치
- aggregate trade ID가 정지
- websocket 연결은 열려 있지만 heartbeat만 수신
- mark/index/last 중 하나만 계속 고정

현재 호스트에서 `markPrice/kline/aggTrade`가 0 frame이면:

```text
source_state = unreachable_or_unverified
coverage = 0
decision_eligible = false
```

이를 “시장에 거래가 없었다”고 기록하면 안 됩니다.

## 4.5 Per-source coverage accounting

최소한 다음을 매일 계산하십시오.

```text
coverage =
    valid_pit_eligible_observations
    / expected_observations
```

분리해서 저장할 지표:

- expected intervals
- received intervals
- valid intervals
- PIT-eligible intervals
- duplicate count
- sequence-gap count
- revised-bar count
- max event lag
- max receive lag
- reconnect count
- REST repair count
- source unavailable duration

Coverage는 source × symbol × timeframe × date로 집계해야 합니다.

## 4.6 Minimal receipt schema

```text
Receipt {
    receipt_id,
    source,
    venue,
    transport,                 # REST / WS
    endpoint_or_stream,
    symbol,
    raw_event_id,
    sequence_start,
    sequence_end,
    exchange_event_time,
    transaction_time,
    received_at,
    available_at,
    request_started_at,
    request_finished_at,
    websocket_connection_id,
    payload_hash,
    schema_version,
    revision_no,
    status,                     # valid/duplicate/gap/stale/revised/error
    clock_offset_ms,
    network_latency_ms,
    error_code,
    decision_eligible
}
```

파생 observation은 receipt와 분리하십시오.

```text
Observation {
    source_receipt_id,
    source,
    venue,
    symbol,
    feature_group,
    period_start,
    period_end,
    event_time,
    available_at,
    values,
    units,
    sequence_start,
    sequence_end,
    revision_no
}
```

# Ranked top-10 implementation list

1. **Binance spot aggTrade + perp mark basis/CVD**
2. **Receipt schema와 PIT eligibility gate**
3. **Depth snapshot/delta sequence repair**
4. **Cross-exchange OI/funding: Bybit + OKX**
5. **Probabilistic liquidation heatmap v1**
6. **Per-TF level/velocity/acceleration feature layer**
7. **Binance options IV/greeks/OI/GEX**
8. **Coverage dashboard와 stale-feed detector**
9. **DefiLlama stablecoin supply regime feature**
10. **ETF flow/Fear & Greed slow regime features**

초기 구현에서 제외할 항목은 무료 exchange netflow입니다. 조사 범위에서 신뢰 가능한 무인증·PIT-safe primary endpoint를 확인하지 못했으며, 현재 시스템에는 spot-perp basis, cross-exchange positioning, options positioning을 먼저 추가하는 편이 value/cost 비율이 높습니다.