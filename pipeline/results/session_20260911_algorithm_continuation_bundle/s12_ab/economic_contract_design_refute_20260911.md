# S12 enrollment 원자성 설계 REFUTE — 2026-09-11

대표님, **승인/예약/order facts와 같은 EffectStore 트랜잭션에 원본 측정 대상을 저장하는 방향을 채택합니다.** 이는 측정 DB 생성 실패가 분모에서 사라지는 S1의 발생 경계를 직접 닫습니다. 다만 아래 중복·PIT·legacy·codec 경계를 함께 지켜야 합니다. 이 문서는 구현 중 설계 검토이며 새 코드의 최종 검증/승인을 뜻하지 않습니다.

역할: inherited Astra quant/PIT, read-only. 소스·테스트·계획 수정, 추가 에이전트, 운영 DB/collector/runtime/network/env 변경 없음. 허용된 이 Markdown만 작성했습니다. lead가 소스를 작성 중이므로 아래 line은 조회 당시 위치이며 **함수명이 안정적인 탐색 기준**입니다. 새 전체 회귀나 enrollment 구현 테스트는 실행하지 않았습니다.

`P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/auto_trade/`.

## A. 중복 prepare에서 새 증거를 끼워 넣거나 충돌을 무시하지 않아야 합니다

기존 `P/infra/effect_store.py:4276 prepare`는 이미 존재하는 approval/order digest를 검증한 뒤 replay 반환하는 빠른 분기가 있습니다. 새 spec은 기존 order payload digest에 자동으로 포함되지 않습니다.

**중대 설계 반례:** 동일 order/approval/reservation으로 prepare를 두 번 부르되 두 번째 spec의 deadline/book/q/context 중 하나를 바꿉니다. 기존 digest 비교만 통과시키면 immutable enrollment와 실제 `store.open` 입력이 달라지거나 새 증거가 묵인됩니다. 이 경우 S1 분모/identity 결함입니다. 새 구현에서 재현됐다는 뜻이 아니라 기존 replay 분기가 요구하는 추가 검증입니다.

- 같은 enrollment가 있으면 replay 반환 **이전**에 원본과 대조해야 합니다. 일치 replay는 원 spec·available/written/visible을 보존하고 새 시각으로 갱신하지 않습니다. 공개 API에서 spec 생략 재호출을 허용하더라도 이미 저장된 대상을 삭제하거나 “측정 비대상”으로 바꾸면 안 됩니다.
- enrollment가 없는 과거 승인 replay는 **새 승인처럼 enrollment를 소급 생성하면 안 됩니다.** 기존 marker로 legacy 기대대상/unknown을 분류합니다. 자동 full-root repair는 이번 범위에서 제외해도 됩니다.
- `EntryPreparationResult`가 전달하는 spec과 실제 영속된 원본이 같아야 합니다. 기존 원장을 재사용하면서 factory가 새 now/book으로 만든 spec을 반환하면 안 됩니다. 정상 `_process_intent`는 이미 존재하는 효과를 reprepare하지 않지만, EffectStore 공개 계약도 자체적으로 일관돼야 합니다.
- spec은 order의 client_order_id/symbol/side/승인 q, plan의 passive candidate limit/horizon, 해당 context/model/fee 계약과 결속돼야 합니다. factory가 반환했다는 사실만으로 다른 주문의 spec을 허용하지 않습니다. ADD/PROTECT/REDUCE에는 이 enrollment를 만들지 않습니다.
- pure factory가 실패한 경우 이를 단순히 `None`으로 바꿔 신규 승인을 계속하면 원래 S1이 factory 이전으로 이동합니다. 정상 비대상(None)과 eligible 대상 생성 오류를 구분해야 합니다. 원장 확정 전 오류면 **새 prepare 전체의 원자적 실패**로 처리할 수 있지만, accepted 주문 복구 경로에서 factory를 다시 실행해 보호를 막으면 안 됩니다.

## B. 실제 codec 반례 — raw `to_dict()` 비교는 정상 spec도 충돌시킵니다

`P/infra/passive_measurement_store.py:120 _canonical_payload`는 accepted/deadline/book 시각을 UTC·microseconds로 정규화합니다. 따라서 enrollment에 원 `PassiveMeasurementSpec.to_dict()`를 보존하면서 root의 복원된 `to_dict()`와 단순 객체/JSON 비교하면 offset 표현만 다른 정상 원본도 거절합니다.

**실행한 pure probe** (`.venv/Scripts/python.exe -B -`; DB/네트워크 호출 없음): 기존 `T/infra/test_passive_measurement_store.py`의 spec을 `+09:00`으로 변환하고 실제 `_loads(_dumps(spec))`로 왕복했습니다.

```json
{
  "spec_objects_equal": true,
  "to_dict_objects_equal": false,
  "input_accepted": "2026-09-09T19:00:00.123456+09:00",
  "stored_accepted": "2026-09-09T10:00:00.123456+00:00"
}
```

**Disposition: accepted 설계 보완.** 원문 보존과 의미 비교를 분리합니다. 원본 bytes/digest는 증거로 유지하되, root 대사는 양쪽을 같은 기존 codec 정규화/엄격한 validated spec 기준으로 비교해야 합니다. 같은 instant의 offset/소수초 표기 차이는 허용하고 실제 q/book level/context/model/지평 차이는 거절해야 합니다. duplicate JSON keys/비유한값/필드 누락을 느슨한 dict 비교로 통과시키지 않습니다. 기존 `test_equivalent_offset_spec_is_idempotent_and_precision_is_exact` 계약을 유지합니다.

## C. PIT: “기대대상이 보임”과 “그 측정이 보임”은 별개입니다

`P/infra/passive_measurement_store.py:516 sample_cohort`와 기존 테스트 `:158`, `:172`는 각각 **미래 completion이 과거의 known missing을 지우지 않음**, **미래에 처음 알려진 birth가 과거 cohort를 검열하지 않음**을 검증합니다. 새 enrollment reader도 이 두 방향을 모두 유지해야 합니다.

| as-of t에서의 사실 | 필요한 처리 |
|---|---|
| enrollment가 t까지 유효하게 알려졌고 original deadline > t | 아직 미성숙. 성공/결측 분모 모두에 넣지 않음 |
| enrollment가 t까지 유효하게 알려졌고 deadline ≤ t, root 없음 | known missing으로 포함. 기존 성공7만 추정 금지 |
| 위와 같고 root는 있지만 t에서 측정 revision/coverage/visibility가 미완료 | known missing 유지. 최신 head의 성공 여부로 과거를 고치지 않음 |
| enrollment 자체의 **확인된 최초 지식 시각이 t 이후** | 미래 birth. 과거 집합에 넣거나 결측으로 검열하지 않음 |
| enrollment의 필수 시각이 손상/누락돼 as-of 적격 여부를 판별할 수 없음 | 명시적 unknown/source unavailable. 정상 과거 부재·비대상으로 간주해 성공7만 소비하지 않음 |
| 알고 있던 legacy 대상의 원 spec/root가 t까지 확보되지 않음 | unknown. 나중에 생긴 root로 과거 unknown을 성공으로 재작성하지 않음 |

따라서 제안의 **“clock invisible이면 unmeasured”는 이미 알려진 기대대상에 대한 측정 root의 가시성에 적용**하는 것이 분명해야 합니다. 미래 enrollment까지 무조건 missing으로 세면 후일 조회가 과거 결정을 바꾸는 반례가 됩니다. enrollment seal이 NULL이거나 미래인 경우에도 이를 즉시 legacy 대상처럼 취급하는 우회를 만들면 안 됩니다. source commit은 있지만 당시 visibility를 입증할 수 없는 경우와 확인된 future birth를 구분하십시오.

현재 `store.read(id)`(`:346`)는 `_head`의 최신 revision을 읽는 **as-of API가 아닙니다.** spec 원본 비교에 사용할 수 있어도, 그 반환 객체가 존재한다는 사실을 과거 시점의 root 존재/성숙/가시성 증명으로 사용하면 안 됩니다. 성공 여부는 기존 as-of cohort의 revision-chain 필터가 소유해야 합니다.

## D. Legacy fallback의 두 가지 우회

**1. `visible enrollment 없음`을 `enrollment 없음`으로 착각하는 우회.**

legacy query를 `LEFT JOIN (visible enrollments)`로 만들면 실제로 enrollment가 있지만 unsealed/future/conflicting인 새 주문이 legacy로 빠져 root 원본만으로 통과할 수 있습니다. legacy 후보 자격은 원장에 **enrollment 자체가 전혀 없음**이어야 합니다. 그 뒤 legacy 자신의 최초 지식 경계를 별도로 판정합니다. 새 enrollment가 있으면 언제나 그 강한 계약을 사용해야 합니다.

**2. 정확한 token이라도 당시 존재 시각을 증명하지는 않습니다.**

`passive_cost_context=sha256(context)`는 대상 conditioning 증거입니다. `execution_cost_basis` substring/LIKE 매칭 대신 comma token의 정확한 key/value를 파싱하고, 중복 충돌 token은 unknown으로 처리합니다. ENTRY action으로 한정해야 하며 보호 주문/ADD/임의 parent facts를 legacy 대상으로 세면 안 됩니다. marker가 없는 주문을 전부 unknown으로 넣는 것도 과거 비대상을 분모로 발명하는 것입니다.

token이 일치하는 과거 order facts의 approved_at만으로 당시 물리 가시성을 주장해서는 안 됩니다. 확인 가능한 prepared/available/write/visibility 근거를 사용하고, 증거가 부족하면 해당 수준을 unknown으로 남기십시오. `P/infra/effect_store.py`의 `_ensure_order_facts`와 transition 시각은 이미 구분됩니다. 새 migration 시각을 과거 대상의 최초 시각처럼 backfill하지 않습니다.

legacy root가 있더라도 id/context/model/owner/q가 맞는 원본이며 시각 계약을 충족하는지 검증해야 합니다. 이후 나타난 root의 새 deadline/book으로 과거 unknown을 지우지 않습니다. root가 없으면 새 book 소급 복구 금지라는 제안에 동의합니다. 정확한 최초 지평이 없는 legacy를 현행 설정의 120초로 지어내는 것도 피해야 합니다. 정책적으로 unknown을 언제 비교 불가로 취급하는지는 명시하되, “성숙을 입증했다”고 표현하지 않습니다.

## E. 두 DB 대사는 집합의 교집합이 아니라 결측을 보존하는 결합입니다

- 기존 root cohort가 가진 known missing은 그대로 남기고, 성숙 enrollment 중 root가 없거나 불일치하는 ID를 추가합니다. enrollment에 매칭되는 성공 root만 뽑는 교집합 구현은 기존 root 쪽의 실패·legacy 결측을 지워 또 다른 선택편향을 만듭니다.
- 성공 표본은 observation ID당 한 건입니다. enrollment 행+root 행을 2개로 세거나 revision을 합산하지 않습니다. 현재 sample_count 하한은 그대로 7이며 독립성 증명이 아닙니다.
- 새 enrollment reader와 측정 cohort reader는 같은 명시적 cutoff를 사용해야 합니다. 읽는 중 뒤늦게 root가 COMMIT돼도 적격 revision의 가시성 경계가 소비를 결정합니다. 같은 VirtualClock instant 안에 쓰기를 허용하는 concurrency 테스트에서는 순서를 바꿔도 **없는 기대대상을 성공 집합으로 은폐하는 방향**이 없어야 합니다. 두 별도 connection 조회를 하나의 원자적 snapshot이라고 보고하지 않습니다.
- root 없는 enrollment가 남아 비용 추정이 계속 미측정인 것은 이번에 선택한 repair 제외 범위의 결과입니다. 이를 성공 표본 이식·대상 삭제·deadline 재설정으로 해소하지 않습니다. 기존 all-history 영구 결측 정책을 바꾸는 별도 슬라이스로 확장하지 않아도 됩니다.

## F. Seal·보호 경계

`P/infra/effect_store.py:5972 _seal_effect_transition_visibility`는 BEGIN IMMEDIATE **후** clock을 읽고, 모든 seal을 한 transaction에서 씁니다. 기존 `_seal_after_commit(:5939)`는 source COMMIT 이후의 seal 실패를 fail-soft로 처리합니다. enrollment를 이 방식에 추가하는 방향에 동의합니다.

- available ≥ spec/decision에 사용한 지식, written ≥ available, visible ≥ written/available/실제 write-fence clock을 보장해야 합니다. 기존 effect 시각은 epoch seconds REAL이고 measurement store 시각은 microseconds INTEGER입니다. 새 enrollment 열의 단위를 명시하고 경계에서 변환해야 합니다. 두 표현을 그대로 MAX/비교하면 잘못된 가시성이 생깁니다. offset·microsecond 경계와 read-lock 대기 후 clock 표본을 검사하십시오.
- source COMMIT 이후 seal 실패는 enrollment 원본을 잃지 않아야 하며, prepare를 “rollback됐다”고 보고하거나 새 시각으로 재등록하면 안 됩니다. read-only 조회는 schema 생성/시각 보간을 하지 않습니다.
- enrollment 추가 검증/codec 오류를 공유 sealer에 배치하면 같은 transaction의 기존 fill/transition seal까지 rollback될 수 있습니다. 원본 검증은 source-write/read 경계에서 하고, 새 seal 작업이 accepted fill의 필수 대사 경로에 전파되지 않는지 확인해야 합니다. 특히 legacy clock 손상 때문에 모든 fill 가시성이 멈추는지 검수하십시오. 이것은 구현에서 재현된 새 결함이 아니라 공유 sealer 변경의 영향 범위입니다.
- `_process_intent`의 accepted CLAIMED 조기 dispatch→`_resume_passive_claim`/`_drive_passive_entry`→tape 대사·STOP 우선 순서를 유지합니다. 새 expectedspec reader는 신규 비용 추정 및 필요한 후속 선택에만 연결해야 합니다. birth 재시도나 spec factory를 accepted 대사 이전에 넣지 않습니다. measurement source 불가가 신규 maker 선택을 미측정으로 만들 수는 있어도, 이미 체결된 q/fee/protection의 대사를 막으면 안 됩니다.
- measurement root를 실제로 쓰는 `store.open(originalspec)` 실패는 계속 fail-soft여야 합니다. 이때 **빠지는 것은 root이지 기대대상 존재가 아님**이 새 원자성 계약의 성공 기준입니다.

## G. lead 구현 후 최소 REFUTE 벡터

1. 현재 7성공+8번째 birth 실패 반례: root 없음·기대대상 있음·기한 후 missing 1, consumer statistics=None. 기존 fill/보호 계속.
2. prepare statement별 실패: 승인/예약/outbox/원본 enrollment가 함께 rollback. COMMIT 성공→open 전 crash는 기대대상만 남음.
3. exact duplicate/변경 spec/생략 spec/legacy duplicate 각각 원본·시각 보존 또는 명시 충돌. 새 row 추가0·예약 중복0.
4. offset이 다른 같은 instant는 root와 일치; 실제 q/deadline/book/context 변경은 불일치. malformed JSON/clock은 명시 미측정.
5. known enrollment·future completion·future birth·unsealed enrollment·legacy future root를 각각 t−1µs/t/t+1µs로 확인. 과거 known missing 불변, future birth의 과거 검열0.
6. 새 invisible enrollment가 legacy fallback으로 우회하지 않음. 정확한 marker/오염된 중복 marker/비ENTRY/marker 없음 분리.
7. root COMMIT 뒤 ACK 실패·seal 실패·재시작·중복 읽기에서 원본/분모/1root 단위 불변. 자동 full-root repair가 없다는 범위 유지.
8. accepted NEW/PARTIAL 및 accept→NEW crash 복구에서 enrollment missing/corrupt/source error를 주어도 기존 maker q·STOP·fee·cancel cutoff·잔여 정산을 보존.

**최종 판정:** 원자성 대안은 근본원인에 맞습니다. raw codec 비교 반례는 실제 확인했고 즉시 보완이 필요합니다. 나머지는 기존 호출·저장·가시성 구조에서 도출한 구체적 설계 실패 벡터이며, 작성 중 새 구현의 확정 finding으로 부르지 않습니다. no env·원본 spec 보존·legacy unknown·full-root repair 제외·accepted fill 보호 유지에 동의합니다.
