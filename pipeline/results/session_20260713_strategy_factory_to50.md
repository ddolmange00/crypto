---
type: session_result
date: 2026-07-13
campaign: 전략 팩토리 — 전략 로스터 7→50 (대표님 "루프로 전략 50개까지")
status: in-progress (batch loop)
---

# 전략 팩토리 — 전략(StrategySpec) 로스터 7→50

> **엔진 ≠ 전략.** 엔진=개별 신호기(56 라이브). 전략=`{엔진셋+국면조건+진입/사이징/관리 정책+발화모드}` 번들
> (`trade/strategy/strategies.py`). 착수 시 전략 **7개**(활성 6+정비 Z 1). 대표님 "전략 50개까지 만들어봐".

## 착수 지형 (실측)
- 라이브 엔진 56 · 전략소속 20 · **무소속 36**(→ R_research catchall scout 0.25×로만 발화 = 무기고 64% 방치).
- 팔레트 = 35 자유 엔진(무소속 36 − **TrendInitiation** = `test_engine_roster` 가 전략소속 금지: 데이터 선행 defer).
- 배선 지점 = strategies.py `STRATEGIES` dict 1곳(엔진 8지점 배선과 달리 전략은 spec 선언만) + `test_strategy_registry`.

## 설계 원칙 (품질 게이트 — 맨몸 승격 금지)
1. 각 신규 전략 = 엔진 + **full-grade 승격을 정당화하는 regime/entry 조건**(payoff<1 증폭 방지 · regime 게이팅이 EV 방어).
2. style-match: strategy.trade_style = 엔진 emit style(§3-J latent coupling 방지). 멀티스타일 엔진은 명시.
3. ownership 파티션: 각 엔진 1 소유자(중복 시 regime 상호배타로 분리) — resolve_signal_owner 충돌 0.
4. 배치마다 `validate_registry`+`test_strategy_registry`+전체 pytest + 2-lens REFUTE(strategy=review_priority) + 커밋.
5. 변경은 봇 재시작 전까지 inert(라이브 무영향) — 배치 후 재시작 시점은 대표님 판정.

## 엔진 팔레트 (thesis × emit style)
| thesis | 엔진(style) |
|---|---|
| TREND_PULLBACK | CVDDivergence(sw)·ElliottWave(sw)·MTFConfluenceSwing(sw)·Day15m(day)·Breakdown(sc/sw) |
| BREAKOUT | MomentumBurst(sc)·VolatilityContraction(sc)·Day5m(day)·FundingFlow(sc)·CrowdedSqueeze(sc)·LiquidityGap(sc)·Scalp1m(sc)·Scalp1mAlma(sc) + 차트 DoubleTop·HeadAndShoulders·RisingWedge·DescendingTriangle·BearFlag(전부 sw) |
| RANGE_REVERSAL | KeltnerRSI·VWAPBandReversion·BasisExtremeFade·SpotPerpCVD·CrowdFade·FundingContrarian·LongShortRatioExtreme·LongShortRatioFlatFunding·Tier1FundingCliff·Tier1OBIExtreme·MaxPainPin(전부 sc)·FearGreedExtreme(sw) |
| SUPPORT_BOUNCE | FVGSignal(day)·NakedPOCRevisit(sc)·TrendlineBounce(day)·Scalp3m(sc) |
| LIQUIDITY_SWEEP | AlBrooks2ndEntry |

## 배치 계획
- **B1 추세지속+reclaim (8)** — A2 CVD·A3 Elliott·A4 MTF·A5 Day15m / L1 FVG·L2 NakedPOC·L3 Trendline·L4 Scalp3m
- **B2 돌파·모멘텀 (7)** — MomentumBurst·VolContraction·Day5m·FundingFlow·CrowdedSqueeze·LiquidityGap·Scalp1m류
- **B3 차트 반전/이탈 (2~4)** — 하락반전(DoubleTop·HnS·RisingWedge) / 하락지속(DescTriangle·BearFlag)
- **B4 레인지 fade (6)** — band(Keltner·VWAP)·basis/CVD·crowd·funding·LSR·micro(Tier1)
- **B5 옵션·포지셔닝 + Z 부활 (2~3)** — MaxPain pin·FearGreed(regime 결합 부활)
- **B6 스윕 + 컨센서스 S-fire (나머지)** — AlBrooks / k_of_n 합의 번들(S7 fire 경로 확인 후 — latent coupling 주의)

> S-fire 주의: `resolve_signal_owner`(E-fire)는 `fire.k_of_n` 을 무시 → S-fire 전략이 단일 E-fire 소유를
> 부정확하게 가로챌 위험(§3-J). B6 착수 전 S7 소비 경로 실측 필수.

## 진행 로그
- **B1~B5 구현 완료 (2026-07-13): 전략 로스터 7→32** (25 신규, 활성 31). 엔진 52/56 소속(무소속 4 =
  Z 엔진 3 전용부활 defer + TrendInitiation roster 금지). validate_registry CLEAN · **전체 pytest EXIT=0**
  (test_strategy_registry/test_engine_roster/test_trendline_bounce 3건 예상 갱신: 신규 소속 엔진의 "무소속→R"
  핀 → 신 소유자로 교정).
- **2-lens REFUTE (safety-auditor + quant-reviewer) — S0/S1 = 0.** 선언층이라 실거래·kill_switch·심볼제한
  무영향, 봇 재시작 전 inert, 포트폴리오 caps 정상 바인딩. 단 **full-grade 승격 전제에 S2 구멍 다수**:
  - S2-1(accepted) RangeBundle 상관할인 합성 vs RF1-6 개별 full-leverage 승격 = 레버#4 무력화·번들 선점.
  - S2-2(accepted) C1·SW1 = regime+entry 게이트 0 = 맨몸 full 승격(캠페인 원칙1 위반).
  - S2-5(accepted, 수정완료) BM3 Day5m flip 엔진에 alignment=True self-gate → vol 게이팅으로 교체.
  - S2-4(accepted) `_SHORT_COUNTER_PHASES` 가 capitulation 제외 → A6/C2 숏이 패닉 바닥 full 숏(스퀴즈 위험).
  - S2-7/safety-S2(accepted) `regime_condition_met` fail-open → trend_phase 관측결손 시 ~12 전략 동시 무게이팅 full.
  - REJECTED(유효 반증): priority tie-break(엔진 disjoint=소유자≤1) · S0 없음 · catchall 무결.
- **핵심 판정 필요(대표님)**: (a) **위험 posture** — 신규 25 full-grade now vs scout-gated-until-proven(권장:
  S2-1/2/7 클러스터 일괄 해소 + payoff<1 증폭 회피 + 측정우선 도리, 사이징 사실상 현상유지). (b) **50 도달 경로**
  — 현 팔레트(35 자유엔진)에서 클린 전략 상한 ~35(32+Z부활 3). +18 은 S7 S-fire 합의(미구현 feature) 또는
  net-new 엔진(GEX) 신설 필요 — 패딩(combo-split/regime-variant)은 via-negativa 위반이라 비권장.
- **미구현 확인**: S7 S-fire(`fire.k_of_n`)를 소비하는 코드 0 → 컨센서스 전략은 S7 feature 선행 필수.

## 대표님 판정 (2026-07-13)
- **posture = 전부 full-grade**(scout 반려). S2-1/2-2/2-4/2-7 는 forward-EV 관찰 대상으로 문서화(차단 아님).
  BM3(S2-5)만 코드 수정(alignment→vol 게이팅, flip 엔진 self-gate 제거).
- **50 경로 = 새 엔진 신설(GEX 등)로 재료 확보**. 패딩 비채택. 엔진 신설 → 각각 전략화 → 자연 증가.

## 다음 반복 = GEX 엔진 신설 (feasibility 확정)
- **데이터 재사용**: `trade/observe/scanner/deribit_skew_client.py`(max_pain 이 사용, BTC/ETH 공개 무키)가
  `get_book_summary_by_currency?kind=option` 로 per-strike OI + mark_iv 이미 fetch. → **BS 닫힌형 감마**
  (γ=N'(d1)/(S·σ·√T))로 per-strike 감마 계산 → net GEX=Σcalls(γ·OI)−Σputs(γ·OI). **추가 API 0**.
- **빌드 슬라이스**: ① deribit client `get_gex()` 확장(BS 감마·net GEX·flip point) ② GEX 엔진
  (만기근접 + net GEX<0 + 가격 극단 → V-반전 fade, cycle1 CONFIRMED "net gamma<0 최강") ③ 8지점 배선
  (researcher 템플릿 = ac3d29 산출) ④ 단위테스트 ⑤ 2-lens(signal-side, net-new 알파라 적대검증 필수)
  ⑥ 전략 owning GEX(예: O-family, 만기·저vol 게이팅) → 로스터 33.
- 이후 반복: 청산소진 반전(기존 observer 확장), 추가 net-new 후보 조사 → 각 엔진+전략 → 50 수렴.

## GEX 엔진 반복 — 구현 완료 (2026-07-13, 로스터 33/50 · 엔진 57)
- **외부 이중트랙 조사 → cycle1 "확정 알파" 프레이밍 정정**: FRL 2026(유의) ↔ Lachowicz SSRN(무의미)
  = **양론**. 크립토 딜러 부호 자주 뒤집힘(하드코딩 시 알파 정반대). "net GEX<0→반전"은 부정확
  (음감마=만기前 momentum, 반전=만기 해소 後). fee후 순-EV 미확정. → **대표님 판정: FRL 엔진 + scout 측정.**
- **대표님 추가 지시: 부호 하드코딩 말고 실시간 유동적으로** → taker-flow 딜러추정(Glassnode식) 구현.
- **구현(6 슬라이스, MaxPainPin 클론 + 2 신규)**:
  1. `deribit_skew_client.py`: `_bs_gamma`(N'(d1)/Sσ√T, T하한) + `GammaExposureResult` + `get_gex`/
     `_compute_gex`/`_dealer_flow_by_strike`(taker buy→딜러short −amt, shrinkage `eff=(prior·k+nf)/(k+vv)`)/
     `_gamma_flip`(±20% 격자 보간). **Deribit inverse mult=1**. 부호=flow 유동추정(prior와 shrinkage).
  2. `setup_primitives.py`: `gex_reversal_conditions`(expiry_proximity·atm_oi_concentration·displacement).
  3. `gex_reversal_signal.py`: 발화 = net GEX<0 + 만기≤1d + high ATM OI + sign_source≠prior + 만기창 변위
     ≥0.5% → 변위 fade + 반전캔들(R4 momentum 방어) + non-panic. BTC/ETH.
  4. 8지점 배선(registry spec/label/desc·thesis RANGE_REVERSAL·sl_basis combined:swing+atr·profile EXEMPT+
     measurement·roster 56→57·confluence options·mr_engines·known_engines).
  5. 단위테스트 14건(BS감마·conditions·발화게이트 전수·등록) PASS.
  6. 전략 `R_gex_reversal_scalp`(scout_only, 양론 알파 캡) → GEXReversal E-fire 소유.
- **라이브 실측(§7-8④)**: BTC net_gex −1.87e6(negative)·ETH +6.1e4(positive) 통화별 분별 ✓ · ATM감마>OTM ✓
  · sign_source=blend/flow n=1000 = **유동부호 작동** ✓.
- **미확정(load-bearing 금지)**: 알파 실재(양론, forward만 판정) · fee후 순-EV · R4 만기 timing(전 momentum vs 후
  반전) · flow≈standing OI 근사 · 파라미터(EXPIRY_MAX 1.0·MIN_DISP 0.5%·prior_k 50 = shrinkage prior).
- **2-lens 검수(quant + onchain) — S0/S1 = 0(비차단)**:
  - quant(공식·부호·lookahead 재계산): BS감마·GEX스케일·`|eff|≤1` 증명·prior부호·**taker-flow 부호방향·
    lookahead 전부 정확**(양방향). "공식/부호 틀림·lookahead" 가설 반증. → **S2 accepted: cross-expiry
    flow 오염**(strike 키잉이 타 만기 체결 혼입) → **수정: instrument_name 키(만기 스코프)**.
  - onchain(해석 타당성): 부호 유동추정·scout캡·non-panic 실배선 확인. **F1(S2, 최우선): 만기 1일전
    발화=momentum 증폭 구간 knife-catch 위험**(반전캔들 게이트가 필요조건이나 충분치 불명 — pre vs
    post-expiry timing = FRL 방법론 미확보로 uncertain) · **F3(S2): `!=prior`가 prior-dominated blend
    통과** → **수정: sign_source 임계 강화(flow<25% prior무게=prior)**. F5: scout>record-only 타당(fill
    경제성=fee-drag 측정 필수), 단 venue=paper 확인·저파워(조기 WR 과신 금지).
  - **수정 후 라이브 실증**: cross-expiry 수정이 **실버그 노출** — BTC 이제 src=prior(nearest-만기 flow
    실제 얇음, 기존 blend=오염)→ 엔진 올바르게 **skip**(하드코딩 prior 부호 발화 안 함), ETH src=flow(진짜
    nearest flow)로 신뢰. 정확히 의도대로. 엔진 테스트 14건 유지.
- **잔여 forward-측정 질문(scout로 판정, 코드 아닌 데이터)**: ①F1 pre/post-expiry timing(#1) ②알파 실재
  (FRL↔Lachowicz 양론) ③fee후 순-EV ④flow≈standing OI 근사 정확도 ⑤저파워(BTC/ETH만·다중게이트).
- **다음**: 로스터 33/50 → 추가 net-new 엔진 반복(청산소진 반전 등) 또는 대표님 방향.
