# Enrollment 초안 실체 REFUTE — 2026-09-11

대표님, 초안에서 **S1 2건과 S2 1건**을 독립 TEMP API 호출로 재현했습니다. 실거래 누수·accepted 체결 손실·미래 수익 유입 S0는 이번 검수에서 발견하지 못했습니다. 이 문서는 [설계 검토](economic_contract_design_refute_20260911.md)에 대한 실제 코드 대조이며, 수정 완료 판정은 아닙니다.

실행 증거: [독립 probe](economic_contract_implementation_refute_20260911_probe.py), [원 출력·함수 원문·5소스 해시](economic_contract_implementation_refute_20260911_probe.json). 명령은 `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_implementation_refute_20260911_probe.py`, exit0입니다. 이 실행 동안 검사한 5개 구현 소스는 해시가 동일했습니다. QA가 편집 중인 테스트 전체를 동결했다고 주장하지 않습니다. 모든 DB는 실제 `tempfile.TemporaryDirectory` 아래에서 생성·종료했습니다. 새 raw data·운영 상태·network·env·소스·테스트·계획 변경은 없습니다. 결과는 합성 계약 반례이며 historical 성과가 아닙니다.

`P/` = `00_auto_trade/src/auto_trade/`. 줄 번호는 초안 조회 당시이며 JSON의 함수 원문/해시가 해당 반례의 정확한 버전을 보존합니다.

## I1 — accepted S1: 승인 cost context와 enrollment context가 불일치해도 prepare 성공

**코드:** `P/infra/effect_store.py:4397` 검증은 spec 타입·ENTRY·ID/symbol/side/q·accepted 시각을 검사하지만, 승인 cost basis의 context와 spec context를 대조하지 않습니다. 기대대상 reader `:4326`은 enrollment.context_key로 선택하며 legacy `:4345`는 enrollment가 하나라도 존재하면 제외합니다.

**실제 재현:** 기존 `_order()`로 만든 실제 risk 승인/order/reservation을 사용했습니다. immutable order의 `execution_cost_basis`는 정확한 `passive_cost_context=sha256('context-A')` token이며, 다른 모든 결속 필드는 같고 spec.context_key만 `'context-B'`입니다. 공개 `EffectStore.prepare(..., passive_measurement_spec=wrong)`가 acquired=True로 성공합니다. 지평 이후 `passive_measurement_expectations('context-A', as_of)`는 **오류 없이 빈 tuple**이고, context-B 조회에는 해당 ID가 나옵니다.

**결과:** 승인에 선언된 A cohort에서는 대상 존재가 다시 소실됩니다. 기존 성공7만 소비되는 원래 S1과 같은 방향입니다. SQL tamper·삭제를 사용하지 않았습니다. 다만 오류 있는 spec 생산자를 주입한 **공개 계약 검증**이며, 현재 `_passive_measurement_spec`가 정상 단일 호출에서 A/B를 서로 다르게 만드는 경로까지 발견했다는 주장은 하지 않습니다.

**최소 보완 의견:** 원 승인에 정확한 context token이 있으면 새 enrollment context와 일치하도록 prepare에서 결속합니다. 충돌·중복 context token을 성공 등록으로 취급하지 않습니다. 읽기 쪽에서도 승인 A 대상이 다른 context의 enrollment 때문에 legacy 목록에서 조용히 빠지는 상태는 unavailable/conflict로 드러나야 합니다. token 없는 과거 직접 호출/legacy의 허용 정책은 구분하되, 이미 명시된 token을 무시하지 않습니다. 재현 명령 JSON의 `wrong_context_*`가 판정 근거입니다.

## I2 — accepted S1: 미래 COMMIT가 과거 기대대상 조회를 오류로 바꿈

**코드:** `P/infra/effect_store.py:4334`는 먼저 spec.deadline≤as_of인지 확인한 다음 세 시각 중 하나라도 cutoff 이후면 `mature measurement enrollment visibility is unverified`를 발생시킵니다. 확인된 future birth와 손상/unknown clock을 분리하지 않습니다.

**실제 재현:** 승인 시각 t0에서 spec을 고정(deadline=t0+10초)합니다. t0+20초 조회는 빈 tuple입니다. 그 뒤 effect 지식 clock=t0+30초에서 **동일 spec으로 공개 prepare**를 수행해 원장과 enrollment를 COMMIT합니다. 이는 spec 작성 후 원장 lock/쓰기 지연의 경계를 모델링한 API 반례입니다. 똑같은 t0+20초 조회가 이후에는 ValueError로 바뀝니다. t0+30초 현재 조회는 정상적으로 그 ID를 반환합니다.

**결과:** 소비자는 이 오류를 `passive_measurement_source_unavailable`로 바꾸므로 미래에 알려진 후보가 과거 비용 추정을 검열합니다. 미래 가격·수익을 직접 읽어 이득을 만든 S0 증거로 분류하지 않았습니다. 그러나 as-of 재현과 정책 선택에 영향을 주는 S1입니다. 현재 단일 chronological 실험의 미래 상태를 미리 주입했다는 주장이 아니라, 이후 같은 as-of를 재조회할 때의 불변성 반례입니다.

**최소 보완 의견:** 완전한 유효 시각이 입증하는 future enrollment는 과거 membership에서 제외합니다. NULL/비유한/역행 등 **판별 불가능한 시각**은 unavailable을 유지합니다. 이미 알려진 enrollment의 root completion만 미래인 경우는 기존대로 known missing이어야 합니다. 기존 `test_candidate_with_future_birth_knowledge_does_not_censor_past_cohort`를 expected source까지 확장하고, legacy prepared transition이 늦게 알려지는 동일 경계도 점검해야 합니다. JSON의 `future_before/after/current`가 판정 근거입니다.

## I3 — accepted S2: 동일 instant의 offset 차이로 정상 root를 missing 처리

**코드:** `P/infra/passive_measurement_store.py:581`은 `actual.to_dict() != original.to_dict()`를 사용합니다. 기존 measurement codec은 시각을 UTC로 정규화하지만 enrollment는 입력 `to_dict()` 원문을 보존합니다.

**실제 재현:** 같은 spec을 KST offset으로 open하고 실제 tape로 완료한 뒤, 동일 t에서 두 기대대상으로 대사합니다. UTC 기대 spec이면 samples=1, missing=[]입니다. **동일 instant·동일 값의 KST spec이면 samples=1, missing=['candidate-1']**입니다. 복원 spec 객체와 KST spec의 equality는 True입니다. 즉 없는 데이터가 아니라 직렬화 표현 차이입니다.

**결과:** 호출자가 missing IDs를 보므로 통계는 미측정으로 바뀝니다. 정상 기본 exchange clock이 UTC인 경우까지 반드시 막힌다고 확대하지 않습니다. 공개 aware datetime 계약의 유효 offset 입력에서 발생하는 S2입니다. enrollment의 duplicate 비교도 raw JSON 문자열이므로 같은 정규화 경계를 함께 검토해야 합니다.

**최소 보완 의견:** 원문은 보존하고, 대사는 기존 codec과 일치하는 canonical spec 또는 엄격히 복원된 값 비교로 수행하십시오. 임의 필드 삭제/시각 무시는 해결이 아닙니다. malformed payload를 통과시키지 않으면서 equivalent instant만 허용해야 합니다. JSON의 `offset`이 판정 근거입니다.

## 실체 확인으로 기각/보류한 항목

- **중복 prepare의 신규 spec 검사 누락 가설은 현재 초안에서 기각:** replay 분기 내부에서 `_ensure_passive_measurement_enrollment(..., replay=True)`를 호출한 후 COMMIT/return합니다. 실제 다른 원문은 `ApprovalConflict`가 되도록 배선돼 있습니다. 동일 instant의 표현 차이는 I3 범위입니다.
- **invisible modern enrollment가 legacy로 빠지는 LEFT JOIN 가설은 현재 초안에서 기각:** legacy는 전체 enrollment table과 조인하므로 visibility-filtered subquery 부재를 legacy로 착각하지 않습니다. 반대로 다른 context 행도 존재만으로 legacy를 배제하는 I1이 확인됐습니다.
- **기존 known-root missing 소실 가설은 기각:** `sample_cohort`는 기존 rows를 계속 순회하면서 missing set에 기대대상 결측을 추가합니다. 성공-only 교집합으로 바꾸지 않았습니다. NoneSpec legacy 기대대상의 root가 as-of에 없으면 missing으로 추가됩니다.
- **초안의 legacy trigger 없는 intent 처리:** 검토 중 `_passive_measurement_spec`의 missing-context raise가 warning+None으로 보완됐음을 소스에서 확인했습니다. 새 QA 테스트 `test_enrollment_qa_legacy_context_preserves_taker_fill_and_protection`도 작성돼 있습니다. 이 sidecar는 그 테스트의 최신 실행 결과를 확인한 것은 아니므로 완료 근거로 쓰지 않습니다.
- **accepted 보호:** `_process_intent`의 CLAIMED accepted 조기 dispatch와 maker 대사/STOP 우선 경로는 이번 배선으로 앞에 spec_factory를 호출하도록 바뀌지 않았습니다. factory는 fresh prepare, `store.open`은 PREPARED 결과 이후 fail-soft입니다. shared sealer의 새 UPDATE는 SQL MAX이며 신규 spec JSON 파싱을 fill seal 안에 추가하지 않았습니다. 따라서 설계 검토에서 우려한 JSON 파싱 실패→모든 fill seal rollback 경로는 현재 초안에서 확인되지 않았습니다. accepted NEW/PARTIAL/accept→NEW의 실제 장애 회귀 검증은 QA 결과와 결합해야 합니다.
- **auto delivery/full-root repair 없음:** 이번 범위의 명시적 제한입니다. 미구현을 새 finding으로 세지 않습니다. 불완전 enrollment가 all-history에서 남는 정책과 미래 birth를 과거에 포함하는 I2를 혼동하지 않습니다.

## 다음 재검증

I1/I2/I3 각각 독립 fixture로 현재 반례를 수정 후 재실행하고, 원본 red 출력은 보존해야 합니다. context 충돌 거절에서 예약·outbox·enrollment 모두 rollback인지, future query가 전후 동일한지, equivalent offset 정상 대사 및 실제 spec 변조 거절을 함께 확인합니다. accepted 보호 회귀는 원래 semantic R2 사례를 포함해야 합니다. 이 sidecar는 코드를 수정하지 않았고 최종 소스 고정·전체 회귀 완료를 선언하지 않습니다.
