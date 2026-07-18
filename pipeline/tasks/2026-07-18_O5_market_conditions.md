---
type: task
status: active
updated: 2026-07-18
component: 01_observe
tags: [crypto, flow_v3, stage3, slice31, O5, regime, overlay, dispatch-brief]
---

# 슬라이스 브리프 — O5: MarketConditionSet 생산자 (regime 2축 + overlay 2종)

> 실측 SSOT = researcher 산출(태스크 로그). 스펙 골격 = `01_flow_V3/01_observe/plan.md:308-337`(Slice O5 — condition spec 7항목·no-policy·숫자=typed dial). legacy = `trade/observe/regime/regime_classifier.py:127-183`(2축 합의)·`trade/observe/analysis/vol_state.py:26-147`(percentile).

## lead 판정 (준수 — 모순 시 STOP)
1. **regime = legacy `classify_trend_range` 2축 합의 이식**: 1h 캔들 — ADX(14) >25 trend/<20 range + Hurst R/S(max_lag=min(50,n//2), legacy :142-145 적응 포함) >0.55 trend/<0.45 range. 축 합의=TREND/RANGE, **불일치·중간=TRANSITION**, 산출 불능(캔들 부족·지표 None)만 **UNKNOWN**(:148-160 그대로 — UNKNOWN 남발=전 무기 침묵=매매 0 재발이므로 이 정책이 급소). ER/VR 4축은 이식 금지(후속 캘리브레이션 후보 주석).
2. **Hurst organ 신설**(`strategy/pattern_primitives.py` 가산 — legacy 수식 byte-이식 + 100봉 창 안정성 probe 주석). ADX=기존 `wilder_adx` 재사용.
3. **overlay 구현 = 2종만**: ①VOL_SHOCK — legacy vol_state 방식(ATR(14)/price percentile, 직전 100봉·current 제외 :92-147): enter percentile>85(PANIC 경계)·exit ≤70(NORMAL 경계) 비대칭 히스테리시스, 표본<20=발동 불능(overlay off+coverage 기록) ②DERIVATIVE_DISLOCATION — funding축만: enter |funding|≥0.003(legacy CRYPTO_EXTREME_FUNDING_THRESHOLD 계승)·exit ≤0.002(보수 비대칭 다이얼 주석). funding 필드 부재/INVALID=발동 불능+coverage 기록.
   **미구현 6종 사유 명시**(계약 골격·coverage telemetry만): CONTAGION=수식 1차 출처 부재(발명 금지 — 조사 후속)·DATA_DEGRADED=materializer 비-HEALTHY DEFER와 중복(via-negativa)·CASCADE/DROUGHT/EVENT/EXCHANGE=데이터 공급 불가(WS·L2·O6 미구현 — I-1b/O6 후). overlay 오탐 1건=전 심볼 DEFER이므로 최소·보수가 정책.
4. **히스테리시스 = bounded-window 순수 재유도**(디스크 store·wall-clock 금지 — naked_poc/RF3 선례): 상태(ON/OFF)·entered_at(전이 봉 close_time)·revision(창 내 전이 카운트 기반 결정론)을 입력 창에서 재계산. replay 결정론 테스트 필수(동일 입력=동일 산출).
5. **다이얼 착지 = `infra/config.py` NUMERIC_TUNING_KEYS 패턴 확장**(plan의 settings.py 신설 약속은 모듈 미존재 — 기존 SSOT 확장이 최소변경, plan 정정 주석). env 토글 신설 0(conditions는 항상 계산 — plan 명시).
6. per-symbol 산출(구현 2종+regime 입력이 전부 per-symbol) — global 성격 overlay 판정은 미구현분과 함께 이연.

## 구현
- `observe/conditions.py` 신설: `classify_market_conditions(*, candles_1h, funding: Observed|None, previous?...) -> MarketConditionSet` 순수 함수(입력 창 재유도 — previous 인자 없이 가능하면 그게 최선). evidence 튜플에 판정 근거 문자열. entered_at ≤ captured_at 계약(models.py:224) 준수.
- **no-policy arch test**(plan Task 6.2): conditions 모듈에 ALLOW/HALT/kill/사이징 어휘 부재 검증.
- spec 7항목(enter/exit threshold+duration·min evidence·missing-data result·revision rule)을 overlay별 docstring 표로.

## TDD·완료·경계
RED: 2축 합의 매트릭스(trend·range·transition·unknown 각 셀)·Hurst parity(legacy 수치 손계산 픽스처)·percentile 경계(85/70 히스테리시스 전이·비대칭)·funding 경계(0.003/0.002)·발동 불능(표본<20·필드 부재→overlay off+coverage)·replay 결정론·no-policy arch. 완료 = pytest tests/auto_trade EXIT 0·compileall·safety. execute/risk/전략층·기존 organ 무접촉(가산만). git commit 금지. 0-A STOP = legacy 수식 모호·계약 표현 불가 시.
