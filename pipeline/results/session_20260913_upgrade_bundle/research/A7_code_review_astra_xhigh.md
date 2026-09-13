대표님, **현재 U3는 착륙 보류 판정입니다. S0 1건과 S1 2건을 재현했습니다.** 검수 기준은 `0bea3831` + 현재 18개 변경 파일입니다.

1. **S0 — ACCEPTED: 미래 시장 상태로 전제를 취소합니다.**  
   [entry_execution.py:2397](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2397), [snapshot_registry.py:109](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/snapshot_registry.py:109)  
   실제 `CoherentSnapshotRegistry`에 `coherent_watermark=t`, `captured_at=t+10s`, `RANGE.entered_at=t+10s`인 정상 생성 가능한 snapshot을 게시했습니다. `current(t)`가 이를 반환했고, TREND intent의 `_premise_refusal(intent,t)`는 `premise_invalidated:persistent:regime:trend->range`를 반환했습니다. registry는 watermark만 검사하며 전제 소비자는 snapshot의 지식시각을 검사하지 않습니다. maker 취소도 전제 사유에는 지식시각 갱신을 적용하지 않아 취소를 `t`로 기록할 수 있습니다([entry_execution.py:2485](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2485)). **관측 가용시각 검증과 취소시각 결속이 필요합니다.**

2. **S1 — ACCEPTED: pending 전제 취소가 구조적 INVALIDATED로 오분류되고 영수증 사유가 유실됩니다.**  
   [entry_execution.py:2547](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2547)  
   새 사유 `premise_invalidated:persistent:regime:trend->range`가 기존 `"invalidat" in reason`에 매칭됩니다. `_abandon_zero_fill_passive`와 실제 메모리 `SqliteScenarioStore`를 연결한 probe 결과는 **`state=invalidated`, `read_leg_disposition_reasons()==()`**였습니다. fresh 경로의 `RISK_DENIED`와 다릅니다. 2554행은 새 `reason` 인자도 전달하지 않습니다. taker fallback 역시 전제 거절의 상세 사유를 버립니다([entry_execution.py:2865](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2865)). **문자열 부분검색 대신 명시적 이벤트 매핑을 사용하고 pending·fallback·복구까지 사유를 전달해야 합니다.**

3. **S1 — ACCEPTED: 이미 예약된 READY를 관리 레인에서 다시 청구합니다.**  
   [opportunity_gate.py:903](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/opportunity_gate.py:903), [opportunity_gate.py:1730](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/opportunity_gate.py:1730)  
   실제 reader는 `state=READY`만 조회합니다([scenario_store.py:2763](/C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:2763)). maker working/partial 상태에서도 intent는 READY로 남습니다.  
   재현: equity 10,000, BTC open risk 100, 같은 READY의 `PARTIALLY_CONSUMED` 예약 risk 100, READY provisional claim 200, cluster cap 400, ADD claim 50. 실제 heat·arbiter 결과:
   - 이전 관리 레인: portfolio 잔여 400 / cluster 잔여 200 → `select_one`.
   - U3: portfolio 잔여 200 / cluster 잔여 0 → `portfolio_or_capacity_conflict`.

   이는 **heat와 covariance `fixed_r`의 이중 계산 문제가 아니라, READY와 활성 예약의 모집단 중복**입니다. entry 레인의 기존 결함을 관리 레인으로 확장합니다. intent/reservation 식별자로 미예약 부분만 청구해야 합니다.

4. **S2 — ACCEPTED: 관측 불가 validation을 trigger 변경으로 판정합니다.**  
   [scenario_store.py:2409](/C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:2409), [premise.py:290](/C:/pt/wt_head/00_auto_trade/src/auto_trade/entry/premise.py:290)  
   intent가 `validation_contract_digest="contract-1"`을 가졌는데 저장된 validation JSON이 읽히지 않으면 context는 `digest=None`을 반환합니다. trigger 검사는 이를 실제 계약 변경으로 해시 비교합니다. 메모리 DB에서 malformed JSON으로 **`premise_invalidated:trigger:trigger_declaration_changed`**를 재현했습니다. 선언된 “unobserved is not breached” 계약과 다릅니다.

5. **S2 — ACCEPTED, 범위 제한: 최초 봉인과 함께 disposition을 변경할 수 있습니다.**  
   [scenario_store.py:1514](/C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:1514)  
   실제 이전 HEAD 스키마를 초기화한 후 현재 migration을 적용한 DB와 새 DB에서 결과가 동일했습니다.

   | UPDATE | 새 DB | migrated DB |
   |---|---|---|
   | 미봉인 행의 reason만 변경 | 차단 | 차단 |
   | reason 변경 + 최초 `visible_at_us` 봉인 | **허용** | **허용** |
   | 봉인 후 reason 변경 | 차단 | 차단 |

   검사한 production writer는 reason을 INSERT하며, UPDATE는 visibility만 변경합니다. 따라서 **현재 실행 경로의 reason 재작성은 발견하지 못했습니다.** 다만 봉인 불변식에는 새 열 비교가 빠져 있습니다.

나머지 질문의 판정은 다음과 같습니다.

- **(1) 음수·반복 차감 — REJECTED / 부분 ACCEPTED.** heat는 `max(0,…)`로 잘려 음수가 되지 않습니다. open risk 500 + READY claim 200이면 portfolio 잔여 `100→0`, solver 결과는 `allocation:capital_exhausted`였습니다. 정상적으로 consume된 intent는 다음 reader에서 사라지며 두 레인 간 가변 budget 누적도 없습니다. 다만 finding 3의 예약 중복은 존재합니다. 정상 만료·소비 이후까지 *영구* defer한다는 주장은 입증하지 못했습니다.

- **(2) 전제 축·시간·terminal 순서.** 기존 다른 가드가 허용한다는 조건에서, invalidation boundary 변경은 `birth`, TREND→RANGE는 `persistent`, leg band 변경은 `trigger` 거절을 재현했습니다. TRANSITION·UNKNOWN, overlay 해제, observe-only overlay 추가, label 순서 변경은 통과합니다. 동일 기하의 `input_digest` 재봉인과 blueprint version 증가도 순수 digest 검사에서는 취소됩니다. 그러나 `write_candidate`는 동일 ID 재봉인을 `replay_noop` 처리하고 기존 선언을 보존하므로 **정상 writer를 통한 재봉인 회귀는 REJECTED**입니다. blueprint version은 기존 semantic withdrawal에도 포함됩니다.  
  `validated_through`는 **비교되지 않습니다**. 하루 전·하루 뒤 값 모두 동일 조건에서 통과했습니다. 따라서 현재 값은 생성시각 metadata이며 최신 검증 증명이 아닙니다. `_intent_refusal` 내부 전제 검사는 INVALIDATED/EXPIRED 뒤에 있지만, accepted maker 복구는 먼저 체결 의무를 정산합니다. 전체 경로의 terminal 분류·사유 보존 주장은 finding 2 때문에 성립하지 않습니다.

- **(3) Byte compatibility — REJECTED: identity fork 재현 안 됨.** HEAD의 실제 serializer·idempotency 구현을 메모리에서 로드해 비교했습니다. pre-U3 canonical intent JSON **1,802바이트가 round-trip 후 동일**했습니다. premise 포함/미포함 intent의 `intent_id`, `payload_digest`, reservation group 및 재계산 digest도 동일했습니다. 새 시장 관측을 주문 식별자에 재곱하는 경로는 없습니다.

- **(5) Legacy reduction — REJECTED: 레이어 필수·동일 tick 이중 실행.** [manage_execution.py:2737](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/manage_execution.py:2737)에서 inline 실행하고, 전달된 `legacy_uncampaigned=True`로 이후 campaign batch에서 제외합니다. 중간에 레이어가 생겨도 그 tick의 판정은 유지됩니다. 이 경로는 06의 ADD/entry evaluator를 호출하는 경로가 아니라 기존 `ManagementApproval→build_reduce_order→prepare_management→claim→fill`입니다. pure builder·메모리 원장 probe에서 BTC short 0.4의 partial 0.16 / flatten 0.4 모두 **매수 방향, reduce-only**, 레이어 없이 처리됐습니다. 현재 open 수량 검사는 claim에 남아 있습니다. **전체 체결·잔고 감소 통합검증은 미실행**이며, 새 테스트도 `_execute_plan` 호출만 assertion합니다.

- **(6) Min-combine — REJECTED: 반복 scaling 증거 없음.** `max_add_quantity`는 후보 상한과 06 `proof_cushion`, origin의 `requested_quantity_cap`은 후보 상한과 lifecycle 상한, 최종 requested cap은 승인 거절 검사에 사용됩니다. 여러 clamp가 있지만 06의 `allowed_notional *= size_multiplier`는 한 번입니다. preliminary 승인 수량을 final sizing 입력으로 재사용하지 않습니다. origin cap도 실제 체결수량이 아니라 원래 campaign 선택 수량에서 복원됩니다. 실제 06 probe는 cap risk 40에서 multiplier `1→0.5`에 **수량 `2→1`, risk `40→20`**을 반환했습니다. CLAIMED 복구는 재사이징하지 않습니다.

- **(7) Deadband — zero shielding REJECTED.** `desired=0, filled=3, increase=2, reduce=3, floor=5`는 increase를 취소합니다. 작은 opposed `3/2`는 유지하며 큰 opposed `50/48`은 둘 다 취소합니다. 다만 `desired=100, filled=39, increase=62, floor=5`처럼 최종 초과가 1이어도 주문 자체가 floor보다 크면 전체 increase를 취소합니다. **이는 남아 있는 제한이며 새로 도입된 취소는 아닙니다.** positive floor production 공급자는 검색 범위에서 발견되지 않았습니다.

교차검수에서는 새 dashboard `except sqlite3.Error: pass`, premise read의 debug-only fallback을 확인했습니다. 새 None-key 충돌이나 production enum 문자열 함정은 확인하지 못했습니다. `risk/{engine,sizing,heat}.py`, `infra/kill.py`, `execute/**` 직접 diff는 0입니다. 순수 pytest는 **178 passed, 2 deselected**, `git diff --check`는 통과했습니다. 봇·운영 데이터·기존 프로세스는 조작하지 않았습니다.

**착륙 판정:** 확인한 `feature/v2-rebuild` HEAD `5f3b54eb`의 추가 변경과 U3 파일은 겹치지 않지만, 그것이 의미적 안전을 보장하지는 않습니다. 재현된 미래 관측 사용 S0 때문에 현재 상태로는 착륙시키면 안 됩니다. S0와 pending disposition·READY 예약 중복을 수정한 뒤 해당 반례 및 통합 경로를 재검증해야 합니다. 출력 경로가 전달되지 않았고 세션이 read-only이므로 검수 파일은 저장하지 못했습니다.