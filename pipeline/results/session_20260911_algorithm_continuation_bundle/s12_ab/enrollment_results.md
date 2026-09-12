# S12 경제 비교 준비 — 등록 분모와 통계 원값 (2026-09-11)

**구현·독립 검수·전체 회귀 완료: 엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일.** 1skip은 Windows symlink 생성 권한 부족이다. 최종 증거를 봉인한다.
이 기능 보완을 historical maker 정책의 경제 효과나 S12 전체 완료로 해석하지 않는다.

## 원인과 공통 계약

기존 `EntryPreparationService.prepare`의 승인·예약 COMMIT 다음에 별도 measurement DB의 root를
열었다. 그 open이 실패하면 승인된 후보 자체가 측정 cohort에서 사라져 기존 성공7개만으로 비용을
추정했다. [실제 TEMP 반례](economic_contract_refute_20260911.md)의 S1을 채택했다. 단순 저장 실패를
기존 accepted maker의 체결/STOP 실패로 바꾸지 않는 것이 함께 유지할 계약이다.

`PassiveMeasurementSpec`의 최초 book/q/context/기한을 `EffectStore.prepare`의 같은 transaction에
등록한다. 기존 post-COMMIT write fence에서 가시성을 봉인한다. 원본 등록과 부속 DB 전달은 별개이며
두 DB의 원자적 COMMIT을 주장하지 않는다. 부속 DB가 실패해도 성숙 등록 대상은 비용 분모에 남는다.
원본 등록이 실패하면 승인·예약·outbox도 함께 rollback한다. maker/taker 양쪽의 공통 candidate이며
AGGRESSIVE_REQUIRED 등 원래 hard-ineligible은 등록하지 않는다.

비용 소비자는 같은 cutoff의 기대 목록과 기존 revision-chain PIT cohort를 대조한다. known missing,
root 누락·상충·미가시성을 보존하며 성공한 일부만으로 통계를 만들지 않는다. 확인된 future birth는
과거 집합에서 제외하고, 누락/손상된 지식 시각은 명시적 source unavailable로 구분한다. legacy 대상은
기존 정확한 cost-context token·ENTRY action·준비/commit 시각·승인 symbol/side/q로 대조한다.
원 spec이나 최초 기한을 확보하지 못한 legacy는 현재 설정/현재 호가로 소급 생성하지 않는다.

원본 등록과 root는 기존 strict codec을 공유한다. UTC/KST 표기만 다른 같은 instant는 동등하며
중복 JSON key·비유한값·필드 손상은 거절한다. duplicate prepare는 원본·시각을 보존하고 다른 spec은
충돌이다. 승인 cost-context token과 다른 spec으로 대상 집합을 바꾸는 공개 API 경계도 거절한다.

자동 부속 DB 재처리는 이 슬라이스 범위가 아니다. 원본과 명시적 결측을 보존하며 기존 all-history
결측 정책은 유지한다. 이미 accepted된 maker의 복구·부분체결 대사·STOP·cancel cutoff·잔여 정산은
기존 경로를 사용한다. 운영 DB·봇·collector·환경 설정·dependency·실주문 경로는 변경하지 않았다.

## 보고서 원값

DailyEquityPoint와 ArmResult의 통계용 log_return 반올림만 제거했다. 금융 표시값 반올림과 `-inf`
sentinel은 유지한다. 실제 일별 계좌 생산자→JSON→arm→paired→문서→재계산 **101개 검사 통과**.
[소스 전후·red/green·전체 원 출력](precision_fix_20260911_report.md). tiny 양수는 수치 경계 fixture이며
경제적 유의성 증거가 아니다. 기본 runner의 저장 판정 불일치 일반화는 검수에서 기각했다.

## 역할·검수와 한계

- Lead: 원인 추적·공통 원자성 설계·5개 source 구현·검수 흡수·최종 검증/증거 소유.
- Sartre (Astra medium): 데이터 목록/실제 archive 검증, 이후 disjoint 보고서 정밀도2source/2test 구현.
- Euclid (Astra high): quant/PIT REFUTE, 실제 분모 반례·offset/future/context binding 재검수.
- Linnaeus (Astra high): 별도3개 test 파일에 rollback/crash/legacy/clock/identity 회귀와 TEMP SQLite audit.
- Archimedes (Astra): accepted maker/kill/expiry/STOP 관점 독립 safety REFUTE, 소스 읽기 전용.
- 기존 loopback deepseek-r1:7b: 별도 모델 검수. 첫 긴 excerpt는 HTTP400으로 검수 미수행;
  축소 excerpt의 두 번째 요청은 정상 종료(1,924입력+1,079출력 토큰). 첫 번째 원 요청/실패도 보존했다.
  [실제 요청/응답](enrollment_indie02/result.json). 후속 PIT reader도 정상 종료했다
  (1,891입력+680출력 토큰, [원 응답](enrollment_indie03/result.json)).

로컬 모델 두 번째 응답의4개 주장은 실코드로 기각했다. replay conflict는 새 원본을 끼우지 못하게
하는 승인 원장의 idempotency 계약이며 transaction rollback을 막지 않는다. open 예외는 실제로
caught+logged이고, 무체결 비용은 adverse selection 없이 원 residual completion 비용으로 평가할 수
있다. 자동 재시도 부재는 명시적 범위이며 결측 대상을 성공 분모로 숨기는 경로가 아니다. 이 응답을
최고위험 S0 전체 영역의 인증으로 주장하지 않는다. native 에이전트는 맥락 독립이며 모델 독립은 아니다.

PIT reader 응답은 본문에 문제가 없다고 적고 끝에 근거 없이 `S0 present? yes`를 붙였다.
구체적 finding/경로/반례가 전혀 없는 자기모순 라벨을 기각했으며 이를 승인이나 실제 S0 재현으로 세지 않았다.
독립 quant는 동일 원 반례와 추가12개·원장 mutation3개 검사 그룹으로 I1 context 결속·I2 미래 검열·
I3 offset 동치의 종결을 확인했다. [최종 검수](economic_contract_implementation_refute_20260911_final.md).
별도 safety는 실제 maker 장애4시나리오와82개 회귀를 확인했다.
[체결·STOP·수수료·예약 검증](enrollment_safety_refute_20260911.md). QA의신규29개는
[재시작/분모/원자성 회귀](enrollment_qa_20260911.md)에 보존했다. 이 검사 수를 합산하지 않는다.

소비자 최초 실행은346통과/1실패였다. 임시 localhost 서버의 두 번째 거부 경로 요청에서
WinError10053이 발생했으며, 같은663소스에서 해당 검사 단독1개와 전체347개 재실행은 통과했다.
소스 수정·운영 제어 호출은 없고 첫 실패 원 로그를 보존한다. 연결 종료의 근본 원인은 미확인이다.

사용 스킬: investigate(코드 모드), safe-probe, root-cause-trace. 신규 외부 사실 도입/다운로드는 없다.
원인 클래스 검색: 운영 source/scripts에서 sample_cohort 소비자는 entry_execution 한 곳이고,
Spec 생성→open도 그 공통 경로 한 곳임을 rg/read로 확인했다. 과거 artifact 하니스는 당시 증거로 보존한다.

## 경제 비교 상태

Sartre의 [입력 조사](data_readiness_20260911.md)는 현재 CORE_SYMBOLS가5개임을 실제 설정과 대조했다.
보존된 ETH09-09 aggTrades 하루와 depth receipt2개를 연속 L2나7개 완전한 KST 평가일로 승격하지 않는다.
이전 MODEL tail의 maker0·full KST0·INCONCLUSIVE는 유지한다. 현재 수정에 대한 전체 회귀 완료 후
source를 동결하고 historical 비교 입력·평가 창을 고정하는 작업이 남아 있다.

검사 중인 full-engine 원본 source.zip에서 A/B각329파일을 준비했다. B는 동일bytes, A는 기존
최종 maker 선택 한 곳만 taker로 바꾸며 공통 comparison/passive candidate를 유지한다.
기존 순수12벡터/arm을 재사용해 차등 처리가그선택에 한정됨을 검증했다. 원 데이터 개방/역사 trial은0건이다.
[소스·검사·단일 차이](enrollment_arms/preparation.json). 이 준비를 경제 실험 완료로 세지 않는다.


## 최종 통합 검증

**엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 기존 semantic 검증 source와 비교한 이 슬라이스 변경은7source/5test이며 최종 delta·원본 ZIP·원 명령·pytest log·JUnit·문서를 함께 보존한다. [검증 JSON](enrollment_final_verification.json) · [전체 해시](enrollment_artifact_index_final.json). A/B source는 이 검증 source에서 파생했으며 경제 실험은 아직 실행하지 않았다.
