# 관측 계층 변화율(level/velocity/acceleration)·추정 청산 히트맵 배선 지도 (opus researcher, read-only, 2026-09-13 05:2x KST)

경로 기준 `00_auto_trade/src/auto_trade/`.

## A. 시리즈별 생산자→저장→소비자→기존 helper→확장점

| 시리즈 | 생산자 | 행수 | 저장 | 소비자 | 기존 rate/z helper | 확장점 |
|---|---|---|---|---|---|---|
| OI | `binance_rest.py:82,858 open_interest_field` | 1점/틱 | `observations.sqlite3·flow_observations.open_interest/.open_interest_event_time`(`infra/flow_observations.py:118-133`, writer `app/scan.py:1906`) | `app/flow_reader.py:217 rolling_delta_z`; `manage/flow_facts.py:353 _oi_unwind`; desk `crypto_reader.py:3461` | **`rolling_delta_z`**(1h ΔOI robust-z) `flow_reader.py:217-247` | flow_reader 파생 추가 또는 새 per-TF 블록 |
| funding(premiumIndex) | `binance_rest.py:79,706` | 1점/틱 | `flow_observations.funding_rate`; `source_availability` metric `funding_rate_snapshot`(`app/source_catalog.py:44,324-326`) | `manage/flow_facts.py:378 _funding_crowding`; O5 `observe/conditions.py:542`; RF4/RF6/RF3/A6 | **`funding_percentile`** `flow_reader.py:287-295`(30d pct, velocity 없음) | 동일 |
| funding 정산 이력 | `binance_rest.py:80,717,771` | venue 기본 | `SymbolSnapshot.funding_settlements`(`observe/models.py:1716`); 8h grid dedup `flow_observations.py:445`; raw `source_catalog.py:46,455-459` | 회계 레인 | 없음(level) | `_window` 에 전체 시리즈 있음 → Δfunding 파생 가능 |
| 글로벌 LSR | `binance_rest.py:89,874,955 positioning_fields` | **288**(`:180`, period 5m `:173`) | 최신점만 metric(`source_catalog.py:480-485 basis="latest_returned_point"`); **288행 전체는 `source_availability.source_raw` blob** | RF3 detectors; snapshot `long_short_ratio` | divergence z `binance_rest.py:281,294,1021`(`_DIVERGENCE_MIN_SAMPLES=20`) | `positioning_fields` 가 288행 창을 메모리에 보유 → 추가 요청 0 으로 slope/Δ 파생 |
| top LSR(position/account) | `binance_rest.py:90,96,888,898` | 288 | 동일; `source_fields.py:86-98` | RF3 | divergence 의 rolling z | 동일 |
| taker 비율(5m) | `binance_rest.py:97,881`(`_ratio_history :1434`) | 288 | `flow_observations.taker_ratio`; `taker_buckets` `flow_observations.py:433` | `manage/flow_facts.py:363 _taker_flip` | **`rolling_ratio_z` `flow_reader.py:250`, `signed_run :261`** | 동일 |
| CVD/bar taker delta | kline 필드 `binance_rest.py:333 _kline_flow_fields` | =kline 창 | `SymbolSnapshot.bar_flow_facts`(`models.py:1696`) → `observation_snapshots.bar_flow_json`(`scan.py:339-383`, `observation_snapshots.py:117,339`) | `market_view.py:172,422`; RF3; `strategy/requirements.py:101`; `entry/invalidation.py:256` | `indicators.py:224,241,704,749,781,811` | `DerivedOrgan.BAR_FLOW` `strategy/spec.py:212-217` |
| depth imbalance(OBI) | `binance_rest.py:85,1246`; WS 로컬북 `binance_streams.py:585,655`; 조립 `capture.py:326-406` | `OBI_DEPTH_LIMIT=500`(`orderbook_imbalance.py:34`) | `SymbolSnapshot.orderbook_imbalance` → `observation_snapshots.obi_json`(`scan.py:472`) | **전략/위험 소비자 미발견**(census 만) | 없음(level) | 새 organ 또는 `obi_json` 에 Δ 멤버 |
| 가격 수익률 | klines `binance_rest.py:83,1122` | A3 | `observation_snapshots.mark_price`; `flow_observations.mark_price` | `flow_reader.py:200 windowed_return`→`flow_facts.py:348`; `market_view.py:391 _closed_return`; RS `:564` | `windowed_return`, `_closed_return` | `market_view.RS_HORIZON_BARS=(1,4)` `:244` |
| ATR/GK-RS vol | `indicators.py:121,898,920,978` | =kline 창 | `SymbolSnapshot.range_vol_facts` → `range_vol_json`(`scan.py:386-425`) | `entry_execution.py:3154`; `manage_execution.py:1438`; `market_view.py:416`; `requirements.py:102` | `gk_pct`(percentile vs `RANGE_VOL_BASELINE=100`) — level | `DerivedOrgan.RANGE_VOL` `spec.py:218` |
| basis(mark−index) | `index_price`(`source_fields.py:101`); 비율은 `source_catalog.py:327-330 basis_fraction` 만 | 1/틱 | `observation_snapshots.index_price`; `source_availability` 값 | **봇 소비자 미발견**(desk `desk_data.py:5833` 축만) | 없음 | `basis_fraction` identity 존재 |
| 추세 기울기 | `indicators.py:610 build_trend_facts → slope_atr_per_bar` | =kline 창 | `observation_snapshots.trend_json`(`scan.py:446-465`) | `market_view.py:135 slopes`(tanh `:159`); `manage_execution.py:1384,2427`; `strategy/primitives.py:173` | **`normalized_slope` `indicators.py:573`** | `DerivedOrgan.TREND` `spec.py:211` |

`MarketEvidenceState`(`models.py:218-233`) ← `build_market_evidence_state`(`market_view.py:113-225`) → `observation_snapshots.sqlite3·market_evidence_states`(`observation_snapshots.py:354-368`, writer `scan.py:1251-1253`).

### A2 부착·영속·Desk 확장점
- 스냅샷 블록: `SymbolSnapshot` 의 `trend_facts|bar_flow_facts|range_vol_facts` 옆(`models.py:1689-1703`) + 검증 루프 `:1787-1812`. 세 블록은 의도적으로 **frame_id 밖**(`builder.py:207-209`).
- 빌드 지점: `builder.py:284-307`(watermark 절단된 `closed_candles` 로부터 — raw fetch 금지).
- 전략 노출: enum `strategy/spec.py:101-104`, 허용 멤버 `:210-219`, organ→facts `strategy/requirements.py:97-104`.
- 영속 패턴: `scan.py:339-470`(`_summarize_*`) → nullable TEXT 열 `observation_snapshots.py:325-352` + ALTER 목록 `:386-390`(추가형 마이그레이션); 별도 테이블 패턴 = `market_evidence_states :354-368`(payload_json + written_at/visible_at seal).
- Desk: `desk_data.py:5085-5100`(observe_extras) · `:4366-4459`(momentum/live_bar_flow) · `:4865-4906`(_observation_catalog) · `:6363`(axis registry) · `:832 _bar_flow_kr` · `:4171 _range_vol_kr` · `:4191 _trend_kr`; reader `crypto_reader.py:3437-3480`, `:3003-3052`.

### A3 하드코딩 봉 수 전수
`scan.py:502-569 _derive_fetch_limits`(무기 요구 union + floors: H1 `:539-541`, M1=3 `:546`, M3=`MANAGE_CANDLE_WINDOW_BARS` `:549-551`, M15=`CASCADE_ATR15_WINDOW_BARS` `:552-554`, H4=`MARKET_VIEW_H4_MIN_HISTORY_BARS` `:561-563`, +`CLOSED_BAR_FETCH_MARGIN` `:566`) · `capture.py:110-111`(MARGIN=5, `O5_H1_MIN_HISTORY_BARS=495`) · `manage/evidence.py:86`(=140) · `observe/cascade.py:48`(=140) · `market_view.py:263`(=150) · `levels/book.py:42-51`(구조 suffix M1 8/M3 31/M5 45/M15 105/H1 269/H4 155, slice `:54-57`) · `binance_streams.py:242`(`_CLOSED_BAR_HISTORY=8`) · `binance_rest.py:186-187`(page 1000, max 5 pages) · `desk_data.py:3426,5015,4363` · `indicators.py:484-485,492,652,657,887,894-895` · `conditions.py:294-311`(`_HURST_RETURN_WINDOW=480` 등). **TF 한도 변경 = frame_id 재키잉**(`builder.py:269-272`) + `delta_z` baseline 변경(`scan.py:367-371` 이 `delta_z_baseline_bars`·`window_bars` 기록).

## B. 청산
### B1 현 파이프라인
- `!forceOrder@arr` WS `binance_ws.py:1-25,192,323`; raw cap `models.py:399`; **메모리만**(1분 버킷, `_BUCKET_HISTORY_MINUTES=30` `binance_ws.py:64`); `read(symbol, as_of)` `:384` → `capture.py:465`.
- 50M 비례 cap `models.py:397,459`, `binance_ws.py:59,92`; `ForceOrderRead.uncapped_*`(`models.py:604-605`).
- 캐스케이드 분류 `cascade.py:72`(floor 5M `binance_ws.py:57`, `CASCADE_RANGE_ATR15_MULT=2.0`) → `LiquidationCascadeFact`(`models.py:792-814`) → `conditions.py:824-840` → `MarketOverlay.LIQUIDATION_CASCADE`.
- 내구 저장 = `MarketConditionSet.witnesses_json()`(`models.py:919-923`) → **`observation_snapshots.condition_witnesses_json`**(`scan.py:1982`) — `FORCE_ORDER_SNAPSHOT_LIMIT=128`/frame blob. 재시작 복구 `bootstrap.py:1268-1297`.
- 소비: overlay 차단(L4/RF1/RF3/RF4/RF6/R_gex detectors); desk `desk_data.py:6055 _cascade_axis`(evidence **문자열** 읽음, witness JSON 아님).
- **`flow_observations` 에 청산 열 없음**; `crypto_reader.py` 청산 reader 없음.

### B2 OI/마크 이력
- OI 이력 있음: `flow_observations.open_interest`(틱당 1행, retention `flow_reader.py:137-146`, prune `flow_observations.py:543,559`); reader `:383 oi_price_samples`, `:243 read_window_snapshot`. 마크 이력 `flow_observations.mark_price` + `observation_snapshots.mark_price`(`marks_after :688`, `marks_by_tick :708`).
- `/futures/data/openInterestHist` 는 allowlist(`infra/market_data.py:46`)만 있고 **봇 생산자 없음**; desk 가 직접 fetch(`desk_data.py:5987`, 13×5m).

### B3 DX01 모듈 API·배선
- `models.py:40 SourceMetricIdentity`(12필드, `.digest`) · `:70 SourceAvailability`(+`.status_at`) · `:168 eligible_for_decision` — **배선됨**(`SymbolSnapshot.source_availability :1719`, `market_view.py:184-194`).
- `infra/source_availability.py:124 SourceAvailabilityStore(path, *, clock, read_only)`: `.append(availability, *, raw_payload, value, coverage_domain)` `:219` · `.history(identity, *, decision_at, limit)` `:445` · `.latest` `:472` · `.catalog` `:477`; 테이블 `source_series/source_raw/source_revisions/source_receipts/source_visibility/source_receipt_visibility` `:137-169`; `source_revision_id` `:81` — **배선됨**(`bootstrap.py:932-934` → `data/auto_trade_runtime/source_availability.sqlite3`).
- `app/source_catalog.py:94 BinanceSourceCatalog(store, *, symbols, clock, snapshot_max_age_seconds=60.0, provenance)`: `.capture_response` `:222` · `.readings_for` `:488` · `.availability_for` `:508` · `.diagnostics` `:518`; `_METRICS :43-53` — **배선됨**(`bootstrap.py:938-945`, `scan.py:1235-1236`).
- `provider_models.py`: `ParsedSourceMetric :51`(`.append_arguments :76`), `unavailable_source_metric :179`, `_result :148`, `MAX_PAYLOAD_BYTES=2MiB` — source_catalog 외 **정의만**.
- `coinglass_source.py`(`coinglass_identity :20`, `normalize_coinglass_heatmap :36`) · `analytics_transport.py:299 AnalyticsTransport`(hosts `:28-32`, paths `:43-58`, key header `:444`) — **정의만, 미배선**(테스트만 참조).
- 로컬 ESTIMATE 등록 경로: `SourceMetricIdentity(provider="auto_trade", evidence_kind="proxy"(→`proxy_definition_digest` 필수 `models.py:141-142`) 또는 "model"(→`model_issued_at` 필수 `:185-186`), unit/method_version=추정기 이름)` → `ParsedSourceMetric.append_arguments` → `store.append`; `raw_payload` 는 입력 번들 직렬화(`raw_digest` 일치 `source_availability.py:227-228`). 선례: `basis_fraction`(`source_catalog.py:311,327-330` proxy=True).

### B4 Desk
- `/api/observe`·`/api/observe/ai` `crypto_desk.py:1824-1839`; payload `desk_data.py:857, 5008-5101`. `source_evidence_read_model`(`desk_data.py:662-717`, history_limit=360) — 등록된 estimate 는 desk 코드 변경 없이 노출되나 **raw array metric 은 `:686` 에서 필터** (히트맵 dict 계약과의 정합은 구현 시 확인).
- 설계 의도: `DESIGN_DESK_V2.md:859,883-884`(sparse 빈칸≠0) · `01_observe/plan.md:686-687`(추정 히트맵 미발견·CoinGlass 유료) · `PLAN.md:83`(실제 청산 snapshot ≠ 추정 히트맵) · `:115`(유료=blocked_external).

## 판정
DONE: flow 이력+PIT reader(3 파생) · per-TF 파생 블록 3종 · forceOrder→cascade→overlay→witness→복구 · SourceAvailabilityStore+Catalog 상시.
PARTIAL: 변화율이 시리즈별 ad hoc(manage 레인 한정) — OBI/GK-RS/basis/LSR/top 은 level 만, **acceleration 전무** · LSR/taker 288행이 매 틱 오지만 최신점만 값 · 청산 프린트는 witness blob 뿐(가격/시간 조회 테이블 없음) · desk `_cascade_axis` 가 typed witness 대신 문자열.
MISSING: 추정 청산 생산자/저장/렌더 · `openInterestHist` 봇 생산자 · Desk 2-D 렌더러(charts.js 기준; shell.html 인라인엔 `drawSourceHeatmap` 있음 — desk_chart_map 참조) · OBI/basis 소비자.

## 위험
PIT(closed_candles 만; `models.py:1757-1768`, `flow_observations.py:197-203`; z baseline 은 현재 앵커 제외 `flow_reader.py:241`, `indicators.py:707-717`) · 추정≠관측(`force_order` identity/`SourceCapability`(`source_fields.py:145`)·`condition_witnesses_json` 재사용 금지; `model` 은 `model_issued_at` 없으면 fail-closed) · 중복 증거(`market_view.py:170-180` 이 delta/CVD/slope 3표 거부) · 스키마(추가형 nullable 열만; `source_availability` 동일 revision 재추가 raise `:250-254`) · frame_id(파생 블록은 fingerprint 밖 유지; A3 변경 시 replay 번들 `replay/dataset.py:235` 재키잉) · 요청 예산(틱당 kline 6 GET + 필드 7 GET/심볼, `scan.py:165`) · 이 호스트 WS 는 bookTicker/depth 만 배달.
