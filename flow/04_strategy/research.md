---
type: research
status: active
updated: 2026-07-04
component: strategy
tags: [crypto, strategy, research]
---

# 04_strategy — 자료조사·근거

> 전략 번들층(레시피 선택·발화 권위·정비 lifecycle)의 설계 근거. 실코드·감사·문헌 근거 누적. SSOT = `flow/STRATEGY_LAYER_DESIGN.md`.

## 왜 전략 번들층인가 (냉정진단 실측)
- CRYPTO_* 플래그 435개 중 전략성 3개(`CRYPTO_TRADING_MODE`·`active_preset`+`CRYPTO_AB_SHADOW_PRESETS`·`CRYPTO_REGIME_SWITCHING_ENABLED`) — 나머지 ~430은 부품 토글. "전략 하나 추가" 불가능 = 번들 축이 엔진셋(PRESETS) 하나뿐(조건·게이트·사이징·관리가 전역 env로 수평 분해).
- 성과 귀속에 strategy 키 부재 → 전략 단위 성적표(정비 on/off 근거) 불가. 단 (engine, regime, style) 키는 존재(`data_rollup.py:162`)라 선언적 조합이면 사후 재구성 가능.
- 채택안 = **C안: StrategySpec 선언 레지스트리 + 기존 메커니즘 주입**(A안 preset 승격=번들 미완 / B안 StrategyOpinion 전면 물질화=학습키 전면 이동 위험, 기각).

## 발화 권위 3모드 (§1.5 — 엔진 단독발화 소멸이 종점)
- **E-fire**(엔진트리거·전략소유): 전략 소속 엔진 1개 신호 → 전략이 컨텍스트 게이트·파라미터·귀속만 얹음. 현행 경로 골격 그대로.
- **S-fire**(전략합성): 전략 엔진셋 K-of-N 합의(같은 심볼·side, 동시성 윈도우 내) 충족 시 전략 자신이 발화 = multi_tf_confluence(4-TF 동시발화 등급)의 일반화. S-fire > E-fire(합의 = 더 강한 증거).
- **R-fire**(탐사): 무소속 엔진 신호 → 전략R scout 0.25× 고정 흡수(시그널 다양성 도리 — 버리지 않되 위험은 사이즈로 캡). 성적 쌓인 조합이 새 전략 후보로 승격되는 발굴 파이프.

## 국면 조건 판정 근거 (S3 — 역국면 dip 봉합)
- 냉정진단: HARD_SL −49.5R 직격 = 역국면 dip이 전략A 풀사이즈로 발화. → `regime_condition_met`이 **소유권 강등**(A→R scout)으로 차단(방향 hard-veto 아님 — 도리#1 방향=setup 보존, 신호 미살상).
- 판정 규칙: 필드 None=통과(fail-open) · alignment 실패 = 국면 라벨 기반 counter 셋(long×{markdown_early,markdown_mid}/short×{markup,bottoming}, `_PHASE_BASE_BIAS` |base|≥0.3 부호 분할 — 라벨 의미론이지 저신뢰 favored-props 아님, quant 검수 S2-1) · macro/vol 관측불가("unknown"/None)=통과.
- fire-time fresh 재판정(pipeline._fire): 큐 체류 중 국면 뒤집힌 dip이 fire 직전 강등. **증거 기반 한정**(safety F1): `trend_phase is None`(관측 결손)이면 재판정 skip — fail-open이 "birth 때 증거로 강등된 R"을 무증거로 E 풀사이즈 복권시키는 경로 차단. lookahead 없음(스냅샷 확정봉 산출물).

## 게이트/사이징/관리 주입 근거 (S4 — 실코드 조사 전건 read)
- resolver override 우선순위 = **env > strategy > 학습 > YAML/baseline**(번들 선언이 전역 학습값에 안 밀림 — 전략 계약 보존, explicit env 최우선=불변규약 1). vol_state factor는 최후 곱.
- scout 강제 일반화: `fire_mode=="R"` 하드코딩 → `spec.sizing_policy.grade_curve=="scout_only"` 소비(전략R 선언 보유 = 행동 동일 + E-fire scout_only 전략 일반화). §6 parity: strategy_id truthy 불변.
- leverage C행 정식화 = **scalp 4/day 3/swing 2**(A→B 감쇠비 평균 ≈0.72의 산술 연장 B×0.72 반올림 — 직관 신설 아님, 0-A). risk 주채널=grade_sizing 0.25×, leverage=margin/notional 축(margin-of-safety: 과소가 싸고 과대가 비쌈 → B 미만 보수).
- 전략B scenario_types 어휘 교정: 구 "breakout-retest"/"breakdown-short"는 어떤 rec scenario_type과도 매치 불가(선언 무효 버그) → `breakout_retest_long`/`support_breakdown_short`(SSOT = `decide/scenario/types.py` ST_* 실어휘).

## 검수 근거 (2-lens + deep-review, S0/S1=0)
- deep-review 보완 5건: inf/overflow 가드 · kelly env 우선 · **demote 큐 write-back**(birth 무증거 복권 봉합) · 문서. S1~S3 커밋(9c51893). S4는 working tree(2026-07-03 시점).
- ⚠️ 동일 증거 이중 축소: 역국면 A→R 강등(0.25×) 위에 S2-a trend_phase_size(≤0.3×)가 곱으로 겹침(0.075×) — 채널 구분(귀속/등급 vs 사이징)으로 의도된 down-only, Stage-2 cohort 정합 대상. kelly scout 바닥이 死나선 하한.

## SIGNAL_SCENARIO_REDESIGN 흡수 (엔진 로스터/등록 — 04 귀속분)
- **C-6 EngineRegistry 통합 = roster SSOT**(`engine_roster.py`): 진짜 갭 = 엔진 풀 둘(main scan taxonomy + WS fast-path Tier1 3종)인데 NAME roster SSOT 부재 → 의미맵 드리프트 미강제. `@register_engine` 자체등록=미구현(docstring 약속만, 연기). lifecycle 필터=이미 bot+main 공유 통합.
- 미러스윕 #5 감사(~86 엔진파일, 4그룹): **S0/S1=0**(forming-drop 이중방어·부호 전엔진 가드·공개GET 경계 clean). docstring 드리프트 3건 정정(observe-safe).
- SOTA: online engine eligibility(regret-balancing/EWMA — batch 정적 맵 → 셀별 시퀀셜 갱신, learning_loop) · consensus 페어상관 실측(ρ_cross 하드코딩 → side_corr 실측, 단 결합가중 Equal 유지=과적합 회피).

## 미해결·후속
- engines 실소유(S7) — 전략이 엔진 활성셋 소유 전까지 선언≠실권한.
- 국면 SSOT 단일화 — trend_phase 소비 경로 일원화(S/R·scenario 각자 읽는 산개 제거).
- style별 전략 파라미터 데이터 근거 = 봇 ON cohort 후 확정(0-A).
