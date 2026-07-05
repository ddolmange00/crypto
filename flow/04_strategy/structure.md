---
type: design
status: active
updated: 2026-07-04
component: strategy
tags: [crypto, strategy, bundle, regime, engine-roster, restructure]
---

# 04_strategy — 구조도

> 국면별 매매 레시피 라이브러리(상류) — 시나리오(05)에 재료(엔진셋+조건+파라미터)를 공급하는 **전략 번들층**. 10-컴포넌트 재편(마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`)의 04번. 이 파일 = 최종 형태 권위(plan=계획, research=근거). 실체 SSOT = `config/strategies.py` + 본 파일 §2(계약)·research.md(발화 3모드) — 원본 설계서(189줄)는 git `e67614a^:flow/STRATEGY_LAYER_DESIGN.md` 아카이브(골격 흡수 완료 2026-07-05 P0-1b).

## 1. 역할 (답하는 유일 질문)
"지금 이 국면에서 어떤 매매 레시피(상호배타 전략)를 쓰고, 그 전략은 어떤 엔진셋·진입조건·사이징·관리 파라미터를 쓰는가?" — **레시피 선택만.** 방향 판단(setup 소유)·좌표 계산(03)·발주(07)는 하지 않는다. 전략은 **참고 의견 생산자(번들 정책)**지 주문 엔진이 아니다. 주문은 항상 `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 단일경로.

## 2. 입출력 계약
- 입력: 국면(trend_phase 8라벨 × macro on/neutral/off × vol_state calm~panic) — 상류 = 01_observe_market. + 신호 엔진 후보(logical name·side·scenario_type) — 05가 조립.
- 출력: `StrategySpec` 번들(engines·regime_condition·trade_style·entry_condition·gate_overrides·sizing_policy·manage_policy·fire·state·priority) + 발화 귀속(`strategy_id`·`fire_mode` E/S/R).
- 생산자→소비자: `config/strategies.py resolve_signal_owner(engine, ctx, entry_ctx)` → scan resolve(`engine_profile.py:1429` enqueue 태깅) → `pipeline._fire` 재판정 → executor `_initial_entry_gates`(grade·max_concurrent·gate_overrides 소비) → journal/rollup(10). 태그는 OrderRequest/Position seam(`executor.py:933`)으로 영속.

## 3. 결정 기준
- 국면→상호배타 전략 매핑(겹침 0): `regime_condition` + `engines` + `scenario_type` 조합으로 상호배타 성립. 복수 소속 시 `priority` tie-break(A 60 > S 58 > B 55 > Z 40 > R 10).
- 발화 3모드(§1.5 SSOT): **E-fire**(엔진 1개 트리거·전략 소유) / **S-fire**(전략 K-of-N 합의, S7 잔여) / **R-fire**(무소속 → 전략R scout 0.25× 흡수).
- 정비 lifecycle: `state=ACTIVE` default. `DISABLED_MAINTENANCE`=성과부진/업그레이드 중 *일시* OFF(승격게이트 아님). 엔진 정비 OFF = 전 전략에서 제외(엔진=부품).

## 4. 하위 모듈 (최종 형태)
- 전략 레지스트리 SSOT — `config/strategies.py`(StrategySpec + 로스터 A/B/S_swing/S_scalp/Z/R + 판정기 `regime_condition_met`/`entry_condition_met`/`resolve_signal_owner`)
- 엔진 로스터/등록 — engine_roster(NAME SSOT) · engine_registry(lifecycle filter free-func) · engine_lifecycle(ACTIVE/DISABLED_MAINTENANCE/EXPERIMENTAL/AUTO_SUPPRESSED)
- 프리셋 선택 — regime_preset_selector(국면→엔진 프리셋, 전략 engines 필드로 흡수 목표)
- 엔진 프로필/적격성 — engine_profile(per-engine 측정·conviction·`_carry`) · engine_eligibility(엔진×조건 net-R 포켓)
- 정책 resolve(걸침) — tier_policy_resolver(entry_score_min·add-on·AI 권한)

## 5. 현재 구현 파일 매핑 (조사 근거 = 마스터맵 §2 04, engine 7파일 + 실체 config)
| 파일 | 역할 | 태그 |
|---|---|---|
| `config/strategies.py` | **전략 번들 레지스트리 SSOT**(실체) — StrategySpec + 로스터 6 + 판정기 | 마스터맵 "실체=config/strategies.py" |
| `engine/decide/signal/engine_registry.py` | lifecycle filter free-func(active_subset/partition_shadow, bot+main 공유). EngineRegistry 클래스=test-only dead | [shim 잔재] `@register_engine` 미구현 |
| `engine/decide/signal/engine_roster.py` | 라이브 엔진 NAME roster SSOT(main scan + WS fast-path union) — 의미맵 coverage 기준 | |
| `engine/decide/signal/engine_lifecycle.py` | 엔진 정비 lifecycle 영속 store(ACTIVE/DISABLED_MAINTENANCE/EXPERIMENTAL/AUTO_SUPPRESSED) | |
| `engine/decide/signal/engine_profile.py` | per-engine 측정/conviction + build_entry_decision + `_carry`(태깅 지점 :1429) | [걸침 02_observe·10_learn] |
| `engine/decide/signal/regime_preset_selector.py` | risk_regime(ON/OFF/NEUTRAL) → 엔진 프리셋 정책(macro_regime_provider SSOT 소비) | |
| `engine/infra/policy/tier_policy_resolver.py` | entry_score_min·add-on·AI 권한 tier-aware resolve(strategy gate_overrides 경유) | [걸침 07_entry·09_manage] |
| `engine/observe/analysis/engine_eligibility.py` | 엔진×조건 net-R eligibility(포켓 보존 — Kelly 앞단 별도층) | [걸침 02_observe·10_learn] |

**전략 로스터(config/strategies.py 실측 6):** A_pullback_swing(순추세 눌림 swing, engines=TrendPullback/FibonacciPullback/SupportDipLong/VWAPReclaim, regime alignment) · B_breakout_day(돌파 day, engines=_BREAKOUT_RETEST 10종, markup/bottoming/markdown 초입) · S_sweep_reversal_swing(구조적 스윕반전, WyckoffSpring/UTAD/HTFSwingFailure) · S_sweep_reversal_scalp(청산 스윕반등, LiquidationRecover/Tier1LiquidationReentry) · Z_counter_extreme_fade(극단페이드, FearGreed/LSR/MaxPain, **DISABLED_MAINTENANCE** paper −12R) · R_research(catchall, engines=∅, scout_only 0.25×, is_catchall).

## 6. 개편 방향
- **핵심 = 전략→시나리오 상류화(engines 실소유).** 현재는 전략이 최하류에서 사후 오버레이 태깅(enqueue carry + fire 재판정)만 — 목표는 전략이 활성 엔진셋을 소유해 05가 그 재료로 시나리오를 조립(완성위상 6단계 = STRATEGY_LAYER_DESIGN §0.5).
- 상호배타 국면 매핑: 국면→상호배타 전략(겹침 0) 판정을 regime_preset_selector 일반화로 흡수(preset을 전략 engines 필드로 흡수).
- env 플래그 신설 금지: 전략 파라미터는 전부 StrategySpec 필드. 롤백 = 레지스트리 비우기(§6 parity = 현행 preset 경로와 byte-identical).
- S-fire 합성발화(S7): multi_tf_confluence 4-TF 합의 로직을 전략 K-of-N으로 일반화(엔진 단독발화 소멸이 종점).

## 7. 연결
- 상류: 01_observe_market(국면·soft prior) · 02_observe_symbol(심볼 상태) · 03_levels(좌표는 05가 참조)
- 하류: 05_scenario(전략이 시나리오 생성 유도 — 목표) · 07_entry(gate_overrides·max_concurrent·grade 소비) · 08_risk(kelly_fraction override) · 09_manage(manage_policy — S6 defer) · 10_learn(by_strategy rollup 귀속)
- **⚠️ latent_coupling 주의(PRINCIPLES §3-J):**
  - **선언 ≠ 실권한(근본 결함).** 전략층은 선언은 하나 실권한이 3곳에서 빔: ① engines 미소유(엔진이 사실상 단독 발화 권위 — §1.5가 E/S/R-fire로 교정 중, S-fire=S7 잔여) ② gate 14키 중 grade_min 등 일부만 라이브 소비 ③ manage_policy(resolve_tp_policy) 소비처 0(dead — position_monitor 산개). **"전략이 최하류 사후 태그(현재)→상류 생성자(목표)" 방향 역전이 미완 — engines 실소유 전까지 선언은 실권한이 아니다.**
  - 급소 = OrderRequest seam(`executor.py:933`): strategy_id/fire_mode 태그 2줄이 max_concurrent 캡·S5 by_strategy·leg2 태그·재시작 영속을 동시 해결(S4가 뚫음, leg2 무태깅만 defer).
  - `engine_profile`/`engine_eligibility`는 물리적으로 observe/learn에 거주 → 소유 경계를 문서로 명확히(전략 정책=04, 측정·학습 소비=02/10).
  - `tier_policy_resolver`는 entry(07)·manage(09)에 걸침 — 주 소속 04(정책 resolve), 실배선은 개편 슬라이스에서 결정.
