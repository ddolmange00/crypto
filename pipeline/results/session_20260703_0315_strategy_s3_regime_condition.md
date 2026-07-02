# Session 2026-07-03 03:15 — 전략층 S3: regime_condition 소비 (+ fire 경로 phase-blind 근본 봉합)

> 목표(PHASE_STATUS §1-C): S3 regime_condition 소비 — 전략A alignment(역국면 dip 차단, HARD_SL −49.5R 직격),
> TrendPhase S2 소비와 합류. 첫 행동변화 슬라이스 = review_priority 최중검수.
> 설계 SSOT = `flow/STRATEGY_LAYER_DESIGN.md` §5.5 (자료조사·구현계획·검수 보완 반영 누적).
> 선행: 전 세션 미커밋 135파일 → 커밋 `36bdbac`(지침스택 감사 3차) + `dc11691`(P0+플래그ON+S1/S2).

## [원인]
- 지배 실패모드 = 역국면 dip 진입 HARD_SL −49.5R(냉정진단, paper n=178). 전략 번들층 S1/S2 로
  StrategySpec·태깅은 있었으나 **regime_condition 이 소비되지 않아** 전략A 가 국면 무관 풀사이즈 발화.
- 구현 중 검수로 추가 확증된 상위 원인: **fire 경로(watcher-pass)가 trend_phase 주입 전 스냅샷을
  소비**(주입이 per-symbol 루프 하류) → 기존 S2-a(trend_phase_size)도 scenario fire 경로에선 무력
  (af529b1 write-back 은 `_last_snapshots` 소비처만 봉합, watcher-pass 로컬 리스트는 미커버).

## [수정 내용] (신규 파일 0)
1. `config/strategies.py` — `RegimeCtx`+`regime_ctx_from_snapshot`(duck-typed, engine import 0) +
   `regime_condition_met`(순수 판정기) + `resolve_signal_owner(engine, regime_ctx=None)` regime-aware 확장.
   alignment = **국면 라벨 기반 counter 셋**(long×{markdown_early,markdown_mid} / short×{markup,bottoming},
   `_PHASE_BASE_BIAS` |base|≥0.3 부호 분할 — quant 검수 S2-1 반영으로 favored-props 안 교체).
2. `engine/decide/signal/engine_profile.py` — enqueue 태깅에 ctx 전달(태생부터 국면-정직 태깅) +
   태깅 실패 warning 로그(무로그 침묵 제거, safety F5).
3. `engine/decide/scenario/pipeline.py` `_fire` — fire-time 소유권 fresh 재판정(태그 변경 시 rec 사본
   갱신 + journal `strategy_reresolve`). **증거 기반 한정**: trend_phase 결손 시 재판정 skip(birth 유지,
   safety F1 — 무증거 R→E 풀사이즈 복권 차단).
4. `engine/decide/signal/trend_pullback.py` — TradeSignal `strategy_id`/`fire_mode` 필드(default "").
5. `engine/decide/scenario/scenario_fire.py` — build_scenario_signal 이 rec 태그 carry.
6. `engine/execute/execution/executor.py` — **R-fire(strategy_id truthy) = grade 강제 C(scout)** →
   기존 grade_factor 0.25× 사슬이 사이즈 캡. allow_entry 불변(차단 아님). journal `r_fire_scout_grade`.
7. `bot_app/scan.py` — **trend_phase 주입을 watcher-pass 앞으로 호이스트**(리스트 교체), per-symbol
   루프의 구 주입 블록 제거(이중 계산 방지). fire-time 소비처(S2-a·S3)가 이 경로에서 비로소 실작동.

## [영향 범위]
- **행동변화 ①(목표)**: 역국면 dip 의 전략A 신호 = enqueue/fire 양시점에서 R-fire 강등 → scout 0.25×.
  신호는 산다(도리#1 방향 hard-veto 아님 — 귀속·등급 채널).
- **행동변화 ②(규모 大, §1.5 의도)**: 전략A/B 소속 14엔진 외 **전 엔진 시나리오 발화 = R-fire scout**.
  체결 사이즈 분포 대이동 — 대표님 판단으로 로스터 확장(S4+) 조정 가능.
- **행동변화 ③(부수 수확)**: S2-a trend_phase_size 가 scenario fire 경로에서 실작동 시작(기존 inert).
- 무접촉: kill_switch·심볼제한·mainnet 차단·주문 단일경로·SL/TP 산출. env 플래그 신설 0.
  롤백 = 레지스트리 비우기(§6 parity — 미태깅 strategy_id="" 는 grade 강제 미발동, 테스트 고정).

## [검증 결과]
- `python3 -m pytest tests/ -q` → **exit 0 전건 PASS**(~5,843+신규 20, 커밋 전후 2회).
- 변경 모듈 import 검증 OK. 신규 테스트 20종: 판정기 경계값(라벨 vs conf-스케일 회귀 포함)·소유권
  강등/승격·빈 레지스트리 parity·fire-time 재판정 5종(증거게이트 포함)·executor grade 강제 3종.
- **검수 4채널**: ① safety-reviewer(REFUTE, Fable) — S0/S1=0, F1 accepted→봉합. ② quant-reviewer(REFUTE,
  Fable) — S0=0, S2-1/S2-2 accepted→라벨 기반으로 교체, S2-5 defer(아래). ③ /deep-review order-path —
  Attack 5렌즈 S0 전부 "못 깸"(kill_switch/mainnet/parity/lookahead/frozen/coid), 'fire ctx phase-blind'
  S1 실증→호이스트 봉합. ⚠️Refute·completeness 스테이지는 세션 한도로 미완(잔여 finding 은 lead 가 실코드
  ground-truth). ④ /indie-review(deepseek-r1, 3분할) — 전부 rejected(근거 없는 일반론/환각, S0 주장 실증 0).

## [남은 위험 요소 / defer]
- **S2-5(quant, S5 선결)**: fire-time 재판정 태그가 영속 큐 rec 에 write-back 안 됨(의도: 큐 비파괴) —
  발화 태그 SSOT = journal `strategy_reresolve` + TradeSignal carry. **S5 rollup by_strategy 는 이 계약으로
  join 필수**(scenario store birth 태그만 읽으면 강등분 오귀속).
- S3-defer: `strategy_reresolve` journal 이 태그差 지속 시 fire 재시도마다 반복(분석 시 dedup) ·
  leverage 테이블 (style,"C") 행 부재 → 1x 폴백(P1a 이후 stale docstring — scout 과축소 방향, S4 sizing 때
  C 행 정식화) · 이중 축소(R scout 0.25× × trend_phase_size ≤0.3× = 최저 0.075×, 동일 국면 증거 중첩 —
  down-only 안전방향, Stage-2 cohort 로 정합) · capitulation 롱 = alignment 통과(문서화된 의도 —
  support_dip 2-state 담당).
- deep-review Refute/completeness 미완(세션 한도, 3am 리셋) — 잔여 미반증 finding 은 재실행 또는 수동
  ground-truth 로 소화 가능(핵심 2건은 본 세션에서 이미 처리).
- S3 efficacy 실측 = 봇 재시작 후 `[trend_phase]` 로그(스캔 시작부로 이동) + journal
  `strategy_reresolve`/`r_fire_scout_grade` 발화로 확인.

## 다음
- **S4**: gate_overrides/sizing_policy(전략R scout_only 정식화·leverage C 행)/manage 주입 + EntryCond 소비.
- S5 귀속(위 태그 SSOT 계약 반영) → S6 lifecycle → S7 S-fire.
