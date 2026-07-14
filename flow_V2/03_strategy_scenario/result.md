---
type: result
status: done
updated: 2026-07-11
component: 03_strategy_scenario
campaign: trade-rebuild Wave 2
verdict: 완료 — S0/S1=0, 슬라이스 9커밋(3b69af6~b2501b2), 봇 라이브
---

# 03_strategy_scenario 결과 — Wave 2 완료 기록

## 완료된 모습

- **전략·시나리오층이 4곳(decide/signal·decide/scenario·config·ops) 산재 → `trade/strategy/` 단일 트리로 수렴**: `strategies.py`(7전략 9셀 매트릭스·`validate_registry`) · `registry.py`(taxonomy+plug-in registry+roster 56 통합 SSOT) · `mixing.py`(신설 결합기) · `scenario/`(pipeline·queue·fire·zone_scenario, I-1~I-18) · `engines/`(53파일 물리 이주). 살아있는 설계 = `trade/strategy/DESIGN.md`.
- **구 engine/ 경로 잔존 정직화**: engines·scenario·strategies·registry 이주분은 구 경로 삭제(도리 B, 참조 0). **조립층**(engine_profile·entry_evidence·thesis_builder·grade·threshold_resolver·trade_style_policy)은 executor/risk/gate_policy 공유 소비라 **의도적 engine/ 잔류**(Wave 3+ — 전략층은 소비만).
- **수익 레버 라이브**: #2(ρ̂-shrinkage 결합기 → √N_eff 사이징 배수, S5)·#4(RangeBundle 레인지 fade 번들, S6). **#1(momentum 즉시진입)은 오프라인 게이트 STOP** — 즉시진입 절대 −EV 실측(배선 기각, 게이트 정상 작동, S8).
- **이관분 청산**: F-1(facade 엔진별 예외 격리 → fail-soft, S3) · H-7(TP2 좌표 소유권 = zone_scenario `compute_tp2` enter1 앵커, S7).
- 구 `flow/04_strategy`·`05_scenario`·`06_reactive` 은퇴(tombstone 9파일). `trade/levels/DESIGN.md:84` H-7 이관 완료 반영.

## 슬라이스 커밋

| 슬라이스 | 커밋 | 내용 | pytest |
|---|---|---|---|
| S1 | 3b69af6 | scenario 계층 이주(pipeline·queue·fire·zone_scenario) 로직 무변경 | 6320 |
| S2 | c92e354 | 전략 번들+엔진 레지스트리 이주(strategies.py·registry.py) — 구파일 4종 삭제 | 6320 |
| S3 | 86c01fa | F-1 엔진별 예외 격리(safe_evaluate) + facade handoff 슬리밍(via-negativa) | 6331 |
| S4 | e8ddf3b | 엔진 53파일 물리 이주(engines/) byte-identical + style 3엔진 STOP 등록 | (EXIT=0) |
| S5 | e2c01b2 | ⭐레버 #2 ρ̂-shrinkage 결합기 + 합의 사이즈 배수 라이브 | 6353 |
| S6 | 9aabb13 | ⭐레버 #4 RangeBundle 레인지 번들 전략 라이브(roster 56) | (EXIT=0) |
| S6+ | ec8fc09 | RangeBundle grok cross-model 검수 마감(임계 데드락 해소) | 6386 |
| S7 | 4ecc717 | ⭐H-7 TP2 소유권 좌표 SSOT 이주, enter1 앵커 통일 | 6387 |
| S8 | b2501b2 | ⭐레버 #1 즉시진입 오프라인 게이트 → STOP 확정(배선 기각) | (EXIT=0) |

## 검증 기록 (출력 실측)

- **pytest**: 최종 W2-S9 실측 `EXIT=0`, **6,387 collected**(수집 합산, `pytest tests/ --co -q`). 추이 = S1 6320 → S3 6331 → S5 6353 → S6+ 6386 → S7/S8 6387(신설 pin: mixing+consumer 31·range_bundle+mixing 60·TP2 앵커 등). 매 슬라이스 전체 스위트 EXIT=0.
- **2-lens REFUTE(safety+quant)**: S5(e2c01b2)·S6(9aabb13) commit 명시 **S0/S1=0**(LW 산식 손재계산 정합·번들 상관할인 배선). S7 거동변경은 오프라인 505-fire 불변식 전수(위반 NEW=0)로 대체.
- **grok 모델독립 검수(1회)**: S6+ RangeBundle(ec8fc09) — corr map 키 정합 finding 은 lead 실코드 검증으로 기각(동일 계보), **S0=0**.
- **오프라인 게이트(2회, 거동변경 교체 전 필수)**: ①S7 TP2 = 라이브 **505 fire** 전수 재앵커 실측 ②S8 즉시진입 = momentum 5엔진 **2,214 신호** 전수 EV.
- **S9 indie-review(모델독립, deepseek-r1-24k) ✅ 완료(2026-07-12 재개분)**: 구 런 4096 ctx 초과 → `deepseek-r1-24k`(num_ctx 24576) 파생모델로 mixing·range_bundle_signal·zone_scenario 3파일 재실행 완료. 구체 findings 3건 전건 **rejected**(실코드 대조): ①"mixing 파라미터 unbounded" → λ[0,0.9999](:106)·corr[−1,1](:163/:182)·δ[0,1](:278)·rho_prior[0,1](:376)·mult[lo≥0.01,hi≥1.0](:373-374/:393/:461) 전 클램프 실존 ②"range_bundle :222 불가능 조건" → KILL 임계(ADX>25) 참 가능, :225(ARM, ADX<20)와 이중 임계 히스테리시스 설계·거동 영향 0 ③"zone_scenario TODO 잔존·`_min_sl_PCT` 전역변수" → grep TODO/FIXME 0건·해당 식별자 비존재(환각). 나머지 일반론(입력검증·로깅 등)=비구체 기각. **S0/S1=0.**
- **S9 deep-review pass ✅ 완료(2026-07-12, S5~S8 diff 14파일·order-path·46에이전트 Attack→Refute→Completeness)**: 구 런 `wf_ba20f612-471`은 journal 실측 결과 완료 캐시 0건 → 원 args로 신규 실행. **S0=0 · CONFIRMED S1=1**(ladder-risk-cap-bypass — consensus 1.5× 부스트가 leg 분할로 per-trade cap 우회, W2-S5 자기계약 위반) **+ S2 12·S3 다수**. 보완 = 커밋 **a4194a5**(S1 cap SSOT + tp2 carry 가드 + rho_prior 단일소스 + 번들 K≥2 + 핀테스트) → quant-reviewer 사후 REFUTE(cap 식 동일성·Σleg≤cap·mult=1.0 byte-identical 검증, 후속 S2 백테 simulator None 가드 포함 봉합) → pytest 6402 EXIT=0 독립 재실행. defer 분은 아래 "S9 deep-review defer 배정" 표. **두 채널(deep+indie) S0/S1 잔존 = 0 → Wave 2 마감.**

## 반증·정정 (캠페인 규칙 2의 실증)

- **A-7 방향 반증(S7)**: research A-7 의 "enqueue 앵커 이주 → TP2 체계적으로 넓어짐" 예측을 라이브 505 fire 로 반증 — 실제 좁아짐 441/넓어짐 18/동일 46. 신 enter1 앵커 = 보수 방향 + 구 fire-mark 앵커 불변식 위반 9건 제거 + sim/라이브 앵커 통일. **교체 전 오프라인 검증이 부호 오류를 적발**(§7-8④).
- **B-4 즉시진입 반증(S8)**: research B-4·B-5 의 수익 레버 #1(momentum 즉시진입 라우팅) = 2,214 신호 전수에서 **즉시진입 절대 −EV**(Day5m −0.10R ~ Scalp1m −1.99R), E_cap 컷 근거 부재(top-bin cliff 없음). born_pct(I-1) 계약 개정 **기각** → momentum 신호 질 개선 후 재판정(알파 팩토리).

## 잔여 (Wave 2 범위 밖 — 대기·판정 등록)

- **style 3엔진**(Spring·UTAD·Elliott): scalp↔swing resolver 임계 실차이(거동 변경) — S4 STOP 게이트 적발, **오프라인 검증 슬라이스** 대기.
- **count-ladder 판정**: 선별/등급 채널(score boost·conviction tilt)을 √N_eff 로 대체할지 = **병존, 페이퍼 성적 확정 후**(sizing 채널만 실측 breadth 전환 완료).
- **S-fire K-of-N**: `FireCond.k_of_n` = 선언·검증만(발화 경로 미소비, S7 잔여) → 합성 발화 물질화 슬라이스.
- **manage_policy**: `ManageCond` = dead 계약(소비자 0) → S4 gate/sizing/manage 주입 재개 시.
- **RangeBundle 발화빈도**(ALPHA_Z 1.0)·**mixing prior**(RHO_PRIOR 0.8) = 미검증 prior, 페이퍼 섀도우 성적표로 자체 확정(env 재보정 마지막).
- **D4-b**(zstr tilt 유지/de-wire) = M3 오프라인 AUC 게이트 선행(levels 캠페인 승계). **R-4/R-5**(codec·신선도·venue) = Wave 4 / 관측 데이터 축적 후.

### S9 deep-review defer 배정 (2026-07-12, 46에이전트 pass — S1+저비용 S2/S3는 즉시 수정, 아래는 명시 배정)

| finding(S2) | 내용 | 배정 |
|---|---|---|
| leg2-duplicate-block-blended-ev | enqueue −EV 게이트가 leg2 체결 전제 blended RR로 판정하나 duplicate guard가 leg2 fire를 구조 차단 → 낙관 RR | **Wave 3**(04 E-슬라이스 thesis D2 blended 재검 + 08_risk duplicate carve-out 조율 — 백서 06 §2-4-6과 동일 뿌리) |
| leg2-standalone-after-error | leg1 fire 'error' 미revert → base 없는 leg2 단독발화 가능. **단순 revert는 기각(lead 2026-07-12)** — 예외 중 broker placed 가능성 때문에 revert=double-fill 위험이 더 큼(I-2 fire-after-save 충돌, 라이브 발생 0건·full-gate 경유라 피해=라벨 오귀속) | **Wave 3**(정공 = ENTER_1→ENTER_2 전이를 leg1 *체결 확정*에 게이트하는 상태기계 수정 — E2/M-B 재배선과 동일 배치, I-7 상호작용 검토 동반) |
| fire-inside-flock-nonreentrant | 실발주 전체가 scenario flock(비재진입) 안 — fire→enqueue 결합 시 자기 데드락 latent + WS 스레드 장기 블록 | **Wave 3 E2**(executor 절단·재배선 시 락 경계 재설계) |
| consensus-mult-upside-noop | consensus>1.0 상방이 단일경로 per-trade cap min-clamp로 전멸(감쇠 상쇄용으로만 생존) — S1 수정 후 ladder도 동일 | **Wave 3 E6**(사이징 단일 Kelly 재설계에서 fraction 채널로 흡수) + DESIGN.md 정직 기록 |
| rangebundle-consensus-double-vote(+self-count 계열) | 번들과 구성 fade 엔진이 consensus agree 집합에 이중 계상(한계정보 0 표) | **corr map 실측 축적 후**(R-5) — ρ̂가 번들↔구성원 상관 1.0 근처를 학습하면 자동 할인, 미학습 구간은 E6에서 구조 dedup 판정 |
| S3 테스트 강화 3건(full-mock false-comfort·rr1/퇴화밴드 미커버·reanchor 병합 미커버) | RangeBundle 통합 케이스 0·거부 케이스 미핀·S7 재앵커 4줄 e2e 0 | **Wave 3 E1**(이주 슬라이스 테스트 경로 갱신과 동일 배치) |
| S3 기타(trend-pullback fabricated factors·demote-writeback filled 유실·entry_plan stale link·private-symbol import·양방향 layering·lookback 검사 중첩) | 라벨/기록 정직성·latent 결합 | **Wave 3 E1/E2**(전략층 소비 코드가 trade/로 수렴하며 자연 해소되는 것 우선, 잔존분 E8 마감 배치) |

## A-C1 Phase C 확증 일반화 (2026-07-14) ✅

**목표:** breakout / own-level / retest-reclaim 공통 “확증 대기→fire” 계약 + 큐 상태 의미 표.

**구현:**
- 신설 `trade/strategy/scenario/confirm.py` — `QUEUE_STATE_MEANING` · `resolve_confirm_mode` · `evaluate_retest_reclaim` · `needs_candle_confirm`
- `queue._next_state` → confirm_mode 디스패치 (`_next_state_retest_reclaim` 일반화, ownlevel 별칭 유지)
- `ZoneScenario.confirm_mode` 필드 · breakout builder `confirm_level`+`retest_reclaim` 강제
- MR `zone_touch` 경로 byte-identical

**검증:** `pytest tests/test_scenario_confirm_a_c1.py tests/test_ownlevel_*.py tests/test_retest_reclaim_confirmed.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_scenario_contract_boundary.py -q` → **EXIT=0 (92 passed)** · `safety_invariant_check` PASS · py_compile PASS.

**다음:** A-C2 (breakout retest 경로 심화) · A-C3 (대시보드 상태 표시).

## A-C2 + A-C3 (2026-07-14) ✅

**A-C2 breakout retest 심화**
- raw `CRYPTO_ARCHETYPE_BREAKOUT_ENABLED` default OFF pin (`is_raw_breakout_default_off`)
- named `breakout_retest_long` / `support_breakdown_short` → `_apply_breakout_retest_confirm`:
  `confirm_mode=retest_reclaim` · `confirm_level=enter1` · single-leg · candles 없으면 ENTER 금지
- `CRYPTO_BREAKOUT_RETEST_PATH_ENABLED` default ON · =0 → zone_touch 롤백
- journal: `confirm_mode` / `confirm_level`

**A-C3 대시보드 (병행)**
- `_build_scenario_plan` / `_format_plan_brief`: queue_state_ko · confirm_wait · confirm_mode
- scenario_queue 병합 시 confirm_* 필드 흡수

**검증:** `pytest tests/test_scenario_breakout_retest_a_c2.py` + A-C1/queue/cohort suite EXIT=0 · safety PASS.
**Rollback:** `CRYPTO_BREAKOUT_RETEST_PATH_ENABLED=0` (retest path) · raw 는 원래 OFF.

## A-D1 전략→시나리오 의견 배선 (2026-07-14) ✅

**구현**
- `policy.resolve_strategy_opinion` · min_rr / allowed_scenario_types / manage_* helpers
- `_assemble_scenario`: strategy_min_rr · strategy_scenario_type 게이트 + manage 힌트 스탬프
- `maybe_enqueue_scenario`: carry strategy_id/fire_mode 정합
- journal: manage_tp/trail · strategy_min_rr

**교차 검증 (완료 전 필수)**
```
pytest tests/test_scenario_strategy_opinion_a_d1.py
  + test_backtest_scenario_path + test_paper_resting_persistence
  + confirm/a_c2/ownlevel/queue/cohort/b1/fire/pipeline
  + test_strategy_registry + test_zone_scenario
→ EXIT=0
safety_invariant_check PASS
```
**Rollback:** git checkout scenario/{policy,types,zone_scenario,pipeline,queue}.py (주문/.env 무변경)

## A-D2 S-fire K-of-N (2026-07-14) ✅ — **폐기 판정**

**판정:** 하드 S-fire(K-of-N 전략 합성 발화 경로) **물질화 거부 · 폐기**.

| 근거 | 내용 |
|---|---|
| 실측 | 전 전략 33종 `k_of_n=None` (선언 미사용) |
| 이론 | 하드 K 게이트 = √N_eff breadth 삭감 → IR 캡 (research B-1 · Grinold) |
| 아키텍처 | 단일 주문경로 · 전략 전용 발화기 금지 |
| 승계 | `trade.strategy.mixing.consensus_size_mult` (W2-S5 라이브 연속 배수) |

**구현:** FireCond docstring · `validate_registry` k_of_n/lookback 비-None 에러 · `S_FIRE_DISPOSITION` · tests/test_s_fire_a_d2.py

**교차 검증:** s_fire_a_d2 + strategy_registry + backtest_scenario_path + paper_resting + scenario 교차 + zone → EXIT=0 · safety PASS.

## A-E1 관리 상속 (2026-07-14) ✅

**구현:** `trade/manage/scenario_inherit.py` · fire/executor/paper/binance Position 운반 · exit_route_prior 소비.

**교차 검증:**
```
test_scenario_manage_inherit_a_e1 + coord_transport + exit_route_prior
+ A-D1/D2 + backtest_scenario_path + paper_resting
+ scenario 교차 + strategy_registry + zone + position_thesis
→ EXIT=0 · safety PASS
```
**Rollback:** git checkout manage/scenario_inherit fire base executor paper binance exit_route_prior trend_pullback

## A-F1 + A-G0 (2026-07-14) ✅

**A-F1:** `observe_schema.py` decision 스키마(archetype/style/sl_basis/planned_rr/confirm_*) · focus=Settings.symbols 6 · observe_panel 부착.
**A-G0:** `scripts/diagnostics/pipeline_paper_smoke.py` — enqueue→transition→fire→inherit + safety · S0=0.

**교차:** observe_schema + paper_smoke + Track A 교차 + dashboard_state + observe_panel → EXIT=0 · smoke CLI PASS · safety PASS.

## no_target_zone 근본진단 → 2-leg 돌파 페이퍼 ON (2026-07-15) 🔬→🟢

**계기:** "봇이 매매를 안 한다" + 대시보드 WATCH+NO PLAN. funnel 실측: enqueue(시나리오 형성) ~95% 차단, **no_target_zone 49~69% 최대병목** — 모든 엔진이 MR-retest 기하로 강제(nearest_support 요구, 강추세/돌파엔 부재). `_route_scenario_type` 라벨은 cosmetic(전부 `_build_meanreversion`). WATCH+NO PLAN=모순아님(같은 상태=시나리오 미형성, crypto_dashboard_state `_panel_action`).

**오프라인 전수(breakout_archetype_ev_backtest, 실관리 policy_structure_trail 적용·라이브-등가 체결, 증거=pipeline/results/bo_ev_*_20260715.txt):**
- raw stop −0.49R · chase 고정TP −0.38R(phantom, 라이브 close@market fill) · chase+우리관리 −0.27R · **retest-limit(res.hi 지정가 되돌림)+우리관리 +0.095R(cond,noisy)/−0.15R(uncond) = ~breakeven** · +불타기 = outlier-dominated(신뢰불가).
- 2-lens: safety S0=0 / quant S1=phantom-fill CONFIRMED(chase 진입가 나쁨→RR붕괴).

**⭐대표님 방법론 판정(2건, 항구 [[feedback_run_on_paper_not_kill_on_offline]]·[[feedback_ev_test_with_full_system_management]]):** ①EV 테스트는 우리 실 TP·SL·관리 다 적용해서 ②불완전 오프라인(차등사이징·전체 동적관리 미모델)으로 기능 kill 금지 — 페이퍼(실거래차단)서 실제 돌려 학습·튜닝.

**배선(대표님 설계, 상세=SCENARIO_ARCHETYPE_REDESIGN.md §8.1~8.4):** `_build_breakout` **2-leg — leg1=res.hi 돌파(runaway 안놓침) + leg2=res.lo 지지선(깨진 저항=지지) retest scale-in(좋은 평단)**. MR enter1/enter2·큐 leg2 watcher 재사용. swing-only·엔진화이트리스트·confirm. **flag default ON(페이퍼 학습)**.

**검증/점화:** pytest 6763 pass · 빌더 스모크 무크래시(저항부재→MR폴백) · **봇 재시작 완료(PID 86178, paper mode, 0 ERROR)**. funnel/shadow 로그로 실 net-R 수집→튜닝. Rollback=CRYPTO_ARCHETYPE_BREAKOUT_ENABLED=0. 메모리=[[project_scenario_archetype_breakout_confirmed]].
