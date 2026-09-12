# Independent midnight / PIT QA — 2026-09-11

**판정: 수정된 `_kst_midnights()`의 독립 순수함수 검증이 통과했습니다. 새로 accepted한 결함은 없습니다.** 이 결과는 전체 엔진 검사·DB 통합 실행·historical 경제 비교의 통과 선언이 아닙니다. 취득 검수 산출물은 수정하지 않았습니다.

검증 대상 `report.py` SHA256: `082f0869ccc569af3351ac985dd8a706937bcef965d42f86832b95cbfb1bfc7d`.
기존 before ZIP의 같은 파일 SHA256: `b1a3543b190eafb0512afebc090508312fed84b98be19a4df3399106f878844b`.

## 계약과 원인

먼저 Euclid의 `historical_protocol_refute_20260911_midnight_probe.*` 및 `..._firstday_probe.*`를 읽었습니다. 기존 코드는 실제 시각을 `universe._kst_midnight_coordinates()`의 `자정−1ms` 좌표로 바꾸지 않아 정확한 시작 자정을 잃고, `end−1ms` 밖의 자정을 포함했습니다. 첫날 −100을 baseline 9,900에 흡수하여 6일의 수익률을 모두 0으로 기록한 실제 합성 반례입니다.

실제 호출 경계도 확인했습니다. `driver.py:900`·`:970`은 `_instant()`로 좌표를 실제 시각으로 바꾸고, `report.py:2043`은 기록된 window를 읽어 그대로 재구성 함수에 전달합니다. `driver.py:1915`의 변환은 `closeTime+1ms`입니다. 따라서 리포트에서 역변환하는 이번 변경이 계약에 맞습니다. 실행 AST를 before ZIP과 비교한 결과 **report의 변경 함수는 `_kst_midnights()` 하나뿐**입니다.

PIT 소비자는 각 자정 `at`보다 늦은 observed/available fill을 제외하고, funding의 settlement/available 시각을 검사하며, mark의 event/knowledge를 모두 검사합니다. `_read_fills()`의 available은 observed·source available·visibility seal의 최댓값입니다(`report.py:2189` 이후). 이 계약은 수정되지 않았습니다. 이 감사에서는 해당 코드만 읽었고 DB connection을 만들지 않았습니다.

## 독립 실행

명령:

```powershell
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_midnight_qa_20260911_probe.py
```

**exit 0**, 검사 중 report SHA 변동 없음. 작성자 테스트를 import하지 않고 직접 fixture와 assertion을 구성했습니다. 정답 oracle은 날짜를 하루씩 열거하는 aware datetime 산술이며, production의 epoch 변환·좌표 helper를 사용하지 않습니다. 기존 before ZIP에서 옛 함수만 메모리로 복원하여 같은 경제 fixture에 비교했습니다. 소스 파일 변경은 없습니다.

- **경계 9,680건:** 정확한 경계와 ±1µs, ±999µs, ±1ms, ±1001µs, ±1501µs; 동일 시작/끝; 역전된 구간; UTC/KST/UTC−7/UTC+5:45; 1969년 epoch 이전·2000/2024 윤일·2026년 연말. 전부 독립 달력 oracle과 일치하고 모든 반환 자정이 실제 `[start,end]` 안에 있습니다. 기존 구현은 비교한 비역전 grid에서 884건 불일치했습니다. 총 9,680건에는 같은 구간의 timezone 표현과 동일/역전 구간 검사를 포함합니다.
- **첫날 경제값 4종:** 실현손익·수수료·funding·미실현손익 각각 −100. 수정 후 baseline=10,000, 7개 완전 달력일, 첫날 `ln(0.99)=-0.01005033585350145`, 이후 6일=0입니다. 이전 함수는 4종 모두 baseline=9,900, 6일, 전부 0으로 손실을 숨겼습니다.
- **파산:** 첫날 −10,000이면 equity=0, −11,000이면 equity=−1,000. 첫날인 09-03부터 `bankrupt`, 이후 equity/log_return은 None으로 terminal을 유지합니다. 시작 seed=0의 파산 baseline도 확인했습니다.
- **부분일:** 시작 자정에서 1µs·1ms·1시간 늦게 시작하면 앞 토막의 손실은 첫 실제 자정 baseline=9,900에 반영되고 완전한 6일만 남습니다. 0길이·하루 미만·역전된 구간은 완전 달력일을 만들지 않습니다.
- **종료와 미래 입력:** end가 자정보다 1/999/1000/1001µs 이르면 그 자정의 fill·funding·mark 손실을 포함하지 않습니다. 끝을 정확한 자정으로 늘리면 해당 −100이 포함됩니다. 정확한 끝보다 1µs 늦은 event 또는 knowledge도 들어오지 않습니다. 36개 plane fixture 실행을 확인했습니다(일부 knowledge fixture는 각 종료 offset 조합에서 반복됩니다).
- **늦게 알려진 첫날 청산:** 첫날 발생한 −100을 첫 종료 자정+1µs에 원장이 알게 되면 첫날 equity=10,000, 다음날=9,900으로 반영됩니다. 과거 첫날로 소급 유입되지 않습니다.

## Finding disposition

| 가설 | 판정 | 근거 |
|---|---|---|
| 정확한 시작 자정을 여전히 잃는다 | rejected | 독립 oracle, 첫날 4종 손실의 before/after 직접 대조 |
| ms 변환만 보정해 µs 끝 경계에 미래 자정이 남는다 | rejected | µs grid와 end 직후 3개 경제 plane 직접 대조 |
| 첫 자정 추가가 부분일을 완전한 하루로 센다 | rejected | 부분 시작 3종에서 baseline·6일 유지 |
| 첫날 파산이 baseline으로 흡수되어 사라진다 | rejected | 0/음수 첫날 equity 및 09-03 terminal 직접 확인 |
| 수정이 PIT 소비자 또는 다른 report 로직을 바꾼다 | rejected | 실행 AST 범위 대조, 기존 consumer 확인, 늦은 knowledge fixture |
| 전체 런에서도 부작용이 없다 | uncertain / 이 감사 범위 밖 | lead가 한 번 수행할 전체 엔진 검사로 판단; 여기서는 DB·runtime·network·full pytest 미실행 |

재현 파일: `historical_midnight_qa_20260911_probe.py`, 실행 결과: `historical_midnight_qa_20260911_raw.json`. probe는 audit hook으로 socket·subprocess·SQLite와 DB 파일 접근을 금지하고, 쓰기도 이 QA 접두사 경로에만 허용합니다.
