대표님, **accepted S0 0 / S1 2 / S2 3**, 운영 도달성이 미확정인 잠재 S0 1건입니다.

- **S0 · uncertain — 마지막 floor 읽기와 취소 쓰기는 원자적이지 않습니다.** [entry_execution.py:2839](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2839), [effect_store.py:4065](C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/effect_store.py:4065). 재현: A가 cutoff=T+56을 계산 → B의 정상 재검증이 durable=T+60으로 전진 → A가 T+56을 저장합니다. 두 pipeline 모두 오류가 없었습니다. 실제 순수 tape reducer에서 T+58 체결은 cutoff=56이면 **0**, cutoff=60이면 **0.4**입니다. 다만 정상 조립의 [singleton](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/boot.py:138)과 [단일 reducer](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/ticks.py:760)가 중첩 실행을 막으므로, **운영 S0로 확정하지 않습니다.** 다중 실행자까지 보장하려면 취소 트랜잭션 내부에서 floor를 확인해야 합니다.

- **S1 · accepted — PREPARED 복구가 durable premise 사유를 버립니다.** [entry_execution.py:998](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:998). 재현: CLAIMED/PREPARED → premise 거절 → `resume_entry_or_abandon` 커밋 → scenario resolve 직전 중단 → 다음 tick. outbox에는 정확한 premise 사유가 있지만 복구 결과는 **`risk_denied=0, claim_denied=1`, leg=RISK_DENIED, reasons=[]**입니다. 이 분기도 공통 durable disposition 복구를 사용해야 합니다.

- **S1 · accepted — TTL 이후 복구에서는 reaper가 premise 거절을 EXPIRED로 바꿉니다.** [entry_execution.py:705](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:705), [scenario_store.py:3180](C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:3180). 재현: maker 만료 → premise로 fallback 거절 → abandon 커밋 후 resolve 중단 → `intent.expires_at+1초`에 복구. RELEASED reservation은 보존집합에서 빠져 **`reaped=1, ready=0`, leg=EXPIRED, reasons=[]**가 됩니다. 미완료 disposition을 복구한 뒤 reap해야 합니다.

- **S2 · accepted — 조회 실패가 영구적인 legacy 귀속 사실로 저장됩니다.** [manage_execution.py:2730](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/manage_execution.py:2730). 실제 campaigned 부모의 첫 조회가 `OperationalError`이면 `legacy_uncampaigned=True`가 전달되어 [legacy 영수증](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/manage_execution.py:1780)을 기록합니다. 이후 조회가 정상이어도 기존 영수증은 남습니다. 즉시 축소 실행 판단과 귀속 미확인 상태를 분리해야 합니다.

- **S2 · accepted — `campaign_reason`이 화면까지 전달되지 않습니다.** [crypto_reader.py:1545](C:/pt/wt_head/dashboard/crypto_reader.py:1545)에서 생성하지만 [/api/trade 변환](C:/pt/wt_head/scripts/ops/crypto_desk.py:2016)이 버립니다. `scripts/**`, `dashboard/**` 검색에서도 화면 소비자가 발견되지 않았습니다.

- **S2 · accepted — 분류표 회귀 테스트가 분류표 제거를 검출하지 못합니다.** [test_entry_execution.py:718](C:/pt/wt_head/tests/auto_trade/app/test_entry_execution.py:718). 메모리에서 `_REASON_EVENT_KINDS`를 완전히 비워도 테스트가 통과했습니다. `reservation_expired`와 `reservation_expiry_missing` → `RISK_DENIED`를 추가하면 substring 폴백과 구별됩니다.

1. **Restart floor:** 기존 반례는 수정됐습니다. A 캐시 초기화→B 전진→A 취소, 최초 durable 값 없음→후속 기록도 정상적으로 최대값을 읽었습니다. 읽은 durable=60 이후 clock만 후퇴해도 60이 유지됩니다. 마지막 읽기 이후 다른 writer가 전진하는 경우는 위 잠재 S0가 남습니다.

2. **Fallback·복구:** 제시한 만료 fallback 회귀는 통과하지만 **전체 복구 수정 주장은 기각**합니다. PREPARED와 TTL 경로가 남았습니다. 다른 후속 effect의 사유를 가져온다는 가설은 **rejected**입니다. accessor는 UNIQUE인 정확한 `client_order_id`로 조회하며 latest-intent 검색을 하지 않습니다.

3. **No-op lock:** 수정은 유효합니다. `[advance,same,retreat]`에서 `BEGIN IMMEDIATE` 1회였습니다. 읽기 직후 B가 +20을 기록하고 A가 +10을 쓰는 probe에서도 A는 `False`, durable은 +20이었습니다. **보장은 UPDATE 조건이며**, 경쟁으로 뒤늦게 no-op이 된 호출의 잠금까지 제거하지는 않습니다.

4. **Counters:** non-premise `claim_denied`의 기존 의미를 보존하는 범위 제한은 타당합니다. 다만 PREMISE의 모든 경로가 통일됐다는 주장은 위 두 S1 때문에 틀립니다.

5. **Typed mapping:** wrapper 해석은 명시적입니다. 그러나 “현재 생산 사유는 모두 표에 있다”는 주장은 틀립니다. 실제 fallback 도달 사유는 다음과 같습니다. 중괄호는 공통 접두사 생략 표기입니다.

   - `entry_fill_{reallocation_required,allocation_unreadable,allocation_unfit,crosses_approved_stop}`, `entry_risk_budget_unreadable_at_fill`, `entry_geometry_invalid_at_fill`, `entry_band_departed_at_fill`
   - `passive_{initial_cost_benchmark_unavailable,wait_loss_exceeded_budget,unknown,canceled:requested}`
   - `entry_authority_advanced`, `kill_epoch_changed`, `intent_rejected`, `intent_cancelled`, `recovered_fill_rejected:reservation_released`
   - `campaign_{runtime_not_visible,cost_unavailable,reservation_released,cost_from_future,cost_not_visible,root_unavailable,risk_unavailable,budget_exceeded}`
   - `exposure target successor is not yet eligible`, `exposure order binding missing`, `exposure target revision changed`, `exposure parent target is unknown`, `exposure current parent/campaign/side mismatch`, `exposure parent target exhausted`, `exposure recheck: <exception>`

   생산자는 entry lane, campaign ledger, exposure recheck입니다. 고정 문자열의 현재 오분류는 확인하지 못했습니다. 선언된 wrapper 처리와 **완전한 typed mapping**은 구분해야 합니다.

6. **Birth-only clock:** 제한적으로 동의합니다. 미래 durable refresh 자체는 시장 전제의 반증이 아니며, 관측 가능한 다른 축의 반증 검사는 계속 실행됩니다. birth-only 때문에 잘못된 진입이 발생하는 독립 반례는 확정하지 못했습니다. 다만 `refresh>decision`이 반드시 모든 intent에 공통인 HOST 후퇴라는 설명은 과합니다. 또한 [네 시계 로그](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2661)는 다른 refusal이 있어야 출력되어 **단독 clock retreat는 기록하지 않습니다.**

7. **Write-rate:** 단일 실행자에서 ≤12N updates/min은 맞습니다. N=100이면 평균 20 updates/s지만, **100개 개별 트랜잭션의 burst와 10초 busy timeout**까지 안전하다는 증거는 없습니다. entry·exit·kill이 reducer를 공유하므로 평균 처리량만으로 충분하지 않습니다. 저렴한 보완은 tick당 refresh 배치 1회, 짧은 별도 대기 예산, 지연·실패 계측입니다.

검증은 `python -B`, 메모리 SQLite로 수행했습니다. 순수 pytest **24개**, 지정 회귀 함수 **4개**가 통과했습니다. 네 수정에 대한 표적 mutation은 검출됐고 **분류표 삭제 mutation만 생존**했습니다. `0bea3831`과 비교한 legacy fixture는 JSON **1,346 bytes**, ID·digest가 동일했습니다. `effect_store.py`는 **+18/-0, SELECT accessor만 추가**, 지정 hard-safety 경로는 **0-line diff**, 신규 `except: pass`는 없습니다. 별도 U3c 원본과의 전체 byte 비교, replay 및 manage/dashboard bundle은 미실행입니다.

**착륙은 두 S1 보완 후를 권고합니다.** `bbe170d0`까지 U3 수정 파일의 upstream 변경은 없어 텍스트 충돌 근거는 없습니다. 그러나 “premise 재검증이 같은 materializer를 실행한다”는 설명은 현재 코드와 다릅니다. [재검증 호출](C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2626)은 저장된 선언·regime·validation만 비교하므로, U12의 새 LevelBook 구조 충돌은 premise refusal로 연결되지 않습니다. U3e에서는 관측 가능한 `held_counter_structure` 등의 반증을 노출 증가 거절로 연결해야 하며, 데이터 부족을 포함한 모든 DEFER를 일괄 거절로 바꾸면 안 됩니다. 합성 트리의 replay와 manage/dashboard 검증은 남아 있습니다.

출력 경로가 전달되지 않았고 세션이 읽기 전용이므로 파일 저장은 수행하지 않았습니다.