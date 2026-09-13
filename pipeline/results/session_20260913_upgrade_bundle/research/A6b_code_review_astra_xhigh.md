대표님, **확정된 S0 전파 경로는 없습니다. U5b와 Hot-fix 7 모두 보완이 필요합니다.** 최종 기준은 `180af2af`입니다. 검수 시작점 `85e0d677` 이후 대상 코드 변경은 없었습니다.

1. **S1 · accepted — Desk에서 시작한 봇도 BELOW_NORMAL을 상속합니다.**  
   [Desk 제어:1388](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:1388), [자동복원:2456](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:2456) → [봇 생성:786](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_ctl.py:786).  
   봇 생성 flags는 `0x08000200`으로 우선순위 지정이 없습니다. 강등된 Desk 또는 detached 자동복원 helper → ctl → 봇 경로에서 CPU 강등이 전파됩니다. 이는 [Windows의 명시적 상속 규칙](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw)입니다. **봇 생성 경계에서 우선순위를 명시해야 합니다.** 이미 실행 중인 봇을 소급 강등하지는 않습니다.

2. **S1 · accepted — 유입 전에 발생한 print가 이후 생성 물량을 소진합니다.**  
   [estimator:1197](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/liquidation_estimate.py:1197).  
   모든 OI 유입을 합산한 뒤 print의 시각을 버리고 소진합니다. 직접 재현: 가격 100, OI **11:50=1000 → 11:55=1000 → 12:00=1100**, print는 **11:54**입니다. 이후 생성된 bin을 가리키는 print만 추가해 잔존량이 **10,000 → 9,333.3333**으로 줄었습니다. 유입·감쇠·소진을 시간순으로 적용해야 합니다.

3. **S1 · accepted — 이미 소진된 bin을 미래 예측 적중으로 채점합니다.**  
   [estimator:1438](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/liquidation_estimate.py:1438), `:1458`, `:1472`.  
   A `[90,92]` gross/consumed=`100/100`, B `[94,96]`=`50/0`, 미래 print=91, ATR=2, top-k=1을 실행했습니다. 히트맵은 **`[0,50]`**인데 평가 결과는 **capture=1, precision=1, recall=1, error=0, Brier=.125**입니다. 평가도 봉인된 **잔존 분포**를 사용해야 합니다.

4. **S1 · accepted — 실패 원장은 PIT-honest하지 않으며, 평가 자체의 실제 가용 시각도 없습니다.**  
   [실패 갱신:389](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:389), [큐 조회:527](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:527), [평가 조회:571](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:571).  
   **13시 대기 1건 → 15시 실패 3회 기록 → 다시 13시 조회하면 0건**을 재현했습니다. 실패 시각을 11시로 역행시키는 호출도 허용됩니다. 마지막 행 덮어쓰기이므로 시각 필터만 추가해도 과거 실패 횟수는 복원되지 않습니다.  
   별도로, 추정치는 12시 봉인하되 **15시에 `evaluated_at=13시`인 점수를 저장하면 13시 조회에 노출**됩니다. 평가의 물리적 가용 시각 부재는 기존 잔존 결함입니다. 결정·학습 소비자로의 S0 전파는 확인하지 못했습니다.

5. **S1 · accepted 경로 / uncertain 운영 원인 — LOW I/O에서 HTTP 대기를 제한할 계약이 없습니다.**  
   [캐시 잠금:587](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:587), [timeout 폐기:763](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:763), [status:1926](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:1926).  
   생산자를 보류한 mock에서 `/api/status` 응답은 **0회**, 해제 후에야 200입니다. 전역 `_CACHE_LOCK`을 계속 잡는 구조는 아니지만, 64개 stripe의 동일 키·충돌 키는 기다립니다. 기존 결합을 우선순위 강등이 악화할 수 있습니다. **관측된 3분의 원인이 LOW I/O인지, 집계 잠금인지, HTTP 처리 시작 전 archive 초기화인지까지는 미확인**입니다.

6. **S1 · accepted, U10 이월 — Desk 읽기가 쓰기 생성자를 호출합니다.**  
   [desk_data:839](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:839), [store:179](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:179).  
   메모리 SQL trace에서 생성자만으로 **`BEGIN IMMEDIATE` 2회와 새 failure-table DDL**을 확인했습니다. 봉인 UPDATE 경로도 유지되며 생성자는 조회부 `try` 밖입니다. U5b에서 해결되지 않았습니다.

7. **S2 · accepted — 우선순위 조정 실패가 Desk 기동을 중단합니다.**  
   [win_process:83](/C:/Users/ddolm/orca/crypto/scripts/ops/win_process.py:83), [serve:2278](/C:/Users/ddolm/orca/crypto/scripts/ops/crypto_desk.py:2278).  
   `ionice()` 실패 mock에서 예외가 그대로 전파됩니다. `serve()`는 HTTP bind 전에 종료됩니다. “Never raises” 계약 위반입니다. 반면 brief의 `main()`에는 예외 처리가 있습니다.

8. **S2 · accepted, 조건부 — 200ms는 강제 상한이 아니며 백필 공정성도 보장하지 않습니다.**  
   [scan:2542](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2542), `:2560`.  
   가상 시계로 due 조회에 5초를 소비시켜도 **평가 1개를 추가 실행한 뒤** 예산을 확인합니다. 매 턴 더 오래된 추정치 22개를 공급하면 의무 66개가 상한 64개를 계속 초과합니다. 10턴 재현에서 대상 추정치의 세 지평 모두 미처리였습니다. **정상 시간순 유입에서 상한만으로 특정 지평이 영구 굶는 주장은 rejected**입니다.

요청하신 A6 반례의 재검증 결과입니다.

| 항목 | 판정과 실행 결과 |
|---|---|
| #1 수량 축 | **기존 결함 rejected.** 가격 100→110, OI 고정·감소 모두 신규 **0**. 감소분 **1,100**, 재평가 **10,000**. |
| #2 감소·print | 감소/유지 잔존량 **9,025.50655 / 9,928.05720**, 비율 **0.9090909**. 단일 print 60은 두 겹친 셀에 **30+30**만 소비합니다. 정확히 같은 메시지는 생산 저장소에서 중복 제거됩니다. attribution-window 밖 print는 미소비. 시간순 결함은 finding 2입니다. |
| #3 경계·퇴역 | 실제 배선에서 결정 시각 print 제외, +1ms·horizon 끝 포함. µs 위치 **1,000개 통과**. 실패는 턴당 한 번, 3회 후 퇴역합니다. 수정된 추정치는 새 digest로 평가 가능하며, 같은 퇴역 pair도 명시적 성공 저장은 허용하고 원장을 삭제합니다. 자동 재시도는 없습니다. |
| #4 큐·seen | 70개 추정치의 210개 의무를 **64·64·64·18**로 처리했습니다. 정상 40회 스캔 backlog **0**. 실패 8개 뒤 정상 9번째는 3번째 턴에 처리됩니다. `now`가 고정이므로 턴 도중 시간이 지나 새로 due가 되는 행을 `seen`이 삼키는 주장은 rejected입니다. |
| #5 write-around | **원래 반례 rejected.** 12시 결정·14시 봉인·13시 평가 저장 거절. SQL 우회로 넣어도 13시 조회에서 숨깁니다. 평가 자체의 가용 시각 문제는 finding 4입니다. |
| #8 ATR | 누락·NULL이면 **가격오차만 None**, 나머지 평가는 정상 저장됩니다. ATR=2에서는 오류 **2.0**을 확인했습니다. **pre-U5b도 ATR을 저장했으므로 구행이 전부 NULL이라는 전제는 틀립니다.** |
| #12 Hurst | **false-comfort 주장 rejected.** [새 테스트:290](/C:/Users/ddolm/orca/crypto/tests/auto_trade/observe/test_conditions.py:290)는 실제 함수에 위임해 513봉 호출·512수익률·비기권 결과와 512봉 기권을 검사합니다. 직접 실행 **1 passed**. 관측층 도달성 증거이며 전체 replay 도달성 증명은 아닙니다. |

**#7 identity:** [정의 payload:858](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/liquidation_estimate.py:858)에 들어가는 것은 `declaration`, leverage prior의 버전·분배 방식·bucket 이름/levels/weights·출처, bracket의 symbol/version/source/basis·cap 확장 규칙·전체 tiers, policy 전체와 비교 분모입니다. Policy에는 방향 계수 3개·bound, bin 계수 3개, half-life, attribution window·step threshold·pruning fraction의 **11개 수치**와 공식·출처·버전이 포함됩니다. Coverage·confidence·bracket 날짜는 제외됩니다. 관측 변경 후 identity 유지, 11개 수치 각각과 prior 버전/weights/levels·bracket cap/rate/amount 변경 시 분리를 실행 확인했습니다. **현재 생산 payload에서 관측 의존 필드나 정책 누락 충돌은 발견하지 못했습니다.**

Desk의 `total_expected_notional`은 gross이고 grid는 remaining입니다. API 의미 차이는 남지만 **현재 UI가 그 합계를 표시하지 않으므로 화면 합계 과대표시 finding은 rejected**입니다.

Hot-fix의 background mode는 **brief 배치에만** 적용되고 Desk는 BELOW_NORMAL CPU + LOW I/O입니다. 새 스레드의 background mode와 자식 프로세스의 CPU 상속은 구분해야 합니다. 낮은 메모리 우선순위는 페이지를 먼저 회수하게 하는 힌트이므로 재접근 비용 증가는 가능하지만, sqlite handle 수만으로 장애나 실제 page-fault 증가를 확정할 수 없습니다. [Background-mode 계약](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-setpriorityclass), [메모리 우선순위 계약](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-memory_priority_information).

**“status 정체 → 오케스트레이터가 반복 복제”는 rejected**입니다. 부모 health는 `/`, keepalive는 5분 주기 `--ensure`입니다. TCP 연결이 유지되면 ownership 확인 실패 시 거절하며 새 서버를 생성하지 않습니다. 동시 ensure 두 개가 빈 포트를 보는 기존 경쟁에서는 spawn 시도 2회가 재현됐지만, 실제 중복 서버 존속은 **uncertain**입니다.

**U5b 판정:** 수량·경계·기존 봉인 검사·identity·ATR·Hurst 보완은 확인했습니다. 그러나 시간순 소진, 잔존 분포 평가, 실패/평가 가용 시각 계약이 남아 있으므로 **A6 전체 해결 판정은 거절**합니다.

**Hot-fix 7 판정:** 봇 우선순위 상속과 Desk 기동 실패 경로를 수정해야 합니다. LOW I/O 적용만으로 응답성 문제 해결을 선언할 근거는 부족합니다. **현 상태 그대로의 해결 판정은 거절**합니다.

검증: estimator **46 passed**, Hurst 표적 **1 passed**, 독자 `python -B`·메모리 SQLite 및 AST/mock probe. 봇·Desk·운영 DB·기존 프로세스는 접근하지 않았습니다. 출력 경로 인자가 전달되지 않았고 파일시스템이 읽기 전용이므로 **보고서 파일은 저장하지 않았습니다.**