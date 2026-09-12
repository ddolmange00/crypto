# S11 snapshot semantics — independent QA

**현재 코드에서 판정을 바꾸는 반례 3종을 실행 확인했습니다.** production/test/docs를 수정하지 않았습니다. 거래소의 snapshot 식별·재전달 보장과 필드 의미는 lead의 공식 출처 조사에서 판정해야 합니다. 아래 수치는 가짜 시계와 합성 원문으로 재현한 **현재 코드 동작**이며 실거래 데이터·성과 주장이 아닙니다.

실행: `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/qa_probe.py` → **exit 0**. 21개 malformed/표현 변형, 중복·cap 순서·부분체결 계산·기존 S11 양성 대조를 수행했습니다. 전체 pytest는 실행하지 않았습니다.

## 우선 전달할 findings

| ID / 판정 | 실제 입력 → 출력 | 코드 근거와 범위 |
|---|---|---|
| QA-01 / accepted, S1 후보: cap의 도착 순서 편향 | 같은 SELL 45M·BUY 45M 원문 집합. SELL→BUY면 `(long,short)=(45M,5M)`, 반대면 `(5M,45M)`. 동일 midpoint 마감에서 cascade 방향이 long↔short로 바뀝니다. 동일 midpoint 위 마감에서는 **active true↔false**입니다. | `binance_ws.py:115`의 남은 cap을 도착 순서대로 소비하고 `cascade.py:163`이 잘린 방향을 비교합니다. 순수 fold와 실제 inert collector→read→classifier 양쪽에서 확인했습니다. 50M 합계 상한 자체는 작동합니다. 시장 사건 집합을 그대로 두고 도착 순서만 바꾼 반례입니다. |
| QA-02 / accepted 동작, S1 후보: 동일 원문의 중복 누적 | 동일한 `l=26, ap=100000` 원문을 두 번 전달하면 2.6M→5.2M, `below_notional_floor`→`cascade_measured(active=true)`. event `T`와 모든 raw bytes가 같습니다. 같은 원문이 과거 read cutoff보다 1µs 뒤에 다시 도착하면 bucket receipt가 갱신되어 그 cutoff의 read가 `MISSING`으로 바뀝니다. | `_ingest():274–317`이 각 delivery를 누적합니다. 중복의 경제량 증가와 receipt 이동은 실제 확인했습니다. **동일 필드가 반드시 같은 거래소 주문이라는 의미나 무조건 dedup해야 한다는 규칙은 이 감사로 확정하지 않습니다.** 그 식별 계약은 lead 조사 대상입니다. 기존 PIT의 미래 receipt 차단은 오히려 정상 작동하는 것으로 분리합니다. |
| QA-03 / accepted, S1 후보: 개별 필드 대신 곱만 검증 | `l="-60", ap="-100000"`가 양수 6M으로 accepted되어 **cascade active**입니다. `l=true, ap="6000000"`도 6M입니다. `l=0,q="60"`는 6M인데 `l="0",q="60"`는 0입니다. `ap=0,p="100000",l="60"`도 6M, `ap="0"`는 0입니다. | `binance_ws.py:290–294`의 truthiness fallback 및 `float()`·곱의 양수성 검증. 각 입력값의 양수·숫자 타입/영 필드 취급을 따로 검증하지 않아 malformed 값 또는 표현 변경이 신호로 전파됩니다. 어떤 wire 타입을 허용할지는 공식 계약에 맞춰 결정하면 됩니다. |

## 부분체결·schema의 관찰 사실

**QA-04 / uncertain 경제 의미, 산술 동작은 확정:** 같은 방향의 두 원문 `(l,z,q,ap)=(2,2,10,100)` → `(3,5,10,160)`을 넣으면 200→**680**입니다. 현재 식은 `2×100 + 3×160`입니다. 두 번째 `z`를 `0/1/5/10/9999/"garbage"`로 바꾸어도 단일 원문 출력은 모두 480입니다. **만약** `z=5`와 `ap=160`이 누적 체결량·누적 평균가라면 대응 누적 금액은 800이므로, 어떤 관측 금액을 표현할지 계약을 명확히 해야 합니다. 여기서 exchange 의미를 추정해 새 정답으로 단정하지 않습니다.

이는 숨겨진 미구현 주장이 아닙니다. `tests/test_cascade.py:356–357`은 기존 `l×ap` 산식을 명시적으로 잠그고 있으며, `binance_ws.py:282–289`도 대표 snapshot의 합계라는 제한을 기록합니다. 이 계약을 바꾸려면 기존 assertion과 witness의 의미도 함께 다뤄야 합니다.

추가 malformed matrix의 실제 동작: `X="NEW"`와 양수 `l`, `l>q/z`, `e="aggTrade"`이지만 같은 `o` 구조, 중복 JSON `l` 키의 마지막 값은 모두 집계됩니다. `T` 숫자 소수는 정수로 잘리지만 같은 값의 소수 문자열은 무시됩니다. 이 결과는 raw 계약 검증 범위를 보여주며, 실제 거래소가 이런 프레임을 준다고 주장하지 않습니다. 반대로 invalid JSON·list/nonobject payload·미설정 심볼·NaN/Infinity·단독 음수 quantity는 0으로 유지되었습니다.

## 이미 구현된 S11 방어 — 재검증 통과

- 부분 연결에서 6M을 받아도 `feed_gap(minute_partially_observed)`로 abstain합니다.
- 미래 receipt를 과거 cutoff로 읽으면 `MISSING`, notional 0입니다.
- witness payload roundtrip의 evidence ID가 일치합니다. `representative_snapshot`, `exhaustive=False`, `capped_observed_sum`을 보존합니다.
- restart는 bucket/connection을 복구하지 않고 cutoff/evidence ID만 유지합니다.

위 계약을 missing 또는 exhaustive-volume 증명으로 취급하지 않았습니다. 새 S0는 발견하지 않았습니다. 현재 findings는 통계와 cascade 판정의 정확성 개선 입력이며, 교환소 전체 사건량 또는 참된 우세 방향을 이번 raw 집계가 증명한다는 주장이 아닙니다.

## 재현·격리 증거

`qa_raw.json`은 **모든 raw JSON 문자열과 delivery 순서, fake receipt/read 시각, ForceOrderRead payload/evidence ID, cascade payload, internal bucket**을 보존합니다. 원시 문법 오류 입력도 그대로 포함합니다.

- 원본 `binance_ws.py` SHA: `bd5b7b9e4bc2243231b2c69dd78285923c217f8faaea8a447feebfba87fd2b5c`
- `models.py`: `ed820ee7ed3ffba2771acc936b62e8debeaf2df7fa80989456271699424d08a3`
- `cascade.py`: `965456b8c5c87e4c4864daa068c31077b8990d2ca0bd4c4b5c49e7ae97275629`
- `test_cascade.py`: `ef89ac49dca6fd489cd31c29f80d95b8bd6aa1aec4500c37f7d33e82d32e7ee7`
- `qa_raw.json` SHA: `bce045e16b5d56ede7bf91193ce9c2020179bc0310264951842c027f3cec8dd7`

safe-probe 적용: 생성자와 endpoint/request builder를 먼저 읽었습니다. 생성자는 URL 값·메모리 lock/dict/Event만 만들고 thread는 None입니다. 네트워크/SQLite/subprocess 및 DB 파일 접근은 audit hook으로 금지했고, `Thread.start`도 금지 함수로 교체했습니다. WS loop/start는 호출하지 않았습니다. 쓰기는 해당 디렉터리의 `qa_` 접두사에만 허용했습니다. 실행 전후 source/test 6파일 해시와 thread 목록이 같고, 금지 동작 시도는 0건입니다. 역사 A/B·취득·기존 QA 산출물에는 접근하여 쓰지 않았습니다.
