---
type: session-result
date: 2026-09-14
topic: entry_structure_pipeline
goal: "추세끝 추격손실 제거를 위한 진입구조 파이프라인(전략/시나리오/포지션관리) 논문급 설계 문서"
changed_files: ["pipeline/results/session_20260914_entry_structure_pipeline.md"]
tests_run: "없음(문서 작업, 코드·테스트 미변경)"
remaining_risks: "본 문서는 설계안이며 수치 임계값은 unverified initial. 적용 시 대표님 승인·해당 테스트·재기동 승인 필요."
---

# 자동매매 진입구조 파이프라인 — 전략·시나리오·포지션관리

> 문제의식(대표님 지적, 실측과 일치): 손실 대부분이 추세 끝에서 추세방향 진입 후 반등·되돌림에 잘리는 패턴.
> 방향: 매매방식 확립 → 전략 확립 → 필요데이터 나열 → 역으로 수집·정교화. 읽지 않는 데이터는 모으지 않는다.
> 순서 정정: 실코드는 전략→시나리오→엔트리다 (`app/scan.py:1809 evaluate → :1824 materialize`).

## 0. 전체 파이프라인 도식

```text
수집(필요분만, §6) → 가공(확정봉·watermark) → 국면판정(§2) → 듀얼 시나리오(§3 LONG+SHORT 동시WATCH)
  → 3단 진입(§4 터치→종가회복→재확인) → 무효화 경합(§4) → 리스크(§5 HARD만) → shadow집행 → 포지션관리(§5) → 학습귀인
```

```text
막는 것(HARD AND): kill·heat·비용floor·digest/stale·venue최소·no-retreat — 그대로
방향(SOFT): 점수·순위·사이즈·홀딩만 조절, DEFER/DENY 사유에 추가 금지 — §3
```

## 1. 관련 연구 — 오픈소스는 어떻게 하는가

> 조사 방법: 공식문서·코드 1차 출처 fetch 대조. verdict = CONFIRMED(≥2 독립출처)/단일출처/미확인.

### 1.1 Freqtrade — verdict: 구조 CONFIRMED, SR 전용모듈 미확인

- 전략 인터페이스 `IStrategy: populate_indicators / populate_entry_trend(enter_long·enter_short) / populate_exit_trend` (CONFIRMED).
  - https://www.freqtrade.io/en/stable/strategy-101
  - https://docs.freqtrade.io/en/stable/strategy-customization/
  - 코드 `freqtrade/strategy/interface.py` — https://github.com/freqtrade/freqtrade/blob/develop/freqtrade/strategy/interface.py
- 진입 예제는 `crossed_above & Guard(tema·bb_middleband·shift(1)) & volume>0` + `enter_tag` (CONFIRMED).
  - https://github.com/freqtrade/freqtrade/blob/develop/freqtrade/templates/sample_strategy.py
- Protections `StoplossGuard/MaxDrawdown/LowProfitPairs/CooldownPeriod` (CONFIRMED).
  - https://docs.freqtrade.io/en/stable/plugins/#protections
- Stoploss 5종(Static/Trailing/Trailing+positive/offset/custom_stoploss, 상방이동만) (CONFIRMED).
  - https://docs.freqtrade.io/en/stable/stoploss/
- `adjust_trade_position` 기본 비활성, live/dry 1쌍1포지션 (CONFIRMED).
  - https://docs.freqtrade.io/en/stable/strategy-callbacks/#adjust-trade-position
  - https://github.com/freqtrade/freqtrade/blob/develop/docs/faq.md
- Lookahead 방지: 확정봉만 제공 + `shift()` + `lookahead-analysis` + `recursive-analysis` (CONFIRMED).
  - https://docs.freqtrade.io/en/stable/lookahead-analysis/
- SR 레벨·돌파확인봉·리테스트·무효화 전용 모듈/예제는 확인범위에서 미발견 (미확인).
- 시사점: 신호·보호·추적손절 분리는 정석이나, SR 재확인·무효화는 범용 콜백에 위임되어 있어 본 문서 §4의 3단 확인을 별도로 둬야 한다.

### 1.2 Hummingbot V2 — verdict: 분리구조 CONFIRMED, SR 예시 미확인

- `Controller/Script(판단) → Executor(유한수명 주문워크플로) → Connector` + `Market Data Provider` (CONFIRMED).
  - https://hummingbot.org/strategies/v2-strategies
- `PositionExecutor + TripleBarrierConf(stop_loss/take_profit/time_limit/trailing)` = Lopez de Prado triple-barrier 명시 (CONFIRMED).
  - https://hummingbot.org/strategies/v2-strategies/executors/positionexecutor
  - https://github.com/hummingbot/hummingbot/blob/master/hummingbot/strategy_v2/executors/executor_orchestrator.py
- 진입신호 해석은 전략 몫, Executor는 진입후 관리만. SR 확인봉·거래량필터·무효화 예시는 확인범위에서 미발견 (미확인).

### 1.3 NautilusTrader — verdict: 게이트 구조 CONFIRMED

- `Strategy → RiskEngine(사전검증, 실패시 OrderDenied) → ExecutionEngine → venue` + Cache/Portfolio/MessageBus (CONFIRMED).
  - https://nautilustrader.io/docs/latest/concepts/architecture
  - https://nautilustrader.io/docs/latest/concepts/strategies/
  - https://github.com/nautechsystems/nautilus_trader/tree/develop/crates/risk
- 예제 `ema_cross/bb_mean_reversion/orderbook_imbalance` 등, SR 전용 템플릿 없음 (CONFIRMED-목록/미확인-SR).
- 시사점: 본 시스템 `05→06→07` 단일경로·`evaluate_entry_intent` deny with `OrderDenied` 대응물은 업계 정석과 일치한다.

### 1.4 VnPy CTA — verdict: 분리 CONFIRMED(코드), 리스크 단일출처

- `CtaTemplate(on_bar/on_tick) → CtaEngine(주문·스탑·포지션동기) → Gateway` + `RiskManager` 별앱 (CONFIRMED).
  - https://github.com/vnpy/vnpy_ctastrategy/blob/main/vnpy_ctastrategy/template.py
  - https://github.com/vnpy/vnpy_ctastrategy/blob/main/vnpy_ctastrategy/engine.py
- `OrderFlow/OrderSize/ActiveOrder/CancelLimit` 사전차단 (단일출처, PyPI 설명문).
  - https://pypi.org/project/vnpy_riskmanager

## 2. 관련 연구 — 지지저항·무효화·추세끝·포지션관리 정석

### 2.1 돌파-리테스트 3단 (CONFIRMED 다수)

- Polarity: 깨진 지지→저항, 깨진 저항→지지 (CONFIRMED).
  - https://www.investopedia.com/articles/trading/06/supportresistancereversal.asp
  - https://www.investopedia.com/trading/support-and-resistance-basics/
  - https://www.investopedia.com/terms/r/resistance.asp
- Break → Retest(구저항=신지지 확인) → Continuation (CONFIRMED).
  - https://singaporeforexclub.com/break-and-retest-strategy-in-forex
  - https://capital.com/en-eu/analysis/how-to-trade-the-break-retest (모멘텀+고거래량 돌파 → 풀백 → hammer/pin/engulfing 확인)
- Decisive close: 몸통이 레벨 너머 마감, 윅만 넘음은 제외 + 거래량확장 + follow-through + 홀드 (단일출처).
  - https://tradeology.app/academy/technical-analysis/breakouts-and-breakdowns
- Retest vs pullback 구분: retest=구조전환 증명, pullback=추세내 일시조정 (단일출처).
  - https://acy.com/en/market-news/education/market-education-price-action-retest-vs-pullback-confirmation-guide-j-o-20250715-main-110718/
- Throwback(상승돌파후 복귀)/pullback(하락돌파후 복귀) 엄밀용어 + 3요건(복귀·30일관례·white space) (CONFIRMED, Bulkowski).
  - https://thepatternsite.com/throwbacks.html · https://thepatternsite.com/pullbacks.html
  - http://traders.com/documentation/feedbk_docs/2002/06/Abstracts_new/Bulkowski/Bulkowski.html
- ICT: sweep(스톱수거 윅) + displacement(대형몸통·FVG) 없는 BOS는 noise 취급, breaker는 retest에서 진입 (단일출처군).
  - https://michaeljhuddleston.org/notes/ict-market-structure-shift-mss-spot-trend-reversals-before-they-happen/
  - https://www.theinnercircletraders.com/ict-breaker-block/
- Murphy: no volume no trust, 신고점+거래량감소=divergence 경고 (CONFIRMED).
  - https://school.stockcharts.com/doku.php?id=overview:john_murphy_ten_laws_of_technical_trading

### 2.2 무효화 (CONFIRMED: 정의·전진만 / 미확인: 보편배율)

- Invalidation=아이디어가 거짓이 되는 가격, 진입 전 선정·구조물 귀속, 스톱은 그 밖+노이즈허용 (CONFIRMED).
  - https://bullynx.com/blog/invalidation-level-explained
  - https://tradeprob.com/strategy/trading-invalidation-foundation/
- 스톱거리에서 사이즈 역산, 스톱 맞춰 사이즈 늘리기 금지 (CONFIRMED).
  - https://traderssecondbrain.com/guides/stop-loss-placement-methods
- ATR=Wilder 1978 14기간 평활, 변동폭만 측정 (CONFIRMED).
  - https://chartwhisperer.ca/blog/atr-volatility-stop-loss-trading-guide · https://archive.org/details/newconceptsintec00wild
- 구조가 레벨·ATR이 버퍼 (원칙 CONFIRMED, 배율 0.25x~2x 분산으로 보편배율 미확인).
- 스톱은 전진만·리스크감소방향만, 멀어지게 이동·물타기·시간연장 금지 (CONFIRMED).
  - https://bullynx.com/blog/invalidation-level-explained · https://www.signalpilot.io/education/curriculum/beginner/10-stop-losses.html
- Wick vs close 무효화는 진입 전 사전선언 (단일출처). 실패 리테스트=무효(종가복귀·관통·반복교차·시한만료·상위구조변경) (단일출처).
  - https://chartmini.com/blog/breakout-trading-strategy

### 2.3 추세끝 추격회피 — pullback vs exhaustion (CONFIRMED: 정의·다이버전스·거래량2형)

- Exhaustion=추세건강악화 진단이지 반전예측 아님. 레벨+복수일치 요구 (CONFIRMED/단일출처 혼재).
  - https://www.luxalgo.com/library/concept/trend-exhaustion/
  - https://tradevae.com/academy/technical-analysis/trends-structure/trend-exhaustion-signals/
- 가격단서: 극단 장대윗꼬리·throw-over후복귀·메워지는 exhaustion gap·신고점실패·마이너 스윙파단 (단일출처).
- 모멘텀 non-confirmation: 신고점 vs RSI/MACD 저고점 divergence (CONFIRMED).
  - https://forexwink.com/how-to-identify-trend-exhaustion/
- 거래량 2형: 연속중 점감(약화) vs 극단스파이크후 지속실패(환희·투매), 단독스파이크는 확śc일수 있음 (CONFIRMED).
  - https://www.luxalgo.com/library/concept/absorption-and-exhaustion/ · https://volumelens.com/learn/absorption-and-exhaustion-in-order-flow/
- Absorption(대량에도 미진전·벽이 흡수) vs exhaustion(얇게 최종극단·연료고갈): delta flip·failed retest·역방향 파단 전에는 트리거 아님 (CONFIRMED).
- RSI 원전: Wilder 1978 p68 divergence=임박전환 강력징후, RS/14/70·30/RMA (CONFIRMED).
  - https://handwiki.org/wiki/Finance:Relative_strength_index · https://curvedtrading.com/articles/en/what-is/rsi-indicator/
- RSI 레짐시프트(상승40~80/하락20~60, hidden=지속) (단일출처군).
- 펀딩=현선물 수렴용 주기지불, 양수=롱이 숏에 지불, 8시간 (CONFIRMED, Binance 공식).
  - https://www.binance.info/en/support/faq/detail/98488a516eb84e3eb34605683dffd554
- LSR=롱계정수/숏계정수, 글로벌(1계정1표) vs 상위(규모가중) 별개 (CONFIRMED).
  - https://optinod.com/en/learn/long-short-ratio/
- LSR·펀딩극단은 역발상 참고용, 단독트리거 아님. 평상 0.6~1.3 노이즈, 밴드이탈+펀딩고수준+OI팽창+대형미동반+가격미확인 때만 주의 (단일출처군).
  - https://optinod.com/en/learn/long-short-ratio/ · https://mudrex.com/learn/binance-ratio-avoid-bull-bear-traps/
- 계정수 vs 자본 분리: 불일치=방향신호가 아니라 변동성 진술 (단일출처군).
- range/ATR캡의 추격금지 표준은 미확보 (미확인).

### 2.4 포지션관리 (CONFIRMED: R·heat·Chandelier / 미확인: 부분익절 우위)

- R-multiple: 1R=초기스톱 리스크액, 결과=R배수 표준화, Size=Risk÷StopDistance (CONFIRMED, Tharp).
  - https://vantharpinstitute.com/product/definitive-guide-to-position-sizing-strategies/
- 1회 1% rule of thumb, 넓은스톱은 사이즈축소로 상쇄 (단일출처군).
- SQN=(meanR·√N)/stdevR (단일출처).
- Portfolio Heat=전스톱 동시적중시 자본比 총리스크, 리테일 5~6%·상한10%, 마진사용률과 별개 (단일출처, Tharp/Basso 6%와 방향일치).
  - https://fxfoundations.com/learn/risk-management/portfolio-heat
- Bandy safe-f(허용낙폭+최근거래 베이즈), Chan(복수전략 레짐분산·기여도분석·성과비례사이징) (단일출처).
- Chandelier: Long=최고고점−ATR×배수(표준22·3.0x), 상향만 ratchet (CONFIRMED).
  - https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/chandelier-exit
- LeBeau 단계조임 2.5~4→1.5→1.0(고수익0.5) ATR (단일출처).
- 부분익절/러너(1R부분+차기스윙2차+잔여추종)는 교육자료 관행 (단일출처), 기대값·성장률 우위 학술근거는 미확인.

### 2.5 반박 — 리테스트 대기의 대가 (CONFIRMED)

- 리테스트 없는 돌파가 성과우위(상승97%·하락91% 유형), clean유지 41.3% vs 침투 26.7% (CONFIRMED, Bulkowski 1인 대규모, 비용제외).
  - https://thepatternsite.com/studystudy.html · https://www.thepatternsite.com/ThrowPull.html
- 고거래량 돌파 역설: 이득+1.8pp 불과·실패율 2~3배·throwback 57%vs18% (단일출처, 8000패턴).
  - https://thepatternsite.com/VolumeStudy.html
- 복귀빈도 58%·복귀후 지속 65%/53% (CONFIRMED, 저자내 일치).
  - https://thepatternsite.com/throwbacks.html
- 모든 돌파가 복귀하지 않음 → 미도래시 추격or패스 외 없음 (CONFIRMED). H1 1~8봉·H4/D1 1~3세션 시간예산, 지연시 감축+강한확인 (단일출처).
  - https://capital.com/en-eu/analysis/how-to-trade-the-break-retest · https://singaporeforexclub.com/break-and-retest-strategy-in-forex

## 3. 매매방식 확립 — 상황별 패밀리 (대표님 지적 반영)

> 원칙 1줄: 추세 한가운데는 안 들어간다. 지지/저항에서 실패 또는 수용만 매매한다.

| 상황 | 허용 | 금지 | 예시 |
|---|---|---|---|
| 상승추세 + 지지근처 눌림 | T-UP 롱만 (A_pullback LONG, A5 LONG, L3 LONG) | 숏 신규 | 눌림 종가회복 롱 |
| 하락추세 + 저항근처 되돌림 | T-DN 숏만 (A6 SHORT, B SHORT) | 롱 신규 | 데드캣 거부 숏 |
| 레인지 엣지 | R-REV 양쪽 WATCH, 먼저 증명된 1개만 (S, L1) | 동시양방향 진입 | 스윕·FVG 회귀 |
| 과열/침체(§2.3 2개이상 일치) | EXH-FADE만 (RF3/RF4/RF6/R_gex/C1) | 추세무기 휴식 | 군중·펀딩 페이드 |
| 지지코앞 하락끝 / 저항코앞 상승끝 | 역방향 or 노트레이드 | 추세방향 신규 (바닥숏·천장롱) | §4 무효화 경합으로 전환 |

내부 매핑: `weapons/*/manifest.py supported_sides·allowed_regimes` 2줄 분할이 곧 패밀리 재편이다.
현재 `A6 mechanism=부호대칭`이 문제의 바닥숏을 양산하므로 T-UP/T-DN 분리가 1순위다.

## 4. 진입구조 — 터치≠진입, 3단 확인 + 무효화 경합

대표님 예시(닿자마자 롱 금지, 리테스트·뚫림판단)를 그대로 구조화하면 §2.1·§2.2와 일치한다:

```text
1. 터치: mark 밴드진입 → APPROACHING, 진입금지·WATCH만 (mark_inside_band)
2. 종가회복: 확정봉이 밴드위로 회귀+양봉 → ARMED 후보 (new_closed_reclaim, 윅만 넘음 제외)
3. 재확인: 다음 확정봉 홀드 + 거래량(≥1.5x med20) + OBI 편향 + delta 뒤집힘 중 2개 → INTENT
4. 무효화 경합: boundary(far edge ∓ uncertainty ∓ ATR버퍼#) 밑 확정봉 마감이면 LONG 파기,
   SHORT 시나리오로 즉시 전환 (closed_boundary decisive + held). 반대도 미러.
```

- `#` 버퍼 배율은 출처별 0.25x~2x 분산 → 보편정석 없음(§2.2). `0.25ATR # unverified initial`로 두고 calibration으로만 조정.
- 시간예산: H1 1~8봉·H4/D1 1~3세션 (§2.5). 초과시 사이즈감축+강한확인 or 패스. 추격금지.
- 미도래 리테스트의 기회비용(§2.5 Bulkowski: 복귀없는 돌파가 성과우위)을 인정하고,
  수용형(B)은 `reach>1.5ATR` 추격금지로 타협한다. 전부 잡으려 하면 추세끝 손실로 회귀한다.
- 내부 매핑: `entry/trigger.py`(mark_inside vs new_closed_reclaim),
  `entry/invalidation.py`(closed/decisive/held), `entry/watcher.py`(WAITING→APPROACHING→ARMED→INTENT),
  `entry/premise.py`(structure축), `levels/query.py`(held_counter·invalidation_candidates),
  `scenario/structure_location.py`(held_counter/no_room), `manage/stops.py`(no-retreat CAS).

## 5. 리스크·포지션관리 — HARD만 AND, 방향은 가중으로

- 사이징: `Size = RiskAmount ÷ StopDistance` (§2.4 Tharp, 내부 `risk/units.py quantity_from_risk`와 동일식).
  역추세·지연신호는 진입금지가 아니라 `tier_mult×0.5 + 홀딩단축`으로만 감액 (내부 `risk/edge_policy.py·hazard_sizing_policy.py` 곱셈자리 활용).
- Heat: 전스톱 동시적중 기준 5~6%·상한10% (§2.4, 내부 `risk/heat.py·RiskLimits heat0.06`과 정합).
- 스톱: 구조가 레벨·ATR이 버퍼, 전진만 (§2.2, 내부 `manage/stops.py enforce_no_retreat`와 일치).
- 추적: Chandelier식(최고점−ATR×배수, 상향만) (§2.4, 내부 `manage/payoff.py runner_trail` 대응).
- 부분익절/러너는 관행으로만 유지. 우위 학술근거 미확인이므로 기대값 주장 금지.
- 듀얼트랙: LONG/SHORT 시나리오 동시 WATCH, 진입은 먼저 증명된 1개.
  동일심볼 동시보유만 `risk symbol_position_exists`로 차단. 반대쪽은 INVALIDATED까지 잔류해 전환대기.

## 6. 필요데이터 역산표 — 읽는 것만 정교화

| 용도 | 데이터(최소) | 내부 소비자 | 수집 정교화 |
|---|---|---|---|
| 구조·트리거 | M15/H1 확정봉(종가·고저·거래량), mark 1s | capture→levels→strategy→scenario→entry | 확정봉만 사용(lookahead 금지, §1.1), kline 상한500 유지 |
| 확인 | 거래량 med20, OBI(15s), BAR_FLOW delta_z | trigger 3단, flow_facts | OBI/신선도만 조임, 나머지는 현행 |
| 소진 veto | 윅·RSI·펀딩·LSR z·range/ATR | premise·disqualifier | 극단만 참조, 평상 0.6~1.3 노이즈로 무시(§2.3) |
| 금지시간 | EventWindow(CPI/FOMC), 뉴스심각도 | hazard·게이트 | 600s·120s 현행 유지 |
| 제외/완화 | Deribit감마·HL·실적·VIX/TNX·온체인·Coinglass히트맵 | 현행 RECORD-ONLY/미소비 | 삭제가 아니라 주기완화 후보. attribution 2주 실측 후 throttling |

원칙: 결측=0점(기권)이지 감점·DEFER가 아님. AND게이트 추가 금지(§0 도식).

## 7. 검증 — 승격 전 증명

1. Lookahead: 확정봉·watermark·수신시각 기준 freshness (Freqtrade 확정봉-only와 동등, §1.1).
2. Replay: `learn/semantic_replay.py PARITY`, 억제된 반대쪽은 counterfactual로 복기.
3. Calibration: `EdgeEstimate(n_eff/lcb/cost_tail)` 셀별 net-R·비용후 LCB로만 승격. 부분익절 우위 주장 금지(§2.4 미확인).
4. Bulkowski식 보고: 복귀율·clean/deep 격차·비용제외 명시를 따라, 수수료·슬리피지 포함 net 기준으로만 판정.

## 8. 내부 구현 매핑 (파일 SSOT)

- 수집: `observe/sources/binance_rest.py·binance_ws.py·binance_streams.py`, `observe/capture.py:240 build_symbol_frame`, `observe/builder.py:60`, `infra/market_data.py·endpoints.py`
- 국면·점수: `observe/conditions.py·market_view.py·risk_score.py·macro_alignment.py`, `strategy/requirements.py·confluence.py·registry.py`
- 시나리오: `scenario/materializer.py·blueprint.py·geometry.py·structural_stop·structure_location.py·feasibility_builder.py·edge.py·arbiter.py`, `weapons/*/manifest·detectors·evaluators·blueprint.py`
- 진입: `entry/watcher.py·trigger.py·invalidation.py·premise.py·execution_policy.py·idempotency.py`, `app/scan.py·watch.py·opportunity_gate.py·entry_service.py·entry_execution.py`
- 리스크·집행·관리·학습: `risk/engine.py·sizing.py·units.py·edge_policy.py·heat.py·liquidation.py·hazard_sizing_policy.py`, `execute/shadow.py·queue_model.py·lifecycle.py·protection.py`, `manage/service.py·classifier.py·soft_facts·flow_facts·signal_exit·barrier_facts·adds·secondary·priority·intent·stops·payoff·playbook·journal·llm.py`, `learn/ledger·attribution·calibration·counterfactual·exit_review·excursion_stats·semantic_replay.py`, `infra/kill.py·effect_store.py·decision_journal.py·scenario_store.py·config.py`, `app/loops.py·runtime.py·ticks.py·types.py`

---
*외부 수치의 보편배율·부분익절 우위·range캡 표준은 미확인으로 둔다. 내부 임계값 변경은 코드 기본값 + `# unverified initial` 표기 후 calibration 증거로만 조정한다.*
