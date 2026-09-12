---
type: session-result
updated: 2026-09-12
status: campaign-risk-and-app-capacity-wiring-tested
---

DX05 pure risk capacity→ENTRY/ADD min-combine 및 후속 app 연결을 구현·검증했습니다. Pure risk는 **565 passed in 3.70s**로 쓰기를 종료했습니다. 후속 실제 ADD 실행 52건이 통과했고, 마지막 판정 기록/callback 재검증은 **53 passed in 35.63s**입니다. 영향 범위 177개는 아래 명령으로 분할 검증했으며 단일 실행 177 passed라는 뜻은 아닙니다. 이번 app 제품 코드 쓰기집합은 entry_service.py와 manage_execution.py입니다. ledger/effect/target/gate/bootstrap은 lead/Kierkegaard 구현을 소비했습니다. 중앙 계획·S12는 편집하지 않았습니다.

최신 source-provenance 후속: 관리 app에서 독립 source 대조 후 canonical root를 소비하도록 완료했습니다. **관리 capacity 38 passed in 1.17s**, lead가 지목한 원장 ADD 실패 두 건과 ENTRY source assertion은 보완 후 **3 passed in 4.61s**입니다. 원인은 아래 마지막 절의 `add_below_min_unit`/초기 fixture 정책 불일치였습니다. 위 565/52/53/177은 이전 배선 검증 이력이며 신규 root lifecycle 전체 검증 수가 아닙니다.

앞선 DX01 source semantic revision/bounded store 작업은 **230 passed in 16.24s**, 증거는 [provider_results.md](provider_results.md:7) 및 최신화한 [source_store_results.md](source_store_results.md:10)입니다. 이번 risk 작업과 별개의 실행 결과입니다.

확정 공개 API:

```python
# auto_trade.risk.models — frozen=True, kw_only=True
CampaignRiskCapacity(
    thesis_root_id: str,
    as_of: datetime,
    portfolio_version: int,
    availability: Literal["new", "known", "unavailable"],
    initial_risk_budget_cash: float | None,
    loss_high_water_cash: float | None,
    active_stop_risk_cash: float | None,
    pending_risk_cash: float | None,
    remaining_cost_tail_cash: float | None,
    source_scenario_id: str | None = None,  # 후속 lead 추가: 두 필드는 모두 있거나 모두 None
    source_thesis_id: str | None = None,
)

# auto_trade.risk.joint_allocation — 둘 다 __all__ export
campaign_remaining_risk_cash(
    capacity: CampaignRiskCapacity, *,
    current_group_budget_cash: float,
) -> float | None

campaign_unpaid_cost_per_unit(
    *, side: Side, rates: RoundTripCostRates,
    stop_price: float | None,
    entry_price: float | None,
    unpaid_entry_book_quote: float | None,
) -> float | None

# 기존 evaluator에 추가된 keyword만 표시
evaluate_entry_intent(..., campaign_capacity=None)
evaluate_management_intent(..., campaign_capacity=None, campaign_thesis_root_id=None)

# 공통 순수 sizing에 추가된 keyword만 표시
resolve_leg_sizing(..., campaign_capacity=None,
                   increment_unpaid_cost_quote=None,
                   decision_at=None, campaign_thesis_root_id=None)
```

`new`는 producer가 durable root/alias/lifetime 조회로 신규를 증명한 경우만 사용하며 B=None, L/active/pending/tail=명시적 0을 요구합니다. `known`은 최초 B가 필수입니다. `unavailable` 또는 필수 금액 None은 여유 0으로 발명하지 않고 계산 불가를 반환하며 증가를 거부합니다. 유한·비음수 cash, aware datetime, 정수 portfolio version을 검증합니다. B/L의 영속 소유는 기존 CampaignBudgetState/cash ledger이며 이 타입은 읽은 값의 불변 projection입니다. [타입](../../../00_auto_trade/src/auto_trade/risk/models.py:1225), [모델·현금 테스트](../../../tests/auto_trade/risk/test_campaign_risk_capacity.py:59).

출처 쌍이 없는 legacy ENTRY는 `intent.thesis_id`를 기대 root로 사용합니다. ADD에는 기존 부모 타입의 root 필드가 없으므로 `campaign_thesis_root_id`를 별도로 받습니다. 새 canonical root 계약에서는 source_scenario_id/source_thesis_id를 실제 intent/candidate/position과 독립 대조한 뒤에만 그 root를 전달합니다(최신 후속 절 참조). **source 대조 없이 capacity에서 기대 root를 복사하는 것은 provenance 검증이 아닙니다.** 명시적 capacity에 기대 root 누락/불일치는 각각 campaign_root_unavailable / campaign_root_mismatch입니다. 순수 helper 2개는 root/cutoff/version 검증을 호출자에게 맡깁니다. [ENTRY](../../../00_auto_trade/src/auto_trade/risk/engine.py:375), [ADD](../../../00_auto_trade/src/auto_trade/risk/management.py:408), [root 혼입 반례](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:223).

시간 계약은 capacity.portfolio_version == portfolio.version, capacity.as_of <= decision_at입니다. portfolio 자체가 평가 미래인 경우도 거부합니다. **portfolio.as_of == now 또는 capacity.as_of == portfolio.as_of는 요구하지 않습니다.** 실제 book 수신으로 평가 now가 portfolio 표본보다 늦을 수 있습니다. Engine/management는 실제 입력 now를 common sizing의 decision_at으로 전달합니다. 직접 sizing 호출에 capacity가 있는데 decision_at이 없으면 campaign_evaluation_time_unavailable이며 wall clock을 새로 읽지 않습니다. [지연된 portfolio 표본 반례](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:89).

산술 및 producer 집계 계약:

```text
B_effective = gross_current_group_B                         # new
              min(initial_B, gross_current_group_B)         # known
remaining   = max(0, B_effective - L - active - pending - tail)
q_campaign  = remaining / (risk_geo.stop_distance_quote + increment_unpaid_cost_quote)
notional_cap = q_campaign * risk_geo.entry_price
```

기존 min-combine에 campaign_budget 후보 하나를 추가합니다. **이미 차감된 remaining_group_risk_cash에서 L/active/pending/tail을 다시 빼지 않습니다.** 기존 trade/group/heat/cluster/margin/allocation/venue/hazard 조건은 별도 상한으로 유지합니다. 신규 제약은 기존 수량을 늘릴 수 없으며, venue step의 미세한 IEEE 상향 보정이 campaign cash 상한을 넘으면 승인 전에 거부합니다. 승인된 수량을 사후 수동 조절하지 않습니다. [공통 min-combine](../../../00_auto_trade/src/auto_trade/risk/sizing.py:533), [grid 검사](../../../00_auto_trade/src/auto_trade/risk/sizing.py:629), [단일 차감 fixture](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:111).

Capacity의 active/pending/tail에는 현재 심사 증분을 제외한 동일 root의 사용액을 넣습니다. 활성 잔량은 회계 진입가→stop의 손실 위험과 **EXIT-only tail**입니다. 기존 pending 잔량은 pending stop 위험과 아직 지급하지 않은 entry/exit 비용을 별도로 포함합니다. 현재 증분 비용은 q 분모에서 한 번만 부담합니다. prepare/claim에서 자기 예약을 포함한다면 추가 q를 다시 더하지 않거나, 정확한 자기 order를 제외한 뒤 증분을 한 번 더하는 계약 중 하나로 대사해야 합니다. 취소 요청만으로 pending을 해제하거나 학습용 allocated fee/funding을 실제 현금으로 재청구하지 않습니다.

비용 helper의 `entry_price=None`은 이미 체결된 활성 잔량의 EXIT-only입니다. 이 경우 진입 fee/latency/book은 추가하지 않습니다. 미체결 증분은 unpaid_entry_book_quote를 진입가에 방향별로 적용하고, 이동된 진입가의 정확 entry fee/latency + stop 가격의 정확 exit fee/latency를 기존 execution_costs 함수로 계산합니다. entry가 있는데 book=None, 또는 stop=None이면 None입니다. 정상적인 0 요율/0 book은 0으로 유지합니다. 이 값은 quantity 1당 quote cash이며 qty를 곱하는 소유자는 호출자입니다. [공유 비용 helper](../../../00_auto_trade/src/auto_trade/risk/joint_allocation.py:2152), [독립 Decimal 현금 대사](../../../tests/auto_trade/risk/test_campaign_risk_capacity.py:172), [부분체결 분담](../../../tests/auto_trade/risk/test_campaign_risk_capacity.py:227).

Engine/management는 기존 EconomicGeometry.adverse_entry와 실제 sizing entry의 방향별 차이에서 아직 geometry 손실 거리에 들어 있지 않은 book 비용만 전달합니다. ENTRY의 adverse touch에 이미 포함된 spread를 다시 더하지 않습니다. 비용 요율은 기존 limits.cost_rates입니다. 기존 feasibility tail은 entry 측 모델이므로 exit book/future funding 실측으로 가장하지 않습니다. 활성 진입 비용은 실제 cash L에 이미 반영된 것으로 읽으며 realized_entry_cost_rates 왕복 함수를 활성 잔량에 재사용하지 않습니다. [ENTRY touch fixture](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:156), [LONG/SHORT ADD 실제 지급 fee와 EXIT tail](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:175).

추가 passive 반례도 보완했습니다. LONG에서 confirmed passive limit=105인데 기존 band 상단=101로 승인하면 실제 지정가가 승인 예산 좌표를 넘을 수 있었습니다. 명시적 campaign capacity가 있을 때 지정가와 현재 sizing reference의 방향별 보수적인 가격을 EconomicGeometry 입력에 먼저 반영합니다. SHORT 및 더 불리한 현재 quote도 동일 계약입니다. 비용은 maker 할인 가정 없이 같은 limits.cost_rates와 실제 승인 stop을 사용합니다. lead가 영속화할 book 잔여는 `max(0, direction * (geometry.adverse_entry - approval.approved_entry_price))`입니다. `geometry.round_trip_cost_quote`는 payoff 계산값이므로 stop 비용 tail 대신 저장하면 안 됩니다. [기하 입력](../../../00_auto_trade/src/auto_trade/risk/engine.py:166), [동일 요율 4 fixture](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:245), [지정가 경계 4 fixture](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:267).

변경 파일:

| 파일 | 이번 수정 범위 |
| --- | --- |
| [risk/models.py](../../../00_auto_trade/src/auto_trade/risk/models.py:1225) | 신규 CampaignRiskCapacity와 export/import. 기존 B/L·position 변경 보존 |
| [risk/joint_allocation.py](../../../00_auto_trade/src/auto_trade/risk/joint_allocation.py:2130) | 두 신규 helper 영역과 필요한 import/export만. 기존 목표 배분·campaign 평가 수정 없음 |
| [risk/sizing.py](../../../00_auto_trade/src/auto_trade/risk/sizing.py:261) | context 검증·campaign min 후보·venue grid 후 승인 전 cap 검사 |
| [risk/engine.py](../../../00_auto_trade/src/auto_trade/risk/engine.py:79) | optional capacity 및 기존 기하 기반 비용·root·now 전달 |
| [risk/management.py](../../../00_auto_trade/src/auto_trade/risk/management.py:105) | optional capacity/부모 root 및 기존 기하 기반 비용·now 전달 |
| [test_campaign_risk_capacity.py](../../../tests/auto_trade/risk/test_campaign_risk_capacity.py:59) | 신규 155개 순수 모델/공유 helper fixture |
| [test_campaign_sizing_integration.py](../../../tests/auto_trade/risk/test_campaign_sizing_integration.py:57) | 신규 45개 실제 ENTRY/ADD/common sizing fixture |
| 이 risk_results.md | API·검증·소유 인계 |

검증 명령과 결과:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/risk
# 565 passed in 3.70s

git diff --check -- 00_auto_trade/src/auto_trade/risk/models.py 00_auto_trade/src/auto_trade/risk/joint_allocation.py 00_auto_trade/src/auto_trade/risk/sizing.py 00_auto_trade/src/auto_trade/risk/engine.py 00_auto_trade/src/auto_trade/risk/management.py
# exit 0 (Git LF→CRLF 안내만 출력)
```

전량 risk 테스트는 기존 entry/management 156개와 신규 200개를 포함합니다. Optional context가 없거나 명시적 None일 때 전체 legacy RiskDecision 동일성을 추가로 검증했습니다. 거부 시 approval/reservation 미생성, mark 하락으로 entry→stop 예산을 잘못 풀지 않는 B10 반례, 손실 HWM 유지, initial/current B min, unknown/future/version/root, 순수 helper의 부분체결 비용 분리를 검증했습니다. 테스트는 작은 순수 fixture이며 네트워크·runtime·계정·주문·운영 DB·replay·ollama를 실행하지 않았습니다.

검수: 본 채널이 risk 구현·실제 회귀와 integration 45개를 수행했습니다. Copernicus는 별도 파일에서 Decimal 기준 현금 대사를 포함한 helper 155개를 작성·실행했습니다. Fermat는 읽기 전용으로 비용/인과성/root 경계를 검수했고 root 혼입 및 passive 승인 가격 경계 S1을 채택하여 보완했습니다. 수정 후 추가 확정 S0/S1 없음으로 보고했습니다. 같은 모델 별도 맥락 검수이며 모델 독립 검수는 수행하지 않았습니다.

Pure risk 인계 이후 app 생산자 및 lead의 ledger/effect/target transaction 경로는 아래 ADD 통합에서 검증했습니다. Reader는 portfolio version이 같아도 최신 actual cash와 자기 reservation을 재대사해야 합니다. 순수 capacity는 durable 신규 root 증명이나 원장의 atomic 강제를 대신하지 않습니다. Provider/heatmap 전체 독립 계약 검수는 이전 인계대로 별도 후속 작업입니다.

2026-09-12 후속 app 연결 — pure risk 파일 쓰기 종료 후 추가 배정된 작업입니다. **ENTRY service 12 + 신규 ENTRY 38 + 신규 ADD 26 = 76 passed in 1.95s**를 먼저 확인했습니다. 이어 실제 ADD 실행 52개·보호청산 21개·shadow 2개·판정 기록 26개를 포함한 177개를 실행하고, 실패한 trace fixture를 수정하여 영향 집합 53개를 전량 재검증했습니다. 실제 ADD target admission의 joint gate/target publication 및 bootstrap은 lead/Kierkegaard가 연결한 코드를 읽고 소비했습니다. 제품 코드 쓰기는 종료하며 lead 통합에 인계합니다.

```python
# EntryPreparationService 내부: 반환 None = 실제 port의 unattributed legacy.
# 같은 capacity 객체를 두 risk pass에 사용; prepare에서 같은 limits.cost_rates를 결속.
effect.read_campaign_risk_capacity(
    scenario_id=..., symbol=..., side=..., as_of=decision_at,
    portfolio_version=portfolio.version, rates=limits.cost_rates,
    exclude_client_order_id=exact_client_order_id,
)

# auto_trade.app.manage_execution.AddAdmissionPort (Protocol, keyword-only)
def admit_add(*, intent: ManageIntent, position: OpenPositionContext,
              candidate: ScenarioCandidate, edge: EdgeEstimate,
              feasibility: ExecutionFeasibility, portfolio: PortfolioRiskSnapshot,
              bracket: VenueBracket, limits: RiskLimits,
              campaign_capacity: CampaignRiskCapacity | None,
              now: datetime) -> AllocationBinding | None: ...

# 실제 bootstrap adapter: 추가 context는 keyword로 받되 gate의 실제 서명에 맞춰 선택.
def allocate_managed_increase(*, intent, position, edge, feasibility,
                             portfolio, now, **_context):
    return opportunity_gate.allocate_management_intent(
        intent, position, edge, feasibility, portfolio, now=now).binding

ManageExecutionPipeline(..., knowledge_clock=exchange_clock.now,
                        add_admission=allocate_managed_increase)
```

실제 [bootstrap adapter](../../../00_auto_trade/src/auto_trade/app/bootstrap.py:1524)가 [공통 gate](../../../00_auto_trade/src/auto_trade/app/opportunity_gate.py:704)의 결과 wrapper에서 `.binding`을 반환합니다. 실제 관리 intent의 `manage_intent_id`와 같은 부모를 기존 joint solver로 심사하고, 같은 solve의 parent target과 intent binding을 봉인합니다. 수신된 AllocationBinding을 app이 만들거나 global latest에서 추론하지 않습니다. 공개 [protocol](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:884)과 [생성자](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:1034)를 사용합니다. [실제 통합 assertion](../../../tests/auto_trade/app/test_manage_add_execution.py:328)은 원 callback을 그대로 호출하고, 반환 version/digest와 주문 및 exposure_order_bindings의 actual intent/parent를 대조합니다. [순수 callback fixture](../../../tests/auto_trade/app/test_manage_campaign_capacity.py:101)도 keyword-only 서명을 정확히 선언합니다.

ENTRY는 actual reader 1회→같은 capacity로 preview/final risk→exact 비용 kwargs로 prepare를 연결했습니다. 확장 passive 지정가로 final 수량이 바뀌면 기존 comparison의 수량과 다르므로 `campaign_execution_quantity_changed`로 거부하며 approval/reservation/measurement/effect를 내보내지 않습니다. [조회](../../../00_auto_trade/src/auto_trade/app/entry_service.py:297), [cost binding](../../../00_auto_trade/src/auto_trade/app/entry_service.py:480), [38 fixture](../../../tests/auto_trade/app/test_entry_campaign_capacity.py:96).

ADD는 실제 scenario candidate를 별도로 조회하여 ID/symbol/side/created_at을 검사합니다. 포트폴리오는 기존 mark watermark로 읽고 그 as_of/version을 보존합니다. book fetch 이후 `max(tick, received_at, knowledge_clock())`가 평가/capacity cutoff입니다. 순수 risk preview가 허용하면 admission callback→그 binding으로 같은 capacity·증거의 risk 재검사→prepare로 이어집니다. callback의 허용/보류 반환 이후와 prepare 이후 claim에서 실제 clock을 다시 읽습니다. 보류 결과의 evaluated_at/available_at도 callback 이후 시각이며 과거 평가로 기록하지 않습니다. 이를 저장소 seal/mark 시각 위조로 처리하지 않습니다. callback 부재는 `add_admission_unavailable`, None/빈 identity/0 R는 `add_admission_withheld`입니다. 없는 reader/실제 None legacy는 기존 순수 호환성을 보존합니다. [candidate](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:6742), [reader](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:6826), [callback와 재평가](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:6943), [26 fixture](../../../tests/auto_trade/app/test_manage_campaign_capacity.py:126).

`campaign_cost_entry_price` 추가는 필요하지 않습니다. ENTRY/ADD 공통 builder가 [execute/models.py:612](../../../00_auto_trade/src/auto_trade/execute/models.py:612)에서 `reference_price=approval.approved_entry_price`를 사용하고, risk approval은 risk_geo.entry_price를 담습니다. 공유 app 비용 전달 helper는 같은 limits.cost_rates와 `max(0,direction*(geometry.adverse_entry-approval.approved_entry_price))`만 전달합니다. [helper](../../../00_auto_trade/src/auto_trade/app/entry_service.py:112). LONG/SHORT·E4·passive에서 실제 0.85 잔여와 Decimal fee/latency 대사, ADD에서 3.02 비영 잔여, SQLite 첫 root/pending/retry 비용 대사를 검증했습니다. 표준 builder를 우회해 다른 reference의 주문을 직접 구성하는 입력은 이 app 검증 범위가 아닙니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_manage_campaign_capacity.py tests/auto_trade/app/test_entry_campaign_capacity.py tests/auto_trade/app/test_entry_service.py --tb=short
# 76 passed in 1.95s
```

기존 ADD 실행 fixture도 대사했습니다. 실제 초기 정책이 작은 B를 쓴 뒤 ADD 시점 큰 B로 증액하던 fixture는 FIRST root부터 동일 정책을 사용하고 첫 leg는 symbol notional cap으로 제한하도록 변경했습니다. [test_exit_execution.py](../../../tests/auto_trade/app/test_exit_execution.py:56)의 optional entry_limits→실제 RuntimeConfig, [test_shadow_e2e_smoke.py](../../../tests/auto_trade/app/test_shadow_e2e_smoke.py:185)의 optional config, [test_manage_add_execution.py](../../../tests/auto_trade/app/test_manage_add_execution.py:245)의 명시 clock/book/cost/admission 주입입니다. [clock helper](../../../tests/auto_trade/app/test_manage_add_execution.py:285)는 fixture가 book을 전달할 때 주입된 virtual clock을 전진시키며 전달된 book 시각은 보존합니다. 제품 B 증액이나 target 검사 우회는 없습니다.

실제 callback 연결 후 ADD 전체 첫 실행은 49 passed/3 failed였습니다. 세 실패는 모두 거부되고 체결되지 않았으나 새 durable resume 검사가 app 재검사보다 먼저 거부하여 사유가 달라졌습니다. 부모 삭제/버전 변경은 [exposure_targets.py:555](../../../00_auto_trade/src/auto_trade/infra/exposure_targets.py:555)의 physical parent 재검사, stop 누락은 [trade_campaign_ledger.py:262](../../../00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:262)의 campaign_risk_unavailable입니다. 기대 사유를 실제 선행 검사에 맞추고 [PREPARED·체결량 0·rung 미소비 검증](../../../tests/auto_trade/app/test_manage_add_execution.py:1642)을 유지했습니다. 후속 묶음 실행에서 ADD 52건은 모두 통과했습니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_manage_campaign_capacity.py tests/auto_trade/app/test_entry_campaign_capacity.py tests/auto_trade/app/test_entry_service.py tests/auto_trade/app/test_exit_execution.py tests/auto_trade/app/test_shadow_e2e_smoke.py tests/auto_trade/app/test_risk_decision_trace.py --tb=short
# 171 passed, 6 failed in 200.84s — 6개 모두 별도 판정 기록 fixture. ADD 52개 모두 통과.

.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_risk_decision_trace.py::test_pipeline_add_records_the_allowed_verdict_with_position_join --log-cli-level=INFO --tb=short
# 보완 전: reasons=intent_stale,portfolio_snapshot_stale를 실제 INFO 로그에서 확인.

.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_risk_decision_trace.py tests/auto_trade/app/test_manage_campaign_capacity.py tests/auto_trade/app/test_manage_add_execution.py::test_add_fills_blends_and_zeros_protection_debt --tb=short
# 최종: 53 passed in 35.63s — trace 26 + 신규 ADD 26 + 실제 callback/target/주문 결속 1.

git diff --check -- 00_auto_trade/src/auto_trade/app/entry_service.py 00_auto_trade/src/auto_trade/app/manage_execution.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_exit_execution.py tests/auto_trade/app/test_shadow_e2e_smoke.py tests/auto_trade/app/test_risk_decision_trace.py
# exit 0 (Git LF→CRLF 안내만)
```

Trace fixture의 별도 ManageExecutionPipeline에도 같은 초기 정책·실제 callback·주입 clock을 전달했습니다. ENTRY/ADD의 지연 book 검증은 evaluated_at도 실제 수신 이후라는 현행 계약에 맞췄습니다. [trace 조립](../../../tests/auto_trade/app/test_risk_decision_trace.py:378), [ENTRY 시각](../../../tests/auto_trade/app/test_risk_decision_trace.py:231), [ADD 시각](../../../tests/auto_trade/app/test_risk_decision_trace.py:490). 변경된 53개가 원래 실패 6개를 모두 포함하므로 영향 집합 177개에 확인된 잔여 실패는 없습니다. 53개에는 앞선 묶음과 중복이 있으며 합산하여 230개 app 테스트로 보고하지 않습니다.

후속 app 쓰기 파일: app/entry_service.py, app/manage_execution.py; 신규 test_entry_campaign_capacity.py, test_manage_campaign_capacity.py; 기존 test_manage_add_execution.py, test_exit_execution.py, test_shadow_e2e_smoke.py, test_risk_decision_trace.py; 이 risk_results.md 및 source_store_results.md. 기존 risk·provider 코드의 쓰기는 재개하지 않았습니다.

검수: Copernicus의 ENTRY 38개와 Fermat의 read-only 비용/시각/실제 callback 검수를 흡수했습니다. 최종 검사 범위에서 추가 확정 S0/S1 없음입니다. 같은 모델의 별도 맥락 검수이며 모델 독립 검수는 수행하지 않았습니다. 작은 fixture와 임시 SQLite만 사용했고, 운영 DB/S12/네트워크/계정/외부 주문/대형 replay/ollama는 실행하지 않았습니다.

이전 배선 단계 종료 후 lead의 durable root/alias 계약을 소비하는 추가 배정은 아래와 같이 완료했습니다. Pure risk/models.py·engine.py 및 원장/시나리오 구현의 소유는 계속 lead입니다. Managed callback allocation 테스트의 후속 검증은 본 채널 담당으로 유지합니다.

2026-09-12 canonical root/source identity 후속 완료:

- [manage_execution.py:6838](../../../00_auto_trade/src/auto_trade/app/manage_execution.py:6838): source_scenario_id가 실제 candidate.scenario_id, position.scenario_id, intent.scenario_id 모두와 일치하고 source_thesis_id가 actual candidate.thesis_plan.thesis_id와 일치해야 capacity.thesis_root_id를 사용합니다. 검증한 같은 capacity/root를 preview와 binding 이후 final risk에 전달합니다. 하나라도 다르거나 actual candidate가 미확인/미래/중복이면 callback·prepare 전에 `campaign_source_mismatch`로 기록합니다. 두 source 필드가 모두 None일 때는 예전 candidate-root 대조를 유지합니다.
- [test_manage_campaign_capacity.py:179](../../../tests/auto_trade/app/test_manage_campaign_capacity.py:179): LONG/SHORT의 별도 canonical root, 두 risk pass 동일 객체, source/actual parent/candidate 변경, 미래·중복 candidate, callback/prepare/claim 0회, received cutoff 기록, legacy root 거부, canonical root가 증명되어도 capacity 미래/PV 불일치 거부를 검증했습니다. lead 모델은 source 필드 반쪽 입력을 생성 시 거부합니다.
- 원장 ADD 실패 두 건은 [root_alias_initial.txt:6](verification/root_alias_initial.txt:6)를 읽은 뒤 그 두 case만 INFO로 재현했습니다. 실제 로그는 모두 `manage add denied ... reasons=add_below_min_unit`입니다. 기본 EXIT fixture로 첫 root를 만든 뒤 더 큰 ADD policy를 사용하는 혼합이었습니다. [test_trade_campaign_ledger.py:139](../../../tests/auto_trade/infra/test_trade_campaign_ledger.py:139)와 [두 번째 case:260](../../../tests/auto_trade/infra/test_trade_campaign_ledger.py:260)만 기존 공통 ADD 초기 정책 fixture로 변경했습니다. 초기 B를 사후 늘리거나 최소 단위/allocator/원장 guard를 바꾸지 않았습니다. 두 case의 실제 partial close·선택 layer·현금 대사 assertion까지 통과했습니다.
- [test_entry_campaign_capacity.py:351](../../../tests/auto_trade/app/test_entry_campaign_capacity.py:351)의 새 reader 결과 기대값에 actual intent의 source scenario/thesis를 명시했습니다. source가 None일 것이라는 오래된 assertion만 보완했으며 exact pending/retry cash 검증은 유지했습니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_manage_campaign_capacity.py --tb=short
# 38 passed in 1.17s

.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/infra/test_trade_campaign_ledger.py::test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash tests/auto_trade/infra/test_trade_campaign_ledger.py::test_selected_origin_layer_keeps_parent_average_cost_and_recovers_selection --log-cli-level=INFO --tb=line
# 보완 전 2 failed in 3.49s. 두 실제 사유: add_below_min_unit

.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/infra/test_trade_campaign_ledger.py::test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash tests/auto_trade/infra/test_trade_campaign_ledger.py::test_selected_origin_layer_keeps_parent_average_cost_and_recovers_selection tests/auto_trade/app/test_entry_campaign_capacity.py::test_fresh_sqlite_campaign_prepare_and_pending_reader_use_same_cash_basis --tb=short
# 최종 3 passed in 4.61s

.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_manage_add_execution.py::test_add_fills_blends_and_zeros_protection_debt tests/auto_trade/app/test_manage_add_execution.py::test_add_fill_observed_at_is_the_consumed_book_receive_time_not_tick_now tests/auto_trade/app/test_risk_decision_trace.py::test_pipeline_add_records_the_allowed_verdict_with_position_join tests/auto_trade/app/test_entry_campaign_capacity.py --tb=short
# source assertion 보완 전: 40 passed / 1 failed in 5.75s. 실제 ADD 3개 모두 통과.
# 유일 실패인 ENTRY source assertion은 위 3개 표적 실행에서 보완 후 통과.
```

후속 쓰기집합은 manage_execution.py, test_manage_campaign_capacity.py, test_entry_campaign_capacity.py, 원장 integration test의 위 두 초기 fixture 선택, 이 결과 파일입니다. git diff --check 통과했습니다. Fermat의 read-only source 검수에서 확정 S0/S1 없음이며 제안한 미래·중복 candidate 및 증명된 source의 capacity 인과성 반례를 추가해 통과했습니다. 실제 root succession/alias lifecycle 전체와 별도 codec 실패는 lead 소유이며 이 제한 검증으로 완료 주장하지 않습니다. hypothesis display TTL은 물리 root lifecycle 근거로 사용하지 않았습니다. 현재 본 범위에 남은 확인된 ADD 실패는 없고 제품 코드 쓰기는 종료합니다.
