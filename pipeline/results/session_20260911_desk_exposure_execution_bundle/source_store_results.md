---
type: session-result
status: semantic-revision-and-bounded-store-api-tested
updated: 2026-09-12
tags: [crypto, dx01, source-availability, infra, qa]
---

# DX01 SourceAvailabilityStore

최신 인계: semantic revision과 exact raw receipt 분리, 관측점 그룹 기준 제한 조회 구현·검증을 완료했습니다. 최종 **230 passed in 16.24s**입니다. 아래 초기 176개 기록의 API·행번호·hash는 당시 이력이며 현재 계약은 이 절과 [provider_results.md](provider_results.md:7)가 대체합니다.

2026-09-12 후속 확인: source 코드 쓰기는 종료한 상태입니다. 이후 배정된 campaign risk 및 ENTRY/ADD app 연결의 API·검증·쓰기 인계는 [risk_results.md](risk_results.md:7)에 기록했습니다. 아래 230개 source 결과와 후속 app 테스트 수는 별개입니다.

```python
SourceAvailabilityStore(path, *, clock=..., read_only=False)
source_revision_id(availability, *, value, coverage_domain) -> str
store.append(availability, *, raw_payload: bytes, value, coverage_domain) -> SourceAvailability
store.latest(identity, *, decision_at) -> SourceMetricRead
store.history(identity, *, decision_at, limit: Optional[int] = None) -> tuple[SourceMetricRead, ...]
store.catalog(*, decision_at, asset: Optional[str] = None,
              metric: Optional[str] = None) -> tuple[SourceMetricRead, ...]
source_catalog.availability_for(symbol, *, decision_at) -> tuple[SourceAvailability, ...]
store.append(**parsed.append_arguments())  # freeze→새 exact JSON dict/list 트리
```

`SourceMetricRead`는 availability/value/status/reason에 `recorded_value`를 포함합니다. recorded_value는 과거 표시용이고 결정 허용 여부는 value/availability로 판정합니다. read_only constructor는 파일 생성·migration·seal 없이 읽습니다. [읽기 모델](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:28), [constructor](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:125).

동등 point는 value/domain/population 및 의미 metadata가 같으면 raw serialization이나 응답의 다른 point 변경으로 새 개정이 되지 않습니다. 실제 다른 value/domain/population 및 순서가 입증되지 않은 true revision은 합치지 않습니다. exact raw는 SHA256별 보존하고 incoming metadata의 raw_digest로 receipt에 결속합니다. 새 receipt는 자기 post-commit seal 이후에만 원문 시점 증거로 사용하며 원 point의 가시 시각을 빌리지 않습니다. 최초 expiry를 연장하지 않고 reopen/retry·같은 seal 시각·미봉인 future expiry·clock 역행에서도 소급 노출을 막습니다. vendor 순서를 발명하지 않습니다. [공통 의미 hash](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:81), [append/seal](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:219), [영구 적대 fixture](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:23).

Desk는 `history(..., limit=360)`으로 최신 360개 observation_key 그룹을 선택합니다. 반환은 과거→현재 순이며 선택 그룹의 모든 visible revision/alias를 비교합니다. None은 전체 history, 양의 정수만 허용합니다. 제한 결과를 전체 retention/coverage로 해석하지 않습니다. 같은 시각의 서로 다른 관측 좌표는 history 경계에서 coordinate로 페이지를 결정하고 latest에서는 unknown으로 보존합니다. catalog의 asset/metric은 정확 문자열 교집합이며 provider/chain/population/version을 합치지 않습니다. 후보 metadata를 인덱스로 조회하고 선택된 value만 decode합니다. [history/catalog](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:445), [제한 조회 fixture](../../../tests/auto_trade/infra/test_source_availability_queries.py:51).

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/infra/test_source_availability.py tests/auto_trade/infra/test_source_availability_equivalence.py tests/auto_trade/infra/test_source_availability_queries.py tests/auto_trade/observe/test_market_data_providers.py tests/auto_trade/app/test_source_catalog.py tests/auto_trade/app/test_source_catalog_bootstrap.py
# 230 passed in 16.24s
```

검증은 작은 fixture·임시 SQLite만 사용했습니다. partial response/domain, same point/other point changed, exact receipt, 재열기, expiry, no backdating, 모든 경쟁 revision 보존을 검증했습니다. 4그룹 임시 EXPLAIN에서 observation_time/visibility MAX 인덱스 사용을 확인했습니다. 최초 writable schema upgrade의 대형 DB backfill 시간과 운영 throughput은 미측정입니다. 운영 DB·S12·heavy replay·ollama·추가 외부 요청은 실행하지 않았습니다. 별도 맥락 검수의 2개 인과성 S1을 반례 실패→수정→전량 통과로 처리했습니다. 전체 provider/heatmap 독립 계약 검수와 유료 접근 실증은 후속 미충족입니다. 상세 파일 목록·API·역할·외부 단발 probe 증거는 [provider_results.md](provider_results.md:31)에 있습니다.

## 초기 구현 이력 — 2026-09-11, 아래 API·행번호·hash는 당시 기준

**구현·검증: 지정 저장소/API와 실패 경로를 구현했고 관련 176개 테스트가 통과했다.** 운영 DB·collector·다른 프로젝트는 열지 않았으며 공용 모델/app/계획 문서는 편집하지 않았다. 이전 carryover inventory는 저장·인용 75곳 및 테스트 경로 대조를 마쳤다.

## 변경 파일

- `00_auto_trade/src/auto_trade/infra/source_availability.py` — 신규 저장소, 읽기 모델, 조회 helper.
- `tests/auto_trade/infra/test_source_availability.py` — fixed-clock/tmp_path 계약 테스트.
- 본 `source_store_results.md`.

검증 과정의 SQLite·pyc는 `.tmp/source-store-*` 임시 경로에만 생성했다. 제품 코드의 runtime 조립·공용 모델·운영 설정 변경은 없다.

## API 확정

`auto_trade.observe.models`의 `SourceMetricIdentity`, `SourceAvailability`, `eligible_for_decision`을 그대로 import한다. API 이견 없음.

```python
from auto_trade.infra.source_availability import (
    SourceAvailabilityStore, SourceMetricRead, read_only_source_connection,
)

SourceAvailabilityStore(path, *, clock=...)  # aware datetime 반환 callable
store.append(availability, *, raw_payload: bytes, value, coverage_domain) -> SourceAvailability
store.latest(identity, *, decision_at) -> SourceMetricRead
store.history(identity, *, decision_at) -> tuple[SourceMetricRead, ...]
store.catalog(*, decision_at) -> tuple[SourceMetricRead, ...]
store.read_only_connection()  # context manager; snapshot transaction
read_only_source_connection(path)  # 동일 helper, 없는 파일 생성하지 않음
store.close()  # 매 작업에서 connection을 닫으므로 보유 handle 없음
```

`SourceMetricRead`는 `availability: Optional[SourceAvailability]`, `value`, `status`, `reason` 네 필드다(`source_availability.py:28`).

- `history`: cutoff에 보이는 관측마다 개정 우열을 판정한 결과. 공급자 관측/모델 발행 시각 순서이며 receipt를 새 관측으로 늘리지 않는다.
- `catalog`: cutoff에 보이는 각 series의 latest 결과. 각 조회는 하나의 읽기 전용 SQLite snapshot을 사용한다. 모호한 결과의 `availability`는 `None`이다.
- `latest`: visible 관측이 없으면 `missing/no_visible_observation`; 비교 불가 maximal은 `unknown/incomparable_maximal_revisions`; 모순된 개정 증거는 `unknown/contradictory_revision_order`다. 다른 관측 좌표가 같은 최신 시각이면 임의로 고르지 않는다.
- expiry는 exact 경계 `decision_at >= expires_at`에서 `stale`. 상태·부분 coverage·미래 입력 등으로 `eligible_for_decision=False`이면 metadata는 보존하되 `value=None`이다. 유효한 관측 0은 0으로 반환한다. 미래 forecast target을 가진 이미 발행된 model은 허용한다.

## 영속·개정 계약

`source_availability.py:162` append → `:211` 별도 seal → `:244` 개정 선택 → `:302` history / `:317` latest / `:322` catalog.

| 계약 | 구현·검증 |
|---|---|
| series→observation→revision→receipt | `source_series` identity digest, `source_revisions` 복합 PK(series, observation, revision), 전역 `source_receipts.receipt_id` PK. raw는 SHA256별 원본 bytes 보존 |
| raw/coverage digest | raw SHA256 정확 비교. coverage는 `json.dumps(sort_keys=True, separators=(",", ":"), allow_nan=False)`의 UTF-8 SHA256(기본 ensure_ascii=True). value/domain은 실제 JSON 타입과 문자열 key만 수용; NaN/Inf/tuple 등 거부 |
| 값 충돌 | 기존 receipt의 다른 delivery identity/metadata와 기존 revision의 다른 raw/value/coverage/의미 metadata를 ValueError로 거부. transaction 전체 rollback |
| 재수신 | 동일 series/observation/revision의 내용이 같으면 첫 metadata·available_at·expires_at 유지. 새 receipt만 append. 반환값의 receipt_id/received_at도 첫 revision의 값이며 재수신 사실은 receipt 원장에 보존 |
| visibility | raw+normalized+receipt 첫 transaction commit/close **후** seal transaction에서 clock 호출. 시각은 UTC 정규화. 입력 availability/receipt 하한과 저장소의 이전 seal 시각보다 뒤여야 하며, 역행을 미래 시각으로 위장해 보정하지 않고 거부 |
| crash/retry | 첫 transaction만 성공하면 seal이 없어 latest/history/catalog 전부 제외. reopen은 seal하지 않음. 재수신 append가 retry 시각에 seal하며 첫 expiry는 그대로 유지. clock 예외/naive/역행/SQL seal 실패도 같은 계약 |
| 개정 우열 | cutoff-visible revision만으로 proven revision_order/supersedes 그래프 구성. 수신 순서·revision 문자열 순서 사용 없음. 늦은 구판·재수신이 신판을 되돌리지 않으며 미래 중간 개정의 관계로 과거 모호성을 소급 해소하지 않음 |
| 읽기 경계 | `mode=ro` + `PRAGMA query_only=ON` + snapshot transaction. history/catalog가 쓰기·복구를 유발하지 않음. 직접 helper SQL은 원장 감사용이며 결정 입력은 cutoff 조회 메서드를 사용 |

## 실제 검증

첫 표적 실행은 테스트 경로에 Windows 금지 문자 `?`를 넣어 1건 실패했다. URI escaping 검증 의도를 유지하면서 허용 문자 `#`·`%`로 교정했다. 이후 시계 역행·동시 중복·snapshot 반례를 추가했고 최종 실행은 다음과 같다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_source_availability.py tests/auto_trade/observe/test_source_availability_models.py tests/auto_trade/infra/test_flow_observations.py tests/auto_trade/infra/test_observation_snapshots.py --basetemp .tmp/source-store-20260911-c
```

**176 passed in 4.16s, exit 0.** raw/normalized commit 후 clock 확인, close/reopen, 미래 입력/모델, expiry exact, period/모집단/단위 격리, 개정 수신 역전·모순·비교 불가, NaN/Inf, receipt/revision 충돌, duplicate/concurrent duplicate, clock 실패, 첫 tx/seal tx 실패, 미봉인 재수신 복구, 읽기 전용 snapshot을 검증했다. 모두 fixed clock·임시 SQLite이며 외부 API 호출 없음.

```powershell
.venv/Scripts/python.exe -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/infra/source_availability.py tests/auto_trade/infra/test_source_availability.py --skip-env-keys --json
```

**`[]`, exit 0.** `.env` 키 검사는 수행하지 않았다. 두 신규 Python 파일은 `py_compile.compile(..., cfile='.tmp/source-store-static-20260911/...', doraise=True)` 및 AST/행끝 공백 검사를 통과했다.

## 소스 식별·인수

| 파일 | SHA256 |
|---|---|
| source_availability.py | `281ae5f71b46d98ed1ce5a605983cba167b746c78e6b836bf781adf5e6d7906d` |
| test_source_availability.py | `9c8b5e58608ddc482830ec29fb69b64bacfa3c3b85596448ed748f33558e4241` |
| 공용 observe/models.py (읽기만) | `f1e6d66b23302310e7a1c7cdbbbeb8914993e89e69059b4723fc2d4e874d8950` |

공용 모델 hash는 최종 pytest 직전과 정적 검사 시 동일했다. 역할은 구현+QA 자체 검증이며 추가 agent/외부 모델 검수는 수행하지 않았다. 이 결과는 저장소 단위 계약의 완료이고 DX01 전체 수집·runtime/Desk 배선 완료는 아니다. lead는 위 API로 기존 producer/consumer를 조립하면 된다. 운영·수익 성과 판정 없음, 추가 승인/외부 의존성 없음.
