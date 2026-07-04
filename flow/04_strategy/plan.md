---
type: design
status: active
updated: 2026-07-04
component: strategy
tags: [crypto, strategy, plan]
---

# 04_strategy — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적). SSOT = `flow/STRATEGY_LAYER_DESIGN.md`(§0.5 완성위상 · §1 계약 · §1.5 발화 3모드 · §5 슬라이스).

## 개편 슬라이스 (STRATEGY_LAYER_DESIGN §5 skeleton-first — S1~S4 완료, S5~S7 잔여)
1. ✅ **S1** — `config/strategies.py` StrategySpec + 레지스트리 + 전략 A/B/S_swing/S_scalp/Z/R 선언(코드만, 소비자 0 = 무해).
2. ✅ **S2** — scan 단계 전략 resolve(활성 전략 engines 합집합 필터 + `signal.strategy_id` 태깅 + E-fire 소속판정 · R-fire 무소속 라우팅, scan.py:226-247 일반화, preset 흡수).
3. ✅ **S3** — regime_condition 소비(전략별 적용조건 판정 — 역국면 dip A→R 강등, HARD_SL −49.5R 직격 봉합). 소유권 강등 방식(신호 미살상, scout 흡수). fire-time fresh 재판정 + 증거 기반 한정(F1 무증거 승격 차단).
4. ✅ **S4** — gate_overrides/sizing/manage 주입(threshold_resolver strategy 계층 env>strategy>학습>YAML) + EntryCond 소비 + max_concurrent 캡 + kelly override + leverage C행 + OrderRequest/Position strategy 태그 영속.
5. ⬜ **S5** — 귀속 배선: carry→journal→rollup by_strategy(전략별 성적표 = 정비 on/off 근거). **← 다음 세션 시작점**(완성위상 2단계).
6. ⬜ **S6** — 정비 lifecycle 전략 단위 ACTIVE/DISABLED_MAINTENANCE 전환 + 전략별 성적표 + /positions 표기. manage 훅(resolve_tp_policy → position_monitor 실배선).
7. ⬜ **S7** — S-fire 합성발화(전략 엔진셋 K-of-N 합의 평가기 = multi_tf_confluence 일반화, K/N/윈도우=spec 필드).

## 완성위상 (STRATEGY_LAYER_DESIGN §0.5 — 순서 고정)
seam 태그 영속(✅S4) → **by_strategy rollup(S5, 다음)** → manage 훅(S6 일부) → lifecycle 영속+/positions(S6) → 국면 SSOT 단일화(trend_phase 소비 경로 일원화) → engines 실소유(S7 S-fire K-of-N, 엔진 단독발화 소멸).

## defer 잔여 (S4 실증 근거)
- **seq_modes 소비 보류** — executor seq 게이트는 fire-time QUEUE_PULLBACK을 *차단* 모드로 취급(scenario 큐 자체가 pullback 대기). 전략A(QUEUE_PULLBACK만)를 allowlist 소비하면 E-fire 전멸 → 소비지점 재정의(birth-time SEQ 분류 태깅) 필요 = 대표님 확인. 현재 seq_mode=None(통과).
- **manage_policy 해석 보류** — resolve_tp_policy 소비처 0(dead), 실제 관리는 position_monitor 산개. Position.strategy_id carry로 토대만, 프로파일 훅 배선은 S6.
- leg2 무태깅 — OrderRequest seam은 birth 태그만 carry, leg2 재발주 태그 관통이 S5 잔여.

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `flow/STRATEGY_LAYER_DESIGN.md` — **최상위 SSOT**(계약·발화 3모드·완성위상·S3/S4 상세 구현계획). structure.md §5.5/§5.6로 distill, 원본 유지.
- `flow/decide/signal/DIRECTION_LOGIC_REDESIGN.md`(locked) — 방향=setup 주도, regime hard-veto→soft 전환. 전략층은 이 도리 위에 얹음(방향 veto 금지, 국면은 소유권·사이징만 조절).
- `flow/decide/signal/SIGNAL_SCENARIO_REDESIGN.md`(C-1~C-7 캠페인 SSOT) — 엔진 합의 결합 IR=IC√N_eff, folklore 차단, EngineRegistry 통합(C-6=roster SSOT). 04(엔진 로스터/등록/lifecycle) + 05(합의 결합) 공유.
- `flow/decide/signal/plan.md`·`research.md` — ②차트패턴/방향 C-캠페인 이력 + 미러스윕 #5 감사(S0/S1=0) + SOTA. 엔진 로스터/eligibility 부분 04로 distill.
