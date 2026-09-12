# 로컬 독립 검수 처분 — 펀딩 시점 교정

실행은 정상 종료했습니다. 27.672초, 입력3430·출력1117=4547토큰, finish_reason=stop입니다. 로컬 `127.0.0.1:11434`의 `deepseek-r1:7b`만 호출했으며 두 발췌 소스의 전후 SHA가 같습니다. 전체 시스템 승인이 아닌 funding query/reader의 고정 발췌 검수입니다.

| 원 주장 | 처분 | 실제 코드 대조 |
|---|---|---|
| OI와 mark는 +skew, taker와 funding은 strict이므로 미래 사용 | rejected | mark는 `observed_at<=as_of`이며 +skew가 없습니다. OI/taker는 실제 source epoch를 반환하고 reader가 `_strictly_causal_samples`로 계산 전에 제거합니다. 모델이 표시된 두 SQL의 경계를 뒤바꿨습니다. |
| `_strictly_causal_samples`가 미래를 제대로 제외하지 않을 수 있음 | rejected as a concrete finding | 실제 함수는 `epoch<=as_of_epoch`만 보존합니다. source-clock을 잃는 funding grid는 SQL 그룹 선택 전에 strict cutoff를 적용했고, 주입 store의 미래 최신 대표값도 제거합니다. 재현 입력이나 반례를 제시하지 않았습니다. |
| 잘못 전달된 as_of면 미래가 포함될 수 있음 | uncertain, no demonstrated gap | 시계 인자가 잘못됐다는 일반 가정입니다. 이번 query 범위에서 그런 생산자를 제시하지 않았습니다. 실제 S12 producer는 별도 immutable 입력/시각 검증으로 대조했습니다. |

채택된 신규 결함은 0건입니다. 모델의 자체 High 점수를 S0 확인이나 수정 완료 근거로 사용하지 않습니다. 원문은 `request.json`, `response.json`, `review.txt`, 실행·SHA는 `result.json`에 보존합니다. OI/taker/mark의 미래 원표본 경계는 이번 변경으로 완화하지 않았습니다. 펀딩 계약의 종결은 독립 실행 반례·관련 테스트·전체 회귀의 실제 결과에 근거합니다.
