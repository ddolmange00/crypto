# S11 관측 근거·개정·재시작 계약

2026-09-11. 이 관측 계약의 구현·검수·최종 통합 검증을 완료했다. **엔진7740 passed/1 skipped·
소비자347 passed**, 663파일 각 실행 전후·실행 간 내용 해시가 동일하다. S11 패밀리 전체와
S12 경제 비교는 열린 상태이며 이 결과는 운영 재시작·수익 우위의 증거가 아니다.

## 변경과 범위

`ForceOrderRead` → `LiquidationCascadeFact` → `MarketConditionSet` → frame identity → scan →
기존 observation store에 같은 관측 근거를 연결했다. 앞의 두 자료형은 기존 클래스를
`observe/models.py`로 이동했고 기존 import 경로는 alias로 유지했다. 판정 문자열도 유지한다.
새 독립 전략·주문 경로·env 토글은 없다.

- 원 관측의 양쪽 집계, 분별/최근 수신 시각, 연결 시작, coverage, 폐기 분, 복구 cutoff와
  근거 identity가 판정에 붙는다. source kind는 representative snapshot, exhaustive=false,
  notional semantics는 capped observed sum이다. **identity는 정규화된 read의 SHA-256이며
  원 WS 패킷을 보존했다는 뜻이 아니다.** 계산 수식·notional cap·전략 임계는 변경하지 않았다.
- typed witness가 있으면 frame identity에 포함한다. 외부 관측이 바뀐 같은 watermark도 새 행이다.
  같은 `(symbol, observed_at, frame_id)`의 재기록은 중복이다. 기존 행·seq·추가 열·BLOB·index·trigger·
  AUTOINCREMENT 상한을 유지하는 원자적 schema migration을 구현했다. 지원하지 않는 구조는
  변경 전에 명시적으로 거부한다. 운영 DB 마이그레이션을 실행한 증거는 아니다.
- 새 행의 원본 COMMIT 다음에 write fence를 얻어 visible time을 봉인한다. 중간 장애 후에는
  재시작 clock으로 봉인하며 과거로 소급하지 않는다. legacy의 NULL 물리 시계는 unknown으로
  남기고 기존 captured-at fallback을 구별한다.
- 조회는 시점 필터를 먼저 적용하고 개정을 고른다. 최신 NULL 가격은 과거 가격을 되살리지 않는다.
  latest/markout/covariance/Desk/Telegram 및 replay·일일 리포트를 연결했다. 일일 census는
  frame revision 행 수와 고유 관측 좌표 수를 구분한다. 과거 자산 평가는 inclusive cutoff,
  완결 일일 census는 end 이전의 지식만 사용한다.
- schema 조회와 행 조회는 같은 읽기 snapshot 안에서 수행한다. 읽기 전용 SAVEPOINT와 schema
  read로 고정하며 caller-owned transaction과 connection 설정을 보존한다.
- 재시작은 보관 기간(기본 3일) 안의 최신 유효 raw read를 스트리밍으로 찾는다. 새 오류/NULL/손상
  witness는 원장에 남기되 앞선 유효 read의 복구를 지우지 않는다. 배치는128행이며 총건수 제한으로
  과거 유효 read를 잘라내지 않는다. 과거 bucket이나 connection coverage는 복원하지 않는다.
- 공분산 cache는 정확한 가격 panel과 stress 표본 구성을 비교한다. 같은 개수/마지막 시각의
  가격 수정이나 stress 표본의 기간 만료가 cache에 가려지지 않는다. cache/fresh estimator
  동치와 두 옛 key 방식의 in-memory 반례를 별도 검증했다.

주요 실코드: `observe/models.py:157,269,383`, `observe/builder.py:220`, `app/scan.py:1907`,
`infra/observation_snapshots.py:191,364,428,555`, `app/bootstrap.py:698,1245`.

## 검수 흡수

| 발견 | 판정·반영 | 원 증거 |
|---|---|---|
| raw-less fact의 미래 coverage/receipt 우회 | accepted S1; 모든 fact 시각을 capture에 대조, 역전 coverage 거부 | `source_review.md`, `source_review_probe.json`, `source_review_probe_post_R1.json` |
| 잘못된 boolean/schema version 수용 | accepted S2; 정확한 bool/int 및 JSON 중복키/비유한 상수 거부 | `source_review_codec_recheck.json` |
| legacy schema probe와 새 SELECT 사이 경합 | accepted S1; 공통 read snapshot으로 helper/history 소비까지 보완 | `source_review_store.md`, `source_store_race_probe.json`, `store_r2_report.md`, `history_race_report.md` |
| 최신 raw-less/손상 witness가 이전 복구 근거를 가림 | accepted S2; retained history에서 첫 유효 read를 선택 | `consumer_review.md`, `c1c2_fixed.xml` |
| unsealed 행 때문에 신선도 표시만 최신으로 보임 | accepted S2; 가격·시장·신선도에 같은 sealed 조회 사용 | `consumer_review.md`, `freshness_fixed.xml` |
| 수집하지 않는 심볼에 NO_EVENT coverage 주장 | accepted S2; collector 구성 심볼 검사 | `symbol_red.xml` → `source_final.xml` |

과거 단계 보고서의 open finding은 후속 재검증으로만 종결한다. 어떤 검수도 운영 매매의 S0 발생을
실증한 것으로 확대하지 않는다. 실제 PIT helper의 미래 지식 누수 반례 자체는 경합 수정 근거로 보존한다.

## 역할·검증 기록

현재 도구에 Sol/Terra/Luna가 노출되지 않아 Astra 기본 상속 모델로 분담했다. Schrodinger가 저장소를
구현하고 lead 작성 소비자를 검수했다. Epicurus는 source/PIT/store를 독립 맥락에서 검수했다.
Descartes는 history 소비자를 구현했다. Lead가 raw model·producer/scan/bootstrap·현재 조회 소비자와
통합을 소유했다. 같은 모델 계열의 맥락 독립 검수이며 모델 계열 독립 검수로 표시하지 않는다.

표적 결과는 서로 겹치므로 합산하지 않는다. store 후속52, history 후속134, source 후속86,
부팅/조회 C1·C2 3, 이전 current reader222가 통과했다. 초기 부팅 통합119개 중1실패는 테스트가
실제 monotonic clock에 이미 지난 deadline을 줘 scan이 시작되지 않은 원인이었고, 실제 deadline과
scan 도달 assertion을 고쳐 재검증했다. 수정 전/후 XML을 함께 보존한다.

최종 검증은 프로젝트 `.venv/Scripts/python.exe -B`로 기존 `run_validation.py`를 실행했다.
실제 pytest argv·TEMP 경로·시작/종료 시각은 각 `verification.json`에 보존했다.

| 실행 | 결과 | 증거 |
|---|---|---|
| `full_engine tests/auto_trade` | **7740 passed, 1 skipped**, 실패/오류0; XML671.773초 | [verification](full_engine/verification.json), [JUnit](full_engine/junit.xml), [log](full_engine/pytest.log) |
| `consumers` (Desk·복기 등6파일) | **347 passed**, 실패/오류/skip0; XML28.704초 | [verification](consumers/verification.json), [JUnit](consumers/junit.xml), [log](consumers/pytest.log) |

skip1개는 `test_process_lease_rejects_symlink_lock_path`의 Windows symlink 권한 부족
(WinError1314)이다. 두 실행의 `source_before.json`/`source_after.json`은 각각663파일이며
네 해시 맵이 동일하다. 전체 [source.zip](full_engine/source.zip) SHA-256은
`1a7d05e47132fdf76ccacc2c59b0a859e51fb317fe15696fec520f8d02195687`이다.
소비자 ZIP은 별도 생성된 archive이므로 ZIP 해시 동일을 주장하지 않는다.

전체 회귀는 S12의 실제 collector→7개 공통 측정→maker 부분/전체체결 보호 신규 테스트도 포함한다.
관련427검증과 합산하지 않으며 [S12 원장·기능 증거](../s12_exposure/results.md)의 합성 portfolio
조건을 유지한다. historical maker0·INCONCLUSIVE 판정은 바뀌지 않았다.

검수의 최신 종결은 [source/store 후속](source_review_store.md)과
[소비자 C1/C2 재검수](consumer_review.md)에 있다. 실제 C1/C2 3개 재검증과337파일 동일 기록은
`source_final_frozen_review.json/xml`, 복구5·formatter4 재검증은 `consumer_c1c2_recheck.json`에
보존했다. 검토 범위의 미해결 S0/S1은 발견되지 않았다. 이전 open finding·실패 출력은 보존한다.

## 남은 범위

S11 패밀리 전체 완료나 수익 우위의 증거가 아니다. 대표 snapshot의 원문/중복·집계 의미와
funding 등 다른 패밀리 계약의 잔여, 관측 개정과 별도인 intent→pending/partial 의미 개정,
S12 자연 historical maker 노출·경제 비교 등은 중앙 PLAN에 유지한다.
[의미 개정 지도](../semantic_execution_mapping.md)는 코드 대조에 기반한 후속 제안이며 미구현이다. 이 작업은 운영 재시작을
포함하지 않으며 격리된 SQLite·fake source 검증만 수행했다.
