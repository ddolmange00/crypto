---
type: implementation-plan
status: active
updated: 2026-07-26
component: 06_risk
code_target: 00_auto_trade/src/auto_trade/risk/
---

# 06_risk 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/risk/
  __init__.py
  models.py          RiskLimits, PositionRisk, RiskReservation, RiskApproval/Decision
  units.py           stop_frac/risk_cash/notional/qty finite math
  edge_policy.py     LCB-based risk fraction policy, hard cap
  heat.py            open+pending+partial aggregate and cluster heat
  correlation.py     PSD validation/projection, cold-start policy
  liquidation.py     venue bracket protocol and margin-mode geometry
  reservations.py    CAS/event-sourced reservation ledger
  gates.py           kill/loss/universe/health/duplicate policy
  engine.py          deterministic min-combine evaluator
  ports.py           venue metadata and durable store protocols
```

## 2. TDD 순서

### R1 schemas/units

- finite/positive/unit tests.
- exact example: entry=100, stop=98, equity=10k, 1% → risk=100/notional=5k/qty=50.
- long/short side-correct stop.
- approval has intent digest, portfolio/reservation/bracket version.

### R2 EdgeRiskPolicy/min-combine

- stale/nonpositive LCB deny.
- grade 필드 없이 size 결정.
- edge/feasibility/depth/margin/trade/heat/cluster/bracket 각 binding case.
- 어떤 multiplier 뒤에도 hard ceiling 초과 불가.

### R3 heat/reservations

- open+pending+partial+new 합산.
- stop 없음=UNKNOWN deny.
- reservation id dedup.
- partial consumption/release/unknown reconcile replay.

### R4 correlation

- PSD matrix validation/projection.
- 여러 rho .70~.79 cluster가 pair threshold 아래여도 cap 반영.
- unknown/cold start fail-closed.
- side가 반대인 hedge의 별도 stress policy.

### R5 liquidation/margin

- official bracket fixture adapter.
- cross/isolated, long/short, maintenance amount.
- leverage가 커질수록 buffer 감소.
- blended add와 partial fill 재계산.
- MMR/entry/SL/side/qty 하나라도 missing이면 risk increase deny.

### R6 hard gate matrix

- kill, daily loss, drawdown, universe, duplicate, health.
- approval 이후 kill trip 경합: monotonic kill epoch 불일치 시 submit 0.
- new/add/protection/reduce action별 allow table.
- protective reduce-only carve-out이 risk increase로 위장되지 않음.

### R7 integration/concurrency

- EntryIntent→RiskApproval immutable binding.
- concurrent same intent reservation exactly once.
- one-use approval consumer 2개 중 정확히 하나만 consume, kill epoch 재검.
- portfolio/bracket update 뒤 stale approval 거부.
- 07은 approval 없이는 risk-increasing submit 불가.

### R8 stress/property/replay

- random finite boundary matrix.
- gap-through/impact/funding cost stress.
- crash/replay reservation parity.
- core6 long/short/bracket fixtures.

## 3. 기존 파일 수정·삭제

> **역사 이관 기준(비활성):** 아래 `trade/`·구 config 경로는 V3 설계 당시 migration source다. V2 코드는
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/risk/`와
> app/effect 소비 경계다.

1. `trade/risk/risk_engine.py`: kill/loss persistence를 adapter로 추출한 뒤 신규 engine으로 교체.
2. `trade/risk/liquidation_gate.py`: fail-open helper 폐기, required input typed model로 대체.
3. `trade/risk/correlation_guard.py`, `rolling_correlation.py`: PSD cluster model로 교체.
4. `trade/entry/executor.py`: `_position_size`, leverage, grade size, ladder cap 계산 삭제.
5. `trade/execute/risk_submit.py`: V3 RiskApproval 검증 adapter로 축소.
6. `config/settings.py`: effective composed cap validation 추가 후 V3 cutover 때 중복 sizing env 제거.
7. 기존 tests는 V3 property/integration test로 치환하되 cutover 전 회귀 기준으로 보존.

위 역사 조건은 cutover·purge로 종료됐다. 현행 잔여는 §4와 M7 consumer 계약만 소유하며 env OFF rollback
경로는 만들지 않는다.

## 4. 구현 상태

- [x] Goal 모순·legacy 위험 감사
- [x] 공식 margin/Kelly 자료조사
- [x] 단위·권한·reservation 계약
- [x] R1 schemas/units
- [x] R2 EdgeRiskPolicy/min-combine core (grade-free, edge/capacity/heat/margin/bracket min)
- [~] R3 heat/reservations — 잔여로 적힌 fill-linked consume/release 원장·DB migration도 착지 완료
  (`effect_store.py:1391-1542,4598` + migration 테스트 4종, 2026-08-01 실물감사). **실제 잔여 = partial consumption 생산자뿐**(PARTIALLY_CONSUMED 세팅 0건)
- [~] R4 correlation — cluster 예산 1차선·미등록 fail-closed·hedge 별도 처리 실재; 잔여: PSD 검증/투영·rolling ρ 행렬·cold-start(`risk/correlation.py` 부재)
- [~] R5 liquidation/margin — blended add 재계산도 착지 완료(`risk/management.py` + `test_management_intent.py:775,803` — 문구 stale, 2026-08-01 실물감사). 잔여: multi-tier 재선택·venue parity
- [x] R6 hard gate matrix — kill/daily/drawdown/universe/duplicate/health 6축(`engine.py:114-180`) + action별 allow table + protective 위장 방지 + 테스트 8종 (실물감사 2026-08-01)
- [x] R7 integration/concurrency — 잔여로 적힌 관리 adapter 통합 실배선 완료(`effect_store.py:2028 prepare_management`·`risk/management.py`·`app/manage_execution.py` + 테스트 4종, 실물감사 2026-08-01)
- [~] R8 stress/property/replay — crash/replay parity·core6 fixture·funding stress 실재; property-based 무작위 행렬만 부재
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/risk
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execution
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/entry
```

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.** 공통 패턴 = 소비자 게이트는 정교, **생산자·계약 강제가 통째로 빠짐**.

- [x] **S1 kill 생산자 부재 → 해소 2026-07-17(Stage2 슬라이스3)** — 생산자 = `10_infra §I3c-b` KillPolicy/KillProducer 구현 완료. 06 소비자 계약 = `tests/auto_trade/risk/test_authority_kill_integration.py`로 고정(store.trip→snapshot→engine deny `kill_entries`+stale context claim CAS DENIED). 06 engine 불변 유지. 증거 = `pipeline/results/session_20260717_stage2_slice3_kill_producer.md`
- [x] **S1 edge_risk_slope 사이징 붕괴 → 해소 2026-07-17(Stage2 slice10 R4)** — slope를 폐기하고 research-grounded `style_base_r × tier_mult[style][band]` 정책으로 교체. C-tier도 양수 배수로 진입 유지.
- [x] **S2 units SSOT 우회 → 해소 2026-07-17(Stage2 slice10 R4′)** — engine 수량·위험 환산을 `quantity_from_risk`/`risk_from_quantity` 경유로 통일하고 exact notional binding 회귀를 고정.
- [x] **S2 heat 이원화 → 해소 2026-07-17(Stage2 slice10 R4′)** — 06 `project_heat`의 cash `HeatBudget`을 arbiter에 주입하고 미등록 cluster를 fail-closed.
- [ ] **S2 symbol_notional/venue bracket — 부분 해소 2026-07-17(Stage2 slice10 R4′)** — 동일 심볼 포지션+활성 reservation을 symbol/venue 잔여 cap에서 차감. **VenueBracket multi-tier parity는 R5 잔여**.
- [x] **S3 dead leverage check → 해소 2026-07-17(Stage2 slice10 R4′)** — floating-point tolerance를 명시하고 중복 산술을 제거.

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+보완+설계, lead 실코드 재검증)

> 핵심 판정: **min-combine 골격(engine.py:172-194)은 티어를 이미 수용** — 교체는 3점(edge_policy·부트스트랩 분기·EdgeEstimate 계약)뿐. heat.project_heat(unknown-stop fail-closed)=모범 유지. **진짜 빠진 큰 것 = 08→06 management 경로 + reduce-only carve-out(구조확정 2 미구현).**

### R4 티어 사이징 (edge_risk_slope 폐기 → style×band 티어 + 부트스트랩)

> lead 채택: 배율 입력 = `StrategyOpinion.grade` 문자열이 아니라 **09가 산출한 `EdgeEstimate.calibration_band`(shrunk-EV 밴드)** — Goal("grade로 확대 금지")과 research(tier_mult)의 충돌을 해소(단조성이 밴드 정의에 내장). 수치는 research §R4 후보 범위만 — Stage 2 실측 전 하드코딩 금지.

- [x] **R4-a 계약 확장**: `EdgeEstimate`에 `style`+`graduated`+`calibration_band` 추가, 구조/경제 선택성 분리, `RiskLimits`를 style×band 계약으로 교체.
- [x] **R4-b edge_policy 교체**: bootstrap=`style_base_r×1.0`, graduated=`style_base_r×tier_mult[band]`, max-trade hard cap 유지.
- [x] **R4-c 부트스트랩 게이트 배선**: 경제 LCB와 edge capacity를 graduated-only로 한정하고 approval에 `arming_state` 기록.
- [x] **R4-d 단조성 assert**: `A≥B≥C` 및 양수 배수를 configuration load에서 fail-closed.
- [x] **R4-e 티어↔청산 교차 property test**: 모든 활성 style×band에 `safe_leverage≥1` 승인 셀 고정.

### R4' units/heat 이원화 해소 (S2)

- [x] engine 인라인 산술 → `units.quantity_from_risk`/`risk_from_quantity` 경유(guard 및 exact binding 복구).
- [x] arbiter `marginal_heat[0,1]` 폐기 → 06 `project_heat` cash `HeatBudget` 단일소스 주입.
- [x] symbol/venue cap에서 동일 심볼 포지션+활성 reservation 누적 차감 · dead leverage check tolerance 적용.

### R4'' management 경로 신설 (구조확정 2 — grep 0, lead 확인)

- [x] `evaluate_management_intent` 신설 (42g 2026-07-19): `risk/management.py` — entry min-combine 골격을 `risk/sizing.py`로 추출 공유(entry bit-불변, 2렌즈 교차 확정) + blended 재평가 5불변식: ①단일 레버리지(add=position.leverage 상속·pin, 이질 IM 합산 false-allow 봉합) ②worst-fill 기준가(밴드 손실측 극단) ③밴드 전체 stop 클리어런스 ④blended risk가 per-trade R 소유(기존 open risk 차감 — 트레일로 risk 줄면 add 예산 자연 해제=Turtle 시퀀싱 회계) ⑤context↔portfolio 정합 게이트(팬텀 fail-closed). digest SSOT=manage/intent.py canonical 단일화. 2렌즈(grok+quant) S1 5 봉합·S0=0. 소비 배선=08 42h.
- [x] reduce-only carve-out: kill/protection_debt 중에도 보호 reduce-only는 항상 승인 — 07 X5c action-aware claim(effect_store: PROTECT/REDUCE는 kill 검사 전면 skip)으로 이미 충족(42f flatten 포함), 06 경유 불필요(리스크-감소=08→07 보호경로, 구조확정 2).

### M7 LLM proposal consumer 계약 (2026-07-26)

M7은 06에 새 판단권자나 별도 주문경로를 만들지 않는다. `manage/llm.py` proposal은 08의 결정론적 plan에
대한 bounded opinion이며, clamp가 끝난 **최종 ManagePlan**만 기존 라우팅으로 들어온다.

- [ ] 노출 증가(`ADD_PARTIAL`)는 기존 `ManageIntent → evaluate_management_intent → 07 prepare/claim`을
  통과하며 open+pending aggregate, kill epoch, liquidation, heat, position-version을 재검한다.
- [ ] `TIGHTEN_STOP/PARTIAL_EXIT/FULL_EXIT`은 기존 protective/reduce lane을 사용한다. risk-reducing이라는
  이유로 identity·실잔량·version·protection debt 검증을 생략하지 않는다.
- [ ] provider/model/prompt 필드는 06 승인조건이 아니라 audit provenance다. timeout·malformed·stale는
  deterministic baseline과 동일한 approval/intent digest를 만든다.
- [ ] 06 `allowed/deny/no_inputs`와 reason, proposal/decision/intent/approval id를 반환 전에 durable event로
  남긴다. 현재 ADD 최초 deny의 logger-only return을 없애 검열된 분모를 복원한다.
- [ ] 테스트: LLM ADD의 06 우회 0, kill 재점화·stale version deny, malformed parity, risk-reduce identity
  검증, durable deny/no-input coverage. 타깃=`tests/auto_trade/risk/test_management.py`,
  `tests/auto_trade/app/test_manage_add_execution.py`, `tests/auto_trade/position/test_llm_clamp.py`.

### 부트스트랩 telemetry (채택-lite)

- [ ] `constraint_bindings`(engine.py:197-201 기계산)를 셀별 집계로 09 환류 — "edge 부족 vs depth 부족 vs 미졸업" 구분. `arming_state ∈ {bootstrap, armed_gated, armed_tiered}` 기록.

### 미확인 (Stage 2 실측)
티어 수치 전부(후보 범위만) · calibration_band 단조성 실측 · liquidation multi-tier(VenueBracket 단일 tier → 배열, R5 잔여).

### R4 구현 판정 4건 (2026-07-17 lead — codex STOP 승인, 이 계약으로 구현)
1. **부트스트랩 생산 계약**: 09 lookup은 미졸업 셀에도 **typed EdgeEstimate 반환**(Optional 폐지·n_eff=0 허용 — edge.py 제약 완화). 경제 LCB deny와 edge_capacity min-combine 후보는 **graduated=True에서만** 적용(부트스트랩=구조 요건만, 구조확정 3).
2. **style 권한 바인딩**: `EntryIntent`의 digest-bound 4축 CellKey와 `EdgeEstimate.cell_key`를 06이 exact equality로 검증하고, stale intent digest도 별도 deny한다. **full CellKey resolve는 E5c(Stage2 slice13)에서 완료**.
3. **tier_mult[style][band] 채택**: scalp base_R 0.5%·C/B/A=0.6/1.0/1.3 · day/swing base_R 1.0%·C/B/A=0.7/1.0/1.4 (research 하단 후보 — paper-measurement 다이얼 명시). position/event style은 활성 계약 생길 때까지 기본표 제외. **C-티어 skip 금지**(구조확정 5 — C도 진입, 배수만 축소).
4. **HeatBudget 06 소유**: `project_heat`가 `HeatBudget(portfolio_remaining_cash, cluster_remaining_cash)` 산출 → arbiter 주입(marginal_heat[0,1] 폐기). 미등록 cluster = fail-closed. cluster 안전선 불변.


<a id="dx05"></a>

2026-09-13 코드 대조 후 남은 통합 계약: `app/opportunity_gate.py::_incumbent_opportunities`는
기존 보유를 fixed column으로 넣고, `risk/joint_allocation.py::build_exposure_targets`의
부모 목표는 `(Q+I)*평가가 + 양의 신규 배분`이다(검사 당시1964~1981행). 현재 ADD/HOLD 생산자
검증만으로 일반 목표 축소·리밸런싱이 실배선됐다고 판정하지 않는다. 기존 관리의 실제
thesis/portfolio 목표 변화와 축소 의도를 동일 desired-target 계약에 연결하고, 갱신된 물리
Q/I/R를 기존 risk/prepare/claim 및 캠페인 reducer가 함께 소비하는 반례를 완성해야 한다.
가짜 작은 T를 순수 테스트에 넣는 것만으로 종결하지 않으며, fixed incumbent의 μ를 임의0으로
바꾸어 일괄 청산하거나 별도 optimizer/매매 경로를 만들지 않는다. 이 항목은 DX06/S15와 같은 작업이다.
## 2026-09-11 DX05 목표 노출과 캠페인 위험

> 중앙 `PLAN.md#desk-exposure-goal` 상속. 순수 목표 보존/기존 R 환산·I/R 취소 경합·B/L·entry-stop 위험223개 검증을 인수했다.
> exact parent/version은 reducer→ADD에 연결했다. 실제 목표/예산 영속과 prepare/claim 소비 통합은 진행 중이다.
> [실행 근거](../../pipeline/results/session_20260911_desk_exposure_execution.md). 기존 R4/S07/S15 공동 배분을 확장한다.

**Files:** `00_auto_trade/src/auto_trade/risk/joint_allocation.py`, `risk/models.py:416/545/641`,
`risk/engine.py:377`, `risk/management.py:260`, `risk/heat.py:62`, `risk/sizing.py:147`,
`risk/liquidation.py`, `app/entry_service.py:294`, `app/manage_execution.py`, `infra/effect_store.py`.
기존 `JointAllocationPolicy → AllocationBinding → prepare → evaluate_entry_intent → resolve_leg_sizing`
및 `RiskReservation`을 유일 승인·예약 원장으로 사용한다.

### 단위와 인터페이스

`risk/models.py`에 신규 `ExposureTarget`(symbol, as_of, target_long_notional_usdt,
target_short_notional_usdt, direction_preference, equity_cash, approved_risk_capacity_cash,
source_state_digest, allocation_binding_digest, policy_version)을 둔다.
방향 선호도만 [-1,1]이고 실제 notional/equity는 레버리지 때문에 그 범위를 넘을 수 있다.
현재 승인 R, USDT 위험현금, 명목 USDT, BTC 수량을 같은 변수로 쓰지 않는다.

```python
# 신규 risk/joint_allocation.py 순수 함수. 취소 경합 정리 후 같은 부모·side의 증가 여유만 계산한다.
def increase_headroom(target_notional: float, filled_notional: float,
                      pending_increase_notional: float) -> float:
    return max(0.0, target_notional - filled_notional - pending_increase_notional)

# tests/auto_trade/risk/test_exposure_target.py (신규)
assert increase_headroom(100.0, 40.0, 60.0) == 0.0
assert increase_headroom(100.0, 60.0, 40.0) == 0.0  # pending 20 체결 후 같은 목표
assert increase_headroom(40.0, 40.0, 60.0) == 0.0  # 매수 대기 취소 대상이며 보유 60 축소가 아님
```

함수 호출 전 portfolio/version/as_of/단위/finite/nonnegative(각 side amount)를 검증한다.
이 함수의 값은 축소량이 아니다. `Q=체결 보유`, `I=체결 가능한 증가 잔량`, `R=체결 가능한 축소 잔량`,
`T=배분된 목표`를 각각 같은 평가 가격의 명목으로 만들고 실제 주문 시 부모별 lot 수량으로 변환한다.
기존 pending lifecycle에서 증가·축소·cancel_pending을 구분해 다음 순서로 제어한다.

1. 새 목표와 양립하지 않는 대기 주문의 취소를 먼저 제안한다. 취소 요청 ID는 대상 주문·목표 revision에
   결속하며 확정 전 I/R·예약을 없애지 않는다. 일반 리밸런싱은 해당 취소 경합 중 새 반대 행동을 추가하지 않는다.
2. 취소 경합이 정리된 뒤 `Q>T`이면 신규 축소는 `max(0, Q-T-R)`이고 실제 잔량 `Q-R`를 넘지 않는다.
   `Q<=T`이고 R=0이면 위 증가 여유를 사용한다. 목표와 충돌하는 I/R은 1번에서 정리한다.
3. 구조 무효화·긴급 보호는 취소 확정을 기다리지 않고 실제 잔량에 대한 기존 reduce/protect 경로로 처리한다.
   이때도 R을 중복 요청하지 않으며 취소 이후 late fill은 새로운 실제 잔량으로 즉시 보호/축소한다.

필수 oracle: T40/Q40/I60/R0은 I60 취소·보유 축소0, T40/Q100/I0/R60은 신규 축소0,
T0/Q40/I60/R0 무효화는 I 취소+Q 보호축소, 뒤늦게 I20 체결되면 그20만 추가 보호한다.
취소/체결 어느 순서든 같은 확정 원장에서는 같은 잔량·행동 ID로 수렴해야 한다.
실제 `ExposureTarget` 생산은 기존 공동 배분 결과와 현재 포지션을 사용한다. 새 시나리오 weight를
임의 수익률 μ로 바꿔 추가 사이징하지 않는다. 미측정 조건부 계수는 기존 S10의 0/INCONCLUSIVE 계약을 따른다.

### 공동 목표를 캠페인·부모에 배분하는 계약

`ExposureTarget`은 심볼 합계다. 06 공동 배분에서 신규 `CampaignExposureTarget`과
`ParentExposureTarget` 벡터를 동시에 생산하고 allocation binding에 결속한다.
각 항은 campaign_id, parent_position_id(첫 진입은 planned_leg_id), side, target_notional_usdt,
as_of, portfolio_version, reservation_version, decision_revision, binding_digest를 가진다.
동일 심볼·side에 대해 `sum(parent targets)=sum(campaign targets)=symbol target`을 검사한다.
배분되지 않은 요청량은 requested target의 미충족분으로 남기며 실행 가능한 symbol target에 넣지 않는다.
hedge 두 방향도 같은 portfolio 배분의 별도 항으로 묶고 gross·margin을 공동 평가한다.

기존 `app/manage_execution.py:1555`는 position별 loop다. 캠페인 reducer는 이를 매번 호출하지 않고
한 tick의 일관된 snapshot에서 `(campaign_id, decision_revision)`마다 한 번만 호출한다.
각 부모는 자기 target만 소비한다. prepare/claim 때 공유 portfolio·reservation version과 잔여 배분을
기존 transaction/CAS로 다시 검사한다. 두 캠페인 Q40+Q40에 심볼 T100을 주면 추가 승인 합계는20이며,
각각 심볼 목표100을 소비해60+60을 늘리는 반례가 실패해야 한다. 여러 부모·동시 재시도도 같은 보존식을 따른다.

- target=None은 목표 미산출(신규 증가 근거로 쓸 수 없음), target=0은 명시 flat 목표다.
  기존 allocated_r=0은 증가 cap 0일 뿐 보유 청산이 아니라는 것을 UI·관리·주석에서 일치시킨다.
- `gross=long+short`, `net=long-short`; 각 방향 명목은 동일 as_of 가격과 단위로 계산한다.
  reserved notional·margin은 accepted/cancel_pending/partially_filled의 잔량까지 포함한다.
  취소 요청을 보낸 시점에는 빼지 않고 거래 상태가 확정될 때 기존 예약 transaction으로 해제한다.
- 목표 변경 deadband는 tick/lot·실제 spread/fee·예상 turnover cost와 policy_version에 결속한다.
  비용보다 작은 리밸런싱은 HOLD 이유를 기록한다. hard invalidation·reduce-only 보호는 기다리지 않는다.
- 캠페인 최대 위험 budget B는 최초 06 승인에서 고정하고 thesis root 생애에 결속한다.
  `N_t=실제 누적 realized pnl - 실제 지급 fee + 부호 있는 funding`은 기존 계좌 cash 원장의 고유 사건을
  한 번씩만 합친다. partial close의 학습용 allocated fee/funding을 다시 cash 사건으로 더하지 않는다.
  손실 예산 사용은 `L_t=max(L_(t-1), max(0,-N_t))`인 손실 누적액의 최고값으로 고정한다.
  승인은 `L_t + active_stop_risk_cash + pending_risk_cash + remaining_cost_tail_cash <= B`를 만족해야 한다.
  active는 실제 잔량의 **잔여 회계원가→stop 손실**이다. 선형 USDT 계약은 부모별로
  `remaining_qty * max(0, side_sign * (blended_entry - stop))`를 합친다(LONG +1, SHORT -1).
  기존 `risk/management.py`의 entry 기준 ADD 위험과 같은 좌표이며,
  `PositionRisk.risk_cash`(:450)의 mark→stop 위험으로 대체하지 않는다. mark 기준 heat 상한도 별도로 유지한다.
  pending은 worst permitted fill 가격→stop의 증가분 위험, cost_tail은 아직 지급하지 않은 비용만이다.
  각 항은 중복 없이 비음수이며 정확한 stop/bracket 추정은 기존 S15를 따른다.
  필수 반례: 비용0·B10·qty1·진입100·현재92·stop90이면 L0/active10/추가여유0이다.
  mark→stop의2만 반영해8을 더 승인하고 합산 stop 손실18을 만드는 구현은 실패해야 한다.
  이 budget은 모델 비용하의 승인 상한이며 gap/slippage로 실제 손실이 B를 넘지 않는다는 보장은 아니다.
  초과 시 추가 증가를 거부하고 기존 보호/축소를 수행한다.
- 예약은 `(thesis_root, planned_leg, reservation_revision)`으로 유일하다. 동일 논리 leg의 0-fill 취소 후
  재시도는 예약을 해제/다시 잡되 손실 L을 쓰지 않는다. 10의 budget에서 0-fill 시도를10번 반복해도
  실제 비용이0이면 L=0이다. 부분체결은 pending→active로 옮기고 실제 비용만 N에 반영한다.
  re-add는 새 증거·새 논리 leg이며 같은 B/L을 상속한다. realized net loss3 뒤에는 수익으로
  L을 지우거나 campaign ID를 바꿔 B10 전액을 재사용하지 못한다. thesis root 종료·재개·새 root 판정은
  기존 episode lifecycle의 durable 사건으로만 정하며, 미해결 주문/포지션이 있으면 예산 생애가 끝나지 않는다.
  lifetime admitted risk는 고유 논리 승인 이력의 진단 통계로만 유지하고 별도의 미검증 거래 차단 상한을 만들지 않는다.
  수익만으로 B를 증액하지 않으며 정책 변경은 S15 근거·version에 결속한다.
- Active/Reserved/Emergency margin은 기존 계좌 가용 현금의 상호 배타 집계다. 같은 reservation을
  campaign과 portfolio에서 두 번 더하지 않는다. emergency buffer를 일반 Layer sizing에 재사용하지 않는다.
- same-symbol 여러 포지션의 ADD는 `OpenPositionContext.position_id`와 portfolio row를 exact match한다.
  해당 부모 quantity/leverage/version/side + 전체 심볼 bracket·공동 risk를 함께 확인한다.
  ambiguous legacy는 거절한다. `len(same_symbol_side)` 가드만 제거하는 변경은 금지한다.

### 일반 축소 목표의 원본·유효성·재개 계약 (2026-09-13 진행)

기존 `manage/service.py`의 선출·완화·runner-floor cap 이후 `ReduceDirective`의 실제 잔여 수량을
절대 D로 사용한다. SIGNAL_DECAY의 initial+actual ADD 기반 ratchet, 기존 partial episode의
`PositionSnapshot.partial_residual_floor`, terminal exit demand를 재사용한다. 새 floor 알고리즘을 만들지 않는다.
상세 조사·반례·최소 계약은 [실행 증거](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/exposure_targets_results.md)에 보존한다.

- `ParentExposureDemand`는 원 source Q/I/version, 절대 D(None=unknown, 0=explicit flat), 원 decision/digest,
  evidence/policy, 실제 available_at, WINDOW의 원 expiry 또는 EPISODE의 원 episode ID, predecessor를 보존한다.
  주문 approval TTL을 판단 근거의 expiry로 대신 사용하지 않는다. HOLD/own fill/receipt 갱신은 D를 새로 만들지 않는다.
- 기존 `allocate_management_intents(..., target_requests=())`와 같은 target payload/commit/seal에 원본
  ManageDecision을 함께 보존한다. 감소 요청에 ADD용 edge/intent/binding을 만들지 않는다. capture→publish 사이
  원 source·book·authority 변화는 CAS로 거부한다. 만료 source는 T=None이며 Q+I로 되돌려 pending R를 취소하지 않는다.
- 기존 solve의 현재 Q/I/reservation 자본은 그대로다. T=min(D,current Q+I)×현재 valuation이며,
  제안 축소량을 아직 회수하지 않은 현금으로 간주하지 않는다. source의 원 부분축소 한도를 초과하는 T도 거부한다.
- 앱은 P0/P1·보호 처리 후 일반 축소와 ADD를 공동 할당에 전달한다. campaign controller는 원 reduction의
  상황·우선순위·정책·잔여 stop 기하를 보존하고 현재 parent version/frame의 실제 delta만 기존 effect 경로로 보낸다.
  일반 partial의 D는 체결 시 기존 runner-floor marker에 기록하며 SIGNAL_DECAY의 ratchet은 기존 예외를 유지한다.
- 검증: expired/unknown/fulfilled/HOLD/restart, target commit→journal crash, 동일 source 재수신,
  supersession/new evidence, partial 잔여 stop, pending I/R·cancel/late fill, 두 부모 순차 실제 ADD 체결,
  무관한 book/authority drift 반례. 단위·저장·실제 앱 통합 결과를 구분해 기록하고 전체 완료로 앞당겨 표기하지 않는다.

### Campaign RR와 ECV

09-13 명시적 re-add 해제 계약 구현 착수: 원 reduction D/source를 보존하고 exact predecessor와
새 정상 결정·full intent·원 TTL을 가진 `ParentExposureRelease` 관계를 같은 공동 solve에 전달한다.
선택된 양의 배분에만 같은 publication의 조건부 증가를 허용한다. 미선택·0배분·최종 거절·zero-fill 만료는
원 source의 상태를 유지하고, 실제 positive fill만 해제를 소비한다. 근거/결과 미확인은 ordinary T=None이다.
원 D0 terminal은 일반 ADD로 해제하지 않는다. pending R/예약/현금은 실제 취소·체결 전까지 유지한다.
기존 B/L·공동 배분·source CAS·원본 재개 계약을 그대로 사용하며 별도 optimizer나 주문 경로를 만들지 않는다.
K는 risk/model/projection/gate/exposure store, lead는 관리 앱, B는 기존 ledger/effect 검증을 소유한다.
상세 설계·실제 3상태 반례는
[동일 누적 증거](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/exposure_targets_results.md)에 있다.
활성/달성/만료 source, 두 부모 선택·0배분, CAS·공개 복구·거절·실제 fill을 검증하기 전 완료로 표기하지 않는다.

한 방향·공통 invalidation·선형 계약에서만 DOCX의 수량가중 평단 RR을 쓴다.
양방향·서로 다른 stop·부분청산은 각 cash flow를 평가하고 평단 하나로 줄이지 않는다.
기존 `economic_geometry`의 EntryR/BlendedR와 실현 `net_R`를 보존한다.
`ECV`의 비교 기준은 decision_at 현재 즉시 시장 청산, 기간은 해당 시나리오 horizon,
비용은 이 시점 이후의 incremental fee/slippage/funding/hedge cost다. 이미 실현된 비용은 다시 빼지 않는다.
미보정 weight를 쓰면 `weighted_scenario_value`라는 연구 점수이며 승인 hard gate의 확률 EV가 아니다.
calibrated probability와 검증된 비용/분포가 있는 셀만 기존 R4 목적함수에 증거로 제공한다.

- [ ] 1. target 0/None, I/R 취소 경합·late fill, 부분체결, 복수 캠페인/부모 배분, 양방향 net0/gross>0 반례를 만든다.
- [ ] 2. 기존 allocation binding에 목표·정책·as_of를 결속하고 승인 당시와 prepare/claim 시 재검증한다.
- [ ] 3. 예산·예약·증거금·bracket·liquidation을 기존 S15 계산에 흡수하고 각 거절의 원인/수치/단위를 저장한다.
  0-fill 반복·비용만 발생·부분손실·이익 후 재진입·동일 승인 재수신·새 campaign ID 우회를 각각 검증한다.
- [ ] 4. 선형 단방향 RR의 닫힌식, hedge 비용·funding 부호, realized/incremental 비용 분리 oracle을 검증한다.
- [ ] 5. price/tick/lot·동시 candidate·restart·reservation expiry 변화에 상한 초과가 없는지 통합 검증한다.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/risk tests/auto_trade/storage/test_effect_store.py tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_risk_decision_trace.py
```
Expected: 같은 목표의 반복 처리는 새 주문/예산을 만들지 않음, net0 hedge도 gross·margin 비용을 유지,
합성 포지션 청산버퍼 반례(test_management_intent.py:924) 보존. 기존 numeric 위임 범위에서 정책을 구현하되
새 DOCX의 예시 수치를 검증된 운영 파라미터로 취급하지 않는다.
