---
type: session-result
updated: 2026-09-11
status: semantic-revision-and-bounded-store-api-tested
---

최신 인계 — **의미상 revision / 원문 receipt 분리 및 bounded store API 구현·검증 완료**. 최종 **230 passed in 16.24s**입니다. 아래 과거 provider/native 보고의 “잔여 S1”, “store 미수정”, “bounded query 후속”은 이번 결과로 대체합니다. Desk가 사용할 API는 즉시 사용 가능하며 scan.py/bootstrap/models/공유 계획은 이번 보완에서 편집하지 않았습니다.

```python
def source_revision_id(availability: SourceAvailability, *, value: Any, coverage_domain: Any) -> str: ...

class SourceAvailabilityStore:
    def latest(self, identity: SourceMetricIdentity, *, decision_at: datetime) -> SourceMetricRead: ...
    def history(self, identity: SourceMetricIdentity, *, decision_at: datetime,
                limit: Optional[int] = None) -> tuple[SourceMetricRead, ...]: ...
    def catalog(self, *, decision_at: datetime, asset: Optional[str] = None,
                metric: Optional[str] = None) -> tuple[SourceMetricRead, ...]: ...

# Desk: 최신 360개 관측점 그룹, 반환은 과거→현재 순
rows = store.history(identity, decision_at=cutoff, limit=360)
rows = store.catalog(decision_at=cutoff, asset="BTC", metric="netflow")

# 기존 scan seam / freeze→JSON append 계약 유지
facts = source_catalog.availability_for(symbol, decision_at=snapshot.captured_at)
stored = store.append(**parsed.append_arguments())
```

`limit=None`은 기존 전체 history 동작입니다. 양의 정수만 허용하며 **revision 행 수가 아닌 observation_key 그룹 수**를 제한합니다. 선택한 그룹에서는 cutoff에 보이는 모든 revision/alias를 비교합니다. 동일 관측시각의 서로 다른 그룹이 경계에서 만날 때 history는 coordinate 순서로 페이지를 결정하고, latest는 이를 `unknown/incomparable_observation_coordinates`로 반환합니다. 제한 history를 전체 보존 기간이나 exhaustive coverage로 승격하지 않습니다. 그룹 내 비교불가는 `unknown/incomparable_maximal_revisions`이며 `availability=None`, `value=None`입니다. 반환형과 기존 `read_only=True`, `recorded_value` 의미는 유지합니다. `catalog` 필터는 정확한 asset/metric 문자열의 교집합이며 provider/chain/population/version이 다른 series를 합치지 않습니다. [history](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:445), [catalog](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:477), [scan seam](../../../00_auto_trade/src/auto_trade/app/source_catalog.py:508).

이번 수정 파일:

| 파일 | 보완 내용 |
| --- | --- |
| [infra/source_availability.py](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:81) | 공통 의미 hash, 원문 receipt별 post-commit seal, legacy alias 비교, 최초 메타데이터/expiry 보존, 제한 조회·인덱스 |
| [observe/sources/provider_models.py](../../../00_auto_trade/src/auto_trade/observe/sources/provider_models.py:148) | 공통 store 계약으로 revision ID 생성. 기존 parser의 revision_data keyword 호환과 명시 thaw API 유지 |
| [app/source_catalog.py](../../../00_auto_trade/src/auto_trade/app/source_catalog.py:176) | native point도 같은 의미 hash 사용, 시각 미공개 normalized point의 formatting 재수신이 새 관측점이 되지 않도록 결속 |
| [test_source_availability.py](../../../tests/auto_trade/infra/test_source_availability.py:131) | 기존 raw-only collision 기대를 분리하고 새 receipt seal 검증, 기존 causal/read-only/recorded_value 회귀 유지 |
| [test_source_availability_equivalence.py](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:23) | 신규 raw/alias/reopen/expiry/clock 및 legacy upgrade 적대 fixture |
| [test_source_availability_queries.py](../../../tests/auto_trade/infra/test_source_availability_queries.py:51) | 신규 관측점 그룹 제한·모든 경쟁 revision·역방향 시각 수정·동률·필터·선택값만 decode 검증 |
| [test_market_data_providers.py](../../../tests/auto_trade/observe/test_market_data_providers.py:463) | JSON 표현 변경, 다른 point 변경, partial response domain 변경과 실제 store 왕복 |
| [test_source_catalog.py](../../../tests/auto_trade/app/test_source_catalog.py:428) | native full/partial 응답의 같은 mark point 보존, 다른 funding point의 실제 개정, 재열기/원문 보존 |
| 이 provider_results.md | 최신 API·검증·외부 미충족 인계 |

같은 point의 값·domain·population·관측/발행/계산 시각·상태·coverage·ordering proof가 같으면 원문 bytes와 receipt 시각이 달라도 동일 의미로 판단합니다. raw_digest/receipt_id/received_at/available_at/expiry/물리 revision_id는 의미 hash에서 제외하고, raw bytes와 incoming metadata는 별도 receipt에 정확히 남깁니다. 다른 값·domain·population/version은 합치지 않으며 수신 순서를 vendor 개정 순서로 사용하지 않습니다. onchain_source.py의 기존 point/domain 생산 계약은 그대로 재사용했습니다. 새 다운로드 과거 시점 소급 금지, issued/publication 미공개 모델의 received_only+unusable, auth_required 상태도 유지됩니다. [공통 hash](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:71), [다른 onchain point](../../../tests/auto_trade/observe/test_market_data_providers.py:487), [partial domain](../../../tests/auto_trade/observe/test_market_data_providers.py:512).

새 원문 수신은 `source_receipts.receipt_json.raw_digest`로 source_raw에 결속하고 `source_receipt_visibility`의 자기 seal 이후에만 시점별 원문 증거로 사용할 수 있습니다. 원래 point seal을 새 원문의 가시 시각으로 빌려 쓰지 않습니다. 기존 receipt에 없던 과거 seal 시각을 migration에서 만들지 않으며, 옛 receipt의 개별 seal은 해당 재시도 전까지 미확인입니다. 기존 point visibility와 exact evidence는 보존합니다. 최초 revision의 expiry를 재수신으로 연장하지 않습니다. 미봉인 legacy alias의 expiry를 이어받을 때 원본 received/available 하한도 함께 보존합니다. 같은 seal 시각에서는 **먼저 봉인된** equivalent를 메타데이터 대표로 유지합니다. Point와 receipt 양쪽의 MAX seal로 clock 역행을 거부합니다. [append/seal](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:219), [원문별 cutoff](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:23), [동률 반례](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:169), [미봉인 future expiry 반례](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:191), [receipt MAX 반례](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:212).

조회는 observation_time 인덱스로 후보를 보되 revision 선택 후 실제 관측시각이 과거로 이동하면 필요한 다음 그룹까지 계속 확인합니다. 전체 raw/구조값을 읽어 latest를 고르지 않으며 선택된 revision의 value만 decode합니다. 같은 coordinate에 revision이 많은 경우 모든 메타데이터를 비교하므로 고정 시간/행 수 상한을 주장하지 않습니다. 불명확한 revision을 성능 명목으로 버리는 cap은 없습니다. 기존 DB의 최초 writable constructor는 projection 2개와 인덱스를 원자적으로 추가하며 한 번 backfill합니다. **대형 기존 DB의 최초 migration 시간은 미측정**입니다. read-only constructor는 migration 없이 legacy fallback으로 읽습니다. 이번 작업에서 운영 DB를 migration하거나 대량 읽지 않았습니다. [selector](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:396), [역방향 시각 fixture](../../../tests/auto_trade/infra/test_source_availability_queries.py:99), [decode fixture](../../../tests/auto_trade/infra/test_source_availability_queries.py:201), [legacy read-only/upgrade](../../../tests/auto_trade/infra/test_source_availability_equivalence.py:130).

실행한 최종 검증 명령:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/infra/test_source_availability.py tests/auto_trade/infra/test_source_availability_equivalence.py tests/auto_trade/infra/test_source_availability_queries.py tests/auto_trade/observe/test_market_data_providers.py tests/auto_trade/app/test_source_catalog.py tests/auto_trade/app/test_source_catalog_bootstrap.py
# 230 passed in 16.24s
```

기존 작은 fixture와 pytest 임시 DB만 실행했습니다. 같은 seal 동률/미봉인 future expiry는 수정 전 각각 실제 FAIL을 확인한 뒤 위 전량 회귀로 통과했습니다. 추가 임시 4그룹 SQLite EXPLAIN QUERY PLAN에서 후보는 `SEARCH r USING INDEX source_observation_time`, seal clock은 각각 `USING COVERING INDEX source_visibility_clock` / `source_receipt_visibility_clock`을 사용함을 확인했습니다. 운영 throughput benchmark나 전체 회귀 통과 주장은 아닙니다.

검수 역할: 본 채널이 store/provider/native 보완 및 실제 pytest를 실행했고, Copernicus가 12개 제한 조회 fixture를 작성·검증했습니다. Fermat는 읽기 전용으로 store 인과성/alias 경계를 검수하여 위 2개 반례를 제시했고, 수정 후 추가 확정 S0/S1 없음으로 보고했습니다. 동일 모델 별도 맥락 검수이며 모델 독립 검수라고 주장하지 않습니다. **provider/heatmap 전체 독립 계약 검수는 다음 배정 대상**입니다.

외부 증거 업데이트: lead가 별도로 실행한 [public_probe/result.json](public_probe/result.json:1)을 읽어 확인했습니다. CORE5 premiumIndex+OI **10 GET, 1.812초, raw response 10개, raw/metric 합계 metadata receipt 40개, current metric 30개**입니다. 보존은 이 probe부터이며 clock은 `local_wall_no_exchange_offset_sync`입니다. 실제 native GET→sink→store 단발 증거이며 장기 retention, offset 동기화, 유료 provider 접근 증거는 아닙니다. 이번 보완에서는 새 외부 요청·credential 값 조회·runtime/S12 변경·heavy replay·ollama 기동을 수행하지 않았습니다. 유료 권한/실제 payload·모델 발행 시각/라벨 버전 실증은 여전히 미충족입니다.

이하 provider/native 이전 인계 기록은 당시의 실행·검증 이력입니다.

후속 DX01 native runtime 작업 상태: **source sink/catalog/bootstrap 및 lead scan 연결 fixture 검증 완료**. 신규 catalog 32 + bootstrap 7 및 기존 source/capture 회귀를 합쳐 **191개 작은 fixture 통과**했습니다. 실제 seal을 넘어 captured_at을 소급/진전시키지 않습니다. S12 frozen 실행은 유지, 추가 replay/ollama 기동은 없습니다. 아래 438 passed는 앞선 provider 완료분 결과이며 후속 runtime 결과와 구분합니다. 후속 API·파일·검증·잔여는 문서 말미에 추가했습니다.

DX01 provider 소유 범위 구현·검증을 마무리했습니다. 최종 통합 명령은 **438 passed in 4.75s**입니다. 실제 유료 접근·runtime 배선 완료를 뜻하지 않습니다. 반복 다운로드의 동등 point revision 처리에는 아래 공용 store 잔여가 있습니다.

소유 파일은 아래 6개와 이 보고서입니다. `provider_models.py` 추가는 대표님 후속 승인에 따릅니다. models/bootstrap/scan/Binance source·transport/공용 store/원장/계획은 편집하지 않았습니다. 기존 dirty 변경을 보존했습니다.

| 파일 | 결과/API 근거 |
| --- | --- |
| [provider_models.py](../../../00_auto_trade/src/auto_trade/observe/sources/provider_models.py:50) | `ParsedSourceMetric`, `append_arguments()`, 공통 strict JSON helper, `unavailable_source_metric()` |
| [coinglass_source.py](../../../00_auto_trade/src/auto_trade/observe/sources/coinglass_source.py:20) | `coinglass_identity()`, `normalize_coinglass_heatmap()` |
| [onchain_source.py](../../../00_auto_trade/src/auto_trade/observe/sources/onchain_source.py:53) | `onchain_identity()`, `normalize_onchain_metric()`, `UnsupportedSourceMetric` |
| [analytics_transport.py](../../../00_auto_trade/src/auto_trade/infra/analytics_transport.py:71) | `AnalyticsRequest`, `AnalyticsResponse`, `AnalyticsTransport.get()` |
| [test_market_data_providers.py](../../../tests/auto_trade/observe/test_market_data_providers.py:159) | 83 tests: 파서·시점·coverage·thaw·실제 SQLite 왕복·잔여 반례 |
| [test_analytics_transport.py](../../../tests/auto_trade/infra/test_analytics_transport.py:139) | 197 tests: 오프라인 wire·allowlist·인증·redirect·timeout·size·429 |

실제 읽은 계약: [Observe DX01 plan](../../../01_flow_V3/01_observe/plan.md:661), [research](../../../01_flow_V3/01_observe/research.md:668), [infra DX01/DX09 계약](../../../01_flow_V3/10_infra/plan.md:268). lead가 확정한 [SourceMetricIdentity/SourceAvailability](../../../00_auto_trade/src/auto_trade/observe/models.py:40)와 [eligible_for_decision](../../../00_auto_trade/src/auto_trade/observe/models.py:168)을 그대로 사용합니다.

공통 반환·저장 계약:

```python
ParsedSourceMetric(availability, value, raw_payload, coverage_domain)
args = parsed.append_arguments()
sealed = store.append(**args)
```

`value`/`coverage_domain`은 내부에서 mapping proxy/tuple로 동결합니다. `append_arguments()`는 매 호출 새 exact `dict/list` 트리를 반환합니다. scalar/None은 JSON scalar 그대로 유지합니다. `raw_payload` 원본 bytes와 availability는 보존하며 생성 시 raw SHA-256·domain canonical JSON SHA-256 일치를 검사합니다. source store의 post-commit seal 반환값이 실제 저장 가시성의 권위입니다. parser 자체에는 네트워크·clock 읽기·저장이 없습니다. [공통 타입·thaw](../../../00_auto_trade/src/auto_trade/observe/sources/provider_models.py:50), [실제 저장·재열기](../../../tests/auto_trade/observe/test_market_data_providers.py:180).

```python
coinglass_identity(*, asset, symbol, exchange, range, period)
normalize_coinglass_heatmap(
    raw_payload, *, identity, request_parameters,
    received_at, available_at, receipt_id,
) -> ParsedSourceMetric

onchain_identity(
    *, provider, metric, asset, chain, population_version, period,
    venue=None, currency="native", pit=False,
)
normalize_onchain_metric(
    raw_payload, *, identity, received_at, available_at, receipt_id,
    expected_timestamps=None,
) -> tuple[ParsedSourceMetric, ...]
```

CoinGlass의 **`request_parameters`는 필수**이며 실제 `AnalyticsRequest.params`의 `symbol/exchange/range` 3개를 전달합니다. 이 값으로 identity를 재생성하여 query digest·population·version까지 비교합니다. OHLC timestamp는 모델 issued/publication/input window로 쓰지 않습니다. 공식 exact 배열을 읽고 sparse gap은 None, 명시적 0은 0으로 보존합니다. 잘못된 index/중복 cell·time/역순 time·가격축/NaN·Inf·음수를 거절합니다. 실측 청산 배열을 받지 않습니다. cell 금액의 USD 단위는 공식 원문에서 확인되지 않아 `vendor_liquidation_leverage`로 유지합니다. 모델 issued/publication 미공개이므로 `received_only + unusable`입니다. [구현](../../../00_auto_trade/src/auto_trade/observe/sources/coinglass_source.py:36), [공식 model1](https://docs.coinglass.com/reference/liquidation-heatmap).

온체인 정의는 공급자별로 분리했습니다. GN netflow=inflow−outflow, reserve=라벨 주소 잔액, whale=1000 coin 이상 entity count, supply=current 발행 공급입니다. CQ는 BTC netflow/reserve, top10 inflow transaction 비율, total/new supply를 각각 읽습니다. native coin/USD/entity/ratio를 혼합하지 않고 CQ USD reserve는 실제 `reserve_usd` 필드를 읽습니다. CQ 비BTC·block window·PIT는 이 adapter에서 unsupported입니다. chain/population_version은 identity에 결속하며 집계 chain과 임의 교차 chain 합산을 허용하지 않습니다. 단, caller가 입력한 chain/label version·asset별 실제 entitlement 검증은 외부 계약으로 남습니다. [정의·단위](../../../00_auto_trade/src/auto_trade/observe/sources/onchain_source.py:18), [공식 GN 거래](https://docs.glassnode.com/basic-api/endpoints/transactions), [잔액](https://docs.glassnode.com/basic-api/endpoints/distribution), [entity](https://docs.glassnode.com/basic-api/endpoints/entities), [supply](https://docs.glassnode.com/basic-api/endpoints/supply), [공식 CQ exchange](https://userguide.cryptoquant.com/api/btc-exchange-flows), [whale ratio](https://userguide.cryptoquant.com/api/btc-flow-indicator), [supply](https://userguide.cryptoquant.com/api/btc-network-data).

PIT endpoint의 실제 `computed_at`만 계산 시각으로 보존하며 publication은 발명하지 않습니다. PIT computed 필드가 없으면 `received_only`입니다. 새 다운로드는 과거 local availability를 얻지 않습니다. timestamp는 interval start로 해석하고 end 이후에만 판정할 수 있습니다. expected domain을 명시해야 completeness를 증명하며 빠진 구간/명시적 null은 None, domain 부재는 unknown입니다. 새 receipt가 오래된 interval의 expiry를 연장하지 않습니다. [파서](../../../00_auto_trade/src/auto_trade/observe/sources/onchain_source.py:122), [PIT 공식 설명](https://docs.glassnode.com/data/point-in-time-metrics), [timestamp 공식 설명](https://docs.glassnode.com/data/timestamps-and-resolutions).

transport 계약:

```python
AnalyticsRequest(provider, path, params, api_key=None)
AnalyticsResponse(status, payload, received_at, reason,
                  http_status, retry_after_seconds, raw_payload=b"")
AnalyticsTransport(
    *, opener=None, clock=None, sleep=time.sleep,
    timeout_seconds=10.0, total_deadline_seconds=30.0,
    max_response_bytes=2097152, max_retries=2,
).get(request)
```

성공 status는 `ok`이며 domain 검증 완료를 의미하지 않습니다. 실패는 `auth_required/rate_limited/timeout/unavailable/invalid`입니다. adapter가 `unavailable_source_metric()`으로 기록할 때 timeout/unavailable은 SourceAvailability의 `error`로 매핑해야 합니다. 나머지 3개 실패 status는 그대로 전달할 수 있습니다. 키 없는 요청은 `auth_required`, network 0회입니다. 키 실제값·환경변수를 읽지 않았습니다. [API](../../../00_auto_trade/src/auto_trade/infra/analytics_transport.py:299), [키 없는 실제 store 경로 fixture](../../../tests/auto_trade/observe/test_market_data_providers.py:427).

고정 HTTPS GET host/path 및 endpoint별 query allowlist만 사용합니다. vendor 인증 헤더만 내부 생성하며 URL credential·임의 header·redirect·환경 proxy·gzip을 거절합니다. repr·오류·로그·반사 payload에서 credential을 숨깁니다. body 2 MiB·retry 최대 2회·429 Retry-After 대기를 제한하며 긴 대기값보다 빨리 재시도하지 않습니다. clock은 `(aware UTC datetime, monotonic seconds)`입니다. header/body/chunk read에 남은 기한을 적용하지만 OS 내부 DNS/connect/TLS 호출의 강제 선점까지 보장하지는 못합니다. 주입 opener는 timeout/redirect/bounded read 계약을 지키는 신뢰 대상입니다. [allowlist](../../../00_auto_trade/src/auto_trade/infra/analytics_transport.py:28), [실제 HTTP 스택 fixture](../../../tests/auto_trade/infra/test_analytics_transport.py:673).

실행·검증:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/observe/test_market_data_providers.py tests/auto_trade/infra/test_analytics_transport.py tests/auto_trade/infra/test_source_availability.py tests/auto_trade/observe/test_source_availability_models.py tests/auto_trade/infra/test_market_data.py tests/auto_trade/observe/test_urllib_transport.py
# 438 passed in 4.75s
```

원본 byte → transport → normalize → `store.append(**append_arguments())` → close/reopen까지 실제 임시 SQLite로 검증했습니다. raw/domain digest와 값이 유지됩니다. 테스트 DB는 pytest 임시 경로만 사용했습니다. 운영 DB writable open, collector/bot 가동, 프로세스 기동·정지, paid API 요청은 없습니다. 공개 5심볼 probe도 이번 마무리에서는 실행하지 않았으므로 보존 시작·현재 event·실측 coverage는 미확인입니다. [연결 fixture](../../../tests/auto_trade/observe/test_market_data_providers.py:389).

검수 역할: Codex가 provider/parser 및 통합 fixture를 작성했습니다. Copernicus가 transport와 해당 fixture만 작성했고 최종 197 tests를 보고했습니다. Fermat는 provider/shared-model/store를 읽기 전용으로 독립 검수했습니다. 같은 모델의 별도 맥락 검수이며 모델 독립 검수라고 주장하지 않습니다. accepted S1 빈 응답 receipt 충돌은 모든 결과에 receipt+series+coordinates를 결속하여 수정했습니다. accepted S2 CoinGlass 정의 위조는 필수 request_parameters 대조로 수정했습니다. [공통 receipt](../../../00_auto_trade/src/auto_trade/observe/sources/provider_models.py:147), [빈 CQ 두 지표 왕복](../../../tests/auto_trade/observe/test_market_data_providers.py:450), [위조 거절](../../../tests/auto_trade/observe/test_market_data_providers.py:445).

**잔여 S1 / 다음 통합 인계:** 동일 point의 값·domain이 같아도 응답 공백/키 순서 변경 또는 같은 응답의 다른 point 개정으로 전체 raw digest가 바뀌면 별도 revision이 됩니다. 공용 store signature가 raw digest까지 revision에 결속하고 vendor revision 순서가 없으므로 `latest()`는 `unknown/incomparable_maximal_revisions`를 반환합니다. 이를 실제 재열기 fixture로 고정했습니다. provider의 revision ID에서 raw hash만 빼면 store의 signature collision을 유발하므로 이 범위에서 우회하지 않았습니다. raw receipt와 point의 의미상 revision을 분리하는 공용 store 계약 검토가 필요합니다. 원문과 domain digest 보존 및 vendor revision 순서 발명 금지 조건을 함께 유지해야 합니다. [재현](../../../tests/auto_trade/observe/test_market_data_providers.py:463), [provider revision](../../../00_auto_trade/src/auto_trade/observe/sources/provider_models.py:147), [store signature](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:175), [불명 순서 처리](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:268).

외부 미충족: 유료 키 보유 여부와 plan/endpoint별 entitlement, 실제 payload·retention·coverage, 모델 발행/공개 시각, population label 버전 근거는 미확인입니다. CQ daily date 문서 형식 표기에 불일치가 있어 parser는 canonical YYYY-MM-DD만 허용하며 실제 응답 검증은 남습니다. 모델 미공개 clock을 vendor 시각으로 꾸미지 않습니다. 조사 도구는 agent-reach 스킬과 Exa 공식 원문 fetch이며 계정 생성·구매·credential 사용은 없습니다. [GN 인증 문서](https://docs.glassnode.com/basic-api/api), [CQ schema](https://userguide.cryptoquant.com/api/btc-exchange-flows).

다음 후보는 대표님 지시대로 **BinancePublicRestSource._request raw sink → SourceAvailabilityStore runtime 연결**입니다. 이번에 읽은 `_request`는 request 생성→public transport fetch→cooldown 처리→response 반환이며 해당 함수에는 source store append가 없습니다. 이 진술은 그 함수의 조사 범위에 한정합니다. source adapter/bootstrap 수정은 이번 소유 범위 밖이므로 수행하지 않았습니다. 다음 lead 통합에서는 위 revision/receipt 계약 잔여도 함께 검토할 수 있습니다. [현재 _request](../../../00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:1489).

위 마지막 문단은 **provider 인계 당시 상태**이며 다음 정식 배정 결과로 대체합니다.

DX01 native response 배선 결과 (2026-09-11):

| 이번 소유 파일 | 변경·근거 |
| --- | --- |
| [binance_rest.py](../../../00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:694) | optional `response_sink` 및 1회 `set_response_sink()` 바인딩. `_request` fetch 직후·cooldown 직전 동일 response를 동기 전달. sink 실패는 고정 warning이며 기존 반환/파싱/HTTP cooldown을 유지 |
| [source_catalog.py](../../../00_auto_trade/src/auto_trade/app/source_catalog.py:93) | 신규 `BinanceSourceCatalog`: raw 선저장, endpoint 의미별 normalize, 실제 store append/seal, cutoff 조회, 진단 |
| [bootstrap.py](../../../00_auto_trade/src/auto_trade/app/bootstrap.py:931) | 전용 `source_availability.sqlite3`, 기존 exchange clock 주입, 첫 source 요청 전 sink 연결, `AssembledRuntime.source_availability_store/source_catalog` 노출 및 close |
| [test_source_catalog.py](../../../tests/auto_trade/app/test_source_catalog.py:64) | 32개 작은 fixture: 원문→파서→store, 재수신·재열기, 시점/단위/오류, 2봉 실제 capture 후 snapshot metadata 대입, clock 역행 |
| [test_source_catalog_bootstrap.py](../../../tests/auto_trade/app/test_source_catalog_bootstrap.py:67) | 7개 fixture: 실제 bootstrap의 단일 sink/자원·clock·provenance·init/close 실패. network/thread 시작을 금지한 상태로 실행 |

이번에 추가 GET을 만들지 않았습니다. `binance_rest.py`와 bootstrap의 기존 dirty 변경은 보존했고, 수정한 줄은 위 sink/resource 계약에 한정합니다. scan.py, 공유 SourceAvailabilityStore, flow store/reader, models, 계획, S12 arm/source/trial은 편집하지 않았습니다.

lead 최종 연결 API:

```python
catalog = assembled_runtime.source_catalog
metadata = catalog.availability_for(symbol, decision_at=snapshot.captured_at)
snapshot = dataclasses.replace(snapshot, source_availability=metadata)

# 판단값/이유 확인과 운영 진단용
readings = catalog.readings_for(symbol, decision_at=snapshot.captured_at)
diagnostics = catalog.diagnostics()
```

`availability_for()`는 **계산 허용 목록이 아닌 시점별 메타데이터**를 반환합니다. 소비자는 기존 `eligible_for_decision`을 적용합니다. 실제 `available_at <= captured_at`을 만족하는 seal만 조회하며 captured_at을 바꾸지 않습니다. 정렬된 series별 public `store.latest()`의 판단을 재사용하고 새 revision 선택기를 만들지 않았습니다. unknown 비교불가 revision은 store에 선택된 availability가 없으므로 metadata tuple에 포함되지 않으며 `readings_for()`의 status/reason 및 `ambiguous_readings` 진단에서 확인합니다. `readings_for()`/`availability_for()`에는 네트워크·append·seal이 없습니다. [조회](../../../00_auto_trade/src/auto_trade/app/source_catalog.py:483).

처리 순서는 실제 fetch → 동일 TransportResponse sink → adapter-visible text 원문을 `rest_response` fact로 append/seal → strict JSON/endpoint normalize → metric append/seal → 기존 파싱 반환 → capture의 captured_at 읽기입니다. 이 중 실패하면 미완 seal은 보이지 않으며 파싱/cooldown 기존 동작은 계속됩니다. `TransportResponse.body`는 기존 public transport가 UTF-8 replacement decoding한 문자열이므로 보존 raw는 **원문 문자열의 UTF-8 bytes**입니다. 원래 socket wire bytes라고 주장하지 않습니다. 헤더·URL·오류 원문을 로그에 출력하지 않습니다. [sink](../../../00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:1504), [raw-first 검증](../../../tests/auto_trade/app/test_source_catalog.py:94), [기존 capture clock](../../../00_auto_trade/src/auto_trade/observe/capture.py:370).

endpoint 의미:

| 실제 응답 | catalog metric/시각 의미 |
| --- | --- |
| premiumIndex | mark/index(quote 단위), funding_rate_snapshot(fraction), basis_fraction=(mark-index)/index, funding_schedule_snapshot. `time`만 실제 관측 시각. `nextFundingTime`은 관측한 일정의 대상 값이며 미래 실측이나 발명한 model issued 시각이 아님 |
| openInterest | open_interest_quantity, base coin 물량. USDT 명목으로 변환하지 않음 |
| global/top-account/top-position/taker ratio | 각각 별도 metric/population, 요청 period별 identity. 마지막 실제 timestamp의 점 관측이며 `log(global/top)`·notional/account 의미를 섞지 않음 |
| fundingRate | funding_settlement_history: fundingTime·fundingRate·charge markPrice의 실제 venue settlement 이력. position settled cash 원장은 별도 |
| fundingInfo | funding_interval_adjustment_snapshot. 시각 미공개라 received_only+unusable. 빈 응답에서 임의 8h 관측을 만들지 않음 |
| klines | 닫힌 봉 window: base/quote/taker base/taker quote 단위 구별. 수신 시 아직 열린 봉 제외, gap 목록 및 partial 보존 |
| bookTicker/depth | 점/반환 레벨 snapshot. depth의 반환 limit를 모집단에 결속하고 ±10bp 전체 band나 full book으로 가장하지 않음 |
| aggTrades | 실제 aggregate ID·시각·price·base qty·maker-side window. completeness는 미확인/partial이며 새 수집기나 CVD 계산을 만들지 않음 |

S11의 8h grid는 premiumIndex rate 표본을 묶는 **샘플링 grid**입니다. 표본 수가 실제 settlement 수/포지션 현금 정산 수를 증명하지 않습니다. 기존 flow 문구의 settlement 표현은 이번 소유 범위 밖이므로 수정하지 않았지만 새 `funding_rate_snapshot` population/domain에는 `8h_grid_not_settlement` 의미를 명시했습니다. `funding_settlement_history`와 다른 identity이며 동일 fixture에서 -0.001 현재 표본과 +0.002 실제 venue 이력을 각각 보존했습니다. [fixture](../../../tests/auto_trade/app/test_source_catalog.py:180), [기존 8h 표본 reader](../../../00_auto_trade/src/auto_trade/infra/flow_observations.py:448), [실제 settlement producer](../../../00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:719).

중복/시점: 같은 응답 원문 재수신은 원 revision/최초 received_at/available_at/expiry를 유지하고 receipt만 추가합니다. 재시작 후 동일 OI 응답 2회는 raw1·revision2(raw/metric 각1)·receipt4이며 값0을 결측으로 바꾸지 않습니다. 기존 raw 표현 변경/다른 point 개정으로 생기는 비교불가 revision 잔여는 앞선 provider 보고와 같습니다. supplier revision 순서를 수신 순서로 발명하지 않았습니다. [재열기·중복](../../../tests/auto_trade/app/test_source_catalog.py:124).

clock S0 확인: 공유 store의 기존 MAX(available_at) 역행 검사를 그대로 사용했습니다. `T+10`에 seal한 뒤 `T+5` 쓰기를 시도해도 `T+6` 조회에는 신규 자료가 보이지 않고, 재열기 후에도 같습니다. raw가 `T+10` seal된 직후 metric seal clock이 `T+5`가 되는 경우 raw만 남고 metric은 미공개입니다. clock helper/공유 저장값 의미 변경은 하지 않았습니다. [기존 guard](../../../00_auto_trade/src/auto_trade/infra/source_availability.py:221), [역행 재현](../../../tests/auto_trade/app/test_source_catalog.py:303), [raw/metric 사이 역행](../../../tests/auto_trade/app/test_source_catalog.py:326). 이는 다른 저장소 R1의 동일 결함이 source에도 있었다는 주장이 아닙니다.

운영 진단은 store_available/provenance/고정 reason, endpoint별 response 수, raw/metric seal 수, 파싱·저장·읽기 실패 수, 첫/마지막 receipt·마지막 seal, symbol별 series 수를 제공합니다. 원문·header·URL·exception 문자열은 포함하지 않습니다. bootstrap의 injected transport와 replay/internal provenance header는 실제 native 자료로 허용하지 않습니다. 공개 WebSocket cache hit는 REST sink를 거치지 않으므로 이번 scope는 REST 응답뿐이며 WS/현금 원장을 수집했다고 주장하지 않습니다. [진단](../../../00_auto_trade/src/auto_trade/app/source_catalog.py:513).

최종 작은 회귀 명령:

```powershell
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -o addopts='' -q tests/auto_trade/app/test_source_catalog.py tests/auto_trade/app/test_source_catalog_bootstrap.py tests/auto_trade/observe/test_binance_rest.py tests/auto_trade/observe/test_capture.py
# 191 passed in 9.23s
```

독립 검수: Fermat가 catalog/bootstrap raw·seal·cutoff·단위/provenance를 읽기 전용으로 검수하여 추가 확정 S0/S1 없음으로 보고했습니다. 테스트 재실행이나 모델 독립 검수를 수행했다고 주장하지 않습니다. Copernicus가 bootstrap 및 7개 작은 fixture 작성, 본 채널이 source/catalog/32개 fixture 작성과 합동 회귀를 실행했습니다.

인계 잔여: **운영 화면/상태에 diagnostics 게시**는 lead 연결 대상입니다. scan.py의 lead 대입과 bootstrap 주입은 아래 실제 연결 fixture로 검증했습니다. 공유 store의 read_only=True와 recorded_value는 lead가 추가한 실제 코드를 확인했습니다. 이 두 API를 사용하는 catalog 재열기·stale 표시값·과거 cutoff fixture도 통과했습니다. store 원문은 본 채널에서 수정하지 않았습니다. 현재 조회는 public store API에 위임하므로 장기 history 비용의 bounded query/index 개선은 store 소유에서 다룰 수 있습니다. 실제 paid/public API probe, production runtime/collector, heavy replay, ollama는 이번에 실행하지 않았습니다. 운영 DB를 열어 대량 읽지 않았고 모든 쓰기 DB 검증은 pytest tmp 경로였습니다.

추가 확인: lead read-only/recorded_value와 catalog의 결합은 [fixture](../../../tests/auto_trade/app/test_source_catalog.py:344)에서 검증했습니다. 실제 메타 조회 서명은 `availability_for(self, symbol: str, *, decision_at: datetime) -> tuple[SourceAvailability, ...]`이며 `metadata_for_snapshot` 별도명은 없습니다. 기록된 표시값 `recorded_value`를 계산 허용 `value`로 승격하지 않습니다.


최종 bootstrap→scan 연결 (대표님 추가 배정): [ScanPipeline 생성자](../../../00_auto_trade/src/auto_trade/app/bootstrap.py:1344)에 `source_catalog=source_catalog`를 추가했습니다. scan.py는 편집하지 않았고 lead가 작성한 [cutoff 조회·snapshot 대입](../../../00_auto_trade/src/auto_trade/app/scan.py:1201)을 그대로 검증했습니다. bootstrap 4개 조합 fixture는 실제 전달된 catalog 객체의 동일성을 검사합니다.

Native coverage는 **오프라인 fixture 기준** BTCUSDT/ETHUSDT/SOLUSDT/XRPUSDT/BNBUSDT의 premiumIndex·openInterest·globalLongShortAccountRatio 총15개 원래 GET, 5/5심볼·35개 metric metadata, 추가 GET0·parse/capture failure0입니다. [5심볼 fixture](../../../tests/auto_trade/app/test_source_catalog.py:355). 실제 API 접근/retention/현재event coverage 성공 주장이 아닙니다.

[실제 ScanPipeline fixture](../../../tests/auto_trade/app/test_source_catalog.py:398)는 한 심볼·2봉·동기 호출만 사용해 source response→raw/store seal→capture→lead metadata 대입→registry의 SymbolSnapshot.source_availability까지 검증했습니다. raw receipt 이전 cutoff는 빈 tuple이며 모든 published metadata의 available_at은 captured_at 이하입니다. loop·새 thread·네트워크·replay·ollama를 기동하지 않았습니다. 최종 source/catalog/bootstrap와 기존 source/capture 작은 회귀 **191 passed in 9.23s**, bootstrap/binance_rest diff whitespace 검사도 통과했습니다.
