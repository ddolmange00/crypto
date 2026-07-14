---
type: research
status: active
updated: 2026-07-04
component: observe_market
tags: [crypto, observe, market, research]
---

# 01_observe_market — 자료조사·근거

> 시장·매크로 국면 관측(regime·macro·trend-phase·BTC 앵커)의 설계 근거. 실코드·문헌·감사 findings 누적.

## regime = 소프트 prior 도리 (최우선 불변식)
- **5소비처 전수로 방향 hard-veto 없음 확인**(2026-06-22 미러 스윕 #4): `regime_side_gate`=favorability 품질점수(방향대칭), `confluence.block_long/short`=hard_block(volatility/event/stand_down/tier1=비방향 안전전용), `thesis_builder` D3 veto 폐기(verdict=journal만), `regime_policy`→tier=grade 임계만, `regime_engine_gate`=ADX×vol 엔진-class 적합성(default observe). 잔존 방향영향=confluence.score 소프트 가중뿐.
- lookahead 없음: forming-drop 기본 ON → 모든 regime 입력 closed-only. ADX/Hurst div0·NaN 가드 완비.
- 4모듈 역할 직교(중복 없음): regime.py bull/range/bear · regime_cell up_chop 라벨 · regime_classifier momentum verdict · regime_policy on/neutral/off.

## trend-range SOTA (regime_classifier 보강 근거)
- ⭐**T1 Variance Ratio(Lo-MacKinlay) + Efficiency Ratio(Kaufman)** — ADX-Hurst 2축을 4축 투표로 보강. 폐형식·~40LOC·무의존·lookahead 구조적 불가. Hurst 단기윈도우 불안정 직접 보완. → M-1 구현 완료(record-only, 2축 byte-identical).
- T2 MSM(Calvet-Fisher) — vol *forecast*(vol_state는 현재값 ATR-percentile뿐). GARCH/FIGARCH 능가·fat-tail 적합. HAR-RV와 슬롯 경쟁.
- T3 Regime Transition Matrix(MI-002) — RegimeStateStore 로깅은 있고 matrix consumer 부재. P̂[i→j] 빈도추정+confidence floor.
- TIER2: BOCD(Adams-MacKay)·HMM/HSMM 4-state(**filtered/forward-only 강제 — smoothed/Viterbi=S0 lookahead**)·Wasserstein/Signature MMD(Horvath-Issa, 계산 무거움 R4+).
- 기각: HMM→LSTM(블랙박스)·TDA persistent homology(소표본 불안정)·GARCH 단독.
- 출처: Lo-MacKinlay VR · Kaufman ER · Calvet-Fisher MSM · Adams-MacKay BOCD · Horvath-Issa arXiv:2110.11848.

## 결합 아키텍처 근거 (Observe A→A' — 01 소유축)
- **BR_eff = N/(1+(N−1)ρ̄)** (Buckle 2004) = A'의 척추. 개수 아닌 effective breadth 보상 → 상관 추세-TF 이중카운트(D2) 해법.
- G6 Macro/Cross-asset = **게이트/prior**(가법 아님): DeMiguel-Garlappi-Uppal(2009) 1/N>최적화 OOS 근거 → 그룹간 등가중 robust. regime·BTC anchor는 size_mult/demote만, 방향 veto 금지.
- G6 BTC anchor: `btc_multitf_state.py` 계산만·unwired → per-alt β/ρ + BTC multi-TF를 alt Score G6 소프트 prior로 배선(가장 싸고 high-value, 데이터 있음).
- net-R 출혈셀(SYSTEM_DIAGNOSIS n=97): up_chop −0.49R(win25%) ∪ mid_rvol −0.31R ∪ TF_mixed −0.25R ∪ funding_neg −0.36R → conviction 곱 down(soft demote, 차단 아님). 보존 포켓: LSR×funding_flat +0.01R(win55% n11).
- 인용: Grinold-Kahn IR=IC√BR · Buckle(2004) BR_eff · DeMiguel-Garlappi-Uppal(2009) · Peters 프랙탈 시장가설(HTF anchor).

## trend-phase 국면 읽기 근거 (MARKET_PHASE_READING 흡수)
- ⭐⭐ **국면→방향 핵심 = Hurst.** H>0.55=추세(추세추종) / H<0.45=레인지(역추세) / 0.45~0.55=관망. **High ADX + Low Hurst = 추세소진 정량시그니처** = 초입(ADX↑Hurst↑) vs 끝물(ADX↑Hurst↓) 구분.
- 접지 검증(0-A): `classify_trend_range`(regime_classifier.py:127)가 dict `{trend_range, adx, hurst, vr, er, trend_range_4ax}` 반환 — 신규 계산 0. 소진 = `adx > _ADX_TREND(25)` AND `hurst < _HURST_RANGE(0.45)`. 초입 = `adx>25 AND hurst>0.55`.
- SOTA 1:1 대응: Wyckoff 4국면 ↔ regime_cell stage · CHoCH→BOS ↔ trend_reversal.py · 끝물(RSI<30+climax+다이버전스+panic wick) ↔ detect_capitulation_breakdown+divergence+volume_analysis. on-chain MVRV/NUPL=BTC 멀티위크 전용(intraday 부적합→daily_bias 매크로만).
- ⚠️ 캘리브레이션 교훈(S1): 크루드 RSI oversold/overbought override는 추세장 RSI 상시극단으로 역효과(강상승→distribution 오분류) → 기각. bottoming은 확정 bullish CHoCH 필수(낙하칼 76.9% 회피).

## 미해결·후속
- BTC anchor 배선(G6) 데이터 이미 있음 → observe-safe 즉시 가능.
- vol forecast(MSM/HAR-RV)·transition matrix(MI-002) = 데이터/codex 게이트 후속.
- 수치 = 문헌 prior(H 0.45/0.55·ADX 20/25·±3σ·W=120·IC₀=0.03·ρ̄ 0.8/0.1), 동결 아님 — emit-raw→forward-IC→재가중(0-A).
- 검증 한계: 2026-06-22 F-clean/M-1은 Codex 다운으로 자급검증(모델-독립 아님). observe S2/S3라 S0 위험 없음.
