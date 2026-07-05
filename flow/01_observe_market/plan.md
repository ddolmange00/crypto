---
type: design
status: active
updated: 2026-07-05
component: observe_market
tags: [crypto, observe, market, plan]
---

# 01_observe_market — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).

## 개편 슬라이스
1. **regime SSOT 단일화** — macro는 `macro_regime_provider` 단일 진입만 소비(scanner/signal 직접 compute_macro_bias 금지). 3개 regime 어휘 직교 유지, 소비 경로 명확화.
2. **폴리마켓 = 매크로 국면 한정** — FOMC 확률 등을 매크로 이벤트 prior로만 배선(심볼 진입 신호로 좁힘 금지).
3. **BTC 앵커 배선** — `btc_multitf_state`(계산만, unwired) → alt Score G6 소프트 prior(데이터 있음, 비용 무).
4. **trend-phase 소진축** — `classify_trend_range` 4축이 trend/range만 → trend_phase 합성층이 High-ADX+Low-Hurst 소진 명시 탐지(S1 완료분 흡수).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)

### regime (observe/regime/plan+research 흡수 — 2026-06-22 미러 스윕 #4)
- 감사 S0/S1=0. **⭐regime=소프트 prior 도리 준수 확인**(5소비처 방향 hard-veto 0). lookahead 없음(forming-drop ON).
- **F-clean**: `regime.py` `allow_long/allow_short/short_tp_mode` dead 방향-veto 프로퍼티 3개 제거(prod 소비 0) — **도리#1 회귀 방지**(미래 방향-veto 재도입 함정 제거).
- **M-1**: `regime_classifier.py` Variance Ratio + Efficiency Ratio record-only 축(SOTA T1). `classify_trend_range`에 vr/er/vr_state/er_state/trend_range_4ax(4축 strict-majority) 추가. **2축 trend_range byte-identical**(기존 소비자 무영향). Hurst 단기윈도우 불안정 보완.
- backlog: T2 MSM/HAR-RV vol forecast · T3 Regime Transition Matrix(MI-002) · TIER2 BOCD/HMM filtered(smoothed/Viterbi=S0 lookahead)/Signature-MMD · _BLOCK_REGIME_LABELS down_chop 확장(cohort 후).
- ⬆️ graded-entry §d: regime phase → style room **soft 모듈레이션**(scalp×expansion=size down, swing×accumulation=선별 강화). 방향 veto 아님 — size/선별 soft만. 상태 ⬜ P4(/codex-quant).

### MARKET_ANALYSIS_OBSERVE_REDESIGN.md 흡수 (observe_market 부분 — Observe A→A')
- **결함=합치는 방식**(무엇 계산이 아님): 수동 가산상수(D1)·상관 이중카운트(D2)·argmax 단일선택(D3)·strength-합 conviction(D4, AUC≈0.49).
- **A' 결합**: 정규화(winsor ±3σ/z/rank) → 6 직교 소스그룹(G1 Price/Trend · G2 Momentum/MeanRev · G3 Volume/Flow · G4 Positioning/Derivs · G5 Options · G6 Macro/Cross-asset) → 그룹내 denoise(shrunk-IC) → 그룹간 등가중 → Score. conviction = |Score|·√BR_eff·shrunk_IC.
- **G6 = 게이트/prior**(가법 아님): regime·BTC anchor는 Score를 *가중*(size_mult)하거나 demote, 방향 veto 절대 금지(도리#1).
- 01 소유 부분 = **G6 BTC anchor 배선**(btc_multitf_state) + **G6 trend-range 축**(ADX/VR — regime_classifier M-1 완료) + regime net-R 출혈셀(up_chop −0.49R 등 soft demote). [G1~G5 결합·zone-strength·family-confluence = 02/03/05로 분할]
- 불변식: 방향 hard-veto 금지 · 실거래차단(공개 GET/WS만) · conviction→size 배선은 AUC>0.55 전까지 OFF.

### MARKET_PHASE_READING_REDESIGN.md 흡수 (observe_market 부분)
- 문제: 봇이 trend-phase 盲目 — 하락 초입(숏자리)에 "지지=롱"(칼날 잡음), 하락 끝물(롱자리)엔 못 들어감.
- **S1 완료**: `trend_phase.py classify_trend_phase → TrendPhaseState{phase, phase_bias∈[-1,1], confidence, direction, adx, hurst, is_exhaustion, capitulation, ...}`. 부품 흡수(regime_classifier+trend_reversal+approach_character+capitulation), **신규 계산 0**, lookahead-free. MarketSnapshot.trend_phase 필드 + scan per-symbol compute+inject+log.
- ⚠️ 캘리브레이션 교훈: 크루드 RSI oversold override는 추세장 오발화 → 기각(대표님이 없애려는 기계적 RSI 딱딱게이트). capitulation은 패닉·소진 신호로만, bottoming은 확정 bullish CHoCH 필수.
- [phase→방향 routing(S2)·ladder phase-gate(S3) = 05_scenario/09_manage로 분할]

## backlog / 다음
- BTC anchor 배선(G6, 비용 무) · trend-phase 소진축 소비처 확대 · polymarket FOMC prior 배선.
- regime pkg = review_priority 인접 → order-path 소비 변경 시 2-lens(safety+quant).

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** regime=soft prior·방향 hard-veto 금지 도리가 적대 렌즈로 재확인(방향 veto 0). 기존 4슬라이스 유효, 재설계 불요.
- **배정**: F10 funnel 상류 계측(로드맵 P5-4) — score_funnel 이 후보선정 *이전*(macro override·shadow filter) 미계측 → 이 구간 차단도 funnel 에 잡히게 확장. conviction AUC 재측정(G5)은 fill cohort 후 Stage-2 유지(변경 없음).
- **모델 티어**: 슬라이스 1~4 구현 = Opus · funnel 계측 확장 = Sonnet~Opus.
