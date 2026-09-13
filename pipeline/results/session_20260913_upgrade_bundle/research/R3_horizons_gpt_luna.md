대표님, 핵심 결론은 다음과 같습니다.

- `14 bars`는 ATR 관례이지 추세각의 적정 기간이 아닙니다.
- ATR 정규화 기울기는 가격 스케일을 제거하지만, **시간 스케일은 제거하지 않습니다**. TF 간 비교에는 시간 정규화가 추가로 필요합니다.
- 알고리즘의 주력 값은 `degree`가 아니라 `log-price slope`, `ATR-normalized slope`, `robust t-stat/R²`로 두는 것이 타당합니다.
- 아래 기간은 보편적 최적값이 아니라 crypto-perp용 설계 휴리스틱입니다. **unverified**: 특정 전략의 최적값이라는 실증 증거는 아직 없습니다.

현재 저장소도 `TREND_ATR_PERIOD=14`를 slope lookback으로 재사용합니다. [`indicators.py:487`](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/indicators.py:487), [`normalized_slope()`](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/indicators.py:573). U9 계획은 이미 “시간 horizon → `bars = horizon / TF`”로 교정하도록 명시합니다. [`PLAN.md:53`](C:/Users/ddolm/orca/crypto/01_flow_V3/PLAN.md:53)

## §1. Trend angle, 빗각의 실제 의미

### 정의

| 개념 | 표준 의미 |
|---|---|
| 가격 slope | OLS 직선 `P_t = α + βt + ε_t`의 `β`; 단위는 가격/bar |
| 이동평균 slope | `MA_t - MA_{t-k}`를 시간 또는 bar로 나눈 변화율 |
| Linear-regression channel | 종가에 최소제곱선을 적합하고 잔차 표준편차로 상·하단 밴드를 만드는 방법. TradingView Pine 예시는 `length=100`을 사용합니다. [TV Pine regression channel](https://www.tradingview.com/pine-script-docs/v5/concepts/lines-and-boxes/) |
| Gann angle | 1×1은 가격 1단위 상승 / 시간 1단위 진행. 2×1, 1×2 등은 가격-시간 비율입니다. |
| 45-degree rule | 차트상 45°가 “균형”이라는 시각적 규칙입니다. 가격축·시간축의 배율을 바꾸면 45°가 변하므로 알고리즘 수치로는 부적합합니다. [AIQ Gann 설명](https://www.aiqsystems.com/docs/Gann%20Fans.pdf) |

차트의 시각적 각도는 데이터의 고유 속성이 아니라 **축 스케일과 화면 종횡비의 속성**입니다. 따라서 `atan(raw price slope)`는 가격이 큰 자산일수록 과도하게 커지고, 차트를 확대·축소하면 의미가 달라집니다.

### 권장 수식

```text
β_price = OLS_slope(close, x=0..N-1)        # 가격/bar
β_log   = OLS_slope(log(close), x=0..N-1)   # 연속복리 수익률/bar

s_atr   = β_price / ATR(P_atr)              # ATR 단위/bar
θ_ui    = atan(k × s_atr)                   # UI 표시용일 뿐
```

`β_log`는 대략적인 bar당 수익률 추세입니다. 로그 선형 회귀는 가격 수준이 다른 BTC·XRP·DOGE를 비교할 때 더 자연스럽습니다.

### 알고리즘 권고

1. **주요 신호값:** `β_log_per_hour` 또는 `β_log_per_day`
2. **변동성 보정값:** `β_price / ATR(P_atr)`
3. **신뢰도:** regression `t-stat`, `R²`, 잔차 변동성
4. `P_atr=14`를 유지하더라도 `N_angle`은 별도의 시간 horizon으로 설정
5. `degree`는 고정 `k`를 명시한 UI 표현으로만 사용

중요한 구분입니다.

- `β_price / ATR`는 무차원이라 종목 간 비교가 가능합니다.
- 그러나 bar당 값이므로 1m와 4h 사이의 시간 비교까지 자동으로 해결하지는 않습니다.
- TF 간 비교에는 `β_log × bars_per_hour` 또는 `β_log × bars_per_day`를 사용해야 합니다.
- 더 좋은 추세 강도는 `t-stat` 또는 `β_log / residual_vol`입니다.

## §2. TF별 trend-angle lookback

멀티타임프레임의 역할은 일반적으로 HTF가 방향·구조, 중간 TF가 setup, LTF가 trigger/execution을 담당하는 방식입니다. Alexander Elder의 Triple Screen도 장기·중기·단기 TF를 약 5배 내외로 분리합니다. [CMT/Elder Triple Screen](https://docs.cmtassociation.org/docs/MTA0405.pdf)

아래는 crypto perp의 24/7 거래, intraday~swing 보유를 가정한 권고입니다.

| TF | Short | Medium | Long |
|---|---:|---:|---:|
| 1m | 1–4h / 60–240 bars | 8–24h / 480–1,440 | 2–3d / 2,880–4,320 |
| 3m | 2–8h / 40–160 | 12–36h / 240–720 | 3–7d / 1,440–3,360 |
| 5m | 4–12h / 48–144 | 1–3d / 288–864 | 5–14d / 1,440–4,032 |
| 15m | 8–24h / 32–96 | 2–5d / 192–480 | 2–4w / 1,344–2,688 |
| 1h | 2–3d / 48–72 | 1–2w / 168–336 | 1–3mo / 720–2,160 |
| 4h | 5–7d / 30–42 | 2–4w / 84–168 | 30–90d / 180–540 |
| 1d | 30–60d / 30–60 | 90–180d / 90–180 | 1–2y / 365–730 |

근거와 해석:

- 1m의 14 bars는 14분이므로 trigger용으로도 매우 짧습니다.
- 30 bars 미만은 slope 방향 참고용이지 통계적 추론용으로 보지 않습니다.
- 50 bars는 실무 최소, 100 bars는 regression channel·추세 지속성 평가에 더 안정적입니다.
- TradingView의 linear-regression channel 예시는 100 bars이며, 100은 실무 관례입니다. 200 bars도 흔하지만 보편적 최적값이라는 증거는 **unverified**입니다. [TradingView LR channel](https://www.tradingview.com/pine-script-docs/v5/concepts/lines-and-boxes/), [Basis LR channel](https://www.basischarts.com/indicators/linear-regression-channel)
- 1d의 7–14 bars는 시각적 구조 판단에는 쓸 수 있지만 t-stat 기반 판단에는 부족합니다. 일봉 회귀는 최소 30 bars부터 사용합니다.

## §3. TF-independent 관례와 horizon parameter 구분

| 지표 | 분류 | 권고 |
|---|---|---|
| RSI(14) | bar-count 관례 | 14 유지. 1m–5m은 trigger, 15m–4h는 setup, 1d는 context. 14는 Wilder/TradingView 기본값입니다. [TV RSI](https://www.tradingview.com/support/solutions/43000502338-relative-strength-index-rsi/) |
| ATR(14) | bar-count 관례 | 14 유지 가능. 단, volatility unit일 뿐 trend horizon이 아닙니다. [TV ATR](https://www.tradingview.com/support/solutions/43000501823-average-true-range-atr/) |
| ADX(14) | bar-count 관례 | 14 유지. 1m–5m은 noise가 커 20/25 threshold만으로 판단하지 말고 slope·DI와 결합합니다. [TV ADX](https://www.tradingview.com/support/solutions/43000589099-average-directional-index-adx/) |
| EMA 20/50/200 | bar-count 관례 | TF마다 별도 의미. 1m의 EMA200은 3시간 20분일 뿐 장기 EMA가 아닙니다. 시간 horizon을 고정하려면 bar 수를 환산합니다. |
| Bollinger(20,2) | bar-count 관례 | 20 유지. 1m–5m은 local volatility, HTF regime에는 별도 baseline이 필요합니다. [TV BB](https://www.tradingview.com/support/solutions/43000501840-bollinger-bands-bb/) |
| Donchian(20/55) | bar-count 관례 | breakout horizon의 fast/slow pair로 사용. 1m–5m은 execution, 15m 이상은 setup/context. [TV Donchian](https://www.tradingview.com/support/solutions/43000502253-donchian-channels-dc/) |
| Supertrend(10,3) | 전략 관례 | `10`과 multiplier `3`은 보편 법칙이 아닙니다. **unverified**. 1m–15m trigger, 1h–4h regime 보조. 공식 계산은 ATR 기반입니다. [TV Supertrend](https://www.tradingview.com/support/solutions/43000634738-supertrend/) |
| Swing pivot `k=2–5` | local geometry + horizon | 1m/3m `k=2`, 5m/15m `k=3`, 1h/4h `k=4`, 1d `k=5`. 오른쪽 `k`개 봉이 닫혀야 확정되므로 지연을 기록합니다. [TV Pivot High/Low](https://www.tradingview.com/support/solutions/43000589195-pivot-points-high-low/) |
| VPVR / volume profile | 시간 horizon | `1D session`, rolling `3D/7D/30D`를 분리. Value Area 기본값 70%. [TV Volume Profile](https://www.tradingview.com/support/solutions/43000502040-volume-profile-indicators-basic-concepts/) |
| Hurst exponent | sample/horizon parameter | 512 returns를 절대 하한으로, 512–1,024 권고. 연구 사례는 250/500/1,000 rolling samples를 사용합니다. [Hurst study](https://www.frontiersin.org/journals/physics/articles/10.3389/fphy.2020.551501/full) |
| Realized-vol baseline | 시간 horizon | 짧음 1d, 중간 7d, 김 30d. 1m는 15m/1h로 집계해 보관량을 줄이는 편이 낫습니다. 20/30일 관례는 있으나 최적값은 **unverified**. |
| CVD divergence | horizon parameter | 고정 14 금지. 20/50/100 bars 또는 angle horizon의 S/M/L을 사용. 최소 2개의 확정 swing pair 필요. CVD가 candle-based 추정이면 raw trade delta와 구분합니다. [TV Footprint/CVD](https://www.tradingview.com/support/solutions/43000726164-volume-footprint-charts-a-complete-guide/) |

현재 저장소의 EMA stack은 예시의 20/50/200이 아니라 `(9,20,21,50)`입니다. [`indicators.py:482`](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/indicators.py:482) 20/50/200으로 바꾸는 것은 이 연구의 결론이 아니라 별도 전략 결정입니다.

## §4. 최소 sample과 warm-up

### Regression slope

단순회귀의 slope 검정은:

```text
t = β_hat / SE(β_hat)
df = N - 2
```

NIST는 slope estimate, standard error, t-value, residual degrees of freedom을 함께 보고하도록 설명합니다. [NIST linear fit](https://www.itl.nist.gov/div898/handbook/pmd/section6/pmd623.htm)

권고:

- `N < 30`: t-stat 금지, descriptive only
- `N = 30–49`: 탐색용
- `N = 50–99`: 운영 최소
- `N >= 100`: channel/추세 지속성 판단에 권장
- `|t| >= 2`는 screening threshold로 사용할 수 있으나, 금융 시계열의 자기상관·이분산 때문에 일반 OLS p-value를 그대로 믿으면 안 됩니다.
- Newey-West/HAC 표준오차 또는 block bootstrap을 사용합니다.
- 가격 level regression은 비정상성 문제가 있으므로 `log(close)` slope와 residual diagnostics를 함께 기록합니다.

### Indicator warm-up

- Wilder ATR/RSI/ADX: `10 × period`는 보수적 수렴 정책입니다. `ATR(14)`면 140 closed bars. **unverified engineering rule**이며 Wilder 원전의 유일한 warm-up 규칙은 아닙니다.
- EMA: `3–5 × period` 권고. `EMA200`이면 600–1,000 bars. **unverified rule of thumb**.
- Hurst: 최소 512 returns. 연구들은 250/500/1,000을 비교했지만 특정 512가 universal cutoff라는 근거는 **unverified**입니다.
- percentile/z-score: 최소 100, tail/percentile 안정성에는 250 samples 권고. **unverified heuristic**.
- CVD divergence: 최소 2개의 confirmed pivot pair, 가능하면 3개 이상.

## §5. Candle history sizing과 incremental sync

### Resident history

| TF | 보관 권고 | bars |
|---|---:|---:|
| 1m | 1–3d | 1,440–4,320 |
| 3m | 3–7d | 1,440–3,360 |
| 5m | 1–2w | 2,016–4,032 |
| 15m | 약 1mo | 약 2,880 |
| 1h | 약 3mo | 약 2,160 |
| 4h | 약 1y | 약 2,190 |
| 1d | 3y 이상 | 1,095+ |

이 정도면 regression long window, EMA warm-up, Hurst 512–1,024, 구조 lookback을 동시에 수용할 수 있습니다. 1m의 30일 realized-vol은 43,200 bars이므로 1m 원봉을 계속 보관하지 말고 15m/1h 집계 baseline을 별도로 유지합니다.

### Sync 설계

1. WebSocket에서는 현재 형성 중인 candle을 계속 받되, `closed=false` 값은 분석에 넣지 않습니다.
2. `closed=true`가 된 봉만 immutable analytical input으로 승격합니다.
3. REST는 `open_time`을 primary key로 upsert하고 중복은 제거합니다. Binance 문서도 kline을 open time으로 식별합니다. [Binance Kline API](https://developers.binance.com/docs/derivatives/coin-margined-futures/market-data/rest-api/Kline-Candlestick-Data)
4. 최근 1–2개 closed bar는 exchange revision을 고려해 재조회하고, revision이 있으면 새 `revision_id`를 발행합니다.
5. `Δopen_time != expected_interval`이면 gap을 기록합니다.
6. gap을 synthetic flat candle로 채우지 않습니다.
7. bar-based indicator는 gap 구간에서 update를 중단하거나 stale 처리합니다.
8. calendar-normalized regression은 실제 timestamp를 x축으로 사용합니다.
9. realized volatility는 gap 수익률을 정상 intrabar return과 섞지 말고 별도 jump observation으로 기록합니다.

참고로 현재 공식 Binance COIN-M 문서 페이지에는 `max=1500`이 표기됩니다. 사용 중인 `≤1000` 제한은 보수적 운영 상한으로는 적절하지만, USDⓈ-M endpoint의 현재 세부 limit은 이 조사에서 공식 페이지 라우팅이 불완전해 **unverified**입니다. 페이지네이션은 계속 필요합니다.

## §6. 주요 pitfalls

| 문제 | 처리 |
|---|---|
| 미완성 마지막 봉 repaint | `closed=true`만 계산. HTF 값은 HTF candle close 후에만 확정 |
| 너무 짧은 regression | `N<30`이면 t-stat·신뢰도 미생성 |
| TF windows 혼합 | 각 feature에 `timeframe`, `window_time`, `window_bars`를 함께 저장 |
| volatility regime drift | raw slope 금지. ATR%, log slope, rolling vol percentile을 병행 |
| bar count와 실제 시간 혼동 | bar timestamp gap 검사. calendar slope와 bar slope를 구분 |
| pivot repaint | 오른쪽 `k`개 봉 확인 전 pivot을 provisional로 표시 |
| 같은 14를 모든 지표에 사용 | ATR period와 trend horizon을 분리 |
| CVD 품질 오해 | candle-estimated delta와 trade-side delta를 별도 source/quality로 보존 |
| regression channel lookahead | 매 closed bar마다 당시 window로 재계산. 전체 history에 한 번 fitting 후 과거 신호에 사용 금지 |
| cross-TF score | 1m slope와 4h slope를 raw 합산하지 말고 time-normalize 후 별도 role weight 적용 |

## 최종표: TF × analytic

표기: `시간 / bars`; `S/M/L`은 short/medium/long입니다. 기간의 최적성은 **unverified**입니다.

| Analytic | 1m | 3m | 5m | 15m | 1h | 4h | 1d | 최소 samples / source |
|---|---|---|---|---|---|---|---|---|
| Trend angle/regression | 1–4h/60–240; 8–24h/480–1440; 2–3d/2880–4320 | 2–8h/40–160; 12–36h/240–720; 3–7d/1440–3360 | 4–12h/48–144; 1–3d/288–864; 5–14d/1440–4032 | 8–24h/32–96; 2–5d/192–480; 2–4w/1344–2688 | 2–3d/48–72; 1–2w/168–336; 1–3mo/720–2160 | 5–7d/30–42; 2–4w/84–168; 30–90d/180–540 | 30–60d/30–60; 90–180d/90–180; 1–2y/365–730 | 30 floor, 50 preferred, 100 robust. [TV-LR](https://www.tradingview.com/pine-script-docs/v5/concepts/lines-and-boxes/) [NIST](https://www.itl.nist.gov/div898/handbook/pmd/section6/pmd623.htm) |
| EMA stack | 20/50/200m | 1/2.5/10h | 1.7/4.2/16.7h | 5/12.5/50h | 20/50h/8.3d | 3.3/8.3/33d | 20/50/200d | 3–5× period warm-up, **unverified**. [TV-MA](https://www.tradingview.com/support/solutions/43000502589-moving-averages/) |
| ATR(14) | 14m | 42m | 70m | 3.5h | 14h | 56h | 14d | 140 bars engineering warm-up, **unverified**. [TV-ATR](https://www.tradingview.com/support/solutions/43000501823-average-true-range-atr/) |
| ADX(14) | 14m | 42m | 70m | 3.5h | 14h | 56h | 14d | 140+ bars; two-stage smoothing. [TV-ADX](https://www.tradingview.com/support/solutions/43000589099-average-directional-index-adx/) |
| RSI(14) | 14m | 42m | 70m | 3.5h | 14h | 56h | 14d | 14 bars convention; 1m–5m trigger only. [TV-RSI](https://www.tradingview.com/support/solutions/43000502338-relative-strength-index-rsi/) |
| Bollinger/Keltner | 20b/20m | 20b/1h | 20b/1.7h | 20b/5h | 20b/20h | 20b/3.3d | 20b/20d | 20–40 bars; 20/2 BB and 20 EMA KC conventions. [BB](https://www.tradingview.com/support/solutions/43000501840-bollinger-bands-bb/) |
| Swing pivots | k=2 | k=2 | k=3 | k=3 | k=4 | k=4–5 | k=5 | Confirm after k right bars. [TV Pivot](https://www.tradingview.com/support/solutions/43000589195-pivot-points-high-low/) |
| HH/HL structure | 50/100/200m | 2.5/5/10h | 4.2/8.3/16.7h | 12.5h/1d/2.1d | 2.1/4.2/8.3d | 8.3/16.7/33d | 50/100/200d | ≥3 confirmed swing legs. [Elder/CMT](https://docs.cmtassociation.org/docs/MTA0405.pdf) |
| VPVR/profile | 1/3/7d = 1440/4320/10080b | 480/1440/3360b | 288/864/2016b | 96/288/672b | 24/72/168b | 6/18/42b | 1/3/7b | 1D session + rolling 3D/7D/30D; VA 70%. [TV-VP](https://www.tradingview.com/support/solutions/43000502040-volume-profile-indicators-basic-concepts/) |
| Hurst | 512/1024b = 8.5/17h | 1.1/2.1d | 1.8/3.6d | 5.3/10.7d | 21/43d | 85/171d | 1.4/2.8y | 512 floor, 1,024 preferred. [Hurst study](https://www.frontiersin.org/journals/physics/articles/10.3389/fphy.2020.551501/full) |
| Realized vol baseline | 1/7/30d; aggregate TF | 1/7/30d | 1/7/30d | 1/7/30d | 1/7/30d | 1/7/30d | 20/60/252d | ≥30/100/250 returns; low TF aggregate |
| CVD/flow divergence | 20/50/100m | 1/2.5/5h | 1.7/4.2/8.3h | 5/12.5/25h | 20/50/100h | 3.3/8.3/16.7d | 20/50/100d | ≥2 confirmed pivot pairs. [TV Footprint](https://www.tradingview.com/support/solutions/43000726164-volume-footprint-charts-a-complete-guide/) |
| z-score/percentile baseline | 100/250m | 5/12.5h | 8.3/20.8h | 25/62.5h | 4.2/10.4d | 16.7/41.7d | 100/250d | 100 minimum, 250 preferred, **unverified** |
| Candle retention | 1–3d / 1440–4320 | 3–7d / 1440–3360 | 1–2w / 2016–4032 | 1mo / 2880 | 3mo / 2160 | 1y / 2190 | 3y+ / 1095+ | Include warm-up + 20–30% buffer. [Binance Kline](https://developers.binance.com/docs/derivatives/coin-margined-futures/market-data/rest-api/Kline-Candlestick-Data) |

