---
type: session_result
status: implemented_pending_review
updated: 2026-09-08
tags: [S03, v2-rebuild, economic-geometry, risk, entry, add-lane, baseline-demotion]
---

# S03 — 공통 경제기하·진입 허용영역 (구현 증거)

계약 = `01_flow_V3/DESIGN_V2_REBUILD.md` §7 · §11 S03 · §15.2(수치 계약 구속 해제) ·
§15.4(R4 — 위험 비율이 스톱을 결정하지 않는다). 사전 지도 = `01_flow_V3/06_risk/research.md`
§"2026-09-08 — S03 사전 지도". 브랜치 `feature/v2-rebuild`(기준 HEAD `8cbb5476`). **커밋하지 않음**
(lead 검수 후). PLAN/CHECKLIST 체크 표시 없음.

---

## 1. 변경 파일과 요지

### 신규 (계약 타입 1개)
| 파일 | 요지 |
|---|---|
| `00_auto_trade/src/auto_trade/risk/economic_geometry.py` (961줄, 신규 — 검수 반영 후) | **계약 타입 정의 위치.** `EconomicGeometry`(frozen, 단위 명시) · `GeometryVerdict{FEASIBLE,INVALID}`(검수 14: 도달 불가였던 `WAIT` 제거 — 대기는 05 소유) · `EntryGeometryPolicy` · `BaselinePolicy`/`BaselineInputs`/`BaselineLane`/`BaselineComparison` · `solve_economic_geometry()`(pure·total) · `planning_stop_distance()` · `sizing_coordinate()`/`sizing_risk_per_unit()`(영역 3 지점 공용 자). `strategy.models.Side` 외 어떤 층도 import 하지 않아 `scenario→risk→entry→scenario` 순환을 만들지 않는다. |

### 수정 (P/ = `00_auto_trade/src/auto_trade/`)
| 파일 | 요지 |
|---|---|
| `P/scenario/feasibility.py` | `ExecutionFeasibility.r_denominator_quote` **필수 필드** 추가(불일치 (b)의 뿌리) + `conservative_cost_tail_quote` · `cost_tail_r_for(denominator)` 환산 API. 분모 없이는 생성 불가(fail-closed). |
| `P/scenario/feasibility_builder.py` | 두 산출 경로(VALID·UNUSABLE) 모두 `r_denominator_quote=risk_per_unit` 을 싣는다. |
| `P/risk/engine.py` | 정책 역산 스톱(`risk_fraction/target_notional_fraction`)·RR 게이트·`max_entry_cost_r` 게이트 블록(약 215줄)을 **경제기하 1회 호출**로 대체. 엣지 LCB·`edge_sizing` 에 **단일 R**(|사이징 좌표 − 무장 스톱|)로 환산한 tail 을 먹인다(검수 3). 승인/거부 모두 `RiskDecision.geometry` 를 싣고, 승인은 `geometry_digest` 를 싣는다. maker resting 지정가는 옛 drift 배수 대신 **유효 가격 영역**으로 판정. |
| `P/risk/management.py` | ADD 레인이 같은 계약을 읽는다(스톱만 `armed_stop_override=position.current_stop` — no-retreat 보존). 목표 fee floor + RR 두 블록 → 계약 1회. 사다리 rung 은 좌표를 재유도하지 않고 `geometry.adverse_entry` 를 읽는다. `resolve_leg_sizing` 에 R_pos 환산 tail 명시. |
| `P/risk/models.py` | `RiskApproval.geometry_digest` · `RiskDecision.geometry` 추가. 강등 4다이얼(`min_reward_to_risk`·`max_entry_cost_r`·`max_fill_risk_drift`·`target_notional_fraction`)에 강등 배너·필드별 주석. |
| `P/risk/sizing.py` | `resolve_leg_sizing(execution_cost_tail_r=…)` 파라미터 — 호출자가 이 거래의 R 로 환산한 tail 을 넘겨 `edge_sizing` 이 두 번 불려도 위험 비율이 갈라지지 않는다. 미지정 시 `geometry.stop_distance_quote` 로 자체 환산. |
| `P/entry/execution_policy.py` | `entry_region_verdict(max_fill_risk_drift=…)` → **`region_span_mult=…`**(역할 분리). `resolve_entry_execution(region=…)` — post-only join 클램프가 밴드가 아니라 **트리거가 선언한 유효 영역**을 쓴다(DOC-LOCK `:995-1000` 봉합). |
| `P/entry/models.py` | `target_near_edge(intent)` 헬퍼(06 승인과 07 체결 재검이 같은 목표 끝을 읽게). |
| `P/app/entry_execution.py` | feasibility 생산 분모 = `planning_stop_distance(...)`(4곳 인라인 복제 제거). 영역 호출 파라미터 개명 + `region` 을 resolver 로 전달. 체결 재검 5종 재구성: 목표 수수료 하한·고정 drift 상한 제거, **실현 좌표 경제기하 재해**(`entry_geometry_invalid_at_fill`)와 **실현 좌표 자원 재평가**(`entry_fill_allocation_unfit` — 검수 9) 도입. |
| `P/app/opportunity_gate.py` | 04 후보 조립은 `planning_stop_distance`(생산 분모), 심볼 점유 판정은 `sizing_risk_per_unit`(영역 공용 자 — 검수 10), arbiter 후보에는 `risk_per_unit_quote`(06 이 나눌 자)를 실어 보낸다 — `net_lcb_after_execution_cost` 가 06 과 같은 R 단위로 랭킹. 기하 정책 주입 수용. |
| `P/scenario/arbiter.py` · `P/risk/edge_policy.py` | `OpportunityCandidate.risk_per_unit_quote`(선택 필드, 0/비유한 거부) + `_rank` 가 그 자로 비용을 환산. 미지정이면 종전 거동(단위테스트·도구 호환). |
| `P/app/manage_execution.py` | ADD 체결 재검: 목표 수수료 하한·drift 상한 → `add_geometry_invalid_at_fill`. drift 는 관측 로그로만 남긴다. |
| `P/app/bootstrap.py` | **최소 변경(6+/30-)**: `StructuralTargetPolicy` 로의 `min_reward_to_risk`·`stop_fraction_by_style` 주입 철회 + 죽은 헬퍼 `_stop_fraction_by_style` 과 dead `import math` 제거. 다른 조립 경로 무변경. |
| `P/scenario/geometry_primitives/structural_target.py` | 2026-09-05 "두 번째 하한"(RR 사전필터) 철회 문서화. 사전 지도 latent coupling 1(티어 ±40% 오차)이 **패치가 아니라 결합 제거로** 사라진 이유 기록. |
| `P/learn/risk_decisions.py` | 사유 census 계약 문서 갱신(경제기하 사유는 이제 단독 반환이 아니라 누적 목록에 합류 · 강등 다이얼 사유는 pre-S03 행 전용). |

테스트 수정 8파일: `tests/auto_trade/risk/{test_engine,test_management_intent,test_units_models,test_venue_quantity_filter}.py` ·
`tests/auto_trade/scenario/test_edge_arbiter.py` · `tests/auto_trade/app/{test_entry_execution,test_manage_add_execution,test_opportunity_gate,test_bootstrap_runtime}.py`.

> **경계 사고 1건과 그 교정(정직 기록):** 사유 라벨을 `scripts/ops/desk_data.py` 에 추가했다가,
> `git status` 로 그 파일이 **동시 진행 중인 S16a 슬라이스**의 편집 대상임을 확인하고 내 hunk 를
> 전량 되돌렸다(현재 그 파일에 내 변경 0 — `git diff | grep S03` 무결과 확인). 데스크 라벨 배선은
> 아래 §6 미해결로 넘긴다.

---

## 2. 재현 테스트 (실패 → 통과)

세 테스트를 **먼저** 작성해 red 를 확인한 뒤 구현했다.

```
tests/auto_trade/risk/test_engine.py::test_pre_map_case_a_sizing_reference_re_prices_the_reward_geometry
tests/auto_trade/risk/test_engine.py::test_pre_map_case_b_tail_is_priced_with_its_production_denominator
tests/auto_trade/risk/test_engine.py::test_the_execution_tail_price_follows_the_denominator_it_was_produced_with
```

> **ID 정정(검수 S2-5, 2026-09-08):** 이 자리에 적혀 있던 세 ID 는 검수 시점 트리에 **존재하지
> 않았다**(아래 red 증거 블록이 그 이름들을 그대로 인용하고 있다 — 그 이름이 왜 사라졌는지는
> 미확인이며, 여기서는 **현 트리의 실제 노드 ID** 로 교체하는 것까지만 한다). (a)(b) 두 재현은
> 검수 반영 과정에서 **사전 지도 수치를 직접 단언하는** 전용 테스트로 승격됐다(아래 §7-2).

**red 증거(구현 전):**
```
E       TypeError: ExecutionFeasibility.__init__() got an unexpected keyword argument 'r_denominator_quote'
=========================== short test summary info ===========================
FAILED tests/auto_trade/risk/test_engine.py::test_sizing_reference_re_evaluates_the_reward_geometry_at_the_approved_anchor
FAILED tests/auto_trade/risk/test_engine.py::test_a_sizing_reference_past_the_target_cannot_pay_the_round_trip
FAILED tests/auto_trade/risk/test_engine.py::test_execution_tail_converts_with_the_denominator_it_was_produced_with
3 failed, 70 deselected in 0.58s
```

**green 증거(구현 후, 같은 3건):** `3 passed, 89 deselected in 0.41s`

반례 커버(모두 green): LONG/SHORT 대칭 · 넓은 무효화 · 티어 변화(`test_r4_tier_sizing`) · 호가 밴드 밖
(`passive_limit_outside_entry_region`) · targetless · maker 가격 · 부분 ADD · sizing_reference 변경 시 RR 재평가 ·
R 분모 환산 동일성.

---

## 3. pytest 요약행 원문 + safety check

**지정 묶음(프롬프트 명령 그대로):**
```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/scenario tests/auto_trade/risk tests/auto_trade/entry/test_execution_policy.py tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_entry_event_axis.py
```
```
625 passed in 38.37s
```

**전체 `tests/auto_trade`:**
```
6565 passed, 1 skipped in 257.80s (0:04:17)
```
(기준선 대조: 같은 명령의 직전 실행도 `6565 passed, 1 skipped` — 신규 실패 0.)

> **검수 반영 후 재실행(2026-09-08, 이 절의 최종 수치):**
>
> 지정 묶음(`tests/auto_trade/entry` 전체 포함 · `learn/test_risk_decision_contract.py` 추가):
> ```
> 741 passed in 69.67s (0:01:09)
> ```
> 전체 `tests/auto_trade`:
> ```
> 6584 passed, 1 skipped in 384.02s (0:06:24)
> ```
> safety invariant check:
> ```
> safety invariant check: PASS
> ```
> 검수 반영 착수 시점의 같은 전체 명령은 `11 failed, 6561 passed, 1 skipped`(전부
> `test_risk_limits_tuning.py` 의 시그니처 변경 파생)였고, 최종 실행에서 **신규 실패 0**이다.
> 순증 테스트 = +20(§7-2 신규) — 6564 → 6584.

**safety invariant check:**
```
$ ./.venv-win/Scripts/python.exe -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --skip-env-keys
safety invariant check: PASS
```

**import 검증:** 변경 14 모듈 + 신규 1 모듈 전부 `import` 성공. AST 기반 미사용 import 스캔 결과 0건
(작업 중 발견된 3건 — `engine.Side`·`manage_execution.DEFAULT_ENTRY_GEOMETRY_POLICY`·`bootstrap.math` — 제거).
신규 파일 TODO/FIXME/placeholder/`pass` 0건.

---

## 4. (a)(b) 수정 전후 수치

### (a) `sizing_reference` 변경 뒤 보상 기하 재평가 없음
좌표: 밴드 [99,101] · ref 100 · 무효화 97 · 목표 106.

| sizing_reference | 판정 앵커 | 승인 좌표 | RR(판정) | 수정 전 결과 | 수정 후 결과 |
|---|---|---|---|---|---|
| (없음) | 101.0 | 101.0 | 1.25 | 승인 | 승인 (`gross_rr=1.25`, 순보상 +4.899) |
| 103.0 | **101.0**(구) / **103.0**(신) | 103.0 | **1.25 → 0.50** | 승인(진짜 RR 0.50 을 1.25 로 오판) | 승인, `sizing_entry=adverse=103.0`, `gross_rr=0.50`, 순보상 +2.897 |
| 105.9 | **101.0**(구) / **105.9**(신) | 105.9 | **1.25 → 0.011** | **승인**(목표 106.0 대비 보상 0.10 < 왕복 수수료 0.106 = 확정 손실) | **거부** `target_cannot_pay_round_trip`, 순보상 **−0.0059** |

수정 전 실측(구 코드 probe): `sizing_reference 105.9 allowed True reasons () approved 105.9 stop 97.0`.

### (b) feasibility tail 의 R 분모 부풀림
좌표: ref 100 · 무효화 99.8(논지 R 0.20) · day base_r 0.01 · target_notional 1.0 · tail 0.30R · 목표 101.5.

| 항목 | 수정 전 | 수정 후 |
|---|---|---|
| tail 금액 환산 | `0.30 × 무장 R 1.00` = **0.300** (5배) | `0.30 × 생산 분모 0.20` = **0.060** |
| 판정 앵커 | 100.30 | 100.06 |
| 무장 스톱 | 99.00 (정책 역산) | **99.80** (구조 무효화) |
| RR | 0.923(옛 앵커·옛 정책 스톱) | **7.20**(단일 R 분모) |
| 판정 | **거부** `reward_to_risk_below_floor` | **승인** (cost_r 0.6156) |

분모 항등식: `feasibility.cost_tail_r_for(1.0) = 0.06`, `cost_tail_r_for(0.20) = 0.30` — 금액은
소비자의 R 과 무관하게 0.060 하나다.

---

## 5. 기준값(baseline)으로 강등한 다이얼과 남은 소비자

| 다이얼 | 강등 전 역할(폐지된 게이트) | 강등 후 남은 소비자 |
|---|---|---|
| `risk.min_reward_to_risk` (1.2) | 06 진입·ADD `reward_to_risk_below_floor` 거부 | `BaselinePolicy`(비교 계산) **뿐**. 04 `StructuralTargetPolicy` 주입도 철회. |
| `max_entry_cost_r` (0.33, `risk/models.py` 하드코딩) | 06 `entry_cost_over_fee_floor` 거부 | `BaselinePolicy` · 04 목표 **선택**(`StructuralTargetPolicy.max_cost_to_reward` — 거부가 아니라 "더 먼 목표로 밀기") · 08 `PayoffConfig.min_stop_fee_mult`. 진입/ADD 판정 경로에서는 0. |
| `risk.max_fill_risk_drift` (1.8) | 체결 시 `entry_risk_drift_exceeded_at_fill` / `add_risk_drift_exceeded_at_fill` 거부 + passive 지정가 사전 거부 | `BaselinePolicy` + **관측 기록**(`fill_risk_drift` 는 원장에 계속 기록). 진입 허용영역 스팬 역할은 별도 이름 `EntryGeometryPolicy.reclaim_region_span_mult`(기본 1.8, UNMEASURED CARRY-OVER)로 분리. |
| `risk.target_notional_fraction` (1.0) | 스톱 역산(`stop = risk_fraction / 이 값`) | `BaselinePolicy` **뿐**. 스톱은 구조 무효화∧노이즈 완충 경계가 소유. |

폐지된 사유 토큰(현 런타임 미발생, 과거 원장 행에는 존속): `reward_to_risk_below_floor` ·
`entry_cost_over_fee_floor` · `target_reward_under_fee_floor` · `target_reward_under_fee_floor_at_fill` ·
`entry_risk_drift_exceeded_at_fill` · `add_risk_drift_exceeded_at_fill` · `passive_limit_risk_drift_exceeded`.

신규 사유 토큰(검수 반영 후 최종): `target_cannot_pay_round_trip` ·
`adverse_entry_through_armed_stop` · `armed_stop_not_on_loss_side` · `economic_geometry_degenerate` ·
`entry_geometry_invalid_at_fill` · `entry_fill_allocation_unfit` · `add_geometry_invalid_at_fill` ·
`passive_limit_outside_entry_region`. (`stop_cannot_pay_round_trip` 은 검수에서 삭제 — §7-1 항목 1.)

강등을 대신하는 것은 **유도된 배제 조건 1개**(임의 배수 0개): `net_reward <= 0`(정확히 맞아도
손실). 첫 판이 함께 두었던 `cost_r >= 1` 은 검수에서 **잘못된 필요조건**으로 확인돼 삭제됐다
(§7-1 항목 1 — 비용/스톱 비율은 분포의 부호를 결정하지 못한다). 기대값 판정은 캘리브레이션 엣지
LCB 가 소유하며, 그 LCB 가 읽는 비용이 이제 정직한 분모(단일 R)로 환산된다. 자원 조건(증거금·
청산 버퍼)은 06 의 min-combine 과 체결 시 재평가(§7-1 항목 9)가 소유한다.

---

## 6. 미해결·보류 (lead 판정 필요)

1. **[S1 · 라이브 영향 미측정] 스톱 폭 하한 소멸.** `target_notional_fraction` 역산 스톱이 사라지면서
   스타일당 1.00%/0.50% 였던 **스톱 폭 하한이 없어졌다**. 얇은 무효화를 선언하는 무기(L1 계열)는 이제
   훨씬 큰 명목가를 요구하고, 그것을 잡는 것은 min-combine 의 명목·증거금·레버리지 캡과
   `min_size_fraction_of_intent` 먼지 바닥뿐이다. §15.2·§15.4 의 명시 지시에 따른 결과이며,
   **유효 하한과 그 사이 구간의 비용 부담은 검수 반영에서 유도·실측했다(§7-3)** — 남은 미측정은
   로스터별 실제 스톱 폭 분포와 그에 따른 사이즈 변화다(리플레이 대조는 S04 선행 필요).
2. **[S1 · 미측정] 비용 비율 구간의 신규 통과분.** 옛 `max_entry_cost_r` 가 막던 `cost_r > 0.33`
   거래가 이제 통과한다(검수 1 로 `cost_r >= 1` 상한도 폐지됐으므로 **상한 자체가 없다**). 그
   빈도·손익은 미측정이며, `RiskDecisionRecord.geometry_json`(검수 6)이 그 census 를 durable 로
   생산한다 — 집계 소비자는 아직 없다(아래 4번).
3. **[S1 · 미측정] 체결 시 실현 위험 상한의 성격 변화.** 고정 1.8배 대신 **경제 조건**(실현 좌표에서
   왕복 비용을 갚는가)과 **자원 조건**(실현 좌표에서 승인 레버리지가 청산 버퍼를 지탱하는가 —
   검수 9)이 판정한다. 목표가 멀고 자원이 남으면 예산의 2배 위험으로 체결돼도 통과한다(승인
   **수량**은 불변 — 리사이즈 없음). 고정 배수 상한이 사라진 것은 사실이고, 실현 배수 분포는 계속
   기록되므로 사후 재보정이 가능하다.
4. **[S2 · 배선 미완] 데스크·리포트 소비자.** 신규 사유 토큰 8종(검수 반영 후 목록 = §5)의 한국어 라벨과
   `geometry.baseline.would_deny` 집계가 `scripts/ops/desk_data.py` 에 아직 없다. 그 파일은 이 세션 중
   S16a 슬라이스가 편집 중이라 손대지 않았다(§1 경계 사고 기록). `scripts/analysis/daily_self_review.py`
   의 `RR_GATE_SHARE`(`reward_to_risk_below_floor` 비중 임계)도 강등 후 항상 0이 된다 — 같은 이유로 보류.
5. **[S3 · 문서 낡음] `P/manage/secondary.py`(96·189·610행)·`P/manage/service.py`(2846행)·
   `P/weapons/R_gex_reversal_scalp/manifest.py`(48행)** 이 폐지된 `target_reward_under_fee_floor`
   게이트를 현재형으로 서술한다. `P/manage/**` 는 이 슬라이스의 수정 금지 경계라 손대지 않았다.
6. **[해소됨 — 검수 10]** `EntryGeometryPolicy` 는 이제 `entry.reclaim_region_span_mult` 로 등록되고
   bootstrap 이 **한 객체**를 진입 tick·04 게이트·06 에 주입한다(`test_the_reclaim_region_span_is_one_injected_policy`).
   기본값 1.8 은 여전히 UNMEASURED CARRY-OVER 다 — 재보정 입력은 reclaim 확정 체결의 실현 위치 분포.
7. **[부분 해소 — 검수 6]** 기하의 **값**은 `RiskDecisionRecord.geometry_json` 으로 durable 착지했다
   (ENTRY·ADD 두 레인, 거부 행 포함, additive migration). 다만 `RiskApproval.geometry_digest` 자체는
   `infra/effect_store.py` 스키마에 컬럼이 없어(마이그레이션 동반 = 이 슬라이스 범위 밖) **원장 축
   대조만** 가능하다. 체결 시 게이트는 재유도 대신 승인이 남긴 durable 사실
   (`read_approved_stop_price` / `read_approved_unit_risk` / `read_approved_leverage`)을 읽는다.
8. **[미확인]** (a)(b) 두 불일치의 **라이브 발생 빈도·손익 영향**은 사전 지도와 동일하게 여전히 미확인이다.
   본 슬라이스는 코드 정합성만 교정했고 성과 주장은 하지 않는다.

---

## 7. 검수 반영 (2026-09-08 · 3 렌즈: Codex gpt-6-astra 모델-독립 `dissent` · quant-reviewer opus · safety-auditor opus)

세 렌즈 모두 **S0 0 건**. 아래는 lead 가 합친 accepted 목록(항목 1~14)의 이행 기록이다. 캡을
임의 하한으로 복원한 항목은 없다(§15.2 유지).

### 7-1. 코드에서 무엇이 바뀌었나

| # | 지적 | 반영 |
|---|---|---|
| 1 | `cost_r >= 1` 은 잘못된 필요조건(반례: cost_r 2 인데 +18R/−3R, E[log] +0.0675) | `stop_cannot_pay_round_trip` **삭제**. `cost_r` 은 기록값으로만 남고 어떤 분기도 읽지 않는다. 유일한 배제 조건 = `net_reward <= 0` 이며, 그 적용 범위(단일 목표·전량 청산·비용 정확·TP1 근단만 읽음)를 계약 주석에 명시. |
| 2 | 비용 모델이 수수료만·양 다리 명목가 동일 근사 | `RiskLimits.latency_leg_cost_fraction` + `round_trip_cost_fraction`(= fees + 2λ) 도입, 06/ADD/체결 재검이 그 합을 문다. 방향별 정확식 `net = (1∓φ)T − (1±φ)e` 로 교체(φ = 왕복/2) — 다리마다 자기 명목가. 04 tail 이 **진입 다리만** 덮는다는 사실을 `feasibility.py` 계약 주석에 명시. 체결 재검은 tail 0(진입 슬리피지는 이미 실현) + 남은 왕복 비용만 청구. |
| 3 | R 분모 2 개(판정 앵커 vs 사이징 좌표) | `EconomicGeometry.risk_per_unit_quote = |sizing_entry − armed_stop|` **단일 자**. 엣지 LCB 환산·수량·승인 위험액·ADD·감사 기록(`entry_service` `arming_state`)이 전부 이 자를 쓴다. 04 arbiter 도 `OpportunityCandidate.risk_per_unit_quote`(신규 선택 필드)를 실어 `cost_tail_r_for` 로 **같은 자**로 환산해 랭킹한다 — 미지정이면 종전(생산 분모) 거동. |
| 4 | 최신 호가의 추가 impact 소실 | `adverse_entry = max(sizing_entry + touch→fill 비용, reference + 전체 tail)`. `ExecutionFeasibility.touch_to_fill_cost_r`(스프레드 제외)로 두 성분 분리. |
| 5 | 04 에 0.33 배수가 진입 제약으로 잔존 | `StructuralTargetPolicy.min_cost_recovery_reward_fraction`(= 왕복 비용을 정확히 갚는 수익률, 06 의 `net_reward > 0` 과 같은 산술)이 `validate_scenario_geometry` 의 거부 하한. 0.33 은 목표 **선택**(더 먼 구조로 밀기)과 baseline 에만 남는다. |
| 6 | baseline 이 하이브리드·레인 혼동·durable sink 없음 | `BaselineInputs{lane, risk_fraction, ladder_reference, passive_limit_price}` 로 **옛 구현을 레인별로 재현**(옛 앵커·옛 정책 스톱·`sizing_reference` 미반영·레인별 게이트 집합·`max_fill_risk_drift` 평가 포함). `BaselineComparison` 이 `lane`·`anchor`·`stop_price`·`gates` 를 함께 싣고, `RiskDecisionRecord.geometry_json`(**additive migration**, 기존 행 NULL)으로 ENTRY·ADD 두 레인이 durable 착지 — 요청/승인 수량·명목·위험액·레버리지·증거금·binding cap 은 **같은 행의 기존 컬럼**(`quantity`/`notional`/`risk_cash`/`leverage`/`initial_margin`/`bindings`/`sizing_candidates`)이 이미 싣고 있고, 명목/W·위험/W 정규화에 필요한 자본 W 만 이 행에 없다(계좌 스냅샷과 시각으로 조인). |
| 7 | targetless ADD 는 체결 시 재해석 0 | `manage_execution` 의 `target_near_edge is not None` 래퍼 제거 — 좌표는 항상 재해석·기록되고 **거부만** `net_reward` 가 정의될 때. ADD digest 는 `with_sizing` **후**로 이동(ENTRY 와 의미 통일). |
| 8 | `solve_economic_geometry` 비-total | `r_thesis_quote == 0`·`band_low > band_high` 도 `_degenerate` INVALID 반환(예외 아님). ADD 는 `add_band_crosses_stop` 이 이미 쌓였으면 기하를 풀지 않고 조기 종료. `geometry_digest=""` 분기 제거(도달 불가 경로였고 `_text` 가 빈 문자열을 거부해 실제로는 raise 였다). |
| 9 | 체결 시 자원 적합성 미재평가("수량 불증가 ≠ 금액 위험 불증가") | `_fill_allocation_reason` 신설: 실현 체결가·**실제 체결 수량**·최신 포지션(같은 방향 **합산**)·venue bracket 으로 `isolated_stop_leverage_cap`·`projected_liquidation_price` 를 06 과 **같은 함수**로 다시 푼다. 승인 레버리지를 못 지탱하거나 브래킷 명목 상한을 넘으면 `entry_fill_allocation_unfit`. 승인/실현 위험액·증거금·청산가·drift·부분체결 수량을 `logger.info` 로 기록. 확정 체결은 보존(거부는 아직 원장에 없는 시뮬 체결에만). |
| 10 | 다이얼 미주입 + `risk_per_unit` 3 종 | `entry.reclaim_region_span_mult` 를 `NUMERIC_TUNING_KEYS`(범위 (1,3], 기본 1.8 UNMEASURED CARRY-OVER)로 등록하고 bootstrap 이 **한 객체**를 진입 tick·04 게이트·06 에 주입. 영역 R 은 세 지점 모두 `sizing_risk_per_unit`(= 선언 기하만으로 정해지는 |밴드 손실측 끝 − 무장 스톱|). |
| 11 | 스톱 확대 서술 4 곳 + 거짓 주장 | `economic_geometry`·`engine`·`entry_execution`·`risk/models`·`test_engine` docstring 을 구현(비확대)에 맞춰 정정. `RiskApproval.geometry_digest` 의 소비 주장은 실제 범위(원장 축)로 축소 서술. 체결 fence 논거를 "같은 자·같은 영역"으로 재작성. |
| 12 | 세션 §2 의 테스트 ID 3 개가 트리에 없음 + 사전 지도 수치 미단언 | §2 ID 정정 + 아래 §7-2 의 신규 테스트 12 개(사전 지도 (a)(b) 수치 · 1·3·4 반례 · LONG/SHORT 수수료 비대칭 · reference 위 무효화 · 퇴화 입력 · ADD baseline 2 · census durable 2 · 04 하한 · 다이얼 주입 · 자원 재평가 3 · targetless ADD). |
| 13 | 스톱 폭 하한 소멸이 "미측정"이 아니라 유도 가능 | 아래 §7-3 에 **유도 + 실측 probe 표**로 기재. |
| 14 | `GeometryVerdict.WAIT` 도달 불가 | `WAIT`·`price_outside_entry_region`·`price_in_entry_region` 파라미터 **제거**(대기는 05 진입 레인 `BAND_DRIFTED` 가 소유). `manage/**` 낡은 주석은 아래 §7-5 후속 목록으로. |

### 7-2. 신규·수정 테스트

**신규(20):**
```
tests/auto_trade/risk/test_engine.py::test_a_cost_above_one_r_is_recorded_but_does_not_deny            (1)
tests/auto_trade/risk/test_engine.py::test_pre_map_case_a_sizing_reference_re_prices_the_reward_geometry (12·a)
tests/auto_trade/risk/test_engine.py::test_pre_map_case_b_tail_is_priced_with_its_production_denominator (12·b)
tests/auto_trade/risk/test_engine.py::test_the_cost_in_r_uses_the_denominator_the_quantity_divides_by  (3)
tests/auto_trade/scenario/test_edge_arbiter.py::test_the_arbiter_ranks_cost_in_the_r_the_approval_will_divide_by (3)
tests/auto_trade/risk/test_engine.py::test_the_adverse_anchor_charges_the_impact_at_the_current_quote  (4)
tests/auto_trade/risk/test_engine.py::test_each_leg_pays_its_own_notional_so_long_and_short_costs_differ (2·S3-1)
tests/auto_trade/risk/test_engine.py::test_an_invalidation_on_the_profit_side_of_the_reference_is_not_a_stop (S3-4)
tests/auto_trade/risk/test_engine.py::test_degenerate_inputs_return_an_invalid_geometry_instead_of_raising (8)
tests/auto_trade/risk/test_management_intent.py::test_the_add_baseline_reproduces_the_add_lane_gates_only (6)
tests/auto_trade/risk/test_management_intent.py::test_the_add_baseline_reproduces_the_ladder_rung_gate  (6)
tests/auto_trade/learn/test_risk_decision_contract.py::test_the_economic_geometry_of_a_verdict_is_durable (6)
tests/auto_trade/learn/test_risk_decision_contract.py::test_geometry_column_is_added_to_a_pre_s03_plane (6)
tests/auto_trade/scenario/test_models_geometry.py::test_the_universal_cost_floor_is_the_round_trip_itself_not_a_multiple (5)
tests/auto_trade/app/test_bootstrap_runtime.py::test_06_break_even_prices_the_full_round_trip_cost      (2)
tests/auto_trade/app/test_bootstrap_runtime.py::test_the_reclaim_region_span_is_one_injected_policy     (10)
tests/auto_trade/app/test_entry_execution.py::test_a_realized_fill_that_breaks_the_liquidation_buffer_is_abandoned (9)
tests/auto_trade/app/test_entry_execution.py::test_a_realized_fill_inside_its_resources_is_not_abandoned (9)
tests/auto_trade/app/test_entry_execution.py::test_the_allocation_recheck_blends_the_open_same_side_position (9)
tests/auto_trade/app/test_manage_add_execution.py::test_a_targetless_add_fill_is_re_interpreted_and_recorded (7)
```

**red→green 증거(반례가 주어진 항목).** 아래 "반영 후"는 **현 코드 실행값**이고, "반영 전"은 같은
좌표에 옛 규칙을 적용한 **산술**이다(구 구현을 되돌려 실행한 것이 아니다 — 그 구분을 표기한다):

| 항목 | 반영 전(옛 규칙 산술) | 반영 후(실행값) |
|---|---|---|
| 1 | `cost_r 2.013 >= 1` → `stop_cannot_pay_round_trip` **거부** | **승인**, `cost_r 2.013` 은 기록값 · `gross_rr 18.12` · 순보상 +17.99 |
| 3 | 판정 앵커 R 1.5 → `cost_tail_r_for(1.5) = 0.3333` → net LCB `0.4 − 0.3333 = +0.0667` **승인** | 단일 R 1.0 → `cost_tail_r_for(1.0) = 0.5` → net LCB **−0.1** → `edge_not_selectable_after_current_cost` **거부** |
| 4 | 앵커 `max(103, 100+1.0) = 103` → 순보상 **+0.376**(같은 비용 모델로 재계산 — Codex 는 수수료만 계상해 +0.397) **승인** | 앵커 **104.0**(호가 103 + impact 1.0) → 순보상 **−0.6245** → `target_cannot_pay_round_trip` **거부** |

(b) 재현은 baseline 이 옛 RR **0.9231**(첫 판의 하이브리드 1.3585 가 아니라)을 내는 것으로 잠갔다 —
그 값은 테스트가 단언하므로 실행값이다.

**수정(거동 변경에 따른 재표현):**
`test_engine.py` 4 건(손익분기 게이트 삭제 · 앵커에 touch→fill 반영 · 단일 R 분모 RR ·
목표 하한 구간 재계산) · `test_entry_execution.py` 4 건(체결 경제 재검은 이제 **reclaim 확정**
좌표에서만 도달 가능 — 판정 앵커가 밴드 위 체결비용까지 이미 물기 때문 · reclaim 영역 천장이
단일 R 로 재계산돼 104 → 105.8(LONG) / 96 → 94.2(SHORT)).

### 7-3. 유도 임계 — 스톱 폭 하한 소멸의 **실제 결과** (검수 quant S1-2, "미측정" 철회)

강등으로 사라진 것은 스타일당 1.00%/0.50% 의 **스톱 폭 하한**이고, 그 자리를 대신하는 것은
`min_size_fraction_of_intent` 먼지 바닥이다. 유도:

* 의도 명목가 = `risk_fraction × W / s` (s = 스톱 폭 비율), 심볼 명목 캡 = `2W`
  → 캡은 **s < risk_fraction/2** 에서 바인딩(day/swing base_r 0.01·티어 B → **0.5%**).
* 캡이 물리면 실현 위험 = `2W·s`, 의도 위험 = `risk_fraction·W` → 비율 = `2s/risk_fraction`.
* 먼지 바닥(0.25)에 걸리는 지점 = **`s* = 0.25 × risk_fraction / 2 = risk_fraction/8`**
  → base_r 0.01 이면 **0.125%**, scalp 0.005 면 **0.0625%**.

실측 probe(픽스처 equity 10,000 · 유효 risk_fraction 0.009 → 예측 s* = 0.1125%):

| 스톱 폭 | 판정 | 수량 | 명목 | 위험액 | 실현/의도 | 왕복비용/위험액 | binding |
|---|---|---|---|---|---|---|---|
| 0.110% | 거부 | — | — | — | — | — | `size_below_economic_floor` |
| 0.1124% | 거부 | — | — | — | — | — | `size_below_economic_floor` |
| 0.1126% | 승인 | 200 | 20,000 | 22.52 | 0.225 | **1.066** | `symbol_notional` |
| 0.125% | 승인 | 200 | 20,000 | 25.00 | 0.250 | 0.960 | `symbol_notional` |
| 0.30% | 승인 | 200 | 20,000 | 60.00 | 0.600 | 0.400 | `symbol_notional` |
| 0.50% | 승인 | 180 | 18,000 | 90.00 | 0.900 | 0.240 | `trade_risk` |
| 1.00% | 승인 | 90 | 9,000 | 90.00 | 0.900 | 0.120 | `trade_risk` |
| 5.00% | 승인 | 18 | 1,800 | 90.00 | 0.900 | 0.024 | `trade_risk` |

읽는 법: **유효 하한은 먼지 바닥 ≈ 0.11~0.125%** 이고, 그 위 `~0.5%` 까지의 구간은 예산 R 의
**25~90% 만** 싣고도 명목가는 `2W` 로 고정이라 **왕복 비용이 감수한 위험의 24~107% 를 먹는다**.
즉 강등이 열어준 구간은 "작게 실어 자주 지는" 구간이며, 이것이 옛 0.33 배수가 (잘못된 이유로)
막던 영역과 겹친다. 값을 바꾸지 않고 계측만 가능하게 둔다(항목 6 census 가 그 입력).

**이 구간에 사는 무기(실측 grep — `noise_buffer=0.0` 리터럴 선언 3 종):**
`L2_naked_poc_magnet_scalp` · `BM2_vol_contraction_scalp` · `BM3_day5m_transition_day`.
(나머지는 구조 극값과 경계의 차이를 완충으로 싣는다 — A5·A6·L4·RF1·RF3·RF4·RF6·R 계열은
`abs(boundary − extreme)`, A·L1·L3·BM1 은 앵커 불확실성/폭 기반.) 이 3 종의 실제 스톱 폭 분포는
**미측정**이다 — `noise_buffer=0.0` 은 "구조선 그 자체를 스톱으로 쓴다"는 선언이지 스톱이 얇다는
증명이 아니다(구조선까지의 거리는 시장이 정한다).

### 7-4. 검수 findings 중 **미반영**

없음 — 항목 1~14 전부 반영했다. 단 아래는 반영 범위를 정직하게 좁힌 것이다:

* **9(자원 재평가)의 범위:** 증거금 **예산**(`available_balance` 대비 잔여 증거금) 재검은 deny 축에
  넣지 않았다 — 승인 시점 예약이 그 예산을 이미 점유하고 있어 같은 금액을 두 번 세면 정상 체결이
  거짓 거부된다. deny 는 (a) 실현 좌표에서 승인 레버리지가 청산 버퍼를 못 지탱 (b) 합산 명목가가
  venue 브래킷 상한 초과 — 두 축이며, 나머지(승인/실현 위험액·증거금·청산가·drift)는 기록이다.
* **1 의 범위:** `net_reward <= 0` 은 부분청산·runner 를 반영하지 않는 **TP1 근단 모델**의 배제
  조건이다(계약 주석에 명시). 부분청산 거래 전체의 필요조건으로 확대하지 않는다.
* **3 의 방향성(미측정):** 단일 R 은 판정 앵커 기준 R 보다 **작으므로** 같은 비용이 더 큰 R 배수로
  읽힌다 — 졸업 셀의 엣지 LCB 게이트(`edge_not_selectable_after_current_cost`)가 그만큼 엄격해진다.
  방향은 보수적(과소평가 제거)이지만 **거부 빈도 변화는 미측정**이다. 미졸업(부트스트랩) 셀은 그
  게이트를 건너뛰므로 영향이 없다.
* **2 의 방향성(미측정):** 손익분기가 수수료(0.10%)에서 왕복 비용(0.12%)으로 올라 목표 하한이
  **약 20% 상승**한다(04 거부 하한은 반대로 0.303% → 0.120% 로 내려간다 — 두 변화는 서로 다른
  게이트다). 두 방향의 라이브 순효과는 미측정이다.

### 7-5. 후속(이 슬라이스 범위 밖 — lead 판정용 목록)

* `P/manage/secondary.py:96,189,610` · `P/manage/service.py:2846` ·
  `P/weapons/R_gex_reversal_scalp/manifest.py:48` 이 폐지된 `target_reward_under_fee_floor` 를
  현재형으로 서술한다(`P/manage/**` 는 수정 금지 경계라 미수정 — 문서 정정만 필요).
* 데스크·리포트 소비자(`scripts/**`)는 S16-a 작업자가 편집 중이라 무접촉. 신규 사유 토큰
  (`entry_fill_allocation_unfit` 포함)의 라벨과 `geometry_json` census 집계는 그 슬라이스에서.
* `infra/effect_store` 스키마에 `geometry_digest` 컬럼은 여전히 없다(원장 축 대조만 가능).


---

## §7-b 교정 2차 (2026-09-08 · Codex gpt-6-astra R2 `dissent` 반영 — 항목 1~7)

R2 는 1 차 교정의 5 근거 중 3 건(`cost_r` 기록화 · 단일 R 분모 · 최신 호가 impact)을 **해소**로
판정하고, 2 건을 **부분 해소**로 되돌렸으며 비용 중복 · 체결 자원 재검 · 원장 멱등성에서 결함을
추가로 실증했다. 아래는 그 7 항목의 이행이다. **7 항목 전부 반영**(미반영 0). 캡을 임의 하한으로
복원한 항목은 없다(§15.2 유지).

### 7-b-1. 근본 구조 변경 — 비용 정확식을 **층 밖**으로

`00_auto_trade/src/auto_trade/execution_costs.py` **신규**(층 없는 순수 값 계약). 이유는 04 와 06 이
같은 부등식을 읽어야 하는데 `scenario -> risk` import 가 **실측상 순환**이기 때문이다:

```
ImportError: cannot import name 'expected_entry_intent_payload_digest' from partially
initialized module 'auto_trade.entry.idempotency'   ← risk.__init__ → risk.engine →
entry.idempotency → entry.models → scenario.models (2026-09-08 실행 확인)
```

그래서 `RoundTripCostRates`(다리별 수수료 f · 다리별 지연 λ · `entry_latency_realized`)와
`net_reward_quote` · `round_trip_cost_quote` · `min_cost_recovery_reward_fraction` 을 그 자리에 둔다.
04(`StructuralTargetPolicy.cost_rates`)와 06(`RiskLimits.cost_rates`)이 **같은 함수**를 부르므로
"04 가 06 보다 빡빡하다"가 구성상 불가능해진다.

정확식(합산 φ 폐기 — 수수료는 **지연이 적용된 체결 명목가**에 붙으므로 두 비용은 곱해진다):

```
LONG :  net = (1 − f)(1 − λ_out)·T − (1 + f)(1 + λ_in)·e
SHORT:  net = (1 − f)(1 − λ_in)·e  − (1 + f)(1 + λ_out)·T      (체결 후: λ_in = 0)
```

### 7-b-2. 항목별 반영

| # | 지적 | 반영 | 근거 파일 |
|---|---|---|---|
| 1 (S1) | 0.33 배수가 **목표 선택** 경로에 남아 실제 진입을 DEFER 시킴(A blueprint `pullback_geometry_incomplete`) | `StructuralTargetPolicy.min_target_reward_fraction`·`MIN_TARGET_REWARD_FRACTION` **삭제**. 선택 하한 = `min_target_reward_fraction_for(side, style)` = **손익분기**(06 의 `net_reward > 0` 과 같은 함수). 하한 0.30303% → LONG 0.120072% / SHORT 0.119928%. `nearest_target_clearing_cost` 호출자 **전수 grep**: 무기 12 개는 시그니처 불변이라 무수정, 인라인 하한을 쓰던 2 곳(RF1 ×2 · R_gex ×1)만 `side` 를 넘기도록 교정. `max_cost_to_reward` 필드는 **목표 하한에서 분리**돼 사다리 rung 배수·08 스톱 바닥 소비자에게만 남는다 | `scenario/geometry_primitives/structural_target.py` · `weapons/{RF1_band_fade_scalp,R_gex_reversal_scalp}/blueprint.py` |
| 2 (S1) | 체결 후 재검이 진입 λ 를 **이중 청구** | `RiskLimits.realized_entry_cost_rates`(λ_in=0)를 ENTRY·ADD 체결 재검이 소비. 곱항 포함 정확식으로 교체 | `risk/models.py` · `app/entry_execution.py` · `app/manage_execution.py` · `execution_costs.py` |
| 3 (S2) | 04 가 LONG 하한을 SHORT 에도 적용 | `min_cost_recovery_reward_fraction_for(side)` — 04 검증기도 `candidate.side` 를 넘긴다 | `structural_target.py` · `scenario/geometry.py` |
| 4 (S1) | `_fill_allocation_reason` 자본 검사가 항진명제 + bracket 판독 실패가 통과 + ADD 에 대응 축 없음 | `risk/sizing.available_margin_at_fill` **신규**(자기 예약 → 체결분 + 잔량 치환 · 타 예약 차감 · 같은 방향 포지션 증거금 되더함). 필요 증거금 > 가용이면 `entry_fill_allocation_unfit`. 판독 실패·bracket 불가용 = **fail-closed**(`entry_fill_allocation_unreadable`). ADD 레인에 `_add_allocation_reason` 신설(부모의 isolated 레버리지 상속 · 같은 솔버 · 같은 자본 함수 · `add_fill_allocation_{unfit,unreadable}`) | `risk/sizing.py` · `app/entry_execution.py` · `app/manage_execution.py` |
| 5 (S1) | `geometry_json:null` 키가 옛 digest 를 깨 재기록이 행을 늘림(1→2) | `RiskDecisionRecord.row_digest` 가 geometry NULL 이면 **키를 payload 에서 제외** → pre-S03 형식과 byte-identical. 마이그레이션 주석도 그 근거로 정정 | `learn/risk_decisions.py` |
| 6 (S2) | baseline passive drift 가 승인 호가를 빼고 계산해 오분류 | `BaselineInputs.approval_quote` 신설 — **passive drift 게이트에만** 반영(옛 RR/비용 앵커는 호가를 무시했으므로 그대로 유지). 06 이 `sizing_reference` 를 그대로 넘긴다 | `risk/economic_geometry.py` · `risk/engine.py` |
| 7 (S2) | census 에 W·청산 여유·증거금·레버리지 없음 + ADD `unit_risk` 로그가 항상 1 | `EconomicGeometry` 에 `equity_quote`·`leverage`·`initial_margin_quote`·`liquidation_price`·`liquidation_headroom_quote` 추가(`with_sizing` 에서 결속, `as_payload`/`digest` 수록). ENTRY·ADD **두 writer** 모두 주입. ADD 로그는 자기 자신으로 나눈 상수 대신 `unit_risk_quote`(실제 R 거리)를 찍는다 | `risk/economic_geometry.py` · `risk/engine.py` · `risk/management.py` · `app/manage_execution.py` |

### 7-b-3. red → green (Codex 반례 실행값)

세 반례는 **교정 전 실제 실행**으로 red 를 확인한 뒤 고쳤다(산술 추정이 아니다).

| 반례 | 교정 전(실행값) | 교정 후(실행값) | Codex 가 제시한 정직값 |
|---|---|---|---|
| 2 · LONG 체결 e_f 100.01 · T 100.125 | **−0.005081** (거부) | **+0.004925006** (통과) | +0.004925006 |
| 2 · SHORT 체결 e_f 99.99 · T 99.875 | **−0.004919** (거부) | **+0.005075006** (통과) | +0.005075006 |
| 3 · SHORT 진입 100 · 목표 99.88 | 04 하한 **0.00120072** > 수익률 0.0012 → 거부 | 04 SHORT 하한 **0.00119928** < 0.0012 → 통과(06 순보상 +7.2006e-05) | 06 +0.000072 통과 |
| 1 · 목표 선택 하한 | **0.30303%** (fee/0.33) | **0.120072%**(LONG) / **0.119928%**(SHORT) | 임의 배수 0 |
| 5 · pre-S03 행 재기록 | digest 불일치 → 행 수 1→2 | 저장 digest 그대로 → `record()` False, 행 수 1 | 행 수 불변 |
| 6 · 승인 호가 103.1 · passive 103 · 옛 스톱 97 | 분모 4.0 → drift 1.5 → `would_deny` 기록 | 분모 6.1 → drift 0.9836 → `would_deny` 없음 | 0.983607 통과 |
| 4 · 가용 100 · 필요 100.5 | 통과 | `entry_fill_allocation_unfit` | 거부되어야 함 |
| 4 · 부모 1@100 · ADD 1@130 · 스톱 99 · 10 배 | ADD 레인에 재검 없음(체결 진행) | 솔버 허용 6 배 < 10 배 → `add_fill_allocation_unfit` | 잔량 거부되어야 함 |

**뮤테이션 검증(가드 도달가능성).** 새 가드가 공허하지 않음을 각각 실측했다 — 해당 분기를
`if False:` 로 바꾸면 대응 테스트가 실패한다:

```
row_digest 키 생략 제거    -> test_a_real_pre_s03_row_is_not_duplicated_when_re_recorded  FAILED
approval_quote 미반영      -> test_the_baseline_passive_drift_uses_the_old_approval_quote_denominator  FAILED
자본 부등식 무력화         -> test_a_fill_that_needs_more_margin_than_is_available_is_abandoned  FAILED
                             test_another_intents_active_reservation_is_subtracted_from_available_margin  FAILED
ADD 레버리지 축 무력화     -> test_an_add_that_breaks_the_blended_liquidation_buffer_is_abandoned  FAILED
```

### 7-b-4. 신규 테스트 (반례 수치 포함)

```
tests/auto_trade/scenario/test_structural_target.py::test_the_floor_is_exactly_the_break_even_of_the_shared_cost_contract     (1·3)
tests/auto_trade/scenario/test_structural_target.py::test_the_short_counterexample_that_04_used_to_reject_now_clears          (3)
tests/auto_trade/scenario/test_models_geometry.py::test_the_universal_cost_floor_is_direction_specific                        (3)
tests/auto_trade/risk/test_engine.py::test_a_realized_entry_does_not_pay_its_latency_twice                                    (2)
tests/auto_trade/risk/test_engine.py::test_the_baseline_passive_drift_uses_the_old_approval_quote_denominator                 (6)
tests/auto_trade/app/test_entry_execution.py::test_a_realized_fill_does_not_pay_the_entry_latency_twice                       (2)
tests/auto_trade/app/test_entry_execution.py::test_a_fill_that_needs_more_margin_than_is_available_is_abandoned               (4)
tests/auto_trade/app/test_entry_execution.py::test_another_intents_active_reservation_is_subtracted_from_available_margin     (4)
tests/auto_trade/app/test_entry_execution.py::test_unreadable_allocation_inputs_abandon_instead_of_passing                    (4)
tests/auto_trade/app/test_manage_add_execution.py::test_an_add_that_breaks_the_blended_liquidation_buffer_is_abandoned        (4)
tests/auto_trade/app/test_manage_add_execution.py::test_an_add_with_unreadable_allocation_inputs_is_abandoned                 (4)
tests/auto_trade/learn/test_risk_decision_contract.py::test_a_real_pre_s03_row_is_not_duplicated_when_re_recorded             (5)
tests/auto_trade/strategy/test_r_gex_reversal.py::test_every_firing_displacement_clears_the_break_even_floor                  (1)
tests/auto_trade/strategy/test_r_gex_reversal.py::test_the_cost_floor_still_fires_when_the_round_trip_is_expensive            (1, 가드 도달가능성)
```

**수정(거동 변경에 따른 재표현):** `test_structural_target.py`(0.33 배수 잠금 3 건 → 손익분기
잠금) · `test_fees.py`(목표 하한 실수치) · `test_models_geometry.py`(하한 구간) ·
`test_materializer.py`(요율 0.0012 → 0.0048 로 같은 뜻 재현) · `test_bootstrap_runtime.py`(방향별
하한 · 공유 함수 동일성) · `test_engine.py`(다리별 곱 정확식 · `cost_rates` 시그니처) ·
`test_risk_decision_contract.py`(census 필드) · `test_tp_anchor_{kind,timeframe}_contract.py` ·
`test_r_gex_reversal.py`(손익분기 0.320% 가 발화 문턱 0.500% **아래**로 내려가 방향이 뒤집힘 —
그 사실 자체를 단언으로 잠그고, 게이트 생존은 비싼 요율 주입으로 실증).

### 7-b-5. pytest 요약행 원문 + safety

```
# 지정 범위(교정 프롬프트 §검증)
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/scenario tests/auto_trade/risk tests/auto_trade/entry tests/auto_trade/weapons \
    tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_opportunity_gate.py \
    tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_passive_entry_lifecycle.py \
    tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/learn/test_risk_decision_contract.py
769 passed in 64.20s (0:01:04)

# 전체
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6598 passed, 1 skipped in 415.06s (0:06:55)

$ .venv-win/Scripts/python.exe -X utf8 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

기준선 대조 = §3 의 교정 1 차 최종치 **6584 passed, 1 skipped**. 순증 **+14** 는 §7-b-4 의 신규
테스트 14 건과 정확히 일치한다(개명·재표현은 건수 불변, r_gex 파라미터 4 건은 같은 수로 교체 +
가드 도달가능성 2 건 순증). **신규 실패 0.**

### 7-b-6. 반영 범위를 좁힌 것(정직)

* **1 의 범위:** 목표 하한에서 0.33 을 제거했지만 `StructuralTargetPolicy.max_cost_to_reward`
  필드 자체는 **남겼다** — 사다리 rung 수수료 배수(`ladder.min_rung_fee_multiple`)와 08 스톱
  노이즈 바닥(`PayoffConfig.min_stop_fee_mult`)이 여전히 그 값을 읽는데, 그 둘의 강등은 이
  슬라이스 범위 밖(`P/manage/**` 는 수정 금지 경계)이다. 목표 경로에서의 잔존은 0 이다.
* **4 의 clock:** ADD 자원 재검은 체결 수신시각이 아니라 **tick `now`** 로 포트폴리오·bracket 을
  읽는다(진입 레인과 같은 규약). 수신시각으로 읽으면 마크 리듀서 워터마크보다 앞서
  `MarkUnavailable` 이 나고, 06 에서는 읽히던 입력이 체결 게이트에서만 못 읽히는 시계 이원화가
  된다(실측으로 확인 — 그 상태에서 15 개 ADD 테스트가 `unreadable` 로 떨어졌다).
* **7 의 청산가:** 투영 청산가는 0 이하일 수 있다(레버리지 1). census 필드이므로 양수 강제 대신
  **유한성만** 요구한다 — 기록을 위해 진입을 죽이지 않는다(실측: 양수 강제 시 실제 진입이
  `must be finite and positive` 로 죽었다).
* **1 의 라이브 효과 미측정:** 04 목표 하한이 0.303% → 0.120% 로 내려가 **더 가까운 목표가
  선택·통과**된다. 방향은 "06 이 살리는 것을 04 가 죽이지 않는다"이지만, 진입 빈도·기대값 변화는
  **미측정**이다 — `geometry_json` census 가 그 측정 입력이다.
* **2 의 라이브 효과 미측정:** 체결 재검의 비용이 왕복(0.12%)에서 청산 다리분(약 0.06%)으로
  줄어 체결 포기가 감소한다. 감소량은 미측정이다.
* **R_gex 방향 전환(미측정):** 손익분기가 발화 문턱 아래로 내려가면서 `pin_inside_cost_floor`
  DEFER 는 shipped dials 에서 사실상 0 이 된다. 그 만큼 표본이 늘어나며, 늘어난 표본의 성과는
  미측정이다.

---

## §7-c 교정 3차 (2026-09-08 · Codex gpt-6-astra R3 `dissent` 반영 — 차단 3건 + 잔존 정정 3건)

R3 은 R2 근거 7 개 중 **4 건을 해소**(② 체결 후 λ 이중 청구 · ③ 04 SHORT 하한 · ⑤ digest 멱등성 ·
⑥ passive `approval_quote`)로 판정하고 ①④⑦ 을 **부분**으로 남기면서, 교정 2 차가 새로 넣은 자본
산술에서 **오거부 2 건 · 오승인 2 건**을 실증했다. 아래는 그 차단 최소 집합 3 건(A·B·C)과 즉시
가능한 잔존 정정 3 건(D·E·F)의 이행이다. **6 항목 전부 반영**(미반영 0).

### 7-c-1. 항목별 반영

| # | 지적(S) | 반영 | 파일 |
|---|---|---|---|
| **A** (S1) | 자기 예약 잔량을 **체결 금액**으로 깎아(`own_reserved − filled_notional/leverage`) 원장 수명주기와 어긋남 — 통과해야 할 체결 2 건을 거부 | `available_margin_at_fill` 이 금액이 아니라 **유지 비율**(`own_retained_fraction`)을 받는다. 비율의 모양은 원장 계약과 같다(`effect_store._transition_reservation_for_projection`: 전량 체결·working passive row 없는 partial = `CONSUMED`(0), row 가 남은 passive 만 `residual_* = 전액 × (1 − 체결/요청)`). 두 호출자(ENTRY X6 단발·잔여 taker fallback, ADD taker 단발)는 **모두 이 체결로 예약을 종결**시키므로 `0.0` 을 넘긴다 — 그 사실을 호출부 주석에 근거와 함께 고정했다 | `risk/sizing.py` · `app/entry_execution.py` · `app/manage_execution.py` |
| **B** (S1) | 필요 증거금과 되더하는 증거금의 **포지션 범위 불일치** — ENTRY 는 별도 LEG 를 새 레버리지로 재계산하고, ADD 는 형제 포지션 증거금을 가용에 더함 | 두 범위를 원장 정체 `scenario:leg:symbol:side`(`effect_store.position_identity`)로 통일했다. ENTRY 는 블렌드 대상을 `position_identity(intent.scenario_id, intent.leg_id, symbol, side)` 로 좁히고, 되더하기도 같은 키로 필터한다. ADD 는 `intent.position_id` 를 그대로 쓴다(그 문자열이 곧 원장 정체) | `risk/sizing.py` · `app/entry_execution.py` · `app/manage_execution.py` |
| **C** (S1) | `_rung_clears_fee` 의 임의 배수(`1/0.33`)가 **구조적으로 유효한 rung 을 도면에서 삭제**해 08 이 그 band 를 받지 못함 | `_rung_clears_fee` · `LadderConfig.round_trip_fee_fraction` · `min_rung_fee_multiple` · `from_target_policy` **삭제**(새 고정 배수로 대체하지 않음). 사다리는 구조만 선언하고 실익은 06 ADD 레인이 판정한다 — `risk/management.add_rung_reward_under_fee_floor` 가 **저장된 rung 도 현재 요율로** 재평가하고, min-combine · 체결 시 자원 재검(`_add_allocation_reason`)이 자본·버퍼를 다시 건다. 사다리 무기 7 개는 `LadderConfig()` 로 전환(각 무기의 `target_policy` 는 목표 선택에 그대로 쓰이므로 미사용 인자 없음) | `scenario/geometry_primitives/ladder.py` · 무기 7(A·A5·A6·C1·C2·L1·L3) · `structural_target.py`/`risk/models.py` 교차참조 주석 |
| **D** (S2) | census 거부 행의 `equity_quote` 가 `None` — W 는 판정 입력이라 사전 거부에서도 알려져 있음 | `EconomicGeometry.with_equity()` 신설. **기하를 푼 직후** 두 레인이 부르므로 `kill_entries` 처럼 사이징 전에 죽는 행도 W 를 싣는다. `with_sizing` 에서는 `equity_quote` 인자를 **제거**했다(결속 지점 1 곳 — 이원화 방지) | `risk/economic_geometry.py` · `risk/engine.py` · `risk/management.py` |
| **E** (S2) | ADD 의 `liquidation_headroom_quote` 가 **레그 단독** 값인데 이름이 그 사실을 말하지 않음 | 필드 주석에 "이 레그 단독"을 명시하고 `blended_liquidation_price` · `blended_liquidation_headroom_quote` 를 추가(`as_payload`·`digest` 수록). ADD 레인이 블렌드 진입가·합산 수량·상속 레버리지 증거금으로 두 번째 투영을 싣는다. 부호 규약은 `_headroom()` 한 곳이 소유 | `risk/economic_geometry.py` · `risk/management.py` |
| **F** (S3) | "1 배면 청산 없음" 일반화 — LONG 에서만 참 | `with_sizing` 의 유한성-only 주석을 방향별로 정정하고 실측값을 박았다(같은 좌표에서 LONG 0 · SHORT 199.203187251) | `risk/economic_geometry.py` |

### 7-c-2. red → green (Codex 반례 5 건 · 교정 전 실행값)

교정 전 코드로 되돌려 **실제로 실행**해 red 를 확인한 뒤 고쳤다(산술 추정 아님).

| 반례 | 좌표 | 교정 전(실행) | 교정 후(실행) |
|---|---|---|---|
| A-1 | 승인 `10@100·L10`(예약 증거금 100) → 전량 `10@99` · 가용 99.5 · 필요 99 | 잔량 1 → 가용 98.5 → `entry_fill_allocation_unfit` | `None`(통과) |
| A-2 | 같은 승인의 X6 단발 `5@100` · 가용 60 · 필요 50 | 잔량 50 → 가용 10 → `entry_fill_allocation_unfit` | `None`(통과) |
| B-1 | 기존 LEG1 `1@100·L1` + 신규 LEG2 `1@100·L10` · W105 · 가용 5 | 합산 L10 으로 필요 20 · 되더한 가용 105 → `None` | `entry_fill_allocation_unfit`(필요 10 > 가용 5 = 정직한 110 > 105) |
| B-2 | 부모·형제 각 `1@100·L10` · 부모에 ADD `2@100` · W30 · 가용 10 | 필요 30 · 형제까지 되더한 가용 30 → `None` | `add_fill_allocation_unfit`(필요 30 > 가용 20 = 정직한 40 > 30) |
| C | A 사다리 좌표 LONG 밴드 `[100, 100.1]` · 무효화 99.6 · 목표 101 | 개선폭 0.20% < 0.10%/0.33 = 0.30303% → **LEG1 만** | ADD 밴드 `[99.752, 99.848]` 생성 · 그 rung 의 공용 계약 순보상 **+1.0314912576** |

D 는 `kill_entries` 거부 행의 `equity_quote` 가 `None` → `10000.0`(입력 W) 로, E 는 ADD 승인 행이 두
청산 투영을 **다른 이름으로** 싣게 바뀌었다(레그 단독 여유 12.228916 vs 합산 여유 10.346386 —
Codex 수치 그대로 단위 테스트에 박음). F 는 주석 정정이라 거동 변화 0.

### 7-c-3. 신규·수정 테스트 (반례 수치 포함)

```
tests/auto_trade/app/test_entry_execution.py::test_a_full_fill_does_not_keep_holding_its_own_reservation            (A-1)
tests/auto_trade/app/test_entry_execution.py::test_a_single_shot_partial_fill_releases_its_whole_reservation         (A-2)
tests/auto_trade/app/test_entry_execution.py::test_a_separate_open_leg_is_not_re_levered_into_this_fills_margin      (B-1)
tests/auto_trade/app/test_manage_add_execution.py::test_a_sibling_positions_margin_is_not_available_to_this_add      (B-2)
tests/auto_trade/risk/test_engine.py::test_a_working_passive_residual_still_holds_its_reservation_margin             (A 계약·도달가능성)
tests/auto_trade/risk/test_engine.py::test_only_the_same_position_identity_gives_its_margin_back                     (B 계약)
tests/auto_trade/risk/test_engine.py::test_the_retained_fraction_must_be_a_real_fraction[-0.1|1.1|nan|True]          (A 입력 불변식 ×4)
tests/auto_trade/risk/test_engine.py::test_a_pre_sizing_denial_still_carries_the_equity_denominator                  (D)
tests/auto_trade/risk/test_engine.py::test_the_two_liquidation_projections_are_named_apart                           (E, 12.228916/10.346386)
tests/auto_trade/risk/test_engine.py::test_a_short_projection_at_one_times_leverage_is_not_zero                      (F, LONG 0 / SHORT 199.203187251)
tests/auto_trade/risk/test_management_intent.py::test_an_approved_add_records_both_liquidation_projections           (D·E, ADD 레인)
tests/auto_trade/scenario/test_structural_target.py::test_the_ladder_no_longer_takes_an_economic_dial_from_the_target_policy  (C)
```

**수정(거동 변경에 따른 재표현):** `test_entry_execution.py`
(`..._blends_the_open_same_side_position` → `..._blends_the_same_position_identity` + **정체가 다른**
형제 레그는 섞이지 않는다는 반대편 단언 추가) · `test_manage_add_execution.py`(형제 포지션을 세울 수
있는 `_FixedPortfolio` 포트) · `test_materializer.py`(요율 100 배 차이에도 rung 이 **살아남는다**로
뜻 교체 — 정체 분기 단언은 유지) · `test_fees.py`·`test_structural_target.py`(사다리가 요율/배수를
더 이상 들고 있지 않음을 `hasattr` 로 잠금) · `test_risk_decision_contract.py`(`with_equity` 분리 +
합산 청산 여유 필드).

**뮤테이션 검증(가드 도달가능성) — 6/6 kill.** 새 가드를 하나씩 무력화하고 대응 테스트를 실제 실행:

```
own_retained_fraction 무시(예약 전액 유지)   -> 3 failed
되더하기 범위를 심볼·방향으로 되돌림           -> 2 failed
ENTRY 블렌드 범위를 심볼·방향으로 되돌림       -> 1 failed
거부 행의 W 결속 제거                       -> 1 failed
ADD 합산 청산가를 레그 단독으로 대체           -> 1 failed
사다리 수수료 배수 재도입(0.0010/0.33)       -> 1 failed
복원 확인(무뮤테이션 재실행)                  -> 9 passed
```

### 7-c-4. pytest 요약행 원문 + safety

```
# 지정 범위(교정 3차 프롬프트 §검증)
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/scenario tests/auto_trade/risk tests/auto_trade/entry tests/auto_trade/weapons \
    tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_manage_add_execution.py \
    tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_bootstrap_runtime.py \
    tests/auto_trade/learn/test_risk_decision_contract.py
760 passed in 60.71s (0:01:00)

# 전체
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6612 passed, 1 skipped in 392.85s (0:06:32)

$ .venv-win/Scripts/python.exe -X utf8 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

기준선 대조 = §7-b 의 교정 2 차 최종치 **6598 passed, 1 skipped**. 순증 **+14** 는 §7-c-3 의 신규
테스트 id 14 건(파라미터 4 건 포함)과 정확히 일치한다 — 개명·재표현은 건수 불변. **신규 실패 0.**
(지정 범위 수치 760 은 §7-b 의 769 와 직접 비교 대상이 아니다: 이번 프롬프트의 목록이
`test_opportunity_gate.py` 대신 `test_manage_add_execution.py` 를 넣어 범위 자체가 다르다.)

### 7-c-5. 반영 범위를 좁힌 것(정직)

* **A 의 유지 비율은 오늘 항상 0 이다.** 게이트를 부르는 세 레인(X6 단발 · 잔여 taker fallback ·
  ADD)이 전부 이 체결로 예약을 종결시키기 때문이다. 비율을 **파라미터로** 둔 것은 X7 잔여 반복이
  배선될 때 호출자가 원장 계약과 같은 값을 넘기도록 강제하려는 것이고, 0 이 아닌 경로의 산술은
  단위 테스트로만 잠겨 있다(라이브 생산자 없음 — 그 사실을 여기 적는다).
* **C 의 라이브 효과 미측정.** 사다리 rung 이 다시 생기므로 ADD 후보 수가 늘어난다. 늘어난 rung 이
  실제로 체결될지·그 성과가 어떤지는 **미측정**이다 — 06 ADD 레인의 순보상 재평가와 자원 재검이
  그 앞에 서 있다는 것이 근거이지, 수익 개선의 증거가 아니다. Codex 가 인용한 2026-07-22 조사
  (rung 체결 시 승률 8~27% vs 미체결 55~85%)는 **여전히 유효한 경고**이며, 그 축을 재는 표본이
  이제서야 생긴다는 것이 이 변경의 실제 내용이다.
* **`max_cost_to_reward` 는 존치.** 08 `PayoffConfig.min_stop_fee_mult`(스톱 노이즈 바닥)가 아직
  같은 값을 읽는다. 그 강등은 `P/manage/**` 무접촉 경계 밖이라 S13/S15 이월이다.
* **E 는 기록 필드다.** 합산 청산 여유는 census 에 실릴 뿐 어떤 분기도 읽지 않는다 — 체결 시
  블렌드 버퍼를 실제로 거는 것은 `_add_allocation_reason` 의 `isolated_stop_leverage_cap` 이고,
  그 축은 교정 2 차에서 이미 배선됐다.
* **R3 의 잔존 2 건은 이번 범위 밖.** 08 스톱 노이즈 바닥의 0.33(`manage/payoff.py`, 무접촉 경계)과
  "미반영 체결 수수료의 자본 경계"(가용 = 필요 100 통과 후 fee 0.05 차감 시 −0.05)는 각각 S13/S15,
  S15 검증 후보로 남긴다 — 후자는 fill→원장→reducer 전체 회귀가 필요해 이 슬라이스에서 판정하지
  않는다.

---

## §7-d 교정 4차 — Codex R4 dissent 최소 집합 2 건

R4 판정은 `dissent`이고 차단 최소 집합은 **1 건**(교정 3 차 B 가 만든 회귀), 그 밖에 **S2 이월 1 건**
(예약 잔량 비율의 분모 계약)이 지목됐다. 이번 슬라이스는 그 둘만 건드린다.

### 7-d-1. (1) [S1, 차단] bracket 상한이 포지션별 상한으로 축소된 회귀

**증상.** 교정 3 차 B 는 `same_position` 합산을 원장 포지션 정체(`scenario:leg:symbol:side`)로
좁혔다 — 증거금·청산 블렌드에는 맞는 범위다. 그런데 그 합산으로 만든 `blended_notional` 을
**venue bracket 명목 상한 검사에까지** 그대로 썼다. 브래킷은 포지션이 아니라 **심볼**에 걸리는
거래소 사실이고, 06 은 같은 상한을 `bracket.max_notional − 같은 심볼 전체 노출`로 예산한다
(`risk/sizing.py` `resolve_leg_sizing` 의 `venue_bracket` 후보). 범위가 갈리면 심볼 상한이 사실상
포지션별 상한이 된다.

**Codex 반례 재현(실행 확인).** 기존 별도 LEG `5@100`(mark 100) + 신규 LEG2 승인 `5@100` → 실현
`5@101` · bracket 상한 1000 · W10000 · 가용 9950 · L10 · stop 99. 실제 심볼 노출 500 + 505 = **1005
> 1000** 인데 정체로 좁힌 판정이 본 것은 **505** 뿐이다. 뮤테이션 probe 로 두 판정을 같은 하네스에서
대조했다(`open_symbol_notional` 을 0 으로 무력화 = 구 판정):

```
old(position-scoped only): None
new(symbol-scoped):        entry_fill_allocation_unfit
```

**수정.** 공유 SSOT 를 하나 만들고(`risk/sizing.open_symbol_notional` — 같은 심볼 열린 포지션의
mark 기준 명목 합) 06 의 `active_same_symbol_notional` 도 그 함수를 쓰게 바꿨다(두 레인이 다른
산술로 같은 범위를 세지 않게). 체결 레인은 **두 범위를 분리**한다:

* 증거금·청산 블렌드 = **포지션 정체** 범위(교정 3 차 B 그대로, 회귀 없음).
* venue bracket 노출 = **심볼 전체** = `open_symbol_notional(portfolio, symbol) + 이 체결의 실현 명목`.
  블렌드 명목을 바닥(`max`)으로 둔다 — 같은 정체가 `mark < entry` 로 열려 있거나 아직 리스크
  스냅샷에 실리지 않은 경우에도 이 축이 종전보다 느슨해지지 않게 하는 단조 조임이다.

ADD 레인(`app/manage_execution._add_allocation_reason`)도 **같은 분열**이 있었다(부모 블렌드만 세어
형제 레그의 노출이 상한에서 사라짐) — 같은 방식으로 교정했다. 두 레인의 `allocation` 로그에
`symbol_notional=` 을 실어 판정 근거를 관측 가능하게 남겼다.

**회귀(신규 2 건).**
`test_entry_execution.py::test_the_venue_bracket_ceiling_counts_the_whole_symbol_not_just_this_position`
= 위 반례 그대로(상한 1000 → `entry_fill_allocation_unfit`) + 대조군(상한 1010 → `None`).
`test_manage_add_execution.py::test_the_add_bracket_ceiling_counts_the_whole_symbol_not_just_the_parent`
= ADD 좌표(부모 `5@100` + 형제 `5@100` + ADD `1@100` = 1100 · 상한 1000 → `add_fill_allocation_unfit`,
상한 1200 → `None`). ADD 쪽 도달가능성은 블렌드가 600(≤1000)이라 **구 판정으로는 어느 상한에서도
발화할 수 없다**는 사실이 대조군과 함께 증명한다.

### 7-d-2. (2) [S2] `own_retained_fraction` 의 분모 = 승인 원금이 아니라 **현재 잔량**

**사실 확인(1 차 출처).** 원장은 `residual_initial_margin = initial_margin × (1 − 누적체결/요청)` 을
**매 전이마다 다시 쓰고**(`infra/effect_store._transition_reservation_for_projection`), 조회는 그 잔여를
`RiskReservation.initial_margin` 자리에 실어 보낸다(`_reservation_from_row`). 즉 helper 가 받는 값은
이미 **줄어든 잔량**이다. 그런데 종전 docstring 은 그 인자를 "원장 계약과 같은 모양(승인 금액 ×
미체결 비율)"으로 기술해, 원장 공식(전액 기준)을 그대로 넘기면 잔량에 한 번 더 곱해지는 이중 축소가
계약상 정당해 보였다. Codex 예: 승인 100 · 누적 5/10 → 7/10 이면 원장 잔량은 50 → 30. 조회된 50 에
원승인 기준 0.3 을 곱하면 유지분 15(가용 **485**)이고, 정답은 30(가용 **470**) = 잔량 기준 0.6 이다.

**수정.** 산술이 아니라 **계약**을 고쳤다 — `own_retained_fraction` 을 "조회된 예약 증거금(= 현재
잔량) 대비 비율"로 정의하고, 계산식
`(요청 − 체결후 누적) / (요청 − 체결전 누적)` 과 485/470 반례를 docstring 에 못 박았다.

**정직 표기(라이브 생산자 없음).** 오늘 이 helper 를 부르는 세 레인(ENTRY X6 단발 · passive 잔여
taker fallback · ADD)은 **모두 `0.0`** 을 넘긴다. 비영 유지분을 만들 수 있는 경로인 X7 반복 maker
체결은 `app/entry_execution._record_passive_delta` 가 원장에 직접 기록하며 **이 helper 를 부르지
않는다**. 따라서 이 항목은 **단위 테스트로만 잠긴 계약**이지 라이브 결함이 아니다 — §7-c-5 의
"비율은 항상 0" 서술을 여기서 한 단계 더 정정한다(분모가 무엇인지까지 명시).

**회귀(신규 1 건).** `test_engine.py::test_the_retained_fraction_is_measured_against_the_remaining_reservation`
= 조회 잔량 50 에 대해 잔량 기준 0.6 → **470**, 원승인 기준 0.3 → **485** 를 같은 입력에서 나란히
단언한다(어느 값이 계약인지 코드로 고정). 기존
`test_a_working_passive_residual_still_holds_its_reservation_margin` 의 docstring 도 낡은 계약 서술
("원장 계약 = 전액 × 미체결 비율")을 잔량 기준으로 정정했다.

### 7-d-3. 변경 파일

```
00_auto_trade/src/auto_trade/risk/sizing.py            # open_symbol_notional 신설 + 06 재배선 + 계약 docstring
00_auto_trade/src/auto_trade/app/entry_execution.py    # bracket 축만 심볼 범위로 분리 + 로그
00_auto_trade/src/auto_trade/app/manage_execution.py   # ADD 레인 동일 교정 + 로그
tests/auto_trade/risk/test_engine.py                   # 470/485 계약 회귀 + 낡은 docstring 정정
tests/auto_trade/app/test_entry_execution.py           # R4 반례 회귀(1005>1000) + 대조군
tests/auto_trade/app/test_manage_add_execution.py      # ADD 반례 회귀(1100>1000) + 대조군
```

### 7-d-4. pytest 요약행 원문 + safety

```
# 지정 범위(교정 4차 프롬프트 §검증)
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/risk tests/auto_trade/app/test_entry_execution.py \
    tests/auto_trade/app/test_manage_add_execution.py \
    tests/auto_trade/app/test_passive_entry_lifecycle.py
388 passed in 28.71s

# 전체
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6615 passed, 1 skipped in 337.72s (0:05:37)

$ .venv-win/Scripts/python.exe -B scripts/diagnostics/safety_invariant_check.py \
    --paths 00_auto_trade/src/auto_trade --skip-env-keys
safety invariant check: PASS
```

기준선 대조 = §7-c-4 의 교정 3 차 최종치 **6612 passed, 1 skipped**. 순증 **+3** 은 위 신규 테스트
3 건과 정확히 일치한다 — **신규 실패 0**.

### 7-d-5. 이번에도 남기는 것(정직)

* **bracket 노출에 예약은 세지 않는다.** 06 은 미체결 예약의 명목까지 상한에서 뺀다(사전 예산이라
  보수적으로 맞다). 체결 시점 재검은 *이미 일어난 노출* 을 재는 자리이고 자기 예약은 바로 이 체결로
  소멸하므로, 열린 포지션 + 이 체결만 센다. 두 범위가 다른 이유를 여기 적어 둔다 — 타 심볼 예약이
  같은 심볼에 곧 실릴 경우 이 축은 06 보다 **느슨하다**(그 축은 06 이 진입 전에 이미 걸었다).
* **R4 의 나머지 이월은 손대지 않았다.** 08 스톱 바닥의 0.33(S13/S15)과 미반영 체결 수수료의 자본
  경계(S15)는 R4 도 "이번 신규 차단에 추가하지 않는다"고 명시했고, 전자는 `P/manage/**` 무접촉
  경계 밖이다.

---

## §7-e 교정 5차 — Codex R5 dissent 최소 집합 2 건 (체결 재검의 venue bracket 축)

> 입력 = `pmb_s03_r5.md`(PM-B S03 R5 `dissent`). 두 건 모두 **체결 시 자원 재검의 bracket 노출 축**
> 하나에 모인다: 그 축은 06 의 `venue_bracket` 예산과 **같은 집계**여야 하는데, 교정 4 차의 구현이
> 06 이 세지 않는 항(원가 바닥)을 더하고 06 이 세는 항(타 활성 예약)을 빼먹었다. 증거금·청산 축의
> 좌표(포지션 정체 · 원가 블렌드)는 그대로다 — 이번 교정은 **bracket 축만** 만진다.

### 7-e-1. (1) S1 — 원가 바닥이 06 승인 체결을 거부했다

**반례(Codex 실행 probe).** 부모 SHORT `5@102` · mark 100 · ADD `5@100` · 스톱 101 · 상한 1000.
06 의 `resolve_leg_sizing` 은 `venue_bracket = max_notional − 같은 심볼 활성 노출` 을 **mark** 로 짜서
(500 + 500 = 1000) 수량 5 를 승인한다. 그런데 체결 재검은
`max(blended_notional, open_symbol_notional + 이 체결)` = `max(1010, 1000)` = **1010 > 1000** 으로
같은 체결을 거부했다 — 06 이 승인한 수량이 재검에서 죽는 비대칭이다. ENTRY 레인도 같은 형상이다
(같은 정체의 잔여 taker 가 원가 > mark 로 열려 있는 경우).

**수정.** bracket 축에서 원가 바닥을 **제거**했다. 이 축의 기준가는 06 과 같은 **mark** 이고,
원가(진입가) 블렌드는 증거금·청산 축의 좌표로만 남는다("이 돈이 누구 주머니인가" ≠ "거래소가 이
심볼에 허용한 명목이 얼마인가"). 4 차의 바닥은 "느슨해지지 않게" 하려는 보수 장치였으나, 실제로는
**06 과 다른 좌표계를 섞어** 06 의 판정을 뒤집는 장치였다.

### 7-e-2. (2) S1 — 타 활성 예약이 bracket 노출에서 빠져 있었다

**반례(Codex 실행 probe).** 같은 심볼에 타 활성 예약 500 이 있는 상태에서 06 승인 `4.95` 가 `@102`
로 체결되면 실제 노출은 504.9 + 500 = **1004.9 > 1000** 인데 재검은 `None`(통과)이었다.

**수정.** bracket 노출에 **타 활성 예약의 명목을 더한다**(06 과 같은 항). 제외하는 것은 **이 체결로
종결되는 자기 예약**뿐이고, 그 식별자는 ENTRY = `intent.intent_id` · ADD = `intent.manage_intent_id`
로 `available_margin_at_fill` 의 자기 예약 식별과 **같은 키**다.

**§7-d-5 첫 항목의 정정.** 4 차는 "체결 시점 재검은 이미 일어난 노출만 센다"며 예약 제외를
정당화했다. 그 논거는 틀렸다 — 자기 예약은 이 체결로 소멸하므로 제외가 맞지만, **타 예약은 소멸하지
않는다**. 게다가 후속 maker 체결(`_record_passive_delta`)은 이 재검을 거치지 않고 원장에 직접
기록되므로 "06 이 진입 전에 이미 걸었다"는 사전 검사만으로 그 비대칭을 정당화할 수 없다. 이제 두
축의 범위가 같아져 그 예외 서술 자체가 사라진다.

### 7-e-3. 구현 — 집계 SSOT 를 함수 하나로

`risk/sizing.active_symbol_exposure(portfolio, *, symbol, exclude_intent_id=None)` 을 신설해
**06 과 두 체결 레인이 같은 함수**를 부른다(06 은 `exclude_intent_id=None` — 평가 시점엔 자기 예약이
아직 없다). 06 의 인라인 합산(`open_symbol_notional + 활성 예약`)은 이 함수 호출로 대체됐다:
집계가 두 벌 존재하는 한 같은 종류의 드리프트가 다시 난다.

### 7-e-4. 변경 파일

```
00_auto_trade/src/auto_trade/risk/sizing.py            # active_symbol_exposure 신설 + 06 인라인 합산 재배선
00_auto_trade/src/auto_trade/app/entry_execution.py    # bracket 축 = 06 집계(원가 바닥 제거 · 타 예약 포함)
00_auto_trade/src/auto_trade/app/manage_execution.py   # ADD 레인 동일 교정
tests/auto_trade/app/test_entry_execution.py           # R5 반례 2 건 + 대조군(상한 999/1010 · 예약 무/자기예약)
tests/auto_trade/app/test_manage_add_execution.py      # ADD 좌표 동일 반례 2 건 + 대조군
```

### 7-e-5. 회귀(신규 4 건 — 전부 사전 뮤테이션으로 실효 확인)

| 테스트 | 잠그는 것 |
|---|---|
| `test_entry_execution.py::test_the_bracket_axis_uses_mark_exposure_not_the_cost_basis_floor` | 같은 정체 `5@102`(mark 100) + 체결 `5@100` · 상한 1000 → `None`. 대조군 상한 999 → `unfit`(판정선이 원가 1010 이 아니라 mark 1000). |
| `test_entry_execution.py::test_other_active_reservations_are_counted_in_the_bracket_exposure` | 타 예약 500 + `4.95@102` · 상한 1000 → `unfit`. 대조군 ① 상한 1010 → `None` ② 예약 없음 → `None` ③ **자기 예약**은 세지 않음 → `None`. |
| `test_manage_add_execution.py::test_the_add_bracket_axis_uses_mark_exposure_not_the_cost_basis_floor` | ADD 좌표의 같은 반례(부모 `5@102` mark 100 + ADD `5@100`) + 상한 999 대조군. |
| `test_manage_add_execution.py::test_other_active_reservations_are_counted_in_the_add_bracket_exposure` | 부모 100 + 타 예약 500 + ADD `4.95@102` = 1104.9 > 1100 → `unfit`. 대조군 상한 1110 · 예약 없음 · 자기 예약(`manage_intent_id`) 3 종 → `None`. |

**뮤테이션 실효 확인.** 교정 전 구현(`max(blended_notional, …)` + 예약 미포함)으로 되돌린 상태에서
네 테스트 모두 실패하는 것을 실행으로 확인한 뒤 되돌렸다(ENTRY 2 failed · ADD 2 failed).

### 7-e-6. pytest 요약행 원문 + safety

```
# 지정 범위(교정 5차 프롬프트 §검증)
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider     tests/auto_trade/risk tests/auto_trade/app/test_entry_execution.py     tests/auto_trade/app/test_manage_add_execution.py     tests/auto_trade/app/test_passive_entry_lifecycle.py
392 passed in 28.48s

# 전체
$ .venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6619 passed, 1 skipped in 247.25s (0:04:07)

$ .venv-win/Scripts/python.exe -B scripts/diagnostics/safety_invariant_check.py     --paths 00_auto_trade/src/auto_trade --skip-env-keys
safety invariant check: PASS
```

기준선 대조 = §7-d-4 의 교정 4 차 최종치 **6615 passed, 1 skipped** · 지정 범위 **388**. 순증
**+4**(전체 6619 · 지정 범위 392)는 위 신규 테스트 4 건과 정확히 일치한다 — **신규 실패 0**.

### 7-e-7. 이번에 남기는 것(정직)

* **06 과 재검의 남은 비대칭 1 개 = 자기 예약 처리.** 06 은 평가 시점에 자기 예약이 없어 자연히 세지
  않고, 재검은 명시적으로 제외한다 — 같은 결과지만 **경로가 다르다**. 06 재평가가 자기 예약이 살아
  있는 상태에서 다시 돌면 06 은 그것을 센다(보수). 이 차이는 06 쪽이 더 엄격한 방향이라 누수가 아니다.
* **bracket 축의 mark 는 스냅샷 시점 값이다.** 체결가와 mark 가 벌어진 순간의 노출은 체결가로 실린
  이 체결분 + mark 로 실린 기존분의 혼합이다(06 도 같다). 두 좌표를 하나로 통일하려면 06 을 함께
  바꿔야 하므로 이번 최소 집합에서는 손대지 않았다.
* **`P/manage/**` · `P/execute/**` 무접촉.** 프롬프트 경계 그대로다.
