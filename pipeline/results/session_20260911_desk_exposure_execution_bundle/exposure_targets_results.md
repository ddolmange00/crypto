# DX05 target producer/store integration — management batch + request selection verified

## 2026-09-13 conditional release 구현 진행 — downstream callable 고정

대표님 구현 승인으로 K가 risk/models.py, risk/joint_allocation.py, app/opportunity_gate.py, infra/exposure_targets.py 및 대응 테스트를 배타 수정 중입니다. 아래 READ-ONLY proposal의 상태를 이 절이 supersede합니다. **전체 완료 인수 전이며 lead/B app·journal·effect consumer 배선은 별도 소유입니다.**

- `risk.models.ParentExposureRelease(*, request_id, parent_position_id, supersedes_request_id, increase_intent_id, increase_intent_payload_digest, increase_parent_key, planned_leg_id, source_kind, source_ref_id, source_digest, source_evidence_digest, available_at, validity_kind, expires_at=None, episode_id=None)`.
- `infra.exposure_targets.ExposureReleaseRequest(*, release, increase_intent, source)`; **app.opportunity_gate에서 동일 타입 re-export**. full original ManageIntent + elected normal ADD ManageDecision을 유지합니다. `exposure_decision_digest(source)`와 `exposure_release_evidence_digest(source)`를 source 두 digest에 사용합니다. 후자는 normal evidence refs/geometry/situation/policy를 사용하고 frame/receipt/decision/position ID만으로 새 증거를 만들지 않습니다.
- `gate.allocate_management_intents(requests, portfolio, *, now, target_requests=(), release_requests=())`. 기존 `ManagementAllocationRequest.requested_quantity_cap` 및 singular delegation 보존. release의 increase_intent는 해당 normal request.intent와 전체 equality 필요. 원본 재개 시 TTL/decision/source 재작성 금지.
- `store.capture_book(portfolio, *, as_of, campaign_requests=(), demand_sources=(), release_sources=())`; release는 staging만. `store.publish(..., selected_releases=())`의 값은 **staged release request ID 문자열 tuple**입니다. store가 original/projected weight, full intent source geometry, 부모, 실제 risk-unit 변환을 대조하므로 자유 boolean 권한이 아닙니다.
- `read_exposure_source_states(connection, *, decision_at) -> Mapping[str, ExposureSourceState]`: caller의 동일 DB transaction 필수, writer/migration 없음. state 필드 `head_request_id`, `retained_source: ExposureDemandSource`, `release`, **`latest_release_request: ExposureReleaseRequest | None`**, `releases`, `disposition`, `effective_demand`, `bound_origin_ref`, `reason`. 현재 publication payload에서 full 원 intent/decision/TTL 복원. HOLD/U1 재개는 `latest_release_request`를 그대로 보내십시오. 옛 demand getter는 원 D 감사용으로 유지합니다.
- `ManagementExposureBatch.source_states`는 위 map을 추가 반환합니다(default factory, 기존 positional 필드 보존). `demand_sources`도 원 D를 계속 반환합니다.
- `exposure_release_denial(connection, *, binding_digest, intent_id, decision_at, client_order_id=None) -> str | None`: 동일 tx의 increase fence. 기존 `validate_target_claim`과 `order_target_denial`에 연결했습니다. B의 CampaignDispatchRef/원 election/최종 06 검사는 계속 필요합니다. accepted maker 실제 late fill을 검열하는 데 쓰지 않습니다.
- `ParentExposureTarget.release_request_id: str | None = None`: 원 D를 `requested_notional_usdt`에 유지하면서 source 해제 target을 구분합니다. store가 full retained source 및 selected grant와 ID를 대조합니다. 신규 일반모드·숫자·현금/예약/B/L 수정 없음.

**B seam:** 기존 main DB `campaign_management_decisions_v1`의 target binding+선택 hash+full origin intent와 `read_add_disposition`의 exact CampaignDispatchRef를 읽습니다. effect 전 최종06/경제적 거절은 기존 `record_add_disposition`로 기록해야 합니다. 별도 outcome이 없으면 state unknown/T=None, 같은 selected binding의 최초 준비만 원 source/TTL 내 조건부 권한입니다. 실제 체결은 `exposure_order_bindings_v1 → execution_order_facts/projections → campaign_order_bindings_v1 → execution_events + layer_fill_attributions_v1`의 exact client/intent/rung/root 및 visible positive attribution으로 consumed를 판정합니다. 후속 current source를 옛 late fill이 되돌리지 않습니다.

현재 실행: 기존 gate/store **118 passed / 18.28s**; 새 seeded 실제2부모 selected/withheld/zero/fulfilled/expired **5 passed / 1.57s**; 실제 prepare→claim→fill 또는 zero-terminal/UNKNOWN, original expiry/reopen **4 passed / 4.12s**. 초기 회귀는 reader helper가 이미 시작한 transaction에 BEGIN을 중복한 구현 오류(수정 후118pass); 새 fixture Q 평균진입가·실제 reservation 반영 누락도 보완 후4pass. 최종 전체 scoped regression/CAS/seal/U1 검증은 계속 중입니다.

**명시적 남은 경계:** new physical leg는 typed relation 및 pure conserving projection을 지원하지만 store live admission은 기존 선언/lifecycle의 actual 경로 증거가 미연결이면 거부합니다. 신규 평행 주문 경로를 만들지 않습니다. 경제적 최종06/lot 거절이 publication 이후 발생할 수 있으므로 conditional을 filled로 보고하지 않습니다. lead/B consumer 배선 완료를 이 코드의 unit 통과만으로 주장하지 않습니다.

## 2026-09-13 re-add의 명시적 source 해제 — READ-ONLY 제안 / 미구현

**이 절은 새 설계 제안이며 아래 215-pass 구현 인수의 완료 범위에 포함되지 않습니다.** K는 소스/테스트를 수정하지 않았습니다. lead는 risk/gate/exposure, W는 app/manage/intent/A5, B는 ledger/effect/executeModels/R2/U1 소유입니다. signature 합의 전 구현하지 않습니다. 계획 근거는 `PHASE.md` 현재 GOAL → `01_flow_V3/PLAN.md:97/98/109`, `06_risk/plan.md:201` 이후 DX05 보존·B/L·re-add 계약, `08_manage/plan.md:430` 이후 상태·취소·U1(`:469`)입니다. 관찰 02:04–02:14 KST; B/W 작성 중 파일은 아래 별도 시각을 적용합니다.

### 권고 결정

원 `ParentExposureDemand`를 삭제하거나 D를 Q+I로 덮지 않습니다. **새 정상 증거/논리 rung을 가진 exact predecessor 해제 요청을 기존 공동 solve에 함께 싣고, 실제 선택되고 양의 배분을 받은 증가에만 같은 target publication 안에서 조건부 해제를 결속**합니다. 최종 06/prepare/claim에서 거부된 시도는 원 source를 영구 해제하지 않습니다. 첫 실제 positive fill이 원 증가를 소비했다는 기존 사실로 해제 이력을 확정합니다. 이 구분이 필요한 이유는 현재 gate publication 뒤에도 최종 06 거부가 실제 경로에 있기 때문입니다.

`selected != filled`이므로 단일 `released=True`만으로는 요구를 충족할 수 없습니다. 제안하는 조건부 상태는 UI/env mode가 아니라, 원 source·선택·실제 order/fill의 영속 관계입니다. 별도 optimizer·예약/현금 원장·새 거래 경로는 만들지 않습니다.

### 현행 생산→소비 근거

경로는 `00_auto_trade/src/auto_trade/` 상대입니다.

| 현재 경계 | 실제 코드와 의미 | 필요한 최소 확장 |
|---|---|---|
| 원 source 타입 | `risk/models.py:977` full typed demand; `:1035` status_at. D≤source Q+I, None/0, WINDOW/EPISODE, immutable 원결정/evidence/expiry | reduction 타입을 ADD 목표로 위장하지 않음. 해제는 별도 typed successor 관계 |
| 물리 위험과 solve | `app/opportunity_gate.py:1248` position/reservation/READY fixed_r; `:1389` 기존 `_allocate`가 실제 edge·cost·covariance 사용 | fixed_r·capital·μ·Σ·heat·B/L 변경 없이 같은 solve 한 번 |
| 선택 시점 | gate `:896` solve → `:901` arbiter → `:903` selected_keys → `:904` publication. 관리 selection key는 manage_intent_id | 선택 전 release 검증은 staging만. 양의 projected R와 selected key 교집합만 활성화 |
| 현재 re-add 차단 | gate `:1011` source가 있으면 management increase 거부; `:1061` entry도 해당 physical key의 source를 거부. 현재 guard는 selected/0-R 확인보다 앞임 | 미선택/0-R 부모는 기존 source row로 HOLD하고 다른 선택 부모를 막지 않음. selected positive이면서 release proof가 있는 경우만 projection 확장 |
| 부모 projection | `risk/joint_allocation.py:1806/1850` reduction source와 free column 동시 금지; `:1979` D 분기; `:1991` 기존 증가 변환 | old D를 보존한 상태에서 검증된 release가 결속된 열만 기존 양의 increment 허용. 무권한/0-R는 D 유지 |
| source 저장·CAS | `infra/exposure_targets.py:329` exact predecessor/new evidence/root 검사; `:469` 기존 source 복원; `:476/516/520` publication CAS·누락 거부; `:533/541` 실제 write clock·별도 seal | retained source와 release relationship을 같은 payload/tx/digest로 저장. payload를 지워 guard를 피하지 않음 |
| 원 intent의 의미 | `manage/intent.py:193` 물리 leg와 planned_add_leg 구분; `:320` canonical_add_intent_payload는 created/expires/decision_id를 **제외** | economic payload_digest만으로 origin TTL을 증명할 수 없음. full intent·원 source/decision·원 expiry를 함께 저장 |
| 최종 거부와 재개 | `app/manage_execution.py:6783` `_execute_add`; `:6845` 최종 06 거부 시 effect 없이 False; `:6854` exact quantity cap 검사; `:6895` prepare 이후 별도 실패·claim/재개 | 선택 publication만으로 영구 source 해제 금지. effect 이전 거부도 U1 origin outcome에 원자적·영속적으로 연결 필요 |
| 소비 권한 | `infra/exposure_targets.py:582/663` target/intent/parent/canonical root prepare binding; `:758` 이후 own-fill continuation. 06 `risk/management.py:287` consumed planned rung 거부 | 원 release와 원 source/full TTL을 같은 binding에 결속. B의 공통 CampaignDispatchRef/R2/U1 경로에 합류 |

현재 구현이 없는 범위는 **reduction→increase successor**입니다. 검사 범위 `risk/models.py`, `risk/joint_allocation.py`, `app/opportunity_gate.py`, `infra/exposure_targets.py`의 production/read/claim와 관련 세 fixture를 대조했습니다. 기존 reduction→reduction supersession, 원 source 보존, 실제 B/L·retry 원장은 존재합니다.

### 제안하는 타입·공개 서명 — 아직 callable 아님

기존 4필수 positional `ManagementAllocationRequest`와 `ParentExposureDemand`의 의미를 유지합니다. 동일 관리 batch에 optional `release_requests=()`를 추가하는 편이 reduction `target_requests`와 충돌을 명확히 검증하기 쉽습니다.

```python
# 신규 risk/models.py 관계 타입; 선언용 proposal.
@dataclass(frozen=True, kw_only=True)
class ParentExposureRelease:
    request_id: str
    parent_position_id: str             # 해제할 predecessor source의 물리 owner
    supersedes_request_id: str          # 현재 source head의 exact ID
    increase_intent_id: str
    increase_intent_payload_digest: str
    increase_parent_key: tuple[str, str]  # ('position', id) 또는 ('planned_leg', id)
    planned_leg_id: str                 # 실제 선언된 새 논리 rung/leg
    source_kind: Literal['manage_decision', 'scenario_candidate']
    source_ref_id: str                  # 기존 decision_id 또는 scenario_id
    source_digest: str
    source_evidence_digest: str
    available_at: datetime
    validity_kind: ExposureDemandValidity
    expires_at: datetime | None = None
    episode_id: str | None = None

# app wrapper: 타입별 원 producer를 검증한다. candidate/intent는 기존 타입이다.
@dataclass(frozen=True, kw_only=True)
class ExposureReleaseRequest:
    release: ParentExposureRelease
    increase_intent: ManageIntent | EntryIntent
    source: ManageDecision | ScenarioCandidate

allocate_management_intents(requests, portfolio, *, now,
                            target_requests=(), release_requests=())
# ENTRY/new physical leg는 기존 admit 경로에도 같은 optional release_requests를 전달.
# 별도 allocator를 만들지 않으며 기존 ENTRY allocation share를 그대로 사용.

capture_book(portfolio, *, as_of, campaign_requests=(), demand_sources=(),
             release_sources=())       # 검증·staging; 기존 source는 아직 바꾸지 않음
publish(targets, *, basis, allocation_version, distribution_digest,
        intent_bindings, allocation_evidence=None, selected_releases=())

read_exposure_source_states(connection, *, decision_at) -> Mapping[str, ExposureSourceState]
# ExposureSourceState: head_request_id, retained_source: ExposureDemandSource,
# release (optional typed immutable record), disposition, effective_demand,
# bound_origin_ref, reason. connection.in_transaction 필수; read-only.
```

wrapper는 management일 때 원 선출 ADD decision·ManageIntent 전체 일치, ENTRY일 때 실제 봉인된 ScenarioCandidate/EntryIntent·선언 leg·lifecycle proof를 검사합니다. `ScenarioCandidate`는 `scenario/models.py:519`, `EntryIntent`는 `entry/models.py:84`의 기존 타입입니다. source_ref는 ADD의 기존 decision_id 또는 ENTRY의 실제 scenario_id+canonical candidate digest를 구분하며, ScenarioCandidate에 가상 decision_id를 만들지 않습니다. EntryIntent의 실제 decision_id/trigger evidence도 full intent에 보존합니다. callable 이름 `selected_releases`는 app이 쓰는 자유 flag가 아니라, **gate가 기존 result+선택 결과에서 산출하고 store가 source/weights/binding을 재대조하는 자료**입니다. 별도 승인 권한이 아닙니다.

`ParentExposureRelease` 자체에는 새 D·μ·현금·B를 넣지 않습니다. campaign/root는 caller가 고른 ID를 신뢰하지 않고 capture/prepare의 기존 `resolve_campaign_identity`로 결속합니다. 새 source validity는 실제 witness의 window/episode를 그대로 보존하며, order 승인 TTL과 혼합하지 않습니다. full intent의 created/expires, edge/feasibility의 원 validity도 별도로 영속 보존합니다. digest만 바뀐 새 ID/receipt/자기 Q 변화는 새 증거가 아니며 실제 원 normal frame/선언의 내용과 지식 시각을 재검증해야 합니다.

### Payload와 source head

기존 `desired_sources[parent].source`의 full demand+decision은 보존합니다. 해당 record에 `head_request_id` 및 `releases`를 추가하는 최소 확장을 권고합니다. 과거 publication도 그대로 남습니다. `superseded_request_ids`에 release ID도 포함하고, 이후 정상 reduction은 **현재 head**를 predecessor로 삼습니다. source getter에서 반환된 옛 demand.request_id를 무조건 current head로 사용하는 현재 app 구문도 함께 바꿔야 합니다.

```text
desired_sources[parent] = {
  source: {demand: ORIGINAL_FULL_DEMAND, decision: ORIGINAL_FULL_DECISION},
  campaign_id, thesis_root_id, origin_revision, superseded_request_ids,
  head_request_id: RELEASE_OR_REDUCTION_ID,
  releases: [{
    request: FULL_TYPED_RELEASE,
    original_increase_intent: FULL_INTENT_WITH_ORIGINAL_CLOCKS,
    original_source: FULL_DECISION_OR_DURABLE_CANDIDATE_REF_AND_WITNESS,
    predecessor_source_digest, original_validity,
    selected_allocation_key, selected_r, allocation_version, distribution_digest,
    increase_parent_key, origin_publication_revision,
    ...canonical source/intent/geometry digests...
  }]
}
```

실행 상태/수량을 이 payload의 mutable counter로 복제하지 않습니다. `disposition`은 같은 runtime DB snapshot의 기존 journal/origin·order binding·projection·실제 fill/denial 사건에서 도출하고, 필요하면 그 사건 refs를 다음 publication에 기록합니다. `read_exposure_demand_sources`는 원 reduction 감사용 읽기로 남길 수 있지만 gate/controller/B validator는 새 `read_exposure_source_states`를 소비해야 합니다. **기존 getter에서 released parent를 조용히 누락시키는 방식은 금지**합니다. 그 경우 no-source와 unavailable를 구분할 수 없습니다.

### 선택·영속·거부 순서

1. 기존 capture의 실제 Q/I/R·root·source head·portfolio/reservation version에서 release proof를 staging합니다. 같은 predecessor의 중복 release, unrelated parent/root/side, 소비한 rung, 동시 새 reduction과 release는 거부합니다. 새 event는 기존 normal/source capture로 증명하고 arbitrary hash/새 clock만으로 통과시키지 않습니다.
2. 기존 `_allocate` 한 번과 arbiter 한 번을 실행합니다. `selected_keys`에 있고 해당 owner의 projected R>0인 경우만 release를 publication에 넣습니다. 기존 06/A5 lot/cost에 따라 실제 실행 가능한 양이 0이면 release를 활성화하지 않습니다. 여기서 사용할 것은 같은 결과의 06 min-combine/정규화 판정이며 재-optimization/다른 부모로 재배분이 아닙니다. A5/B 배선에서 최종 경제적 거부가 남으면 아래 조건부 outcome으로 처리합니다.
3. 같은 tx에서 source head·전체 원 source·book·owner·root·revision CAS와 actual write clock HWM을 검증하고 target+release를 commit, 이후 실제 clock으로 seal합니다. idempotent 재수신은 같은 payload/원 TTL/최초 visibility를 유지합니다. seal crash는 기존 recover_latest 후 새 capture/solve로 복구하며, 이미 committed release를 새 증거로 재발급하지 않습니다.
4. publication 시점에는 **해당 selected binding 전용 조건부 override**입니다. 다른 ADD나 빈 HOLD에 새 증가 cap을 주지 않습니다. 최종 06 거부·prepare 거부·zero-fill terminal/expiry는 원 source의 현재 status를 다시 적용합니다(원 WINDOW가 만료됐으면 T=None; old episode가 active면 원 D). head/실패 release 이력은 지우지 않습니다.
5. effect 없는 journal crash/zero-fill 유효 원본은 U1에 따라 full original intent와 최초 cap/TTL로 같은 batch에 다시 참여합니다. 모르는 상태를 거부/완료로 추정해 source를 되돌리거나 pending을 해제하지 않습니다. 해제 grant의 가시성/결과를 입증하지 못하면 ordinary T=None; 기존 긴급 보호는 유지합니다.
6. 첫 실제 positive fill이 발생하면 해당 release가 소비됐다는 **사실**을 기존 fill/leg 이벤트에 결속합니다. 이후 HOLD는 현재 book으로 새 목표를 만들되 옛 D를 자동 부활시키지 않으며, 같은 rung의 top-up도 하지 않습니다. accepted maker의 late fill은 TTL 후에도 사실로 기록·보호합니다. 더 최신 정상 source가 이미 있으면 늦은 옛 fill이 current head를 되돌리지 않습니다.

현재 `_execute_add`의 final risk-denied 기록만으로 main DB의 release outcome이 원자적으로 보장되는 것은 확인하지 못했습니다. effect 생성 전 거부를 **B의 기존 U1 origin outcome/같은 DB journal에 명시 기록**하는 seam이 필수입니다. 이 기록에 실패하면 `unavailable`로 복구 가능하게 남기며, 거부를 성공한 source 해제로 처리하지 않습니다. 새 별도 risk-decision DB를 권한 SSOT로 추가하지 않습니다.

### 상태별 효과와 수학

| 상태/사건 | source/target 계약 | 실행·현금 계약 |
|---|---|---|
| release 없음·미선택·R=0 allocation·최종 거부 | 원 source와 expiry 보존. 원 D active면 기존 축소 target, expired/unknown이면 None. 실패 요청이 다른 부모의 정상 batch를 막지 않음 | binding 0/없음은 source 삭제 허가가 아님. 다른 부모에 남은 R을 다시 나눠주지 않음 |
| fulfilled ordinary D>0, 새 유효 증거+새 unconsumed rung | 자동 삭제가 아니라 selected positive release 필요. Q=D 자체는 permission이 아님 | 같은 root B/L, 실제 Q/I와 현금 사용. 실제 추가 fill 전 signal/runner anchor를 갱신하지 않음 |
| active ordinary D>0, Q>D | 현 normal lattice가 새 ADD 의도를 실제 선출하고 원 reduction을 명시 대체하는 경우만 conditional release. 기존 P0/P1/보호 판단 우선 | 더 강한 무효화/terminal source를 ADD priority로 덮지 않음 |
| active terminal D0/EXIT_PENDING | 정상 ADD만으로 해제 불가. 실제 exit episode 종료·parent flat·미해결 I/R/unknown 없음이 증명된 뒤 새 선언 leg를 별도 현재 owner로 결속 | old physical parent 부활 금지. 새 root를 임의 생성해 B/L reset하지 않음 |
| source WINDOW 만료 | 기록된 D/TTL 그대로. 신선한 실제 successor가 있으면 explicit release 가능; 만료 자체는 release 아님 | 새 source와 original intent/edge/feasibility validity를 각자 검사. missing expiry를 무제한으로 해석하지 않음 |
| conflicting pending R | exact ordinary predecessor와 연결된 R만 기존 controller의 cancel-first 대상으로 처리. 선택된 조건부 target은 발행 가능하되 ADD dispatch는 금지 | 실제 R/예약/현금은 취소 확정까지 유지. P0/P1·foreign reduce를 취소할 권한은 생기지 않음 |
| pending I/cancel_pending/UNKNOWN | I는 실제 잔량, accepted maker·UNKNOWN을 0으로 만들지 않음. 신뢰 가능한 동일 origin 재개와 새 rung을 구분 | conflict가 있으면 기존 취소/대기. UNKNOWN은 새 증가 불허; 이미 발생한 fill은 원장대로 보호 |
| 새 physical leg | `parent_position_id`는 predecessor owner, `increase_parent_key`는 실제 new planned leg. same canonical campaign/root 및 기존 lifecycle proof 필수 | increment는 새 owner에만. 다른 부모의 목표/남은 cap을 소비하지 않음. flat proof 없으면 현재 설계상 unavailable |

기존 positive R 변환을 그대로 사용합니다. `δq_k = allocated_r_k * risk_unit_cash / measured_risk_per_quantity_cash`. 같은 physical parent의 selected release는 `T=(Q+I+δq_k)*P`; 미선택은 `min(D,Q+I)*P` 또는 None입니다. 새 physical leg로의 명시 해제라면 old parent의 남아 있는 실제 Q/I는 한 번만 base로 보존하고, `δq_k`는 새 planned-leg target에만 더합니다. 이 경우 동일 source-parent와 increase-parent를 혼동하지 않는 release edge를 pure projection 전체 owner map에서 검증해야 합니다.

`ExposureAllocationInput.desired_exposure`를 None으로 지워 증가시키지 않고, optional `desired_release: ParentExposureRelease | None`을 추가하여 원 source와 해제 근거를 모두 digest에 넣는 확장을 권고합니다. 기존 free column과 원 source가 함께 있는 예외는 이 exact release에만 허용합니다. same-source 0-R 열은 D로 투영하고, unrelated 양의 열은 거부합니다. parent→campaign→symbol 보존, units/asof/version 검사는 기존 함수를 그대로 통과해야 합니다.

R은 solve 전에 Q나 active stop risk에서 차감하지 않습니다. cancel 요청/계획된 partial은 여유 현금이 아니며, 기존 B 고정·L high-water·actual entry-cost→stop·pending·costtail 검사가 유지됩니다. release 또는 신규 수익으로 B를 증액하지 않습니다. `reconcile_exposure_target:2080` 이후 기존 cancel/실제 잔여식을 사용하고 숫자 deadband/turnover gate를 새로 만들지 않습니다. `tp1_residual_floor`와 signal ADD anchor는 실제 fill owner가 갱신하므로 release publication 시 reset하지 않습니다.

### 재현한 현행 경계 / 실행 명령

기존 임시 `pair_fixture` + 실제 gate/solve/store만 사용했습니다. **active/fulfilled(Q=D)/expired 세 경우 모두** re-add가 `management increase requires explicit desired-source supersession`으로 거부되고, 후속 HOLD가 원 source를 보존했습니다. fulfilled fixture는 Q=D를 typed 입력으로 구성한 것이며 실제 fill 재생을 주장하지 않습니다. 초기 시도는 첫 case 뒤 Windows 임시 디렉터리 정리의 open SQLite handle로 exit 1이었으며 제품 finding으로 계산하지 않았습니다. 아래는 effect.close를 명시하고 repo `.tmp`에 fixture를 남긴 재실행 원문: exit 0 / 2.32초.

```powershell
@'
import sys, tempfile, logging
from pathlib import Path
from dataclasses import replace
from datetime import timedelta
sys.path.insert(0, '00_auto_trade/src')
logging.disable(logging.CRITICAL)
from tests.auto_trade.app.test_management_allocation_batch import pair_fixture, target_request
from tests.auto_trade.execute.test_models_approval import NOW
from auto_trade.risk.models import ExposureDemandValidity
from auto_trade.execute.approval import ApprovalConflict
for case in ('active', 'fulfilled_Q_equals_D', 'expired'):
    directory = Path(tempfile.mkdtemp(prefix='readd-design-', dir='.tmp'))
    path, effect, portfolio, store, gate, requests = pair_fixture(directory)
    try:
        normal = target_request(requests[0], **({'desired':requests[0].position.open_quantity} if case == 'fulfilled_Q_equals_D' else {}))
        if case == 'expired':
            normal = replace(normal, demand=replace(normal.demand, validity_kind=ExposureDemandValidity.WINDOW,
                episode_id=None, expires_at=NOW+timedelta(seconds=1)))
        original = gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
        now = NOW+timedelta(seconds=1) if case == 'expired' else NOW
        store.clock = lambda: now
        try:
            gate.allocate_management_intents(requests, portfolio, now=now)
        except ApprovalConflict as exc:
            assert 'requires explicit desired-source supersession' in str(exc)
            print(case, 'ADD_REFUSED', str(exc), 'origin_revision', original.targets.parents[0].decision_revision)
        else:
            raise AssertionError('retained source unexpectedly released')
        assert store.latest(decision_at=now) == original.targets
        held = gate.allocate_management_intents((), portfolio, now=now)
        assert held.demand_sources[normal.position.position_id].demand == normal.demand
        target = next(p for p in held.targets.parents if p.parent_position_id == normal.position.position_id)
        print(case, 'HOLD_TARGET_Q', None if target.target_notional_usdt is None else target.target_notional_usdt/target.valuation_price,
            'source_status', normal.demand.status_at(now), 'source_unchanged', True)
    finally:
        effect.close()
'@ | .venv/Scripts/python.exe -B -
```

```text
active: ADD_REFUSED; HOLD_TARGET_Q=0.16 source_status=active source_unchanged=True
fulfilled_Q_equals_D: ADD_REFUSED; HOLD_TARGET_Q=0.4 source_status=active source_unchanged=True
expired: ADD_REFUSED; HOLD_TARGET_Q=None source_status=expired source_unchanged=True
```

추가 작은 probe는 실제 arbiter 결과에서 source 부모의 selected key만 withholding하는 메모리 monkeypatch를 사용했습니다(경제 ranking 변경/새 solver 아님). 다른 부모 `mngi-second`가 선택됐는데 전체 publication이 같은 guard로 중단됐고 원 target/source는 변경되지 않았습니다. `gate._publish_exposure_targets`가 선택 여부 검사 전에 source guard를 실행하는 경계를 확인한 것입니다. 이 결과는 정상 arbiter가 반드시 그 선택을 한다는 주장과 구분합니다. 해당 probe exit 0 / 2.31초.

기존 source 삭제 방지·exact predecessor/CAS 테스트도 실행했습니다:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q -p no:cacheprovider tests/auto_trade/infra/test_exposure_targets.py::test_desired_supersession_needs_new_evidence_exact_predecessor_and_cas tests/auto_trade/infra/test_exposure_targets.py::test_publish_cannot_drop_carried_demand_or_reset_goal_to_inventory
# 2 passed in 1.06s
```

### 구현 소유 파일·필수 새 검증

| 소유자 / likely files | 최소 변경과 인수 seam |
|---|---|
| lead: `risk/models.py`, `risk/joint_allocation.py` | typed release와 source-head/disposition 계약; 양의 동일 solve 결과에만 원 D 예외를 허용하는 projection. fixed incumbent/μ/solver 변경 없음 |
| lead: `app/opportunity_gate.py`, `infra/exposure_targets.py` | release staging→selected positive projection→같은 publication/CAS/seal; retained source+head+full origin 읽기. 미선택 source 부모는 기존 D row로 남김 |
| W: `app/manage_execution.py`, 필요 `manage/models.py/lifecycle.py/intent.py` | 원 정상 decision/candidate source·실제 unconsumed rung/witness 전달, 원 source states 읽기, cancel-first·기존 A5 cap, 최종 거부·exact U1 resume outcome 연결 |
| B: `infra/trade_campaign_ledger.py`, `infra/effect_store.py`, `execute/models.py` | 현재 R2/U1의 CampaignDispatchRef에 release-origin linkage 추가. 실제 prepare/claim/paper-fill tx 검증, pre-effect deny/zero-fill/positive-fill 상태를 같은 runtime 원장에 결속. 새 병렬 dispatcher 금지 |
| lead: `app/bootstrap.py` | 현재 단일 gate/callback에 optional release requests·state reader 연결. 소스 writer를 두 개 만들지 않음 |

필수 반례는 **구현 후** 다음 기존 파일에 추가하고 아래 bounded 명령으로 검증합니다. 지금 통과했다고 주장하지 않습니다.

- 1 solve/1 snapshot/1 publication; positive selected만 release, 미선택·allocation0·unknown conversion·lot0·최종 risk denied는 원 source/expiry 보존. 다른 선택 부모는 독립 진행.
- exact predecessor 경쟁 두 publisher 중 하나만 성공; candidate/full-intent TTL 변조·같은 receipt/evidence·consumed rung·부모/side/root 교차는 거부. source commit→seal failure/reopen과 original expiry exact.
- Q100/D40/R60에서 selected 신규 증가 의도: ordinary R60 취소만, ADD0; 취소 미확정/unknown/late reduce fill에도 Q/R/위험 credit 조작0. P0/P1/foreign R은 취소권한 없음.
- selected publication→최종 06 deny/prepare deny/claim deny, journal→effect crash, zero-fill retry/expiry, accepted maker partial/late fill. deny는 old source status로, positive fill은 원 rung 소비로 한 번만 수렴. 최신 source를 늦은 fill로 rollback하지 않음.
- fulfilled ordinary와 active terminal D0 구별; 새 planned leg의 실제 선언/flat lifecycle 증명; same root B/L 불변·actual fill 전 runner/signal anchor reset0·다부모 conservation.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q -p no:cacheprovider tests/auto_trade/risk/test_exposure_target.py tests/auto_trade/infra/test_exposure_targets.py tests/auto_trade/app/test_management_allocation_batch.py tests/auto_trade/app/test_opportunity_gate_exposure.py
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py tests/auto_trade/manage/test_campaign_controller.py -k 'source or release or readd or origin or pending or urgent'
```

### Lead가 확정할 계약 / 관찰 시점

**권고 signature 묶음:** `ParentExposureRelease` + `ExposureReleaseRequest` + plural `release_requests=()` + `read_exposure_source_states` + B/U1의 same-DB origin outcome. 권고 semantics는 **선택 publication의 조건부 override / 실제 positive fill의 소비 확정 / denied·zero-fill expiry의 원 source status 재적용**입니다. pending R은 원 ordinary provenance가 확인될 때만 cancel-first, active terminal D0은 기존 episode 완료 전 해제 불가입니다. 이 묶음과 source-head payload를 lead/B/W가 공유하기 전에는 source guard를 제거하거나 구현하지 않습니다.

02:14:37 KST SHA256: risk/models `55B62A74BE0690A39E1FB6F434D6BDA9C0897CDCEF75DDC4EDF86699295A702A`; risk/joint_allocation `C6AF0F0C35043D087D24377FDA88EB255CA0AB8E7EC8F4CBE6CE36B9674EFF08`; gate `11DC4B581E86CCA86A01D3A3CC04FCFD88F7FFF81A4174FFF790C8BF636D284E`; exposure store `1F0E921D0760EB0A9C2094B5958D6F3508216D723A1B6F5D174A081911C3453E`. 동시 수정 중 app/manage_execution `7BD3210B9363770F35D47CB929237BFD13955C6C182D5EC462AEA7AA65BA16E8`; ledger `456D9443377325285032699EAD1B2B75B81B232908058966B25F30868AC216E1`; execute/models `AE06A0561D7B909AC8C780634C144CB90BDE1367EB945829DD29B233C638CD96`. B의 `CampaignDispatchRef` 및 validator 작성이 실제 존재함은 확인했으나 그 통합을 테스트했다고 주장하지 않습니다. 운영 DB/다른 프로젝트/S12 읽기·변경, replay/LLM/추가 agent 실행 0입니다.

## 2026-09-13 일반 절대목표 risk → store → gate 구현 인수

**현재 결과: 배정된 source/축소/HOLD 포트와 B의 두 S1 보완을 구현하고 제한 검증 215 passed (24.71s).** 아래 API는 실제 callable이며 실제 gate 테스트가 같은 solver→source/target publication→durable read를 실행했다. lead의 app/manage/controller/journal 후속 변경까지 합친 runtime 완료 증거는 아니다. 이번 agent는 지정된 risk models/projection, exposure_targets, opportunity_gate 및 해당 세 test 파일만 수정했다. lead의 reconcile 4 ULP 보정과 `_book`의 denied/terminal 제외 조건은 보존했다. 기존 source 회귀 파일은 읽거나 실행만 했다.

### 실제 public API와 lead 연결

| 위치 | 실제 서명/형상 |
|---|---|
| `risk/models.py:971/977` | frozen kw-only `ParentExposureDemand`; `ExposureDemandValidity.WINDOW / EPISODE`; `demand.status_at(decision_at)` → `active / future / expired / unknown` |
| demand 필드 | `request_id`, `parent_position_id`, `symbol`, typed `side`, `source_position_version`, `source_quantity`, **`source_pending_increase_quantity`**, `desired_quantity: float\|None`, `source_decision_id`, **`source_decision_digest`**, `source_evidence_digest`, `source_policy_version`, `available_at`, `validity_kind`, `expires_at=None`, `episode_id=None`, `supersedes_request_id=None` |
| `risk/joint_allocation.py:1806/1887` | `ExposureAllocationInput(..., desired_exposure: ParentExposureDemand\|None=None)`를 기존 `build_exposure_targets`가 실제 소비. source 없는 부모만 Q+I+기존 free increment; 유효 D는 `min(D,current Q+I)*P`; 만료/미산출은 T=None, recorded request D는 유지 |
| `infra/exposure_targets.py:42/49` | `exposure_decision_digest(decision) -> str`는 기존 campaign `_management_json` canonical serializer의 SHA256. `ExposureDemandSource(demand, decision: ManageDecision)`는 원본 ID/parent/version/policy/digest·P2/P3 정상 선출·기하를 검증 |
| `app/opportunity_gate.py:235/767` | `ManagementTargetRequest(position: OpenPositionContext, demand, decision)`; `allocate_management_intents(requests, portfolio, *, now, target_requests=()) -> ManagementExposureBatch` |
| batch 반환 | 기존 `bindings`, `targets`, `decision_at`, `deferred` 유지 + immutable **`demand_sources: Mapping[parent_position_id, ExposureDemandSource]`**. 신규 default는 dataclass factory 사용, 실제 import 통과. reduction에는 ADD binding을 만들지 않음 |
| writer snapshot | `store.capture_book(portfolio, *, as_of, campaign_requests=(), demand_sources=()) -> ExposureBookSnapshot`; `basis.demand_source_for(parent_id) -> ExposureDemandSource\|None`; 기존 book/owners/campaign identities JSON에 `desired_sources_json`, `previous_desired_sources_json` 추가 |
| reader source | `read_exposure_demand_sources(connection, *, decision_at)` → immutable 부모별 `ExposureDemandSource` mapping. 만료/fulfilled/closed source도 보존해 반환. 최신 source가 미래/미봉인이면 예외이며 과거 source fallback 없음. writer 생성/GET migration 없음 |
| reader actual Q/I | **`read_exposure_owners(connection, *, decision_at)`** → immutable owner mapping들의 tuple. caller의 열린 read transaction 필수. 각 owner의 `campaign_id`, `symbol`, `side`(문자열), `parent_position_id`, `planned_leg_id`, `position_version`, `filled_quantity`, `pending_increase_quantity`는 동일 실제 book에서 읽음. quantity는 base asset 단위. ownership/실행수량을 입증하지 못하면 예외. 계획 예약 cash를 I로 역산하지 않음 |
| publication/recovery | `publish` 기존 서명 유지. target+source 한 tx commit 후 actual clock 별도 seal. `store.recover_latest()`는 이미 commit된 최신 원본만 seal하여 target 또는 None 반환; sealed retry는 clock/DB no-op. **복구 뒤 fresh book capture/solve 필요**. 생성자가 지속 connection을 보유하지 않아 store.close 불필요 |

app은 동일 읽기 트랜잭션에서 아래 두 read를 사용해 Q/I와 prior source를 구성할 수 있다. 최종 gate capture는 이 선행 read와 별개로 실제 현재 book 및 새 source의 Q/I/version을 다시 대조한다. 이미 기록된 동일 source 재전달은 원래 source basis/expiry를 유지하고, current context만 현재 portfolio와 일치해야 한다.

```python
with read_only_exposure_connection(main_db) as conn:
    owners = read_exposure_owners(conn, decision_at=now)
    priors = read_exposure_demand_sources(conn, decision_at=now)
# existing capped directive의 absolute residual을 demand.desired_quantity로 사용
request = ManagementTargetRequest(position, demand, plan.decision)
batch = gate.allocate_management_intents(add_requests, portfolio,
                                        now=now, target_requests=(request,))
```

저장 형상은 `exposure_targets_v1.payload_json`의 다음 항이다. journal/decoder는 이 원본 source를 소비해야 한다. 만료 여부는 현재 decision_at로 판단하며 carried source의 availability/expiry를 target의 새 asof로 바꾸지 않는다.

```text
desired_sources[parent_position_id] = {
  source: {demand: {...}, decision: {...원래 ManageDecision...}},
  campaign_id, thesis_root_id, origin_revision,
  superseded_request_ids: [이전 request IDs...]
}
```

### 구현된 경계와 실제 반증

| 계약/발견 | 실제 검증 근거 |
|---|---|
| 원래 D·Q/I·지식시각·source 계보 보존 | `test_exposure_target.py:72/88/99/115/122/127`; NaN/bool/미측정 I/미래 source/다른 parent·side 거부. 다른 부모의 기존 R 값 및 승인 cash를 재계산하지 않음 |
| HOLD·부분체결·재시작·fulfilled·expiry exact | `test_exposure_targets.py:116`; 현재 Q/version이 바뀌어도 D 유지, 만료 시 T=None/requested D 유지. `test_management_allocation_batch.py:79/98`에서 실제 gate+store reopen까지 실행 |
| target commit 뒤 journal 전 crash에서 source 소실 방지 | `test_exposure_targets.py:149`; source commit 뒤 clock failure → 조회/새 capture 거부 → reopen/recover 실제 시점에 seal → fresh projection에서 원본 D 복원. 원래 cutoff에서는 계속 조회 불가 |
| explicit predecessor·새 실제 evidence·ID 충돌/CAS | `test_exposure_targets.py:175/191/211`; 새 timestamp/ID만으로 supersession 불가, stale predecessor/revision 거부, source 누락한 payload·Q+I로 되돌린 projection 거부 |
| 실제 정상축소와 다른 부모 ADD의 공동 solve | `test_management_allocation_batch.py:61`: solver/capture/publish 각각 **1회**, actual incumbent fixed_r가 원래와 동일, source를 입력/저장/반환에서 대조. 일부 미선택 후보가 전체 batch cap을 가져가지 않음 |
| B S1: 첫 ADD fill 후 다음 부모 prepare | `test_exposure_targets.py::test_actual_two_parent_add_prepare_after_first_fill_reuses_same_batch_proof`: 두 시작 부모/root/원가/보호주문을 실제 paper ENTRY prepare/fill로 만들고, 실제 공동 solve→06 승인→첫 ADD prepare/claim/fill→두 번째 ADD prepare 성공, target revision 1개. authority/설명되지 않는 수량/campaign/미봉인 새 target 변경은 거부 |
| B S1 보완 방식 | `validate_target_claim`의 기존 book 비교가 달라졌을 때 **기존 `_assert_working_book` / `_working_order` causal fill proof 재사용**. 실제 own fill receipt·quantity/cost/version·intent/target/campaign를 대조. 임의 같은 batch 예외나 원래 full q 이중계상 없음 |
| B S1: settled taker partial의 R | `_book`은 기존 `_PENDING_EXIT_SCHEMA`의 in_flight 분류 재사용. READY/CLAIMED settled partial은 R 제외; accepted working maker/UNKNOWN은 보존. `test_settled_taker_partial_has_r_zero_but_unknown_keeps_residual`: 실제 REDUCE 부분체결 뒤 R0→정상 추가 residual 계산. UNKNOWN은 native producer가 없는 선언된 legacy recovery 상태만 임시 SQL로 주입하여 분류 검증 |
| accepted maker I/정확한 read API | `test_read_exposure_owners_keeps_accepted_maker_partial_i_readonly`: 실제 accept/partial 후 Q=fill, I=executable residual, read-only/immutable 검증. full-close R의 기존 dynamic Q 테스트 유지 |
| 원래 P0/P1·정상 판단의 의미 | `test_source_cannot_relabel_urgent_or_hold_decision_as_normal_goal`, `test_elected_terminal_episode_publishes_explicit_zero_and_carries`: P0/P1/P4/P5를 새 정상 source로 포장하지 못함. 정상 FULL_EXIT/EXIT_ONLY D0 episode는 HOLD에도 보존 |

**기존 floor 부재 오판은 철회·본문 교정 완료.** `manage/ports.py:152`의 scalar, `manage_execution.py:4051` 공급, `manage/service.py:2942` 소비가 이미 존재한다. 새 helper/새 sizing 수학을 만들지 않았다. lead가 제시한 runner-floor·signal-ratchet·terminal-exit episode를 app에서 명시 생산하는 연결은 lead 소유다. source_evidence의 실제 사건 선택/06 이후 최종 주문 승인·journal/controller 소비도 lead 통합 검증이 필요하다.

**실제 미완료 경계:** 현재 `ExposureDemandSource`는 선출된 정상 reduction만 받는다. 명시 predecessor를 가진 새 reduction source의 대체는 지원하지만, 기존 축소 목표를 정상 ADD/새 leg로 **해제하는 입력은 아직 구현하지 않았다**. source가 존재하는 부모의 ADD/ENTRY는 gate가 거부한다(fulfilled/expired source도 자동 해제하지 않음). 이 release는 실제 선택된 ADD의 source/leg·predecessor와 동일 publication에 결속해야 하며 미선택 ADD 요청으로 목표를 지우면 안 된다. 별도 임의 μ/목표 상승이나 metadata 삭제로 우회하지 않았다. 따라서 DX05/06 전체 완료로 보고하지 않는다.

### 실행 검증과 인수 상태

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/risk/test_exposure_target.py tests/auto_trade/infra/test_exposure_targets.py tests/auto_trade/app/test_management_allocation_batch.py tests/auto_trade/app/test_opportunity_gate_exposure.py --basetemp .tmp/dx05_demand_handoff --tb=short
# 215 passed in 24.71s, 실패 0
```

추가 `python -B` actual import + AST: 지정 source 4파일 성공. 초기 test oracle의 R→quantity 환산 기대값 오기는 기존 식에 맞춰 교정했다. B fixture는 첫 prepare 이전 campaign 원가 부족으로 실패한 초기 합성 book을 버리고 실제 seed ENTRY/보호/fill로 검증했다. 이는 조건 완화가 아니다. 기존 ULP 테스트는 위 명령에 포함됐다. 신규 agent/LLM/replay를 기동하지 않았고 운영 DB/S12는 읽거나 변경하지 않았다. 검수는 자신의 반례 테스트 + 다른 작성자의 B 발견 흡수이며 독립 모델 검수 완료를 주장하지 않는다. lead 병렬 app/journal 변경을 포함한 combined 실행은 별도 인수 검증이다.

## 2026-09-13 DX05/DX06 일반 축소 설계 인수점 — 제안, 소스 미수정

아래는 구현 배정 전 READ-ONLY DESIGN 당시의 기록이다. **현재 callable API/검증/남은 범위는 위 구현 인수 절이 우선한다.** 계획 권위는 `01_flow_V3/06_risk/plan.md:201/209/238/259/275`, `08_manage/plan.md:421/430/449`이다. 이 설계 조사 당시에는 소스·공용 plan을 수정하지 않고 기존 임시 fixture 검증과 본 증거만 남겼다.

### 실제 원인과 재사용할 경로

| 경계 | 확인한 코드·의미 |
|---|---|
| 정상 축소 생산자는 존재 | `manage/signal_exit.py:285/319/405`는 initial+실제 add fill 기반 runner 목표와 자체 latch; `manage/service.py:1662/1704`가 **선출된** SIGNAL_DECAY의 exit_fraction을 계산. `manage/intent.py:615`의 기존 ReduceDirective는 `q_close = fraction * Q_source`와 residual을 이미 생산 |
| 다른 부분축소의 절대 episode 상한 — 부재 주장 교정 | 기존 `PositionSnapshot.partial_residual_floor`(`manage/ports.py:152`)가 실제 존재하고 `app/manage_execution.py:4051`이 tp1_residual_floor를 공급한다. 기존 pure service(`manage/service.py:2942`)도 scalar를 소비해 directive 수량/잔여를 함께 cap한다. 이전 “bool만 전달/scalar 없음” 판정은 불완전 read로 인한 오판이며 철회한다. 새 floor helper를 만들지 않고 **이미 cap된 원 directive의 절대 residual**을 재사용한다 |
| 공동 solve는 현재 위험을 고정 | `app/opportunity_gate.py::_incumbent_opportunities` 전문 확인: actual position/reservation/READY fixed_r를 그룹화. `risk/joint_allocation.py:937–954`는 기존 μ·second moment·Σ/EVSI 목적함수의 free R만 풀며 fixed incumbent를 다시 최적화하지 않음 |
| target projection의 제약 | `ExposureAllocationInput`/`build_exposure_targets` 전문(`joint_allocation.py:1806/1876`)에는 retained/desired absolute 요청이 없음. `:1964–1982`는 `(Q+I)*P + nonnegative free-R increment`만 생산 |
| 실제 batch 소비자는 ADD만 받음 | `app/manage_execution.py::_execute_joint_campaign_plans`는 `plan.add_intent is None`이면 request 수집에서 제외. 이후 journal의 `CampaignParentPlan`은 facts/add intent/lifecycle만 보관(`infra/trade_campaign_ledger.py:1026`), 선출된 일반 축소 결정/절대 목표를 보관하지 않음 |
| projection 필드만 추가해서는 실행 안 됨 | `manage/lifecycle.py:460–479`는 P≤3 사실이 있는 부모의 일반 target action을 건너뜀. `_manage_position`은 directive를 batch 전에 이미 집행하고 `_dispatch_campaign_decision`은 directive가 있는 plan의 reduce를 다시 건너뜀. 따라서 source→target→controller의 **정상 결정 소유권**까지 함께 연결해야 함 |

### 최소 공통 계약 제안

06의 새 frozen/kw-only `ParentExposureDemand`를 제안한다. 필드는 `request_id`, `parent_position_id`, `symbol`, typed `side`, `source_position_version`, `source_quantity`, `source_pending_increase_quantity`, `desired_quantity: float | None`, `source_decision_id`, `source_evidence_digest`, `source_policy_version`, `available_at`, typed `validity_kind`, `expires_at: datetime | None`, `episode_id: str | None`, `supersedes_request_id: str | None`이다. 수량은 base asset 단위, current valuation notional이 아니다. canonical campaign/root는 호출자가 임의로 주지 않고 기존 gate의 동일 book snapshot resolver가 결속한다. 원본 선출 decision/directive 및 source book digest도 저장하고 대조해야 한다. 수량·digest만 보관해서 재개 시 원래 priority/잔여 stop을 잃으면 안 된다.

- **source basis와 현재 binding 좌표를 구분:** demand의 source_position_version/quantity는 원래 목표를 만든 실제 물리 기준. 적용 시 현재 OpenPositionContext/version은 별도 exact snapshot 값이다. 부분체결 후에도 source의 절대 D를 유지하고, 현재 Q를 새 source로 가장하여 같은 fraction을 다시 곱하지 않는다. 재개된 요청은 저장된 source와 고유 실제 fill/cancel 사건으로 연결되어야 한다.
- `desired_quantity=0`은 선출된 명시 flat 요청, `None`은 미산출이다. demand 객체 부재는 새 일반 목표 변경이 없다는 뜻이다. 입력 누락·allocated_r=0·unknown edge에서 flat 요청을 만들지 않는다.
- 신규 app wrapper `ManagementTargetRequest(position: OpenPositionContext, demand: ParentExposureDemand, decision: ManageDecision)`를 제안한다. decision은 기존 최종 선출값 그대로다. scenario/parent/side/version, demand source ID와 original decision digest를 대조한다. suppression/softening 이전의 사실에서 목표를 만들면 안 된다.
- 기존 plural API를 `allocate_management_intents(add_requests, portfolio, *, now, target_requests=())`로 확장한다. 단수 wrapper/기존 ADD 필드는 그대로다. 같은 parent의 상충하는 ADD와 축소는 정상 선출 단계에서 하나로 정리하고, gate는 중복/상충 입력을 거부한다. reduction에 가짜 ManageIntent/EdgeEstimate/AllocationBinding을 만들어 끼우지 않는다.
- `ExposureAllocationInput`에 optional `desired_exposure: ParentExposureDemand | None` 한 항을 추가한다. 동일 parent가 여러 free column에 등장하면 이 항도 동일해야 한다. digest는 원래 source payload·절대 D·정책·지식 시각과 함께 기존 target binding에 포함한다. request 자체의 지속 원장은 기존 normal decision/target payload와 campaign journal을 확장하며 별도 optimizer·새 거래 경로·env를 만들지 않는다.

### 06 mandatory 수학/검증

기존 solve는 **한 번**, 현재 Q/I/예약의 fixed_r와 기존 μ/Σ/EVSI를 그대로 사용한다. 일반 축소 요청 때문에 actual position/risk cash/reservation을 먼저 감소시키거나 다음 ADD의 capital/margin을 미리 늘리지 않는다. 회수된 여유는 **실제 체결/확정 취소 후 다음 현재 book**에서만 생긴다.

`Bq=Q+I`, `Δq=existing allocated R * risk_unit_cash / approved risk_per_quantity_cash`라 두면:

1. 새 일반 축소 요청이 없는 부모: **기존 봉인된 desired source를 먼저 복원**한다. 유효한 source가 있으면 아래 D 투영을 유지한다. source 만료/복원 불능은 unavailable이며 Q+I로 되돌리지 않는다. 기존 source가 실제로 없는 부모만 기존 `T=(Bq+Δq)*P`를 사용한다. missing allocation/conversion의 기존 None 계약 유지.
2. 알려진 일반 축소/취소 요청 D: 06이 original source basis에 대한 `0≤D≤source Q+I`와 축소 authority를 검증한다. 해당 parent는 새 free increase를 소비하지 않으며 `T=min(D,current Bq)*P`, `requested_notional=D*P`. 현재 보유가 외부/기존 축소로 D보다 작아져도 오래된 축소 요청으로 ADD하지 않는다. 현금 감소를 음의 R로 위장하지 않는다.
3. D가 None이거나 source/물리 transition을 입증하지 못하면 일반 target은 unavailable/거부이며 0으로 대체하지 않는다. P0/P1 즉시 보호의 기존 독립 경로는 계속 살아 있어야 한다.
4. 같은 가격/asof/version에서 parent→campaign→symbol 합계 보존. R은 D 계산에서 미리 빼지 않는다. 기존 `reconcile_exposure_target`이 취소 경합 후 **한 번만** `max(0,Q-T-R)`를 계산한다. lot/tick·실제 turnover 비용·deadband는 기존 06/07 입력과 policy version을 재사용하고, 증가는 기존 06 min-combine/B/L/bracket/liquidation을 계속 통과한다.

이것은 실제 관리 의도를 공동 배분 결과의 제약된 목표로 투영하는 계약이다. fixed incumbent를 μ=0 자유 열로 바꿔 모두 청산하는 계약도, 관측되지 않은 수익 기대를 추가하는 계약도 아니다. 전체 포트폴리오의 자유로운 growth-optimal 축소는 별도 측정 근거 없이 완성했다고 주장하지 않는다.

### 08 정상 계획 권한·영속 실행 제안

원래 `ManageTickPlan.decision`과 이미 생산한 directive/residual을 절대 목표의 근거로 사용한다. signal ratchet과 일반 fractional partial 모두 **기존 service가 runner floor까지 반영한 최종 directive/residual을 재사용**한다. scalar 공급과 순수 cap이 이미 있으므로 새 helper 추출 제안은 철회한다. 일회성 계획의 절대 목표는 target source가 봉인될 때 고정되어야 하며, fill 전 crash/retry도 잔량에 같은 fraction을 다시 적용하지 않아야 한다. 기존 fill 원장의 tp1/runner marker는 실제 fill에만 기록한다.

P0/P1 및 stop/rearm/protect directive는 allocator보다 먼저 처리한다. 일반 목표에 넘기는 정상 reduction은 **원래 선출된 상황/priority/decision/evidence/잔여 stop geometry를 유지한 채 단일 소유자에게 이관**해야 한다. app이 먼저 실행하고 controller도 다시 실행하는 조립은 금지한다. P2/P3 사실을 삭제하거나 임의 NO_MATERIAL_CHANGE/P2로 바꿔 controller의 현재 guard를 우회하지 않는다. 대신 CampaignParentPlan/TradeCampaignParent에 exact 정상 demand+선출 결정을 전달하고, 그 **동일 결정의 잔량만** target controller가 다루도록 연결한다. 새/경합 P0–P3 보호 판단은 기존 lattice가 우선하며 다른 root/ADD target이 취소할 수 없다. 이 정상 directive 이관 분류는 lead가 기존 보호 우선 통합과 함께 확정할 항목이다.

같은 source 재개 시 원래 절대 D와 정책을 복원한다. fresh physical version은 실제 원장에 맞춰 다시 결속한다. 목표의 재승인/변경은 새 normal evidence 또는 기존 episode/new planned rung 사건에 결속하고, source가 같은 HOLD tick이나 가격 갱신으로 목표를 낮추거나 옛 목표를 부활시키지 않는다. 현재 target 저장의 actual write clock→commit→별도 seal/CAS와 campaign journal prepare/dispatch 경로를 재사용한다. 새 일반 목표는 봉인 전에 controller가 읽지 못해야 한다.

### HOLD·재시작·만료·새 thesis — 추가 필수 계약

**HOLD는 source 변경이 아니다.** allocation revision/asof가 새로 생겨도 기존 절대 D와 source expiry를 갱신하지 않는다. source 요청의 계보와 현재 book에 결속된 target revision은 별개다. 다음 규칙은 구현 제안이며 아직 runtime에 배선되지 않았다.

| 사건 | desired source와 현재 target | 주문/취소 의미 |
|---|---|---|
| 새 요청 없음, 기존 source 유효 | 같은 request ID·절대 D·원래 만료를 복원하고 현재 Q/I/R·가격·version에 재결속. `T=min(D,Q+I)*P` | 기존 R은 executable residual로 한 번만 차감. 새 HOLD 자체는 REDUCE 철회 근거가 아님 |
| 부분체결·재시작 | source basis는 불변, 현재 physical version만 실제 fill 원장에서 갱신 | Q100→80, D40, 잔여 R40이면 T40/추가감축0/취소0. fraction을 다시 적용하지 않음 |
| window source의 `decision_at >= expires_at` | 기록된 D/원본 source를 보존하되 actionable T=None 및 만료 reason. HOLD로 만료시각 연장 금지 | 새 일반 주문·재제출을 승인하지 않고 target 이유의 취소도 만들지 않음. 이미 승인된 주문의 execution TTL·취소/보호 책임은 기존 실행 경로에 남고 실제 late fill은 그대로 기록 |
| 최신 source/target가 미봉인·미래이거나 계보 충돌 | 이전 source나 Q+I로 fallback하지 않고 unavailable | 새 일반 action 정지. P0/P1 및 기존 보호 owner는 유지 |
| 같은 root의 geometry/alias 갱신·새 opinion/time·HOLD | canonical root와 기존 D 유지. 이것만으로 새 intent나 expiry 갱신을 증명하지 못함 | 현재 pending R을 자동 취소하지 않음 |
| 새 선출 정상 목표 또는 같은 목표 재확인 | 새 실제 source/정책 근거 + exact predecessor `supersedes_request_id`를 검증하고 CAS 교체. 재확인은 **원래 D**를 보존 | 기존 R 취소는 새 권한 있는 목표로 충돌이 입증될 때만. 반대로 실제 물리 변화로 같은 D 대비 R이 과잉이 된 경우도 현재 원장 근거로 조정 가능 |
| Q≤D, I=R=0으로 수렴 | fulfilled 사실과 원래 source 계보를 보존. 이 상태를 no-source로 지우지 않음 | 옛 shrink는 재ADD를 만들지 않음. 후속 정상 ADD가 이 목표를 풀려면 기존 선출/leg 사건으로 명시 대체하고 동일 solve의 증가 cap을 통과 |
| 진짜 root 종료/새 lifecycle | 기존 root/layer 원장의 종료·승계 증거로만 분리; parent/root key를 넘겨 옛 D를 복사하지 않음 | alias refresh로 목표·B/L을 초기화하지 않음 |

수명은 **명시 `window` 또는 `episode`**로 구분하는 것을 제안한다. `window`는 실제 원본 evidence/window의 deadline을 `expires_at`에 필수 제공한다. `episode`는 기존 durable runner/partial latch처럼 원래 position/root/source 사건으로 식별한 `episode_id`가 필수이며 시간 만료가 없다는 뜻으로만 expires_at=None을 허용한다. episode 종료/명시 대체/actual root 종료를 검증하고, 새 주문의 source 건강·실행 TTL은 매번 기존 경로로 검사한다. 일반적인 입력 누락을 episode로 간주하지 않는다. 수명 근거를 입증할 수 없으면 demand 미산출이다.

현재 확인 범위 `ManageDecision`(`manage/models.py:263`), `ManageTickPlan`(`manage/service.py:586`), `ManageFrame`(`manage/ports.py:250`)에는 정상 desired source의 deadline이 없다. `build_reduce_directive`(`manage/intent.py:643/669`)의 expires_at는 **ManagementApproval 실행 TTL**이다. 따라서 모든 정상 목표에 이것을 복제하거나 임의 새 TTL을 붙이지 않는다. **lead 확정 필요: 실제 source별 window deadline/episode latch의 생산자와 분류**. 원래 source availability/expiry, 최초 durable visibility, 현재 target decision_at 세 시각을 구분하며 재seal/재결속은 source 지식 시각을 젊게 만들지 않는다.

**영속 소유 제안: 기존 exposure target payload가 allocation 이전 복원의 정본을 가진다.** `ExposureTargetsStore.capture_book`(`infra/exposure_targets.py:243`)의 동일 트랜잭션에서 canonical root/parent별 이전 desired source 상태와 원본 선출 decision을 함께 읽어 snapshot에 넣는다. 새 요청과 predecessor를 합성한 전체 유효 상태(만료/fulfilled 포함)를 `publish`의 기존 payload/target binding(`:297/328`)에 포함하여 **target과 한 번에 source commit→별도 actual seal**한다. 새로운 독립 optimizer/store 파일은 필요하지 않다. 각 carry 항은 최초 source revision/visibility를 참조하고 원본 expiry를 보존한다. publish는 이전 desired 상태 digest까지 CAS 검증한다. 이후 HOLD payload에서도 이 상태를 누락하지 않는다.

이 순서가 필요한 이유: 현재 `CampaignManagementJournal.capture`/`commit`은 새 target 이후 실행하며(`trade_campaign_ledger.py:1346/1422/1478`), journal만 source 정본으로 삼으면 **target commit 뒤 journal commit 전 crash**에서 새 목표를 잃는다. target+source가 이미 봉인됐다면 다음 capture가 복원하고, 미봉인 revision이면 먼저 기존 복구 절차로 원본을 봉인한 뒤 fresh book/target을 다시 만든다. 최신 미봉인 source를 건너뛰어 직전 HOLD를 발행하지 않는다. controller journal에는 사용한 source request/digest/predecessor를 결속해 dispatch/취소 시 재검증한다. 조회는 read-only이며 GET migration을 하지 않는다.

현재 `validate_campaign_reduce_cancellation`(`trade_campaign_ledger.py:1601–1653`)은 최신 journal/target·physical parent·이전 native campaign partial 출처를 검증하지만 source 목표의 실제 대체 계보는 검증하지 않는다. 따라서 새 allocation revision만으로 D 철회를 증명할 수 없다. 기존 protective/legacy guard는 유지하고 **목표 대체 증거 또는 동일 목표에서 실제 잔량 과잉의 물리 근거**를 추가로 결속해야 한다. 이미 체결된 사실을 취소 검증으로 지우거나 숨기지 않는다.

최소 실제 반례를 순수 builder→reducer로 실행했다(운영 DB/파일 쓰기 없음). 현재 empty allocation의 T80은 Q80/R40 native reduce를 취소 후보로 만들었다. D40을 유지하면 취소0/추가감축0, 미산출 T=None도 취소0/추가감축0이었다. 후자의 두 경우는 **설계 입력을 수동 주입한 oracle**이며 runtime HOLD carry/expiry가 구현됐다는 증거가 아니다.

```powershell
@'
import sys, runpy
from dataclasses import replace
sys.path.insert(0, '00_auto_trade/src')
f = runpy.run_path('tests/auto_trade/risk/test_exposure_target.py')
from auto_trade.risk.models import PendingExposureOrder
row = f['leg'](None, filled_quantity=80.0, pending_increase_quantity=0.0,
               valuation_price=1.0, requested_increase_quantity=0.0)
hold = f['build'](f['allocation']({}), [row]).parents[0]
orders = (PendingExposureOrder('native-reduce', 'reduce', 40.0),)
for name, target in [('existing_empty_hold', hold),
                     ('carried_absolute_40', replace(hold, target_notional_usdt=40.0)),
                     ('expired_unavailable', replace(hold, target_notional_usdt=None))]:
    delta = f['delta'](target, 80.0, orders)
    print(name, 'T=', target.target_notional_usdt,
          'cancel=', tuple(item[0] for item in delta.cancel_requests),
          'reduce=', delta.reduce_notional_usdt, 'reason=', delta.reason)
    if name == 'existing_empty_hold':
        assert tuple(item[0] for item in delta.cancel_requests) == ('native-reduce',)
    else:
        assert delta.cancel_requests == () and delta.reduce_notional_usdt == 0
'@ | .venv/Scripts/python.exe -B -
# existing_empty_hold T=80 cancel=('native-reduce',) reduce=0 cancel_confirmation_pending
# carried_absolute_40 T=40 cancel=() reduce=0 target_already_committed
# expired_unavailable T=None cancel=() reduce=0 target_unavailable
```

첫 probe는 pytest 밖 import path가 없어 ModuleNotFoundError였으며 위 명시 source 경로로 재실행해 세 assertion이 통과했다. 새 회귀로 필요한 경계는 HOLD 반복/close-reopen, target seal→journal 전 crash, unsealed source 복구, expiry exact→fresh 재확인, alias 갱신과 실제 supersession 구분, fulfilled 뒤 명시 ADD 대체, 부분체결 중 source 계보에 결속된 취소다.

### 구현 전 소유권 제안과 수용 oracle

| 제안 담당 | 배타 쓰기집합/역할 |
|---|---|
| 본 agent, lead 배정 후 | `risk/models.py`, `risk/joint_allocation.py`의 ExposureAllocationInput/build_exposure_targets, `tests/auto_trade/risk/test_exposure_target.py`: 위 typed demand·06 검증/보존 projection. **현재 reconcile_exposure_target의 4 ULP 보정은 lead 소유이며 수정하지 않음**. 같은 파일 편집 시 순차 인수 후 시작. gate adapter도 맡길 경우 `app/opportunity_gate.py` + 기존 batch test를 별도로 반환받음 |
| lead | `app/manage_execution.py`의 정상/즉시 보호 소유권·실제 floor/source 생산 및 batch 전달, `infra/exposure_targets.py`/`infra/trade_campaign_ledger.py` source 복원·receipt·CAS·journal |
| lead | `manage/service.py`/`manage/intent.py`/`manage/models.py`/`manage/lifecycle.py`의 기존 최종 directive→절대 목표 및 controller 우선순위 연결. 기존 partial_residual_floor 생산·소비를 재사용하며 새 floor helper는 만들지 않음 |

**lead가 구현 전에 확정할 계약은 세 가지다.** (1) `ParentExposureDemand` 및 plural의 `target_requests=()` 확장, 정상 source별 window/episode 수명과 explicit supersedes 규칙. (2) 기존 target payload를 source 복원 정본으로 삼는 target+source 동시 commit/seal 및 journal/취소의 source 결속. (3) P0/P1·stop/rearm 우선 실행을 유지하면서 어떤 선출 정상 reduction을 batch/controller의 단일 소유로 넘길지, 해당 순수 manage/app/infra 파일의 배타 담당. 위 계약을 정한 뒤 구현하며 이번 source 쓰기는 0이다. 4 ULP arithmetic-bound 패치는 목표 수명/경제적 deadband와 별개이며 본 설계 검증에 포함해 통과했다고 주장하지 않는다.

필수 새 통합 oracle: 실제 run_manage_tick의 정상 reduction→동일 solve 1회→sealed T<Q→controller→기존 reduce prepare/claim/fill; 두 부모의 서로 다른 D와 합계; Q100/D40/R60 신규0; Q40/I60/D40 취소만; 부분20 체결 뒤 D40 유지·기존 R 차감1회; 재개/반복 source에서 40→32 재축소 금지; 감축 예정60을 타 부모 ADD 예산으로 선소비 금지; P1/P2/P3/BE 동시 발화 시 원래 우선순위·잔여 stop 보존; 외부 감축으로 Q<D일 때 옛 축소목표가 재ADD하지 않음; source 미래/미봉인/expiry/CAS/version 반례.

현재 코드를 검증한 명령(새 설계 구현의 통과 증거가 아님):

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/manage/test_signal_exit.py tests/auto_trade/risk/test_exposure_target.py::test_zero_r_retains_inventory_unknown_result_never_fabricates_flat tests/auto_trade/risk/test_exposure_target.py::test_cancel_increase_before_ordinary_reduction_and_keep_live_reservation tests/auto_trade/manage/test_campaign_controller.py::test_reduce_subtracts_executable_residual_once tests/auto_trade/manage/test_campaign_controller.py::test_conflicting_increase_cancels_physical_ids_then_waits_before_reducing tests/auto_trade/manage/test_campaign_controller.py::test_p2_p3_protection_preserves_pending_reduce_against_rising_target tests/auto_trade/app/test_manage_execution.py::test_latching_partial_exit_never_zeno_loops_into_dust tests/auto_trade/app/test_manage_execution.py::test_partial_refire_never_over_closes_past_the_target --basetemp .tmp/dx05_target_shrink_design --tb=short
# 69 passed in 4.31s; tmp fixture only. 새 agent/LLM/replay 없음.
```

## 2026-09-13 management plural API — bounded handoff complete

이번 쓰기: `app/opportunity_gate.py`, 신규 `tests/auto_trade/app/test_management_allocation_batch.py`, 승인 확장한 `scenario/arbiter.py` 및 신규 `tests/auto_trade/scenario/test_arbiter.py`, 본 증거. `infra/exposure_targets.py`, risk, bootstrap/manage/effect 구현은 수정하지 않았다. 아래 옛 단수 API는 이제 복수 함수의 정확한 위임이다. 모듈 import 유효. 최종 제한 검증은 **192 passed (15.16s), 실패 0**이다. 배치/선택 식별 계약 완료이며 DX05/06 전체 완료를 뜻하지 않는다.

```python
from auto_trade.app.opportunity_gate import ManagementAllocationRequest, ManagementExposureBatch

requests = tuple(ManagementAllocationRequest(intent, position, edge, feasibility)
                 for intent, position, edge, feasibility in evaluated_add_inputs)
batch = gate.allocate_management_intents(requests, portfolio, now=actual_knowledge_clock)
# position = 기존 risk.models.OpenPositionContext (PositionState 새 타입 없음)
# batch.bindings: immutable Mapping[manage_intent_id, AllocationBinding]
# batch.targets: ExposureTargetSet | None
# batch.decision_at: 발행 이후 실제 clock; 같은 target 가시성 확인
# batch.deferred: immutable Mapping[manage_intent_id, str]
binding = batch.bindings[intent.manage_intent_id]
# binding.allocated_r == 0 이면 withholding; 새 binding/전역 residual로 대체 금지.
# 각 request의 원래 입력 + exact binding으로 기존 06 재평가 후
# _execute_add(..., allocation_binding=binding, requested_quantity_cap=...)
# 호출; gate를 다시 부르지 않는다. controller는 이 공통 targets로 root당 한 번.
```

계약/실행 근거:

| 계약 | 구현·검증 근거 |
|---|---|
| typed/frozen 요청·결과, 단수의 정확한 위임 | `opportunity_gate.py:219/234/737/747`; `test_management_allocation_batch.py:91` 실제 plural 및 `_allocate` 각 1회 |
| 전체 요청→가격 GET→post-GET clock→공통 장부/root snapshot→기존 solve→단일 projection/publication | `opportunity_gate.py:811/878/930`; `test_management_allocation_batch.py:53/200` 실제 clock이 전진해도 capture/solve/publish 각 1회 |
| exact parent/id/side/qty/entry/stop/leverage/version, payload·source identity, expiry exact·미래 입력·두 covariance window cutoff | `opportunity_gate.py:763/847`; 테스트 `:124/143/223/346`; 0-weight 후보는 arbiter slot에서 제외 (`:314`) |
| per-request R cap, 같은 allocation/distribution identity, 미선택 0, 실제 원본 증거 보존 | 테스트 `:53/103/286`; 원래 edge/feasibility 객체·digest·지식 시각을 저장. 단위는 기존 equity×unit-R 및 worst(add_band)→현재 stop. weight→μ 치환/두 번째 solver 없음 |
| 빈 요청 + 실제 incumbent = 새 solve의 Q+I HOLD; 완전히 빈 book만 targets=None | 테스트 `:172/188`; 새 decision_revision과 실제 solver allocation_version을 DB 행에서 대조. 이전 stamp 복사/신규 허구 binding 없음 |
| 실제 maker accept→partial(중복 receipt)→cancel 요청→확정 취소의 Q/I 보존 | 테스트 `:246`: 실제 effect/portfolio reducer/gate 사용. HOLD는 full q→full q→full q→filled q. 취소 요청만으로 잔여 I 해제하지 않음 |
| 두 요청의 실제 06→ADD ApprovedOrder→서로 다른 parent sequential binding | 테스트 `:286`; target 행 1개, order binding 2개. 첫 request의 exact cap만 소비 |
| snapshot 이후 physical version/qty 변경은 CAS 거절 | 테스트 `:231` |

**해소한 의존성:** 이전 `108 passed / 1 failed`의 same-scenario parent 식별 문제는 승인된 arbiter 확장으로 해결했다. `OpportunityCandidate.selection_key: str | None = None` (`scenario/arbiter.py:46`), `ArbitrationDecision.selected_keys: tuple[str, ...] = ()` (`:100`)를 실제 구현했다. 기존 필수 positional 4필드는 유지한다. 생략한 key는 원래 scenario_id를 사용하고, explicit key는 nonempty text 검증/strip 후 사용한다. effective key 중복은 초기 empty/heat/defer 분기보다 먼저 거부한다(`:138`). 모든 empty/defer/flat은 selected_keys=(), 실제 selected 반환은 선택 순서 그대로의 key tuple(`:243`)이다. deferred_keys 신규 API는 추가하지 않았다.

Gate `opportunity_gate.py:837`은 원본 candidate에 manage_intent_id key만 추가하고 `:862`에서 selected_keys만 소비한다. 원래 scenario/edge/feasibility를 relabel하지 않는다. `_rank`는 원래 net edge→mean→capacity→scenario 순서를 유지하고 마지막 동점에만 key를 사용한다. SAME_THESIS/side conflict/standalone heat/cluster/pool 차감 본문은 그대로다. 따라서 기존 정책이 하나만 허용하면 하나만 선택하며, 같은 scenario에서 selected/deferred 양쪽에 같은 alias가 있어도 실제 parent key가 분리된다.

반증: `test_arbiter.py:124`는 최초 rank parent의 cash=300 > heat=100, 후순위 cash=50인 실제 arbitrate에서 후자의 key만 반환함을 확인한다. `test_management_allocation_batch.py:326`은 **두 부모 모두 실제 공동 solve의 양의 R을 받았으나 첫 provisional claim만 현재 heat를 초과**하는 유효 limits fixture로 실제 gate/target까지 실행하고, 첫 부모 HOLD·후자의 자기 R cap만 증가하는 것을 검증한다. 별도 arbiter 반례는 key 중복(legacy/explicit/fallback/trim), 경제 순위 유지, 미래 peer, 모든 반환 분기, 기존 5종 제한을 포함한다. 이전 실패 테스트는 skip/xfail 없이 통과했다.

**남은 구조 범위(lead 후속 plan06):** `_incumbent_opportunities` (`opportunity_gate.py:1228/1255`)는 기존 물리/예약 위험을 fixed_r로 선언하고 `risk/joint_allocation.py:1964`의 실제 target은 `(Q+I)*price + nonnegative increment`다. 이번 생산자는 ADD/HOLD만 표현하며 일반적인 목표 축소·재균형 T<Q는 아직 생산하지 않는다. 순수 controller의 synthetic T<Q 테스트는 runtime 생산 증거가 아니다. 실제 정상 관리 thesis/portfolio intent로 기존 desired-target 계약을 확장하는 후속 작업이 필요하며, 두 번째 optimizer나 μ=0 전체청산으로 대체하지 않는다. 본 batch/arbiter 범위에서 수정하지 않았다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/scenario/test_arbiter.py tests/auto_trade/scenario/test_edge_arbiter.py tests/auto_trade/scenario/test_arbiter_universe.py tests/auto_trade/app/test_management_allocation_batch.py tests/auto_trade/app/test_opportunity_gate_exposure.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/infra/test_exposure_targets.py --basetemp .tmp/management_batch_selection_final --tb=short
# 192 passed in 15.16s
.venv/Scripts/python.exe -B scripts/diagnostics/ast_safety_check.py --paths 00_auto_trade/src/auto_trade/app/opportunity_gate.py 00_auto_trade/src/auto_trade/scenario/arbiter.py --json
# scanned_files=2, critical_count=0, warning_count=0
```

`git diff --check` exit 0 (CRLF 안내). 새 독립 agent/모델 검수는 수행하지 않았다(cap/RAM 제약); 위 반증은 작성자 실행이다. lead의 app 보호 우선 203회귀는 별도 보고 증거이며 이번 전체 결과로 합산하지 않는다. 운영 DB, S12 process, heavy replay/LLM, S18 runtime batch 접근 없음.

## 2026-09-12 이전 store/단수 callback 검증 기록

소유 구현 인수: `app/opportunity_gate.py`, 신규 `infra/exposure_targets.py`, 신규 `tests/auto_trade/app/test_opportunity_gate_exposure.py`, `tests/auto_trade/infra/test_exposure_targets.py`. 소스 경로 접두사는 `00_auto_trade/src/auto_trade/`이다. 당시 **267 passed**, AST 2파일 critical/warning 0. 별도 campaign 통합 반례 1건과 원인은 아래에 구분한다. 기존 allocation 수학은 유지하고 같은 `_allocate`에 관리 후보의 실제 risk-unit 입력을 추가했다. bootstrap/effect_store/entry_service/manage_execution 및 risk 공용 모델·계산은 본 담당이 수정하지 않았다. 실행 중 S12 보존, 운영 DB·heavy replay 사용 없음. 소유권 유지.

## 최신 인수: canonical campaign snapshot + 실제 ADD 경계

lead가 제공한 `trade_campaign_ledger.resolve_campaign_identity`를 그대로 소비한다. root/lifetime 알고리즘·alias 생성·budget producer는 lead 소유이며 해당 구현 전체의 검증 완료를 주장하지 않는다. 아래 267개 결과는 종전 257개보다 확장한 현재 gate/store 검증이다.

```python
basis = target_store.capture_book(
    portfolio, as_of=decision_at,
    campaign_requests=[(scenario_id, symbol, Side.LONG)],
)
identity = basis.campaign_identity_for(scenario_id, symbol=symbol, side=Side.LONG)
# CampaignIdentity | None; 미요청 owner는 ApprovalConflict, None은 resolver의 legacy 결과.

solved = gate.allocate_management_intent(intent, position, edge, feasibility, portfolio, now=now)
# ManagementExposureAllocation(binding: AllocationBinding, decision_at: datetime)
# 성공 None 없음. bootstrap AddAdmissionPort adapter는 solved.binding 반환.

bind_order_target(connection, order, decision_at=now, replay=True)  # prepare 전 기존 write tx
order_target_denial(connection, client_order_id=client_order_id, decision_at=now)  # claim/continuation read-only
```

- `infra/exposure_targets.py:162/171/243`: immutable `ExposureBookSnapshot.campaign_identities_json`에 요청별 `scenario_id/symbol/side`와 resolver의 모든 identity 필드를 보존한다. book/owners/identity는 하나의 BEGIN IMMEDIATE transaction에서 읽는다. 추가 writer 생성 없이 기존 store를 사용하며 close()는 여전히 불필요하다.
- `app/opportunity_gate.py:796/836/872/913`: ENTRY와 ADD owner를 같은 capture에 요청한다. ENTRY는 새 declaration의 source_thesis_id를 확인하고 canonical campaign을 사용한다. ADD는 실제 부모 campaign과 canonical campaign을 대조한다. intent/order/physical parent ID를 바꾸지 않는다. 가격 I/O 뒤 recapture는 book/owners/identity 모두 일치해야 하며 source digest에 identity를 포함한다.
- `infra/exposure_targets.py:281/320`: publish는 같은 write transaction 안에서 parent ownership과 resolver 결과를 다시 대조한다. book 수량/version이 그대로여도 root 변경은 CAS 실패이다. raw source-write clock HWM→commit→별도 seal 및 이미 봉인된 동일 retry의 무쓰기 계약을 유지한다.
- `infra/exposure_targets.py:429/466`: prepare는 resolver를 같은 caller transaction에서 다시 호출한다. recorded target campaign 및 canonical 4좌표(`campaign_id`, `thesis_root_id`, `origin_scenario_id`, `source_thesis_id`)가 일치해야 한다. 제안된 predecessor/proof는 payload에 남는다. 첫 sibling prepare가 succession을 영속한 뒤 direct resolver가 optional proposal 필드를 생략할 수 있으므로 그 optional 필드의 동일성을 다음 sibling의 승인 조건으로 삼지 않는다. succession 생성·증명 자체는 lead ledger가 소유한다.
- `_assert_runtime_visible :134`의 이름/기존 effect clock 조건은 유지한다. alias/succession table이 있으면 **어떤 미봉인 또는 cutoff 이후 written/visible 행도** 현재 snapshot 입력으로 읽지 않는다. table 없는 기존 schema도 지원한다. `order_target_denial :621`도 같은 검사를 소비하며 accepted maker late fill의 사실 기록을 차단하는 API로 쓰지 않는다.

검증: `test_opportunity_gate_exposure.py:294`는 실제 ScenarioCandidate/serializer와 seed된 prior campaign alias를 사용해 새 scenario/새 thesis→원 campaign target→기존 intent/parent ID로 prepare→재개를 실행한다. campaign row는 1개·B10으로 유지한다. `:330`은 capture 이후 book 변경 없이 root만 바뀌어도 발행 거부를 확인한다. `test_exposure_targets.py:81/96`은 alias/succession 각각 unsealed/future-write/future-seal 6반례와 table 없는 schema를 확인한다. 기존 source clock/no-op/CAS/partial/cancel/late-fill/복수 부모 검증도 포함한다. 신규 독립 에이전트·모델은 실행하지 않았으며 이번 추가 반증은 작성자 테스트다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_exposure_targets.py tests/auto_trade/app/test_opportunity_gate_exposure.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/risk/test_exposure_target.py tests/auto_trade/risk/test_joint_allocation.py tests/auto_trade/risk/test_management_intent.py tests/auto_trade/app/test_shadow_e2e_smoke.py tests/auto_trade/app/test_manage_add_execution.py::test_add_fills_blends_and_zeros_protection_debt --basetemp .tmp/dx05_alias_integrated --tb=short
# 267 passed in 11.53s
.venv/Scripts/python.exe -B scripts/diagnostics/ast_safety_check.py --paths 00_auto_trade/src/auto_trade/app/opportunity_gate.py 00_auto_trade/src/auto_trade/infra/exposure_targets.py --json
# scanned_files=2, critical_count=0, warning_count=0
```

별도 **현재 재현 실패**: `test_trade_campaign_ledger.py:139`의 `test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash`. 수정 전 명령 아래는 1 failed이며 target callback 전에 `risk/management.py:479`의 `add_below_min_unit`으로 거절한다. 실제 probe에서 최초 B=100, L=1.37615910215, active stop risk=86.3182043, remaining cost tail=1.5994667, campaign cap의 resolved q=0.003이었다. 이는 새 ADD 정책만 키워도 최초 B를 갱신하지 않는 현재 계약의 결과다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_trade_campaign_ledger.py::test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash --basetemp .tmp/dx05_add_reason --tb=no --log-cli-level=INFO
# 1 failed; reasons=add_below_min_unit
```

실제 fixture 차이: `test_trade_campaign_ledger.py:15/140`은 exit fixture의 기본 ENTRY 정책을 사용한다. `test_manage_add_execution.py:245`의 fixture는 `_ADD_LIMITS`를 최초 ENTRY부터 사용하고 entry symbol cap .5로 실제 ADD 여유를 남긴다. 두 번째 fixture로 **메모리 안의 테스트 모듈 참조만 교체**한 뒤 같은 campaign 테스트 본문을 임시 DB에서 직접 실행하면 ADD→부분청산→cash 대사→read-only 재개까지 통과했다(exit 0, `SAME_FIRST_POLICY_CAMPAIGN_ADD_TEST_BODY_PASS`). 원본 campaign 테스트는 수정하지 않았다. 재현 방법:

```python
import sys
from pathlib import Path
from tempfile import mkdtemp
sys.path.insert(0, '00_auto_trade/src')
from tests.auto_trade.infra import test_trade_campaign_ledger as t
from tests.auto_trade.app.test_manage_add_execution import _open_bracketed_position
t._open_bracketed_position = _open_bracketed_position
p = Path(mkdtemp(prefix='dx05-add-policy-proof-', dir=str(Path('.tmp').resolve())))
t.test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash(p)
print('SAME_FIRST_POLICY_CAMPAIGN_ADD_TEST_BODY_PASS')
```

인계: callback API/반환형·bootstrap 추가 변경은 필요 없다. production canonical target 연결은 준비됐으며 lead의 ledger bind/capacity/lifetime 통합과 원본 campaign mechanics fixture 정합은 lead 후속이다. 경제 성과·운영 가동 검증을 뜻하지 않는다.

## 리드 통합 호출

기존 runtime DB/effect schema 초기화 후 같은 경로로 구성한다. 새 DB 경로나 두 번째 사이징을 만들지 않는다.

```python
from auto_trade.infra.exposure_targets import ExposureTargetsStore, bind_order_target

target_store = ExposureTargetsStore(runtime_db_path, clock=aware_datetime_clock)
gate = ArbiterOpportunityGate(
    # 기존 인자 유지
    exposure_targets_store=target_store,
    exposure_policy_version=frozen_exposure_policy_version,
)
# campaign_identity는 infra/trade_campaign_ledger의 공개 helper가 기본값이다.

# EffectStore의 기존 BEGIN IMMEDIATE 안에서:
parent_target = bind_order_target(connection, order, decision_at=decision_at, replay=False)
# prepare: 예약/주문 사실/transition을 쓰기 전 호출.
# claim: 아래 order_target_denial로 저장된 binding을 읽어 재검증한다(lead 최신 배선).
# 뒤 단계 실패 시 기존 transaction이 target binding INSERT까지 함께 rollback해야 한다.
```

정확한 함수명은 **`bind_order_target`**이며 반환은 `ParentExposureTarget | None`이다(`infra/exposure_targets.py:396`). ENTRY/ADD는 실제 저장된 `order.intent_id`와 allocation/distribution identity에서 부모 좌표를 찾는다. 호출자가 새 target 좌표를 주문에 덧붙이는 API가 아니다. 기존 order 필드: `action`, `intent_id`, `intent_payload_digest`, `scenario_id`, `leg_id`, `symbol`, `side`, `allocation_version`, `distribution_digest`, `portfolio_version`, `client_order_id`, `quantity`, `payload_digest`.

`replay=False`에서는 target 미등록/미결속/미래·미봉인/오래된 revision·공유 version/부모·side·intent payload 불일치/잔여량 초과를 `ApprovalConflict`로 거부한다. `replay=True`는 **target 기록 자체가 없는 격리 legacy assembly**만 None으로 통과시킨다. 이미 target이 있는 DB의 누락 intent를 우회하지 않는다. REDUCE/PROTECT는 None으로 기존 경로를 유지한다. 이 함수는 별도 commit·네트워크 호출·실제 예약 생성·체결을 하지 않는다.

## Producer·저장·조회 API

| API/근거 | 계약 |
|---|---|
| `ExposureTargetsStore(path, *, clock=...)` (`:202`) | aware datetime 실제 clock. 같은 runtime DB에 exposure 전용 schema만 초기화 |
| `capture_book(portfolio, *, as_of) -> ExposureBookSnapshot` (`:218`) | 물리 부모 id/side/qty/entry/version 및 예약 id/version/state/잔여 위험·명목·margin 대조. `as_of, portfolio_version, reservation_version, decision_revision, book_json, owners_json` 반환 |
| `publish(targets, *, basis, allocation_version, distribution_digest, intent_bindings, allocation_evidence=None)` (`:255`) | `ExposureTargetSet` 전체를 한 source transaction에서 CAS 저장하고 별도 seal. 반환은 입력 target set. 같은 binding/최신 revision의 완전 동일 sealed retry는 DB·clock no-op |
| `latest(*, decision_at)` / `parent(*, decision_at, parent_position_id=None, planned_leg_id=None)` | 읽기 전용 연결로 cutoff 내 최신 가시 target/정확한 부모 반환. 조회를 위해 writer를 생성할 필요 없음 |
| `read_only_exposure_connection(path)` (`:71`) | `mode=ro`, `query_only`, 일관된 read transaction helper |
| `read_latest_targets(conn, *, decision_at)` (`:96`) / `read_parent_target(conn, *, decision_at, parent_position_id=None, planned_leg_id=None)` (`:105`) | 위 조회의 connection형. 부모 키는 둘 중 정확히 하나 |
| `validate_target_claim(conn, *, binding_digest, decision_revision, portfolio_version, reservation_version, parent_kind, parent_id, campaign_id, symbol, side, client_order_id, intent_id, quantity, payload_digest, decision_at)` (`:326`) | dispatcher 내부의 낮은 수준 검증/결속 API. 앱은 좌표를 직접 만들지 말고 `bind_order_target`을 사용 |

`reservation_version`은 기존 예약 하나의 `RiskReservation.version`과 다르다. runtime book 지문이 달라질 때 올라가는 exposure의 **공유 commitment revision**이며, 준비된 자기 주문을 제외한 실제 book이 여전히 같은지 prepare/claim transaction에서 검사한다. `decision_revision`은 전체 목표 벡터의 단조 CAS revision이다. 최초 진입의 `planned_leg_id`는 기존 `position_identity(scenario,leg,symbol,side)`를 재사용한 전역 식별자다. 체결 후에는 해당 실제 `parent_position_id`와 position version을 사용한다.

각 주문은 `exposure_order_bindings_v1`에 어떤 부모 목표를 소비했는지만 기록한다. 경제 원장과 실제 예약은 기존 effect store가 계속 소유한다. 부모별 추가 허용 합계를 검사하고, cancel 요청만으로 잔량을 빼지 않는다. terminal projection에서만 잔량 0을 인정하며 `release_pending` 예약 위험의 실제 해제는 기존 원장에 맡긴다. 부분체결 등으로 원래 book이 달라지면 신규 prepare/claim에는 새로운 일관된 allocation이 필요하다. 이미 준비된 주문의 잔량 유지 여부는 아래 read-only helper의 자체 체결 증명을 사용한다.

## geometry·수량 근거와 현재 경계

`app/opportunity_gate.py:697`은 기존 `AllocationResult`의 시나리오 R을 기존 `allocation_frac` 비율로 leg에 나눈다. arbiter 미선택분은 증가량 0으로 제한한다. **새 μ·Kelly·EVSI 계산/두 번째 solve 없음.** R 현금 단위는 기존 `portfolio.equity * exposure_unit_r_fraction`; 분모는 기존 `sizing_risk_per_unit(side, entry_reference, band_low, band_high, armed_stop)`의 허용 진입 geometry→stop 거리다. 승인 수량은 이후 기존 risk/lot 계산과 부모 cap을 모두 통과해야 한다.

현재 Q는 실제 position.quantity, I는 executable projection의 `requested_quantity - cumulative_filled_quantity`이다. R은 체결 전 보유량에서 빼지 않는다. 모든 부모·campaign·symbol은 같은 symbol valuation/asof를 사용한다. `None`은 미산출이며 명시 0과 다르다. 배분 증가 0은 기존 Q+I 청산을 뜻하지 않는다.

payload의 `allocation_evidence`는 `risk_unit_cash`, `source_inputs`(intent id/digest·scenario digest·geometry 거리·기존 provisional risk·leg share·분배 R), `original_weights_r`, `projected_weights_r`, `portfolio_as_of`를 저장한다. 부모·campaign·symbol 보존식은 기존 순수 `build_exposure_targets`/typed model이 검증한다.

**현재 생산 경계:** ENTRY 배치에서는 기존 부모가 fixed 열이며 명시적 증가 요청이 없으면 목표는 Q+I이다. 아래 관리 callback은 실제 ADD 요청을 자유 열로 공급하므로 이전의 "ADD 생산 미구현" 경계를 대체한다. 부모마다 batch residual을 나눠 주지 않는다. 수량이 아직 없는 READY intent는 pending 양으로 추정하지 않고 발행을 거부한다. 관리 callback의 runtime 소비 연결은 Bacon/lead 소유이며 아래 테스트는 해당 app 배선을 대신했다고 주장하지 않는다.

## ADD 공동 배분 callback — 확정 API

```python
result = opportunity_gate.allocate_management_intent(
    intent,       # ManageIntent
    position,     # OpenPositionContext; 실제 id/side/qty/entry/stop/leverage/version
    edge,         # EdgeEstimate
    feasibility,  # ExecutionFeasibility
    portfolio,    # PortfolioRiskSnapshot
    now=now,
)
# ManagementExposureAllocation (frozen; app/opportunity_gate.py:207)
now = result.decision_at
decision = evaluate_management_intent(
    intent, position, edge, feasibility, portfolio, bracket, limits, now,
    allocation_binding=result.binding,
    # 기존 size_multiplier/trace/attempt_identity/campaign_capacity/root 인자는 유지
)
```

`allocate_management_intent`는 `app/opportunity_gate.py:705`에 있다. 실패는 `ApprovalConflict`; optional callback 없는 격리 legacy 조립 외에는 전역 latest/residual binding으로 fallback하지 않는다. Bacon은 기존 evaluator 직전 호출하고 반환 `.binding`을 그 요청의 min-combine에 공급한다. Bootstrap에서 관리 pipeline이 gate보다 먼저 생성된다면 gate를 나중에 참조하는 callback을 주입할 수 있다. effect prepare/claim 경로는 그대로 사용한다.

최신 Bacon AddAdmissionPort 정합: 성공 반환은 항상 `ManagementExposureAllocation`이며 **None 반환 없음**. bootstrap adapter는 `.binding`만 반환하고, Bacon은 callback 후 공유 actual clock을 다시 읽는다. 정상적인 withholding을 포트의 None으로 표현하려면 adapter에서 `ApprovalConflict`를 받아 None으로 반환한다. ScenarioCandidate/bracket/campaign_capacity는 기존 관리 평가가 소유하며 현재 gate에 불필요한 kwargs를 전달할 필요가 없다. 예비 평가가 allowed인 경우에만 호출한 뒤, 같은 근거에 solved binding을 넣어 최종 min-combine한다.

관리 gate의 base limits 사용은 의도적이다. ADD hazard는 기존 관리 평가에서 최종 수량에 한 번 적용되므로 ENTRY의 scaled-limits resolver를 다시 적용하지 않는다. 현재 target의 증가 요청은 공동 배분의 상한이며 campaign/min-combine/hazard 이후 최종 승인 수량보다 클 수 있다. preliminary의 이미 hazard 축소된 quantity를 그대로 다시 allocation cap에 넣으면 최종 평가에서 hazard를 두 번 적용하므로 금지한다. Watch arbiter도 solved weight로 candidate.provisional_risk_cash를 치환하지 않고 같은 provisional standalone cash/edge로 판단한다. 관리 callback은 이 경로를 유지하며 새로운 edge 점수를 만들지 않는다.

한 번의 동일 `_allocate`/같은 allocation policy 호출에 실제 관리 intent id의 자유 열 + 기존 포지션/예약/READY incumbent를 넣는다. 비용 차감 edge LCB·공분산 변환·EVSI·자본 상한 수학을 복제하지 않는다. 관리 위험 분모는 기존 `_evaluate_add`와 같은 `abs(worst(add_band)-current_stop)`이며 가격분수는 `/worst(add_band)`이다. 기존 `build_risk_budgeted_candidate`가 provisional demand를 만들고 optional max_add_quantity는 상한으로만 사용한다. 셋업은 기존 부모 incumbent와 같은 symbol/side position 그룹에 묶는다. 최종 hazard/공동 cap/캠페인 B/L/min-combine은 기존 risk evaluator가 유지한다.

callback 자체가 실제 부모 Q+I와 solved 증가량을 보존하는 target vector를 발행하고 관리 intent id/digest, 실제 부모/version, 계획 rung, add band/stop, 기존 `_source_digest(edge/feasibility)`를 저장한다. source geometry digest와 allocation identity를 주문 dispatcher가 소비한다. 최신 전역 stamp를 임의 ADD에 붙이지 않는다. 다른 부모는 Q+I를 유지한다. 같은 부모의 active REDUCE가 있으면 증가를 보류하며 full-close/nullable R을 0으로 취급하지 않는다. allocation 0은 Q+I target을 기록하되 ADD 승인을 반환하지 않는다. 반환 decision_at은 발행 후 actual clock이고 그 cutoff에서 동일 target의 가시성을 재확인한다.

## 현재 추가 통합 API — read-only continuation

```python
from auto_trade.infra.exposure_targets import order_target_denial

reason = order_target_denial(connection, client_order_id=client_order_id, decision_at=now)
```

`infra/exposure_targets.py:570`의 반환은 `str | None`이다. 실제 ApprovedOrder를 재구성하지 않고 기존 target binding·approval digest·order facts·projection·reservation을 읽는다. 새 binding·승인·예약·clock·DB schema를 기록하지 않는다. 연결은 `sqlite3.Row`를 사용하며 기존 transaction이 있으면 그대로 읽고, 없으면 일관된 read transaction을 열었다가 종료한다. `mode=ro/query_only`에서도 실행되고 `total_changes=0`이다.

- 최신 lead 배선: fresh prepare에서 원래 **전체 승인 수량**으로 `bind_order_target(..., replay=True)`을 호출한다. claim은 `order_target_denial`로 이미 준비된 전체 잔량을 읽는다(새 target에 legacy 주문을 소급 결속하지 않음). resume/reverify/passive accept/새 taker fill도 해당 API가 새 source/transition을 쓰기 전에 같은 read-only helper를 사용한다. by-client 함수는 prepare보다 먼저 호출하지 않는다.
- target 기록이 전혀 없는 legacy DB는 None. target이 한 번이라도 발행됐으면 binding 누락, 새로운 revision, 미래·미봉인 head는 거절 사유다. 최신 target으로 자동 재결속하지 않는다. REDUCE/PROTECT는 적용 대상에서 제외한다.
- working partial은 현재 물리 Q + 현재 executable residual I를 정확히 한 번 합한다. 원래 full q를 다시 더하지 않는다. cancel_pending/release_pending의 잔량은 확정 전 유지하며 terminal 뒤에는 실제 체결 Q만 남는다.
- 같은 allocation에서 **새로 준비된 주문들의 실제 fill 원장**으로 수량·평단·position version 증가(고유 fill마다 +1)를 모두 설명할 수 있으면 잔량 유지를 허용한다. projection 누적량·평균가·fill visibility도 대조한다. shared portfolio/kill version과 외부 주문·예약 book은 exact 유지한다. 외부 체결/감축, 원인 불명의 version 변경은 fresh allocation/취소 재평가가 필요하다. cash budget·expiry·execution authorization은 기존 독립 검사를 계속 통과해야 한다.
- 거절은 신규 위험 증가 보류/취소 제안용이다. **이미 accepted인 maker의 late fill 사실 기록에는 적용하지 않는다.** 실제 maker accept→half fill→target revision 변경→late fill이 원장에 남는 반례를 실행했다.

ADD dispatcher는 `:446`에서 target의 실제 parent row·side·version을 추가 검증한다. 현 `build_add_approved_order`는 `parent_client_order_id=None`을 생산하므로 필수화하지 않는다. scenario/parent leg로 만든 기존 canonical id가 recorded target의 physical reference와 같아야 하며, optional parent client가 제공되면 그 주문도 같은 실제 부모의 ENTRY/ADD여야 한다.

Bootstrap 현재 파일에서 lead의 `ExposureTargetsStore(main_db, clock=exchange_clock.now)` 및 `exposure_policy_version="joint-allocation-exposure-v1"` 주입을 확인했다. RiskLimits에 policy_version이 있다는 가정은 사용하지 않는다. store는 매 호출 연결을 닫으므로 **close() 불필요**. `_assert_runtime_visible` 이름·계약은 lead의 campaign 소비를 위해 그대로 유지한다.

Gate는 최종 publish의 최초 book capture 전 및 각 quote GET **후** actual `store.clock()`을 읽어 asof를 올린다. 실제 BookTickerQuote의 event_time을 local receipt로 사용하지 않는다. final valuation 뒤 재capture에서 book 일치도 확인하며, 이후 실제 source-write clock이 그 knowledge time보다 작으면 발행을 거부한다.

`_book`의 active order 행은 이제 `p.close_position`도 저장한다. `_owners`는 Q/I만 소유하므로 R을 체결 전 Q에서 빼지 않는다. `test_actual_full_close_book_preserves_dynamic_r_and_does_not_subtract_inventory`는 실제 full-close REDUCE prepare를 실행하고, full-close R=동일 부모의 현재 Q를 기존 pure reconcile에 전달하면 추가 축소량 0임을 확인한다. **현재 실제 producer/schema에서는 requested_quantity가 숫자**이며, nullable read-model 표현도 별도로 검증했다. `None→0` 변환은 금지; 일반 nullable R의 unknown 처리는 Desk 오너의 helper가 소유한다.

## C1·REFUTE 결과

| 판정 | 근거/처리 |
|---|---|
| C1 차단 확인 | `publish :291–292`가 **실제 source-write clock**을 write transaction 안에서 HWM에 기록한 뒤 source INSERT와 함께 commit. event timestamp와 MAX한 값을 clock으로 사용하지 않으며 clock<asof는 거부. `:310`의 별도 실제 seal이 같은 durable HWM을 재검사 |
| C1 회귀 | `test_exposure_targets.py:192`: t+100 source commit→t+50 seal 실패→reopen t+60 successor 거부(행 증가 없음)→t+101 새 successor 가시화. latest가 이전 가시 row를 반환해도 source-write HWM=t+100 유지 |
| no-op 유지 | `test_exposure_targets.py:223`: 동일 sealed retry의 clock 호출 0, connection.total_changes=0, receipt와 HWM 동일. 두 tx 사이 다른 동일 publisher가 seal했을 때도 원래 receipt 유지 |
| 시간 조회/claim | latest는 cutoff 내 최신 eligible 행. claim은 더 새로운 미래·미봉인 target이 있으면 이전 target fallback을 거부하며 사유를 명시. current runtime projection도 unsealed/future evidence·물리 source HWM 검사를 통과해야 함 |
| 독립 REFUTE accepted/fixed | Harvey 1개 read-only 검수의 부분체결→취소 뒤 release_pending 정리 시차와 물리 부모 intent 미결속을 보완. 해당 검수자는 종료/닫음. 현재 관련 회귀 통과 |

최신 실행(2026-09-12, tmp fixtures만; 종전 C1 168개 집합 확장):

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_exposure_targets.py tests/auto_trade/app/test_opportunity_gate_exposure.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/risk/test_exposure_target.py tests/auto_trade/risk/test_joint_allocation.py tests/auto_trade/risk/test_management_intent.py tests/auto_trade/app/test_shadow_e2e_smoke.py --basetemp .tmp/dx05_management_gate_final --tb=short
# 257 passed in 9.06s
.venv/Scripts/python.exe -B scripts/diagnostics/ast_safety_check.py --paths 00_auto_trade/src/auto_trade/app/opportunity_gate.py 00_auto_trade/src/auto_trade/infra/exposure_targets.py --json
# scanned_files=2, critical_count=0, warning_count=0
```

`git diff --check`도 통과했다(CRLF 안내만). `_allocate`의 확장은 관리 후보의 risk-unit 입력이며 ENTRY 기본 계산식은 그대로다. 신규 ENTRY gate 테스트는 실제 candidate/feasibility/solve/arbiter/publish를 실행하며 초기 dispatcher envelope와 ADD 경계 envelope는 fixture이다. 추가 관리 callback 테스트는 **실제 공동 solve 1회→기존 evaluate_management_intent min-combine→실제 build_add_approved_order→dispatcher**를 실행한다(`test_opportunity_gate_exposure.py:211`); seeded tmp 부모 사용, 운영 ADD 전체 실행 증거와 구분한다. 추가 working helper 검증은 실제 RiskApproval→ApprovedOrder→EffectStore prepare/claim→passive accept→record_execution을 사용한다(`test_exposure_targets.py:368/437`). version·qty·평단·위조 intent·reservation·unsealed fill·campaign 변경 반증도 포함한다. 실제 BookTickerQuote post-GET cutoff/clock 역행 검증은 `test_opportunity_gate_exposure.py:138/166`이다. 최신 shadow e2e는 lead bootstrap 주입이 존재하는 checkout에서 통과했다. 관리 callback의 runtime 배선 검증은 Bacon/lead 후속이며 준비된 callback을 이 문서로 인계한다. 이번 확장에 신규 에이전트/독립 모델을 실행하지 않았다(cap/RAM 제약); 실행한 반증은 작성자 테스트다. 현 검증집합 실패 0개.
