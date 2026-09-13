대표님, **U3b는 착륙 보류입니다. S0 2건, S1 3건, S2 1건을 재현했습니다.** 기준은 `0bea3831` + 현재 U3b diff입니다.

1. **S0 — ACCEPTED: premise 취소 요청을 판단 이전 시각으로 기록합니다.**  
   [entry_execution.py:2573](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2573)  
   실제 메모리 SQLite maker 경로에서 `tick=t`, RANGE snapshot의 `captured_at=entered_at=t`, 실행 지식시계=`t+10s`로 설정했습니다. 결과는 **`cancel_requested_at=t`**였습니다. 지식시계를 다시 읽는 분기는 declaration 사유만 포함합니다. `_premise_receipt_clock`도 지식시계를 읽지 않아 이를 고치지 못합니다. 실제 취소 결정 전 10초 구간의 체결을 cutoff 밖으로 밀어낼 수 있습니다.

2. **S0 — ACCEPTED: validation의 미래 가용시각은 여전히 무시합니다.**  
   [scenario_store.py:2470](/C:/pt/wt_head/00_auto_trade/src/auto_trade/infra/scenario_store.py:2470), [entry_execution.py:2465](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2465)  
   `contract-1` intent에 대해 실제 `apply_leg_validation`으로 `contract-2, evaluated_through=t, available_at=t+10s`를 저장했습니다. CAS는 성공했고, `_intent_refusal(intent,t)`는 **`premise_invalidated:trigger:validation_contract_changed`**를 반환했습니다. context가 cursor의 digest만 전달하면서 가용시각을 버립니다.

3. **S1 — ACCEPTED: pending 정상 경로만 수정됐고 fallback·복구는 사유와 분류를 잃습니다.**  
   [entry_execution.py:2967](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2967), [정산:2689](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2689), [복구:1011](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:1011)  
   실제 저장소와 재조립한 pipeline으로 확인했습니다.

   | 경로 | 최종 leg 상태 | 영수증 사유 |
   |---|---|---|
   | 정상 pending 취소 | `RISK_DENIED` | 원래 `premise_invalidated:persistent:…` |
   | 만료 maker의 taker fallback 거절 | **`EXPIRED`** | **`passive_expired`** |
   | cancel commit 후 abandon 전 중단·복구 | **`INVALIDATED`** | **`passive_canceled:premise_invalidated:…`** |
   | effect abandon 후 scenario resolve 전 중단·복구 | **`EXPIRED`** | **없음** |

   [분류기:411](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:411)의 premise prefix 검사는 정상 경로에서 작동하지만, 복구가 붙인 `passive_canceled:` 때문에 기존 `"invalidat" in reason` 분기로 빠집니다. 다른 기존 reason들의 분류 변경은 확인되지 않았습니다.

4. **S1 — ACCEPTED: READY 부분체결 위험을 여전히 100 과청구합니다.**  
   [opportunity_gate.py:1786](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/opportunity_gate.py:1786), [incumbent:1440](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/opportunity_gate.py:1440)  
   지정 반례의 결과는 **entry·management 모두 `300/100 → select_one`**입니다. 요구된 결과는 `400/200`입니다. 예약의 `risk_cash=100`은 이미 **잔여분**인데, `READY200−잔여예약100`을 추가 청구합니다. 체결된 100도 포지션에 계상돼 있습니다.  
   ADD50 거절 주장은 **REJECTED**지만, entry 후보150은 현재 defer하고 중복 제거 대조군에서는 선택됩니다. 같은 심볼의 READY 두 개, 비활성 예약, 누락 예약행에서는 다른 intent의 예약을 잘못 공제하는 현상은 재현되지 않았습니다.

5. **S1 — ACCEPTED: 미래 `validated_through`가 거절을 우회합니다.**  
   [premise.py:386](/C:/pt/wt_head/00_auto_trade/src/auto_trade/entry/premise.py:386)  
   `validated_through=t+1day`, 이미 관측 가능한 TREND→RANGE 반전으로 전체 메모리 pipeline을 실행했습니다. 결과는 **`filled=1, risk_denied=0, intent_errors=()`**였습니다. 반환값 `None`은 실제 소비자에게 진행 허가입니다. 현재 테스트가 이 동작을 기대하더라도 대표님의 “미래 값 거부” 요구와 다릅니다.

6. **S2 — ACCEPTED: 재검증 시각이 검증 사실을 나타내지 못합니다.**  
   [entry_execution.py:2453](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2453), [갱신:2482](/C:/pt/wt_head/00_auto_trade/src/auto_trade/app/entry_execution.py:2482)  
   source 없음·빈 registry에서도 `_premise_revalidated[intent_id]=now`가 기록됩니다. 반대로 실제 성공 검증을 `t`, `t+10s`에 수행해도 intent와 저장된 `validated_through`는 원래 시각에 머뭅니다. 갱신은 프로세스 메모리에만 존재합니다. **staleness를 제한하지 않는다는 문서화는 확인했습니다.**

수정 확인 및 기각 결과입니다.

- **A7 snapshot 반례 — REJECTED, 수정 확인:** 실제 registry가 미래 프레임을 반환해도 `t`에서는 취소하지 않고 `t+10s`에서는 취소합니다. `captured_at≤t`인 반전도 정상 거절합니다.
- **Malformed validation — REJECTED, 수정 확인:** 실제 malformed JSON은 `validation_observed=False`, 명시적 warning, 취소 없음으로 처리됩니다.
- **최초 봉인 변경 — REJECTED, 수정 확인:** 새 DB와 **실제 이전 HEAD 스키마에 migration한 DB** 모두 reason만 변경·reason+최초 봉인·봉인 후 변경을 차단했습니다.
- **호환성 — REJECTED:** A7의 pre-U3 intent **1,802바이트가 동일하게 왕복**했습니다. `payload_digest`, intent ID, reservation group 및 digest 재계산도 동일합니다.
- **관측성:** dashboard의 표 부재·잘못된 스키마가 사유 문자열로 노출됩니다. premise read는 warning입니다. 새 `except: pass`와 새 외부 주문·계정·서명 경로는 확인되지 않았습니다.
- **검증:** 파일 쓰기 없는 premise pytest **23개 통과**, 별도 배분 테스트 함수 **7개 통과**, `git diff --check` 통과. 봉인 회귀 테스트는 해당 비교 제거를 검출합니다. 그러나 [pending 테스트:724](/C:/pt/wt_head/tests/auto_trade/app/test_entry_execution.py:724)는 abandon을 우회해 올바른 분류·사유를 직접 주입하며, [READY 테스트:489](/C:/pt/wt_head/tests/auto_trade/app/test_opportunity_gate.py:489)는 `positions=()`여서 지정 반례를 검증하지 않습니다.

**착륙 판정:** 확인한 `feature/v2-rebuild` HEAD는 `8700c587`이며 U3b 변경 파일과 겹치지 않습니다. 그러나 재현된 취소 cutoff·validation 가용시각 S0가 남아 있어 현재 상태의 착륙은 부적합합니다. 위 시점 경계와 fallback·두 crash 경계·부분체결 READY 반례를 수정한 뒤 통합 검증해야 합니다.

출력 경로가 전달되지 않았고 세션이 읽기 전용이므로, 보고서 파일은 저장하지 못했습니다.