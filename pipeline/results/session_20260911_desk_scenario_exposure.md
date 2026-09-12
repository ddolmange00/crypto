# 09-11 다음 세션 GOAL 계획 인계

**범위: 계획 작성·자료/코드/공식 문서 대조. 엔진·화면 구현과 운영 재개는 하지 않았다.**
실행 시작점은 [중앙 PLAN의 GOAL](../../01_flow_V3/PLAN.md#desk-exposure-goal)이다.
그 안의 명령문으로 DX00~DX09와 S06/S10/S11/S12/S13~S18 이월을 다음 명시 GOAL에서 수행한다.
유료 공급자/키 권한과 성능 검증을 아직 확보한 것으로 간주하지 않는다.

## 읽은 자료와 판단

사용자 DOCX의 15절·부록 A/B/C, 비어 있지 않은385문단·33개 표를 문서 순서대로 읽었다.
[원문·이미지·추출·SHA256](session_20260911_desk_scenario_exposure_bundle/README.md)을 보존했고,
문단별 요구의 계획 착지점은 [추적표](session_20260911_desk_scenario_exposure_bundle/requirements.json)에 둔다.
문서는 스스로 성능 미검증 제안이라고 명시한다. 레이아웃 편집/납품이 아니므로 DOCX render는 하지 않았다.

- 롱숏/OI/funding/CVD/depth·청산 snapshot·Hyperliquid cohort는 기존 생산·저장·소비 경로를 재사용한다.
- 예측 청산 heatmap·온체인 exchange/whale/stablecoin 수치는 조사 범위에서 새 공급/저장 계약이 필요했다.
- 최신 Binance top-account/top-position 문서의 키 요구와 기존 public transport의 키 거부는 실제 선행 제약이다.
- CoinGlass heatmap은 추정 레버리지 구간·Professional/Enterprise API 조건이다.
  Glassnode/CryptoQuant는 metric별 권한·시간 해상도·주소 라벨 revision·PIT 여부를 확인해야 한다.
- 현재 실제 렌더는 shell.html 인라인이다. 별도 JS 파일을 합친 정적 테스트 문자열은 활성 배선의 증거가 아니다.
- Campaign은 기존 주문 ID/포지션/예약을 보존한 관계·귀속으로 흡수한다. 기존 연구 Campaign과 구분한다.
- 목표 노출은 체결분과 체결 가능한 대기분을 포함하며, gross/net·margin·캠페인 예산·ECV 단위를 분리한다.
  증가 여유를 음수 축소량으로 쓰지 않고 증가/축소 대기·취소 경합을 별도로 처리한다.
  공동 심볼 목표는 캠페인/부모별로 배분하며 같은 목표를 중복 소비하지 않는다.
- hedge는 이미 지원되는 기능으로 취급하지 않는다. 일반 반대 진입 차단과 구분되는 검증된 관계·06/07 경로,
  부모 선택·한쪽 fill·gross/margin·보호/재시작을 DX06에 명시했다.

공식 근거와 로컬 경로/제한은 [01 research](../../01_flow_V3/01_observe/research.md)의 DX 절,
아키텍처 채택/기각은 [04 research](../../01_flow_V3/04_scenario/research.md)의 09-11 절에서 확인한다.

## 다음 GOAL의 작업 분해

DX00 인수/S12 상태 → DX01 실데이터 → DX02 근거/반증/두 축 → DX03 동시 시나리오 →
DX04 캠페인·레이어 → DX05 목표노출·위험 → DX06 관리/헤지 → DX07 5화면 → DX08 평가 → DX09 통합.
DX07은 각 데이터 계약 완료에 맞춰 병행할 수 있다. S12가 계속 실행 중이면 독립 작업을 계속하고 중복 기동하지 않는다.
각 오너 plan에 실제 파일/식별자, 새 interface, 수행 체크박스, 실패 반례, 검증 명령을 기록했다.
UI는 [DESIGN_DESK_V2 §23](../../01_flow_V3/DESIGN_DESK_V2.md#desk-image-20260911)이 다음 목표다.

기존 S12의 정확한 실행 조건·기존 PID 이력·마지막 검증은
[이전 인계](session_20260911_algorithm_continuation.md#09-11-세션-종료-인수인계)를 사용한다.
이번에 그 process/DB/산출을 다시 조회하지 않았으므로 현재 상태는 미확인이다.

## 실패 사전 점검과 설계 반영

실패 가정: 데이터와 화면은 늘었으나 다른 시점/단위의 숫자로 목표를 만들고 중복 주문·귀속 오류가 발생했다.
검토한 구체 실패는 키 권한 착각, 요금제 차이, actual/estimated 청산 혼합, top/onchain whale 혼합,
개정 history 소급, snapshot coverage 전수화, 중복 evidence, 다중가설 확률 오인, pending 누락,
net0/gross 위험 누락, ADD 부모 모호, 예산 재활용, partial attribution 불일치, S12 arm 변조,
dormant renderer만 수정, 반복 outcome으로 holdout 오염이다.
주요 보완은 DX01 availability/권한 contract, DX02 dedup, DX04 원자 ledger,
DX05 pending·gross·예산, DX07 활성 source 확인, DX08 고정 trial/인과 평가에 반영했다.

## 위임·스킬·검증

- Newton: 데이터 producer→store→engine/Desk, 원천 의미·coverage·인증 guard. 파일 읽기만 수행.
- Boole: 기존 scenario/leg/position/risk/execute/manage/learn 경로·hedge/단위/귀속의 독립 검토. 파일 읽기만 수행.
- lead: DOCX 전량 읽기·공식문서 조회·일부 source 원문 재대조·계획 통합·문서 검증.
- 사용: documents(읽기), writing-plans, investigate, agent-reach(web/Exa→공식 문서),
  thinking-models(pre-mortem). UI 계약은 앞서 확인한 impeccable 제품 원칙을 적용한다.
- 새 구현용 deep/indie review·전체 pytest·실화면 검증은 다음 GOAL의 작업이며 이번에 수행했다고 주장하지 않는다.
- 계획 검증 결과는 `verification.json`, 두 렌즈 후속 처분은 `plan_review.json`에 보존한다.

### 최종 계획 검수 결과

초기9건과 재검수에서 추가된 책임 불일치1건을 채택·보완했다. 두 검수자의 마지막 재확인에서 담당 항목은
계획 수준으로 해소됐다. 구현·독립 모델 계열 검수·실제 API 접근 성공을 뜻하지 않는다.

- 데이터: 시계 경과 만료, 관측창/미래 예측창, series/revision/receipt, coverage 분모/누락 영역,
  시나리오 만료 생산 책임을 명시했다.
- 거래: 증가/축소 대기와 취소 경합, 심볼→캠페인/부모 배분, 실제 손실 예산·진입원가 기준 stop 위험,
  선택 레이어 수량과 실제 평단 회계, 05의 수량 승인 권한 부재를 반례로 고정했다.
- `.venv/Scripts/python.exe -B pipeline/results/session_20260911_desk_scenario_exposure_bundle/verify_plan.py`
  실행 결과 PASS: 원문385문단·23요구·이미지8영역·DX10작업, 로컬링크34개·기존 테스트 경로53개 확인.
  PHASE/01_flow_V3의 변경16문서 외 기존 오너 본문을 보존했고 앱/테스트812파일의 hash 변화는0이었다.
- 위16문서 대상 `git diff --check`는 종료0이다. LF/CRLF 변환 경고만 있으며 구현 테스트 결과로 세지 않는다.
- 최종 문서 사본·원문·조사·검수·검증 출력의 SHA256은 bundle의 `artifact_index.json`에 보존한다.

## 미충족 외부 조건

유료 데이터 선호와 보유 서비스 이름을 비차단 질문으로 확인 요청했다. 응답이 없으면 기존 보유 우선,
추가 구독/키 발급은 미승인으로 가정한다. 키 값은 요청하지 않았다. API 가격·권한·재배포 조건은 실제 선택 전에 확인한다.
외부 의존성 때문에 실제 데이터를 못 연결하면 해당 DX01 요구를 blocked_external로 유지하면서 독립 구현을 계속한다.
OOS 표본/coverage가 부족하면 성능 결론은 INCONCLUSIVE로 남긴다. 이것을 '전부 완료'로 바꾸지 않는다.
