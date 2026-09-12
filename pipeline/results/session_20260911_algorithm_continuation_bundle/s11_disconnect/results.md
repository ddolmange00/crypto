# S11 연결 종료 보완·검증 결과

상태: 연결 종료 보완과 독립 검수 완료. 전체 S11의 typed coverage·영속 이력은 후속 범위입니다.

## 결과

연결 종료 시점의 coverage를 async socket cleanup 또는 retry backoff가 끝날 때까지 유지하던 경로를 수정했습니다. `finally` 진입 시 `_covered_since_wall = None`으로 지워, stream error·정상 종료·task cancellation 모두 즉시 `disconnected/unusable` typed 상태를 내도록 했습니다. 변경은 production 4줄과 parameterized actual-loop 테스트 3개입니다.

- Before: red actual-loop probe **16 checks = 9 passed, 7 failed**. 실패 7건은 `cleanup_before_first_await` 3, `cleanup_after_suspension` 3, `backoff_before_first_await` 1에서 `connected/no_event`, `cascade_usable=true`가 남은 것입니다.
- After: green actual-loop probe **16 checks = 16 passed, 0 failed**. 위 7건이 모두 `connected=false`, `reception=disconnected`, coverage `null`, `cascade_usable=false`, `cascade_reason=feed_down(ws_disconnected)`로 관측됐습니다.
- 두 실제 JSON 모두 `network_connections=0`, `collector_threads_started=0`입니다. probe의 factory URL/kwargs는 기록됐지만 실제 네트워크 연결은 발생하지 않았습니다.

## 정확한 source hash

production source `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`의 변경 전/후 SHA-256은 다음과 같습니다.

```text
before a47cea177fba798cc8badf07e73d9f39472bbe3d157c03d948399485f36ba90f
after  41e9f654bb72b799db21cb33bf3ecbebaaf3dee82fcaac1666389bac3a743367
```

test snapshot `tests/auto_trade/observe/test_cascade.py`도 bundle의 source manifest에서 `before 299a977af412168c57acebcc034749ec1c2ec0fe3f702cb684cef2a536b06f74`, `after e49409b72f38a0cc604895f51e828b697c7cea4f1d23c7dfe16647a375fb4b1b`로 확인됩니다.

## Pytest XML 증거

작성자 회귀 XML `regression.xml`의 실제 suite 값은 **tests 316, failures 0, errors 0, skipped 0, time 4.431초**입니다. 이는 테스트 케이스 수이며 개별 assertion 수가 아닙니다. `regression.log`도 `316 passed in 4.43s`를 기록합니다. XML/log에 실행 명령 문자열은 보존되어 있지 않아 **실제 명령: 미확인**입니다. 이 문서 작성 역할은 해당 테스트를 다시 실행하지 않았습니다.

같은 bundle의 targeted XML은 122 tests, failures 0, errors 0, skipped 0, 2.655초이며, 새 테스트 이름은 다음 3개 parameter case입니다.

```text
test_actual_loop_closes_coverage_before_socket_cleanup_and_backoff[stream_error]
test_actual_loop_closes_coverage_before_socket_cleanup_and_backoff[normal_end]
test_actual_loop_closes_coverage_before_socket_cleanup_and_backoff[task_cancel]
```

## Baseline 구분

작성자 검증 뒤 lead가 관측 계층 전체와 부팅·스캔 연결을 직접 실행해 **1,140 passed**, failures/errors/skips 0,
39.365초를 확인했습니다. 정확한 명령과 시간은 [lead_verification.json](lead_verification.json), 원 출력은
`lead_integration.xml/log`에 있습니다. 659파일의 검증 전후 변경은 0이며 이전 전체 회귀와 달라진 파일은
위 source/test 두 개뿐입니다. 작성자316·독립122와 겹치므로 수를 합산하지 않습니다.

sol 독립 검수는 신규 accepted 결함 0건입니다. actual-loop 3개, 소비 경계122개, 동일 probe16/16과
실제 watcher task가 실행된 취소 경합 검사를 통과했습니다. pending task는 0이었고 실제 소켓·thread
기동은 없었습니다. [독립 판정·범위](review_sol.md).

`verification.json`/`engine_regression.xml`의 **7,669 passed + 1 skipped**는 S11 변경 전 continuation baseline인 전체 엔진 회귀 증거입니다. continuation report의 소비자 baseline **177 passed**도 S11 전 증거입니다. 따라서 이 수치를 S11 후 결과로 합산하거나 S11 변경의 재실행 결과로 해석하지 않습니다. baseline XML의 1 skip은 Windows process-lock symlink 권한 부족입니다.

## 범위와 남은 증거

변경 범위는 `binance_ws.py`와 `test_cascade.py` snapshot에 한정됩니다. 주문·서명·runtime·DB·network를 실행하거나 변경하지 않았습니다. 현재 bundle이 입증하는 것은 연결 종료 직전부터 cleanup/backoff 경계까지의 typed in-memory witness입니다.

typed witness·동일 watermark의 revision·재시작 폐기 경계의 영속 보존은 [기존 코드 대조](../s11_contract_mapping.md)의 G2/G3 후속 범위입니다. 이번 연결 종료 보완으로 구현됐다고 주장하지 않습니다. 독립 검수 결과와 후속 실검증은 해당 원문이 생성된 뒤 별도로 반영합니다.

## 근거 파일

- `source_before.json`, `source_after.json`, `change.patch`
- `red_output.json`, `green_output.json`
- `targeted.xml`, `regression.xml`, `regression.log`
- 상위 baseline `verification.json`, `engine_regression.xml`
