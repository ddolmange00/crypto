대표님, 아래 설계는 현재의 단일 경로를 유지하면서 `ScenarioHypothesis`, `TradeCampaign`, `ExposureTarget` 계약을 강화하는 방향입니다. 현재 저장소에도 관련 확장 지점이 이미 있습니다: [scenario plan](C:/Users/ddolm/orca/crypto/01_flow_V3/04_scenario/plan.md), [risk/exposure plan](C:/Users/ddolm/orca/crypto/01_flow_V3/06_risk/plan.md), [management research](C:/Users/ddolm/orca/crypto/01_flow_V3/08_manage/research.md).

수치 임계값은 일부 논문이 직접 검증한 값이 아니라 paper-shadow용 초기값입니다. 이런 값은 `unverified`로 표시합니다.

공통 표기:

\[
rz(x)=clip\left(\frac{x-\operatorname{median}(x)}{1.4826\cdot MAD(x)+\epsilon},-4,4\right)
\]

\[
u(x)=\tanh(rz(x)/1.5)\in[-1,1]
\]

---

## 1. TrendStrength / ReversalPressure

### Design

두 축은 방향과 충분성을 섞지 않고 독립 계산합니다.

- `TrendStrength`: 가격 구조가 한 방향으로 지속될 가능성
- `ReversalPressure`: 현재 방향이 과밀·소진·실패하여 반대 방향으로 이동할 압력

각 timeframe에서 계산한 뒤 HTF를 우선합니다.

\[
T_{tf}=\tanh\left(\sum_j w^T_{j,tf} e^T_j\right)
\]

\[
R_{tf}=\tanh\left(\sum_j w^R_{j,tf} e^R_j\right)
\]

최종값은 최근 timeframe에만 반응하지 않도록:

\[
T=0.50T_{4H}+0.30T_{1H}+0.20T_{15m}
\]

\[
R=0.40R_{4H}+0.35R_{1H}+0.25R_{15m}
\]

### Candidate features

| Feature | 계산 | 주 사용 축 | 15m–4h 해석 |
|---|---|---|---|
| EMA stack | \((EMA_{20}-EMA_{50})/ATR\), EMA50 slope/ATR | Trend | 가장 안정적인 구조 방향. 단독 진입 신호로 사용하지 않음 |
| HH/HL, LH/LL | 최근 2개 확정 swing의 구조 일치도 | Trend | 1H·4H에서 우선. 아직 확정되지 않은 swing은 사용 금지 |
| ADX/DMI | \((+DI--DI)/(+DI+-DI)\times clip((ADX-15)/25,0,1)\) | Trend | ADX 자체는 방향이 아니며 DMI 방향과 곱함 |
| CVD / OFI | signed taker volume 또는 top-of-book OFI의 robust z-score | Trend·Reversal | 15m에서 유용성이 높고 4H에서는 보조증거 |
| OI-price divergence | 가격 수익률과 OI 변화의 부호·크기 조합 | 양쪽 | 가격↑+OI↑는 continuation 후보, 가격↑+OI↓는 short-covering/exhaustion 후보 |
| Funding extreme | funding의 rolling percentile/z-score | Reversal | crowding 보조자료. 지속 추세에서는 반대 신호가 오래 유지될 수 있음 |
| Liquidation cascade | 청산 notional / 최근 30m median, 이후 price recovery 여부 | Reversal | cascade 자체는 continuation, absorption/reclaim 후에는 reversal |
| Failed breakout | range 밖 sweep 후 종가가 range 안으로 복귀 | Reversal | 유효한 failed breakout은 가격·flow·reclaim을 함께 요구 |

초기 weight 예시:

- `TrendStrength`: EMA stack 0.25, EMA slope 0.20, HH/HL 0.25, ADX/DMI 0.15, OI-price 0.10, CVD 0.05
- `ReversalPressure`: stretch 0.10, failed breakout 0.25, CVD divergence 0.20, OI divergence 0.15, funding 0.15, liquidation exhaustion 0.15

15m에서는 CVD/failed-breakout weight를 각각 0.20–0.35까지 높이고, 4H에서는 CVD weight를 0.03–0.08로 낮추는 것이 합리적인 초기 범위입니다. 이 범위는 `unverified`입니다.

### Hysteresis

| TF | Activate | Maintain | Invalidate | 확인 조건 |
|---|---:|---:|---:|---|
| 4H | 0.65 | 0.40 | 0.20 | 2개 확정봉 중 2개 |
| 1H | 0.60 | 0.35 | 0.18 | 3개 중 2개 |
| 15m | 0.55 | 0.30 | 0.15 | 3개 중 2개 |

부호가 반대가 되면 즉시 반전하지 말고 `transition` 상태를 거칩니다. `sign flip + |axis|>0.35`가 2개 decision cycle 지속될 때만 기존 축을 무효화합니다.

### Evidence

시간계열 momentum은 여러 선물시장 중간 이상 horizon에서 추세 지속성을 보인다는 근거가 있습니다. 단, crypto 15m 신호에 그대로 전이되는 것은 아닙니다. [Moskowitz, Ooi & Pedersen, Time Series Momentum](https://fairmodel.econ.yale.edu/ec439/mosk.pdf)

단기 order-flow imbalance와 가격 변화의 관계는 [Cont, Kukanov & Stoikov](https://arxiv.org/abs/1011.6402)가 제시했습니다. Crypto order-flow의 예측력은 [Anastasopoulos et al.](https://doi.org/10.1016/j.finmar.2026.101047)에서 보고됐지만, 해당 결과를 개별 Binance 15m trigger에 직접 적용하는 것은 `unverified`입니다.

OI는 거래소별 집계·청산 지연 문제가 있을 수 있습니다. [Reconciling Open Interest with Traded Volume in Perpetual Swaps](https://arxiv.org/abs/2310.14973)

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - ADX를 방향 신호로 오용
  - funding extreme을 항상 반전 신호로 해석
  - 아직 확정되지 않은 swing 사용
  - CVD와 OI를 같은 원천의 독립 증거로 중복계산

---

## 2. Scenario-weight updating

### Design

각 scenario를 단순 점수 합이 아니라 bounded log-score로 업데이트합니다.

\[
\ell_{i,t+1}
=
\rho_i\ell_{i,t}
+
clip\left(
\sum_c \alpha_c q_c n_c e_{i,c},
-0.75,\;0.75
\right)
+
\kappa\log\frac{p^{transition}_{i,t}}{\pi_i}
\]

\[
p_{i,t}
=
\frac{\exp(\ell_{i,t}/\tau)+\epsilon}
{\sum_k(\exp(\ell_{k,t}/\tau)+\epsilon)}
\]

권장 초기값:

- evidence cap: update당 ±0.75
- evidence cluster당 최대 기여: ±0.25
- softmax temperature \(\tau\): 1.25–2.0
- probability floor \(\epsilon\): 0.02–0.05
- decay half-life:
  - 15m: 2–4 decision cycles
  - 1H: 4–8 cycles
  - 4H: 2–4 bars

### Evidence deduplication

동일 window·동일 방향·동일 데이터 원천에서 나온 증거는 하나의 cluster로 묶습니다.

예:

- `CVD`, taker buy/sell volume, aggTrade delta → `aggressive-flow`
- funding, long/short ratio, OI crowding → `positioning`
- wick sweep, failed close, reclaim → `breakout-failure`
- liquidation notional, OI collapse → `forced-flow`

상관계수 \(|\rho|>0.75\) 또는 동일 source/time bucket이면 같은 cluster로 합칩니다. 한 cluster는 한 번만 scenario weight에 반영합니다.

### Transition regimes

하드 switch 대신 다음 상태를 둡니다.

| 상태 | 전이 조건 |
|---|---|
| RANGE | \(|T|<0.30\), \(|R|<0.35\) |
| TREND_UP/DOWN | \(|T|>0.60\), structure와 EMA 방향 일치 |
| TRANSITION | 기존 T가 maintain 아래로 내려가거나 R이 activate 근처 |
| REVERSAL | \(|R|>0.55\) + failed breakout 또는 exhaustion confirmation |

Churn 방지:

- 최소 dwell time: 2 decision cycles
- top scenario 교체 조건: 새 top weight가 기존보다 0.15–0.20 이상 높음
- top scenario가 바뀌어도 1 cycle 동안 `candidate`, 2번째 확인 후 `active`
- TTL 만료는 즉시 expired 처리하되, 같은 hypothesis ID를 재사용하지 않음
- trigger 시점에는 반드시 `premise_revision`을 재평가

현재 audit에서 지적된 “scenario creation 시점만 premise 확인” 문제는 `source_state_digest + premise_revision + trigger_time revalidation`으로 해결해야 합니다.

### Calibration

초기에는 weight를 probability라고 부르지 않습니다. 결과 label이 충분히 축적된 뒤:

1. 각 scenario에 대해 one-vs-rest Platt scaling
2. sample이 충분하면 isotonic regression
3. calibrated values를 simplex로 재정규화
4. reliability diagram과 multi-class Brier를 함께 측정

\[
Brier=\frac1N\sum_{t}\sum_{i=1}^{K}(p_{i,t}-y_{i,t})^2
\]

초기 운영 기준:

- 250 events/class: Platt 최소 실험선
- 500 events/class: isotonic 실험선
- 1,000 events/class: regime-conditioned calibration 시작선

위 sample-size 기준은 구현용 보수적 prior이며 `unverified`입니다.

### Evidence

[Platt scaling / isotonic regression 비교](https://icml.cc/Conferences/2005/proceedings/papers/079_GoodProbabilities_NiculescuMizilCaruana.pdf), [Brier score 원 논문](https://journals.ametsoc.org/view/journals/mwre/78/1/1520-0493_1950_078_0001_vofeit_2_0.xml)

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - correlated evidence를 독립 likelihood로 합산
  - weight를 calibrated probability로 오해
  - 작은 표본에서 isotonic 과적합
  - weight churn을 전략 전환으로 직접 연결

---

## 3. 1m–5m Trigger quality

### Design

OBI는 단순 수량합이 아니라 거리 가중 order-book imbalance로 계산합니다.

\[
OBI_K=
\frac{\sum_{l=1}^{K}w_l(B_l-A_l)}
{\sum_{l=1}^{K}w_l(B_l+A_l)+\epsilon}
\]

\[
w_l=e^{-\lambda \cdot distance_l}
\]

권장:

- K: 5, 10, 20 levels
- raw OBI trigger: \(|OBI|>0.25\)
- strong OBI: \(|OBI|>0.45\)
- normalized trigger: rolling 30–60m z-score \(|z|>0.75\)
- persistence: 500ms–2s window에서 3회 중 2회 이상

수치는 `unverified`; symbol별 depth와 tick size에 맞춰 calibration해야 합니다.

### Trigger table

| Trigger | Long confirmation | Short confirmation |
|---|---|---|
| OBI | OBI z > 0.75, raw > 0.25 | OBI z < -0.75, raw < -0.25 |
| CVD | 1m signed CVD z > 0.75, 30s bucket 2개 | 반대 |
| Absorption | aggressive sell volume ≥ 3× 20-window median, price excursion < 0.15 ATR(1m), 이후 bid reclaim | 반대 |
| Sweep-reclaim | 5m swing low를 0.10–0.30 ATR(1m) 하회 후 2개 1m bar 안에 range 회복 | 반대 |
| Failed breakout | range 밖 체결 후 close가 range 안 | 반대 |

실제 trigger는 4개 중 2개 이상이 필요합니다. 단 OBI만으로 진입하지 않습니다.

`absorption`은 “큰 aggressive flow가 발생했는데 가격이 거의 움직이지 않고, 반대 side가 level을 reclaim”해야 합니다. 단순히 큰 volume만으로 absorption이라고 부르지 않습니다.

`stale depth`:

- 1m trigger: 2초 초과면 무효
- 5m trigger: 5초 초과면 보류
- book sequence gap: 재동기화 전 보류

### Evidence

OFI의 top-of-book 가격영향은 [Cont, Kukanov & Stoikov](https://arxiv.org/abs/1011.6402)에서 제시됐습니다.

Binance는 public order book, aggregate trade, taker buy/sell volume을 제공합니다. [Binance USDⓈ-M market-data API](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)

Crypto LOB feature의 cross-asset portability를 분석한 최신 연구는 [Explainable Patterns in Cryptocurrency Microstructure](https://arxiv.org/abs/2602.00776)입니다. 다만 위의 구체적 threshold는 논문에서 보장된 값이 아니라 `unverified`입니다.

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - spoofed wall을 실제 유동성으로 간주
  - order-book snapshot을 diff-depth sequence 없이 연결
  - CVD와 OBI가 모두 같은 aggressive order를 반영하는데 이중계산
  - historical L2가 없는데 과거 trigger 성능을 주장

---

## 4. Non-martingale campaign layering

### Design

최초 campaign risk budget을 먼저 고정합니다.

\[
B_{campaign}=Equity\times r_0
\]

초기 allocation:

| Layer | 초기 위험 예산 | 역할 |
|---|---:|---|
| Scout | 20–25% | 구조와 trigger의 최소 노출 |
| Confirmation | 30–35% | 새 evidence cluster와 trigger 재확인 |
| Conviction | 40–50% | scenario weight와 flow가 모두 개선될 때 |

각 layer는 가격이 불리해졌다는 이유로 추가하지 않습니다.

ADD 조건:

1. 새로운 `evidence_cluster_id`
2. scenario posterior 증가 \(\Delta p\ge 0.10\) 또는 새 structure revision
3. 기존 stop을 넓히지 않음
4. 전체 campaign loss가 최초 budget 이하
5. 동일 evidence digest 재사용 금지

Campaign weighted entry:

\[
E_w=\frac{\sum_i q_iE_i}{\sum_i q_i}
\]

최종 stop \(S\) 기준 위험:

\[
Risk_{campaign}
=
\sum_i q_i|E_i-S|
+
Fees
+
Funding
+
Slippage
\le B_{campaign}
\]

단순 blended-entry 기준만 사용하면 adds 이후 실제 위험이 과소계상될 수 있습니다.

### Re-add

Partial reduce 후 re-add는 다음 조건에서만 허용합니다.

- partial 이후 새로운 structure 또는 flow evidence
- residual position의 stop risk + re-add risk \(\le B_{campaign}\)
- re-add quantity는 최초 campaign target의 25–40% 이내
- 단순히 “이익을 일부 실현했으므로 다시 채움”은 금지

### Hedging vs reducing

동일 symbol의 long/short hedge는 사실상 reduce보다 수수료·funding·gross margin이 증가하므로 기본 금지입니다.

Cross-asset hedge는 다음을 모두 만족할 때만 검토합니다.

\[
\Delta Var_{hedge}\ge 25\%
\]

\[
IncrementalCost_{hedge}
<
0.20\times B_{campaign}
\]

- rolling beta 안정성: 20–60일
- residual correlation: \(|\rho|>0.80\)
- hedge 후 liquidation buffer가 실제로 개선
- hedge funding이 primary edge를 잠식하지 않음

이 hedge 기준은 `unverified`이며 반드시 별도 실험군으로 검증해야 합니다.

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - weighted entry만 보고 risk budget 계산
  - partial reduce 후 동일 근거로 re-add
  - losing position에 “confirmation”이라는 이름으로 물타기
  - hedge를 위험 감소가 아니라 exposure concealment로 사용

---

## 5. Position management

### Structure trail vs ATR trail

| Family | Stop/trail 정책 |
|---|---|
| Trend continuation | 최근 확정 swing + max(0.25–0.50 ATR, spread/mark-gap buffer) |
| Reversal | 구조 invalidation 고정, 너무 빠른 trailing 금지 |
| Range / mean-reversion | 평균·POC 근처 partial exit 우선, runner를 작게 유지 |
| Event/cascade | mark-price stress와 time stop을 우선 |

ATR trail은 구조 정보가 없을 때 fallback으로 사용합니다. Structure trail은 trend에서 더 많은 runner를 보존할 가능성이 있지만, 실제 superiority는 crypto intraday에서 `unverified`입니다.

### Partial ladder

초기값:

- Trend: 25% at 1R, 25% at 2R, 50% runner
- Mean-reversion: 50% at 0.5–0.75R, 30% at 1R, 20% at mean/POC
- Reversal scalp: 50% at 0.5R, 30% at 1R, 20% time-stop residual

### Funding-aware break-even

\[
BE_{px}
=
E_w+
side\cdot
\frac{
Fees_{paid}
+
Funding_{paid}
+
Funding_{forecast}
+
Slippage_{buffer}
}{Q_{open}}
\]

Breakeven 이동은 단순히 현재 PnL이 0이 된 순간이 아니라, `funding forecast + exit cost`까지 회수한 뒤 실행합니다.

### Time stops

초기값:

- mean-reversion: 4–8개 15m bar
- trend: 16–32개 15m bar
- 50% TTL 경과 시에도 +0.25R 미만이면 25–50% 축소
- 90% TTL에서 trend evidence가 유지되지 않으면 전량 또는 잔량 청산

### Give-back cap

\[
Giveback_R
=
\frac{MFE_{cash}-OpenPnL_{cash}}{B_{campaign}}
\]

초기 범위:

- Trend: MFE가 0.8R 도달 후 give-back 0.6–1.0R
- Mean-reversion: MFE가 0.5R 도달 후 give-back 0.25–0.5R

MFE/MAE는 decision sample이 아니라 모든 mark/tick path에서 계산해야 합니다.

### Evidence

Stop-loss는 random-walk 환경에서 기대수익을 감소시킬 수 있지만 momentum 환경에서는 유용할 수 있다는 분석이 있습니다. [Kaminski & Lo](https://ideas.repec.org/p/hhs/sifrwp/0063.html)

Trailing stop은 downside risk를 줄일 수 있으나 평균수익이 낮아지고 tight threshold는 transaction cost에 취약할 수 있습니다. [Dai et al., Risk reduction using trailing stop-loss rules](https://doi.org/10.1111/irfi.12328)

따라서 “trailing stop이 항상 expectancy를 개선한다”는 주장은 하지 않는 것이 맞습니다.

### Cost / Impact

- 비용: M
- 기대 영향: M–H
- Pitfalls:
  - trend와 mean-reversion에 같은 trail 적용
  - funding을 이미 낸 비용으로만 처리하고 future funding 누락
  - close-to-close만으로 MFE/MAE 계산
  - give-back cap을 price R과 cash R로 혼용

---

## 6. Target-exposure controller

### Design

Scenario direction과 axes를 결합하되 conviction을 방향과 분리합니다.

\[
\mu_t=\sum_i p_{i,t}\cdot direction_i\cdot evidenceSufficiency_i
\]

\[
s_t=clip(0.50\mu_t+0.30T_t+0.20R_t,-1,1)
\]

Volatility scaling:

\[
v_t=clip\left(\frac{\sigma_{target}}{\sigma_{realized}},0.25,1.25\right)
\]

Event haircut:

\[
h_t=e^{-\lambda EventScore_t}
\]

\[
TargetNetNotional
=
Equity\times G_{max}\times s_t\times v_t\times h_t
\]

Paper-shadow 초기 envelope:

- \(G_{max}\): equity의 0.25–1.00배
- per-symbol net: equity의 0.10–0.35배
- portfolio gross: equity의 0.50–1.50배
- margin-use ceiling: equity의 10–25%

이는 live leverage 권고가 아니라 controller 테스트 범위이며 `unverified`입니다. Risk engine이 최종 veto를 유지해야 합니다.

### Deadband / rebalance

- target low-pass half-life: 15–30분
- rebalance 금지:
  - \(|Target-Current|<10\%\) of symbol cap
  - 또는 변화가 예상 transaction cost의 1.5배 미만
- hard invalidation/reduce-only는 deadband 예외
- 신규 ADD는 exposure controller가 target 증가를 승인한 경우에만

### Evaluation

\[
TrackingError=\sqrt{\frac1N\sum_t(Target_t-Actual_t)^2}
\]

\[
Churn=\frac{\sum_t|\Delta Notional_t|}{Equity}
\]

추가 지표:

\[
Efficiency=
\frac{\Delta TrackingError}
{Fee+Slippage+Funding}
\]

목표는 tracking error 최소화가 아니라 `net PnL / churn cost` 개선입니다.

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - scenario weight만 보고 risk capacity 무시
  - target을 매 tick마다 추종해 churn 발생
  - gross exposure와 net exposure 혼동
  - event haircut을 binary blackout으로 만들어 기회를 과도하게 제거

---

## 7. Evaluation & self-improvement

### Metrics

모든 결과를 다음 축으로 분해합니다.

- strategy family
- symbol
- side
- timeframe
- regime
- scenario
- campaign layer
- maker/taker
- funding window
- session bucket
- event-risk bucket

핵심 지표:

\[
Expectancy=\frac1N\sum_i NetPnl_i
\]

\[
PF=\frac{\sum PositiveNetPnl}{|\sum NegativeNetPnl|}
\]

\[
AvgR=\frac1N\sum_i \frac{NetPnl_i}{B_{campaign,i}}
\]

\[
CaptureRatio=
\frac{RealizedGrossCashProfit}
{\max_t GrossOpenCashPnL_t}
\]

Capture ratio는 campaign cash path 기준으로 계산해야 합니다. Adds 전후의 R 분모를 바꾸면 안 됩니다.

추가:

- MAE/MFE 10%, 25%, 50%, 75%, 90% quantile
- give-back distribution
- target-tracking error
- churn per unit exposure
- fee/funding/slippage decomposition
- calibration Brier
- scenario transition frequency
- trigger-to-fill latency
- maker fill probability error

### Walk-forward

권장:

- train: 8–16주
- validation: 2–4주
- untouched test: 2–4주
- embargo: 최대 holding horizon인 2일 이상
- regime별 최소 2개 독립 window
- symbol별 결과와 pooled 결과를 모두 보고

Trade row가 아니라 독립 episode/campaign을 표본 단위로 사용합니다. 같은 BTC shock에 동시 진입한 BTC/ETH/SOL trade는 독립 3건이 아닙니다.

### PBO / DSR

- parameter grid 전체를 trial count에 포함
- PBO는 [Bailey et al., The Probability of Backtest Overfitting](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2326253)
- DSR은 selection bias와 non-normal return을 보정합니다. [Bailey & López de Prado, Deflated Sharpe Ratio](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)

### Drift detection

Paper-shadow rolling window 기준:

- net expectancy가 baseline 대비 2개 연속 window에서 2σ 이상 하락
- Brier score 25% 악화
- maker fill error 30% 초과
- target tracking error 50% 증가
- funding-cost share가 baseline의 2배
- trigger invalidation rate가 2배

이 기준은 `unverified` 초기 alert threshold입니다.

### Safe automated promotion

| 자동 허용 | human approval 필요 |
|---|---|
| evidence weight ±10% | max campaign risk |
| hysteresis threshold ±10% | leverage/margin cap |
| TTL ±20% | stop widening rule |
| session bucket haircut | symbol universe |
| maker fill model parameter | 새로운 strategy family |
| calibration map refresh | venue/order endpoint 변경 |

자동 변경은 반드시:

1. hypothesis ID 생성
2. 사전 등록된 metric과 guardrail
3. paper-shadow A/B
4. 최소 200 independent campaigns
5. 기존 정책 대비 bootstrap CI
6. promotion receipt와 rollback commit 기록

을 거칩니다.

### Cost / Impact

- 비용: L
- 기대 영향: H
- Pitfalls:
  - trade count를 independent sample로 오인
  - PBO에서 실제로 시도한 trial 수를 누락
  - 성능이 좋은 regime만 보고
  - 자동 최적화가 stop/risk budget까지 변경

---

## 8. Binance perpetual-specific pitfalls

### Funding settlement

Binance API는 funding history에 `fundingRate`, `fundingTime`, 해당 funding charge의 `markPrice`를 제공합니다. `fundingIntervalHours`와 `nextFundingTime`도 조회해야 하며 8시간을 하드코딩하지 않는 것이 좋습니다.

- [Funding Rate History](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)
- [Funding / Mark Price](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Mark-Price)

구현:

```text
funding_cost =
    side_sign
    * position_qty
    * funding_mark_price
    * realized_funding_rate
```

예상 funding은 `nextFundingTime`까지 남은 시간과 최근 rate persistence를 반영하되, 실제 결과와 섞지 않습니다.

### Mark vs last price

Binance conditional order에는 `workingType=MARK_PRICE` 또는 `CONTRACT_PRICE`가 존재하며 기본값은 contract price 계열입니다. [New Order API](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/New-Order)

권장 분리:

- 전략 trigger: last/contract price + trade tape
- liquidation buffer: mark price
- protective stop simulation: mark와 contract 양쪽 모두 기록
- mark/last divergence가 p99를 초과하면 신규 진입 보류

### Liquidation buffer

실제 liquidation distance는 leverage bracket, maintenance margin, mark price에 의존합니다.

초기 paper-shadow rule:

\[
Buffer
\ge
\max(
3\sigma_{1m},
p99(Gap_{1m}),
Spread_{stress}
)
+
0.25\%-0.75\%
\]

SOL/XRP/BNB처럼 depth가 작은 시간대에는 BTC보다 더 큰 buffer를 적용해야 하며, 정확한 배수는 `unverified`입니다.

### Maker fill realism

Touch price에 도달했다는 이유만으로 maker fill을 처리하면 안 됩니다.

필수 모델:

- queue-ahead quantity
- order arrival/cancel rate
- trade-through 여부
- partial fill
- cancel latency
- adverse selection after fill
- book sequence gap

Binance order-book REST 응답은 RPI 주문을 제외할 수 있으므로 depth source 범위를 기록해야 합니다. [Order Book API](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)

### Time-of-day / US session

Crypto는 24/7이지만 intraday volume·volatility profile은 일정하지 않습니다. Binance BTC futures의 intraday microstructure 연구는 1m–60m aggregation에서 시간대별 차이를 분석합니다. [Pinto, High-frequency dynamics of Bitcoin futures](https://doi.org/10.1016/j.bir.2025.07.016)

최근 연구는 정시·5분·15분 mark 부근의 activity burst를 보고했습니다. [The Quarter-Hour Effect](https://arxiv.org/abs/2607.09426)

따라서:

- UTC session bucket을 별도 feature로 기록
- 00/15/30/45분 경계에서 latency·spread·fill-rate를 비교
- 단순히 US session만 거래 허용하는 hard filter는 금지

### Weekend

“주말에는 항상 조용하다”는 가정은 사용하지 않습니다. 장기 연구는 crypto seasonality가 시기별로 불안정하다고 보고하며, [Seasonality in cryptocurrencies](https://www.sciencedirect.com/science/article/pii/S1544612318304513)는 지속적이고 일관된 효과에 신중한 결론을 제시합니다.

주말은 binary off가 아니라 다음의 regime feature로만 사용합니다.

- realized volatility percentile
- spread/depth percentile
- funding percentile
- maker fill rate
- liquidation intensity

### Cost / Impact

- 비용: M
- 기대 영향: H
- Pitfalls:
  - funding을 항상 8시간으로 고정
  - mark stop과 last-price trigger를 동일하게 처리
  - public liquidation stream을 전체 liquidation census로 오인
  - maker fill을 best bid/ask touch로 즉시 체결
  - weekend/session 효과를 사전 가정으로 고정

---

## Prioritized 12-item roadmap

기대 영향 ÷ 구현비용 기준입니다.

1. **Campaign cash-path risk와 capture-ratio 재정의** — S/M, H  
2. **Trigger 시점 scenario premise 재검증** — S/M, H  
3. **FVG/anchor freshness를 birth fact와 live fact로 분리** — S/M, H  
4. **Funding-aware break-even 및 net-R 통합** — S, H  
5. **Full mark/tick path MAE/MFE 수집** — M, H  
6. **Scenario log-odds update + correlated evidence dedup** — M, H  
7. **Target exposure controller와 deadband** — M, H  
8. **Campaign layer budget 및 add/re-add invariant** — M, H  
9. **OBI/CVD/absorption trigger quality gate** — M, H  
10. **Family별 structure/ATR/time-stop policy 분리** — M, M–H  
11. **WFO + PBO/DSR + calibration dashboard** — L, H  
12. **Queue-aware maker fill과 session/weekend drift model** — L, H  

최우선 구현 순서는 `1 → 2 → 3 → 4 → 5`입니다. 이것들이 보정되지 않으면 이후의 scenario weight나 microstructure signal 성능 측정도 편향될 가능성이 큽니다.

조사 기준일은 2026-09-13입니다. Exa backend는 네트워크 오류로 사용할 수 없어 일반 웹 검색과 공식 URL을 병행했으며, Agent Reach 업데이트 확인도 네트워크 오류로 완료되지 않았습니다.