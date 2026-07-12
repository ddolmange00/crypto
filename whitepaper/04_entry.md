# 04 진입 결정 — EV·등급·사이징·발주

> 답하는 질문: **시나리오/반응 신호가 발화한 뒤, 그 후보를 어떻게 검증(thesis·EV·무효화)하고, 어떻게 등급(grade)을 매기고, 얼마의 크기·레버리지로 사이징하고, 어떤 OrderRequest로 조립해 리스크 게이트로 넘기는가.** flow/07_entry 대응. 방향·좌표는 상류(01~03·05·06)가 정하고, 이 컴포넌트는 EV·순노출·등급·사이징을 확정해 발주 seam 하나로 broker에 넘긴다. 리스크 게이트 자체(청산거리·heat·킬스위치)는 05_risk 소유이며 여기서는 그 게이트를 *경유*한다.

---

## Part 1 — 기존 매매 시스템

### 1.0 진입 파이프라인 조감

진입은 단일 진입점 `Executor.execute_signal`(`engine/execute/execution/executor.py:246`)에서 시작하여, 심볼당 진입락(`_entry_lock_for`) 안에서 `_execute_signal_locked`(:461)가 아래 순서를 밟는다. 각 단계는 **직전 단계 통과를 전제**로 하며, 어느 단계든 `ExecutionReport(status="blocked", ...)`를 반환하면 즉시 중단한다.

```
build_scenario_signal (fire 어댑터, :69)            ← 계획형 진입 후보 생성(TradeSignal)
  └ (fire precheck) build_thesis                    ← D1~D7 결정론 검증, is_valid=False면 무발주 revert
execute_signal → _execute_signal_locked (:461)
  1. trade_style/regime 해소 + 소유 전략 spec 조회 (:476~504)
  2. vol_of_vol 메타게이트 (레짐전이 fakeout 동결, :536)
  3. _run_initial_entry_gates (:342)                ← regime_engine·regime_side·reversal·sr·setup_quality
     → gate_score 산출 → classify_grade → 등급 확정 (:390)
  4. allow_entry 확인 (전 등급 True, C=scout) (:579)
  5. _apply_entry_guards (:617) — 두 하위 게이트로 분해:
       5a. duplicate_guard: `is_duplicate_entry`(호출 :1693, `is_duplicate_guard_enabled` gate) → 같은 심볼 미청산 포지션 존재 시 `duplicate_position` block
       5b. maker working-order 게이트: registry unhealthy → `maker_registry_unhealthy` fail-CLOSED, blocking entry 존재 → `maker_working_order_pending` (:1710+)
  6. 전략 max_concurrent 캡 (:626-629) — ⚠️ `enforce_position_count_caps`(settings.py:311 **기본 False**) 마스터 토글 뒤라 **기본 비활성 게이트**. =True 롤백 시에만 (strategy_id, style)별 동시보유 캡 발화
  7. entry reprice (IMP-372 stale 체결가 방어, :676)
  8. _apply_seq_gate (SEQ 4-mode 진입 타이밍) (:736)  ← seq_size_mult 산출
  9. _apply_structural_stop_stage (SL widen) (:744)
 10. ladder plan observe (:749)
 11. _apply_stop_floor_stage (:793)
 12. _apply_low_vol_gate (:798)                      ← lves_size_mult
 13. _apply_over_extension_gate (:805)               ← lves_size_mult 갱신
 14. _apply_fee_edge_gate (:812)
 15. resolve_trade_style / resolve_leverage (:824·838)
 16. _compute_combined_mult (8~10-factor 사이징 곱) (:848)
 17. _position_size → quantity (:853)                ← risk_budget/qty 변환 + 캡 3종
 18. ladder execute 분기 / slippage walk cap (:866·922)
 19. OrderRequest 조립 ⭐발주 seam (:960)
 20. risk_engine.evaluate_order (:1016)              ← 05_risk 게이트 경유
 21. broker.submit_order (:1034)                     ← 유일 발주 지점
```

이 문서(04)의 담당은 **①fire 어댑터(1.1~1.2) ②thesis 검증(1.3) ③EV 축(1.4~1.5) ④등급 채점·등급화(1.6~1.7) ⑤SEQ·레버리지(1.8~1.9) ⑥사이징 곱과 qty 변환(1.10~1.11) ⑦OrderRequest 조립과 리스크 게이트 handoff(1.12)** 이다.

### 1.1 진입 후보의 두 경로

| 경로 | 상류 | 진입 함수 | 특징 |
|---|---|---|---|
| **계획형(scenario)** | 05_scenario fire (가격이 zone 좌표로 복귀 시 watcher가 fire) | `build_scenario_signal`(engine/decide/scenario/scenario_fire.py:69) → `TradeSignal` → 호출부(pipeline.py:354)가 `execute_signal` 경유 | MARKET 즉시진입(가격이 이미 zone 도달 = 끝물 추격 아님). fire 전 `build_thesis` precheck 통과 필수 |
| **반응형(reactive)** | WS fast-path (`fast_path_runner`) | `route_fast_path_signal_to_scenario`(bot_app/loops.py:574) → `maybe_enqueue_scenario`(pipeline.py:730) — **enqueue-only** | 직결 `execute_signal` 호출이 아니라 **scenario 큐에 적재** → watcher가 zone 좌표 도달 시 계획형과 **동일 fire 경로**로 합류 |

⚠️ **정정**: 구 `tier1_dispatcher` 직결 `execute_signal` 경로는 **dormant**(라이브 `Tier1Dispatcher(` 인스턴스화 0건 — grep 확인). 라이브 반응형은 위 enqueue-only 경로뿐이며, fire 시점에 계획형과 같은 `execute_signal`로 합류하므로 게이트·사이징·발주는 단일 코드로 통일된다(주문 단일경로 불변식).

### 1.2 fire 어댑터 — `build_scenario_signal` (engine/decide/scenario/scenario_fire.py:69)

> 본체 = `engine/decide/scenario/scenario_fire.py`. `engine/execute/execution/scenario_fire.py`는 legacy import wrapper(re-export)일 뿐.

시나리오 record(dict) + leg + 현재 mark를 받아 **MARKET 진입 `TradeSignal`을 순수 함수로 구성**한다(주문·게이트는 호출부 책임, 좌표 무효 시 `None`).

**좌표 재산출·무결성 검증:**
- SL = `structural_sl`(구조 너머), TP1 = `tp`(다음 반대 zone), TP2 = `tp`를 mark 너머로 `_TP2_EXTENSION=0.5`배 확장.
  - long: `tp2 = tp + 0.5·(tp − m)` / short: `tp2 = tp − 0.5·(m − tp)`
- 방향·좌표 정합 강제: **long은 `sl < m < tp`, short은 `tp < m < sl`** 이 아니면 `None`(발주 금지).
- **fire-시점 최소 SL 거리 가드**(scenario_fire.py:108): `|m − sl| < scenario_min_sl_pct()·m` 이면 `None`. enqueue-time 가드(enter1 기준)와 stop_floor carve-out을 우회해 mark가 SL에 sub-floor로 붙는 노이즈 즉시손절을 차단. 산출 실패 시에도 `None`(안전가드 검증 불가 → 발주 금지).

**학습 분리:** `engine_name="ZoneScenario"`로 고정(원엔진 net-R 오염 방지 — self_evolution/Kelly/eligibility/conviction/engine_health가 모두 `signal` 이름으로 집계하므로). 원엔진은 `source_engine`에 보존하여 `regime_side_gate` polarity 판정과 per-engine cohort 분석(decision_id join)에 사용.

**멱등 coid**(`_scenario_entry_coid`, :29): deterministic client_order_id `sc-<sha1(seed)[:24]>`, seed = `scenario_id | symbol | side | leg`. 앵커는 **scenario_id 단독**(decision_id는 replace 병합 시 교체되어 dedup 창이 생기므로 의도적 제외). lost-response 후 재발주가 거래소 dedup(-4116)에 걸려 double-fill을 차단. scenario_id 부재 시 `None` → broker uuid 폴백.

**analysis_score carry**(`_safe_score`, :59): enqueue 시 carry된 실 점수를 그대로 사용(누락/0/음수/비숫자 → 55 = B 중립 기준점). grade 게이트의 입력 권위가 된다.

### 1.3 thesis 검증 — `build_thesis` (engine/decide/thesis/thesis_builder.py:189)

fire 직전(`pipeline.py:187 evaluate_scenario_fire_prechecks`) 호출되어, 이미 산출된 결정론 스칼라를 구조화 `Thesis`로 합성한다. **LLM 0건·재계산 최소.** 반환: `(Thesis|None, 사유리스트)`. `is_valid`가 False면 "blocked" → scenario_queue가 leg revert+retry(무발주).

**disqualifier 판정(D1~D7):**

| # | 판정 | 성격 | 내용 |
|---|---|---|---|
| D1 | 좌표 무결성 | **HARD (short-circuit)** | `_coords_valid`(scenario_fire와 동일식). 위반 시 `return None, ["coord_invalid"]`(`thesis_builder.py:217-218`) — disqualifier 리스트에 도달하기 전 thesis 자체를 None으로 반환하는 최상위 hard block. D2와 함께 활성 hard-veto 2종이다(EQS/−EV축 = D2, 좌표축 = D1) |
| **D2** | **EQS poor(−EV)** | **HARD (EV 축 hard-veto)** | fire mark 기준 RR을 `compute_rr`로 재산출 → **`is_negative_ev(rr, p_win=resolve_entry_p_win(engine, style))`** 이면 `eqs_poor`. 2-leg(enter2 보유)면 `_rr_basis`를 blended 평단(`STATIC_BLENDED_LEG_WEIGHTS` 0.6/0.4)으로 계산(깊은 SL 과소평가 방지). **enqueue(zone_scenario)와 동일 EV SSOT** — 이원화 제거 |
| D3 | regime momentum-block | **SOFT/observe (veto 폐기)** | 도리#1(방향 hard-veto 금지)로 hard-veto 폐기. `regime_verdict_fire`/`block_reasons`는 journal용 fresh-recompute만. 추세추종 counter-trend도 발화. regime 방향영향은 confluence.score 가중으로만 |
| D4 | eligibility=suppress | observe-only | veto 아님(데이터-게이팅 폐기). Thesis 보존만 |
| D5 | conviction 미달 | OFF | conviction AUC≈0.49 무변별 → 단독 veto 금지. confidence 순위신호로만 |
| D6 | approach=panic ∧ 역행 | **SOFT (감점)** | `_SOFT_DISQ={"approach_panic"}`. 차단 대신 `score_penalty`로 강등(executor gate_score에서 차감) |
| D7 | over_extension | thesis 미평가 | executor `_apply_over_extension_gate`가 SSOT(이중평가 회피). default OFF(dormant) |

**`is_valid`**(thesis_builder.py:82): **HARD disqualifier(=SOFT 화이트리스트 밖 disq)가 하나도 없고** ∧ symbol ∧ side 정합. `_hard = any(d not in _SOFT_DISQ for d in disqualifiers)`. 미지 토큰은 자동 HARD(**fail-closed** — 미래 추가 disqualifier가 조용히 발주를 허용하지 않음). thesis build 예외 자체도 fail-CLOSED(skip). **kill_switch는 veto 후 최종 게이트로 우회 불가.**

`score_penalty`(:96): soft disqualifier 개수 × `score_funnel.quality_penalty()`(equal-weight prior, env override). 이 값이 executor `score_penalty` 인자로 전달되어 gate_score를 깎는다.

### 1.4 EV 축 — `engine/observe/analysis/entry_quality_score.py`

진입 판정의 수학적 코어. RR 하드컷을 **명시적 EV(승률 × RR)** 축으로 재표현한 것이 2026-07 개편의 골자다.

**RR 산출**(`compute_rr`, :60): 계획 진입가 기준 reward/risk. long은 `reward=tp−e, risk=e−sl`, short은 `reward=e−tp, risk=sl−e`. inf/nan·비양수·`risk≤0`·`reward≤0` → `None`. 반환은 **round 3**. (⚠️ `setup_quality_gate.compute_rr`가 동일 코어식을 round 4·"buy" alias·가드 없음으로 계산 — 통합 시 게이트 행동변경이라 코어식만 동일 유지, 반환계약 분기 금지.)

**EV 공식**(`entry_ev`, :124):
```
EV(R) = p_win × RR − (1 − p_win) × loss_r      (loss_r = _EV_LOSS_R = 1.0R)
```
`rr is None → None`. `p_win`은 `(1e-6, 1−1e-6)`로 클램프(default 경로 포함 — Stage-2가 p=1.0 반환 시 EV=RR 폭주 방어).

**−EV 하드플로어**(`is_negative_ev`, :136): `EV is None or EV < 0` → True(거부). `rr is None`(산출 불가) → True(거부, 현행 보존).

**균일 prior**(`default_win_prior`, :108): `env CRYPTO_EV_WIN_PRIOR`(0<p<1 직접 지정 시 우선), 미설정 시 **`1/(1+SEQ_RR_ABS_MIN)`**. `SEQ_RR_ABS_MIN=1.0`(라이브 default) → **p=0.5**.
- **거동 동치**: p=0.5에서 `EV<0 ⟺ RR<1.0 ⟺ grade_from_rr=='poor'`. 즉 default 상태에서 EV 컷은 **구 RR<1 하드컷과 byte-identical**(2-lens REFUTE 격자 전수 대조 발산 0). env override로 p가 비이진이면 `rr==SEQ_RR_ABS_MIN` 경계 1틱에서만 발산(신 컷이 미세 보수적, 자금영향 0).

**RR→grade 라벨**(`grade_from_rr`, :47, observe 전용): `RR<1.0=poor / <1.3=weak / <2.0=fair / ≥2.0=good`. 경계 = SEQ 결정경계 재사용(직관 아님). is_valid 판정에는 쓰이지 않고 confidence/eqs 필드용.

### 1.5 승률 prior shrinkage — `engine/decide/grade/win_prior.py`

`p_win`을 **셋업 유형별로 차등** 추정한다. 이론 prior와 실측을 표본크기 가중으로 섞는 credibility shrinkage.

**shrinkage 공식**(`shrunk_p_win`, :141):
```
p_win = prior + (raw − prior) · n/(n+k)
```
`raw`(engine_health win_rate)·`n`이 없거나 `n≤0`이면 이론 `prior` 반환. 결과는 `_clamp01`. 이 식은 Bühlmann credibility(Z=n/(n+k)) 및 내부 `effective_breadth.shrunk_ic`와 동형(SSOT 수렴).

**셋업 유형 분류**(`is_trend_following`, :102): `regime_side_gate._TREND_FOLLOWING`(polarity SSOT, 손-재정의 금지) ∪ `_EV_TREND_EXTRA`(EV 전용). 후자 기본값 = `{"TrendInitiation", "AlBrooks2ndEntry", "MTFConfluenceSwing"}`(env `CRYPTO_EV_TREND_EXTRA_ENGINES` override). SSOT 조회 실패 시 **fail-strict(trend prior 폴백)**.

**이론 prior:**

| 함수 | env | **현 default(임시)** | **문헌 정박값(docstring 보존)** |
|---|---|---|---|
| `prior_trend` (추세추종/돌파) | `CRYPTO_EV_PRIOR_TREND` | **0.505** | 0.40 (low WR 30~45% 보수 중앙값) |
| `prior_revert` (평균회귀/역추세/기타) | `CRYPTO_EV_PRIOR_REVERT` | 0.55 | 0.55 (high WR 55~70% 보수 하단) |
| `shrink_k` swing | `CRYPTO_EV_SHRINK_K` | **5000** | 150 |
| `shrink_k` scalp | `CRYPTO_EV_SHRINK_K_SCALP` | **5000** | 70 |

**⚠️ 추세형 EV 차단 임시 un-gate 상태(대표님 2026-07-05, env default만·공식 불변):**
추세 스캘핑 알고리즘이 아직 미완성이라 낮은 페이퍼 승률(raw≈0.36)로 추세형 진입을 EV 게이트가 조기 차단하면 안 된다는 판정. 그래서 **prior_trend를 0.40→0.505**(Stage-1 균일 0.50 중립 근처, raw 하방 드리프트 상쇄)로, **k를 150/70→5000/5000**(raw 비중 대폭 축소 = prior 지배)으로 올려 두었다. 효과: 전 추세형 엔진 shrunk p_win≈0.504~0.505 → breakeven RR≈0.98<1.0 → RR 1.0 스캘프 신호 통과(Stage-1 중립 복귀). flip 리플레이 실증: 조정 전(문헌값) = 개방 73·엄격화 6,758 → 조정 후 = **개방 73·엄격화 0**. 회귀형(0.55)은 불변.
- **본질적으로 시한부**: 표본 n이 크게 늘면(예 Breakdown n≫500) k 5000이라도 raw(0.36)가 다시 지배 → trend p_win<0.50 재발 = 차단 재등장. 회귀가드 = `tests/test_win_prior.py::test_trend_scalp_ungate_baseline_default`(문헌값 복귀 시 이 테스트가 깨지며 의도적 baseline임을 명시).
- **복귀 조건**: 추세 스캘핑 알고리즘 완성 + 완성 시스템의 실측 승률 확보 → 문헌값(0.40 · 150/70) 복귀 = 그때 EV 기반 추세 차단 재도입. 알고리즘 보완 자체는 2026-07-06 커밋(`ff48618`~`846b010`, L1 HTF 게이트·L2 scalp TP SSOT·L3 EV 추세등재·학습 venue=paper)로 진행됐고, 다음은 봇 paper 가동 실측(Stage-2).

**승률 소스와 캐시**(`resolve_entry_p_win`, :198): `engine_health(build_learning_positions net-R)`에서 해당 엔진 `win_rate`/`n` 로드 → `shrunk_p_win`. **Kelly W와 동일 SSOT**(이원화 방지). TTL 캐시(`CRYPTO_EV_PWIN_CACHE_TTL_SEC` 기본 300초, 후보당 디스크 재읽기 금지). 학습 venue = **paper 고정**(`resolve_learning_venue`, L3-b — 런타임 binance_virtual 가짜SL testnet net-R 학습 배제). 로드 실패/데이터 없음 → setup prior(fail-soft).

**정직화 lock**: raw 실측은 페이퍼 회계 기준이라 touch-fill 상방편향(resting)·funding 무청구(swing 실거래 대비 0.05~0.5R 낙관)이 있다. k prior 주도가 소표본·편향을 흡수하는 것이 현 방어이며, 실계좌 전환 전 cohort 보정 재검토가 문서에 lock되어 있다.

**3점 배선(동일 p_win SSOT)**: `resolve_entry_p_win`이 ①enqueue(`engine/observe/analysis/zone_scenario.py:367-368`) ②fire D2(`engine/decide/thesis/thesis_builder.py:248`) ③seq(executor `_apply_seq_gate`, :1783) 세 지점에 동일 소스로 주입된다. seq는 원엔진(`source_engine or engine_name`)으로 resolve(zone-fire는 engine_name="ZoneScenario", 원엔진은 source_engine).

**진단기**(`estimate_shrink_k_epv_vhm`, :208, 미배선·계산-only): 엔진별 (p̂ᵢ,nᵢ) 셀에서 `k̂=EPV/VHM`(EPV=셋업내 분산, VHM=셋업간 분산). 비가중 근사(canonical Bühlmann-Straub 아님)로, 표본 축적 시 문헌값 k 이론 정박 추적용. VHM≤ε(동질 셀) → `k=None`.

### 1.6 진입 게이트 시퀀스와 gate_score 산출

`_run_initial_entry_gates`(:342)가 5개 pre-grade 게이트를 순차 실행하고 등급을 분류한다.

**게이트 스테이지**(`_build_initial_entry_gate_stages`, :300, 실행 순):
1. `regime_engine_stage` — 차단 안 함(score 강등만, `state.gate_penalty` 가산)
2. `regime_side_stage` — block 반환 가능 + `gate_score` 설정
3. `reversal_stage` — block 가능
4. `sr_stage` — block 가능
5. `setup_quality_stage` — block 가능 + `gate_score`·`q_cutoff` 설정(side-neutral `cond_sat` 권위, IMP-255)

**score-ensemble penalty 합류**(:369): directional/quality 게이트는 독립 차단 대신 penalty로 합류. `_pen = max(0, score_penalty)[외부=zone_aux+thesis] + max(0, state.gate_penalty)[내부]`. block이 없고 `_pen>0`이면 `gate_score = max(0, gate_score − _pen)`. **안전 불변식(coord/SL/RR<1/risk/kill)은 별도 hard cascade라 이 score와 무관**(강등 아님).

### 1.7 등급 채점 → 등급화 — `classify_grade` (grade.py:43)

`int(round(gate_score))`를 입력으로 등급을 매긴다.

**cutoff 해소**(우선순위):
1. `entry_score_min` 인자(executor가 `round(q_cutoff)` 전달) 있으면 그 값
2. 없고 `symbol` 있으면 `threshold_resolver.resolve(symbol, style, regime).grade_min`(regime/tier/vol_state/funding별, BTC 55·small_alt off 75 등)
3. 그 외 default `_THRESHOLD_B = 60`

**등급 판정:**

| 등급 | 조건 | allow_entry |
|---|---|---|
| **C (scout)** | `score < cutoff` | **True** (구 "차단"=allow_entry=False 폐기, P1a 2026-06-29) |
| **A+** | `score ≥ 80` | True |
| **A** | `score ≥ 70` | True |
| **B** | `cutoff ≤ score < 70` | True |

**핵심(P1a):** 전 등급 `allow_entry=True`. analysis_score가 방향-편향 점수(confluence: 강세정렬↑/역추세↓)라 절대 cutoff 차단은 de-facto directional veto(도리#1 위반)+스케일 미스매치로 전건 0-fill이었다. 이제 **등급 = 사이즈 tier**이고, 진짜 −EV 차단은 score가 아니라 **enqueue RR<1 / coord / risk_engine / kill_switch**의 하드 캐스케이드가 담당한다.

**scout_only 강제**(executor :412): 소유 전략 spec의 `sizing_policy.grade_curve=="scout_only"`이고 등급이 C가 아니면 등급을 C로 강제(전략R scout 난사 정식화). allow_entry는 불변(차단 아님 — 신호는 살리고 위험은 사이즈로).

### 1.8 SEQ 4-mode 진입 타이밍 — `decide_entry_mode` (engine/risk/risk/seq_quality.py:466)

> 본체 = `engine/risk/risk/seq_quality.py`. `engine/decide/signal/seq_quality.py`는 legacy import wrapper(re-export).

fire 후 경과시간·가격 드리프트·RVOL·실시간 RR 4축으로 진입 모드를 분기하여 `seq_size_mult`를 낸다. `_apply_seq_gate`(executor:1759)가 `resolve_entry_p_win`으로 얻은 p_win을 주입한다.

**건강도**(`compute_signal_health`): `age_score`(Fresh/Warm/Stale/Expired, style별 age창 배수 = `StyleSpec.max_hold` ratio — scalp=1.0/day=6.0/swing=144.0), `drift_quality`(favorable+RVOL → 모멘텀지속/보통지속/얇은추격, adverse → 건강한풀백/보통풀백/고거래량하락), `momentum`(Intact/Partial/Broken), `live_rr`(현재가 기준).

**판정 매트릭스**(EV-margin 등가 재표현):
```
margin_limit = default_win_prior()·(1+SEQ_LIVE_RR_MIN) − 1   (p0=0.5·RR_th 1.3 → 0.15R)
margin_now   = default_win_prior()·(1+SEQ_RR_ENTER_NOW) − 1  (p0=0.5·RR_th 2.0 → 0.5R)
```
(env `CRYPTO_SEQ_EV_MARGIN_LIMIT/_NOW`는 명시 override 전용, 미설정=유도값 → p_win 미주입 시 `entry_ev(rr)≥margin ⟺ rr≥RR_th` 완전 등가 = byte-identical, `tests/test_seq_ev_parity.py`.)

| 우선순위 | 조건 | 결과 | size_mult |
|---|---|---|---|
| 1 | momentum=Broken | SKIP | 0.0 |
| 2 | drift="얇은 추격" | QUEUE_PULLBACK | 0.0 |
| 3 | `is_negative_ev(rr, p_win)` (rr not None) | SKIP | 0.0 |
| 4a | Fresh + EV≥margin_now | ENTER_NOW | 1.0 |
| 4b | Fresh + margin_limit≤EV<margin_now | ENTER_LIMIT_CONSERVATIVE | `SEQ_SIZE_FRESH_CONS`=0.8 |
| 4c | Fresh + EV<margin_limit | QUEUE_PULLBACK | 1.0 |
| 5 | Warm + EV≥margin_now + Intact | ENTER_LIMIT | 1.0 |
| 6 | Stale + EV≥margin_now + RVOL>2.0 | ENTER_LIMIT_CONSERVATIVE | `SEQ_SIZE_STALE`=0.7 |
| 7 | Expired + Intact | QUEUE_PULLBACK | 1.0 |
| 8 | 그 외 | SKIP / QUEUE_PULLBACK | 0.0 / 1.0 |

`rr is None`(데이터 없음) → ENTER_LIMIT 보수통과(1.0). `SKIP`/`QUEUE_PULLBACK` 모드는 `classify_seq`로 다시 분류되어 `GATE_EXECUTE`(data_gen)면 보수 양수로 진입, 아니면 차단(shadow 기록). 코드버그(NameError/AttributeError 등)는 fail-CLOSED(re-raise=진입 abort), 예기치 못한 런타임 이상만 fail-open(size_mult=1.0).

### 1.9 레버리지 — `resolve_leverage` (leverage_policy.py:72)

`(style, grade)` → BTC 기준 레버리지 × 심볼 계수, `[1, settings.max_leverage]` 클램프.

| style | A+ | A | B | C(scout) |
|---|---|---|---|---|
| scalp | 10 | 7 | 5 | 4 |
| day | 8 | 6 | 4 | 3 |
| swing | 5 | 4 | 3 | 2 |

심볼 계수: BTC 1.0 · ETH 0.8 · SOL 0.6 · XRP 0.6 · 미상 0.5. `leverage = max(1, min(round(base·factor), max_leverage))`. 미상 (grade,style) → 1x 폴백. style은 신호엔진이 소유(`resolve_trade_style`), grade는 leverage/risk만 결정(직교).

### 1.10 사이징 곱 — `_compute_combined_mult` (executor.py:2158)

여러 사이즈 배수를 **곱**해 `combined_mult`를 만든다. (⚠️ 문서 drift: SYSTEM_FLOW_MAP은 "8-factor", 함수 docstring은 "9 factor"라 부르나, 실제 곱은 **10 factor**다 — 아래 :2313.)

```
combined_mult = ev_size_mult · seq_size_mult · kelly_factor · damper_factor · grade_factor
              · lves_size_mult · confluence_factor · vol_target_factor · style_regime_factor
              · trend_phase_factor
```

| factor | 소스 | default | 계산·클램프 |
|---|---|---|---|
| `ev_size_mult` | `_resolve_event_size_multiplier` (event_calendar) | 1.0 | FOMC/CPI 등 이벤트 후 변동성 catch 시 1.3 |
| `seq_size_mult` | §1.8 SEQ 모드 | 1.0 | 0.0(SKIP)/0.7~0.8(conservative)/1.0 |
| `kelly_factor` | §1.10-K compute_kelly_size | 1.0 | `kr.risk_pct / base`, NaN/음수 → 1.0 |
| `damper_factor` | drawdown_damper (streak) `min` LiveDrawdownMonitor dd_factor | 1.0 | 연속손실·equity DD↑ → 축소. 곱 아닌 min 결합(이중감쇠 방지) |
| `grade_factor` | §1.10-G grade_sizing | (ON) | A+ 1.20/A 1.00/B 0.75/C 0.25 |
| `lves_size_mult` | low_vol + over_extension 게이트 | 1.0 | size_down만(≤1.0) |
| `confluence_factor` | confluence_boost | 1.0 | 다엣지 정렬 → 차등(enabled=live) |
| `vol_target_factor` | vol_target_sizing | 1.0 | vol_state 이산 배수(downside-only) |
| `style_regime_factor` | style_regime_size | 1.0 | scalp×expansion·swing×accumulation phase-mismatch → down-only(≤1.0) |
| `trend_phase_factor` | trend_phase_size | 1.0 | 역국면 진입(long↔markdown 등) `|phase_bias|` 비례 축소 |

**IMP-378 clamp**(`_resolve_combined_mult_clamp`, :2319): unclamped product에 env-gated ceiling/floor(default OFF → no-op).

**§1.10-K Kelly**(`compute_kelly_size`, kelly_sizing.py:142): Half Kelly `f* = (b·p − q)/b`, `b=avg_win/avg_loss`, fraction 곱(`CRYPTO_KELLY_FRACTION` 0.5), cap(`CRYPTO_KELLY_MAX_PCT` 0.05), min_sample(`CRYPTO_KELLY_MIN_SAMPLE` 20). base(kelly 분모) = **UNSCALED** `max_risk_per_trade_pct`(size_scale 상쇄 방지, 2026-07-08 REFUTE). **⭐사이징 방식 확정(2026-07-08)**: 음수 edge·zero-win·sub-fb는 **중립 base(fallback_pct)로 floor** — 구 eighth-Kelly scout(×0.125) 나선 삭제(combined_mult 붕괴·FLOOR band-aid 원천 제거). 0 반환 없음(死의 나선 0-fill 방지). 진입차단은 RR<1/coord/min_sl/risk/kill만. 강한 positive만 `min(full_k·frac, cap)`을 중립 floor 위로 상향. 전략 `kelly_fraction` override는 env 미설정 시에만 적용(explicit env 최우선).

**§1.10-G grade_sizing**(`get_multiplier`, grade_sizing.py:58): `CRYPTO_GRADE_SIZING_ENABLED` 기본 ON. A+ 1.20 / A 1.00 / B 0.75 / C(scout) 0.25(`CRYPTO_GRADE_SIZE_*` 튜닝, soft cap 2.0, 음수→default). C의 env=0 = 비상 롤백(qty 0). 미상 등급 → 1.0.

### 1.11 risk_budget → qty 변환 — `_position_size` (executor.py:2348)

```
risk_per_unit = |entry − sl|                                    (side별)
risk_budget   = equity · effective_max_risk_per_trade_pct · sm · symbol_risk_mult(symbol)
qty_by_risk   = risk_budget / risk_per_unit
qty_by_notional = (equity · max_order_notional_pct · max(1,leverage)) / entry
raw_qty       = min(qty_by_risk, qty_by_notional)
```

- `sm`(=combined_mult) sanitize: NaN/+Inf → 1.0, **`sm ≤ 0` → 0.0 qty**(의도된 no-size, 예: kelly no-entry). stop_loss None/비유한·equity≤0·entry≤0·risk_per_unit≤0 → 0.0.
- **절대 notional 캡**(IMP-225): `max_abs_notional_pct>0`이면 `qty_by_abs=(equity·pct)/entry`로 추가 min(타이트스탑+고레버리지 거대포지션 차단).
- **총노출 증거금 예산**(2026-07-10, count 동시보유 한도 폐기 대체): `max_total_margin_pct>0`이면 `remaining = equity·pct − compute_used_margin(open_positions, mark_prices)`. `remaining≤0` → 0.0. 아니면 `qty_by_budget = remaining·max(1,leverage)/entry`로 추가 min.
- 반환: `floor(raw_qty·1e8)/1e8`(ROUND_FLOOR — qty 인플레 불가).

`quantity ≤ 0`이면 executor가 즉시 `blocked("Invalid position size from signal risk")`.

### 1.12 OrderRequest 조립(⭐발주 seam) → 리스크 게이트 handoff

**seam**(executor.py:960): 진입 발주의 단일 조립점. `signal`에 grade/leverage/preset_name/context_summary를 replace 주입(:951)한 뒤 `OrderRequest` 생성:

- `symbol · side(BUY/SELL) · quantity · leverage · stop_loss · take_profit · take_profit_2`
- `client_order_id`: scenario는 deterministic coid, 비-scenario는 None(broker uuid 폴백)
- `signal_engine`(= engine_name) · `trade_style`(resolved) · `regime`
- **`strategy_id · fire_mode`**: 발화 소유 태그 carry(생성자 직접 주입, P3-1) → broker가 Position으로 복사·영속. S5 by_strategy 귀속 + 전략 max_concurrent 집계 토대. 미태깅 = ""
- `entry_score`(= analysis_score): 승격 타점 게이트(check_promotion)용

zone 구조좌표(`structural_exit_target`/`structural_invalidation`/`scenario_type` 등)는 `build_zone_scenario`로 populate(record-only, 어떤 SL/TP/주문/리스크 경로도 미소비, fail-soft).

**리스크 게이트 경유**(:1016): `decision = risk_engine.evaluate_order(request, context)`. `not decision.allowed`면 shadow 기록 후 `blocked("; ".join(decision.reasons))`. 이 게이트가 kill·심볼제한·daily_loss·correlation·heat(projected-total)·concurrent·per-trade cap·청산버퍼·leverage를 판정(상세 = 05_risk).

**발주**(:1034): `result = broker.submit_order(request, market_price=signal.entry_price)` — **유일 발주 지점**. broker는 게이트 로직 0(dumb execution). mainnet 3중 게이트(allowlist `demo-fapi.binance.com` → settings.validate·broker init·client init 전부 raise). ladder execute 분기(leg1 MARKET + leg2 post-only LIMIT)는 자격+플래그+venue_ok(binance_virtual 또는 paper resting sim)일 때만.

### 1.13 핵심 env 기본값 표

| env | default | 의미 |
|---|---|---|
| `CRYPTO_EV_WIN_PRIOR` | (유도) 0.5 | 균일 승률 prior(미설정 시 1/(1+SEQ_RR_ABS_MIN)) |
| `CRYPTO_SEQ_RR_ABS_MIN` | 1.0 | SEQ 절대 SKIP 경계(EV breakeven 정박) |
| `CRYPTO_SEQ_LIVE_RR_MIN` | 1.3 | SEQ QUEUE_PULLBACK 경계 |
| `CRYPTO_SEQ_RR_ENTER_NOW` | 2.0 | SEQ ENTER_NOW 경계 |
| `CRYPTO_EV_PRIOR_TREND` | **0.505** (문헌 0.40) | 추세형 prior — 임시 un-gate |
| `CRYPTO_EV_PRIOR_REVERT` | 0.55 | 회귀형 prior |
| `CRYPTO_EV_SHRINK_K` / `_SCALP` | **5000/5000** (문헌 150/70) | shrinkage k — 임시 un-gate |
| `CRYPTO_EV_PWIN_CACHE_TTL_SEC` | 300 | p_win engine_health 캐시 TTL |
| grade cutoff(`grade_min`) | 60 (또는 tier YAML) | C↔B 경계 |
| `CRYPTO_GRADE_SIZING_ENABLED` | 1(ON) | grade 사이즈 차등 |
| grade_sizing A+/A/B/C | 1.20/1.00/0.75/0.25 | 등급별 사이즈 배수 |
| `CRYPTO_KELLY_ENABLED` | 1 | Kelly 사이징 |
| `CRYPTO_KELLY_FRACTION` | 0.5 (Half) | Kelly 다운스케일 |
| `CRYPTO_KELLY_MAX_PCT` | 0.05 | Kelly hard cap(equity 비율) |
| `CRYPTO_KELLY_MIN_SAMPLE` | 20 | Kelly 통계 최소표본 |
| `SEQ_SIZE_FRESH_CONS` / `SEQ_SIZE_STALE` | 0.8 / 0.7 | SEQ conservative 사이즈 |
| IMP-378 combined_mult clamp | OFF | 곱 ceiling/floor |

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

진입 결정 시스템의 골격(단일경로·EV SSOT·shrinkage·Half-Kelly·발주 seam 1개)은 건전하다. 그러나 **결정 수학이 하나의 체계로 통합되어 있지 않고, 이질적 배수의 곱으로 흩어져 있다**는 것이 핵심 결함이다.

**진단 1 — 곱셈 사이징의 구조적 문제(최우선).**
`combined_mult`는 서로 독립적으로 개발된 **10개 배수의 곱**이다(§1.10). 이 구조에는 세 가지 병리가 있다.
- **의미 중복·이중 카운팅**: `kelly_factor`(승률×payoff 기반 edge)와 `grade_factor`(등급=edge proxy)와 `ev_size_mult`·`confluence_factor`가 모두 "이 신호가 얼마나 좋은가"를 서로 다른 축으로 다시 곱한다. 등급이 곧 승률 proxy인데 그 위에 Kelly가 다시 승률을 반영하면 edge가 **두 번** 사이즈에 들어간다. 반대로 `damper`·`vol_target`·`style_regime`·`trend_phase`·`lves`는 모두 "축소만" 방향이라, 여러 개가 동시에 걸리면 곱이 기하급수적으로 붕괴(예: 0.75·0.8·0.7·0.8 = 0.336)해 실질 진입이 scout보다 작아진다 — 이것이 과거 `.env` FLOOR band-aid의 근본 원인이었다.
- **단조성·해석 불가**: 10개 배수의 곱은 "왜 이 크기인가"를 사후에 재구성할 수 없다. 각 factor의 기여가 로그 공간에서만 가산적이라 감사·회귀분석이 어렵다.
- **문서 drift**: 같은 함수를 SYSTEM_FLOW_MAP은 "8-factor", docstring은 "9 factor"로 부르는데 실제는 10개다(§1.10). 배수를 추가할 때마다 곱에 한 줄 더 붙이는 방식이 이 drift를 낳는다 — 구조가 "더하기 쉽게" 설계되어 통제가 안 된다.

**진단 2 — grade 이산 tier의 정보 손실.**
`classify_grade`는 연속 `gate_score`를 A+/A/B/C 4단 이산으로 접은 뒤(§1.7), `grade_sizing`이 다시 1.20/1.00/0.75/0.25의 이산 배수로 되돌린다. score 69와 70은 사실상 동일 edge인데 사이즈가 0.75→1.00로 33% 점프한다(경계 불연속). 게다가 이 사이즈 스케줄(1.20/1.00/0.75/0.25)은 **과거 체결 net-R cohort 검증이 없는 직관값**이다(grade_sizing docstring도 "historically higher edge"라고만 명시). 등급은 본질적으로 승률 prior의 이산 근사인데, 이미 §1.5에 연속 shrunk p_win이 있으므로 **등급을 별도 사이즈 축으로 두는 것 자체가 이중화**다.

**진단 3 — conviction AUC≈0.49 = 무변별 신호.**
`conviction`은 AUC 0.49(동전 던지기)로 승패를 변별하지 못한다(D5 OFF, confidence 순위신호로만 잔존). 그럼에도 `entry_evidence`·`conviction`·`n_bases`가 Thesis에 실려 다니며 record-only로 유지된다. 죽은 신호가 파이프라인에 상주하는 것은 유지보수 부채다.

**진단 4 — EV prior 임시 un-gate = 게이트가 사실상 꺼져 있음.**
현재 `prior_trend=0.505 · k=5000`은 **추세형 EV 차단을 무력화**한 상태다(§1.5). shrunk p_win이 raw(0.36)를 거의 무시하고 prior(0.505)에 고정되어 모든 추세형 RR≥1.0 신호가 통과한다. 이는 대표님 판정 하의 의도된 임시 조치이나, **현 시스템의 진입 선별력은 "RR≥1.0"이라는 구 하드컷과 실질적으로 동일**하다는 뜻이다. EV 축의 이론적 우아함(승률×RR)이 파라미터로 인해 실현되지 못하고 있다. 시한부이며(n↑ 시 raw 재지배), 복귀 경로(과거 체결·백테 오프라인 검증으로 문헌값 적합성 확인 후 즉시 교체 — §2-4 S1)가 정의되어 있으나, 그 전까지 "EV 게이트가 작동한다"는 서술은 정직하지 않다.

**진단 5 — EV가 funding·fee drag를 반영하지 않음.**
`entry_ev = p×RR − (1−p)·1R`은 순수 기하 RR만 본다. perp funding(월 수 %)·왕복 fee는 EV에서 빠져 있다(probe 확정, B-2 uncertain-b). swing처럼 보유가 긴 스타일에서 EV가 체계적으로 낙관 편향된다. `fee_edge_gate`가 별도로 존재하나 EV 축과 통합되어 있지 않다.

**자기 비판(설계자로서):** 위 결함들의 공통 뿌리는 **"진입 결정이 하나의 목적함수(성장률 최대화 = 로그 자산 기대값)에서 유도되지 않고, 역사적으로 누적된 게이트·배수의 병렬 합성"**이라는 점이다. 각 조각은 개별적으로 근거가 있으나, 전체가 하나의 수학 체계로 닫혀 있지 않다. 그래서 새 알파를 붙일 때마다 factor가 하나 늘고, 붕괴를 막으려 FLOOR가 붙고, 이중 카운팅이 생긴다.

### 2-2 자료조사

**(A) López de Prado — 메타레이블링(side/size 분리).** *Advances in Financial Machine Learning*의 핵심 처방은 **방향(side) 결정과 크기(size) 결정을 분리**하는 것이다. 1차 모델이 방향을 내면, 2차 모델(메타레이블러)이 "이 신호가 수익날 확률"을 추정하고 그 **확률(신뢰도)을 그대로 position size로 사상**한다(높은 확률 = 큰 배분, 낮으면 0). 이는 우리 시스템의 도리#1(방향은 setup 소유·hard-veto 금지)과 정확히 정합하며, "등급·배수 곱" 대신 **단일 확률 → 단일 사이즈 함수**라는 정점 형태를 제시한다. (주의: 메타레이블링은 은탄환이 아님 — 2차 모델 자체가 과적합하면 false positive 억제가 무너진다는 실무 경고 존재. 우리 맥락에선 ML 2차 모델 신설이 아니라 **이미 있는 shrunk p_win을 사이즈의 단일 소스로 승격**하는 것으로 차용한다.) 출처: [Meta-Labeling — Wikipedia](https://en.wikipedia.org/wiki/Meta-Labeling) · [Why Meta-Labeling Is Not a Silver Bullet — QuantConnect](https://www.quantconnect.com/forum/discussion/14706/why-meta-labeling-is-not-a-silver-bullet/) · [Meta Labeling (A Toy Example) — Hudson & Thames](https://hudsonthames.org/meta-labeling-a-toy-example/)

**(B) Fractional Kelly + 파라미터 불확실성.** 실무 합의: 참 승률을 모르고 유한표본에서 추정하므로 **full Kelly는 과베팅**이며 이론적 max drawdown이 100%에 근접(1000 베팅 시뮬 50~80% DD). 거의 모두가 fractional Kelly(f*/2, f*/3)를 쓰며, 이는 기대성장과 변동성을 함께 줄이되 **확률 추정오차에 대한 손상을 크게 완화**한다. 소표본에서 승률 ±5%p 오차는 흔하고 그것이 사이즈를 3배 이상 바꾼다. **Sukhov(2026)의 Bayesian Kelly**는 파라미터 불확실성을 명시적으로 넣어 max DD를 40~60% 줄이면서 최적 성장의 85~95%를 유지 — ad-hoc fractional Kelly보다 우월. 결론: **Kelly는 상한·규율 프레임으로 쓰고, shrinkage/Bayesian이 institutional 구현**이다. 우리 Half-Kelly(0.5)+cap(5%)+neutral floor는 이 합의의 중앙값에 위치하며 정당하다. 출처: [Bayesian Kelly Criterion with Parameter Uncertainty — Sukhov (SSRN)](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6195358) · [Kelly Criterion: From Formula to Quant Practice — Coriva](https://coriva.eu.org/en/kelly-criterion-position-sizing/) · [Advanced Kelly Criterion — Prevayo](https://www.prevayo.com/blog/advanced-kelly-criterion-fractional-multi-market-prediction-markets)

**(C) EV 게이트·expectancy 정본**(flow research 흡수). `Expectancy = 승률×평균이익 − 패율×평균손실`(Van Tharp). "EV≤0이면 어떤 사이징으로도 수익 불가" = EV>0이 사이징보다 상위 필요조건. 승률 단독은 무의미하고 **승률×RR이 축**. breakeven WR = 1/(1+RR). 셋업 base-rate(외부 합의): 추세추종/돌파 = low WR(30~45%)·high RR(2~10), 평균회귀/역추세 = high WR(55~70%)·low RR(0.5~1.5). 이것이 §1.5의 prior 이분(trend/revert)의 문헌 근거다.

**(D) shrinkage = Bühlmann credibility 동형**(flow research 흡수). `prior+(raw−prior)·n/(n+k)`는 Bühlmann `Z·X̄+(1−Z)·μ`(Z=n/(n+k), k=EPV/VHM) 그 자체이며 Beta-Binomial 후행평균과 같은 것의 두 얼굴(Bailey 1950·Mayerson 1964의 확립 정본). **k는 임의 튜닝이 아니라 EPV/VHM으로 이론 정박 가능** — 현재 미배선인 `estimate_shrink_k_epv_vhm`(§1.5)이 이 경로다.

**(E) Limit fill adverse selection**(flow research 흡수). limit 주문은 "fill and be killed"(질 주문은 잘 채워지고 이길 주문은 안 채워짐)로 touch-fill 가정이 승률을 체계적으로 과대평가. 이것이 §1.5 정직화 lock(페이퍼 raw 상방편향)과 EV의 funding·fee drag 미반영(진단 5)의 외부 근거다. 출처: [arXiv 2407.16527](https://arxiv.org/pdf/2407.16527)

### 2-3 정점 재설계 — 단일 수학 체계

**설계 원리:** 진입 결정을 **하나의 목적함수(로그 자산 성장률 기대값 극대화)에서 유도되는 단일 파이프라인**으로 닫는다. 이질적 배수의 곱을 폐기하고, 메타레이블링의 side/size 분리를 골격으로 삼는다.

```
score  ──(캘리브레이션)──▶  p_win  ──(RR과 결합)──▶  EV  ──(게이트)──▶  Kelly 사이즈  ──▶ qty
```

**① score → p_win 캘리브레이션(현행 이산 등급 대체).**
연속 `gate_score`(side-neutral cond_sat 권위, §1.6)를 **캘리브레이션된 승률로 사상**한다. 등급 4-tier와 grade_sizing 이산 배수를 폐기하고, 이미 있는 shrunk p_win 체계로 흡수한다.
```
p_side = calibrate(gate_score)          # isotonic/Platt, 과거 체결 cohort 오프라인 학습(단조 강제)
p_win  = shrunk_p_win(engine, style, raw=engine_health.win_rate, n)   # §1.5 그대로
p̂     = combine(p_side, p_win)         # 두 승률 신호의 credibility-가중 결합(단일 확률로)
```
- `calibrate`는 **과거 체결 cohort(오프라인)로 학습·단조성 검증한 단조 함수**(직관값 아님) — 학습 표본이 부족한 구간은 shrinkage가 소표본을 방어(현행 default 0.5 prior와 연속적으로 연결). 검증 전 곱셈 경로를 병행 관측(record-only)하지 않고, 오프라인 검증 완료 후 등급 배수를 교체한다.
- 등급 라벨(A+/A/B/C)은 **표시·감사용으로만** 잔존(사이즈 결정에서 제거) — 이산 점프 소멸.

**② EV — funding·fee 편입.**
```
EV(R) = p̂ · RR − (1 − p̂) · 1R − cost_R(style, hold_time)
cost_R = (2·fee + funding·expected_hold) / risk_per_unit   # R 단위로 환산
```
- `fee_edge_gate`를 EV 축에 흡수(별도 게이트 → EV 항으로 통합). funding은 style별 예상 보유시간(scalp≈분·swing≈일)으로 곱한다(진단 5·자료조사 E 처방). 데이터 부재 구간은 보수적 상한(문헌 funding 중앙값)으로 shrinkage.
- **−EV 하드플로어는 유일 진입 차단 축으로 유지**: `EV < 0 → SKIP`. RR<1/coord/min_sl/risk/kill의 하드 캐스케이드는 불변(불변식).

**③ 사이즈 — 단일 Kelly 함수(배수 곱 폐기).**
```
f_kelly = (b·p̂ − (1−p̂)) / b          # b = RR (계획), p̂ = ①의 결합 승률
size_pct = clamp( fraction · f_kelly , [0, cap] )   # fraction=0.5 Half, cap=5%
qty      = (equity · size_pct · symbol_risk_mult) / risk_per_unit
```
- **곱셈 10-factor를 이 한 줄로 대체**한다. p̂가 이미 등급·conviction·confluence·EV의 정보를 흡수하므로 grade_factor·ev_size_mult·confluence_factor는 소멸(이중 카운팅 제거).
- **⚠️ b 정의 교체(공식 변경, 스케일 급변 위험)**: 현행 `compute_kelly_size`(kelly_sizing.py:13·136·241)는 `b = avg_win/avg_loss`(**이력 실현 R** payoff)를 쓰는데, 재설계 `f=(rr·p̂−(1−p̂))/rr`는 `b = RR`(**계획 RR**)이다. 같은 Half-Kelly 골격이라도 **b의 소스가 이력→계획으로 바뀌면 사이즈 스케일이 급변**할 수 있다(계획 RR은 대개 이력 payoff보다 크므로 f가 커지는 방향). 이는 리라벨이 아닌 **공식 교체**이므로, 교체(S3) 전에 **과거 체결·백테 패리티(스파인 C, one-path-two-clocks)로 사이즈 분포 발산을 오프라인 측정**하고 2-lens 적대 REFUTE로 확정한 뒤 곱셈 경로를 전면 교체한다(섀도우 병행 없음).
- "축소만" 배수들(damper·vol_target·style_regime·trend_phase·lves)은 **곱이 아니라 목적함수의 제약/조정으로 재편**: DD taper·vol targeting은 `fraction`을 낮추는 단일 스칼라로 결합(`min` 결합 유지, 기하 붕괴 방지), 국면/스타일 mismatch는 p̂ 자체를 낮추는 prior 조정으로(방향 veto 아님, 도리#1). 결과적으로 **모든 조정이 "확률을 바꾸거나 fraction을 바꾸는" 두 채널로만** 들어간다 — 로그 공간 가산성이 해석 가능해진다.
- Kelly의 neutral floor(2026-07-08 방식 확정) 유지: 死의 나선(0-fill) 방지.

**④ 파라미터 근거(직관 하드코딩 금지).**
- `fraction=0.5`: MTZ·Sukhov 합의 중앙값(자료조사 B). quarter도 이론 정당하나 half가 성장/DD 균형점.
- `cap=5%`: 현행 유지(파산확률 0 제약, 05_risk와 정합).
- prior(trend 0.40 / revert 0.55)·k(150/70): **문헌값 복귀가 목표**. 현 임시 0.505/5000은 과거 체결·백테 오프라인 검증으로 문헌값 적합성을 확인한 즉시 교체(un-gate 해제, §2-4 S1 — 알고리즘 보완분은 커밋 `ff48618`~`846b010`로 이미 반영). k는 `estimate_shrink_k_epv_vhm`로 EPV/VHM 이론 정박(자료조사 D).
- `calibrate`: 과거 체결 cohort 오프라인 학습·단조성 검증 후 교체 투입(검증 전 병행 관측 없음, shrinkage로 소표본 방어).

**의사코드(정점 진입 결정 함수):**
```python
def decide_entry(signal, ctx, snapshot) -> EntryDecision:
    rr = compute_rr(entry, sl, tp1, side)          # §1.4 그대로
    if rr is None: return SKIP("no_rr")

    p_side = calibrate(gate_score(signal, snapshot))          # ① 연속 승률(등급 대체)
    p_win  = shrunk_p_win(engine, style, health.win_rate, n)  # §1.5 그대로
    p_hat  = credibility_combine(p_side, p_win)               # 단일 확률

    ev = p_hat*rr - (1-p_hat)*1.0 - cost_R(style, hold)       # ② funding/fee 편입
    if ev < 0: return SKIP(f"neg_ev {ev:.2f}R")               # 유일 차단 축(+하드캐스케이드)

    frac = base_fraction * dd_taper(ctx) * vol_target(snapshot)  # min결합→단일 스칼라
    f    = (rr*p_hat - (1-p_hat)) / rr                        # ③ 단일 Kelly
    size_pct = clamp(frac * f, 0.0, kelly_cap)
    qty  = equity * size_pct * symbol_risk_mult / risk_per_unit
    qty  = apply_caps(qty)                                    # notional·abs·total-margin (§1.11 유지)
    return ENTER(qty, leverage=resolve_leverage(...), grade=label_for_audit(p_hat))
```

**불변식 준수 확인:** 실거래 차단(broker dumb·mainnet 3중 게이트) 불변 · kill_switch는 evaluate_order 최종 게이트로 우회 불가 · 발주 seam 1개(OrderRequest 조립점) 유지 · regime/macro/style은 p̂를 낮추는 soft prior로만 진입(방향 hard-veto 0).

**교차 계약 (04·05·06 공통 SSOT — lead 판정 2026-07-10):**
1. **R 좌표계 SSOT**: 회계 R = **SL-거리 기반(현행) 유지**. fee/funding 비용 반영은 **EV의 `cost_R` 항 단일 지점**(위 §2-3 ②)에서만 한다. 06의 "fee-inclusive R 재정의"는 **cost_R와의 이중반영 위험으로 기각**(대안 기록만) — 06의 손익비대칭 근본 레버는 "**최소 스톱거리 하한(왕복 fee 대비)**"으로 확정한다.
2. **사이징 캡 단일 계약(`apply_caps`)**: 최종 size = `min(Kelly f_frac[cap 5%], per-trade effective_max_risk_per_trade_pct 1.5%, heat 6% 여유, margin budget)`. 04 재설계의 Kelly cap 5%는 **상한일 뿐**이고 실효 바인딩은 05의 per-trade **1.5%**(C10)·heat **6%**(B8)·총증거금 예산(B9)이다. "04만 따르면 Kelly 5%로 키운 뒤 05에서 대량 차단되는 이원화"를 §2-3 의사코드의 `apply_caps` 한 계약으로 봉합한다(05 §1-2 참조).
3. **combined_mult 정본 = 10-factor**(ev·seq·kelly·damper·grade·lves·confluence·vol_target·style_regime·trend_phase; §1.10 / executor.py:2313, 호출 :848). 05·08의 "8-factor" 서술은 문서 drift다(05의 "lev" 표기는 "lves" 오기).

### 2-4 이행 경로

정점은 골격 폐기가 아니라 **"곱셈 사이징 → 단일 확률-EV-Kelly 체계"로의 완결**이다. **이행 원칙(전면 교체)**: 각 단계는 ①검증(과거 체결·백테 replay·2-lens 적대 REFUTE·pytest)을 **교체 전 오프라인 완료** → ②기존 파일 수정 or 삭제 후 신규(전면 교체) → ③교체 후 구 로직·이행용 플래그 잔존 금지. 의존 순서는 유지하되 각 단계 = 교체 슬라이스다(섀도우 병행·record-only 관측·측정 게이트 후 실배선 없음).

| 단계 | 교체 작업(기존 수정/삭제 → 신규 전면) | 오프라인 검증(교체 전 완료) |
|---|---|---|
| **S0** | `fee_edge_gate`를 삭제하고 `entry_ev`에 `cost_R`(funding/fee) 항을 편입 — 별도 게이트 → EV 항 단일화 | 과거 체결 flip replay로 fee_edge 대비 발산 오프라인 측정 + 2-lens REFUTE → 확정 후 게이트 삭제·EV 항 교체 |
| **S1** | `win_prior.py` env default를 문헌값(0.40·k150/70)으로 교체 + `estimate_shrink_k_epv_vhm` 배선(k EPV/VHM 정박). 임시 0.505/5000·un-gate 잔재 삭제 | 과거 체결·백테 오프라인으로 문헌값 적합성(추세 차단 재도입 시 net-R 개선) 검증 → 확정 후 **즉시 교체(un-gate 해제)**. 회귀가드 `test_trend_scalp_ungate_baseline_default` 갱신 |
| **S2** | `classify_grade`/`grade_sizing` 이산 배수 경로를 삭제하고 `calibrate(gate_score)→p̂` 연속 사상으로 교체. 등급 라벨은 감사 표시용만 잔존 | 과거 체결 net-R cohort로 calibrate 단조성 오프라인 검증 → grade_factor 이산 점프 소멸 확인 후 교체 |
| **S3** | 곱셈 `_compute_combined_mult`(10-factor) **전면 삭제** → 단일 Kelly `f=(rr·p̂−(1−p̂))/rr`로 교체. **구 factor 코드(grade_factor·ev_size_mult·confluence_factor 등)·FLOOR 잔재 삭제**, 축소배수는 fraction/prior 2채널로 재편 | 과거 체결·백테 패리티(스파인 C, one-path-two-clocks)로 사이즈 분포 발산 오프라인 측정 + 2-lens 적대 REFUTE → 확정 후 곱셈 경로 삭제·단일 Kelly 전면 교체 |
| **S4** | conviction/entry_evidence record-only 필드·소비 코드 삭제(via-negativa) | grep 소비처 0 오프라인 확인 후 삭제 |

**선결 의존성(의존 순서 유지, 각 단계 = 교체 슬라이스):** S2·S3의 파라미터(calibrate·prior·k)는 **과거 체결·백테 패리티(F2 해소, 스파인 C)로 교체 전 오프라인 확정**한다 — 라이브 cohort 축적·섀도우 병행을 기다리지 않는다. 검증 표본이 부족한 구간은 shrinkage(이론 prior)가 소표본을 방어하되, 이는 이행용 임시 배선이 아니라 통계적 방어이며 교체 후에도 잔존 로직이 아니다. 추세형 EV 차단 재도입(S1)은 과거 데이터로 문헌값 적합성이 확인되면 **즉시 교체**한다(알고리즘 보완분은 커밋 반영 완료).

////

## 정오표 (Wave 3 실측, 2026-07-12)

> 본문(Part 1·Part 2)은 2026-07-10 Grok 검수 스냅샷 그대로 **무수정**(고정 스냅샷 원칙). 아래는 Wave 3 실측·구현이 갱신한 사실만 append 기록한다. 판정 SSOT = `flow_V2/04_entry/{research,plan}.md`(판정을 요약 전재, 재해석 없음) + `trade/entry/DESIGN.md`(구현 후 living map).

| # | 구 서술(백서 위치) | 실측 판정 | 근거 |
|---|---|---|---|
| 1 | Part 1 §1.0~1.12 전체의 executor.py 라인 참조(246·461·960·1016·1034·2158·2313·2348 등) | **stale.** E2(커밋 `56d3eba`)로 executor 본체가 `trade/entry/executor.py`로 이주(byte-identical). 이주 직전 1차 정정 매핑(구 `engine/execute/execution/executor.py` 기준) = `execute_signal` 246→247 · `_execute_signal_locked` 461→488 · OrderRequest seam 960→988 · `evaluate_order` 1016→1044 · `submit_order` 1034→1062 · `_compute_combined_mult` 2158→2187 · `_position_size` 2348→2400 · `_apply_seq_gate` 1759→1787. 이 매핑조차 후속 E3(fee_edge_gate 삭제)·E6(11-factor 곱 전면 삭제)의 구조 변경으로 다시 stale — 라인 추적 대신 **현재 코드 위치 = `trade/entry/executor.py`, living map = `trade/entry/DESIGN.md`** 를 SSOT로 삼는다. | research.md §B("0-D 정정" 매핑표) · plan.md E2 행 |
| 2 | §1.10/§2-1 "combined_mult = 10개 배수의 곱"(SYSTEM_FLOW_MAP "8"·docstring "9"와도 불일치) | 실측(§B-1) = **11-factor**(`consensus_factor`가 누락돼 있었음, 구 `_compute_combined_mult` :2365-2369). 이후 **E6(커밋 `14c3215`)에서 11-factor 곱 자체를 전면 삭제**하고 단일 Kelly `f=(rr·p̂−(1−p̂))/rr`로 교체 — `combined_mult`·`grade_factor`·`ev_size_mult`·`confluence_factor` 등은 더 이상 코드에 존재하지 않는다. §2-1 진단1·§2-3 의사코드는 **설계 논거로서만 유효**하고 구현 현황 서술이 아니다(combined_mult 관련 문장은 이 시점부터 역사 기록). | research.md §B-1("실측 11-factor") · plan.md 설계판정 #3 · `trade/entry/DESIGN.md`("E6: 단일 Kelly") |
| 3 | §2-4 S0 "`fee_edge_gate`를 삭제하고 `entry_ev`에 `cost_R` 항을 편입" | E3(커밋 `74a55b6`) 실측 = **삭제가 아니라 재배치**: 모듈 파일은 삭제됐으나 breakeven 승률상한 **0.45 ceiling 게이트는 `trade/entry/gate_policy.py`에 존치**(구 `fee_edge_gate._breakeven_ceiling` 승계, env `CRYPTO_FEE_EDGE_BREAKEVEN_CEILING`). 비용 소스만 `cost_R` 단일 지점으로 통일. **parity 조건이 존재**: cost_R에 slippage(0.0005) 미포함 시 revert 계열 53%가 무음 개방(사후 net-R −0.547R, 전부 −EV) — slippage 포함이 채택의 필수 전제였다(§2-4 S0을 조정 3건 없이 "삭제"로만 읽으면 오해 소지). funding 항은 side_sign·settle 교차횟수 기반(scalp/day=0)이며 아직 미확정 배선(dormant). | research.md §C("구조 등가"·"필수 조정 3건") · `trade/entry/DESIGN.md`("fee_edge = 삭제가 아니라 재배치") |
| 4 | §1.5/§2-3④/§2-4 S1 "문헌값(prior 0.40·k 150/70) 복귀가 목표" | **문헌 수치 정박 자체가 없음을 확정**(갭 D 조사, §A-4): k=150/70은 외부 문헌에 없는 내부 판단값이었다 — 유일한 원리 경로는 `estimate_shrink_k_epv_vhm`(EPV/VHM)의 **자체 데이터 정박**이지 "문헌값을 그대로 대입"이 아니다. E4 실측(2026-07-12) = Stage-2 추세 WR n=16·WR 0.438 CI[0.23,0.67]가 breakeven 관통 + net-R 악화(−0.143→−0.252R) → **복귀조건 미충족 확정, un-gate(prior 0.505/k 5000) 유지**. k̂(EPV/VHM) 실측 = 0.7~33(스펙 의존 요동, 미식별). 재측정 조건 = 추세 엔진별 n≥10~20. | research.md §A-4(갭D) · plan.md 설계판정 #1·E4 행 |
| 5 | §2-3① "`p_side = calibrate(gate_score)`" — 등급 대체 캘리브레이션 신설 절 | E5 실측(2026-07-12) = **기각**: `gate_score` 영속 커버리지 0%(전건 로그 부재), 최선 proxy(`sq_score`) AUC 0.529(순열 p=0.595 무변별) — 이산 tier도 비단조(A+ 1.20× WR 0.444 ≈ C 0.25× WR 0.457, 4.8배 배분 역전). **재설계 = p̂=shrunk win_prior 단독**(calibrate 없이 이산 점프 소멸을 달성). calibrate는 재측정 데이터 축적(entry_score close-레코드 영속 개시, 커밋 `f7fb359`) 후에나 재평가 대상. | plan.md E5 행 |
| 6 | §2-3③ 의사코드 `size_pct = clamp(fraction·f_kelly, [0, cap])`(floor 미명시) | E6 실측 = **floor=0 채택 확정**(구 neutral floor 1.5% == per-trade cap 1.5% 충돌 실측 — floor 유지 시 effective 사이즈가 상수 1.5%로 붕괴해 Kelly가 장식화됨). EV≥0 게이트 통과가 `f ≥ cost_r/rr > 0`을 구조 보장해 0-fill 나선 재발 없음. 교체 후 구조 확정: **per-trade cap(1.5%)이 상방을 지배**(Kelly cap 5%·consensus 상방은 86% 캡 바인딩에 흡수) — 실질 변별은 **하방(축소축·scout)에서만** 일어난다(effective 신/구 median 1.25×, >2× 발산 0건). | research.md §D("floor 충돌"·"캡 바인딩") · `trade/entry/DESIGN.md`("E6 구조 확정: per-trade cap이 상방 지배") |
| 7 | §1.7 scout_only "`sizing_policy.grade_curve=="scout_only"`이면 등급 C 강제"(암묵적으로 grade tier 취급될 소지) | scout 0.25×는 **grade tier가 아니라 탐사 예산 계약**으로 존치(`executor._SCOUT_SIZE_MULT`, 신설 엔진 R-fire를 전략R scout으로 자동 흡수 온보딩하는 계약). E6 최초 구현이 이 구분을 소실했다가 lead 검수로 복원(커밋 `14c3215` 후속 수정) — grade와 scout이 결합돼 있던 §3-J latent-coupling 사례로 기록. | `trade/entry/DESIGN.md`("scout 0.25× = 품질 tier 아닌 탐사 예산 계약") |
