# 실행 선언 철회 — 원본 보존과 미체결 권한의 분리

2026-09-11. 상태: 이번 실행 선언 철회 계약의 구현·반례 보완·독립 재검수·통합 회귀 완료.
**엔진7830 passed/1 skipped · 소비자347 passed**, 663파일 각 실행 전후 및 실행 간 동일.
전체 개선 목표와 아래 잔여 과제는 열린 상태다.

같은 가격 도면의 전략 선언이 바뀌어도 기존 candidate·intent를 보존하는 방어는 이미 있었다.
이번에는 그 보존을 유지하면서 **이전 선언의 미체결 ENTRY 권한**을 실제 집행 경계까지 철회한다.
이미 수락된 maker의 경제 사실은 대사·보호한 뒤 남은 수량만 취소·정산한다.
지속 FVG/모든 전략 전제의 재평가나 수익 우위 검증을 완료한 결과는 아니다.

## 채택 계약과 실제 배선

초기 [코드 지도](../semantic_execution_mapping.md)의 새 토큰·카운터 제안은 구현하지 않았다.
[설계 반증](../semantic_execution_design_refute.md)을 반영해 기존
`scenario_id → intent.payload_digest → approval → execution_order_facts`를 재사용한다.
scenario ID 자체가 전체 선언의 해시라는 가정도 두지 않는다.

```mermaid
flowchart TD
  A[동일 owner·side·geometry의 실제 선언 변경] --> B[원 episode 최초 철회 기록]
  B --> C[원본 JSON·intent 보존 / 별도 COMMIT 이후 seal]
  C --> D[새 ENTRY·taker 잔여 권한 거절]
  C --> E[이미 수락된 maker 복구]
  E --> F[취소 전 체결·수수료 대사와 STOP 보호]
  F --> G[현재 시각 취소 요청]
  G --> H[cutoff까지 tape coverage 확인 후 잔여 정산]
```

| 계층 | 실제 변경과 경계 |
|---|---|
| 04 저장소 | `infra/scenario_store.py:1371,1685`의 실제 READY/progress 보존 분기에서 원 episode당 최초 철회 한 건을 기록한다. 원본/제시 후보의 정확한 JSON·SHA256, 기존 의미/v4 geometry 지문, 기록/가시 시각을 보존한다. |
| 시점·불변성 | `scenario_store.py:1749`의 별도 write fence 안에서 source COMMIT 이후 물리 시각을 seal한다. 실패 시 unsealed, 재시작은 현재 시각으로만 seal한다. 삭제·교체·소급 갱신은 금지한다. A→B→A, reaper 이후 원 ID 재삽입으로 권한이 복원되지 않는다. |
| 05 발행 | `scenario_store.py:1990`은 intent CAS와 같은 transaction에서 철회를 읽고 leg/cursor/outbox/evidence 변경 전에 거절한다. `app/watch.py:337`은 철회된 pre-intent 레그를 `RISK_DENIED`로 종결한다. unsealed/clock-stale은 재평가한다. 구조적 `INVALIDATED` 사실을 만들지 않는다. |
| 06→07 집행 | `infra/effect_store.py`의 prepare, claim, passive accept, taker fill은 각 SQLite write transaction에서 공통 guard를 적용한다. `available_at=None`은 observed_at을 사용한다. prepare 거절은 `app/entry_service.py:434`의 기존 disposition/binding 경로로 기록한다. |
| 수락 이후 | `app/entry_execution.py:772`는 CLAIMED+durable acceptance를 일반 신규 권한 검사보다 먼저 복구한다. PREPARED는 기존 deterministic NEW 복구로, NEW/PARTIAL/FILLED는 기존 drive로 간다. partial은 새 체결·STOP 보호 뒤 잔여 권한을 검사하고, full은 기존 최종 보호 경로로 종결한다. |
| 손상 경계 | `EntryDeclarationInvalid`는 명확한 철회 metadata/schema 오류만 구분한다. accepted maker 경로에서만 `entry_declaration_invalid` 취소 이유로 처리한다. lock·I/O·호출 시각 오류를 삼키지 않고 손상 원문도 보존한다. |
| 조립 | `app/bootstrap.py:974`는 ScenarioStore에 기존 exchange clock을 주입한다. EffectStore와 같은 main_db/clock을 사용한다. ADD, 보호·축소 정책과 단일 집행 경로는 유지한다. |

guard는 과거 데이터 조회가 아니라 **현재 주문 행동의 권한 검사**다. row가 존재하는데 seal이
없으면 `entry_declaration_unsealed`, decision clock이 recorded/visible보다 과거이면
`entry_declaration_clock_stale`, 그 외는 `intent_semantic_stale`이다. 미래 row를 역사 cutoff로
필터링해 옛 주문을 허용하지 않는다. 역사/학습 소비에 이 guard를 새로 배선하지 않았다.

관측 frame·참고 문구·label 순서/중복, 다른 geometry는 철회 근거가 아니다. 원본보다 오래된
capture와 같은 blueprint의 낮은 버전도 제외한다. 서로 다른 blueprint ID의 버전 숫자는 비교하지
않는다. 원본이 손상된 sibling은 보존하며 가짜 철회 증거를 만들지 않는다.

## 실제 반례와 보완

| 발견 | 실제 수정 전 결과 | 수정 후 검증 |
|---|---|---|
| 이전 선언으로 새 진입 | 봉인 S11에서 prepare/claim/fill 경합·재시작 5개가 실제 fill=1로 실패했고 정보만 변경한 control은 통과했다. watch 3개와 저장소 CAS 2개도 실제 오래된 intent 발행을 재현했다. | 기존 write fence에 공통 권한 판정을 연결하고 pre-intent 종결 및 새 episode 독립성을 확인했다. API/Import 오류를 제품 반례로 집계하지 않았다. |
| 같은 passive client의 taker fallback | QA1이 `available_at=None`인 체결에서 guard가 빠지는 반례 두 건을 발견했다. | observed_at fallback으로 교정했다. maker 예외는 durable passive row와 maker liquidity role 둘 다 있어야 한다. |
| **S1-1 accept→NEW 크래시** | 수락 후 NEW 전 크래시·철회·재시작에서 tape0.3을 기록/보호하지 않고 예약을 해제했다. no-withdrawal control은 정상 대사했다. | 수락 의무를 먼저 복구한다. 직접 `resume_entry_or_abandon`도 accepted row가 있으면 거절한다. NEW 복구→0.3 체결/STOP/fee→현재 cutoff→coverage 이후 잔여 정산과 반복/재시작을 검사했다. |
| **S1-2 철회 기록 손상** | TEMP의 실제 철회 hash를 손상시키자 NEW0→0.3, PARTIAL0.4→0.7의 새 체결이 누락되고 취소도 요청되지 않았다. 일반 API가 손상을 생성한다는 주장은 아니다. | typed 손상 판정을 accepted maker 대사/보호 뒤로 제한한다. 손상 원문·원본 candidate/intent를 유지하며 신규 taker는 거절하고 잔여를 정산한다. |

S1 발견 직후 첫 `full_engine/` 실행은 중단했다. `interrupted.json`의 소유 검사와 실제 종료 증거,
당시 소스 ZIP·부분 로그를 보존한다. 이 실행은 통과 결과가 아니다. R2 반례 4개를 검수 당시의
봉인된 구현에서 실제 assertion 실패로 확인한 뒤 수정본에서 모두 통과시켰다.

## 실행한 검증

- 저장소 작성자: 240 passed. 독립 재실행: scenario store193 passed, 물리 write fence·seal·ABA·
  경합 등10그룹, typed 오류6개. 서로 겹치는 수치이므로 합산하지 않는다.
- QA2: 기존60개와 새4개를 포함해 **passive64 passed**. 소스/테스트653파일 전후 동일.
- lead R2 통합 표적: entry/watch/bootstrap/effect/scenario/entry-evidence **508 passed**,
  소스/테스트/소비자663파일 전후 동일.
- Desk·복기 등6파일: **347 passed**, 663파일 전후 동일. [실제 검증](consumers_r2/verification.json).
- 최종 엔진: **7830 passed/1 skipped**, 663파일 전후 동일. pytest669.25초,
  wrapper671.422초. [실제 검증](full_engine_r2/verification.json), [전체 로그](full_engine_r2/pytest.log),
  [JUnit](full_engine_r2/junit.xml). skip은 `test_process_lease_rejects_symlink_lock_path`의
  Windows WinError1314(이 호스트의 symlink 생성 권한)다. 두 최종 실행의 전후 네 manifest가 모두 같다.

대표 실행 명령(실제 전체 argv·TEMP 경로·시각은 각 `started.json`):

```powershell
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/run_checks.py full_engine_r2 tests/auto_trade
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/run_checks.py consumers_r2 tests/test_crypto_dashboard_app.py tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_capture_audit_cell_decomposition.py tests/test_desk_direction_axes.py tests/test_desk_navigation_data.py
```

## 역할·검수와 증거 범위

lead가 경계·통합·채택 판정을 맡고, Poincare는 ScenarioStore 두 파일, Gibbs는 passive 테스트 한 파일을
배타적으로 작성했다. Noether는 채택 설계 반증, Pasteur는 시점/영속성, Archimedes는 실행/보호를
읽기 전용으로 검수했다. Planck는 기존 계획·체크리스트·세션 문서 동기화를 맡는다.
이 구간의 native 역할들은 제공된 Astra 계열이며 Sol/Terra/Luna를 호출한 것으로 표시하지 않는다.

로컬 `deepseek-r1:7b`는 R1과 R2의 선택 함수 발췌를 별도로 검수했다. 기존 review script의
`openai` 패키지가 없어 설치 대신 동일 system prompt와 표준 라이브러리로 loopback에만 요청했다.
R2는 입력3188/출력1525토큰, stop, source drift0이다. 잘못된 줄/함수 주장과 일반적 추정을
실코드로 대조해 처분했다. 채택 finding0, 구체 반례 없는 기존 보호 경합 우려1건은 uncertain이다.
이 응답을 전체 S0 없음의 인증으로 삼지 않는다. [모든 주장별 처분](indie_disposition.md).

주요 근거: [저장소 결과](store_core/results.md), [QA2](passive_r2_report.md),
[시점 검수](quant_review.md), [안전 검수와 원 반례](safety_review.md).

[R2 안전 재검수](safety_review_r2_report.md)는 두 S1의 실제 반례를 다시 실행해 종결했다.
valid/corrupt expired partial의0.7 maker 체결·보호·수수료·잔여 정산·taker0도 확인했다.
14개 독립 시나리오 중 첫 실행13개가 통과했고, prepare 이전 projection 부재를 None으로
잘못 기대한 검수 fixture 한 건은 실제 KeyError 계약으로 교정해 별도로 통과했다.
별도 kill·fence·신규 노출 회귀23개도 통과했다. 각 실행663파일 전후 동일이며,
검수 범위에서 추가 accepted S0/S1은 발견되지 않았다.

봉인 S11의663파일과 비교한 이번 구현 차이는 소스7개·테스트5개다. 별도 검증 ZIP과 전후 해시로
이전 UI/엔진 변경을 포함한 검증 당시 상태를 보존한다. 이전 S11/후속 증거 인덱스를 소급 교체하지 않는다.

최종 검증 소스 ZIP SHA256:

- 엔진: `28fa42129b2cedab1f00f3f376f6a66279ab6bbcff720d8006a1a006f4bdf77f`.
- 소비자: `141060addf0d511572f421700b13e00016ff288ba9b7facffde6ace0ac7ccd8f`.

ZIP 파일 자체의 생성 메타데이터는 다르지만 내부663파일의 경로·내용 해시는 동일하다.
[최종 검증](final_verification.json)은 ZIP 모든 멤버·현재 소스·JUnit·AST·정적 안전 검사·
범위 지정 diff 검사를 대조한다. [원본 대비 실제 변경](source_delta.json),
[문서 보존 ZIP](verified_docs.zip), [증거 파일 인덱스](artifact_index_final.json)로 후속 변경과 구분한다.

## 남은 범위

S12 historical tail은3037틱, 양쪽 진입/종결 각1건, maker0, 완전한 KST 평가일0이었던
**INCONCLUSIVE_NO_PASSIVE_SELECTION** 판정을 유지한다. 합성 maker 경로와 이번 권한 검증은
경제 비교를 대신하지 않는다. S11 다른 자료 계약·대표 snapshot 집계 의미, 지속 FVG/전 술어 수명,
S06·S10 및 S13~S18은 중앙 PLAN의 기존 의존성 순서로 이어간다.

운영 봇·collector 시작/종료/재시작·배포는 수행하지 않았다. 모든 constructed store는 TEMP이며
실주문/서명·설치·환경 파일·stock 코드·commit/push를 변경하지 않았다. 실행 중인 외부 운영 파일의
전역 불변까지 증명하지 않는다. 전체 개선 목표는 열린 상태다.
