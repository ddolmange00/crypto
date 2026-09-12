---
type: session-result
updated: 2026-09-13
status: pure-controller-and-durable-journal-tested-runtime-wiring-owned-by-lead
---

DX06 bounded pure campaign controller. 제품 쓰기집합은 manage/models.py와 manage/lifecycle.py이며 app/manage_execution.py 인계 이후 app 쓰기는 재개하지 않았습니다. 신규 controller fixture는 tests/auto_trade/manage/test_campaign_controller.py입니다. 공용 risk/scenario 모델·원장·effect·bootstrap·journal·계획 파일 편집 및 hedge 실행 확장은 이 작업에 포함하지 않습니다. 순수 controller 세 파일은 lead에 쓰기 인계합니다.

공개 API (신규 dataclass는 frozen=True, kw_only=True):

```python
# auto_trade.manage.models
TradeCampaignState  # flat/scout/building/full/harvesting/reducing/hedged/invalidated/emergency_exit

TradeCampaignParent(
    position_id: str, position_version: int, side: Side,
    layer_ids: tuple[str, ...], remaining_quantity: float | None,
    pending_orders: tuple[PendingExposureOrder, ...] | None,
    facts: tuple[SituationFact, ...] = (),
    planned_add_leg_id: str | None = None,
    add_band: tuple[float, float] | None = None,
    consumed_add_leg_ids: tuple[str, ...] = (),
    lifecycle: LifecycleState | None = None,
)

TradeCampaignView(
    # 기존 ExposureCoordinates 전체를 상속: target와 같은 valuation/version 좌표
    symbol: str, as_of: datetime, portfolio_version: int, reservation_version: int,
    decision_revision: int, binding_digest: str, policy_version: str,
    valuation_price: float, unit: str = "USDT",
    trade_campaign_id: str, state: TradeCampaignState, revision: int,
    evidence_digest: str, parents: tuple[TradeCampaignParent, ...],
    parent_targets: tuple[ParentExposureTarget, ...], parents_complete: bool,
    invalidation: bool | None = None,
    initial_budget_cash: float | None = None,
    remaining_budget_cash: float | None = None,
    active_stop_risk_cash: float | None = None,
    pending_risk_cash: float | None = None,
    remaining_cost_tail_cash: float | None = None,
    margin_available_cash: float | None = None,
    net_cash: float | None = None,
    last_evidence_digest: str | None = None,
    last_target_digest: str | None = None,
    rebalance_floor_notional_usdt: float = 0.0,
)
# properties: current_long_notional_usdt/current_short_notional_usdt,
#             target_long_notional_usdt/target_short_notional_usdt

CampaignActionPlan(
    trade_campaign_id: str, campaign_revision: int,
    target_decision_revision: int, target_binding_digest: str, reason: str,
    requested_quantity: float | None = None,
    planned_add_leg_id: str | None = None,
    cancel_requests: tuple[tuple[str, str], ...] = (),  # exact (order_id, request_id)
)
ManageDecision.campaign_plan: CampaignActionPlan | None = None

# auto_trade.manage.lifecycle
propose_campaign_actions(view: TradeCampaignView,
                         target: CampaignExposureTarget) -> tuple[ManageDecision, ...]
```

`revision`은 producer가 복원한 캠페인 입력 revision, `decision_revision`은 DX05 target solve revision입니다. `last_evidence_digest`는 이미 소비한 근거를 알려주는 입력이며 같은 근거로 ADD 기회를 늘리지 않습니다. last_target_digest는 읽기 투영으로 보존합니다. 이 순수 함수가 revision·state·digest를 갱신하거나 확인 횟수를 누적하지 않습니다. 동일 입력은 동일 action ID/취소 request ID를 반환하고 실제 적용 후의 pending/fill 변화는 다음 view로 소비합니다. 기존 position LifecycleState는 별도로 그대로 보존합니다.

Q/I/R/목표 계약:

- parent_targets는 같은 캠페인의 DX05 완전 벡터입니다. 캠페인 aggregate를 각 부모에 복사하지 않습니다. 기존 target coordinate·parent identity/version·side 검증과 부모 합계 보존을 적용합니다. 아직 체결되지 않은 planned-leg target도 합계에는 포함되지만 가짜 physical position ID를 만들어 관리 주문을 제안하지 않습니다. FLAT의 첫 entry는 기존 Scenario→Entry→Risk 경로 소유입니다.
- Q는 실제 remaining quantity × 동일 valuation price, pending I/R는 기존 PendingExposureOrder의 executable residual입니다. cancel_pending도 잔량에 포함합니다. 일반 수량·취소 충돌은 기존 risk.joint_allocation.reconcile_exposure_target을 호출합니다. 취소 확정 이전에 증가·축소 잔량을 0으로 보거나 해제된 예산으로 사용하지 않습니다.
- 일반 추가 축소는 max(0,Q−T−R), 증가는 max(0,T−Q−I)입니다. 신규 취소가 나오거나 캠페인의 어느 부모에 cancel_pending/미확인 Q·pending이 있으면 다른 부모도 ADD를 기다립니다. 이미 cancel_pending인 order에 새 취소 ID를 발급하지 않습니다. 알려진 부모의 감소와 P0/P1 보호는 증가 대기와 별개입니다.
- None Q/pending/target은 미확인, Q=0/빈 pending tuple/target=0은 실제 0입니다. UNKNOWN을 flatten target으로 바꾸지 않습니다. 알려진 0 target은 실제 잔량 축소를 제안합니다. signed net_cash는 실제 현금 투영이며 net notional이 0이라고 양쪽 gross 위험이 0이 되지 않습니다.
- ADD는 SCOUT/BUILDING/HARVESTING의 실제 열린 부모, 새 근거, 미소비 planned leg/band, 알려진 위험·비용·초기/잔여 budget·margin을 요구합니다. proposed requested_quantity는 DX05 headroom 상한이며 승인 수량이 아닙니다. 같은 06 risk/prepare/claim이 실제 양을 결정해야 합니다. FULL/FLAT/HEDGED/INVALIDATED/EMERGENCY_EXIT와 종결 parent를 새 ADD로 부활시키지 않습니다.

우선순위와 실제 취소:

- P0/P1 facts는 기존 resolve_manage_action의 동일 보호·무효화 격자로 처리합니다. P1 full exit가 protection debt보다 우선하는 기존 service 옵션도 동일하게 사용합니다. 이 긴급 판단은 unknown/stale target이나 일반 cancel 대기에 막히지 않습니다. Q=0이어도 kill/hard 사실은 pending increase 취소를 유발합니다.
- P2/P3 판단의 실제 부분청산·stop 기하는 기존 position lattice 소유입니다. 해당 부모의 일반 target delta는 기존 pending reduce를 취소하거나 ADD로 대체하지 않으며, 캠페인 증가도 대기합니다. 이 reducer가 P2 사실만으로 임의 partial fraction을 발명하지 않습니다. 최종 app 조립은 기존 position 결정과 함께 우선순위대로 소비해야 합니다.
- 출력 CANCEL_RESTING의 campaign_plan에는 실제 order/request ID가 있습니다. 기존 CancelRestingDirective는 planned rung 폐기이며 물리 취소가 아니므로 이 신규 payload를 그 경로로 버리면 안 됩니다. 후속 lead 조립이 기존 effect cancellation 경로에 정확한 physical order ID를 전달해야 합니다. 취소 요청은 취소 완료를 뜻하지 않습니다.
- 긴급 close의 requested_quantity가 알려졌다면 기존 pending R를 차감한 추가 수량이며, 0은 추가 체결 필요가 없다는 뜻입니다. None은 미확인 수량/기존 보호 판단으로, 기존 보호·close consumer가 현재 물리 상태를 다시 읽어 처리해야 합니다. ADD의 None/0 승인으로 해석하지 않습니다.
- 일반 target 결정은 새로운 market event를 만들지 않으며 Situation.NO_MATERIAL_CHANGE와 typed plan.reason/evidence_refs로 allocation 변경 원인을 구분합니다. policy_version은 manage:campaign:v1입니다. 기존 P0/P1 결정의 action/priority/route/사실은 보존합니다.

최종 검증:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/manage/test_lifecycle.py tests/auto_trade/manage/test_priority_models.py --tb=short
# 88 passed in 0.91s
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/manage --tb=short
# 신규 controller fixture 작성 전: 1784 passed in 6.01s
# 신규 controller fixture 포함 최종: 1939 passed in 5.62s (신규 155건)
git diff --check -- 00_auto_trade/src/auto_trade/manage/models.py 00_auto_trade/src/auto_trade/manage/lifecycle.py tests/auto_trade/manage/test_campaign_controller.py
# exit 0; LF/CRLF notice only
```

Fermat read-only 검수의 두 S1(Q=0 hard fact의 pending 취소 누락, P2 축소를 ADD/취소로 뒤집는 경계)을 채택·보완했습니다. 보완 후 해당 검수 범위에서 추가 확정 S0/S1 없음입니다. Copernicus가 신규 155개 fixture를 작성하고 파일 쓰기를 반납했습니다. 첫 신규 실행 154 passed/1 failed에서 발견한 문자열 취소 pair의 잘못된 tuple 변환을 구조 검증으로 수정했으며 최종 전체 manage 1939건이 통과했습니다. 두 자식 모두 종료됐고 미회수 산출은 없습니다. 모델 독립 검수·실제 app/runtime 연결 완료 주장은 하지 않습니다. 순수 함수에는 I/O·store·wall clock·주문 실행이 없습니다.

실파일 근거: `00_auto_trade/src/auto_trade/manage/models.py:284`의 optional campaign_plan, `:287`의 TradeCampaignState, `:300`의 CampaignActionPlan, `:338`의 TradeCampaignParent, `:389`의 TradeCampaignView; `00_auto_trade/src/auto_trade/manage/lifecycle.py:335`의 reducer; `tests/auto_trade/manage/test_campaign_controller.py:114`부터 실제 Q/I/R·취소·재시도·unknown·P0/P1·P2/P3·좌표·입력 검증 assertion. 후속 app은 정상 position 계획과 이 reducer를 우선순위대로 합치고 physical cancel payload를 기존 effect 취소 경로로 전달해야 합니다.

## 2026-09-13 durable campaign view/journal 후속

최종 상태: durable producer/journal 구현·표적 검증 완료, **journal/target 96 passed + funding/root 32 passed = 서로 다른 128건**입니다. 이 결과는 위 순수 controller 1939건과 별도 실행입니다. 후속 제품 쓰기는 `infra/trade_campaign_ledger.py`에 한정했습니다. 기존 root/alias/candidate identity 생산자는 보존하며, 아래 실제 funding 반례에 필요한 completion proof 읽기만 보완했습니다. app/effect/targets/기존 root 테스트·공유 계획 파일은 편집하지 않았습니다. ledger 및 두 전용 테스트 파일 쓰기를 lead에 인계합니다.

```python
# auto_trade.infra.trade_campaign_ledger; all new records frozen=True, kw_only=True
CampaignParentPlan(
    *, position_id: str, position_version: int, scenario_id: str, available_at: datetime,
    facts: tuple[SituationFact, ...] = (),
    planned_add_leg_id: str | None = None, add_band: tuple[float, float] | None = None,
    consumed_add_leg_ids: tuple[str, ...] = (), lifecycle: LifecycleState | None = None,
    add_intent: ManageIntent | None = None,
)

CampaignManagementJournal(path, *, clock)
journal.capture(
    *, target: CampaignExposureTarget, portfolio: PortfolioRiskSnapshot,
    plans: tuple[CampaignParentPlan, ...], rates: RoundTripCostRates,
    as_of: datetime, evidence_digest: str,
    invalidation: bool | None = None, margin_available_cash: float | None = None,
    rebalance_floor_notional_usdt: float = 0.0,
) -> CampaignManagementSnapshot
journal.commit(
    snapshot: CampaignManagementSnapshot, decisions: tuple[ManageDecision, ...],
    *, state_after: TradeCampaignState,
) -> CampaignManagementReceipt
journal.latest(trade_campaign_id: str, *, as_of: datetime) -> CampaignManagementReceipt | None
journal.recover(trade_campaign_id: str) -> CampaignManagementReceipt | None

# snapshot fields
view: TradeCampaignView
target: CampaignExposureTarget
thesis_root_id: str
input_digest: str
source_cutoff: datetime
previous_revision: int
source_json: str
input_json: str
unrepresented_pending_order_ids: tuple[str, ...] = ()
recorded_decisions: tuple[ManageDecision, ...] | None = None
recorded_state_after: TradeCampaignState | None = None
publication_pending: bool = False
# snapshot.capacity property -> CampaignRiskCapacity | None, exact captured B/L/cost; no DB access

# receipt fields
trade_campaign_id: str
thesis_root_id: str
revision: int
input_digest: str
source_cutoff: datetime
written_at: datetime
visible_at: datetime | None
state_after: TradeCampaignState
decisions: tuple[ManageDecision, ...]
```

App 連携 계약:

1. 기존 정상 position 계획과 긴급·보호 실행을 마친 뒤 실제 portfolio/book으로 공동 target을 발행합니다. 이후 캠페인/root별 `capture`를 호출합니다. `plans`는 그 root의 모든 현재 physical parent를 정확히 한 번 포함해야 합니다. `facts=plan.firing_facts`, 실제 `plan.add_intent`, 전이 후 lifecycle을 사용합니다. 이 store는 purecontroller를 호출하지 않습니다.
2. `view.as_of`는 target source 좌표, `source_cutoff`는 발행 receipt까지 포함한 이번 읽기 cutoff입니다. plan receipt와 physical source는 target.as_of 이하여야 하고, target 자체의 실제 written/visible receipt는 capture.as_of 이하여야 합니다. target 발행 후 book/cash/취소가 바뀌면 새 공동 solve를 요구합니다. 현재 SQLite projection을 과거로 재생하거나 portfolio version을 만들어 맞추지 않습니다.
3. 실제 canonical root·alias·candidate receipt를 기존 resolver로 대조합니다. ADD intent는 기존 payload digest, 정확한 parent/scenario/version/side/leg/band/lifetime과 원본 parent leg를 검증합니다. 기존 assembler의 pyramid/secondary 파생 rung을 별도 candidate.legs 목록으로 차단하지 않습니다. 기존 06 permission/risk와 prepare/claim의 target binding 검증은 계속 소유 경로입니다.
4. `evidence_digest`는 true closed-setup/source ID 묶음으로 구성합니다. frame/time/revision/decision ID나 수량·pending 변화로 새 ADD 근거를 만들지 않습니다. journal은 선택 기록 시 해당 source digest와 target digest를 보존합니다. 새 target/잔량만 바뀌어도 이전 consumed evidence는 유지되므로 같은 근거의 ADD 기회가 늘지 않습니다.
5. `recorded_decisions is None`인 새 입력만 순수 reducer에 전달하고, 선택한 결정을 `commit`한 후 기존 실행 경로로 보냅니다. 이미 저장된 입력은 원래 view/revision/decisions와 `recorded_state_after`를 반환합니다. journal receipt는 실행 허가·체결·취소 확인이 아닙니다. no-op retry는 새 clock 조회·쓰기 없이 원 receipt를 반환합니다.
6. 정확한 actual-side CampaignExposureTarget 하나를 넘깁니다. 현재 root는 단일 side이며 hedge 동시 조정은 별도 후속입니다. 미체결 planned parent에 actual position/version이 없으면 가짜 부모를 만들지 않고 `unrepresented_pending_order_ids` 및 `parents_complete=False`를 반환합니다. 이 상태의 원래 entry 취소/복구는 기존 entry lane 소유입니다.
7. 실제 I/R는 execution residual이며 cancel_pending도 잔량을 유지합니다. cancel latch는 기존 `effect_transitions_v1`의 정확한 `passive_cancel/requested` receipt와 시각을 확인합니다. legacy 요청 시각만 있는 행·누락·미seal·미래 receipt는 거부합니다. app의 물리 취소 요청 뒤 기존 `_drive_passive_entry`/`_cancel_working_passive`가 late-fill 보호와 잔량 정리를 수행해야 합니다. journal은 이 작업을 복제하지 않습니다.
8. 같은 batch의 여러 root는 첫 일반 dispatch 전에 각 root의 선택 기록을 commit합니다. 먼저 효과를 실행해 actual book이 바뀌면 다른 root의 이전 snapshot commit도 거부합니다. 이 경우 새 book으로 공동 solve/capture해야 하며, 이전 portfolio version이나 target을 재작성하지 않습니다.

저장 계약: `campaign_management_decisions_v1`은 root/campaign revision별 append-only source 및 선택 결정을 보관합니다. 입력 digest는 원천 snapshot과 실제 pure view를 함께 결속합니다. `BEGIN IMMEDIATE`에서 최신 root revision·target·physical book·현금/비용/ownership을 CAS하고 raw actual clock의 `campaign_management` HWM과 source를 같이 commit합니다. 그 뒤 별도 실제 clock으로 seal합니다. 실패한 seal은 원 source와 HWM을 보존하고 과거 cutoff에는 가시화하지 않습니다. 읽기에는 query_only와 한 read transaction을 사용합니다. 운영 DB·외부 주문은 건드리지 않았으며 DB 검증은 임시 fixture에만 수행했습니다.

재시작: source commit 이후 seal 전에 중단되고 book/target이 바뀌면 원래 snapshot을 재구성할 수 없으므로 명시적 `recover(campaign_id)`를 제공합니다. 저장 원문·digest·revision·상태는 그대로 두고 실제 복구 clock으로 seal합니다. 없음/이미 seal은 clock·DB 쓰기 0회입니다. 반환은 과거 선택 기록이며, 현재 book에 대한 dispatch 권한이 아닙니다. lead는 recover 후 최신 physical/target으로 새 capture를 수행하고 기존 prepare/claim을 사용해야 합니다. 생성자에서 미seal 기록을 몰래 공개하지 않습니다.

완료 시각 반례: 실제 청산 T+2 후 no-cash funding 완료 receipt T+6, setup T+3/T+6/T+7의 raw resolver·public capacity를 대조했습니다. 수정 전 2 failed/1 passed이고 T+3/T+6도 새 root가 됐습니다. `funding_complete` 현재 flag만으로 완료 시각을 추정하던 `_completed_root_proof`에 exact sealed economics revision(또는 처음부터 완료된 base fill receipt)을 포함했습니다. 현재 14 신규 + 기존 root permanent 18 = **32 passed in 9.49s**이며 T+3/T+6은 기존 B/L을 유지하고 T+7만 새 root, proof.closed_at=T+6입니다. 현금 두 행은 변경 없이 동일합니다. 기존 root 테스트는 자식 검수 전후 SHA256 동일입니다.

검수 역할: Fermat = root receipt 반증·보완 검수 및 신규 root receipt fixture, 이어 journal read-only 인과성 검수. Copernicus = 전용 journal fixture 및 실제 작은 passive 주문/파생 intent 검증. 기존 두 자식만 재사용했으며 로컬 LLM·replay·runtime·유료 접근은 실행하지 않았습니다. RAM 제약에 따라 넓은 app 회귀는 lead 소유로 남깁니다.

최종 실행 명령·결과:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/infra/test_campaign_management_journal.py tests/auto_trade/infra/test_exposure_targets.py --tb=short
# 96 passed in 21.83s — Copernicus 실행, 전용 journal + 기존 target 회귀
python -B -m pytest -o addopts='' -q --tb=short -s -p no:cacheprovider tests/auto_trade/infra/test_campaign_management_root_receipt.py tests/auto_trade/infra/test_campaign_root_lifecycle.py
# 32 passed in 9.49s — Fermat 실행, 14 신규 receipt + 18 기존 root
```

주 에이전트는 import 및 임시 SQLite capture→commit→decode→동일 입력 retry를 실행했고, 신규 테스트 assertion 전량을 읽었습니다. 세 제품/테스트 파일의 bounded whitespace/conflict-marker 검사는 PASS입니다. 세 파일은 기존 공유 작업의 untracked 상태이므로 `git diff --check`만으로 검증했다고 주장하지 않습니다. 초기 journal 실행의 6실패는 fixture의 `publish(intent_bindings=...)` 누락이었고 보완 후 최종 96건에 포함됐습니다. 복구 probe 추가 전 49개 전용 fixture도 통과했습니다.

추가 검수 S1: source commit/seal 중단 뒤 book/target이 바뀐 재시작에서 공개 복구 API가 막히는 점을 정적 검수로 채택했습니다. 명시적 recover와 실제 maker late-fill/target 재발행 probe를 추가했습니다. 원본 snapshot/decisions/state/written 시각 불변, 현재 clock의 seal, 과거 cutoff 미가시성, 새 snapshot에 옛 결정 재사용 거부, 새 revision 정상 진행을 최종 96건에서 확인했습니다. Fermat의 보완 후 읽기 검수에 추가 확정 S0/S1은 없으며, 두 자식은 모두 종료·쓰기 반환했습니다. 회수 대기 산출은 없습니다.

실파일 근거:

- `00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:99` journal schema, `:214` 기존 root proof와 zero-cash funding receipt 보완, `:1026` CampaignParentPlan, `:1077` snapshot/`:1092` capacity, `:1102` receipt.
- 같은 파일 `:1180` exact target/physical/cancel receipt snapshot, `:1345` capture, `:1477` commit/CAS, `:1565` recover, `:1590` PIT latest.
- `tests/auto_trade/infra/test_campaign_management_journal.py:76`부터 readonly·unknown·실행/receipt 왕복, `:328` actual passive residual/late fill, `:493` 기존 pyramid_permission/secondary_rung_id와 실제 ADD assembler, `:575` source INSERT rollback, `:618` actual book 변경 후 recovery 반례.
- `tests/auto_trade/infra/test_campaign_management_root_receipt.py:145` 실제 no-cash funding root oracle, `:187` 결측/미seal/미래/incomplete 반례, `:224` 처음부터 완료된 base receipt.

남은 범위: lead의 app/effect wrapper 연결과 runtime 전체 합동 검증입니다. 현물·외부 주문 실행, hedge 조정, 운영 DB migration/기동은 이번 검증에 포함하지 않았습니다. 복수 economics revision이 정확히 같은 시각에 충돌하는 조합은 별도 실행하지 않았으며 현재 구현은 같은 최신 시각의 incomplete 증거를 새 root 승인으로 취급하지 않습니다. 모델 독립 검수는 실행하지 않았습니다.

최종 인계 SHA256: ledger `5803AE4595D0BA15122CC6DE8DECA08111B7AFFF0E7991F1A4018BCC3C2AA10A`; journal fixture `BC44D36E2E3E0CFC284C84255C18F7BD94F51E2708906C5CEAB04D685E3CA659`; funding receipt fixture `6EEA8083A379DDEAD07883FF9A8EE7CA56500E3F27D6B4A5DE9D9C5ABCDEC840`.
