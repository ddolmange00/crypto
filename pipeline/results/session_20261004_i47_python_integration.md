# 2026-10-04 I47 ⓐ 파이썬 통합 — 공포탐욕·스테이블코인·CFTC COT·거래소 합산 미결제약정

## 목표
2026-10-03 작업자 3개(`C:/pt/wt_i47a·b·c`, Codex)가 만든 I47 원천 수집·가공 코드를 본 트리 `python/`에 반영한다.
대표님 2026-10-03 /goal "계획한거 쭉 이어가자" 승인 범위. 커널 연결(I47 ⓑ)·백필 실행(별도 승인 A)은 이 문서 범위가 아니다.

## 반영 (Sonnet 통합 + lead 수정)
- 신규 17: `crypto_etl/{fear_greed, stablecoin_liquidity, slow_context_cli, cot_cli, cot_positioning, cot_release_calendar, oi_aggregate}.py`, `crypto_etl/sources/{alternative_me, defillama, cftc}.py`, 시험 7개(`test_{alternative_me_guard, defillama_guard, fear_greed, stablecoin_liquidity, cftc_guard, cot_positioning, oi_aggregate}.py`).
- 수정 6: `crypto_etl/{cross_venue, cross_venue_cli, cross_venue_fetch, lake_read, __main__}.py`, `tests/test_cross_venue.py`(wt_i47c 사본 + `__main__` 등록 4줄: `cot_cli`·`slow_context_cli`).
- 산출물(레이크 상대 경로, 버전 JSON, `options.write_canonical_json` 단일 쓰기): `sentiment/fear_greed.v1.json` · `liquidity/stablecoin_supply.v1.json` · `positioning/cftc_tff_{btc,eth}.v1.json` · `cross_venue/oi_funding_<sym>.v2.json`(v1 미변경) · `cross_venue/oi_aggregate_<sym>.v1.json`.
- lead 수정(통합 검토 S2 반영):
  1. `oi_aggregate.build_oi_aggregate_document` — 마지막 격자를 "기대 거래소 각각의 최신 사용 가능 OI 시각 중 최솟값"을 정각으로 내림한 시각까지로 제한. 이전에는 아직 열린 시간 구간 행을 만들어, append-only 병합이 그 시간 구간의 최신값이 아닌 값을 영구히 굳혔다(통합 작업자가 메모리 호출로 재현: 00:40 값 10이 01:00 행에 고정).
  2. CLI `cross-venue oi-aggregate --venues`(기본 `binance bybit` = 수량 기준이 확인된 거래소). OKX `oiCcy`는 한쪽/양쪽 기준 미확인(I47 B3 보고)이라 확인 전까지 합산·완전성 판정에서 제외 — 이전 기본값(OKX 포함)에서는 `complete`가 항상 false였다. 빌더 기본값(`EXPECTED_VENUES`)은 시험 호환을 위해 유지.
  3. Rust 비공개 기능 탐지 시험 `rust/crypto-shadow/tests/no_private_capability.rs` `TOKEN_EXEMPTIONS`에 새 가드 시험 3개의 `/accounts`(거부되어야 하는 경로 fixture) 추가 — `test_coinbase_guard.py` 선례.

## 실행한 시험 (`python/`에서, basetemp `C:/pt/i47`, 실행 후 삭제)
- 통합 작업자 1회: 8개 파일 → `167 passed in 0.93s`.
- lead 수정 뒤: `test_oi_aggregate.py test_cross_venue.py` → `36 passed in 1.06s`(기존 시험 1개 기대 수정 + 신규 2: 열린 구간 미생성·뒤처진 거래소가 마지막 격자를 붙잡음).
- `lake_read.list_manifest_files(lake_root=…)` 호출부: `test_binance_oracle.py test_fixture_manifest.py test_lake_catalog.py` → `11 passed in 1.50s`.
- CLI 연결: `python -m crypto_etl --help`·각 신규 하위 명령 `--help` rc=0(실행은 안 함).
- Rust 탐지 시험 `cargo test -p crypto-shadow --test no_private_capability`: 커밋 전 1회 — 결과는 아래 "커밋" 줄에 기록.

## 계약 검토 결과 (통합 작업자 + lead)
- PIT: COT `available_at_us` = 금요일 15:30 ET 공개 + 30분(`cot_positioning.py:132,139`, 순방향 관측은 `max(공개, 첫 관측)`), 공포탐욕 = 값 시각 + 15분(`# unverified initial`), 스테이블코인 = 일 시작 + 24h + 6h(`# unverified initial`). 미래 정보 사용 없음.
- 쓰기: 다섯 산출물 모두 append-only 병합(바뀐 과거 행은 보존하고 `changed_rows`로 셈, 오류 종료 아님). 레이크 밖 쓰기 없음.
- 네트워크: `sources/{alternative_me, defillama, cftc}.py`만 HTTP. 시험은 전부 전송 stub, COT는 소켓 차단까지. 주문·계좌·서명 기능 없음.
- 남은 판단(다음 단계로 넘김):
  - 스테이블코인 `total_circulating_usd_e8`은 i64를 넘는다(약 922억 달러 초과부터). Rust 리더는 i128로 읽어야 한다(ARCHITECTURE §5-1 `Vol(i128)`) → I47 ⓑ 브리프 반영.
  - COT 행에는 `at_us`가 없다(`as_of` 날짜 + `release_at_us`). PIT 키는 `available_at_us`. 리더는 `as_of`/`release_at_us` 순서로 읽는다.
  - COT 데이터셋: 계획 A7은 TFF Combined `yw9f-hn96`, 구현은 Futures Only `gpe5-46if`. 구현을 유지하고 plan §2 A7에 차이를 기록(옵션 포함 Combined는 별도 산출물로 추가 가능).
  - Bybit/OKX 과거 OI의 `available_at_us` = 수신 시각(보수적). 과거 재생에서는 합산 행 대부분이 결정 시각 뒤에 가용 → 재생에서는 사실상 MISSING, 섀도우 실시간에서 의미. 거래소 과거 OI를 B_RECONSTRUCTED(값 시각 + 지연)로 둘지는 I48에서 판단.
  - 공포탐욕·스테이블코인 CLI의 `observed_at_us`는 요청 전 시각(COT·OI는 수신 후) — S3, 순방향 관측 행이 약간 이르게 표기될 수 있음(미래 사용은 아님).
  - 오프라인 미검증: CFTC 시장 코드·공휴일 달력, 각 원천 응답 형태와 공개 지연 → 백필(A) 실행에서 실측.

## 저장 계약
`ARCHITECTURE.md` §3-4 N1(소비자 없는 저장 금지)에 따라 §3-3 R16~R19 행과 실제 레이크 쓰기(백필 A)는 커널 리더(I47 ⓑ)가 들어간 뒤에 한다.

## 정리
basetemp `C:/pt/i47` 삭제(355KB + 재실행분). 작업 폴더 `C:/pt/wt_i47a·b·c`는 이 커밋 뒤 삭제(내용은 본 트리에 반영, `wt_i47c/python/I47_B3_report.md`의 근거 요약은 이 문서와 plan §2에 남김).
