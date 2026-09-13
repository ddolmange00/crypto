대표님, **U3c는 착륙 보류입니다. S0 1건, S1 1건, S2 2건을 확인했습니다.** 기준은 `0bea3831` + 현재 미커밋 diff입니다.

1. **S0 — ACCEPTED: 재시작 후 재검증이 durable 시각 하한을 무시해 체결을 검열합니다.**  
   [entry_execution.py:2562](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2562), [하한 선택:2597](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2597)  
   실제 메모리 저장소·새 pipeline·실제 `CoherentSnapshotRegistry`로 재현했습니다.
   - `T+60s` 정상 검증 → durable refresh=`T+60s`.
   - 시계 역행 후 재시작. `T+55s` 정상 검증 → SQL은 후퇴를 거부하지만 **로컬 캐시는 55로 덮어씁니다.**
   - `T+56s` RANGE 반전 → 로컬 값이 있으므로 durable 60을 읽지 않고 **cancel cutoff=56**을 기록합니다.
   - 재시작 전에 발생했고 늦게 도착한 `T+58s` 체결을 실제 `advance_passive_fill`에 넣으면 **체결량 0**입니다. durable 하한 60을 적용한 대조군은 **0.4**입니다.

   같은 프로세스의 역행은 `RuntimeTicks._monotonic_now`가 막습니다. 그러나 그 하한은 재시작 시 초기화됩니다. **로컬 값·durable 값의 최댓값을 유지해야 합니다.**

2. **S1 — ACCEPTED: fallback 거절과 abandon→resolve 크래시를 결합하면 사유·분류가 다시 사라집니다.**  
   [entry_execution.py:1058](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:1058), [fallback:3104](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:3104)  
   maker 만료 → premise로 fallback 거절 → effect abandon 직후 resolve 전에 예외 → 복구했습니다.

   | 경로 | 최종 leg | durable 사유 |
   |---|---|---|
   | 정상 | `RISK_DENIED` | `premise_invalidated:persistent:regime:trend->range` |
   | 크래시·복구 | **`EXPIRED`** | **`passive_expired`** |

   passive 행에는 원래 `expired`가 남습니다. 복구가 읽어야 할 거절 사유는 이미 [`effect_outbox.reason`에 저장됩니다](C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/effect_store.py:5633). 현재 복구는 그 사유를 무시합니다. worker의 두 크래시 테스트는 **maker 취소 경로만** 다뤄 이 조합을 놓칩니다.

3. **S2 — ACCEPTED: 같은 시각이면 쓰기를 건너뛴다는 설명과 달리 write lock을 매번 획득합니다.**  
   [scenario_store.py:2524](C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:2524)  
   같은 intent에 `[전진, 동일, 후퇴]` 시각을 전달하면 반환값은 `[True, False, False]`지만, SQL trace에는 **`BEGIN IMMEDIATE`/`COMMIT` 세 쌍**이 남습니다. 기존 트랜잭션에 합류하지 않고 독립 트랜잭션을 엽니다.

   정상 pending 틱에서 intent당 1회입니다. 5초 cadence이면 **READY N개당 최대 12N 행 갱신/분**이며, 중복 호출도 잠금을 추가합니다. arbiter·allocator는 위험액을 제한하며 작은 READY 개수 상한을 보장하지 않습니다. 실제 arbiter는 같은 심볼·서로 다른 thesis의 작은 양수 청구 **100개를 선택**했습니다. 실제 운영 N과 stall 발생 여부는 **미확인**입니다. 또한 이 쓰기는 main DB이고, 과거 observation snapshot 잠금 사고의 DB와는 별도입니다. 사고 재현으로 과장할 근거는 없습니다.

4. **S2 — ACCEPTED: premise 거절의 운영 카운터가 경로마다 다릅니다.**  
   [entry_execution.py:824](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:824), [terminal 반환:2809](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2809)  
   실제 fallback 거절은 leg=`RISK_DENIED`인데 report는 **`risk_denied=0, claim_denied=1`**입니다. 복구 경로는 `zero_fill=1`로도 보고합니다. `clock:validated_through_in_future`도 reason만 전달하면 `CLAIM_DENIED`가 됩니다. durable 분류와 운영 집계가 일치하지 않습니다.

A7b 각 행의 재판정입니다.

| 행 | 판정 | 독립 확인 |
|---|---|---|
| 1 — 취소 knowledge clock | 원래 반례 **REJECTED**, 수정 확인 | `tick=t`, knowledge=`t+10s`에서 cutoff=`t+10s`; `t+5s` 체결 0.4 보존. 다만 위 S0 재시작 변형은 남습니다. |
| 2 — validation availability | **REJECTED**, 수정 확인 | 실제 CAS한 미래 contract는 `t`에서 무시하고 가용시각부터 거절합니다. |
| 3 — fallback·크래시 사유 | **부분 수정** | 정상 fallback·maker 취소의 두 크래시 테스트는 통과. 결합 반례는 위 S1입니다. |
| 4 — READY 중복 청구 | **REJECTED**, 수정 확인 | 기준 `400/200`. 예약 있는 A+없는 B는 `200/0`; RELEASED·누락은 `300/100`; CONSUMED·포지션 미투영은 `400/200`. incumbent도 해당 미예약 청구만 포함합니다. 실제 arbiter의 ADD150은 수정 예산에서 선택, `300/100` 대조군에서 DEFER입니다. |
| 5 — 미래 validated_through | **REJECTED**, 수정 확인 | 전체 경로에서 `ready/filled/risk_denied=1/0/1`. |
| 6 — 실제 검증·영속화 | 원래 반례 **REJECTED**, 수정 확인 | source 없음·frame 없음에서는 refresh하지 않고 정상 검증은 별도 열에 저장합니다. 새 문제는 위 S0·S2입니다. |

**“typed mapping” 주장은 REJECTED입니다.** [분류기:435](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:435)는 여전히 `"invalidat" in reason`·`"expir" in reason`을 사용합니다. [wrapper 처리:348](C:/pt/wt_head/00_auto_trade/src/auto_trade/entry/premise.py:348)도 허용된 wrapper를 해석하는 대신 `:premise_invalidated:`를 검색합니다. 확인한 기존 비-premise 사유의 분류 변경은 발견하지 못했습니다.

미래 proof를 근거로 **새 노출을 거절하는 방향은 타당합니다.** paper-shadow에서도 kill/risk gate가 시간 인과성을 복구해 주지는 않습니다. 다만 “host-clock 역행이면 항상 취소한다”는 설명은 부정확합니다. 현재 검사는 immutable 출생 proof만 비교하며, 최신 durable refresh는 비교하지 않습니다. 운영자가 구분할 수 있도록 clock fault 사유와 함께 **출생 proof·durable refresh·decision·knowledge 시각**을 남기고 카운터를 통일해야 합니다. 현재 INFO 로그와 durable reason은 있으나 위 경로 차이가 남아 있습니다.

호환성은 확인했습니다. 이전 HEAD가 생성한 legacy intent **1,346바이트가 동일하게 왕복**했고 digest·intent ID·client order ID가 유지됐습니다. 이전 실제 스키마→migration, fresh DB, 구 코드의 migrated DB legacy-read가 통과했습니다. refresh는 `intent_json`을 변경하지 않고 CONSUMED 행을 갱신하지 않습니다. 새 `except: pass` 및 외부 주문·계정·서명 경로는 발견하지 못했습니다.

검증은 **`python -B`·메모리 SQLite로 premise 26개와 관련 테스트 15개 통과**, 두 S0 수정의 메모리 mutation 각각 검출, `git diff --check` 통과입니다. 새 lifecycle 테스트는 실제 저장소를 사용합니다. 관리 예산 테스트는 후속 단계를 중단하므로 최종 ADD 실행까지 증명하지는 않습니다.

**착륙 판정 — `feature/v2-rebuild` `c32baaab`:** 현재는 부적합합니다. 위 S0와 fallback 복구를 수정한 합성 트리에서 시간·취소·재시작 replay subset을 실행해야 합니다. manage/dashboard bundle도 직접 변경과 관리 배분 소비자가 있어 필요한 통합 검증입니다. U9-c·hot-fixes·U5·U10·Desk가 추가된 HEAD에 patch가 깨끗이 적용되는 것만으로 이를 대신할 수 없습니다. worker의 전체 mutation script 미실행 자체는 별도 차단 사유가 아닙니다. 이번 두 mutation 검출은 확인했으며, 남은 핵심은 새 반례와 합성 트리 검증입니다.

출력 경로가 전달되지 않았고 세션이 읽기 전용이므로 보고서 파일은 저장하지 못했습니다.