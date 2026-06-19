# 세션 결과 — R4 레짐 정교화 ② macro regime 히스테리시스 (2026-06-11)

> 주인님 지시: "R4 진행하자." 봇 PID 56770(paper). 회귀 4502 PASS.

## 1. 스코핑 워크플로 (wma6p2fqa, 4 에이전트) — 실결함 검증 후 선정
grading claim(이중 피드·btc_fast_sl 사장)을 곧이곧대로 안 하고 **실제 결함 여부부터 검증**:
- **①이중 regime 피드 = real S2지만 defer**: engine=macro 5min(macro_regime_provider) vs grade/risk-cap=daily verdict(_grade_regime, executor.py:255→regime_policy). **단** un-instrumented(divergence 미계측) + regime_from_bias_verdict=백테 parity SSOT(simulator.py:776) 주의 + daily cadence 가 의도적일 수 ↑ → observe-journal 먼저(needs_data).
- **③전환 방어체인 = defer + 일부 오탐**: Claim1(regime_changed 생산자 부재→btc_fast_sl 사장)=real S2지만 `CRYPTO_BTC_FAST_SL_ENABLED` default-OFF·BTC전용·tp1전 한정 → **현 실손해 0**(잠재 보호 누락, enforce 성격). Claim2(reverse_exit min_score long-bias 비대칭)=**오탐** — reverse_exit.py:122 `score_val < min_score()` new_side 무관 대칭 적용 확인(short→long 테스트 존재). **수정 금지(busywork on non-defect)**.
- **②히스테리시스 = PICK**: 유일한 ready_now + small + real defect + 기존 테스트된 fix component.

## 2. ② 구현 (커밋 cd04b92, observe-first)
**근본**: 원시 `_classify_risk_regime`(macro_bias.py:151-176)이 hard-threshold(VIX≥25·SPX≤-1%)라 입력
경계진동 시 OFF↔NEUTRAL↔ON whipsaw → preset(regime_preset_selector)·threshold cell(threshold_resolver)
인접 스캔마다 교란. 15m dwell `RegimeStateStore`(engine/infra/state/regime_state.py)는 repo 에 있으나 **학습
라벨(regime_cell, 행동무관)에만 배선** = 결정경로 미사용.
**수정**: macro_regime_provider.get_macro_regime 에 dwell 배선.
- `CRYPTO_MACRO_REGIME_HYSTERESIS_MIN`(분, default 0=OFF=byte-identical). >0 이면 dwell 내 반대 flip 보류.
- dwell=wall-clock(`_utc_now`), 캐시 TTL=monotonic — **의도적 분리(시계 desync 차단)**.
- degraded/error/disabled = dwell·전이 우회(데이터 outage 가 dwell 오염 방지). store 실패=원시 fail-soft.
- **observe(항상, byte-identical)**: emit 라벨 전이 시 logger `macro_regime_transition from=X to=Y raw=Z
  hyst=Nm` → flip-rate cohort. `scripts/analyze_macro_regime_transitions.py`(전이 파싱 + dwell 억제 시뮬).

## 3. 검증
- **Codex review(xhigh, gate_policy/regime) accepted S0/S1=0**: no-op(flag=0 byte-identical·store 미생성)·
  TTL×dwell 무혼합·degraded 우회·masking bound=dwell window(kill_switch 직접경로 무관)·thread-safe(_LOCK)·
  consumer 동일값·fail-soft 전부 verified. **Codex S2 교정**: dwell 시뮬이 seed(INIT) 미반영→억제 과소계상
  → timeline[0]=seed 로 교정(실 store 와 정합).
- 신규 13테스트(provider 6 + analyzer 5 + ...), 회귀 **4502 passed**.
- **라이브(PID 56770)**: `macro_regime_transition from=INIT to=NEUTRAL raw=NEUTRAL hyst=0m
  reasons=options_fearful(skew=13.4)` 전이로깅 가동. flip cohort 누적 시작.

## 4. 다음
- ② enforce(HYSTERESIS_MIN>0)는 `analyze_macro_regime_transitions.py` 로 whipsaw 빈도 cohort 확인 +
  /codex-safety 후(억제율 높고 masking 허용 시).
- ① dual-feed = observe-journal(both regime 동시기록) 후 divergence 측정 → 통합 vs 의도적 분리 결정.
- R4 잔여 ③④⑤ = data-gated/enforce-성격(defer). R4 데이터-무관 항목 중 ②가 최고가치였음.
