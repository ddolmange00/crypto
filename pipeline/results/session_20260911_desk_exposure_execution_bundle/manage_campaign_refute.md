**DX06 real campaign batch / journal / dispatch — 원 REFUTE 전체 인계**

기록 기준: 2026-09-13 01:09 KST 소스 재독. 이후 병렬 변경은 이 보고의 판정을 자동 갱신하지 않습니다.

최신 인계: lead가 dispatcher의 blanket pending.plan.directive guard를 제거한 것을 실파일에서 확인했습니다. K는 exposure_targets.py의 same-batch second prepare 및 settled taker partial R=0 보완을 배정받았습니다. 이 문서는 원 finding을 보존하고 수정 확인과 재검증 완료를 구분합니다.

검수자: Codex 주 에이전트 + 기존 Fermat(인과성/재시작), Copernicus(다부모/취소/보호/수량). **동일 모델 계열의 별도 맥락 검수이며 모델 독립 검수가 아닙니다.** 주 에이전트는 자식 finding을 실코드와 작은 메모리 probe로 대조했습니다.

범위: app/manage_execution.py, app/bootstrap.py의 실제 campaign allocator → journal capture/commit/recover → 기존 effect dispatch 연결과 근접 producer/consumer. 운영 DB open, 외부 API, runtime/collector, replay, 로컬 LLM, S12 변경, 프로세스 정지를 하지 않았습니다. 원 검수 중 코드/테스트/보고파일 쓰기 0회였으며, 이번 대표님 지시로 이 보고파일만 신규 작성합니다. 이후 코딩 재배정은 아직 착수하지 않았습니다.

원 검수 결과: accepted 미해결 6개 finding(A1~A6; A2는 두 반례), uncertain 2개(U1~U2). 아래 수정 현황 때문에 현재 열린 건수와 원 검수 당시 건수는 같지 않습니다. 검사 범위에서 추가 확정 인과성 S0는 없습니다. 반증 미확인은 안전 완성/전체 통합 통과를 뜻하지 않습니다.

**판정·현재 소유자 요약**

| ID | 원 판정 | 현재 보완 상태 | 현재 보완 소유자 |
|---|---|---|---|
| A1 | accepted S1: 기존 보호 directive가 campaign P1 청산 차단 | blanket guard 제거 실파일 확인; 원 반례에 대한 수정 후 실행 검증은 이 검수에서 미수행 | lead — app/manage_execution.py |
| A2a | accepted S1: DENIED+PREPARED가 pending R 잔존 | _book의 denied/terminal 제외 실파일 확인; lead 반례/테스트 진행 통보, 결과 미확인 | lead 수정분 보존, 현재 exposure_targets 소유 K |
| A2b | accepted S1: 정산 taker 부분체결이 pending R 잔존 | 현재 필터만으로는 해결되지 않음; K 배정 | K — exposure_targets.py 및 전용 테스트 |
| A3 | accepted S1: 첫 ADD 체결 뒤 같은 batch의 두 번째 prepare 거부 | 원본 book 완전 비교 현재 남음; K 배정 | K — exposure_targets.py 및 전용 테스트 |
| A4 | accepted S2: 마지막 청산 뒤 terminal FLAT journal 누락 | lead 가설 채택, 기존 journal terminal 입력 확장 제안; 미구현 판정은 조사 경로에 한정 | lead 통합 조정; app/manage+journal 후속 재배정 예정 |
| A5 | accepted S2: campaign rebalance lot/비용 floor 미전달 | capture 기본 0 및 runner floor 우회 현재 남음 | lead 계약/통합 조정; 세부 코딩 배정 대기 |
| A6 | accepted S2: 취소마다 전체 execution trace 읽기 | 현재 전체 읽기 후 order ID 필터 | lead app/effect 경계 조정; 세부 코딩 배정 대기 |
| U1 | uncertain: 미실행 ADD 재시작 소실 | 최초 S1 제안에서 계약 판정으로 변경; 현 테스트가 소실을 의도적으로 기대 | lead — 재시작/근거 소비 계약 결정 |
| U2 | uncertain: 긴급 flatten과 Q−R requested quantity 의미 차이 | 초과 청산 실증 없음; 긴급 close_position 계약과 구분 필요 | lead — manage 순수층/실행 계약 결정 |

**A1 — 보호 directive를 수행했다는 사실이 hard exit 수행을 증명하지 않음**

- 원 코드: 00_auto_trade/src/auto_trade/app/manage_execution.py:1809의 pending.plan.directive is not None → HOLD. 원 최초 probe 당시 같은 조건은 :1807이었습니다.
- 반례: 현재 parent version이 일치하고 정상 TightenDirective가 이미 실행된 부모에 campaign P1 FULL_EXIT가 추가로 선택됩니다. 원 dispatcher는 새 hard exit를 실행하지 않고 HOLD했습니다. stop repair/tighten은 해당 청산의 실행 증거가 아닙니다.
- 실제 재현 P5: 실제 build_tighten_directive, 실제 pure controller, 실제 _dispatch_campaign_decision을 사용하되 physical reader와 실행 port를 메모리 double로 분리했습니다. TightenDirective + P1_HARD_INVALIDATION/full_exit → execute_plan_calls=0. 전체 production run_once 통합 재현은 아닙니다.
- 현재: guard가 제거됐고 :1796의 fresh parent 부재/version 불일치 방어는 유지됩니다. :1809에는 앞선 체결과 tighten/repair를 구분하는 설명이 들어왔습니다. **수정 확인이며 수정 후 테스트 PASS 판정은 아닙니다.**
- 관련 현재 테스트: tests/auto_trade/app/test_manage_campaign_execution.py::test_actual_protection_repair_precedes_campaign_allocation_even_if_evidence_fails (:321). 보호 선행 검사이며, tighten 후 새 campaign P1을 검사하는 원 반례와는 다릅니다.
- 남은 검증: tighten/repair 뒤 P1을 실제 기존 청산 경로로 전달하고, 이미 성공한 full/partial fill은 새 물리 parent/Q/version 검사로 중복 집행하지 않는 두 반대 사례.

**A2 — projection 비종결 상태와 실행 가능한 I/R는 같은 뜻이 아님**

- 생산자: 00_auto_trade/src/auto_trade/infra/exposure_targets.py:114의 _book, :128의 projection 상태 필터.
- 소비자: 00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:1268에서 requested_quantity−cumulative_filled_quantity를 pending으로 해석합니다. 원 probe 당시 :1267이었습니다.
- A2a 반례: 신규 ordinary campaign partial을 취소하여 outbox/approval DENIED로 봉인해도 projection PREPARED는 그대로입니다. 원 _book은 R60을 계속 읽었습니다. 다음 capture/취소에서도 사라지지 않는 잔량입니다.
- A2a 현재: _book :129에 o.state NOT IN ('denied','terminal')가 추가됐습니다. lead가 실제 원문 및 반례 착수를 확인했고, 주 에이전트도 소스 반영을 읽었습니다. **수정 후 probe/pytest를 이 검수에서 실행하지 않았습니다.**
- A2b 반례: Q100에서 REDUCE60의 taker fill20이 기록되어 Q80이 되었고 그 단발 partial은 정산됐습니다. 새 T80에 R40을 붙이면 controller는 cancel_resting을 제안합니다. 실제로 더 체결될 resting R가 없는 경우입니다.
- 반대 계약: 00_auto_trade/src/auto_trade/infra/effect_store.py:576, :591, :601의 _PENDING_EXIT_SCHEMA는 READY/CLAIMED + PARTIALLY_FILLED를 exit_partially_settled/in_flight=False로 선언합니다. UNKNOWN_RECONCILE 조합은 in_flight=True입니다. app/manage_execution.py의 _market_reduce는 PREPARED에서만 fill하고 PARTIALLY_FILLED는 partial로 반환합니다.
- 실제 재현 P1/P2: 메모리 SQLite에서 실제 _book SQL, 실제 _PENDING_EXIT_SCHEMA 및 pure controller 사용. 원 probe는 effect prepare/fill/abandon 전체를 실행하지 않고 해당 물리 projection 행을 fixture로 구성했습니다. 따라서 SQL/소비 경계 재현과 실제 주문 생애 통합은 구분합니다.
- 현재 소유: A2b K. PARTIALLY_FILLED 전체를 제외하면 안 됩니다. accepted maker 잔량, cancel_pending, unknown_reconcile는 실제 실행/정산 증명 전 남겨야 하고 _assert_runtime_visible의 future/unsealed 거부도 보존해야 합니다.
- 관련 현재 테스트: tests/auto_trade/app/test_manage_campaign_execution.py::test_new_target_cancels_only_actual_unfilled_ordinary_campaign_reduce (:499), ::test_campaign_cancel_cannot_take_ownership_of_other_or_changed_reductions (:522). 취소 후 새 book/journal의 executable R=0과 settled taker/accepted maker 반대 사례를 확인해야 합니다. 이 신규 테스트의 현재 실행 결과는 본 검수에서 미확인입니다.

**A3 — 같은 batch 첫 체결을 외부 book drift로 취급하는 prepare 비교**

- 순차 실행: 00_auto_trade/src/auto_trade/app/manage_execution.py:1758 이후 dispatch loop는 부모별 _execute_add의 prepare→claim→fill을 순차 수행합니다.
- 거부 지점: 00_auto_trade/src/auto_trade/infra/exposure_targets.py:409의 without_prepared(book) != without_prepared(original). 원 probe 당시 :408이었습니다. 자기 batch 주문/예약은 비교에서 제외하지만 자기 체결로 변한 position 수량·평균가·version은 그대로 비교합니다.
- 반례: 두 부모 Q0.4, 각각 T0.5, 같은 binding. 첫 부모 bound ADD0.1 체결 후 다음 부모 prepare가 도달하면 source book changed; fresh allocation required로 거부됩니다.
- 실제 재현 P3: 같은 메모리 SQLite target/claim에서 두 번째 claim은 첫 체결 전 허용됩니다. 첫 bound 주문의 projection과 부모 수량/version을 체결 후 fixture로 바꾼 뒤에는 정확한 위 사유로 거부됩니다. 실제 fill writer/전체 app를 실행한 증거는 아닙니다.
- 반대 가드: 같은 파일 :558의 _assert_working_book은 자기 batch 실제 fill 수량·평균가·version·receipt를 엄밀히 증명하지만 호출은 :660 continuation 경로입니다. 임의 drift 허용/새 allocation 위장 없이 이 기존 계약과 prepare의 관계를 보완해야 합니다.
- 관련 테스트: tests/auto_trade/app/test_management_allocation_batch.py::test_two_requests_feed_exact_risk_bindings_and_sequential_parent_claims (:287). 두 order binding을 생성하지만 사이에 실제 체결을 수행하지 않으므로 원 반례를 반증하지 않습니다.
- 현재 소유 K. 필요한 영구 반례는 첫 부모 실제 fill 후 두 번째 부모 정상 prepare와, 무관한 fill/version/authority 변경은 계속 거부하는 반대 사례입니다.

**A4 — terminal FLAT 기록의 생산 경로가 끊김**

- lead self-review 가설을 소스 대조 후 accepted로 채택했습니다.
- 00_auto_trade/src/auto_trade/app/opportunity_gate.py:1039는 physical owner/request가 없어 rows가 비면 target을 만들지 않습니다. app/manage_execution.py:1708은 batch.targets=None이면 journal 전에 반환하며, 다음 tick은 :1596의 무포지션 early return에 들어갑니다.
- 마지막 parent가 정상 FULL로 닫히면 이전 campaign journal state는 남습니다. 다른 campaign이 열려 있어도 닫힌 root는 새 target 목록에서 빠집니다. actual fill ledger/UI에서 flat을 파생할 수 있다는 사실은 journal terminal 기록 완성을 뜻하지 않습니다.
- 정적 경로 검수만 수행했습니다. terminal app integration probe는 미수행입니다. tests/auto_trade/app/test_management_allocation_batch.py::test_truly_empty_batch_is_noop_with_no_fake_binding (:189)는 빈 allocator의 합법 동작을 검사하며 terminal journal을 검사하지 않습니다.
- 제안: 별도 state writer를 만들지 않고 기존 CampaignManagementJournal의 capture/commit에 terminal 입력 변형을 추가합니다. 동일 SQLite snapshot의 canonical root와 실제 sealed Q=I=R=0을 증명하고, 같은 root revision/input digest CAS로 빈 decisions와 FLAT을 기록합니다. 가짜 zero target/portfolio version을 만들지 않습니다. 종료 후보 root가 무포지션 early return에서도 회수돼야 합니다.
- 물리 FLAT과 economics/funding 완료 및 다음 root 승인 시각은 별도 계약입니다. terminal 기록 때문에 B/L/root succession을 초기화하거나 funding_complete를 발명하지 않습니다.
- 현재 lead 통합 조정. app/manage+journal 순수층 보완 재배정 예정이라는 지시이며, 이 보고 작성자가 새 코드 작업을 시작한 상태는 아닙니다.

**A5 — 절대 target의 lot/비용 floor 전달 누락**

- 00_auto_trade/src/auto_trade/app/manage_execution.py:1736의 capture 호출에는 rebalance_floor_notional_usdt가 없습니다. infra/trade_campaign_ledger.py:1349의 기본값은 0입니다.
- app/manage_execution.py:3753은 campaign partial을 기존 fraction-of-residual runner floor에서 제외합니다. 절대 target 변경에 옛 episode floor를 씌우면 정상 후속 축소까지 막으므로, 이 우회 자체를 오류로 판정하지 않았습니다.
- 실제 재현 P6: Q100/T99.999/valuation5의 pure 입력은 floor0에서 quantity 약0.001 partial을 제안합니다. 같은 입력에 notional floor1을 주면 제안이 없습니다. 전체 venue quantization/실제 주문 probe는 미수행입니다.
- 관련 테스트: tests/auto_trade/app/test_manage_campaign_execution.py::test_campaign_absolute_reduce_then_smaller_target_preserves_stop_continuity (:375)는 60%→30% 절대 목표와 보호 연속성을 검사합니다. 미소 변화의 비용/lot floor assertion은 다른 검증입니다.
- 후속은 기존 lot/측정 비용 정책으로 floor를 전달하고 journal 입력에 보존하는 계약입니다. 임의 숫자 추가, P0/P1 긴급 청산 차단 또는 옛 runner floor 복원은 제안하지 않습니다. lead가 정책/소유를 조정합니다.

**A6 — 취소 수 × 전체 execution history 비용**

- 00_auto_trade/src/auto_trade/app/manage_execution.py:1777은 주문마다 read_execution_traces(as_of=now) 전체 결과를 받아 client_order_id를 필터링합니다.
- infra/effect_store.py:11145 reader는 전체 execution_order_facts, shadow_account_fills 및 관련 revision/transition을 읽습니다. 주문 수가 적어도 누적 history에 비례하는 작업을 취소마다 반복합니다.
- 정적 SQL/호출 경로 검수입니다. RAM 제약상 대규모 DB/성능 측정은 실행하지 않았고 지연 수치는 주장하지 않습니다.
- 같은 소유/가시성 검증을 유지한 exact order ID 조회가 필요합니다. 현재 lead의 app/effect 경계 조정 범위이며 effect_store를 이 작성자가 수정하지 않습니다.

**U1 — 동일 근거의 미실행 ADD 재시작 소실: uncertain 계약 항목**

- 최초 자식/주 검수에서 S1 liveness로 제안했으나, 실제 integration test의 의도를 읽은 뒤 uncertain으로 변경했습니다. 인과성 위반 또는 예산 재활용으로 단정하지 않습니다.
- app/manage_execution.py의 allocator는 새 target revision을 발행한 후 recover 반환 결정을 사용하지 않고 새 capture를 합니다. plans.available_at도 새 입력 JSON을 만듭니다. infra/trade_campaign_ledger.py:1470은 이전 consumed evidence를 view에 전달하고 manage/lifecycle.py:504는 같은 evidence의 새 ADD를 막습니다.
- 반례/관찰: ADD를 commit하고 dispatch 전 중단, outbox/fill 없음, 같은 시장 근거 E·미소비 rung으로 재시작하면 새 ADD가 없습니다. P4는 실제 pure controller와 변경된 target revision/last_evidence를 사용한 메모리 재현입니다. journal/app 전체 crash를 그 probe에서 실행하지는 않았습니다.
- 기존 테스트: tests/auto_trade/app/test_manage_campaign_execution.py::test_new_receipt_same_market_content_cannot_renew_unfilled_campaign_add (:229)는 실제 fixture crash 이후 added=0, 빈 새 decisions를 기대하고 실제 새 mark가 생길 때만 added=1을 기대합니다. 원 검수에서 테스트 assertion은 읽었지만 실행하지 않았습니다.
- lead 결정 사항: 새 근거 없이 ADD 기회를 새로 만드는 것과, 미실행 원결정을 현재 target/risk/effect 상태 재검증 후 재개하는 것을 구분할지 결정합니다. 과거 journal receipt 자체는 오늘의 dispatch 권한이 아닙니다.

**U2 — 긴급 flatten의 full-close 의미와 Q−R 요청량: uncertain**

- manage/lifecycle.py:419는 hard close의 requested_quantity를 max(0,Q−R)로 기록합니다. manage/intent.py의 _assemble_flatten (:685 부근, build_flatten_directive :716)는 실제 open quantity와 close_position=True를 사용합니다. dispatcher는 일반 partial의 geometry와 달리 full close에 campaign requested_quantity를 수량 승인으로 사용하지 않습니다.
- 예: Q100/R100에서 pure 요청량은0이어도 FULL_EXIT action일 수 있습니다. 긴급 close_position이 실제 전재고를 닫는 기존 계약과, 일반 pending 차감 계약 사이의 의미를 확인해야 합니다.
- 실제 초과 청산/중복 경제효과를 재현하지 않았습니다. 기존 full-close residual/fill 가드를 우회했다고 주장하지 않습니다. lead 순수층/실행 계약 검토 항목입니다.

**Rejected / 수정 확인 / 검증 한계**

| ID | 판정과 근거 | 소유/검증 |
|---|---|---|
| R1 | all-root commit 전 dispatch 문제는 lead가 수정. 현재 app/manage_execution.py:1758 이후에서 선택 기록을 모은 뒤 실행하고 ADD를 후순위 정렬 | lead 수정 실파일 확인; 이 audit에서 별도 미해결 finding으로 중복 계상하지 않음 |
| R2 | joint에 옛 tick을 현재 physical portfolio.as_of로 전달하던 부분은 lead 수정. :1688 post-protect 실제 clock, :1703~1705 동일 allocation_at을 portfolio/gate에 전달 | lead 수정 실파일 확인. risk/portfolio_reducer.py:290의 LIVE-PAPER current truth와 app/snapshot_registry.py:72의 freshness 계약 대조; mark event time 보존. 수정 후 테스트 재실행 없음 |
| R3 | 새 reduce cancel이 정상/P0/P1/protect 소유권을 임의 탈취한다는 가설은 검토 범위에서 rejected | infra/trade_campaign_ledger.py:1601 최신 raw journal/seal/exact order-request/target/parent/source 검사, effect_store.py:5846 같은 TX에서 검증 후 READY/CLAIMED+PREPARED+fill0+non-full-close만 봉인. A2 실행 잔량 문제는 별개 |
| R4 | stale parent version을 journal이 그대로 승인한다는 가설은 rejected | ledger:1377가 normal plan parent version drift 거부. 정상 partial 뒤 원 plan version이 남으면 해당 cycle campaign 처리가 진행되지 않는 한계는 사실이며, 새 version을 꾸며 통과시키지 않음 |
| R5 | 확인한 TYPE_CHECKING/future annotation을 runtime 미정의/duplicate로 해석한 경고는 rejected 오탐 | ledger:7 future annotations, :20 TYPE_CHECKING, capture/commit 내부 local imports 직접 확인. 메모리 probe에서 실제 모듈 import 성공. AST의 보고된 3 Critical/16 Warning 전체를 별도 재실행·전량 분류한 것은 아님 |
| R6 | fresh ADD가 campaign quantity cap을 무시한다는 일반 가설은 rejected | app/manage_execution.py:6708은 nonfinite/nonpositive 또는 승인 quantity>cap를 campaign_target_quantity_changed로 거부. 승인 수량을 앱이 수동 축소하지 않음. 모든 resume 조합에 대한 신규 실행 증명은 아님 |

보호 선행/partial 잔량 재보호/late accepted-maker fill 기록 가드는 소스에서 확인했습니다. 새 reduction/취소가 위험 증가 경로를 우회할 수 있다는 확정 반례는 얻지 못했습니다. 이것은 전체 시스템 안전 완성 판정이 아닙니다. opposite/hedge 실행은 구현·검증됐다고 판정하지 않았고 새로운 hedge 실행도 만들지 않았습니다.

**원 probe 위치·명령·출력 — 디스크 파일이 없었던 증거의 보존**

원 두 probe는 이 대화의 functions.exec → tools.exec_command에서 PowerShell here-string을 stdin으로 전달했습니다. 원 명령 형태는 아래와 같고, stdin 원문은 각 tool call에 남아 있습니다. 운영 DB 대신 sqlite3.connect(':memory:') 또는 메모리 double만 사용했습니다. 독립 pytest 파일로 저장하지 않았습니다.

~~~powershell
@'
# original Python stdin is in the conversation tool call identified below
'@ | .venv/Scripts/python.exe -B -
~~~

| 식별자 | 원 위치 | 실제 실행/범위 |
|---|---|---|
| P1~P4 | 이 대화 exec_command 결과 chunk_id=59f3b9, exit_code=0, wall_time_seconds=1.8664517 | 실제 _book SQL/상태표/validate_target_claim/pure controller. SQLite 메모리 fixture의 행 변경은 실제 fill writer가 아닌 경계 입력 구성 |
| P5~P6 | 이 대화 exec_command 결과 chunk_id=021312, exit_code=0, wall_time_seconds=2.4253546 | 실제 TightenDirective builder/pure controller/dispatcher, physical+execute port doubles. floor pure 반대 입력 |

위 chunk_id는 대화 실행 기록 식별자이며 로컬 파일 경로가 아닙니다. 이 보고가 해당 결과를 파일로 처음 보존합니다. 아래 출력은 **보완 전 원 실행 출력**입니다. A1/A2a 수정 후에도 같은 실패가 재현된다는 의미가 아닙니다.

~~~text
PARTIAL_SETTLED: exit_partially_settled in_flight= False book_R= 40 controller= ['cancel_resting']
DENIED_PREPARED: book_still_contains_order= r R= 60.0
SECOND_PARENT: before_fill=allowed, after_own_bound_fill= exposure source book changed; fresh allocation required
UNEXECUTED_COMMIT_SAME_SOURCE: first=add_partial, successor_decisions=0, physical_unchanged=True
PROBE: 4 boundary assertions passed; in-memory SQLite only; no runtime/store files touched

PRIORITY: TightenDirective + campaign P1_HARD_INVALIDATION full_exit => HOLD; execute_plan_calls= 0
FLOOR: default0_partial_quantity= 0.0009999999999990906 explicit_floor1_decisions= 0
PROBE: 2 boundary assertions passed; pure/dispatcher in-memory doubles only; no files/DBs touched
~~~

여기서 assertions passed는 **반례의 관찰 assertion 성공**입니다. 제품 회귀 테스트 6 passed 또는 결함 수정 완료를 뜻하지 않습니다. 해당 probe를 현재 수정 소스에 재실행하지 않았습니다. 보존된 재현 절차와 실제 함수/테스트 fixture 이름은 A1~A5 본문을 참조하십시오.

**이전 late-funding root — accepted S1 → 수정·검증 완료**

- 원인: zero-cash funding_complete 변경에 새 cash event가 없을 때 현재 완료 flag만으로 root 완료를 판단하여 실제 economics receipt 전 setup도 새 root로 승인했습니다.
- 보완: 00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:215의 _completed_root_proof.closed_at에 exact sealed economics revision 또는 처음부터 완료된 base fill receipt를 포함했습니다. 현재 :305, :313, :329의 funding_proofs/closed_at 결속을 보존합니다.
- 실제 oracle: 청산 T+2, no-cash funding 완료 receipt T+6. 수정 전 T+3/T+6 setup도 새 root였고 2 failed/1 passed. 수정 후 T+3/T+6은 기존 B/L 유지, T+7만 새 root, proof.closed_at=T+6. 기존 현금 두 행 불변.
- 전용 테스트: tests/auto_trade/infra/test_campaign_management_root_receipt.py::test_root_setup_must_follow_zero_cash_funding_completion_receipt (:145), ::test_missing_unsealed_future_or_incomplete_funding_receipt_retains_root (:187), ::test_proof_closed_time_includes_each_actual_economics_receipt_clock (:208), ::test_initially_complete_funding_uses_original_fill_receipt_without_revision (:224).
- 당시 Fermat 실행: 14 신규 receipt + 기존 root 18 = **32 passed in 9.49s**. 이번 readonly audit에서 재실행하지 않았습니다.
- 원 영구 증거: pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_results.md:168(원인/보완), :172(실행 명령), :178(32pass 결과). 같은 파일 :99/:176의 journal+target 96 passed in 21.83s는 이전 Copernicus 실행이며 이번 app audit 통과 수치가 아닙니다.

~~~powershell
python -B -m pytest -o addopts='' -q --tb=short -s -p no:cacheprovider tests/auto_trade/infra/test_campaign_management_root_receipt.py tests/auto_trade/infra/test_campaign_root_lifecycle.py
# prior run: 32 passed in 9.49s
~~~

**인계 경계**

이 보고 착지로 원 REFUTE 기록을 인계합니다. K의 exposure_targets.py 소유권에 진입하지 않습니다. lead의 app/manage_execution.py, effect_store.py, ledger 및 tests 변경을 덮어쓰지 않습니다. 후속 lead/manage+journal 순수층 보완은 별도 재배정된 범위·API를 받은 뒤 시작합니다. 이 문서의 accepted는 원 결함 채택, 수정 확인은 실파일 확인, 테스트 완료는 명시된 실제 실행 결과만을 뜻합니다.
