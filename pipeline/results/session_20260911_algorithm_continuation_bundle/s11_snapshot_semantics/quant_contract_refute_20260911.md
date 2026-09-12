# S11 snapshot aggregation — bounded quant REFUTE

**판정: 제안 방향 채택.** `l×ap`를 대표 snapshot proxy로 명시하고, 전체 snapshot 내용만 dedup하며, 원합계에서 50M 공통 비례 투영을 계산하는 것이 현 경로의 최소 정합적 보완입니다. 이는 정확한 liquidation 거래대금 복원이나 시장 전체 방향 추정의 증명이 아닙니다. 아래 identity/시각/legacy 조건까지 충족해야 새로운 계약을 정직하게 주장할 수 있습니다.

범위: source·관련 fixture assertion·witness producer/consumer를 읽었습니다. 생산 source/test/plan/기존 문서, S12 frozen arms를 수정하지 않았고 DB/network/runtime/collector를 실행하지 않았습니다. Einstein의 collector 반례 suite는 재실행하거나 복제하지 않았습니다. 아래 수치 예시는 수학적 구성으로, 실제 거래나 product probe 출력이 아닙니다.

공식 의미는 lead가 확보해 제공한 [Binance all-market liquidation stream 문서](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market#all-market-liquidation-order-streams)를 전제로 합니다: symbol별 1000ms 구간의 latest snapshot, `l` last-fill quantity, `z` accumulated filled quantity, `ap` order average price, `q` original quantity, 공개 order/trade ID 없음, optional `st`=1 UM/2 CM. 이 sidecar는 해당 페이지를 다시 요청하지 않았습니다.

## 1. 식별 가능한 수량과 식별 불가능한 거래대금

snapshot k의 관측량을 `x_k = l_k × ap_k`로 정의합니다. 이는 **마지막 체결 수량 × 그 주문의 누적 평균 체결가격**입니다. 마지막 체결가격을 알고 있다는 뜻이 아닙니다.

| 동일 snapshot `q=z=2, l=1, ap=100`을 만드는 체결 이력 | 실제 마지막 체결대금 | snapshot proxy |
|---|---:|---:|
| 1개@50, 다음 1개@150 | 150 | 100 |
| 1개@150, 다음 1개@50 | 50 | 100 |

따라서 proxy는 마지막 fill notional의 상한도 하한도 아닙니다. 두 partial-fill snapshot을 모두 전달받아도 문제는 남습니다. 150→50 이력의 두 `l×ap`는 **150+100=250**, 실제 주문 체결대금은 **200**입니다. 반대 이력에서는 **50+100=150**입니다. 누락 snapshot뿐 아니라 `ap`의 누적 평균 의미 때문에 합계의 경제적 하한 주장도 성립하지 않습니다.

`z×ap`는 정상적인 단일 주문 snapshot에서 누적 체결대금에 대응할 수 있지만, 그것을 snapshot 간 합산하면 중복 누적됩니다. `Δ(z×ap)`를 만들려면 같은 주문임을 식별해야 하는데 공개 ID가 없습니다. symbol/side/T/price/q가 같다는 이유로 주문을 연결하거나, `E`가 달라진 같은 모양의 snapshot을 같은 fill로 지우지 않습니다. 이 데이터를 이용한 최소 계약은 주문 복원이 아닌 **고유하게 관측한 snapshot content의 proxy 합**입니다.

현재 `_ingest` 주석의 “l is additive across … events”는 이 스트림의 `l×ap` 경제 가산성을 증명하지 않습니다(`observe/sources/binance_ws.py:282–291`). 바로 아래 `:287–289`의 representative/non-exhaustive/no-lower-bound 설명은 이미 구현된 정직한 제한이므로 보존합니다.

## 2. 집계와 cap의 정확한 불변식

동일 심볼·T 기준 분·PIT cutoff에서 가용한 unique snapshot 집합 U에 대해:

```text
L = Σ x_k,  k∈U and S_k=SELL   # long liquidation snapshot proxy
R = Σ x_k,  k∈U and S_k=BUY    # short liquidation snapshot proxy
V = L + R
a = 1                  if V=0
    min(1, 50_000_000/V) otherwise
(L_projected, R_projected) = a × (L, R)
```

요구 불변식:

- `L,R≥0`, 원합계와 관측 snapshot set을 보존합니다. `L_projected+R_projected=min(V,C)`입니다.
- V>0이면 방향 비율 `L/V`와 우세 side가 투영 전후 같아야 합니다. V=0의 비율은 undefined이지 임의의 50:50 관측이 아닙니다.
- 같은 unique eligible snapshot set에 대한 순열·batch 분할·중복 재전달은 최종 원합계를 바꾸지 않습니다. **실제 receipt가 달라 cutoff 안의 가용 집합 자체가 바뀌는 경우까지 결과 불변을 요구하지는 않습니다.**
- cap은 원합계의 **조회/파생 projection**입니다. cap된 값을 다음 누적의 입력으로 쓰지 않습니다. late unique snapshot이 오면 uncapped 원합계에 추가하고 다시 투영합니다.

예: 원합계 L=60M/R=40M → 30M/20M. 먼저 L=60M을 50M으로 잘라 저장하고 R=40M을 합쳐 다시 비례 투영하면 27.777…M/22.222…M이 됩니다. “각 step마다 비례 cap”도 원합계를 잃으면 순서 의존성을 해결하지 못합니다.

현 `fold_force_order_event`는 `room=C−(L+R)`에 새 값을 먼저 배정합니다(`binance_ws.py:114–121`). 이 순서 의존은 실코드에서 확인되며, collector 재현은 Einstein 소유입니다. 제안한 공통 비례 투영은 이 S1 클래스에 적합합니다. 현재 cascade consumer의 총량 floor는 5M이고 cap은 50M이므로, 정확한 산술에서는 `V≥5M`과 `min(V,50M)≥5M`이 동치입니다. cap 보완을 명분으로 threshold/cadence/전략 정책을 바꿀 필요는 없습니다(`observe/cascade.py:147–177`).

**산술상의 단서:** 단순 binary-float `+=`는 엄밀한 순열 불변 연산이 아닙니다. 예를 들어 `(10^16+1)+1`과 `10^16+(1+1)`의 float 합은 다를 수 있습니다. strict invariance를 요구한다면 보존한 unique contributions를 canonical key 순서로 안정 합산하거나, 검증된 decimal 자릿수 범위에서 정확한 정수/decimal 산술을 사용해야 합니다. Decimal도 기본 precision에 기대면 무제한 정확 가산이 아닙니다. projected float 반올림으로 근접 우세가 tie가 되는 것을 피하려면 우세 판정은 원합계 기준으로 유지합니다. 무한/overflow 원합계를 0 또는 정상 capped 결과로 바꾸지 않습니다.

## 3. 정확한 content dedup과 최초 receipt

dedup identity는 **strict canonical 전체 snapshot JSON**, 반드시 E 포함입니다. local receipt/as_of는 content identity에서 제외합니다. 알려진 `o` 일부 필드만 추린 hash나 현재 `ForceOrderRead.evidence_id`는 대체재가 아닙니다. 후자는 분 집계와 조회 cutoff까지 포함하는 witness identity입니다(`models.py:250–255`).

- `e/E/st/o`와 알려지지 않은 전달 필드까지 내용에 보존합니다. key 순서·불필요한 공백의 canonicalization과 숫자 문자열의 경제적 정규화는 구별합니다. `"1.0"`/`"1.00"` 등 서로 다른 content를 임의로 같은 주문으로 합치지 않습니다.
- duplicate JSON object key, 비유한 숫자, 숫자 자리에 bool 등은 canonicalization 전에 거절/invalid witness 처리해야 합니다. 정상화 과정에서 잘못된 원문을 유효한 동일 내용으로 세탁하지 않습니다.
- 같은 content 재수신은 원합계와 **최초 receipt**를 바꾸지 않습니다. 연결 활동 마지막 시각은 별도로 갱신할 수 있으나 raw evidence의 가용 시각을 뒤로 밀어서는 안 됩니다.
- 새로운 content의 E만 다르더라도 별개의 관측 snapshot으로 보존합니다. 이것은 별개의 경제적 주문/체결이란 주장이 아닙니다.
- T에 의한 minute 귀속은 유지하고, E는 identity 축에 포함합니다. E를 bucket 시간 또는 역사 receipt로 몰래 대체하지 않습니다.
- dedup 기억을 정리할 때 retained minute의 원합계가 살아 있는데 그 안의 seen identity만 먼저 지우지 않습니다. 그러면 재전달이 다시 더해집니다. 재시작 후 기존 cutoff/불가용 정책도 보존합니다.

현재 read는 분 집계의 마지막 변경 receipt가 cutoff 뒤이면 과거 조회를 MISSING으로 만듭니다(`binance_ws.py:363–375`). 값이 변하지 않은 exact duplicate가 이 receipt를 갱신하면 기존에 가용하던 분을 다시 숨길 수 있습니다. 따라서 dedup을 **fold 및 bucket receipt 변경 전**에 적용하는 것이 중요합니다. first-receipt child witness도 부모 as_of 이하임을 typed validation에서 확인해야 합니다. 최초 receipt 보존은 기록의 속성이며, 이후의 event timestamp를 과거 가용 시각으로 간주하는 장치가 아닙니다.

## 4. 현재 source validation과 fixture의 실제 호환 경계

제안한 `l×ap only` 계약을 도입하면서 현 fallback을 그대로 두면 계약이 섞입니다. 현재 `binance_ws.py:290–294`는 `l→q`, `ap→p`, `T→E` fallback과 product 값의 유한·양수 검사만 합니다.

- missing `l`을 `q`로, missing `ap`를 `p`로 대체한 값은 `last_qty×order_avg` proxy가 아닙니다. 필요한 필드가 없으면 새 proxy는 unavailable입니다. legacy fallback을 새 proxy로 표시하지 않습니다.
- `l=0`을 q로 대체해서는 안 됩니다. Python truthiness상 숫자 0과 문자열 `"0"`도 현재 fallback 결과가 다릅니다. 각 scalar를 명시적으로 검증해야 합니다.
- product만 양수인지 보면 `l<0,ap<0`도 통과합니다. 양쪽 성분의 finite/nonnegative를 확인하고 positive l에는 유효한 positive ap가 필요합니다. 이것은 source 읽기로 확인한 validation 위험이며 별도 collector 재현은 하지 않았습니다.
- optional `st` 부재는 기존 USD-M source provenance를 유지할 수 있습니다. `st=1`과 `st=2`는 같은 USDT-linear proxy 계약으로 섞지 않습니다. CM은 계약 수량·가격의 단위 해석도 다르므로 값의 종류/venue를 검증해야 합니다. unknown/malformed st를 조용히 UM으로 바꾸지 않습니다.
- 새 strict snapshot 증거에는 E/type/원문이 필요합니다. 기존 `test_cascade.py:339–357,501–507` 일부 fixture는 E/e 없는 `o` 조각만 제공합니다. 그 테스트는 집계/PIT 기능 fixture로는 쓸 수 있지만 full official snapshot identity의 증거는 아닙니다. fixture 수정을 하더라도 역사 raw가 복원됐다고 표현하면 안 됩니다. `:493`의 테스트 이름 `lower_bound` 또한 현재 assertion이 보장하는 범위를 넘는 옛 명칭입니다.

source validation 실패와 수신 침묵의 구분은 기존 reception/coverage 계약에 맞춰 남겨야 합니다. proposal 자체가 “정상 연결이면 전체 liquidation volume이 완전 관측된다”는 새 의미를 만들지 않아야 합니다. 현재 partial coverage의 우세 방향 판정 거절은 이미 존재합니다(`cascade.py:104–121`). 재제안하거나 완전 측정으로 완화할 대상이 아닙니다.

## 5. witness/store/replay 계약 — 기존 저장 경로를 확장

현 `ForceOrderRead`는 typed **분 집계 read**를 보존합니다. 현재 dataclass에는 개별 snapshot 원문/uncapped totals/최초 receipt 목록이 없습니다(`models.py:170–190`). durable witness 배선은 이미 존재합니다:

```text
binance_ws.read → capture.py:447–475 → LiquidationCascadeFact.observation
→ models.py:339–350 payload/from_payload
→ app/scan.py:1907 condition_witnesses_json
→ infra/observation_snapshots.py:476–527 저장, :687 로드
→ app/bootstrap.py:1239–1267 이전 read cutoff/evidence 복구
```

따라서 새 store나 평행 journal이 필수라는 결론은 아닙니다. typed raw snapshot과 first receipt, uncapped side totals, projection cap/semantics version을 **이 witness payload 안에** 보존하는 것이 최소 경로입니다. 원문 content hash·typed scalars·최초 receipt의 왕복을 검증해야 하며 JSON 문자열 저장 자체만으로 자식 typed validation까지 보장되지는 않습니다.

주의할 두 한계:

1. 기존 v3의 capped totals에서 uncapped totals나 원문을 역산할 수 없습니다. 예전 payload가 들어오면 legacy/unknown 상태를 그대로 읽어야 하며, 빈 raw 목록이나 capped 값을 “완전한 원합계”로 승격하면 안 됩니다. `notional_semantics`는 현재 `capped_observed_sum`으로 강제됩니다(`models.py:230–236`). 새 proxy/projection 의미는 versioned 계약으로 구분해야 합니다.
2. 현재 recovery는 `prior.as_of/evidence_id`와 불가용 경계만 복구하고 live bucket/connection을 복원하지 않습니다(`binance_ws.py:154–163`). durable raw witness 추가만으로 모든 WS frame의 crash-atomic 보존 또는 정확히 한 번 처리되는 live replay를 보장하지 않습니다. 저장은 scan read가 남긴 witness의 보존입니다. 이 slice에서 별도 recovery engine을 만들 필요는 없고 기존 재시작 불가용/coverage 정책을 유지하면 됩니다.

기록된 first receipt와 read cutoff를 이용한 fixture/replay 검증은 가능합니다. E/T를 receipt로 대체하거나 배열 위치를 새로운 fill ID로 만들거나, 집계값으로 raw snapshot을 만들어 내면 안 됩니다. full snapshot 자료가 없는 fixture/과거 witness에는 그 부재를 남깁니다. S12의 고정된 arms/inputs에는 이 S11 의미 변경을 소급 적용하지 않습니다.

## 최종 severity / disposition

| 항목 | 판정 |
|---|---|
| duplicate proxy 가산·arrival-order cap | 기존 source의 S1 집계 클래스; 제안된 dedup + raw-total projection 보완 채택, product 반례 suite는 Einstein 소유 |
| `l×ap`를 실제 체결대금/시장 하한으로 주장 | 수학적으로 반증됨; proxy 명시 필수. 단순 용어 미관 수정이 아님 |
| 첫 receipt 소실·미래 child witness 포함 | PIT 계약에 영향을 주는 설계 위험; 이번 source에서 새 미래 누출을 재현한 것은 아님. typed cutoff/dedup-before-receipt 조건으로 봉합 |
| legacy raw/uncapped 복원 | 불가능; unknown/legacy를 보존하고 새 version의 측정으로 승격하지 않음 |
| 새 aggregation engine / order reconstruction | 불필요·근거 부족; 기존 collector/read/witness 경로의 최소 보완이 더 낫습니다 |

**추천:** 설계를 진행하되 (1) strict `l/ap` 의미와 venue validation, (2) raw-total 유지 및 deterministic aggregation, (3) content dedup과 최초 receipt/PIT, (4) typed witness version/legacy unknown 보존을 하나의 계약으로 묶으십시오. 이 범위에서 수학적으로 더 우월하고 동시에 식별 가능한 대체 경제 estimator는 확인하지 못했습니다.

검토 baseline SHA256:

- `observe/sources/binance_ws.py`: `bd5b7b9e4bc2243231b2c69dd78285923c217f8faaea8a447feebfba87fd2b5c`
- `observe/models.py`: `ed820ee7ed3ffba2771acc936b62e8debeaf2df7fa80989456271699424d08a3`
- `observe/cascade.py`: `965456b8c5c87e4c4864daa068c31077b8990d2ca0bd4c4b5c49e7ae97275629`
- `infra/observation_snapshots.py`: `2576fbebeedced6c9d722b1bddc8f74a9dc7f6cbbba8197896b5cc82a2ff84c3`

제품 실행 테스트를 수행했다고 주장하지 않습니다. 이 산출은 source/fixture assertion과 정확한 산술 관계에 대한 bounded design REFUTE입니다.
