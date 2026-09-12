---
type: review
status: complete
updated: 2026-09-11
tags: [crypto, s12, dx00, researcher, source-identity]
---

Fermat researcher(동일 native 모델의 맥락 독립 검수)가 반환한 읽기 전용 검수 결과입니다. 파일 쓰기·SQLite 연결·프로세스 조작·frozen module import·runner/테스트 실행은 하지 않았습니다. 대표님 상태 확정 후 마무리 지시에 따라 추가 검수는 종료했습니다.

원본 기준 디렉터리 `S`는 `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/`, `R`은 그 아래 `historical_full_pair_20260911/runner_source.py`, `F`는 `historical_arms_20260911/arms/B/00_auto_trade/src/auto_trade/`입니다.

| 검증 항목 | 실제 결과 |
|---|---|
| Python 파일 수·저장 hash map 대사 | A329/329, B329/329 일치 |
| 보존 source_before/source_after | 663항목 동일, runtime329항목 |
| 원본 runtime ↔ B | 329/329 일치 |
| 원본 runtime ↔ A | 328/329 일치 |
| A/B 실제 차이 | entry/execution_policy.py 한 파일·한 구간 |
| 입력 manifest5개 | 파일 SHA256·manifest digest·content digest 각각5/5 일치 |

B 정책 `entry/execution_policy.py:260`은 PASSIVE_THEN_TAKER를 반환하며 A의 같은 위치는 `_taker("ab_common_measurement_taker", comparison=comparison, passive_candidate=candidate)`입니다. 앞259줄·뒤77줄은 동일합니다. 검증 계약은 `R:33`, 선언 결속은 `R:103`입니다.

선언과 일치한 실제 파일 해시:

```text
source_hashes.json: f4fa0e74d209d7a8d69d0ddb3762bcd21078347c48b06b173074bd85067d3f2f
historical_midnight_full_engine/source.zip: 796dbb65f84a5e465688cc165c5ceb4afac2104f166b064ef57976a57a88eb54
historical_full_pair_20260911/runner_source.py: 89eeb50f8b5e8c08183c53f3091e5d4582c9f7d9255c684db837004b2d90b571
historical_protocol_refute_20260911_actual_geometry.json: 99d0a007e42ad89f8b9e59d9c1657227c60614e864d71efba12b9d3f4475a885
historical_inputs_20260911/merge_validation.json: 16edf0ff89f762a5394feac7dae5d7544d869c5dca5c7893fc756b1a97f6e9ba
```

manifest는 총1,042,727바이트만 읽었습니다. 목록상 present object는 각637개로 선언과 같지만 객체 전체3,185개의 실제 바이트를 이번에 재해시하지 않았습니다. 재계산 universe digest는 `f84c759fbcbd4f9de4876ec46b6249b822bb2bdbdb4871709fa623b955c6f0c9`, data identity는 `ecd0ffe817252b0e1840fac6e7b7d197370ec910c9074f388247897d4c67ae6d`이며 geometry와 일치했습니다. 계산 계약은 `F/replay/dataset.py:740`, `F/replay/universe.py:80`입니다.

**범위를 구분해야 하는 차이:** resource/full runner 자체는 다릅니다. full에는 runner 사본 보존·해시 대상 변경·7일 달력 검사·공유seed 검사가 추가되어 있습니다(`R:55`, `:115`, `:182`). 현재 runner 파일은 full 보존 runner와 같습니다. geometry 내부 source map은 최종 B와 `replay/report.py` 한 파일이 다릅니다. 해당 교정 이력은 `S/historical_results.md:53`에 있으나 이번 검수는 이전/이후 report diff와 시간축 재생성을 수행하지 않았습니다. 이를 입력·시간축 결함으로 단정하지 않으며 모든 생성소스가 동일하다고도 하지 않습니다.

trial 정적 지도: `R:120`은 기존 historical_trials DB, `R:121`은 `s12-core5-fixed-20260911` campaign을 지정합니다. `F/replay/experiment.py:602`에서 A/B를 둘 다 사전 등록하고 `:641` 이후 A→B 순서로 실행합니다. 따라서 resource2+full2=등록4행이며 full B는 대기 중일 수 있습니다. 이 사실은 lead가 읽기 전용 trial 복사본의 실제4행으로 별도 확인했습니다. `F/learn/trials.py:383`이 스키마 근거입니다.

실행 명령 유형은 `Get-Content`, 지정된 경로의 `rg --files`/`rg -n`, `@'…'@ | python -B -`이며 stdlib hashlib/json 및 읽기 전용 open으로 재해시·digest 재계산·줄 비교를 수행했습니다. 검수 agent의 stdout 전체 명령 본문은 별도 파일로 제출되지 않았습니다. 이 파일은 agent의 보고를 보존하며 동일 명령의 lead 재실행으로 표시하지 않습니다.

미검증: ZIP 내부 멤버 재추출, 입력 객체 전체 현재 재해시, 예정 시간축 재생성. 실제 runtime/trial/경제값은 이 검수 범위 밖이며 lead의 `status_evidence.json`이 별도로 소유합니다.
