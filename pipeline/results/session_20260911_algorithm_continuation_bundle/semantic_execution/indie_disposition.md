# 로컬 모델 검수 처분

2026-09-11. 로컬 `deepseek-r1:7b`에 선택한 실제 함수와 줄 번호를 제공했다. 원문은
`indie_execution_excerpt.txt`, 요청·응답·usage는 `indie_stdlib_request.json`,
`indie_stdlib_response.json`, `indie_stdlib_result.json`에 보존했다.

기존 `scripts/llm/independent_review.py`는 현재 Python의 `openai` 패키지 부재로 호출 전에
종료했다(`indie_execution_review.txt`). 설치하지 않고 기존 검수 system prompt를 그대로 읽어
표준 라이브러리로 **127.0.0.1:11434**에만 전송했다. proxy·외부 provider·credential은 사용하지 않았다.
응답은 정상 종료(stop), 입력3061·출력2032토큰이며 이 검수는 선택한 발췌 범위에만 해당한다.

| 모델 주장 | 처분 | 실코드 대조 |
|---|---|---|
| `_cancel_working_passive`의 이유 집합에 `entry_declaration_unsealed`가 없다는 주장 | **rejected** | 제공한 원문과 현재 코드 모두 해당 문자열을 명시한다. 모델의 제안 코드도 이미 존재하는 코드와 같다. |
| unsealed에서 RESTING을 반환하는 대신 오류를 발생시켜야 한다는 주장 | **rejected** | RESTING은 취소 요청 cutoff까지 tape coverage를 기다리는 기존 계약이다. 즉시 오류/예약 해제는 취소 전 체결 대사를 깨뜨릴 수 있다. 새 철회는 실제 현재 취소 시각을 latch한다. |
| recorded/visible과 cutoff의 비교 방향 설명 | **rejected** | 실제 코드는 `cutoff < recorded/visible`일 때 clock-stale이며 응답의 자연어 설명은 그 방향을 뒤집었다. 코드는 변경하지 않는다. |

모델은 요청한 severity/최종 S0 형식을 준수하지 않았다. 이 응답을 S0 없음의 증명이나 전체 구현
승인으로 취급하지 않는다. 채택 finding은 없으며, 작성자 검증과 두 맥락 독립 역할의 실제 반례 검수를
별도로 적용한다. 같은 모델 계열인 역할 검수와 로컬 DeepSeek의 모델 계열 독립성을 구분한다.

## R2 accepted maker 보완 재검수

`run_local_review_r2.py`로 수정 후 `_process_intent` 분기, `_resume_passive_claim`,
`_drive_passive_entry`의 체결/보호 및 typed 오류 경계, `_settle_terminal_passive`를
실제 줄 번호와 함께 다시 전송했다. 요청은 동일한 loopback 모델로만 보냈다.
`indie_r2/`에 발췌·요청·응답·결과를 보존했다. 48.875초, 입력3188·출력1525토큰,
정상 stop, 해당 소스 전후 해시 동일이다. 전체 저장소나 생략한 가드를 검수한 결과는 아니다.

| R2 모델 주장 | 처분 | 현재 코드 대조 |
|---|---|---|
| 2021~2023행의 `_cancel_working_passive`가 reason을 None으로 덮는다 | rejected | 실제 위치는 `_resume_passive_claim`의 accepted row 부재 처리다. `resume_entry_or_abandon` 반환을 검사하며 주장한 대입은 없다. `_cancel_working_passive`는 이 발췌에 포함되지 않았다. |
| 2028~2029행에서 NEW를 다시 기록해 기존 partial을 덮을 수 있다 | rejected, 제시한 R2 경로 범위 | 778행에서 PREPARED일 때만 이 복구로 보낸다. NEW/PARTIAL/FILLED는 기존 drive로 간다. durable accepted_at 기반의 동일 NEW event를 사용한다. QA2의 실제 crash·재시작·중복 검사도 통과했다. |
| 2472~2475행의 보호 적용이 stale projection으로 기존 상태를 덮는다 | uncertain, 채택 안 함 | 구체 경합·실패 assertion이 제시되지 않았다. `_place_protection`(3244행)은 열린 포지션과 보호 부채를 확인하고 기존 결정론적 ID/원장 API로 처리한다. 이 함수는 R2 변경 대상이 아니다. 현재 64개 passive 검사에서 해당 훼손은 재현되지 않았으며 모든 가능한 동시성을 증명한 것은 아니다. |
| tape filled인데 최종 fill 미기록이면 예외를 내는 조건이 불완전하다 | rejected, 결함 근거 없음 | 2478~2484행은 정합성 불일치에서 intent를 소비하지 않고 durable 사실로 재시도하게 하는 기존 계약이다. 이유를 추가하라는 일반 제안은 구체 수정 근거가 아니다. |
| 2514행의 interim protection이 불필요하게 항상 실행된다 | rejected | 이 지점은 full/zero 분기를 지난 partial 정산이다. `_arm_interim_passive_protection`(2902행)은 열린 포지션 부재 또는 이미 충분한 보호에서 즉시 반환한다. 보완된 QA2는 신규 delta만큼 실제 STOP/credit을 갱신하고 중복을 만들지 않음을 확인했다. |

모델이 제시한 `exception.type`, `self._reason`, `_settle_residual` 코드는 실제 구현에
대응하지 않아 적용하지 않았다. R2의 채택 finding은 0이며, 이 응답에도 요청한 severity와
S0 판정 형식이 없어 독립 검수의 한계를 유지한다. 두 실제 S1의 종결은 별도 QA2 반례와
Archimedes 재검수, lead의 고정 소스 회귀 결과로 판단한다.
