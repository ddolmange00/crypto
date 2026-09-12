# 로컬 독립 검수 처분

기존 `scripts/llm/independent_review.py`의 적대 검수 prompt를 재사용해 로컬 `127.0.0.1:11434`의 `deepseek-r1:7b`에 snapshot parser/child validation 세 정의를 전달했다. 외부 provider·credential·`.env`는 사용하지 않았다.

응답 성공, 258.109초, 입력3686·출력1720·합계5406토큰, 종료 사유 `stop`. 원 request/response·excerpt·모델 전체 소스는 이 폴더에 보존했다. 검토 소스 SHA256은 `f14785ae48821d4c90df4de601f953c286e5da05e1ab875ee40c569cc3cbc3e1`이며 요청 중 main 소스가 후속 보완되어 현재 소스와 다르다. 이 검토는 해당 발췌의 검수 입력이며 최종 전체 소스 승인이나 S0 부재 증명이 아니다.

| 응답 주장 | 처분 | 실제 코드 대조 |
| --- | --- | --- |
| invalid snapshot도 long/short 누적에 사용됨 | rejected | `_validate_snapshots`는 `proxy_fields` 실패 시 invalid를 표시하고 `continue`한다. 이후 tainted 분기는 MISSING·금액0·원합계None을 강제한다. collector도 invalid 원문에서 추정치를 가산하지 않는다. 원 반례와 초기 관측 테스트로 이 경계를 실행했다. |
| snapshot 사이 중복 심볼이 validation gap임 | rejected | 한 read가 같은 심볼의 여러 snapshot을 모으는 것이 계약이다. valid child의 다른 심볼은 `symbol != self.symbol`에서 거부하며, 같은 snapshot identity의 중복은 별도 digest set으로 거부한다. |
| 큰 수/Decimal에 정밀도 문제가 있을 수 있음 | uncertain, 구체 finding으로 채택하지 않음 | 입력·기대값·실제 오차가 제시되지 않았다. 별도 quant 검수의 Fraction oracle, 정확한 raw Decimal 합계 및 경계 테스트로 확인한다. 응답 자체를 결함 존재 또는 전 범위 정밀도 증명으로 사용하지 않는다. |
| long/short proxy가 실제 포지션과 달라 보호 청산을 놓칠 수 있음 | rejected | 이 값은 공개 forceOrder 대표 snapshot의 방향별 추정치다. 계좌 포지션·보호주문·자체 liquidation 상태를 계산하는 코드가 아니며, 해당 실행 경로는 이 변경 대상이 아니다. |

채택된 새 구체 반례는 없다. 모델은 요청한 file:line·severity·명시적 S0 verdict 형식을 따르지 않았고 일부 주장은 구현 범위를 오해했다. 동일 계열 서브에이전트의 검수와 구분하여 원 응답과 처분을 모두 보존한다. 모델의 일반론을 이유로 새 차단 정책·guard·평행 경로를 추가하지 않았다.
