# Independent acquisition / merge REFUTE — 2026-09-11

**판정: 검사한 취득 스크립트와 완료된 취득물에서 수정이 필요한 데이터 오표기·무결성 결함은 발견하지 못했습니다.** Accepted product defect 0건입니다. 병합 스크립트는 정적 계약 검수를 마쳤으나, 이 기록 시점에는 lead의 전체 tape 검증이 진행 중입니다. 이 보고서는 historical replay 또는 경제 비교의 통과 선언이 아닙니다.

범위: `historical_acquire_20260911.py`, 기존 `replay/dataset.py`·`loader.py`·관련 driver guard, 생성된 declaration/source_lineage/events 및 10개 취득 manifest. 추가 요청에 따라 `historical_merge_validate_20260911.py`와 보존 funding 응답을 확인했습니다. replay 기간 산정은 Euclid 소유로 제외했습니다. 감사 중 네트워크·DB·봇 실행·취득 중단·원본 수정은 없었습니다. 감사 스크립트/결과만 허용된 `historical_acquisition_refute_20260911*` 경로에 썼습니다.

## 실행 증거

- `.../historical_acquisition_refute_20260911_probe.py`: exit 0. 보존 원본 12개 manifest의 digest/파일 해시를 재확인하고, 선택된 **고유 입력 882개**를 원본 manifest의 크기·SHA와 대조했습니다. 충돌 0건입니다. 고유 입력 전부 canonical CSV/header parser를 통과했고 심볼/시리즈/TF별 57개 표본은 행 파싱까지 확인했습니다. 봉 표본의 실제 epoch millisecond 일자 범위를 검사했습니다. 이 초기 실행의 events는 증가 중인 파일의 완결된 줄 prefix를 고정했습니다.
- `.../historical_acquisition_refute_20260911_final.py`: exit 0. 취득 완료 후 **10개 manifest, PRESENT 3,700개, MISSING 10개**를 재검사했습니다. PRESENT 전량의 실제 크기/SHA, CSV 헤더/ZIP member 이름, 계획 좌표, 출처 이벤트를 대조했습니다. **1,407개 복사본**은 원본과 일치하고 **2,293개 신규 다운로드**는 보존된 공표 CHECKSUM·GET body SHA·파일 SHA가 일치합니다. 사전 metadata에도 포함된 245개 파일 인스턴스는 그 SHA와 추가로 일치합니다. 중복 base/tape 파일은 별도 인스턴스로 집계했습니다.
- 전체 취득 events SHA256: `4b9b04b0e2843eb0ca37ccd08af26b8420f3ebe6fef6af3140021ed6b822d71c`.
- 취득 결과 JSON SHA256: `c1a6982ecaf1d044817210fdef71fef3b59411028303eff3860ffc72a3691f0b`.
- 보충 조사: 다섯 funding capture의 raw body SHA·행 수·원시 시각 간격을 확인했습니다. 감사에 읽은 현재 `dataset.py`, `loader.py`, `driver.py`는 frozen arm B와 바이트 동일합니다. 증거는 `historical_acquisition_refute_20260911_supplement.json`에 보존했습니다.

## Accepted — 실제 확인된 경계

1. **9월 funding archive 결측은 실제이며 유지됩니다.** 5심볼 × base/tape = 10개 MISSING, 대응 GET 404까지 확인했습니다. 취득 결과도 `REQUIRES_MERGE_AND_COVERAGE_VALIDATION` 상태로 남아 있습니다. 결측을 PRESENT로 바꾸는 경로는 관찰되지 않았습니다. 병합은 별도 `CapturedFundingFile`을 붙이고 기존 `_refuse_incomplete_dataset()`와 `captured_funding_covers_missing()`를 호출합니다.
2. **funding 요청 limit=1000과 실제 수신 행 수는 다릅니다.** 각 심볼은 500행/500facts입니다. 실제 범위는 2026-03-28 16:00 UTC부터 2026-09-11 00:00:00.008 UTC까지로 필요한 입력 기간을 감쌉니다. 엄격 증가하고 인접 시각 차이는 28,799,974–28,800,016ms입니다. 정확한 8시간으로 시각을 정규화하거나 1,000행이라고 보고해서는 안 됩니다. 현재 capture 파일은 원시 시각과 실제 행 수를 올바르게 보존합니다. 코드 결함 판정은 아닙니다.

## Rejected — 반증한 결함 가설

- **복사하면서 다른 심볼/기간/시리즈로 재표기한다:** `historical_acquire_20260911.py:54`의 키는 symbol/series/interval/partition이며 충돌하는 보존 SHA는 거부합니다. 실제 882개 원본 identity, ZIP member, 모든 최종 계획 좌표가 일치합니다. ETH의 원래 짧은 relative path도 동일 canonical filename으로만 이동했습니다.
- **원본 bytes 또는 정규화한 CSV가 새 공표 원본인 것처럼 섞인다:** `:65`의 copy SHA 대조와 실제 전량 바이트 대조가 통과했습니다. 신규 bytes도 `dataset.py:1219`·`:1326` 공표 SHA 대조를 거칩니다. 기존 bytes는 retained-copy 출처로 분리되어 있으며 이번 감사는 보존된 기록보다 강한 과거 원본 인증을 주장하지 않습니다.
- **과거 mark seed가 빠지거나 tape 범위를 전체 warmup으로 오표기한다:** canonical `DatasetSpec.plan()`의 prior 1m mark seed가 base 07-23, tape 09-01에 실제 포함됩니다. base 628개/tape 114개 계획을 5심볼 모두 재계산해 declaration과 비교했습니다. tape는 09-02부터 09-09까지 8개 일 파티션만 명시됩니다.
- **공통 exchangeInfo cache의 동시 초기화가 서로 다른 규칙을 붙인다:** `historical_acquire_20260911.py:181`에서 worker 생성 전에 응답을 확보합니다. 10개 dataset과 common 파일이 실제 동일 SHA이며 core5를 포함합니다. receipt는 원래 수신시각을 보존하고 `SNAPSHOT_AT_DOWNLOAD`를 명시합니다.
- **5개 worker가 같은 목표 파일에 쓴다:** 생성된 모든 base/tape 경로를 canonical 계획에서 재구축해 유일성을 확인했습니다. 심볼을 포함한 dataset_id와 root가 분리되고 각 worker의 local lookup도 별도 사본입니다. 실제 공유 파일 충돌 증거가 없습니다.
- **병합이 원본 결측·source identity·isolated book을 지운다:** 병합 스크립트는 acquired manifest SHA/digest/symbol, base+tape membership과 좌표, 동일 entry 및 venue snapshot을 검증합니다. 결측은 원래 entry로 남고 `captured_depth`를 붙이지 않습니다. 과거 두 호가 스냅샷을 연속 L2로 승격하는 경로가 없습니다.

## Uncertain / 완료 범위 제한

- 기존 복사본 전체에 대한 공표 SHA 재조회는 수행하지 않았습니다. 원본 manifest와 bytes 동일성은 검증했으며, 신규 GET과 겹치는 사전 metadata만 이번 공표 SHA 증거를 갖습니다. 이 차이를 숨기지 않은 현행 lineage는 적절합니다.
- 실제 L2/queue history 및 당시 수신 지연은 이번 입력으로 복원되지 않습니다. `MODELED`·`ARCHIVE_EVENT_TIME_ASSUMED` 등급이 필요하며 현재 선언에 있습니다.
- funding consumer의 coverage는 검증된 응답의 첫/마지막 settlement와 archive overlap을 바탕으로 합니다(`loader.py:580`, `:795`, `:879`). 독립된 거래소 원장과의 완전성 대사를 의미하지 않습니다. 실제 capture 간격에서 빠진 8시간 구간은 관찰되지 않았지만 당시 publication latency는 미확인입니다.
- lead의 새 병합 스크립트는 전체 봉 calendar, typed tape 행·ID 연속성·일자 범위, funding conflict를 검사합니다. 이 감사는 그 비싼 전체 tape 작업을 재실행하지 않았으며, `merge_validation.json`의 최종 결과를 통과로 선인정하지 않습니다. 정적 확인한 병합 스크립트 SHA는 `3efcc2e9e5476f70dbb7d2cc0b990777c0dc82dd1ce836ffa469590dae758b78`입니다.

산출물: 같은 접두사의 `_probe.py`, `_raw.json`, `_final.py`, `_final.json`, `_supplement.json`. 초기 prefix 조사에서 이후 생성된 파일 1개는 미확인으로 남겼고, 최종 3,700파일 조사에서 모두 해소했습니다.
