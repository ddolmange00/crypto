# S12 preserved data readiness — 2026-09-11

판정: 파일시스템 읽기 전용 조사 완료. **현재 core5의 40일 준비 + 7개 완전 KST 평가일에 대한 실호가·실tape 동시 입력 충분성은 미입증**입니다. 승리·승격 판정이 아닙니다. SQLite는 하나도 열지 않았습니다.

## 조사 범위와 근거

- `rg --files --hidden --no-ignore data 00_auto_trade pipeline/results`의 100,718 경로를 메모리에서 전수 분류했습니다. 최초 과대 출력은 잘렸으므로 후속 전체 집계로 대체했습니다.
- 데이터 매니페스트 12개를 파싱하고 present 항목의 파일 존재를 모두 확인했습니다(누락 0). 전체 데이터 바이트 해시 재검증은 하지 않았습니다. 원문 manifest SHA와 선언 digest·재계산 digest는 JSON에 보존했습니다.
- datasets/inputs 밖 ZIP과 tar.gz 59개 멤버 목록도 읽었습니다. 코드 스냅샷과 단일 ETH archive 외 추가 시장 입력 매칭은 이 검사에서 발견하지 못했습니다. DB 내부·모든 임의 JSON 본문까지 전수 조사한 부재 주장은 아닙니다.
- 적용 skill: safe-probe — FS 정적 읽기만; source import·DB connect·network·runtime 조작·설치 0. 변경은 이 MD와 동명 JSON뿐입니다.

## 현재 유니버스와 보존 데이터

`00_auto_trade/src/auto_trade/infra/config.py:14` = BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT. core6은 lead가 정정한 옛 용어이며 DOGE를 추가하지 않습니다.

| 보존군 | 기간 / 내용 | S12 제한 |
|---|---|---|
| BTC 장기 | 2021-08-01~2026-07-30 | klines·markPriceKlines·metrics·funding; bookTicker 명시 제외, tape 항목 없음 |
| ETH/SOL/XRP 장기 | 2021-12-01~2026-07-30 | 동일 제한 |
| ETH 최근·합본 | 2026-08-02~2026-09-09 합본 및 겹치는 조각 | 전체 39 UTC일은 40일 준비+7일 평가를 단독 충족하지 못함 |
| BNB | inspected 12 manifests에서 dataset 항목 미발견 | 운영 DB 내부는 미확인 |

정확한 경로·심볼·기간·series별 present/missing·digest는 동명 JSON `dataset_manifests`에 있습니다. 중복 합본은 새로운 노출로 세지 않습니다.

## tape와 호가 시점 계약

- `../public_archive/ETHUSDT-aggTrades-2026-09-09.zip`: SHA256 `fbb1cde8ee2d3a4a9a5f278f9e2072d52ff8a8e8b80b83f8231e4c38d8ee59f9`.
- 실제 CSV 전체 1,089,588행: aggregate IDs 3077528947→3078618534, 비연속 인접쌍 0, transact_time 역행 0, 최대 인접 이벤트 간격 5,594ms. 최초 UTC 00:00:00.005, 최종 23:59:59.824. archive 이벤트 순서 근거이며 로컬 수신·물리 가시성 또는 depth 연속성 증명이 아닙니다.
- CSV header: agg_trade_id, price, quantity, first_trade_id, last_trade_id, transact_time, is_buyer_maker. receipt 필드가 없으므로 역사 가시성은 명명된 eventtime_assumed 가정으로만 사용할 수 있습니다.
- `inputs/captured/captured_depth.json`: SHA256 `4a1c1b16804e3e1157643071b971a012ebd54630f21ba6349d1eb44a1ff884b7`; ETH 수신 UTC 2026-09-09 19:47:39.151502 / 19:49:49.416926. event_time 두 개 모두 null. 원 decision-book 디코딩 보존이며 HTTP 원문이나 연속 topbook가 아닙니다.
- MODEL_DEPTH manifest는 captured_depth를 제거한 MODEL 입력입니다. provenance에 원본이 있어도 연속 실제 호가로 승격되지 않습니다. 한 UTC일 tape는 두 KST일 조각에 걸치며 완전 KST 평가일을 자체 제공하지 못합니다.

## 동일 기간 core5 부족표 — 선택하지 않은 산정 예시

아래는 PnL을 보지 않고 최근 보존 tape 날짜를 끝 경계로 삼은 **획득량 설명용 예시**입니다. 실제 평가 기간·runner는 lead 소유이며 이 표가 trial을 예약하거나 선택하지 않습니다. 평가 `2026-09-03T00:00:00+09:00 ≤ t < 2026-09-10T00:00:00+09:00`; 준비 시작 `2026-07-25T00:00:00+09:00`. UTC 일 파일은 준비+평가 2026-07-24~2026-09-09 (48개), 평가 tape 2026-09-02~2026-09-09 (8개)를 경계 포함해 확보해야 합니다.

| 심볼 | 각 6 TF kline 누락 일수 | 평가 aggTrades 누락 일수 | 실제 호가 |
|---|---:|---:|---|
| BTCUSDT | 41 | 8 | No captured/topbook file entry in inspected manifests; DB contents unknown |
| ETHUSDT | 2 | 7 | ETH two isolated receipts only |
| SOLUSDT | 41 | 8 | No captured/topbook file entry in inspected manifests; DB contents unknown |
| XRPUSDT | 41 | 8 | No captured/topbook file entry in inspected manifests; DB contents unknown |
| BNBUSDT | 48 | 8 | No captured/topbook file entry in inspected manifests; DB contents unknown |

각 날짜의 정확한 배열과 markPriceKlines/TF별 차이는 JSON `missing_matrix_illustrative`에 기록했습니다. 캘린더 존재 검증이며 봉 내부 연속성까지 입증하지 않습니다. ETH 장기→최근 사이 07-31/08-01 같은 경계도 누락 배열에 유지합니다.

## lead에게 넘기는 구체적 다음 입력

1. **우선 안전 스냅샷 후보:** `pipeline/results/session_20260911_algorithm_continuation_bundle/passive_measurements_snapshot.sqlite3` (WAL 존재). 단순 .sqlite3 복사로 완전하다고 가정하지 말고 lead의 일관된 안전 스냅샷 절차로 조사합니다. 이번 sidecar는 원본·WAL 모두 열지 않았고 심볼/기간은 미확인입니다.
2. 추가 후보 `data/auto_trade_runtime/passive_measurements.sqlite3`: 원 측정 spec의 decision_book 및 raw revisions를 심볼별 모든 status 포함해 조사할 가치가 있습니다. `infra/passive_measurement_store.py:229`의 `passive_measurements_v1(spec_json,...)`, `:236`의 `passive_measurement_revisions_v1(aggregates_json,completion_book_json,first_completion_book_json,coverage_complete,as_of,coverage_at,evaluation_at,available_at,written_at,visible_at,...)`; 실제 API `SqlitePassiveMeasurementStore(..., read_only=True)`, `read()` :346, `revisions()` :360. **이 API를 여기서 호출하지 않았습니다.**
3. `data/auto_trade_runtime/observation_snapshots.sqlite3`: `infra/observation_snapshots.py:303`의 observation_snapshots. `obi_json`은 대칭 band notionals·imbalance·sequence·freshness census(:133)이며 raw full depth를 보장하지 않습니다. `observations.sqlite3`는 bootstrap:209 설명대로 flow z-score 시계열입니다. 이름만 보고 book/tape로 채택하지 않습니다.
4. `capture_completeness.sqlite3` 및 runtime.sqlite3의 receipt/원장: `infra/capture_receipts.py:161`의 capture_receipts(`committed_at`, `source_available_at`, `receipt_json`, `receipt_digest`), `read_capture_receipts` :320. receipt는 source closure 근거이지 시장 호가 자체가 아닙니다. DB별 실제 테이블 존재·행수·기간은 안전 스냅샷에서 확인해야 합니다.
5. 안전 스냅샷에서 core5 book coverage가 부족하면, JSON의 missing date/symbol/source 배열을 기준으로 lead가 공개 historical GET 가능성을 검토할 수 있습니다. archive 일별 klines/markPriceKlines/aggTrades 규약은 `replay/dataset.py:156~162`에 있습니다. 과거 날짜의 현재 REST depth 호출은 역사 호가를 복원하지 못합니다. bookTicker 제공 여부는 여기서 네트워크 확인하지 않았습니다.

데이터 채택 전 남은 요건: 동일기간 core5 봉/mark/funding 전체 검증, 수신시각 또는 명시적 역사 가시성 가정, book snapshot/diff sequence와 재동기화 gap, tape ID/시각 및 coverage fence, 경계일·휴지 구간, raw bytes 묶음 digest, prospective 지평 완료 후에만 학습 소비. 새 DB 내용 조사에서 반증되면 이 두 기록에 추가하며 현재 판정을 일반적 데이터 부재 주장으로 넓히지 않습니다.
