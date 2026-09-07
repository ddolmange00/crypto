---
type: result
status: complete
updated: 2026-09-08
tags: [crypto, v2-rebuild, s02, observe, replay, time, data-quality]
---
# S02 데이터 capability·시간·유효성 계약 — 구현 증거

## 결과

- 기존 `FieldMeta`·`Observed`·macro observation SQLite·replay manifest 계약을 확장해 source, event time,
  received/available time, reception status, coverage, calculation version을 같은 필드에 결속했다. 병렬 feature
  schema는 만들지 않았다.
- public WS는 심볼×스트림별 frame census로 `connected/delivered/no_delivery/disconnected`를 구분한다.
  markPrice/kline WS는 cross-check 전용이고 REST가 권위 소스다. 현물 aggTrade와 USD-M 선물 aggTrade의
  provenance를 분리했다.
- forceOrder는 연결 구간 전체를 관측한 무사건(`no_event`)과 부분 관측·연결 끊김(`feed_gap`)을 분리해
  `LIQUIDATION_CASCADE` 근거로 노출한다.
- depth5 REST snapshot과 `incremental_local_book`을 구분하고 sequence gap·resync 횟수·마지막 오류를
  OBI 필드 상태에 보존한다.
- KST 달력일과 America/New_York DST 세션 변환을 `observe/us_session.py`에 모았다. 매크로 일정에는
  `local_schedule` revision을 부여했고, 공식 일정 provider를 정하지 않은 채 fetch Protocol과 PIT revision
  선택 seam만 닫았다. revision은 공개와 실제 수신이 모두 decision instant 이전일 때만 선택된다.
- 별도 `TOP_ACCOUNT_LSR_PATH` live 요청은 제거했다. 공용 global-account와 top-position 요청은 유지했다.
  historical transport의 raw endpoint/column은 보존하되 live/replay 공용 생산자의 파생 필드는 더 이상 만들지
  않는다.
- 선언만 있던 CONTAGION/LIQUIDITY_DROUGHT/EXCHANGE_DEGRADED/DATA_DEGRADED는
  `producer_status=no_producer` 계약으로 명시했다.
- manifest coverage는 필드별로 반환하며, schema가 시기별로 달라질 수 있는 metrics는 모든 PRESENT ZIP의
  실제 CSV header를 읽는다.

## 반례 테스트

- 무수신: 연결 후 cadence window 동안 프레임 0인 스트림은 `NO_DELIVERY`; BTC 수신이 ETH 무수신을 가리지
  못한다.
- 재연결: 이전 연결의 delivery count/last receipt는 새 연결에서 초기화된다. forceOrder bucket과 receipt도
  연결 경계를 넘지 않는다.
- 사건 없음: forceOrder minute 전체 연결 coverage + 이벤트 0은 `NO_EVENT`/`no_liquidation_event`; 부분 관측은
  `feed_gap(minute_partially_observed)`다.
- gap/resync: depth `pu` 불연속은 local book을 UNSYNCED로 만들고 gap을 한 번 기록하며, snapshot splice 성공
  뒤 resync count가 증가한다.
- 미래 수정: decision instant 전에 공개됐더라도 그 뒤 수신된 macro revision은 선택되지 않고, 미래
  `available_at` field/publication은 INVALID/FUTURE다.
- 출처 혼동: spot aggregate trade payload를 USD-M futures aggregate trade로 생성하면 거부된다.
- 복합 REST: crowd/top 두 응답의 derived divergence는 earlier receipt를 freshness anchor로 유지하되
  `available_at`은 later response다.
- manifest 열: 두 PRESENT metrics partition 중 한 ZIP에 top-account 열이 없으면 그 필드만 partial이고 다른
  metrics 필드는 complete다.

## 실제 replay manifest coverage

필드 그룹: `K` = open/high/low/close/volume/quote_volume/trade_count/taker_buy_base_volume/
taker_buy_quote_volume, `M` = mark_open/mark_high/mark_low/mark_close, `B` = bid_price/bid_quantity/
ask_price/ask_quantity, `X` = open_interest/long_short_account_ratio/top_long_short_position_ratio/
top_long_short_account_ratio/taker_buy_sell_ratio, `F` = funding_rate.

| source | symbol | period | fields | interval | present/expected | status |
|---|---|---|---|---|---:|---|
| klines | BTCUSDT | 2021-08-01..2026-07-30 | K | 1m,3m,5m,15m,1h,4h | each 1825/1825 | complete |
| markPriceKlines | BTCUSDT | 2021-08-01..2026-07-30 | M | 1m | 1825/1826 | partial |
| markPriceKlines | BTCUSDT | 2021-08-01..2026-07-30 | M | 3m,5m,15m,1h,4h | each 1825/1825 | complete |
| bookTicker | BTCUSDT | 2021-08-01..2026-07-30 | B | - | 0/1825 | excluded |
| metrics | BTCUSDT | 2021-08-01..2026-07-30 | X | - | each 1825/1825 | complete |
| fundingRate | BTCUSDT | 2021-08-01..2026-07-30 | F | - | 60/60 | complete |
| klines | ETHUSDT | 2021-12-01..2026-07-30 | K | 1m,3m,5m,15m,1h,4h | each 1703/1703 | complete |
| markPriceKlines | ETHUSDT | 2021-12-01..2026-07-30 | M | 1m | 1703/1704 | partial |
| markPriceKlines | ETHUSDT | 2021-12-01..2026-07-30 | M | 3m,5m,15m,1h,4h | each 1703/1703 | complete |
| bookTicker | ETHUSDT | 2021-12-01..2026-07-30 | B | - | 0/1703 | excluded |
| metrics | ETHUSDT | 2021-12-01..2026-07-30 | X | - | each 1703/1703 | complete |
| fundingRate | ETHUSDT | 2021-12-01..2026-07-30 | F | - | 56/56 | complete |
| klines | ETHUSDT | 2026-08-02..2026-08-31 | K | 1m,3m,5m,15m,1h,4h | each 30/30 | complete |
| markPriceKlines | ETHUSDT | 2026-08-02..2026-08-31 | M | 1m | 31/31 | complete |
| markPriceKlines | ETHUSDT | 2026-08-02..2026-08-31 | M | 3m,5m,15m,1h,4h | each 30/30 | complete |
| bookTicker | ETHUSDT | 2026-08-02..2026-08-31 | B | - | 0/30 | excluded |
| metrics | ETHUSDT | 2026-08-02..2026-08-31 | X | - | each 30/30 | complete |
| fundingRate | ETHUSDT | 2026-08-02..2026-08-31 | F | - | 1/1 | complete |
| klines | ETHUSDT | 2026-08-25..2026-08-31 | K | 1m,3m,5m,15m,1h,4h | each 7/7 | complete |
| markPriceKlines | ETHUSDT | 2026-08-25..2026-08-31 | M | 1m | 8/8 | complete |
| markPriceKlines | ETHUSDT | 2026-08-25..2026-08-31 | M | 3m,5m,15m,1h,4h | each 7/7 | complete |
| bookTicker | ETHUSDT | 2026-08-25..2026-08-31 | B | - | 0/7 | excluded |
| metrics | ETHUSDT | 2026-08-25..2026-08-31 | X | - | each 7/7 | complete |
| fundingRate | ETHUSDT | 2026-08-25..2026-08-31 | F | - | 1/1 | complete |
| klines | ETHUSDT | 2026-08-29..2026-09-04 | K | 1m,3m,5m,15m,1h,4h | each 7/7 | complete |
| markPriceKlines | ETHUSDT | 2026-08-29..2026-09-04 | M | 1m | 8/8 | complete |
| markPriceKlines | ETHUSDT | 2026-08-29..2026-09-04 | M | 3m,5m,15m,1h,4h | each 7/7 | complete |
| bookTicker | ETHUSDT | 2026-08-29..2026-09-04 | B | - | 0/7 | excluded |
| metrics | ETHUSDT | 2026-08-29..2026-09-04 | X | - | each 7/7 | complete |
| fundingRate | ETHUSDT | 2026-08-29..2026-09-04 | F | - | 1/2 | partial |
| klines | SOLUSDT | 2021-12-01..2026-07-30 | K | 1m,3m,5m,15m,1h,4h | each 1703/1703 | complete |
| markPriceKlines | SOLUSDT | 2021-12-01..2026-07-30 | M | 1m | 1703/1704 | partial |
| markPriceKlines | SOLUSDT | 2021-12-01..2026-07-30 | M | 3m,5m,15m,1h,4h | each 1703/1703 | complete |
| bookTicker | SOLUSDT | 2021-12-01..2026-07-30 | B | - | 0/1703 | excluded |
| metrics | SOLUSDT | 2021-12-01..2026-07-30 | X | - | each 1703/1703 | complete |
| fundingRate | SOLUSDT | 2021-12-01..2026-07-30 | F | - | 56/56 | complete |
| klines | XRPUSDT | 2021-12-01..2026-07-30 | K | 1m,3m,5m,15m,1h,4h | each 1703/1703 | complete |
| markPriceKlines | XRPUSDT | 2021-12-01..2026-07-30 | M | 1m | 1703/1704 | partial |
| markPriceKlines | XRPUSDT | 2021-12-01..2026-07-30 | M | 3m,5m,15m,1h,4h | each 1703/1703 | complete |
| bookTicker | XRPUSDT | 2021-12-01..2026-07-30 | B | - | 0/1703 | excluded |
| metrics | XRPUSDT | 2021-12-01..2026-07-30 | X | - | each 1703/1703 | complete |
| fundingRate | XRPUSDT | 2021-12-01..2026-07-30 | F | - | 56/56 | complete |

## 독립 검수와 처분

- 사용 역할: researcher(생산자→소비자/endpoint/부재 검색), test-auditor(반례 공백), code-reviewer(REFUTE).
- accepted·반영 4건: WS census의 심볼 누락, manifest의 열 미검사, event publisher의 PIT revision 미선택,
  복합 REST availability 조기 표기.
- TOP_ACCOUNT replay `KeyError` finding은 구현 복원 대신 의도 계약으로 해소했다. 삭제 대상이 live 공용
  producer의 별도 요청 leg이고 해당 파생 필드 소비자가 없으므로, live 요청을 되살리지 않았다. raw replay
  endpoint/column 보존과 공용 producer 비생산을 각각 테스트한다.

## 검증

필수 명령:

```text
1084 passed in 6.81s
```

추가 replay/strategy/infra 소비자:

```text
71 passed in 1.17s
```

`git diff --check` 성공. 임시 pytest 경로는 `%TEMP%/s02_pytest`만 사용했다.

## 경계와 보류

- `data/auto_trade_runtime/**`, `config/**`, `.env`, `risk/**`, `execute/**`, `infra/kill.py`,
  `app/bootstrap.py` 변경 없음. 봇/collector/운영 DB를 기동하지 않았고 외부 credential을 변경하지 않았다.
- 공식 매크로 일정 provider와 runtime fetch collector는 미확정·미기동이다. 현재 운영 경로는
  `source=local_schedule`, content-addressed revision이며 fetch seam만 존재한다.
- manifest에서 확인된 데이터 공백은 장기 4개 심볼의 markPriceKlines 1m seed 1 partition과
  ETHUSDT 2026-08-29..09-04 fundingRate 1 monthly partition이다. bookTicker는 실패가 아니라 명시적 제외다.

## 검수 반영 (Claude opus REFUTE, 머지 전 교정)

1. **반영 — `available_at` 시계 스텝.** `observe/quality.py`는 필드 정책의 명시적 future-skew 허용치를,
   `strategy/requirements.py`는 frame receive reference와 공용 future-skew 허용치를 사용한다. 0.2초 역행은
   유효하고 60초 미래값은 계속 INVALID/기권한다.
   - 회귀: `test_small_availability_skew_is_allowed_but_real_future_knowledge_is_invalid`,
     `test_clock_step_availability_is_accepted_but_real_future_is_rejected`.
2. **반영 — 부분 관측 liquidation cascade.** 재연결 분의 notional은 검열된 하한으로 취급한다. 이미 5M
   floor 이상이면 ACTIVE 판정을 계속하고, floor 미만이면 quiet가 아닌
   `feed_gap(minute_partially_observed)`로 기권한다.
   - 회귀: `test_collector_read_distinguishes_covered_and_uncovered_minutes`의 floor 아래/위 producer 경로.
3. **반영 — 심볼 하나의 침묵이 stream kind 전체를 제거하던 문제.** stream kind 제외는 모든 구독 심볼이
   silence window를 넘은 경우에만 한다. 심볼별 `NO_DELIVERY`는 capability census에 그대로 남긴다.
   - 회귀: `test_one_symbols_delivery_keeps_the_stream_kind_subscribed_for_all_symbols`.
4. **반영 — `NO_EVENT` 소비 의미.** 전략 요구조건은 측정된 0인 `NO_EVENT`를 `DELIVERED`와 동등한 유효
   reception으로 취급한다.
   - 회귀: `test_measured_no_event_is_a_valid_required_field_reception`.
5. **반영 — 소비자 0 생산자.** 주기 market-stream census 로그가 심볼×스트림 capability 상태를 소비한다.
   `PublicAggregateTrade`는 공용 `validate_source_identity`를 호출한다. daily self review는
   `observe/us_session.py`의 `kst_calendar_day`/`kst_day_bounds`를 사용한다.
   - 회귀: `test_periodic_census_log_includes_every_symbol_stream_status`,
     `test_spot_provenance_cannot_masquerade_as_a_futures_aggregate_trade`,
     `test_kst_day_boundary_splits_at_utc_1500`.
   - 범위 밖인 `risk/**`, `infra/kill.py`의 `_KST` 상수는 **미통합, 후속**이다.
6. **반영 — forceOrder 수신 상태.** `last_received_at`을 심볼별로 분리하고, 부분 관측 분의 event 발견은
   `DELIVERED`가 아닌 `CONNECTED`로 보존한다. 생산자가 항상 완전한 분 끝을 내던 도달 불가
   `coverage_end < minute_end` 분기는 classifier에서 제거했다.
   - 회귀: `test_force_order_last_receipt_is_scoped_to_its_symbol`,
     `test_collector_read_distinguishes_covered_and_uncovered_minutes`.
7. **반영 — 문서/공개 API 정합.** `positioning_fields`의 폐기된 third-leg 설명을 제거하고,
   `merge_schedule`의 실제 revision-aware 소비자를 문서화했으며 `macro_calendar.__all__` 중복을 제거했다.
   - 회귀: `test_positioning_fields_doc_matches_the_two_leg_live_request_contract`,
     `test_merge_schedule_doc_acknowledges_its_revision_aware_consumer`, `test_public_exports_are_unique`.
8. **반영 — macro observation migration.** `available_at` backfill은 열을 실제 추가한 migration startup에서만
   실행하며, 이후 부팅에서는 테이블 전체 UPDATE를 하지 않는다.
   - 회귀: `test_legacy_availability_backfill_runs_only_when_the_column_is_added`.

변경 파일: `observe/quality.py`, `strategy/requirements.py`, `observe/cascade.py`,
`observe/sources/binance_ws.py`, `observe/sources/binance_streams.py`,
`observe/sources/binance_rest.py`, `observe/models.py`, `observe/macro_calendar.py`,
`infra/macro_observations.py`, `scripts/analysis/daily_self_review.py`와 위 회귀 테스트 파일 8개.

요청 검증 명령(워크스페이스 내부 pytest 임시 루트 사용):

```text
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/observe tests/auto_trade/strategy tests/auto_trade/infra/test_macro_observations.py tests/auto_trade/app/test_flow_reader.py tests/auto_trade/app/test_scan_flow_observation.py tests/test_daily_self_review.py
```

```text
1776 passed in 10.05s
```
