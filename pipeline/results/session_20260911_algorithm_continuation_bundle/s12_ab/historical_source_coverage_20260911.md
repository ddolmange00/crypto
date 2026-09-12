# S12 preserved snapshot coverage — 2026-09-11

**판정: 기존 snapshot을 정확히 재사용할 수 있으나, core5 연속 L2·7개 완전 KST일 경제 비교에는 부족합니다.** 원본 snapshot SHA는 이전 export metadata와 동일합니다. 새 시장 데이터나 새 성과를 발견한 결과가 아닙니다.

## 격리·무변경 증거

- 모델/역할: 현재 Astra researcher/data-quality. Sol/Terra 호출이나 추가 에이전트 없음. safe-probe 적용.
- 원본 `bundle/passive_measurements_snapshot.sqlite3`, `-wal`, `-shm`를 OS TEMP에 함께 복사. 복사 전/직후/조회 종료/최종 SHA256·size·mtime가 모두 동일했습니다. WAL은 0 bytes, SHM은 32768 bytes. 원본 SQLite 접속 0.
- TEMP DB만 `sqlite3.connect(file:...?...mode=ro)` + `PRAGMA query_only=ON`으로 조회. 실제 database_list 파일 경로가 TEMP와 일치, query_only=1, quick_check=ok. 제품 store import/constructor/schema initialization 없음. SQL trace 전체는 `_raw.json`에 있습니다.
- 원본 DB SHA256 `07e1fc45e23b296d3287bf7e9288de68332105aede3861a2dd81bca38066efcd`; 기존 export 시각 2026-09-10T19:27:40.042225Z. 전체 triplet 및 TEMP 복사 전 바이트 확인은 `_raw.json`, 최종 확인은 `_verification.json`.

## 전체 root·revision·원시 입력

| 심볼 | root / context | revision | 고유 book | 고유 aggregate |
|---|---:|---:|---:|---:|
| BTCUSDT | 1 / 1 | 14 | 1 | 589 |
| ETHUSDT | 1 / 1 | 15 | 2 | 1185 |
| SOLUSDT | 3 / 2 | 43 | 4 | 1014 |
| XRPUSDT | 1 / 1 | 14 | 1 | 390 |
| BNBUSDT | 4 / 4 | 57 | 5 | 1452 |

- 총 10root·143revision: 모든 root head는 completed/horizon_complete. revision 전량은 pending133·completed10. 실패상태를 제외한 조회가 아니라 두 테이블 전체 SELECT 결과입니다. 저장되지 않은 enrollment의 부재 여부를 이 DB만으로 증명하지는 않습니다.
- 고유 book13개는 symbol+원 book 필드·시각·source_frame_id의 canonical identity로 구분했고, 각 심볼 안 level payload도 각각 다릅니다. ETH 기존 export의 2개는 각각 DB의 다른 원 book에 일치합니다. 따라서 **2개는 ETH 추출 범위**, 전체 DB가 2개라는 뜻이 아닙니다. decision/completion/first-completion 반복 참조를 새 호가로 세지 않았습니다.
- 원시 aggregate 총4630개(symbol+aggregate_id), 반복0. BTC589·ETH1185·SOL1014·XRP390·BNB1452. BTC/ETH/XRP 단일창의 인접 ID gap0, SOL 창 사이2·BNB 창 사이3. 이는 개별 선택된 측정 구간의 특성이며 연속 하루·L2 coverage 증명이 아닙니다.
- 각 root의 accepted/deadline/context/provenance와 revision clock 범위, 실제 raw book·aggregate·sample JSON 전량은 `_raw.json` 및 `_summary.json`에 있습니다. 소스 테이블 두 개 외 데이터 생성·재생을 하지 않았습니다.

## 시간·coverage 계약

- 모든 측정 horizon120초. accepted 전체 UTC 2026-09-09 17:47:54.357869~2026-09-10 19:15:59.299433, 최종 deadline19:17:59.299433. 이 양 끝 사이를 연속 관측으로 이어 붙일 수 없습니다.
- book은 as_of/levels/source_frame_id만 보존합니다. 실제 exchange event timestamp·depth diff U/u/pu chain이 없으므로 event time을 receipt에서 만들거나 snapshot 사이 L2를 보간해 실제 관측으로 부르지 않습니다. BTC/XRP에는 보존 book이 각각1개뿐입니다.
- aggregate에는 실제 event_time과 REST available_at이 따로 있습니다. 예: BNB event05:01:00.059 → receipt05:01:04.719765. 이를 archive event-time 가정으로 소급 변환하지 않습니다. 원장 available/write/visible도 별도이며 visible 범위 UTC09-09 17:47:54.360863~09-10 19:18:03.688530입니다.
- export는 09-10 19:27:40의 current committed revision set입니다. 원 수신·commit·visible 필드를 보존했지만, 과거 membership의 독립 시점 snapshot은 아닙니다. 늦게 알려진 completion/receipt/visible을 앞선 선택에 쓰면 안 됩니다. 09-10 자료를 09-09 역사 입력으로 이동하지 않습니다.
- nq(normal_quantity)는4630개 모두 필드 미보존입니다. optional absence 그대로 유지합니다. 0·quantity로 채우지 않습니다. reception_basis도 미보존이며 기존 codec 기본 request_response라는 해석과 원문 부재를 구분했습니다.
- core5 모두 존재하지만 같은 전체기간·40일 warmup·7개 완전 KST일 자료는 아닙니다. 연속 L2와 full-day tape가 없으므로 이 snapshot에서 충분한 KST 평가일을 주장하지 않습니다.

## 재사용·다음 요건

기존 snapshot digest와 ETH export13→2 범위 매핑이 확인됐으므로 추가로 같은 census를 반복할 필요는 없습니다. lead는 원 triplet/hash를 고정하고 개별120초 원입력·codec·시각 경계 재현에 재사용할 수 있습니다. 경제 비교에는 동일한 사전고정 전체기간의 core5 봉/mark/funding + 실제/명시 MODEL book·tape availability가 별도로 필요합니다. 후보 조건부 측정10개를 연속 시장 경로 또는 독립 성과 표본으로 전용하지 않습니다. 기존 A/B tail census·archive trade 매칭·runner 선택은 이번 범위 밖입니다.

증거: `_probe.py`(TEMP 복사/조회), `_raw.json`(전량 SQL 결과+명령+시각+해시), `_analyze.py`/`_summary.json`(분류·호가 매칭·시각 범위), `_verification.json`(원본 최종 일치), `_artifacts.json`(산출 SHA). 쓰기 범위는 `historical_source_coverage_20260911*`와 OS TEMP뿐입니다. 이전 data_readiness·계획·source/test·운영DB는 수정하지 않았습니다.
