# S12 enrollment 독립 REFUTE 최종 재검증 — 2026-09-11

대표님, **이번 sidecar가 재현한 I1(S1)·I2(S1)·I3(S2)를 모두 종결합니다.** 마지막 소스로 같은 입력을 재실행했고, 추가 codec/legacy/clock 검사와 원장 mutation 대조도 통과했습니다. 원래 missing-birth S1 전체 통합 검증·accepted lifecycle 전체 회귀·historical 경제 비교의 완료를 대신하는 판정은 아닙니다.

## 실제 red → R2 → 최종

| Finding | 최초 반례 | 중간 R2 | 최종 실행 |
|---|---|---|---|
| I1 승인 A / spec B | prepare 성공, A 대상 소실 | 그대로 재현 | `ApprovalConflict`; 승인/예약/outbox/facts/projection/transition/enrollment **7테이블 변화0** |
| I2 미래 enrollment의 과거 검열 | 같은 과거 query가 빈 집합→ValueError | 해소 | 전후 모두 같은 빈 집합; 현재 cutoff에는 해당 대상 존재 |
| I3 동등한 UTC/KST spec | KST 원문만 missing | 해소 | 둘 다 samples1/missing0; canonical duplicate prepare도 원문·시각·7테이블 변화0 |

원 출력은 덮어쓰지 않았습니다.

- 최초: [probe JSON](economic_contract_implementation_refute_20260911_probe.json), [초안 검수](economic_contract_implementation_refute_20260911.md)
- 중간 R2: [R2 probe JSON](economic_contract_implementation_refute_20260911_r2_probe.json)
- 최종 같은 반례: [final probe JSON](economic_contract_implementation_refute_20260911_final_probe.json)
- 추가 **12개 검사 그룹**: [R2 checks JSON](economic_contract_implementation_refute_20260911_r2_checks.json) — legacy 실제 승인 owner/q 생성·일치/수량불일치/심볼불일치/방향불일치, canonical offset, duplicate JSON key, nonfinite, 필드 누락, NULL clock, 역행 clock, legacy context token 충돌.
- mutation/재호출 **3개 검사 그룹**: [final atomic JSON](economic_contract_implementation_refute_20260911_final_atomic.json) — context 불일치 및 중복 token은 원장 변화0, equivalent-offset 재호출도 첫 원문/clock과 모든 7테이블 변화0.

이 수를 독립 성과 표본이나 pytest 테스트 개수로 합산하지 않습니다. 모두 합성 TEMP 계약 반례/불변식 검사입니다. 추가 12개 검사와 최종 반례·mutation 검사는 **동일한 최종 5소스 hash set**으로 실행됐으며 각 실행 전후도 같았습니다.

## 실행과 범위

저장된 각 Python은 다음 명령으로 실행했고 최종 실행은 모두 exit0입니다.

```text
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_implementation_refute_20260911_final_probe.py
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_implementation_refute_20260911_r2_checks.py
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_implementation_refute_20260911_final_atomic.py
```

프로브는 실행 종료 상태이며 DB는 전부 검증된 OS TEMP 경로입니다. 소스·테스트·계획·운영 DB·collector/runtime/network/env 변경은 하지 않았습니다. 읽기 전용 inherited Astra 검수이며 다른 모델 검수 수행을 주장하지 않습니다.

추가 검사 첫 시도는 probe가 `read_only=True`에 필수인 `initialize=False`를 빠뜨려 중단됐습니다. SQLite context manager가 연결을 닫지 않아 TEMP 정리도 실패했습니다. 프로브에서만 옵션과 explicit close/commit을 고쳤고, 실패 원인은 최종 checks JSON의 `probe_setup_correction`에 기록했습니다. 이 실패를 제품 결함이나 통과 검사로 세지 않습니다.

accepted NEW/PARTIAL/accept→NEW 복구에 새 factory/reader가 대사 전에 끼어들지 않는 배선은 정적으로 확인했습니다. **이 마지막 sidecar에서 accepted lifecycle pytest 전체를 실행한 것은 아닙니다.** lead/QA의 실제 lifecycle·전체 회귀 증거와 결합해야 합니다. 자동 full-root delivery repair가 없다는 명시적 범위도 유지합니다.

## 최종 SHA와 변경 범위

검사 범위는 요청된 다음 5개 Python 소스입니다. 전체 repository 663파일 동결이라고 표현하지 않습니다.

| `00_auto_trade/src/auto_trade/` 아래 파일 | 최종 SHA-256 |
|---|---|
| `execute/passive_measurement.py` | `686d535b31108a07a8572aa94f1d26fb1dcefcdf01c65e2172e35bbfc4a95967` |
| `infra/effect_store.py` | `068824347daf10c175aba15d299ebef3f02b50854a79a39d529e9235d6b40e9e` |
| `infra/passive_measurement_store.py` | `37b79a49db0d21295a9451ac5096abe90406f764349f42ae647f361f3f4624c4` |
| `app/entry_service.py` | `9735fea9bac26b300ae8ca39726d974d7eb119c8f2200223f856ce270064342c` |
| `app/entry_execution.py` | `1a7f648ba4e425dcd5b28351aadcb9c3d2921b9cdcbba0fe5ed6c777e77680e2` |

최초 초안 probe hash set→최종은 **3/5파일 변경**: `execute/passive_measurement.py`, `infra/effect_store.py`, `infra/passive_measurement_store.py`. 두 app 파일은 최초 probe 시점부터 최종까지 동일했습니다. 중간 R2→최종은 **effect_store.py 1파일 변경**입니다. 이는 해당 두 시점 사이 hash 차이이며 전체 작업의 변경 파일 수나 라인 변경량을 뜻하지 않습니다. sidecar는 이 파일을 수정하지 않았습니다.

현재 producer의 정상 단일 호출에서 context가 실제로 어긋났다는 증거는 없습니다. I1은 잘못된 명시 spec을 공개 prepare 계약이 수용하던 검증 누락이며, 이제 이 경계가 실제 거절로 닫혔습니다. 확인된 future birth 제외와 unknown/invalid clock 불가용의 구분도 유지됩니다. 이번 검사 범위에 남은 미해결 S0/S1은 없습니다.
