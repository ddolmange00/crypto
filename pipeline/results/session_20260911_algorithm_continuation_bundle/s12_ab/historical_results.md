# S12 고정 역사 입력·자정 평가 경계 보완 — 2026-09-11

**첫날 손익 소실 S1을 수정했고, 엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일를 확인했습니다. 전체 7개 KST일 A/B는 실행 중이며 경제 효과는 미확정입니다.**

## 수정과 독립 검수

`replay/report.py:1343`은 actual instant를 universe의 midnight−1ms coordinate로 변환하지 않아 첫 자정을
누락했습니다. 첫날−100이 baseline9900에 흡수되어 6개0수익률로 보고됐습니다. 종료−1ms에는 창 밖 자정을
포함했습니다. 한 함수에서 정수 timedelta 변환과 정확한 `[start,end]` 필터를 적용했고 기존 calendar/PIT/
현금·펀딩·mark·부분일·원 float 계약을 보존했습니다. 새61검사는 원본48fail/13pass→전체 관련255pass입니다.

Sartre는 원본보존/펀딩과 bounded 구현, Euclid는 원 반례·actual geometry·독립 경제 검수, Einstein은
취득물·9680 날짜 oracle·PIT 검수와 runner 검토를 맡았습니다. 현재 native는 Astra 계열이며 Sol/Terra/Luna
호출로 기록하지 않습니다. 로컬 DeepSeek(1223+708토큰)의 −1 제거 주장은 helper의 좌표 계약을 오해하여
동일 결함을 복원하므로 기각했습니다. [검수 처분](historical_midnight_indie_20260911/disposition.md).

- [원 반례·protocol](historical_protocol_refute_20260911.md)
- [작성자 red/green·소스 범위](historical_midnight_fix_20260911_report.md)
- [독립 QA](historical_midnight_qa_20260911.md) · [독립 quant 원 출력](historical_midnight_quant_20260911_probe.json)

## 검증된 입력과 한계

core5=BTC/ETH/SOL/XRP/BNB. 전체 원본 범위07-24~09-09, mark1m seed07-23, 실제tape09-02~09-09입니다.
최종 archive3175PRESENT, 343259927bytes. 봉1127520행·tape22852554행의 타입/시간축/ID 연결성을 canonical
loader로 검증했습니다. 9월funding5MISSING은그대로 남고, 실제수신500행×5의 원금리/mark/정산·수신시각을
별도 캡처로 결속했습니다(limit1000 요청이1000행 수신을 뜻하지 않음). [입력 QC](historical_inputs_20260911/merge_validation.json)
· [독립 취득 검수](historical_acquisition_refute_20260911.md) · [funding](historical_funding_20260911_report.md).

고정 창은 CHECKSUM 공급 metadata로 선택한 UTC09-02 15:00~09-09 15:00, KST09-03~09의7일입니다.
`--step 1m --warmup-ticks 58499 --max-ticks 120972`: 기본5초격자120961+실제격자밖funding11입니다.
[실제 좌표](historical_protocol_refute_20260911_actual_geometry.json). OHLC warmup은 측정root 생산이 아니며,
측정은 새 원장에서 자연 발생합니다. 성공root 이식·손익을 본 창 이동·cold-start 비용 제외는 없습니다.

**MODELED book/queue/체결, ARCHIVE_EVENT_TIME_ASSUMED, SNAPSHOT_AT_DOWNLOAD** 한계를 유지합니다.
보존DB에는10root·143revision·고유호가13개가 있지만 개별120초 자료이며 연속L2가 아닙니다. 원본DB/WAL/SHM
전후해시는일치했습니다. [보존 coverage](historical_source_coverage_20260911.md). 실제 호가 우위/체결률/수익을
증명하는 자료로 확대하지 않습니다. 공식 취득 규약은 [Binance 공개 아카이브](https://github.com/binance/binance-public-data)를 참조합니다.

## 실행·소스 봉인

| 실제 실행 | 결과 |
|---|---|
| `run_enrollment_checks.py historical_midnight_full_engine tests/auto_trade` | 7926passed/1skipped, 695.04초 |
| `run_enrollment_checks.py historical_midnight_consumers` +기존6소비자파일 | 347passed, 실패0 |
| `historical_merge_validate_20260911.py` | 5심볼 검증, 오류0 |
| `run_historical_pair_20260911.py resource` | 양팔정상, 총267.718초, 공유seed10000, 예정36/실제37틱/arm, scan오류0 |
| `verify_historical_resource_lineage_20260911.py` | data실행 전2시험 기록·holdout0, TEMP복사본조회/원본해시동일 |

전체 [JUnit](historical_midnight_full_engine/junit.xml) · [verification](historical_midnight_full_engine/verification.json),
[소비자 verification](historical_midnight_consumers/verification.json). skip은 Windows symlink 권한 부족
WinError1314이며 통과로 계산하지 않습니다. 전체ZIP SHA `796dbb65f84a5e465688cc165c5ceb4afac2104f166b064ef57976a57a88eb54`, 소비자ZIP SHA
`cb88f4278307d9f5556f628a9b6a408f47bba0df1d9ba8469dfea4d9697b019b`. ZIP컨테이너 해시가 달라도663파일 내용은두 실행간동일합니다.
직전등록보완 소스 대비 변경은report.py/test_report.py 두 파일뿐입니다. [정규화 diff](historical_source_delta_20260911.patch).

자원확인 결과는 완전일0의 INCONCLUSIVE이며 성과 승격에 사용하지 않습니다. 초기archive indexing을 포함한
시간이므로 총시간을36으로 나누어 장기 실행속도/완료시각으로 일반화하지 않습니다. 종료당시산출20,542,692bytes는
그 시점의 관측입니다. [원 실행](historical_resource_pair_20260911/execution.json) · [시험원장 증거](historical_resource_pair_20260911/lineage_verification.json).

**전체 pair 상태(2026-09-11T05:28:33.923615+00:00)**: A 실행 중, B 대기. 양팔19무기 조립은통과했고 wrapper/worker OS프로세스를
확인했습니다. 창·정책·소스·공유자본을고정했으며 per-arm timeout172800초는 결과에 따라 연장하지 않습니다.
이는 예상 완료시간이 아닙니다. [실행 선언](historical_full_pair_20260911/declaration.json) ·
[봉인시점 상태](historical_run_status_at_seal_20260911.json). 전체원장은 같은campaign에 추가시험을보존합니다.
최종7일날짜목록·실제seed·예정축을 wrapper가검사하며 maker노출/부분·잔여/현금과측정분모 대사는완주후 수행합니다.

사용스킬=safe-probe, agent-reach, 기존 root-cause/investigate 절차. 설치·env변경·외부발행·운영봇/collector 시작·
재시작·주문/서명 경로 변경은없습니다. 정적안전검사는실행하여[]를 확인했습니다. 실행중인전체결과와 목표는
완료 처리하지 않습니다. S11패밀리·FVG·S13~S18·S06/S10 잔여는 중앙PLAN의기존순서를 유지합니다.
