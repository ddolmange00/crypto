# STRATEGY.md — CRYPTO_PROJECT 매매 목표 정본 (v3.1 · 시나리오 우선)

> **성격**: 이 프로젝트의 매매 도메인 정본 1개(`~/aibrain/main/instructions/PROJECT_LAYOUT.md` §1). "무엇이 되면 끝인가"와 "그 목표를 구현하는 판단 논리"를 여기 한 곳에 둔다. 계획은 [`PLAN.md`](PLAN.md)가 이 정본에서 파생하고, 커서는 [`aibrain/state/STATUS.md`](aibrain/state/STATUS.md), 완료는 [`CHANGELOG.md`](CHANGELOG.md), 안전선·명령은 [`AGENTS.md`](AGENTS.md), 구조·경계·데이터 계층은 [`ARCHITECTURE.md`](ARCHITECTURE.md)가 소유한다.
> **v3 (2026-09-23)**: 대표님 지시로 판단 순서를 **전략 우선 → 시나리오 우선(생성형)**으로 갈아엎었다. §7~§13·§16~§23의 v2 계약은 유지하고, 앞에 붙인 v3 조항(`*-00`)이 충돌 시 우선한다. v2 전문은 git 이력(`259c42ea`)에 있다.
> **v3.1 (2026-09-23)**: 7렌즈 검수 finding 147건(accepted 146 · disputed 1 · S0 0 · S1 34 · S2 91 · S3 22)과 비평 gap 21건(부록 S-01~S-19)을 해소한 **설계 확정안**이다. 결정 D-23~D-38을 채택했다(§0-2). 매매 판단은 §3~§6(관측·상태·시나리오·관리), §8~§10(사이징·집행·검증), §12(파라미터), §13(반례 TEST-03)에 있고, §20은 stub(정본 = §6)이다. 설계 원문·작동 예시 전문은 `docs/research/2026-09-23-scenario-first-v3/`(06~12)에 보존한다. **상태 = v3.1 설계 확정 · 진행률 0%(설계 동결)**. 코드·로스터·주문 설정 변경은 `PLAN.md` §1 체크포인트 순서로만 한다. 현행 Arm A 봇은 라이브 영구 정지다(D-36).
> **개정 절차**: 목표·플레이북·관리·리스크 절을 바꾸려면 `왜 / 근거(file:line 또는 실험 ref) / 대안 / 영향 계약 / 검증 / 발효 시점 / 기존 캠페인 처리` 7칸을 §0-3 개정 이력에 먼저 적고 대표님 승인 후 본문을 고친다. 세션이 스스로 목표 숫자·정책을 바꾸지 않는다. 코드가 문서와 다르면 코드 검수로 현행을 먼저 판정하고(§11 OPS-04), 문서를 코드에 맞춰 조용히 낮추지 않는다.
> **표기 규약**: `계약` = 논리·회계·시점 경계(버전 변경+계약 검증으로만 수정) · `정책` = 사람이 고르는 운용 한계(명시 승인+발효 시점) · `가설` = 데이터로 반박 가능한 시장 주장(사전 등록 실험) · `예시` = 설명용 값(운영값 복사 금지) · `# unverified initial` = 근거 없는 출발값(재생 실험으로 정한다). 코드 경로는 `00_auto_trade/src/auto_trade/`(현행 Python V3) 또는 `rust/`(목표 커널) 기준.

## §0. 확정 사항 (대표님 결정 · 2026-09-16 v1/v2 · 2026-09-23 v3/v3.1)

### §0-1. 한 줄 목표

> **paper-shadow 런타임(mainnet 공개데이터 · 주문·서명 코드 0)이, 월·주·일봉 지도와 4H 흐름 위에 1H·4H 레벨 시나리오(지지 반등·지지 이탈·저항 돌파·돌파 실패)를 먼저 세우고, 시나리오가 대기 상태일 때만 15m·5m·1m 트리거(=전략)를 평가해 호가창 지정가로 단계 진입하며, 진입 뒤에도 다음 레벨의 같은 4시나리오로 불타기·익절·보호·승격·청산을 한 캠페인으로 관리하고, 같은 관측·같은 정책이면 같은 결정을 내리는(리플레이 = 라이브 동일 커널) 상태에서 측정 사다리 M0→M1→M2→M3를 통과한 상태.** 목표 함수 = 수수료·체결비용·펀딩·미실현손익을 모두 넣은 계좌의 지속 가능한 로그 성장. "완벽" = 입력·판단·행동·오류·복구에 정의되지 않은 경로가 없는 상태이지 손실 없는 거래가 아니다(§1).

**대표님 원문(2026-09-23, 착각 금지용 인용)**: "시장을 읽고 계획을 세우고. 계획에 맞는 전략들 후보를 세우고 전략발화조건과 무효조건 등등을 보면서 여러가지 시나리오를 세운 뒤 … 지지 저항선 파악만 해두고 지지선 반등 시나리오, 지지선 반등실패 시나리오, 저항선 돌파 시나리오, 저항선 돌파 실패 시나리오 이렇게 크게 네가지에서 각 네가지를 지지하는 상황들을 전략으로 만들고 그 조건에 맞게 전략을 발화한다" · "월봉, 주봉, 일봉 이런거로 흐름을 읽고 4시간봉으로 흐름 읽고 이제 1시간봉으로 시나리오를 세우고 그 밑에서 15분, 5분, 1분, 호가창으로 지정가 진입" · "진입해서도 끝이 아니라 진입 하고나서도 불타기나 익절 시나리오를 만드는게 중요" · "발화가 적어도 진입 시드라던가 비율 그리고 심볼 수는 5개로도 충분" · "지금처럼 하면 추세 끝물에서 추세진입해서 잠깐 꺾일 때 손절 나는 것밖에 안 되고 추세도 길게 못 먹고 익절도 손절도 제대로 못하는 어중간한 시스템".

### §0-2. 결정 표 (v1 D-1~D-7 · v2 D-8~D-12 · v3 D-13~D-22 · v3.1 D-23~D-38 · D-11 결번)

| # | 쟁점 | 결정 | 영향 절 |
|---|---|---|---|
| D-1 | 목표 숫자 SSOT | **측정 사다리 1개**: M0 측정 신뢰 → M1 미사용 holdout 비용 후 엣지·계좌 로그성장 하한 > 0 → M2 비중첩 달력월 로그수익 하한 ≥ log 1.5 → **M3 일 기하평균 하한 ≥ 10%(+3·5% 이정표)** → M4 하한 ≥ 20% ∧ P(일수익 ≥ 20%) 하한 ≥ 95% = 연장선. 단계당 α = 0.0125, 분모 = 전체 KST 달력일(무거래일·파산 포함). 근거 `01_flow_V3/DESIGN_V2_REBUILD.md`:346,357(대표님 09-08 판정). "일 +10%"(07-26)·"일 +20%/월 +50%"(09-07)·"일일 +50%"(09-05)는 **역사 표기**로만 남긴다. 개발 완료(설계·구현·증거 3배지)와 수익 목표 도달은 섞지 않는다(§13). | §1·§10 |
| D-2 | 고정 R 본전(BE)·자동 불타기 | 핵심 정책 = **구조 보호선**(`S_new = max(S_old, 확정 풀백 저점 − 노이즈 버퍼)`, §6). 현행 `position/breakeven_stop`(1.0R BE)과 R 도달 기반 불타기는 **비교 기준선 정책 버전**으로 분리해 A/B 한다. v3에서 보호선의 자(尺)는 **시나리오 TF(1H/4H) 확정 스윙**이다(D-14). | §5·§6 |
| D-3 | 스캘핑 8종 주력 제외 | 계획으로 채택. 실측 로스터 ACTIVE 8(B·BM2·RF3·L1·S·A·A5·A6) 중 스캘프 2종(BM2·RF3)의 상태 변경은 **별도 승인 + 재기동**으로만. v3에서는 D-19 처분표로 흡수하되 현행 봇(Arm A)의 로스터는 cutover 전까지 바꾸지 않는다. | §5·§15 |
| D-4 | 전략↔도면 1:1 → 소유권 계약 | v3 재정의: **시나리오 카드 1 = 레벨 1 · 방향 1 · 결과 분기 1 · 관리 정책 1**에 귀속. 레시피(=전략)는 카드에 붙는 트리거 부품이며 여러 카드가 같은 레시피를 쓸 수 있다. 범용 빌더가 이름만 바꿔 같은 좌표를 찍는 것은 계속 금지. | §2·§5 |
| D-5 | 정본 파일 | 루트 `STRATEGY.md`(이 파일). `PHASE.md`·`01_flow_V3/*`는 현행 Python V3의 역사·층별 설계로 보존, 목표 권위는 이 파일. **권위 순서 충돌 해소(v3)**: `AGENTS.md` §6의 "PHASE → 01_flow_V3/PLAN"은 현행 봇 운용 문서의 순서이고, **목표·계획 권위는 STRATEGY.md → PLAN.md**다. | 전체 |
| D-6 | 원본 보존 | `docs/research/2026-09-16-target-v1/` + v3 근거 `docs/research/2026-09-23-scenario-first-v3/`. | §17 |
| D-7 | 검수 채널 | 전략·시나리오·관리 diff = `AGENTS.md` §11 표(astra 토론). 이번 v3 문서는 lead 직접 작성 → 대표님 검수. | — |
| D-8 | **리스크 = 진입 정밀도 (A 제거 · B 유지)** | **A군** = 일손실 정지·heat·cluster 자동 차단·`risk.max_total_margin_fraction`: **정책 플래그**(`daily_loss_kill.enabled=false` · `heat_limit.enabled=false` · `cluster_limit.enabled=false`, 기본 false, 측정·표시만). **B군** = 정합 장치(수동 kill · 논지 무효화 · 데이터 적격 · 유동성 적격 · 중복 가드): **설정 키가 없는 코드 불변식**이다. `manual_kill`·`thesis_invalidation`·`data_eligibility`·`liquidity_eligibility`·`duplicate_guard` 접두 키가 설정에 있으면 부팅 실패다(T105). "고정 계좌 상한 없음" ≠ "수량 무제한" — 가용 자본·증거금·청산 거리·유동성 용량·보호 정합·총비용이 실행 가능 수량을 제한한다. v3에서 진입 정밀도의 실체 = **레벨 상태기계 + 여지 게이트 + 정렬 태그 + 단계 진입**(§3~§5). | §8·§12 |
| D-9 | 범위 = 크립토만 | 국장·미장 주식 매매는 범위 밖. 미 거시·지수·달러·금리는 컨텍스트(§18·§21)로만. | §18·§21 |
| D-10 | LLM 배치 | 상주 금지. 텍스트 사건 → enum 분류(§19)만. 숫자 지표는 §18 결정식. 실패·지연 = 결정적 폴백. | §19 |
| D-12 | 정답지 확정 = 튜닝 시작점 | 확정 뒤 변경은 §0-3 개정 이력으로만. 전략 튜닝은 확정 뒤 `PLAN.md` 순서로. | — |
| **D-13** | **판단 순서 = 생성형 시나리오 우선** | `지도(MO1/W1/D1) → 흐름(4H) → 레벨 시나리오(4H·1H) → 발화(15m/5m/1m) → 집행(호가) → 관리(다음 레벨 4시나리오)`. 전략 detector가 시장을 재해석하지 않는다. **관문형**(전략 발화 뒤 시나리오가 거르는 방식, `crypto-scenario-v1` `scenario_intelligence.gate_opinion`)은 폐기한다 — 관문은 전략이 쏘지 않은 자리에서 시나리오가 트리거를 켜 줄 수 없기 때문이다. 근거 = `docs/research/2026-09-23-scenario-first-v3/01_conflict_matrix_and_answers.md`. | §2~§6 |
| **D-14** | **시간봉 위계** | 지도 MO1·W1·D1(해당 봉 마감 때만 갱신) · 흐름 4H · **시나리오 TF ∈ {4H, 1H}** · 발화 15m/5m/1m · 집행 = 호가. **관리 TF = 시나리오 TF**(현행 3분봉 관리 폐기). 4H 카드 = 스윙(수일), 1H 카드 = 단기 스윙·데이. 순수 스캘핑은 주력 아님(D-3). | §3·§6·§12 |
| **D-15** | **시나리오 4종 = 레벨 상태기계의 결과 분기** | 지지 반등(SC-SB) · 지지 이탈(SC-SX) · 저항 돌파(SC-RB) · 돌파 실패(SC-RF). 가격이 레벨에 접근하면 반등·이탈 두 카드가 **동시에 대기**하고 어느 쪽이 발화하는지는 시장이 정한다. 확률을 추정하지 않고 `evidence_score` + 주/부 태그만 둔다. 구현 틀 = 거부형·돌파수용형 2개 × 방향 반전. | §3 OBS-05·§5 |
| **D-16** | **정렬 태그가 단일 손잡이** | 카드는 지도·흐름 대비 `WITH_MAP / AGAINST_MAP / NEUTRAL`을 갖는다. 태그가 크기 배수·목표·러너 비중·불타기 허용을 정한다. 역방향 시나리오는 **허용**하되 목표 = 첫 반대 레벨·러너 0·크기 배수 축소. 상위 추세로 신규를 일괄 차단하지 않는다(STATE-04 유지). | §4·§5·§6·§8 |
| **D-17** | **여지(room) 게이트** | 단위를 섞지 않는다. 카드 생성 시 1단위 계약 기준 `risk_value = u(P) = 거리(P, E) + slip + f_m·P + f_t·E`(E = 비상선, 진입 maker·비상 청산 taker 수수료 포함), `target_value = 거리(P, T1_near)`(T1_near = 상대 위치 기준 가장 가까운 blocking 구역의 근접 경계), `roundtrip_cost_value = f_m·P + f_t·T1_near + slip + 보유 시간 모형 펀딩`을 같은 결제통화 가치로 환산하고 `net_room_r = (target_value - roundtrip_cost_value) / risk_value`를 계산한다. `net_room_r < room_min_r[정렬]` 또는 `target_value < cost_multiple × roundtrip_cost_value`면 **카드를 만들지 않는다**(초기값 `room_min_r` = WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2(D-24), `cost_multiple=3`, 둘 다 `# unverified initial`). 모든 진입·추가 주문가는 이 식을 가격에 대해 푼 p* 이내다(EXEC-00). 현금 위험 `R0_cash`와 가격/단위 위험거리를 같은 "R"로 더하지 않는다. 이것이 "추세 끝물 마지막 진입" 차단 장치다. v2 A1은 사후 RR 필터이고, 이 게이트는 시나리오 생성 조건이라 층이 다르다. | §5 SC-CORE·§12 |
| **D-18** | **캠페인 = 총위험 불변 단계 구축(BUILD) + 승자 확대(PYRAMID) + 다음 레벨 관리** | **BUILD** = 카드 생성 때 사전 등록된 SCOUT/CONFIRMATION/CONVICTION 단계(초기 비율 40/35/25, `# unverified initial`)를 완성하는 과정이다. mark PnL이 음수여도 "싸져서"가 아니라 **새 evidence stage가 상승했고, 원 thesis가 intact이며, 사전 등록 B/C 구역 안이고, 계획보다 불리한 가격으로 추격하지 않으며, 총 R0 예산 안**일 때만 다음 단계를 허용한다. **PYRAMID** = 최초 구축 뒤 구조가 실제로 진행된 승자를 키우는 추가이며 ①T1 돌파→ACCEPT→RETEST_HOLD ②보유 중 눌림→PULLBACK_RESUME 두 사건만 후보가 된다. PYRAMID는 손실 중/손실 회복 목적이면 0, 최대 2회, 추가 전 미체결 예약 회수. 크기는 수량이 아니라 **위험 단위**로 제한한다: 레이어 위험 ≤ 0.5 × R_filled × 0.5^(n−1), 캠페인 합산 E_rt 손실 ≤ R0_plan(RISK-00). **R0_plan**(계획 위험, 첫 CapitalRequest 때 고정·불변)과 **R_filled**(체결분 위험 합)를 분리하고, 미체결 BUILD 예산은 이월하지 않는다. 익절 = 목표 레벨 거부 발화 시 TACTICAL 몫 실현, 러너는 정렬 태그별. PROMOTE = 역추세·레인지 카드가 목표 레벨을 돌파·수용해 새 목적을 얻는 revision. | §6 |
| **D-19** | **무기 19 처분(v3)** | 트리거 레시피로 흡수 9(A·A5·A6·B·BM2·C1·C2·L1·S) · 증거 제공자 3(RF3·RF4·RF6) · 은퇴/연구 7(BM1·BM3·L2·L3·L4·R_gex·RF1). **현행 봇 로스터는 cutover 전까지 불변**(D-3). | §15 |
| **D-20** | **구현 언어·순서** | 새 커널은 **Rust 단일 엔진**(리플레이·백테스트·라이브 섀도우가 같은 상태전이). Python은 ETL·통계·보정·연구다. 커널과의 주 경계는 프로세스·파일이고, PyO3는 순수 함수 호출에만 쓴다. **기존 19무기의 Rust 1:1 parity 포팅은 중단**(전략 우선 의미론을 보존하는 일이라 방향과 반대). 현행 Python V3는 **Arm A 기준선 자산**으로 동결 보존하며 라이브는 영구 정지한다(D-36, 2026-09-23 14:24:01 KST 정지). 순서 = 지도·시나리오·캠페인·섀도우·리플레이 커널 → 5심볼×5년 검증 사다리(M0/M1 게이트) → 그 뒤에 **24/7 공개데이터 paper-shadow runtime 배선**·데스크(P6 진입 = D-33: M0 PASS ∧ M1 ≠ FAIL). M1 통과가 실제 주문·private/signature capability를 여는 일은 없다. 근거: Python production 재생 30틱 424초(`docs/research/2026-09-23-scenario-first-v3/gpt/SCENARIO_FIRST_MASTER_SPEC.md` §27)로는 검증 사다리 자체가 불가능하다. | `ARCHITECTURE.md`·`PLAN.md` |
| **D-21** | **비용 예산** | 계좌 실측(2026-09-23 원장): 시드 10,000 → 9,218.59, 누적 수수료 798.10 > 실현손익 +18.11. 따라서 ①카드 생성에 비용 하한(D-17) ②진입은 구역 안 post-only 지정가 우선 ③캠페인당 비용 예산 ④회전율·수수료/총이익 비율을 1급 지표로 둔다. | §5·§9·§10 |
| **D-22** | **v3 전환 = 기존 논리 폐기 아닌 의미론 이관** | Python V3를 백지에서 다시 만드는 rewrite로 취급하지 않는다. 기존 자산은 **KEEP-AS-IS / PORT-SEMANTICS / ADAPT / DEMOTE-TO-EVIDENCE / RETIRE-RESEARCH** 5등급으로 전수 분류한다. no-retreat·회계·exactly-once·부분체결·복구 같은 불변식은 보존/포팅하고, 3m 관리처럼 자가 잘못된 로직은 sTF로 ADAPT하며, RF3/4/6처럼 매매권한이 과한 것은 evidence로 강등한다. 옛 19무기 전체 정책 parity는 하지 않지만 **재사용하는 순수 event predicate·상태기계·위험/회계 primitive는 Python golden vector → Rust contract parity**를 요구한다. I30 전 관리층 이관 감사에서 실제 runtime 코드 기준 누락 0을 확인한다. | §6·§14·§16 · PLAN I30-a |
| **D-23** | **논지 확인 봉 수** | 거부형(SB·RF) = sTF 2봉 반대 수용(ACCEPT_against). 돌파형(RB·SX) = ACCEPT 전은 FAILED·HELD, ACCEPT 후는 뒤집힌 구역 2봉. 1봉 반대 돌파는 RISK 상태로만 둔다. 손실은 E 분모로 계획 1R 안에 묶인다. 대안 = 절제 ⑧(1봉)·⑨(돌파형 mid 1종가) | §5·§6·§10 |
| **D-24** | **정직한 R과 여지 문턱** | R 분모 = u(P) = 거리(P, E) + slip + 수수료. E = 논지선 바깥 0.5·ATR_sTF, 첫 체결 때 동결. `room_min_r` = WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2(`# unverified initial`). 근거: 0.6이면 T1 선도달 확률 55.6~62.5%가 필요한데 PB01 실측 승률은 30.98%. 후보 격자 {0.6, 0.8, 1.0, 1.2, 1.6}은 R07-a 목록 안에서만 | §5·§8·§12 |
| **D-25** | **T1 REJECT 때 러너** | 규칙 C: 평단 위 확정 HL − ε ≥ 평단 + 비용일 때만 러너 유지, 아니면 러너 EXIT. 대안 A·B(사건형 BE)·하위 TF 트레일 = 절제 ⑦ | §6 |
| **D-26** | **T1 익절 주문** | TACTICAL 몫 = T1 안쪽 resting post-only(T1_near + 0.10·A_pin). T1_NEAR_REJECT 켬. AGAINST는 전량 resting이고 PROMOTE 대상이 아니다. 대안 = 절제 ⑫·⑬·⑮ | §6·§9 |
| **D-27** | **계좌 모드** | 섀도우 one-way 고정, 심볼당 한 방향. 같은 심볼 반대 카드 TRIGGERED = DENY `OPPOSITE_CAMPAIGN_OPEN`. hedge와 T22(헤지 한쪽 익절)는 LAB-R01·R08 연구 전용 | §7·§8·§9·§13 |
| **D-28** | **kill** | KILL_ENTRIES / KILL_FLATTEN 2종. 텔레그램 /kill 기본 = KILL_FLATTEN(현행 `storage/kill.py:148` `DEFAULT_EXIT_FLATTEN_PREFIXES` 의미 보존). 입력 경로 = 기존 `kill-manual`·`kill-clear`를 v3 command inbox까지 확장한 1개(`operator_command`). `ctl kill`은 만들지 않는다 | §8 RISK-00·§22 A8 |
| **D-29** | **구역 기하** | sTF 투영: 폭·ε·E를 ATR_sTF로 잰다. 상위 TF 의미는 등급·blocking·강도로만 전달한다. 대안 = 절제 ⑯(지도 원폭 + ε uncertainty) | §3·§5 |
| **D-30** | **이벤트 창** | 예정 거시 발표만. CPI·NFP·PCE −5/+15분, FOMC −15/+30분. 창 안 위험 증가 0(감축·보호는 정상). 펀딩 정산은 창이 아니라 비용 | §4·§18·§21-1·§22 A20 |
| **D-31** | **taker 진입** | 기본 0. EXEC-02 maker 체결확률이 "측정됨"인 셀의 실험 arm만 후보 | §9 |
| **D-32** | **지도 밀도 게이트** | 30% 체크포인트에서 카드 생성률을 실측한다. 사전 등록 하한(`density.min_cards` = 심볼당 월 1장) 미달이면 밀도 파라미터 조정을 대표님 결정으로 올린다(자동 조정 금지). 근거 FX-0918-A: 2026-09-18~19 BTC 1H·4H 카드 0건 | §10·§12 |
| **D-33** | **P6(24/7 섀도우) 진입** | M0 PASS ∧ M1 ≠ FAIL. M1 PASS를 요구하지 않는다(forward 창 길이 때문에 순환) | §10·PLAN |
| **D-34** | **2025-04-01~09-30 구간** | LAB Phase-2 FINAL이 소비한다(`phase2_prereg_v1.md:25-26`). v3에서는 BURNED(B08) | §10 |
| **D-35** | **historical FINAL** | (a) Kraken 2018-01-01~2019-12-31 BTC/ETH/XRP(현물 USD, H1 tier) + I21-a가 확정한 미노출 Binance perp 셀(BNB, 2021-06-02 이전 ETH/SOL/XRP)을 같은 1회 개봉으로 잠근다. 셀 조건 = EVID-00. 선행 = LAB prereg v2로 ERA-A를 2013-10-06~2017-12-31로 축소 | §10 |
| **D-36** | **Arm A** | 라이브 영구 정지. I36 = 기준선 창 입력으로 v3를 재생한 결과 대 봉인한 Arm A 원장의 divergence census(비게이트). Arm A 라이브·Arm A 재생은 하지 않는다 | §10·PLAN I20·I36 |
| **D-37** | **PB04** | RANGE 출처 SB·RF = 주 카드 유지. "대형 코인 = 모멘텀"(§23-1)은 외부 문헌 가설이고 이 시스템 실측이 아니다. 비교 = 절제 ⑱(부 카드) | §5·§14-4·§23 |
| **D-38** | **R7 상위 TF 반대 구조** | EXIT가 아니라 THESIS_DEGRADE 강등: 상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1)면 증가 취소, `runner_fraction := 0`(다음 T 사건부터 TACTICAL 100%), PROMOTE·PYRAMID 금지, HOLD(`HTF_REVERSAL_DEGRADE`). 청산은 짝 발화 때만. EXIT안 = 절제 ⑰ | §6·§10 |

### §0-3. 개정 이력

| 일자 | 절 | 왜 | 근거 | 대안 | 영향 계약 | 검증 | 발효 | 기존 캠페인 |
|---|---|---|---|---|---|---|---|---|
| 2026-09-16 | 전체 신설(v1) | 목표 3갈래·큐 3중화로 계획이 목표를 흔듦 | `docs/research/2026-09-16-target-v1/` | 기존 `PLAN.md` §0 M 사다리만 유지 | 없음(문서) | `validate_bundle.py` PASS | 커밋 시 | 없음 |
| 2026-09-16 | §0-5·§18~§23(v2) | 대표님 2차 지시(리스크=진입 정밀도·LLM 배치·크립토만) | GPT 외부 검수 4묶음 | — | D-8 플래그 계약 | lead 검수 | 검수 대기 승계 | 없음 |
| **2026-09-23** | **§0~§6·§14·§15 전면 재작성, §7~§13·§16~§23에 v3 조항 삽입(v3)** | 대표님 지시 "전략 우선 → 시나리오 우선(생성형)으로 갈아엎어라. 월·주·일봉 지도 → 4H → 1H 시나리오 4종 → 15m/5m/1m 발화 → 호가 지정가, 진입 후 불타기·익절 시나리오". 진단: ①현행 가설은 전략 의견에서 사후 생성(`app/loops/scan_loop.py:1903-1915`) ②레벨 장부 M1~H4뿐, D1/W1/MO1 없음(`structure/book.py:50-62`) ③손절·트레일·불타기의 자가 15m/3m(`setup/geometry_primitives/structural_stop.py:375-380`, `position/payoff.py:624-626`) ④수수료 798 > 실현 +18 ⑤LAB 측정 A 롱 PF 0.548·PB01 PF 0.639(둘 다 비용 후 음수) ⑥BTC 09-18 +14.09R은 관리 워커 34h 정지로 생긴 러너(저항 돌파→리테스트 진입이었다면 ≈27.7R, 불타기 포함 ≈35R 가정 계산) | `docs/research/2026-09-23-scenario-first-v3/` 5파일 · `pipeline/results/session_20260923_scenario_first_v3_design.md` | ①관문형 A/B(GPT안) — 기각: 전략이 쏘지 않은 자리를 켜지 못함 ②Python으로 먼저 프로토타입 — 기각: 재생 속도(30틱 424초)로 검증 불가 ③19무기 Rust parity 후 시나리오 — 기각: 전략 우선 의미론 보존에 노력 소모 | D-4 소유권 재정의 · D-13~D-22 신설/보강 · A1은 대체 아님(D-17) · §12 시간대 역할 행 교체 | 문서: `python scripts/viz/build_cryptoplan.py` 5장 재생성·파싱 실패 0 · 코드 변경 0 · 테스트 실행 0(문서 작업) | **대표님 검수 통과 시**(그 전 코드·로스터 불변) | 현행 봇 열린 캠페인은 현행(Arm A) 정책 유지. v3 커널 캠페인은 P5 검증 뒤 시작 |
| **2026-09-23** | **v3.1: §0·§3~§6·§8~§10·§12·§13(TEST-03)·§14·§15·§18~§23 개정, §20 stub** | 대표님 지시 "결과 나오면 그거 토대로 새 설계 확정안으로 문서들 전부 업데이트하고 UI 화면구성 기능명세서까지 만들어서 최종 보고해". 7렌즈 검수 finding 147건(S0 0 · S1 34 · S2 91 · S3 22)과 비평 gap 21건 해소. FX-0918-A 실측에서 v3 초기값은 09-18~19 BTC 1H·4H 카드 0건 | v3.1 설계 원문 + 부록 S-01~S-19 = `docs/research/2026-09-23-scenario-first-v3/`(06~12) | 결정마다 대안을 절제 arm ⑦~⑲에 등록(D-23~D-32·D-37·D-38). §20 전부 삭제(S-15 원안) — 기각: 대표님 원칙 대조(§20-5)를 잃음 | D-8 A군/B군 재정의 · D-17 분모 u(P) · D-18 R0_plan/R_filled · D-20 P6 진입 = D-33 · D-23~D-38 신설 · MGMT-00~07 헤딩 ID 유지(본문 교체) · T43~T137 신설 | 문서: 생성기 dry-run 파싱 실패 0·앵커 수 불변(설계 반영안 §5) · 코드 변경 0 · 테스트 실행 0(문서 작업) | 설계 동결 커밋 = 진행률 0%(`PLAN.md` §1) | 현행 봇 정지(2026-09-23 14:24:01 KST, 포지션 0, kill 래치 ON). v3 커널 캠페인 없음 |

### §0-4. 목차

§1 목표와 설계 헌장 · §2 큰 그림과 책임 경계(L0~L5 · 7영역 · 용어) · §3 시장관측·구조 = **지도·레벨·레벨 상태기계**(OBS-01~07) · §4 시장상태 = **추세 5상태·전환 3사건·정렬 태그**(STATE-01~05) · §5 **시나리오 북 4종 + 트리거 레시피(PB-CORE · 공통 트리거 문법 · PB01~05)** · §6 **캠페인 관리 = 결정 목록 R0~R19 · T 매트릭스 · 보호 2선 · PYRAMID · HOLD_CHECKPOINT**(MGMT-00~07) · §7 양방향 연구(v2 유지) · §8 포트폴리오·리스크·사이징(RISK-00 v3.1 + v2) · §9 집행·회계·복구(EXEC-00 v3.1 + v2) · §10 검증 인프라(EVID-00 v3.1 + v2) · §11 관제·LLM·코드(v2 + 코드 경계 → ARCHITECTURE) · §12 파라미터(PARAM-00 v3.1 + v2) · §13 반례 T01~T28(v2) + **T29~T42(v3)** + **T43~T137(v3.1, TEST-03)** · §14 **시나리오 × 레시피 × 현행 코드** · §15 **무기 19 처분(v3)** · §16 코드 지도(현행 Python V3, 2026-09-16 실측) · §17 출처 · §18 이벤트·지표 결정 규칙 · §19 LLM 배치 계약 · §20 포지션 관리 매트릭스(stub: 정본 = §6 MGMT-01·02, §20-5 대표님 원칙 대조만 유지) · §21 크립토 밖 컨텍스트 · §22 계약 규약 · §23 근거 대장

### §0-5. v2 개정 승계와 v3 검수 범위

v2의 D-8~D-12(§0-2)는 대표님 2026-09-16 2·3차 지시로 결정됐고 검수는 이번 v3 검수에 합친다. 대표님 원문(09-16): "안전? 개나줘버려 우리는 미친 정교함으로 손실리스크는 자체적으로 안본다는 마인드 어차피 스캔전략과 진입전략 정교하게 세우는게 그게 리스크 관리야 … 무지성으로 큰수익 노리게 리스크 신경쓰지말라는게 아니라 이런 정교함으로 이 리스크 규칙이 없어도 리스크 대비를 하라는거야 … 손절라인 정하는거를 매우 정교하게, 먼지같은 휩쏘에 털리지 않게, 하락추세면 분할로 모아간다거나 일정 범위 이상 떨어지면 손절 … 상승중이면 돌파매수하고 지지선에서 2차매수, 무효화조건뜨면 2차매수는 보류하거나 관망하거나 손절 … 모든 상황에 대해서 설계". v3의 레벨 상태기계·여지 게이트·시나리오 TF 무효화·단계 진입·다음 레벨 관리는 이 원문을 구조로 옮긴 것이다. **잠금 = 설계·계약의 잠금**이며 임계값·수익성 확정이 아니다(§13).

---

## §1. 목표와 설계 헌장

### 목표 문장
**시장을 먼저 읽어 지도를 그리고, 그 지도의 레벨마다 경쟁하는 시나리오를 세운 뒤, 시나리오가 요구하는 증거가 작은 시간봉에서 나타날 때만 지정가로 단계 진입하고, 진입 뒤에는 다음 레벨의 같은 시나리오 문법으로 불타기·익절·보호·승격·청산을 한 캠페인으로 관리하며, 같은 관측과 같은 정책이면 같은 결정을 내리는 사건 기반 트레이딩·연구 시스템을 만든다.** 목표 함수는 수수료·체결비용·펀딩·미실현손익을 모두 포함한 계좌의 지속 가능한 성장이다. 고수익은 연구 목적이지 설계 완성만으로 보장되는 산출물이 아니다.

#### 왜 갈아엎는가 (실측 2026-09-23)
| 증상(대표님 원문) | 원인(코드·원장 실측) | v3 처방 |
|---|---|---|
| "전략이 몇천 개 계속 발화" | 45초마다 무기 19 × 2방향 × 5심볼 평가(`app/types.py:25`), 100틱 판정 칸 9,005·발화 2,312(`docs/research/2026-09-23-scenario-first-v3/gpt/SCENARIO_FIRST_MASTER_SPEC.md` §22) | 카드가 ARMED(가격이 구역 근처)일 때만 레시피 평가(§5) |
| "추세 끝물에서 추세진입해서 잠깐 꺾일 때 손절" | 레벨 장부에 D1/W1/MO1 없음(`structure/book.py:50-62`) → 주봉 저항 아래 눌림 롱을 막을 정보 자체가 없음. 손절 자 = 15m ATR 3배(`structural_stop.py:116-126,375-380`) | 지도(L0) + 여지 게이트(D-17) + 시나리오 TF 무효화(§5·§6) |
| "추세를 길게 못 먹고 익절·손절이 어중간" | 트레일 앵커 = 3분봉 스윙(`position/payoff.py:624-626`), 목표 = TF 무필터 최근접 레벨(`RF3 blueprint.py:246-247`), 레짐 전환 = 청산(`trend_regime_started`) | 목표 = 지도의 다음 레벨, 러너는 레벨에서 레벨로(§6 MGMT-02), 승격 revision(MGMT-06) |
| 계좌가 안 늘어남 | 수수료 798.10 > 실현손익 +18.11(원장 2026-09-23), LAB A 롱 PF 0.548 · PB01 PF 0.639 | 비용 하한·지정가 우선·회전율 지표(D-21), 발화 자체를 줄이는 구조(§5) |
| 09-18 BTC 롱 +14.09R "버그 덕분" | 관리 워커 재시작 한도 소진 → 34h38m 관리 0회(`app/worker_group.py:83-100`) → 스캘프 설계가 러너로 방치 → 재기동 첫 판단 `trend_regime_started`로 청산 | 관리가 살아 있어도 같은 결과를 내도록: 레인지 카드가 목표 저항 돌파·수용을 보면 **승격**, 러너 정책은 정렬 태그별(§6) · 워커 정지 = 보호전용 모드(T39) |

#### '완벽'의 검증 가능한 뜻
예측 적중률 100%나 손실 없는 거래가 아니라 **입력·판단·행동·오류·복구에 정의되지 않은 경로가 없는 상태**를 지향한다. 관망·확증 대기·신규 중단·위험 축소도 정상 출력이다. 레벨과 레벨 사이 중간 구간에서 카드가 없어 거래하지 않는 것은 결함이 아니라 설계다. 자료가 허용하지 않는 미래나 숨겨진 주문의 존재를 안다고 주장하지 않는다.

#### 유지·변경·분리
**유지:** 공개 시장데이터 기반 paper-shadow, 실거래 주문·서명 capability 없음, 상태 변경 단일 경로, 미래정보 차단, 비용 후 성과, 원본 증거·실험 계보, D-8 정합 장치, §18 이벤트 결정식, §19 LLM 계약, §20 관리 우선순위 축.

**변경:** 판단의 주체를 전략에서 **레벨 시나리오**로 옮긴다. 시간봉에 역할을 부여한다(지도·흐름·시나리오·발화·집행). 손절·목표·트레일·불타기의 자를 트리거 TF·3분봉에서 **시나리오 TF**로 옮긴다. 목표를 "진입가 × 배수"나 "최근접 아무 레벨"이 아니라 **지도의 다음 blocking 레벨**로 고정한다. 레짐 전환을 자동 청산 사유에서 **승격/재계획 후보**로 바꾼다. 커널 언어를 Rust로 옮기되 옛 전략 전체를 복제하지 않는다.

**이관 철학(D-22):** 이것은 백지 rewrite가 아니라 의미론 migration이다. 기존 코드·테스트·원장의 각 자산을 `KEEP-AS-IS / PORT-SEMANTICS / ADAPT / DEMOTE-TO-EVIDENCE / RETIRE-RESEARCH`로 분류한다. 좋은 불변식·회계·효과 경계는 보존하고, 잘못된 시간축·소유권만 교정한다. 기존 Python V3는 단순 폐기물이 아니라 **golden primitive·실패사례·복기·기준선 원장**의 원천이다. 다만 기존 전략 전체의 최종 매매행동을 Rust에서 그대로 재현하는 policy parity는 하지 않는다.

**분리:** 주력 운용(v3 커널), 현행 Arm A(Python V3, **코드·원장 동결 보존 / 현재 정지**), 오프라인 연구는 같은 성적표를 쓰지 않는다. 양방향 무손절 원안은 §7 연구 실험으로만 다룬다.

#### 네 종류의 규칙
| 표식 | 의미 | 예시 | 변경 권한 |
|---|---|---|---|
| 계약 | 논리·회계·정보시점·효과 경계 | 중복 체결 금지, 계좌 대사, 늦은 자료 금지, 레벨 상태 전이 순서 | 버전 변경+계약 검증 |
| 정책 | 사람이 선택하는 운용 목적·한계 | 1R 비율, 단계 비율 40/35/25, 정렬 배수, 러너 비중 | 명시적 승인+발효 시점 |
| 가설 | 데이터로 반박 가능한 시장 주장 | 질서 접근 → 반등 74%, 돌파 후 리테스트 유지 → 지속 | 사전 등록된 비교 실험 |
| 예시 | 설명·단위 시험용 값 | 진입 100, 눌림 저점 106, 1단위 추가 | 운영값으로 복사 금지 |

#### 설계 원칙
- **시장 사실 → 해석 → 시나리오 → 실행 도구** 순서를 어느 층도 거꾸로 타지 않는다. 전략은 시나리오를 **뒷받침하는 상황의 이름**이지 판단의 주체가 아니다.
- **큰 것 위에 작은 것.** 상위 TF 산출은 그 봉이 마감할 때만 바뀐다. 1분봉·호가는 집행 정밀도에만 쓰고 시나리오를 바꾸지 않는다(스톡봇 실사고 W2-1: 분봉 노이즈로 +87초 스톱 이동).
- **레벨은 사건의 주소다.** 진입·추가·익절·청산·전환이 전부 레벨의 상태 전이로 표현되므로 같은 문법 하나로 진입과 관리를 다룬다.
- **확률 없이 판단한다.** 두 결과(반등/이탈)를 동시에 대기시키고 시장이 고르게 한다. `evidence_score`는 저장하고, 보정(calibration)을 통과한 뒤에만 확률이라 부른다.
- **비용이 1급 입력이다.** 여지·목표·집행 경로·회전율은 왕복비용 단위로 잰다.
- **같은 커널, 같은 결정.** 리플레이·백테스트·라이브 섀도우가 한 상태전이를 쓴다. 두 번째 엔진을 두지 않는다.
- 숫자를 없애는 것이 목표가 아니다. **시장 상태와 무관한 숫자 행동을 없애고, 관측 가능한 사건을 수학적으로 정의하는 것**이 목표다.

---

## §2. 큰 그림과 책임 경계

### 새 큰 그림
**관측·지도 → 추세·정렬 → 시나리오·발화 → 캠페인·관리 → 자본·리스크 → 집행·회계·복구 → 검증·관제**

```
L0 지도   MO1 · W1 · D1   주요 지지·저항 구역 + 큰 추세 상태 + "지금 지도의 어디쯤"      갱신 = 해당 봉 마감
L1 흐름   4H               추세 5상태 + 4H 구역 + 다음에 테스트될 레벨                    갱신 = 4H 마감·레벨 사건
L2 시나리오 4H · 1H         활성 레벨 1~2개 × 결과 분기 2 = 카드 ≤ 4장/TF, 주/부 태그       갱신 = 시나리오 TF 마감·레벨 사건
L3 발화   15m · 5m · 1m    ARMED 카드에 붙은 레시피(=전략)의 트리거 사건만 평가          매 봉 마감(15m/5m) + 1m
L4 집행   호가창           구역 안 post-only 지정가, 추격 상한, 시간 상자, 큐 모델         실시간
L5 관리   시나리오 TF      캠페인의 다음 사건 = 목표 레벨의 4시나리오(불타기·익절·보호·승격·청산)  L2와 같은 주기
```

| 영역 | 입력 | 책임과 알고리즘 | 출력 | 하지 않는 일 |
|---|---|---|---|---|
| 관측·지도 | 원천 메시지·캔들·호가·파생·규격 | 시점·품질·개정, TF별 봉 SSOT, 레벨 생산·구역·강도·병합, **레벨 상태기계**, 역할 전환 | MarketFacts, MapSnapshot, LevelEvent | 매수·매도 선택, 시나리오 생성 |
| 추세·정렬 | 지도·봉·파생·이벤트 | TF별 추세 5상태, 전환 3사건, 정렬 태그, BTC 컨텍스트, 접근 성격 | TrendContext, AlignmentTag | 단일 4H 라벨로 방향 금지, 확률 발명 |
| 시나리오·발화 | 지도·추세·정렬·비용·기존 캠페인 | 활성 레벨 선정, 여지 게이트, 카드 4종 생성·revision·TTL, 레시피 트리거 문법, 증거 점수, 단계 진입 의도 | ScenarioCard, ScenarioRevision, TriggerEvent, EntryIntent | 절대 수량·레버리지 결정, 주문 |
| 캠페인·관리 | 카드·체결·재고·목표 레벨 상태 | 캠페인 수명, 다음 레벨 4시나리오 관리, 불타기 2종, 익절·러너, 구조 보호선, 승격, 무효화·청산 우선순위 | ManageIntent, CampaignState, ScenarioRevision(PROMOTE) | 새 시장 해석, 논지 재발명 |
| 자본·리스크 | 의도·재고·미체결·증거금·비용 | 1R 사이징, 정렬 배수, 총위험 불변 단계 배분, feasibility(증거금·청산거리·유동성·최소수량), 예약, 비용 예산 | CapitalGrant/Denial, RiskApproval | 체결되지 않은 수량을 재고로 기장 |
| 집행·회계·복구 | 승인·호가·체결 스트림 | 지정가 정책, 큐 모델, 3-arm 체결, 부분체결·취소 경합, 보호 상태기계, 회계 항등식, 이벤트 소싱·체크포인트 | ShadowFill, ProtectionState, LedgerEvent | 논지·사이징 재발명 |
| 검증·관제 | 원장·결정 해시·실험 등록 | 동일 커널 재생, 퍼널 분모, 절제(ablation) 사다리, holdout 원장, 보정 연구, read model·why-not 화면 | EvidenceReport, DecisionHash, ReadModel | 연구 결과 자동 실전 승격, 화면 재계산 |

##### 7영역 ↔ 현행 코드 10단 ↔ 목표 Rust crate (현행 = `00_auto_trade/src/auto_trade/` 2026-09-16 실측 · 목표 = `ARCHITECTURE.md` §1)
| 영역 | 코드 패키지 | 계약 객체 (file:line) | 모듈 | 목표 crate |
|---|---|---|---|---|
| 관측·지도 | `market_data/` | `SymbolSnapshot` `market_data/models.py:2196` | 49 | `crypto-data` |
| 관측·지도 | `structure/` | `LevelBook` `structure/models.py:159` | 9 | `crypto-map` |
| 추세·정렬 | (전용 패키지 없음 — 국면은 `market_data/conditions.py`, 방향은 `market_data/market_view.py:364-418`, 가설 가중은 `setup/weights.py`) | — | — | `crypto-map` |
| 시나리오·발화 | `strategies/<family>/<weapon>/` → `setup/` → `entry/` | `StrategyOpinion` `strategies/models.py:207` · `ScenarioCandidate` `setup/models.py:828` · `EntryIntent` `entry/models.py:182` | 114 · 19 · 9 | `crypto-scenario` |
| 자본·리스크 | `risk/` | `RiskApproval` `risk/models.py:819` · `RiskDecision` `:929` | 13 | `crypto-campaign` |
| 집행·회계·복구 | `execution/` · `storage/` | `ExecutionEvent` `execution/lifecycle.py:106` | 8 · 37 | `crypto-shadow` · `crypto-store` |
| 캠페인·관리 | `position/` | `ManageDecision` `position/models.py:263` · `TradeCampaignParent` `:385` | 29 | `crypto-campaign` |
| 검증·관제 | `research/learn/` · `research/replay/` | `PositionAttribution` `research/learn/attribution.py:755` | 21 · 14 | `crypto-runtime`(replay) · `crypto-py` |
| 검증·관제 | `app/` · `scripts/ops/` | — | 31(조립·레인) · —(데스크) | `crypto-runtime` · `crypto-surface` |

현행 코드는 **Arm A 기준선 자산으로 동결 보존**하며 2026-09-23 현재 봇은 정지 상태다. P6 dual-run이 필요할 때만 대표님 승인 후 비교 가동하며, v3 인수 전까지 원장·primitive·실패사례의 기준선 권한을 유지한다. 새 계약 객체의 정의는 `crypto-domain`이 소유한다(`ARCHITECTURE.md` §2).

### 용어를 고정한다
**지도(Map):** 한 심볼의 MO1·W1·D1·4H·1H 구역(zone) 집합과 각 구역의 상태·강도·역할 이력, 그리고 TF별 추세 상태. 소유 TF 봉이 마감할 때와 레벨 사건이 날 때만 바뀐다.

**구역(Zone) / 레벨(Level):** 가격 한 점이 아니라 `[lo, hi]` 띠 + 계보(생산자·TF·형성 시각·확인 시각·터치·반응·역할 이력). "레벨"은 구역의 통칭이다.

**레벨 상태(Level State):** 구역 하나가 가격과 맺는 관계의 상태기계 `IDLE → APPROACHING → TESTING → HELD | BROKEN_PROV → ACCEPTED | FAILED` (§3 OBS-05). 시나리오 4종은 이 전이의 결과 분기다.

**시나리오 카드(ScenarioCard):** 특정 심볼·시나리오 TF·구역·방향·결과 분기에 대해 "어떤 사건이 생기면 어떤 행동을 할지"를 사전에 적은 조건부 계획. 앵커 구역, 정렬 태그, 주/부, 무효화, 목표(지도의 다음 레벨), 허용 레시피, 단계, 만료, revision 체인을 갖는다.

**레시피(Recipe) = 전략(Strategy):** 시나리오를 뒷받침하는 상황의 이름과 그 트리거 사건 순서·확인 조건·트리거 TF. 판단의 주체가 아니라 카드에 꽂히는 부품이다. 옛 무기(weapon)는 레시피·증거 제공자·은퇴로 처분한다(§15).

**트리거(Trigger):** 카드의 특정 행동(SCOUT·CONFIRMATION·CONVICTION·ADD·REDUCE)을 검토할 자격을 주는 관측 사건. 주문·체결이 아니다.

**정렬 태그(AlignmentTag):** 카드의 방향이 지도·흐름의 편향과 같은지(`WITH_MAP`), 반대인지(`AGAINST_MAP`), 판정 불가인지(`NEUTRAL`). 크기·목표·러너·불타기 허용을 정하는 단일 손잡이.

**여지(Room):** 진입 기준가에서 다음 반대 레벨(목표 후보)까지 거리. 왕복비용과 R 두 단위로 잰다.

**캠페인(Campaign):** 카드 하나에서 시작해 단계 진입·불타기·익절·보호·승격·청산·복기까지 추적하는 생애 단위. 캠페인의 "다음 사건"은 항상 목표 레벨의 4시나리오다.

**레이어(Layer) / 트랜치(Tranche):** SCOUT·CONFIRMATION·CONVICTION·ADD 등 목적·진입 사건·보호 의무를 가진 재고 조각. 주문 건수나 부분체결 횟수와 같지 않다.

**승격(PROMOTE):** 보유 중 목표 레벨의 돌파·수용이 확정돼 캠페인의 논지가 상위 시나리오(예: 레인지 반등 → 추세 지속)로 넘어가는 revision. 원 R0·실현손익·보호 의무는 보존하고 목표·러너 정책만 갱신한다.

**플레이북(Playbook):** v2 용어. v3에서는 레시피 패밀리(PB01~PB05)를 뜻하며 §5에서 시나리오 아래에 배치한다.

#### 기본 상태 및 의사결정
`X_t = (사용 가능 시장 사실, 지도 판본, TF별 추세·정렬, 활성 카드, 캠페인, 실제 재고, 미체결·취소중 주문, 계좌, 정책, 증거 버전)`

`(카드 revision, 행동 의도) = π_version(X_t)`

미래 관측값은 X_t에 들어오지 않는다. 예측값은 발행·사용가능 시점이 증명된 모형 출력으로만 들어온다. 동일한 입력 지문·정책·시각·난수 씨앗이면 동일한 결과여야 한다(decision hash). 모형 추정은 '사실'과 다른 타입이다.

판정 우선순위는 **회계·권한·보호 이상 → 강제 보호/논지 무효화 → 미체결 정리 → 감축·보호 조정 → 승격 → 신규/추가**다(§20 축과 동일). 헤지의 한쪽 감축은 전체 위험 증가일 수 있으므로 단순 매도량 감소만으로 '안전한 축소'라고 단정하지 않는다.

#### 부분 관측·재계획
재계획은 모델 예측 제어(MPC)의 관점으로 설명할 수 있다. 앞으로 여러 행동을 비교하되 지금은 첫 행동만 실행하고 새 관측으로 다시 계획한다. 카드의 revision 체인이 재계획의 기록이다. 이 프로젝트의 이산 트리거·최소 주문·비선형 청산까지 포함한 전체 문제를 볼록 최적화라고 주장하지 않는다. [S1]

한 카드는 정확히 하나의 구역·방향·결과 분기·관리 정책에 귀속된다(D-4). 같은 구역의 반대 결과 카드는 **짝(pair)**으로 생성·소멸한다: 한쪽이 TRIGGERED 되면 다른 쪽은 그 캠페인의 무효화 감시자로 남는다(§5 SC-CORE).

---
## §3. 시장관측·구조의 목표 상태 — 지도·구역·레벨 상태기계

이 절의 척도·임계값은 모두 확정봉 기준이며 `available_at` = 봉 마감이다. 초기값은 §12 PARAM-00의 `map.*`·`lsm.*`·`trig.*` 키로 선언하고 전부 `# unverified initial`이다. 기호: `A_s` = 카드 sTF(1H 또는 4H)의 Wilder ATR14, `A` = 에피소드에 동결된 `A_s`, `a` = 접근 방향(`ABOVE` 위에서 접근·지지 시험 / `BELOW` 아래에서 접근·저항 시험).

### OBS-01 · 원천 계약과 시점
모든 외부 입력은 먼저 `EventEnvelope`(venue·symbol·stream·`source_event_time`·`received_at`·`available_at`·venue/ingest sequence·schema/source revision·payload hash·provenance·quality·capability)가 된다. 시간 네 축(`source_event_time` 원천 사건 / `received_at` 수신 / `available_at` 판단 사용 가능 / `decision_at` 의사결정)을 섞지 않는다. 판단은 `available_at ≤ decision_at`인 사실만 본다(PIT, 불변식 I1). 재생은 wall clock이 아니라 봉투의 시간·순서 계약을 소비한다.

출처 등급 `A_DIRECT`(관측) / `B_RECONSTRUCTED`(재구성, 예: 과거 OI 5m 아카이브·last 1m로 대신한 mark) / `C_MODELLED` / `D_ESTIMATED`(예: 청산 압력 구역)를 필드에 붙이고 섞지 않는다. 능력(capability) 레지스트리 `TRADE · OHLCV_1M · ORDERBOOK_L2 · BOOK_TICKER · MARK · FUNDING · OPEN_INTEREST · BASIS · LIQUIDATION_PRINTS · OPTIONS_* · MACRO_EVENT · CROSS_ASSET`은 심볼별 상태 `READY / MISSING / STALE / GAPPED / OUT_OF_ORDER / CONFLICTED / DEGRADED / RECOVERING`를 가진다. `MARK`는 mark 1m OHLC와 `mark_source` 태그(`MARK_WS` · `MARK_SAMPLED` · `MARK_OFFICIAL` · `LAST_1M`)를 가진다(부록 S-12). 0이나 빈 문자열로 세탁하지 않는다. 결손은 값이 아니라 **카드의 태그**가 된다(OBS-07, 불변식 I13).

| 계약 | 규칙 | 정본 |
|---|---|---|
| 커널 입력 | 매매 판단이 소비하는 입력은 커널 입력 레지스트리 R1~R15(R15 = 거시 서프라이즈, I38-f · R14 = 미 거시 일간 초판, I38-c · R12 = 컨텍스트: 펀딩·포지셔닝·OI 이력, I38-a·b · R13 = Hyperliquid 자산 컨텍스트, I38-b)에 등록된 스트림뿐이다. 등록되지 않은 스트림은 저장 핸들을 만들 수 없다(T111). `OPTIONS_*`·강제청산 프린트 원시는 R06/R09 승인 때만 연구 전용 별도 예산으로 둔다 | 부록 S-05 · ARCHITECTURE §3 |
| 저장 상한 | 모든 저장 경로는 보존 기간 · GB 상한 · 소유 writer · 디스크 워터마크 가드를 계약으로 가진다. 틱마다 쌓는 영구 증거는 두지 않는다. 워터마크가 매매에 미치는 효과는 OBS-07 표 | ARCHITECTURE §3 |
| 동시 사건 순서 | 같은 `available_at` 묶음의 전순서 키·결정 step(①~⑪)·난수 0은 이 절이 아니라 ARCHITECTURE §5가 정본이다. 매매 의미로는 "같은 묶음 안에서 청산이 신규보다 먼저"만 둔다 | 부록 S-03 |

### OBS-02 · 시간봉 위계와 역할 (D-14)
| TF | 역할 | 산출물 | 갱신 시점 | 최소 이력 `# unverified initial` | 결손 시 |
|---|---|---|---|---|---|
| MO1 | 지도 — 연 단위 흐름, 연·월 고저, 월 시가 | 월 구역, 월 추세 상태 | 월 마감(D1 봉을 UTC 달력월로 재집계) | 24봉 | `map.mo1 = MISSING` 태그. W1로 대체하지 않고 지도 등급을 한 단계 낮춘다(T41) |
| W1 | 지도 — 분기 흐름, 주 고저, 주 시가·마감가 | 주 구역, 주 추세 상태 | 주 마감(월요일 00:00 UTC) | 52봉 | 위와 같음 |
| D1 | 지도 — 월 단위 흐름, 전일 고저, 일 시가, 일 세션 POC | 일 구역, 일 추세 상태, `map_bias`의 1차 축 | 일 마감(00:00 UTC) | 365봉 | **필수**. 없으면 심볼 `NOT_READY`(신규 0, 관리는 핀 기하로 계속) |
| 4H | 흐름 + 4H 시나리오 | 4H 구역 뷰, 추세 5상태(`flow`), 4H 카드 | 4H 마감 + 레벨 사건 | 540봉(90일) | 필수 |
| 1H | 1H 시나리오 + 관리 | 1H 구역 뷰, 1H 카드, 캠페인 관리 판정 | 1H 마감 + 레벨 사건 | 720봉(30일) | 필수 |
| 15m | 셋업·확인 | 트리거 사건(CLOSE_BREAK·RECLAIM·ACCEPT·RETEST_HOLD…), 트리거 척도 `A_trig` = Wilder ATR14 | 15m 마감 | 4일 | GAPPED면 SCOUT·RB 리테스트 트리거 불가 → CONFIRMATION부터 |
| 5m | 트리거 | 사건, 1m 결손 시 TOUCH 시각·SCOUT 사건 | 5m 마감 | 2일 | 위와 같음 |
| 1m + 호가 | 타이밍·집행 | APPROACH·TOUCH·재접촉 분리·`departure_ok`, 스윕·되찾기, 지정가 페그·취소 | 1m 마감 / 실시간 | 6시간 | 선택. 1m 결손 = SCOUT는 5m 사건만. 호가 결손 = 페그 없이 경계 고정가. 두 경우 모두 CONVICTION은 정상 평가(T42 개정·T136, 부록 S-16) |

봉 SSOT: interval은 반개구간 `[open, open + interval)`이고 timestamp 라벨은 open이다 · 확정봉(finalized)과 잠정봉(provisional)을 구분하고 판단에는 확정봉만 쓴다 · 라이브 집계와 재생 리샘플이 같은 계약을 쓴다 · 원천 = 1m native 확정봉(레지스트리 R1)이고 파생 TF 3m~MO1은 메모리 재집계이며 영속하지 않는다(R2) · 원천 시리즈와 파생 시리즈를 같은 `series_id`에 섞지 않는다 · 늦은 체결 정정은 봉 revision 사건으로 표현한다 · 1m 갭을 상위 TF 봉으로 몰래 메우지 않는다 · 시험(trial)마다 `bar_source_revision`을 고정한다. MO1은 현행 봉 계약(`market_data/models.py:307-334`에 초 길이 없음)상 원천 봉이 아니므로 D1 재집계 시리즈로만 만든다.

### OBS-03 · 레벨 생산자 (TF별)
| # | 생산자 | 정의 | 대상 TF | 1층 구역 폭 | 2층 뷰 멤버 유형 | 현행 부품 | 등급 기여 |
|---|---|---|---|---|---|---|---|
| 1 | 확정 스윙 피벗 클러스터 | 좌·우 k 확인봉이 닫힌 뒤에만 피벗. `map.pivot_k` = 1H 4 · 4H 4 · D1 5(`market_data/horizons.py:216~219`) · W1 2 · 15m 3 · 5m 3. 같은 가격대 피벗을 클러스터로 병합, 터치·거부·`held_direction`·`held_intact` 계보 누적. 뚫림 판정은 상태기계(OBS-05)가 한다 | MO1·W1·D1·4H·1H | max(클러스터 폭, `map.member_w` × ATR_TF) | PH = HIGH, PL = LOW | `structure/swing.py:87-89,146-316` 재사용(TF 확장) | TF 등급 + 반응·유지율 |
| 2 | 거래량 프로파일 HVN / LVN / POC | HVN = 장벽 후보, POC = 자석, LVN = 통과 통로. 세션(D1·W1·MO1) 또는 창(`map.vp_window` = 1H 168 · 4H 180 확정봉, 잠정봉 제외) | D1·W1·MO1 세션 / 4H·1H 창 | bin 폭 기준 | POC = CENTER. HVN 유형은 v3.1 §B-3에 규정이 없어 I23에서 확정(미확인) | `structure/profile.py:342`(240 bin) 재사용 | 반응·유지율 |
| 3 | 기간 레벨 | 전일/전주/전월 고·저(PDH/PDL·PWH/PWL·PMH/PML), 주·월 마감가(PWC·PMC). 결정적 달력 산출. 가격 한 점이 앵커다. 일 시가는 맥락 전용이며 멤버가 아니다 | D1·W1·MO1 | 틱 ∨ 0.25 × ATR_TF | 고 = HIGH, 저 = LOW, 마감가 = CENTER | **신규(단순)** | TF 등급(고정) |
| 4 | 일 세션 naked POC | UTC 일 세션 POC 중 미방문. 세션 마감 뒤 공개 | D1 | POC bin | CENTER. blocking 아님(목표 후보) | `structure/naked_poc.py:135-188` 재사용 | 자석(목표 후보) |
| 5 | 라운드 넘버 | 심리 가격. S/R 등급이 아니라 **맥락 파티션** | 전체 | 틱 | 멤버 아님 | `structure/round_grid.py:136` 재사용 | 강도 보정만 |
| 6 | 근거리 다중 터치 | 최근 수 시간 안 여러 번 되돌려진 가격. **발화 레이어(15m/5m) 전용, 지도 아님** | 15m·5m·1m | 클러스터 폭 | 멤버 아님(sTF 미만) | `structure/book.py:87-111` NEAR 재사용 | 지도 등급 없음 |
| 7 | 청산 압력 구역 | OI·펀딩·강제청산 프린트·레버리지 분포로 추정. `D_ESTIMATED`. 레벨을 만들지 않고 기존 구역의 **강도 보정자**로만 쓴다 | 4H·1H | — | 멤버 아님 | `market_data/`(추정 청산 분포, U9-b) | 보정자 |

**sTF 카드별 생산자와 탐색 범위**(`map.lookback`): 뷰의 멤버는 TF ≥ sTF인 생산자만이다. sTF 미만 구역(15m·5m·1m)은 트리거 전용이며 앵커가 되지 않는다(§5 비대상 N7).

| sTF 카드 | 포함 생산자 | 탐색 범위 |
|---|---|---|
| 1H | 1H 스윙 피벗 · 4H 피벗 · D1 피벗 · W1 피벗 · PDH/PDL · PWH/PWL/PWC · PMH/PML/PMC · VP HVN(1H 창·D1 세션) · naked POC(목표 후보) | 1H 7일 · 4H 28일 · D1 180일 · W1 365일 · 기간 레벨은 직전 기간 |
| 4H | 4H 피벗 · D1 피벗 · W1 피벗 · 위 기간 레벨 · VP HVN(4H 창·W1 세션) | 4H 28일 · D1 180일 · W1 365일 · MO1 3년 |

금지: `major_support = min(last_60_bars)` 같은 고정 N 단축, 우측 확인 전 피벗 사용(T02), 확정 스윙 쌍이 아닌 피보나치, 빗각(추세선)을 수평 레벨로 편입(L3는 연구). 구조는 **경과 시간 + 적응 피벗 + 변동성 + 반응 크기 + 시간 폭 + 교차 TF 맥락**으로 본다.

### OBS-04 · 구역 계약 — 정체성·강도·병합·역할
**척도**(모두 확정봉, `available_at` = 봉 마감):

| 기호 | 정의 | 초기값 `# unverified initial` | 근거 |
|---|---|---|---|
| `A_s` | 카드 sTF 확정봉의 Wilder ATR14(`map.atr`) | 14봉 | `market_data/horizons.py:277` `"atr", (14,)` |
| `A_trig` | 15m 확정봉의 Wilder ATR14 | 14봉 | 신규 |
| ε | max(tick, `lsm.eps_k` · A_s). 구역 폭 불확실성 항은 넣지 않는다(폭에 이미 포함) | 0.25 | v3.1 §B-1 |
| ε_trig | max(tick, `trig.eps_k` · A_trig) | 0.25 | 신규 |
| w_m | 멤버 밴드 폭 `map.member_w` · A_s | 0.5 | 구 k_zone |
| link | 단일 연결 간격 `map.link` · A_s | 0.5 | v3.1 §B-1 |
| core_cap | 코어(앵커 가격 범위) 상한 `map.core_cap` · A_s | 1.0 | v3.1 §B-1 |
| min_w | 뷰 최소 폭 `map.min_width` · A_s | 0.25 | 조각 방지(§I-1a 실측) |
| n_arm / n_leave | `lsm.n_arm` / `lsm.n_leave` × A_s | 1.5 / 2.0 | ENTRY-13 |
| 리테스트 띠 | 상향 돌파 [hi, hi + `lsm.retest_band_k`·A_s], 하향 돌파 [lo − 0.15·A_s, lo] | 0.15 | ENTRY-19 |
| k_trail | 관리·빌드 스윙 확인 k(sTF) | 2 | MGMT-07 |

**1층 — 지도 `LevelZone`**: `LevelZone = {level_id, revision, symbol, producer, timeframe, lo, hi, mid, uncertainty, formed_at, confirmed_at, available_at, touches[], reactions[], held_direction, held_intact, role, role_history[], state_by_tf{}, strength, grade, lineage}`

- **정체성에 가격을 넣지 않는다.** 생산자별로 정체성을 병합하고 대표 TF는 **가장 높은 TF**다(`structure/book.py:365-425` 재사용). 터치·거부·반응은 `touches[]`·`reactions[]`에 누적되고 `level_id`는 유지된다. 1층 폭은 OBS-03 "1층 구역 폭" 열이 권위다(ENTRY-18).
- **강도는 합산 점수가 아니라 순위 튜플**이다(계열 간 원시 점수 합산 금지, `01_flow_V3/02_levels/Goal.md:56`): `(TF 등급, 반응 크기 × 유지율, 터치 피로도, 최근성)`. 반응 크기 = 터치 뒤 `decision_at`까지 확정봉 누적 최대 우호 이동(소유 TF ATR 단위), 유지율 = 접촉 대비 HELD 횟수.
- 상태(`state_by_tf`)는 시나리오 TF(4H, 1H)별로 따로 둔다. 같은 구역이 1H에서는 TESTING, 4H에서는 APPROACHING일 수 있다.

**2층 — sTF 뷰(`ZoneView`)**: LSM·카드가 보는 유일한 기하다. 결정 시각 T, sTF s에서 다음 7단계로 산출한다.

```
1 멤버: 생산자에서 available_at ≤ T인 앵커 p, 유형(HIGH·LOW·CENTER), TF, 형성 시각
2 피로도: TF = s인 MINOR 스윙 멤버만, τ(형성 뒤 s 종가가 멤버 밴드를 한쪽에서 반대쪽으로 넘은 횟수) > τ_max(map.fatigue_tau_max = 3)이면 제외
   TF > s 멤버와 기간 레벨은 제외하지 않는다(T78: 4H PH 78,314.9 유형 유지)
3 단일 연결: 앵커 오름차순, 인접 간격 ≤ link 이면 같은 사슬
4 코어 상한: 사슬 (max p − min p) > core_cap 이면 최대 내부 간격에서 재귀 분할(동률 = 낮은 가격 쪽)
5 밴드 = 멤버 밴드 합집합. 극점형 안쪽 배치: HIGH [p − w_m, p] · LOW [p, p + w_m] · CENTER [p − w_m/2, p + w_m/2]
6 겹침: 인접 밴드가 겹치면 약한 쪽(강도 사전식: 최고 멤버 TF, 멤버 수, 최신 형성)의 가장자리를 강한 쪽 가장자리까지 자른다.
   앵커가 잘린 영역에 든 멤버는 그 가격을 포함하는 구역으로 재배정한다. 남은 폭 < min_w 이면 강한 쪽에 흡수한다(강한 쪽은 흡수한 앵커 가격까지만 확장)
7 신원: 뷰 id = (부모 level_id, sub_index). 부모 = 뷰 앵커 멤버(최고 TF, 가장 오래된 형성)가 속한 1층 LevelZone.
   sub_index = 앵커 멤버의 불변 키 digest(앵커 멤버가 같으면 마감이 바뀌어도 같은 id = LSM 상태 키, 2026-09-26)
   grade · blocking = max(자기 멤버 판정, 부모 판정). 부모 판정은 그 카드 탐색 범위(map.lookback) 안의 부모 멤버와
   그 카드 4H 멤버 자신의 반응으로만 잰다 — 탐색 범위 밖 옛 멤버가 등급을 전파하지 않는다(2026-09-26, FX-0918-A 4H 고점 2곳)
결과 폭: min_w ~ 2.0·A_s(코어 1.0 + 양쪽 안쪽 패드) + 6단계 흡수분(흡수 1회당 < min_w: 조각은 강한 쪽에 붙어 있고 폭 < min_w이며 강한 쪽은 흡수한 앵커까지만 확장). 흡수는 양쪽에서, 확장 뒤 같은 쪽에서 다시 일어날 수 있어 상수 상한은 없다. 구성상 상한 = 2.0·A_s + k·min_w(k = 그 뷰의 흡수 횟수 ≤ 멤버 수 − 1, 조각마다 멤버 ≥ 1)(2026-09-26 개정: 양쪽·반복 흡수 누락 정정, 실측 BTC 1H 2024-09-21 05:00 양쪽 1회씩 828.4 = 2.32·A_s · 2024-10-15 16:00 같은 쪽 2회)
```

- 뷰는 IDLE·APPROACHING 동안 sTF 마감마다 다시 계산한다. TOUCH 순간 `{lo, hi, mid, ε, A_s}`를 에피소드에 동결하고 checkpoint에 저장한다(불변식 I3, T62).
- D1·W1 구역도 1H 카드에서는 폭·ε·비상선 E를 1H 척도로 잰다(D-29 sTF 투영). 상위 TF의 의미는 등급·blocking·강도로만 전달한다. LSM 상태는 원래 sTF별로만 존재하므로 돌파 의미는 바뀌지 않는다. 대안(지도 원폭 + ε 불확실성 항)은 절제 ⑯이다.
- 불변: 뷰 사이 겹침 0 · min_w ≤ 폭 ≤ 2·A_s + k·min_w(k = 흡수 횟수 ≤ 멤버 수 − 1) · 멤버 `available_at ≤ T` · 피로도 필터는 TF = sTF MINOR만 제거. 소유 = `crypto-map::{producers, views, blocking}`(PLAN I23).

**blocking 판정표**:

| 후보 | blocking | 비고 |
|---|---|---|
| 확정 스윙 클러스터(단일 피벗 포함), TF ≥ sTF | 예 | 절제 ⑭ arm: 단일 상위 TF 피벗은 MAJOR일 때만 blocking(`map.single_htf_pivot_blocking` 기본 = 엄격, 전부) |
| D1 이상 기간 레벨(PDH/PDL/PWH/PWL/PMH/PML·주/월 마감) | 예 | — |
| VP HVN, TF ≥ sTF | 예 | — |
| VP LVN · 라운드 · 근거리 다중 터치 · sTF 미만 구역 | 아니오 | 라운드는 강도 보정만 |
| naked POC | 아니오 | TACTICAL·목표 후보 |
| **접근 기원 극점**(SB·RF 카드의 T1 계산에서만) | 예(`provisional`) | 마지막 반대 확정 피벗 이후 APPROACH 직전까지의 확정봉 극값. `available_at` = 그 봉 마감(진행 중 봉 제외). 앵커·논지 근거로는 쓰지 않는다. 확정되면 정식 구역으로 대체되고, 넘어서면 소멸한다. **RB·SX에는 적용하지 않는다**(T64·T65) |
| τ > τ_max인 sTF 같은 TF의 MINOR 멤버 | 제외 | 뷰 2단계 |
| churn(24 sTF봉 안에 양쪽 ε 밖 교차 2회 이상) | 기본 끔(`map.churn`) | 절제 ⑭ |
| ACCEPT 없이 반대편으로 떠난 구역 | 예 + `role_uncertain` | ENTRY-07, LSM L21 |
| `structural_role` | 판정에 쓰지 않음 | 롱이면 `a` 기준 위쪽(ABOVE)의 blocking이 모두 장애물 |

**등급과 합류**:

- `grade = MAJOR` ⇔ (구성원에 TF ≥ D1 기간 레벨·피벗 포함) ∨ (4H 구성원 ≥ 2 ∧ 반응 ≥ 1·ATR_4H) ∨ 부모 LevelZone이 MAJOR(`map.major_rule`). 나머지는 MINOR. 반응은 PIT revision 값만 쓴다.
- 합류는 폭이 아니라 등급·강도·`confluence_families`(스윙·VP·기간·POC 계열 수, 같은 원자료는 1로 센다)로만 반영한다. 합류는 `evidence_score`에만 들어가고, EVID-04 통과 전까지 크기·확률에 쓰지 않는다(불변식 I14).

**역할**: 카드 종류는 APPROACH 시점의 접근 방향 `a`(= `relative_position`)로 정한다. `a = ABOVE`면 SB/SX 짝, `a = BELOW`면 RB/RF 짝이다. `structural_role`(SUPPORT/RESISTANCE)은 `ACCEPT → ROLE_FLIP`에서만 바뀌는 이력 속성이며 카드 종류·T1·blocking 판정에 쓰지 않는다. `role_history`에는 ROLE_FLIP 뒤에만 전환(뚫린 저항 → 지지)을 기록하고, 전환된 구역의 첫 리테스트는 새 에피소드다(T34, §5 SB-F·RF-F). ARCHITECTURE의 역할 문장도 이 규칙 하나로 맞춘다.

**활성 레벨·T1·T2와 여지 게이트**:

```
active_below / active_above = 현재가 아래/위 가장 가까운 앵커 적격 blocking 뷰 (sTF별 ≤ 2 → 심볼·sTF당 카드 ≤ 4)
T1      = 앵커 너머 진입 방향으로 가장 가까운 blocking 뷰 (거부형은 접근 기원 극점 밴드도 후보, 둘 중 가까운 것)
T1_near = T1의 근접 경계(롱 T1.lo, 숏 T1.hi) — target 기준
T2      = T1 다음 blocking. 없으면 BLUE_SKY: 가상 목표 = 앵커 far 경계 ± 직전 sTF 확정 레그 높이
게이트(§9 EXEC-00) 실패 → 그 카드 미생성. 먼 레벨로 건너뛰지 않는다(T63, 불변식 I9)
인접(간격 0) 뷰가 T1이면 target ≤ 0 → 미생성: 적층 지도 안쪽에서는 거래하지 않는다
```

- 진입 띠와 T1 사이에 새 blocking 뷰가 확정되면 카드는 `REVISED(T1 := 새 뷰)`이고 미체결 단계의 여지를 다시 검사해 실패하면 그 단계는 SKIPPED다. 열린 캠페인은 `REPLAN`: 관리 목표를 새 T1로 옮기고 보호선은 그대로 둔다(T66).

**PIT 산출 시점**(SAF-11):

| 산출물 | `available_at` | 규칙 |
|---|---|---|
| 스윙 피벗 | k번째 우측 확정봉 마감 | 예: 1H PH 77,149.8(09-17 12:00 봉) → 09-17 17:00 |
| 기간 레벨 | 기간 마감(D1 00:00 UTC, W1 월요일, MO1 1일) | 결정적 달력 |
| VP HVN/LVN/POC | 창의 마지막 확정 sTF 봉 마감 | 창 = 확정 sTF 봉 N개(1H 168, 4H 180), 잠정봉 제외. 세션 POC·naked POC는 세션 마감 뒤 공개 |
| 반응·유지율·grade | 반응을 잰 봉의 마감마다 LevelZone revision | 미래 창 소급 금지(T49) |
| 접근 기원 극점 | 극값 봉 마감 | 진행 중인 봉 제외 |
| 뷰 revision | 소유 sTF 마감, D1/W1/MO1 마감, 레벨 사건 | T38 |

지도 parity(I23)는 "revision 시계열 재생 = 일괄 계산 결과" 대조를 포함한다.

### OBS-05 · 레벨 상태기계 (Level State Machine) — 시나리오 4종의 엔진
**상태**: `LsmState(level_id#sub, sTF) = {phase, a{ABOVE, BELOW}, episode_id, geom{lo, hi, mid, ε, A}(TOUCH에서 동결), break_id, accept_count, dwell, retest_count, fail_count, departure_ok, pending_expire, role_uncertain, role_history}`.

- 저장되는 `phase` = {IDLE, APPROACHING, TESTING, HELD, BROKEN_PROV, EXPIRED}.
- ACCEPT·BREAK_FAIL은 phase가 아니라 **LevelEvent 종류**이며 같은 평가에서 다음 phase로 넘어간다. ACCEPT → IDLE(`a` 반전), BREAK_FAIL → TESTING(새 에피소드).
- 에피소드: (level_id#sub, sTF)마다 `episode_id`를 둔다. TOUCH에서 시작해 결과 전이(HELD·BREAK_FAIL·ACCEPT·LEAVE·TEST_TIMEOUT·EXPIRE)에서 끝난다. 다음 TOUCH, 또는 HELD 뒤 BEYOND 종가가 새 에피소드다.

```
IDLE ─L01 LEVEL_APPROACH─▶ APPROACHING ─L02 TOUCH─▶ TESTING
TESTING ─L06 LEVEL_HELD{REJECT·SWEEP·DEPART}─▶ HELD ─L17 LEVEL_LEAVE─▶ IDLE
TESTING ─L05 CLOSE_BREAK─▶ BROKEN_PROV ─L10·L11 ACCEPT + ROLE_FLIP─▶ IDLE(a 반전)
BROKEN_PROV ─L14 BREAK_FAIL(종가 ≤ mid)─▶ TESTING(새 에피소드) · ─L13 BREAK_VOID(dwell ≥ 3)─▶ TESTING(count 0)
TESTING ─L09 TEST_TIMEOUT(dwell ≥ 12)─▶ APPROACHING · HELD ─L15 BEYOND 종가─▶ BROKEN_PROV(새 에피소드) · HELD ─L16 재접촉─▶ TESTING(새 에피소드)
IDLE·APPROACHING ─L03 GAP_THROUGH─▶ BROKEN_PROV · ─L18 구역 소멸─▶ EXPIRED
지지 반등(SC-SB) = a=ABOVE TESTING→HELD ∨ 하향 BROKEN_PROV→BREAK_FAIL · 지지 이탈(SC-SX) = a=ABOVE BROKEN_PROV→ACCEPT
저항 돌파(SC-RB) = a=BELOW BROKEN_PROV→ACCEPT · 돌파 실패(SC-RF) = a=BELOW TESTING→HELD ∨ 상향 BROKEN_PROV→BREAK_FAIL
```

**가격 원천**(SAF-12):

| 전이 | 가격 원천 | 시점 |
|---|---|---|
| APPROACH·TOUCH·재접촉 분리 | 확정 1m 봉 범위. 결손이면 5m, 그것도 없으면 sTF 봉 범위(capability 태그) | 그 봉 마감 |
| HELD·CLOSE_BREAK·ACCEPT·BREAK_FAIL·LEAVE·DEPART | sTF 확정 종가(+ 그 봉 고저) | sTF 마감 |
| 트리거 TF 돌파·이탈 확인 | 15m 확정봉 / 1m(결손 시 5m) | 봉 마감 |
| 비상선 E_rt | mark 1m(상주 stop 모형, §6 MGMT-05 · §9 EXEC-01) | 실시간 + 복구 소급 |

**종가 대역**(동결 기하, `a = BELOW` 기준. `a = ABOVE`는 미러):

| 대역 | 조건 | 의미 |
|---|---|---|
| NEAR_OUT | c < lo | 접근 쪽 바깥 |
| NEAR_HALF | lo ≤ c ≤ mid | 구역 안, 접근 쪽 절반 |
| FAR_HALF | mid < c ≤ hi | 구역 안, 먼 쪽 절반 |
| DEAD | hi < c < hi + ε | 경계 밖이지만 ε 이내 |
| BEYOND | c ≥ hi + ε | CLOSE_BREAK 영역 |

**형태**(`lsm.shape_k` 0.6 · `lsm.depart_k` 1.0 · `lsm.sep_1m` 3 `# unverified initial`):

| 형태 | 정의(a = BELOW, 저항) | 미러(a = ABOVE, 지지) |
|---|---|---|
| REJECT | high ≥ lo ∧ c < lo ∧ (high − c) ≥ 0.6·(high − low) | low ≤ hi ∧ c > hi ∧ (c − low) ≥ 0.6·(high − low) |
| SWEEP_RETURN / SWEEP_RECLAIM | high > hi ∧ c < lo | low < lo ∧ c > hi |
| DEPART | c ≤ lo − 1.0·A | c ≥ hi + 1.0·A |
| HOLD_SHAPE(리테스트) | (c − low) ≥ 0.6·(high − low) | (high − c) ≥ 0.6·(high − low) |
| `departure_ok` | 돌파 뒤 확정 1m 봉 3개가 연속으로 리테스트 띠 위에 완전히 있음(1m 결손: 5m 1개, 태그) | 미러 |

**전이표**(21행 전함수. 한 sTF 봉에서 종가 기반 결과 전이는 구역당 최대 1개. 임계 = `lsm.n_arm` 1.5 · `lsm.n_leave` 2.0 · `lsm.accept_bars` 2(돌파 봉 = #1) · `lsm.retest_dwell_max` 3 · `lsm.test_dwell_max` 12 `# unverified initial`):

| # | 상태 | 조건 | 다음 상태 | LevelEvent | 카드·캠페인 효과 |
|---|---|---|---|---|---|
| L01 | IDLE | 1m 종가와 밴드 거리 ≤ n_arm·A(현 revision) | APPROACHING(a = 가격 쪽) | LEVEL_APPROACH | 짝 카드 생성 평가(§5 카드 수명) |
| L02 | IDLE·APPROACHING | 1m 범위가 밴드와 겹침 | TESTING(episode++, 기하 동결, touch_id) | (APPROACH→)TOUCH | 거부형 SCOUT 평가 시작, 돌파형 15m 감시 |
| L03 | IDLE·APPROACHING | GAP_THROUGH: 직전 종가 NEAR_OUT, 이번 봉 범위 전체가 BEYOND | BROKEN_PROV(count = 1) | TOUCH + CLOSE_BREAK[GAPPED] | 이 에피소드의 돌파형 SCOUT 0, ACCEPT 계수만(T95). 거부형 보유분 RISK |
| L04 | APPROACHING | sTF 종가 거리 > n_leave·A | IDLE | LEVEL_LEAVE | 미체결 카드 EXPIRED(T57) |
| L05 | TESTING | 종가 BEYOND | BROKEN_PROV(count = 1, dwell = 0, break_id++) | CLOSE_BREAK | 거부형 보유분 = RISK(증가 주문 취소, 신규 0, 보호 불변). 돌파형 = PROVISIONAL(리테스트 띠 resting만) |
| L06 | TESTING | 종가 NEAR_OUT ∧ (REJECT ∨ SWEEP_RETURN ∨ DEPART) | HELD | LEVEL_HELD{REJECT·SWEEP·DEPART} | 거부형 TRIGGERED(T58). **돌파형 보유분 = 짝 발화 → HARD_INVALIDATION**(T108) |
| L07 | TESTING | 종가 NEAR_OUT, 형태 없음, DEPART 미달 | TESTING(dwell++) | — | — |
| L08 | TESTING | 종가 ∈ {NEAR_HALF, FAR_HALF, DEAD} | TESTING(dwell++) | — | — |
| L09 | TESTING | dwell ≥ 12 | APPROACHING(에피소드 종료) | TEST_TIMEOUT | 카드 TTL 유지. 다음 TOUCH = 새 에피소드(T56) |
| L10 | BROKEN_PROV | 종가 BEYOND(count → 2) | IDLE(a 반전, role 전환, role_history) | ACCEPT, ROLE_FLIP | 돌파형 TRIGGERED. 거부형 보유분 HARD_INVALIDATION |
| L11 | BROKEN_PROV | departure_ok ∧ 봉 저가 ≤ hi + 0.15·A ∧ c ≥ hi ∧ HOLD_SHAPE | L10과 같음 | ACCEPT(RETEST_HOLD), ROLE_FLIP | L10과 같음 |
| L12 | BROKEN_PROV | 종가 ∈ {DEAD, FAR_HALF}(L11 미충족) | BROKEN_PROV(count 동결, dwell++) | RETEST_PENDING | 사각지대 봉은 계수를 올리지도 리셋하지도 않음(T54) |
| L13 | BROKEN_PROV | dwell ≥ 3(DEAD 포함) | TESTING(count = 0) | BREAK_VOID | 돌파형 미체결 취소. **거부형·돌파형 보유분 모두 HOLD_CHECKPOINT 즉시**(T55) |
| L14 | BROKEN_PROV | 종가 ≤ mid(NEAR_HALF ∨ NEAR_OUT) | TESTING(**새 에피소드**, fail_count++, 이번 봉 마감 revision으로 기하 재동결) | BREAK_FAIL | 거부형 TRIGGERED(SB-S/RF-U). 돌파형 보유분 HARD_INVALIDATION. BREAK_FAIL 뒤 체류 공백 없음(T54) |
| L15 | HELD | 종가 BEYOND(재접촉 분리 없이) | BROKEN_PROV(새 에피소드, 같은 봉 TOUCH + CLOSE_BREAK) | TOUCH, CLOSE_BREAK | T107 |
| L16 | HELD | 분리(1m 3개가 연속으로 터치 띠 밖) 뒤 1m 재접촉 | TESTING(새 에피소드, retest_count++) | TOUCH(retest) | 새 짝 카드(§5 중복 가드) |
| L17 | HELD | sTF 종가 거리 > n_leave·A | IDLE | LEVEL_LEAVE | 미발화 EXPIRED, 발화 캠페인 유지 |
| L18 | IDLE·APPROACHING | revision에서 구역 소멸 | EXPIRED | LEVEL_EXPIRE | 미체결 EXPIRED. 캠페인 T1이면 REPLAN |
| L19 | TESTING·HELD·BROKEN_PROV | 구역 소멸 | 유지 + pending_expire | — | 동결 기하로 결과 전이까지 간 뒤 EXPIRED |
| L20 | 임의 | 해당 sTF 봉 GAPPED | 전이 없음(dwell 미증가) | CAPABILITY_GAP | 신규 단계 0(T94). 복구 뒤 늦은 봉을 순서대로 처리(`LATE` 태그) |
| L21 | IDLE·APPROACHING | 가격이 기록된 a의 반대편에서 발견됨(ACCEPT 없이, 결손 경로) | a := 현재 쪽 | ROLE_UNCERTAIN | `role_uncertain = true`, blocking 유지 |

- **히스테리시스**: 진입 임계는 n_arm 1.5, 이탈 임계는 n_leave 2.0(종가만)이다. TESTING에서 접근 쪽으로 멀어지면 1.0·A에서 DEPART(L06, HELD)가 먼저 잡는다. 같은 봉을 폴링마다 재평가한 횟수는 확증 횟수가 아니다.
- **멱등성**: 전이 키 = (level_id#sub, sTF, episode_id, transition, bar_close_time). 폴링을 반복해도 no-op이다(T06, 불변식 I4).
- 모든 전이는 `available_at`을 가진 durable `LevelEvent`로 남는다. 지도·카드·캠페인은 이 사건만 읽는다.

**특수 경로**:

| 경로 | 규칙 |
|---|---|
| 한 봉 다중 전이 | 범위 기반(L01·L02)을 1m 시간 순서로 먼저 적용한다. 종가 기반 결과는 구역당 1개다. 한 봉이 여러 구역을 관통하면 구역마다 독립으로 처리한다. 1m/5m 결손으로 sTF 봉 범위만 있으면 사건 시각 = 봉 마감이고 **그 봉 안 체결은 0**이다(T61) |
| 장기 TESTING | L09(12봉) → APPROACHING. 카드 TTL이 지난 뒤 레벨이 APPROACHING/TESTING이면 새 TOUCH에서 새 card_id(consume_key = touch_id, T60) |
| 재접촉 | L16(분리 1m 3개) |
| BREAK_FAIL 뒤 재돌파 | L14 → TESTING → L05(새 break_id) → ACCEPT면 RB TRIGGERED(T53) |
| TF 간 상태 충돌 | 같은 level_id라도 1H·4H LSM은 독립이며 서로 읽지 않는다. 최근 24 sTF봉 안에 다른 sTF에서 반대 분기가 TRIGGERED됐으면 새 카드에 `TF_CONFLICT`를 달고 rank := SECONDARY(§4 STATE-03 1순위) |
| ORDER_AMBIGUOUS | LSM은 종가 기반이라 쓰지 않는다. 같은 1m 봉 안 체결·stop 순서에만 쓰고, 이때는 stop이 먼저다(`execution/shadow.py` 의미 승계) |
| 접근 성격 | TOUCH 직전 1m 봉 15개(`lsm.approach_char_bars`)로 `ORDERLY / PANIC`을 산출한다. **R05 전까지 기록만** 하고 SCOUT·rank를 막지 않는다(SAF-19, §4 STATE-04) |
| 논지 판정용 핀 기하 | 캠페인의 논지 사망(짝 발화)은 첫 체결 에피소드의 핀 기하로 같은 전이표를 돌려 판정한다(`lsm_pinned_step`, 부록 S-01). 규칙은 §5 논지 = 짝 발화 표 |
| 재기동 복구 | 정지 중 마감된 봉은 순서대로 처리(`available_at = received_at`, LATE), 소급 진입 0, 소급 위험 축소 즉시. 정본 = §9 EXEC-05 |

- 불변: 결과 전이 ≤ 1/봉·구역 · 에피소드 안 동결 기하 불변 · 같은 입력 → 같은 출력 · 소비 키 유일(불변식 I2~I4). 소유 = `crypto-map::lsm`(PLAN I24).

### OBS-06 · 해석 과장을 막는 계약
추정값을 관측 사실처럼 쓰지 않는다: 청산 압력 구역은 `D_ESTIMATED`, 과거 OI 5m 재구성은 `B_RECONSTRUCTED`, last 1m로 대신한 mark는 `LAST_1M`(`B_RECONSTRUCTED`). 반복 터치가 "실주문이 걸려 있다"는 증거는 아니다. 큰손·스톱 사냥 주체는 설명 가설이다. `evidence_score`를 확률로 부르지 않는다(§10 EVID-04). 지도가 준 등급(MAJOR)은 강도의 순위이지 "반드시 반응한다"가 아니다. 합류 계열 수는 크기·확률의 입력이 아니다(OBS-04 등급과 합류).

### OBS-07 · 호가·원장 장애·능력 결손
호가는 snapshot + diff 순번, venue 체크섬 검증, 순번 갭 → `RECOVERING`. 갭 상태의 호가 파생 특징(microprice·depth imbalance·OFI·slope)은 READY가 아니며 같은 coherent book revision을 써야 한다(T03). 결손은 아래 표대로 카드·캠페인 태그로 내려간다. 선택 능력 하나의 장애가 5심볼 런타임 전체를 멈추면 설계 실패다.

| 능력 | 상태 | LSM | 카드 | 캠페인 |
|---|---|---|---|---|
| D1 | MISSING/STALE | 해당 심볼 NOT_READY | 신규 0 | 관리 계속(핀 기하), 증가 0 |
| MO1/W1 | MISSING(상장 이력 짧음) | 무관 | 지도 등급 한 단계 강등, 정렬은 D1 이하로만 산출(T41) | — |
| sTF 봉 | GAPPED | L20 | TTL은 시각 기준으로 진행, 신규 단계 0(T94) | 논지 판정은 복구 즉시 소급(위험 축소), E_rt는 백필로 소급 |
| 15m/5m | GAPPED | 무관 | SCOUT·RB 리테스트 트리거 불가 → CONFIRMATION부터 | — |
| 1m | MISSING | TOUCH 시각 = 5m 마감 | SCOUT = 5m 사건만(1m SWEEP_RECLAIM 불가). CONVICTION은 §5 자격(sTF 새 HL > I ∧ build zone)으로 정상 평가(T42 개정) | — |
| BOOK(`ORDERBOOK_L2`·`BOOK_TICKER`) | MISSING | 무관 | 페그 없이 경계 고정가(롱 `min(hi + 0.15·A, p*)`, 숏 `max(lo − 0.15·A, p*_short)`). 체결 arm은 TOB·trade-through만(큐 arm 불가). CONVICTION 정상 평가(T136) | — |
| MARK | 폴백 사슬 S1 `MARK_WS` → S2 `MARK_SAMPLED` → S3 `MARK_OFFICIAL` → S4 `LAST_1M` | — | 마감 +60초까지 S1~S4 전부 없으면 해당 심볼 신규 0(`MARK_UNAVAILABLE`) + 알림 | S2만 있는 분은 S2 관통 ∨ S4 관통으로 판정(`PROT_UNION`). S3가 늦게 관통을 보이면 소급 체결 `_LATE`(키 = campaign, stop_version). 복구 뒤 밀린 분을 순서대로 판정. 원장에는 `ProtectionSourceChanged`(히스테리시스 60초)만 기록(T129, 정본 §9 EXEC-01) |
| FUNDING | MISSING | — | 비용식 펀딩 = 방향 무관 0.01%/8h 지불 가정(`ESTIMATED`) | HOLD_CHECKPOINT 누적도 같은 값 |
| OPEN_INTEREST | MISSING | — | 파생 증거 `UNKNOWN`. 카드 생성 가능, rank는 §4 STATE-03 전함수 그대로 | — |
| 거시 달력 | 파일 없음 | — | 부팅 실패(`INCOMPLETE_PROFILE`) | — |
| TEXT/LLM | FALLBACK | — | 입력 instrument_ids ∩ CORE에 한해 `llm.fallback_block_s` 동안 SCOUT·신규 카드 보류(SAF-15, T106) | 보호 무영향 |
| kill inbox | 판독 불가 | — | 신규 0(fail-closed) | 보호·축소 허용 |
| 디스크 워터마크 W3 | C: 여유 < 20GB | — | SCOUT 금지(큐 arm 원천인 사건 슬라이스 중지) | 보호·축소 허용 |
| 디스크 워터마크 W4 | C: 여유 < 10GB | — | 신규 위험 0 | 보호·축소 허용 |

워터마크 W1(경보)·W2(비체결 사건 슬라이스·trace 상세 중지)·W5(ENOSPC → ballast 해제)는 매매 판단에 영향이 없으며 정본은 ARCHITECTURE §3(부록 S-05)이다. 임계 GB 값은 `# unverified initial`.

**완료 시험:** 지도가 소유 TF 마감·레벨 사건 외에는 바뀌지 않음(T38), 우측 확인 전 피벗 미공개(T02), 반응·등급 미래 창 소급 불가(T49), 뷰 겹침 0·폭 min_w~2·A_s·에피소드 동결 기하 승계(T62), 피로도 필터가 sTF 같은 TF MINOR만 제거(T78), 가장 가까운 blocking이 T1이고 여지 미달이면 미생성·건너뛰기 0(T63·T77), 접근 기원 극점은 거부형에만(T64·T65), 진입 띠와 T1 사이 새 blocking → REVISED/REPLAN(T66), LSM 21행 전이(T50~T58·T61·T107·T108), GAP_THROUGH·GAPPED 처리(T94·T95), 뚫린 저항의 역할 전환이 ROLE_FLIP 뒤에만·이력 보존(T34), 같은 구역의 1H/4H 상태 독립, 순번 갭에서 호가 특징 READY 아님(T03), MO1/W1 결손 심볼의 지도 등급 강등(T41), 1m 결손 SCOUT 5m 강등·BOOK 결손 경계 고정가·두 경우 CONVICTION 정상 평가(T42·T136), mark 4원천 결손 중 관통의 소급 체결(T129), 고정 N 단축 0.

---

## §4. 시장상태·국면·경쟁 가설 — 추세 5상태·전환 3사건·정렬 태그

### STATE-01 · TF별 추세 5상태
각 TF(D1·4H·1H, 배경으로 W1·MO1)에 대해 다섯 상태를 따로 산출하고 하나의 점수로 합치지 않는다. 카드에 쓰는 건강도·성숙도는 카드 sTF 기준이다.

| 상태 | 산식·규칙 | 출력 | 현행 부품 |
|---|---|---|---|
| ① 방향(Direction) | EMA20/50 순서 ∧ ATR 정규화 기울기 부호가 **둘 다** 일치할 때만 방향 인정, 여기에 확정 스윙 구조(HH/HL vs LH/LL) 일치를 더한다 | `UP / DOWN / RANGE / TRANSITION / UNKNOWN` | `market_data/market_view.py:364-392`(방향) 재사용 · HH/HL 분류기 **신규** |
| ② 위치(Location) | 지도에서 위·아래 가장 가까운 MAJOR 구역까지 여지를 `ATR_TF`와 `왕복비용` 두 단위로 잰다. `near_major` ⇔ 가장 가까운 MAJOR 반대 구역까지 ≤ `map.near_major`(1.0)·A_s `# unverified initial` | `room_up, room_down, near_major` | `structure/query.py:191-222,386-418` 재사용 |
| ③ 건강도(Health) | 효율비 `ER = abs(x_t − x_(t−n)) / Σ abs(Δx)`, 되돌림 깊이(< 23.6% 얕음 · > 61.8% 지속 무효 후보), 스윙 레그 대칭. 입력 부족이면 UNKNOWN | `HEALTHY / WEAKENING / BROKEN / UNKNOWN` | ER·기울기 `STRATEGY` v2 §3(유지) · 되돌림 `01_flow_V3/04_scenario/Goal.md:692-693` |
| ④ 성숙도(Maturity) | 추세 기점 = 현 방향 구조를 연 마지막 반대 확정 스윙(STATE-02 `opposite_structure_confirmed`의 `available_at`). ① 방향이 TRANSITION으로 깜빡여도 레그 계수는 유지하고 반대 구조가 확정될 때만 리셋한다(T76). `EARLY`(≤ 1레그) · `MID` · `LATE`(확정 레그 ≥ 3 ∨ 현재 레그 ≥ 2 × 중앙값) · `EXHAUSTED`(LATE ∧ 실패한 연장 ∧ near_major). 중앙값 = 같은 방향 최근 5레그, 3개 미만이면 `UNKNOWN`(rank에서 MID로 취급). 실패한 연장 = 직전 임펄스 극점이 이전 스윙을 0.25·A_s 이상 넘지 못함 ∨ 레그 목표 구역 BREAK_FAIL `# unverified initial` | `EARLY / MID / LATE / EXHAUSTED / UNKNOWN` | **신규**(현행은 포지션 차원 `EXHAUSTION_GIVEBACK`만, `position/soft_facts.py:11`) |
| ⑤ 전환 위험(Transition hazard) | **레벨 문법**: 추세를 방어하는 마지막 HL(상승)/LH(하락) 구역의 LSM 상태 — TESTING이면 RISING, BROKEN_PROV면 HIGH, 그 구역의 반대 방향 ACCEPT 사건이면 CONFIRMED(STATE-02). 보조 = 파생 쏠림(OI·펀딩 극단, §18-2 4사분면) | `LOW / RISING / HIGH / CONFIRMED` | `structure/swing.py` held 계보 + `market_data/conditions.py`(오버레이) |

상승추세는 LONG 허가가 아니고 하락추세는 SHORT 허가가 아니다. 허가는 §5 카드가 여지·정렬·레벨 상태로 정한다. 국면(TREND/RANGE/TRANSITION, `market_data/conditions.py:747-`)은 오버레이로 유지하되 무기 게이트(`allowed_regimes`)로는 쓰지 않는다. 소유 = `crypto-map::trend`(PLAN I25).

### STATE-02 · 전환 3사건과 확정 순서
`continuation_weakened`(③ WEAKENING) / `opposite_structure_confirmed`(반대 방향 HH/HL 또는 LL/LH 확정) / `original_thesis_invalid`(방어 구역의 반대 방향 ACCEPT 사건)는 **서로 다른 사건**이다. 원 논지가 사망한 캠페인을 그 자리에서 반대 논지로 이름만 바꿔 살리지 않는다. 전환 확정 순서는 PB05 `OLD_STRUCTURE_BREAK → OPPOSITE_ACCEPT → RETEST_HOLD`이며, 레벨 문법으로는 **방어 HL/LH 구역의 SC-SX(또는 SC-RB) 카드가 ACCEPT로 TRIGGERED되는 것**과 같다. ADX 하락·RSI 과매수·과매도·Supertrend flip 하나로 전환을 선언하지 않는다(BM3는 보조 사건).

열린 캠페인에 대한 효과는 사건마다 다르다.

| 사건 | 캠페인 효과 | 정본 |
|---|---|---|
| 캠페인 논지의 짝 발화(핀 기하) | HARD_INVALIDATION → EXIT. 논지 사망은 이것 하나다 | §5 논지 = 짝 발화 · §6 MGMT-00 |
| 상위 TF `opposite_structure_confirmed`(1H 카드 = 4H, 4H 카드 = D1), 구역 유지 | **THESIS_DEGRADE**: 증가 주문 취소, `runner_fraction := 0`(다음 T 사건부터 TACTICAL 100%), PROMOTE·PYRAMID 금지, HOLD. reason `HTF_REVERSAL_DEGRADE`. EXIT가 아니다(D-38, T133). EXIT안은 절제 ⑰ | §6 MGMT-01 R7 · 부록 S-15 |
| `continuation_weakened` | 청산 사유가 아니다. 라벨 변화만으로 강제 청산하지 않는다 | §6 MGMT-00 |

전이 히스테리시스: 진입·이탈 임계를 분리하고 지속 시간 또는 확인 사건 수를 명시한다. 정책에 없는 상태 조합은 `UNKNOWN_UNSUPPORTED`로 보내 증가만 차단한다(§6 MGMT-01 R10).

### STATE-03 · 경쟁 가설을 동시에 유지 — 짝 카드와 주/부
v2의 `지속 / 균형 회귀 / 반전 / 미상` 경쟁 가설은 v3에서 **레벨마다 결과 짝 카드 2장**으로 구체화된다(D-15). 짝은 접근 방향 `a`로 정한다: `a = ABOVE` → SB(REJECTION·LONG) ↔ SX(ACCEPTANCE·SHORT), `a = BELOW` → RF(REJECTION·SHORT) ↔ RB(ACCEPTANCE·LONG). 분기는 REJECTION / ACCEPTANCE 2값이다. 활성 레벨은 sTF별 위·아래 최대 2개이므로 심볼·sTF당 카드는 최대 4장이다. 확률을 매기지 않고 **주(PRIMARY)/부(SECONDARY)** rank만 준다.

**지도 편향과 출처**: `map_bias` = D1 방향. D1 ∈ {RANGE, UNKNOWN, TRANSITION}이면 W1을 보고, W1도 해당하면 NEUTRAL이다. `map_bias_source` ∈ {D1, W1, RANGE, TRANSITION}이고, D1·W1 중 하나라도 TRANSITION이면 TRANSITION이다.

**rank 전함수**(first-match, 위 행이 먼저 이긴다. 소유 = `crypto-scenario::rank`, PLAN I25):

| 순위 | 조건 | SB | SX | RB | RF |
|---|---|---|---|---|---|
| 1 | hazard HIGH ∨ `map_bias_source` = TRANSITION ∨ `TF_CONFLICT` | 부 | 부 | 부 | 부 |
| 2 | `map_bias` = NEUTRAL(출처 RANGE) | 주 | 부 | 부 | 주 |
| 3 | UP ∧ health ∈ {WEAKENING, BROKEN, UNKNOWN} | 부 | 부 | 부 | 부 |
| 4 | UP ∧ HEALTHY ∧ (EXHAUSTED ∨ LATE ∧ near_major) | 부 | 부 | 부(ACCEPT 뒤에만 의미) | **주** |
| 5 | UP ∧ HEALTHY ∧ (EARLY ∨ MID ∨ UNKNOWN ∨ LATE ∧ ¬near_major) | 주 | 부 | 주 | 부 |
| 3′~5′ | DOWN: 3~5의 완전한 가격 반사 미러(SB↔RF, SX↔RB, MAJOR 저항↔지지). 2026-09-26 정정: 옛 문구 "SB↔SX, RB↔RF"는 5행에서는 같은 결과(SX·RF 주)지만 4행에서 "MAJOR 지지 근처 하락 끝물 → RB 주"가 되어 "MAJOR 저항↔지지"와 충돌했다. 반사 미러로는 4′행 = SB 주(지지 되돌림), SX = 부(ACCEPT 뒤에만 의미) | | | | |

- 속성 시험 T75: 모든 (map_bias × source × health × maturity × near_major) 조합에서 rank가 하나로 정의된다. T109: `map_bias_source` = TRANSITION이면 4카드 전부 부(RANGE 행보다 우선).
- 부 카드도 살아 있다. 다만 SCOUT 단계는 스킵하고(재배분 0) CONFIRMATION부터 진입하며, 크기 배수 `m_rank` = 0.7이다(§8 RISK-00 `R0_plan`, `# unverified initial`). SCOUT 예외는 STATE-04의 BTC 지지 HELD 알트 반등 하나뿐이다(T69).
- 근거 계열이 겹치는 증거(같은 원자료·같은 모형)는 계보 그룹으로 묶고 "6개 직교 증거"라고 부르지 않는다. 가설별 강도를 합산해 시장 방향 한 점수로 만들지 않는다.

### STATE-04 · 방향과 매매 허용을 분리 — 정렬 태그와 접근 성격
**정렬 단일 규칙**: `flow` = 4H 추세 방향이다(1H 카드·4H 카드 공통).

- `WITH` ⇔ 카드 방향 = `map_bias` ∧ `flow` ∈ {같은 방향, RANGE}.
- `NEUTRAL` ⇔ `map_bias` = NEUTRAL ∨ `flow`가 카드 반대 방향.
- `AGAINST` ⇔ 카드 방향 ≠ `map_bias` ≠ NEUTRAL.
- 순서는 AGAINST < NEUTRAL < WITH다.

상위 하락이 모든 롱을 차단하지 않는다. 그러나 롱이 가능한 이유는 '많이 떨어져서'가 아니라 지지 구역의 HELD가 성립했기 때문이다. 역추세라는 라벨만으로 수량을 따로 고정하지 않고 아래 정렬 표 하나로만 조정한다.

| 정렬 | `room_min_r`(R_E) | 크기 배수 `m_align` | `runner_fraction` | T1 익절 | PROMOTE·PYRAMID |
|---|---|---|---|---|---|
| WITH | 0.8 | 1.0 | 0.6 | TACTICAL 몫 T1 안쪽 resting | PYRAMID 적격 |
| NEUTRAL | 1.0 | 0.7 | 0.4 | TACTICAL 몫 T1 안쪽 resting | PROMOTE 전 PYRAMID 0 |
| AGAINST | 1.2 | 0.5 | 0 | **T1 전량 resting**(목표 = 첫 반대 레벨) | PROMOTE 불가, PYRAMID 0(T90) |

값은 모두 `# unverified initial`이며 정본은 §9 EXEC-00(여지 게이트)·§8 RISK-00(사이징)·§6 MGMT-02·MGMT-03(T 매트릭스·PYRAMID)이다. `room_min_r` 격자 {0.6, 0.8, 1.0, 1.2, 1.6}는 R07에서 잰다(D-24).

**BTC 컨텍스트**(CROSS_ASSET, 알트 카드에만 적용):

- 같은 sTF의 BTC가 MAJOR 저항 TESTING/BROKEN_PROV이면 알트 롱은 `alignment := min(alignment, NEUTRAL)`이다. 숏은 MAJOR 지지로 미러한다. AGAINST는 AGAINST로 남는다(T74).
- BTC가 같은 sTF에서 MAJOR 지지 HELD를 확정하면 **rank SECONDARY인 알트 반등(SB) 카드에 한해 SCOUT를 허용**한다. 다른 SECONDARY 카드의 SCOUT 금지는 그대로다(T69).
- PIT 조건: BTC `LevelEvent.available_at` ≤ 알트 `decision_at`.
- CORE 5심볼은 상관 1그룹이다(v2 §8 RISK-03).

**접근 성격**: TOUCH 직전 1m 봉 15개의 접근 속도(ATR/봉), 봉 범위 확장, 테이커 매도·매수 비율, 강제청산 프린트로 `ORDERLY / PANIC`을 산출한다(OBS-05 특수 경로). 근거 `01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md:440-446`은 5년 BTC/ETH/SOL 1h·PDL/PWL, n = 652/264, 24h 중첩 67.6%이고 원 정의가 RSI/거래량/6h 낙폭이라 v3 정의와 다르다. 그래서 그 수치(질서 접근 → 유지 74%, 패닉 접근 → 붕괴 69%)는 적용하지 않는 가설이다. **R05 전까지 이 태그는 기록만 하고 rank·SCOUT 허용에 쓰지 않는다**(SAF-19). R05 재생 검증을 통과한 뒤에만 입력으로 올린다.

추세 약화는 반전 확정이 아니다(STATE-02). 원 논지가 사망한 캠페인을 반대 논지로 이름만 바꿔 살리지 않는다.

### STATE-05 · 이벤트·데이터 컨텍스트
**이벤트 창 = 예정 거시 발표(`SCHEDULED_MACRO`)만**이다(D-30). 창 안의 카드·캠페인은 태그 `EVENT_WINDOW`를 받는다.

| 발표 | 창 `# unverified initial` |
|---|---|
| CPI · NFP · PCE | −5분 / +15분 |
| FOMC 성명·기자회견 | −15분 / +30분 |

- 창 안: **위험 증가 0**(SCOUT·CONFIRMATION·CONVICTION·PYRAMID 게시 0). EXIT·EMERGENCY·REDUCE·TACTICAL·ADJUST_PROTECTION은 정상 실행한다(불변식 I12, T85). 창 안 크기 배수(×0.5)는 두지 않는다. 창 폭 격자는 R07에서 잰다.
- GDP·ISM은 초기 집합에 넣지 않는다. 만기·월말·분기말은 창이 아니다.
- **펀딩 정산은 창이 아니다.** 펀딩은 비용식(§9 EXEC-00)과 HOLD_CHECKPOINT 누적(§6 MGMT-07)에만 쓴다. 펀딩 정산 시각의 sTF 종가에서 크기는 바뀌지 않는다(T86). 정산 주기가 1h로 바뀌면 정산 횟수만 바뀐다.
- 이벤트 전에 보호선을 넓히지 않는다(no-retreat, 불변식 I6). "레드폴더 15분 전 BE 미도달 = 플랫"은 RESEARCH_CANDIDATE다(§18-2).
- 거시 값의 시점: actual = 초판, `available_at` = 공식 발표 시각. 최신 vintage는 쓰지 않는다(§18-0, T48 = R06 착수 조건).

비예정 텍스트 사건은 §19 LLM 분류(enum)로 `EVENT_IMPACT` 태그가 되며 매매 방향·수량·주문을 결정하지 않는다. LLM 폴백은 OBS-07 TEXT/LLM 행을 따른다. 능력 결손(OBS-07)도 같은 태그 체계로 내려간다. 태그는 카드 생성·단계 승격 규칙의 입력이지 시장 방향이 아니다.

**완료 시험:** 4H 하락 + 1H 지지 HELD에서 AGAINST 반등 카드가 생성되고 목표가 첫 반대 레벨·T1 전량 resting으로 고정됨(T09·T37·T90), rank 전함수가 모든 조합에서 하나로 정의됨(T75), `map_bias_source` = TRANSITION이면 4카드 전부 부(T109), LATE 뒤 방향 깜빡임에 레그 수 유지(T76), 성숙도 EXHAUSTED ∧ MAJOR 저항 근접에서 반등 카드가 부로 내려가거나 여지 게이트로 미생성(T29), BTC MAJOR 저항 TESTING에서 알트 AGAINST 롱이 AGAINST 유지(T74), SECONDARY SCOUT 0·BTC 지지 HELD 알트 반등만 예외(T69), 상위 TF 반대 구조 확정에 EXIT 0·러너 0·PYRAMID 0(T133), 라벨 변화만으로 강제 청산하지 않기, 입력 갭과 불확실 분리(T04), 같은 봉 반복 확증 방지(T06), 미래 평활값 차단, 충격과 추세의 동시 표현, 창 안 감축·보호 정상(T85), 펀딩 정산 종가에서 크기 불변(T86), 거시 수정치 미포함(T48), 주봉 지도 결손 심볼이 D1 이하로만 정렬 태그를 산출(T41).

---

## §5. 시나리오 북 4종과 트리거 레시피 (통합 매매 플레이북 v3)

> 정본 = 시나리오 엔진 v3.1 §A(시나리오 체계)·§D(카드 수명·충돌)·§E(진입 결정)와 부록 S-02·S-13·S-14·S-16·S-17. 원문은 `docs/research/2026-09-23-scenario-first-v3/`에 보존한다. 롱 기준으로 쓰고 숏은 미러다.
> 이 절의 수치는 모두 `# unverified initial`이다. 키·초기값·후보 격자의 정본은 §12 PARAM-00이며, 후보 격자는 R07-a 사전 등록 38설정 목록(S-17) 안에서만 쓴다.
> 기호: A_s = 카드 sTF(시나리오 TF, 1H|4H) 확정봉 ATR(Wilder 14). A_pin = 첫 체결 에피소드에 핀으로 고정한 A_s. [lo, hi] = sTF 뷰로 투영한 구역, mid = (lo + hi)/2. ε = max(tick, 0.25·A_s). a = APPROACH 시점의 접근 방향. 레벨 상태기계(LSM) 21행 L01~L21 = §3 OBS-05.

### SC-CORE · 카드 공통 계약

#### 공통 원칙
| 항목 | 규칙 |
|---|---|
| 카드 종류 결정 | APPROACH 시점의 접근 방향 a(= relative_position)로 짝을 정한다. a=ABOVE(위에서 접근, 지지 시험) → SB/SX. a=BELOW(아래에서 접근, 저항 시험) → RF/RB. `structural_role`은 ACCEPT→ROLE_FLIP에서만 바뀌는 이력 속성이며 카드 종류·T1·blocking 판정에 쓰지 않는다 |
| 구역 기하 | sTF 투영이다. 폭·ε·비상선 E를 모두 A_s로 잰다. 상위 TF의 의미는 등급·blocking·강도로만 전달한다(D-29) |
| 에피소드 | (level_id#sub, sTF)마다 `episode_id`를 둔다. TOUCH에서 시작하고 결과 전이(HELD·BREAK_FAIL·ACCEPT·LEAVE·TEST_TIMEOUT·EXPIRE)에서 끝난다. 다음 TOUCH, 또는 HELD 뒤 BEYOND 종가가 새 에피소드다. 에피소드 기하는 TOUCH부터 결과 전이까지 동결하고, 캠페인 핀 기하는 영구 동결한다 |
| 분기 | 2값: REJECTION(HELD ∨ 반대 돌파의 BREAK_FAIL) / ACCEPTANCE(ACCEPT) |
| 짝 | a=ABOVE: SB(REJECTION·LONG) ↔ SX(ACCEPTANCE·SHORT). a=BELOW: RF(REJECTION·SHORT) ↔ RB(ACCEPTANCE·LONG)(D-15) |
| 논지 | 캠페인의 논지 사망 ⇔ 첫 체결 에피소드의 **핀 기하**에서 짝 카드의 발화 사건이 확정됨. 반대편 CLOSE_BREAK 1봉은 RISK 상태다(증가 주문 취소, 신규 0, 보호 불변)(D-23) |
| 계좌 | 섀도우 one-way. 심볼당 열린 캠페인은 한 방향이다(D-27) |

#### 하위 변형(진입 경로)과 레시피 대응
| 카드 | 변형 | 레벨 경로 | SCOUT 자격 | CONFIRMATION 자격 | 레시피 | 허용 조건 |
|---|---|---|---|---|---|---|
| SB | SB-R 거부 | TESTING→HELD | 5m R(bar) ∨ 1m SWEEP_RECLAIM | HELD | PB04(레인지 하단)·S·L1·Turtle Soup | 전 정렬 |
| SB | SB-S 스프링 | BROKEN_PROV(하향)→BREAK_FAIL | BROKEN_PROV 중 5m 되찾기(종가 > lo) | BREAK_FAIL(종가 ≥ mid) | PB03 | 전 정렬 |
| SB | SB-F 전환 지지 첫 리테스트 | ROLE_FLIP 뒤 a=ABOVE 첫 에피소드 | SB-R과 같음 | HELD | T34 | 같은 level_id·같은 방향 캠페인이 열려 있으면 억제 |
| SX | SX-A 수용·리테스트 | BROKEN_PROV(하향)→ACCEPT | 15m CLOSE_BREAK 하향 + departure_ok 뒤 리테스트 띠에 매도 resting | ACCEPT | PB02·PB05(방어 HL 붕괴)·A6·C1·C2 | 전 정렬 |
| SX | SX-C 무리테스트 수용 | ACCEPT 뒤 되돌림 없음 | 없음 | taker 필요 | PB02 실험 | **기본 비활성(D-31)** |
| RB | RB-R 돌파 리테스트 | BROKEN_PROV(상향)→ACCEPT | 15m CLOSE_BREAK 상향 + departure_ok 뒤 리테스트 띠에 매수 resting | ACCEPT | PB02·B·BM2(증거)·C2·PB05 미러 | 전 정렬 |
| RB | RB-C 무리테스트 | ACCEPT 뒤 되돌림 없음 | 없음 | taker 필요 | PB02 실험 | **기본 비활성(D-31)** |
| RF | RF-R 거부 | TESTING→HELD | 5m R(bar) 미러 ∨ 1m SWEEP_RETURN | HELD | S 숏·PB04(레인지 상단) | 전 정렬 |
| RF | RF-U 업스러스트 | BROKEN_PROV(상향)→BREAK_FAIL | BROKEN_PROV 중 5m 복귀(종가 < hi) | BREAK_FAIL(종가 ≤ mid) | PB03 미러 | 전 정렬 |
| RF | RF-F 전환 저항 첫 리테스트 | ROLE_FLIP 뒤 a=BELOW 첫 에피소드 | RF-R과 같음 | HELD | — | 같은 level_id의 SX 캠페인이 열려 있으면 억제 |

PB01 PULLBACK_RESUME은 진입 카드가 아니다. CONVICTION(새 HL)과 §6 MGMT-03 PYRAMID ②의 사건 공급자다.

#### 생성 조건 (전부 충족)
| # | 조건 | 실패 시 |
|---|---|---|
| ① | 활성 레벨: LEVEL_APPROACH(또는 L02 TOUCH 소급) ∧ 현재가 아래/위 가장 가까운 앵커 적격 blocking 뷰(sTF별 ≤ 2 → 심볼당 카드 ≤ 4) | 카드 0(N1) |
| ② | T1 산출: T1 = 앵커 너머 진입 방향으로 가장 가까운 blocking 뷰. 거부형은 접근 기원 극점 밴드도 후보이며 둘 중 가까운 것을 쓴다. T1_near = 근접 경계(롱 T1.lo, 숏 T1.hi). T2 = T1 다음 blocking. 없으면 BLUE_SKY(가상 목표 = 앵커 먼 경계 ± 직전 sTF 확정 레그 높이) | — |
| ③ | 여지 게이트 통과(아래 「여지 게이트」). 기준가 = 첫 계획 단계의 허용 최악가 | 미생성. `ROOM_FAIL`·`COST_FAIL` 퍼널 기록(why-not) |
| ④ | 논지선 I·비상선 E 산출 가능 ∧ \|entry − E\| > \|entry − I\| + tick | `INCOMPLETE_PROFILE` 미생성(N11) |
| ⑤ | 필수 능력 READY(D1·4H·1H·15m·5m). 결손별 규칙은 아래 「창·결손에서의 진입」 | 신규 0 |
| ⑥ | 중복 가드: 키 (symbol, level_id, side, branch)의 열린 카드·캠페인 없음. 키는 sTF에 걸쳐 적용한다 | 미생성 |
| ⑦ | 정렬·rank 산출 완료: rank = §4 STATE-03 first-match 전함수(T75), 정렬 = §4 STATE-04 | 미생성 |
| ⑧ | 심볼 ∈ CORE 5(BTC·ETH·SOL·XRP·BNB) | `SYMBOL_NOT_ALLOWED` |

- 통과하면 짝 2장을 만들고 CREATED → ARMED로 둔다. 거시 창 안이면 카드는 만들고 주문만 보류한다.
- **가까운 blocking을 건너뛰지 않는다.** 여지가 작다는 이유로 가까운 MINOR를 건너뛰어 먼 MAJOR를 T1로 삼지 않는다. 건너뛸 수 있는 구역은 §3 OBS-04 blocking 판정표에서 `blocking=false`인 구역뿐이다. 가장 가까운 blocking T1까지 여지가 부족하면 카드 미생성이다(T63·I9).
- 인접(간격 0) 뷰가 T1이면 target ≤ 0이라 미생성이다. 적층 지도 안쪽에서는 거래하지 않는다(설계 의도). 밀도 측정은 「주력 범위」의 D-32 게이트가 맡는다.
- REVISED/REPLAN: 진입 띠와 T1 사이에 새 blocking 뷰가 확정되면, 카드는 `REVISED(T1 := 새 뷰)` 후 미체결 단계의 여지를 다시 검사하고(실패 → 그 단계 SKIPPED), 열린 캠페인은 `REPLAN`으로 관리 카드를 새 T1로 옮기며 보호선은 그대로 둔다(T66).
- `진입가 × 배수` 목표는 금지한다.

#### 카드 필드
`card_id · revision · symbol · scenario_tf(4H|1H) · level_id#sub · episode_id · approach_side(ABOVE|BELOW) · structural_role(이력 속성) · side · hypothesized_branch(REJECTION|ACCEPTANCE) · kind(SC-SB|SC-SX|SC-RB|SC-RF) · variant(SB-R|SB-S|SB-F|SX-A|SX-C|RB-R|RB-C|RF-R|RF-U|RF-F) · alignment(WITH|NEUTRAL|AGAINST) · map_bias_source(D1|W1|RANGE|TRANSITION) · rank(PRIMARY|SECONDARY) · approach_character(ORDERLY|PANIC|—) · evidence_score · calibrated_probability(optional, EVID-04 통과 전 null) · anchor_zone[lo,hi](sTF 뷰) · pinned_geometry · entry_stages[SCOUT|CONFIRMATION|CONVICTION] · invalidation{thesis_I, emergency_E} · targets[T1, T1_near, T2|BLUE_SKY] · net_room_r · allowed_recipes[] · supporting_evidence[] · conflicting_evidence[] · tags[] · ttl · created_at · revised_at`

- `hypothesized_branch`는 카드가 시험하는 미래 분기이지 사후 결과값이 아니다. 실제 결과는 LevelEvent·종결 outcome으로 따로 기장한다.
- `approach_character`는 TOUCH 직전 1m 15봉으로 산출하고 R05 전까지 기록만 한다. SCOUT를 막지 않는다.
- `evidence_score`는 EVID-04 통과 전 크기에 쓰지 않는다(I14).
- 관리 카드는 첫 단계 체결 때 만들고 캠페인이 소유한다. 모든 OPEN 캠페인은 관리 카드를 가진다(I10).
- 태그: `TF_CONFLICT`(최근 24 sTF봉 안에 다른 sTF에서 반대 분기가 TRIGGERED → rank := SECONDARY) · `EVENT_WINDOW`(예정 거시 발표 창, D-30) · `GAPPED`·`LATE`(결손·지연 봉) · `ROLE_UNCERTAIN`(L21).

#### 상태 3축과 카드 수명
상태는 한 문자열로 합치지 않고 3축으로 분리한다. ① **Level state** = §3 OBS-05 LSM(IDLE·APPROACHING·TESTING·HELD·BROKEN_PROV·…). ② **Scenario lifecycle** = `CREATED → ARMED → TRIGGERED → CLOSED | INVALIDATED | EXPIRED`(ARMED 중 `REVISED` 가능). ③ **Build state** = `UNBUILT → SCOUT_PENDING/FILLED → CONFIRMATION_PENDING/FILLED → CONVICTION_PENDING/FILLED`. SCOUT는 ARMED 중 선행 체결될 수 있으므로 `TRIGGERED → SCOUT` 순서를 강제하지 않는다.

**Revision**: `CREATED / REVISED(증거·목표·태그) / PROMOTED(§6 MGMT-06) / INVALIDATED / EXPIRED`를 사건으로 append-only 저장한다. 과거 revision을 덮어쓰지 않는다.

| 상태 | 사건 | 다음 | 효과 |
|---|---|---|---|
| — | 생성 조건 ①~⑧ 충족 | CREATED→ARMED | 짝 2장. 창 안이면 주문만 보류 |
| — | 게이트 실패 | 미생성 | `ROOM_FAIL`·`COST_FAIL` 퍼널 기록 |
| ARMED | 뷰 기하 변경(APPROACHING 중) | REVISED | 게이트 재실행. 실패하면 INVALIDATED(ROOM) |
| ARMED | 거부형: HELD ∨ 반대 BREAK_FAIL / 돌파형: ACCEPT | TRIGGERED | **미체결 SCOUT 취소**, CONFIRMATION 게시. 짝은 감시자로 남는다(T30·T68) |
| ARMED | 짝이 먼저 TRIGGERED ∧ 자기 체결 0 | INVALIDATED(PAIR) | 미체결 취소 |
| ARMED·TRIGGERED | 첫 단계 체결 | 캠페인 OPEN | **관리 카드 생성**. I·E·기하 핀 |
| ARMED(체결 0) | TTL(1H 24 · 4H 30 sTF봉) | EXPIRED | — |
| ARMED(체결 있음, 미TRIGGERED) | TTL | 다음 sTF 종가에 EXIT(`SCOUT_UNCONFIRMED`), 미체결 취소 | 유리한 이탈은 L06 DEPART가 TRIGGERED로 잡으므로 "확인 없는 보유" 상태가 없다(T59) |
| TRIGGERED | 미체결 단계 시간 상자 만료 | 해당 단계 SKIPPED | 재배분 0 |
| 임의 | 캠페인 CLOSED | CLOSED | — |

트리거와 무효화가 같은 봉이면 무효화가 우선한다(T11). 같은 틱 논지 EXIT와 미체결 증가 주문이 겹치면 증가 취소가 먼저이고 결정은 1개다(T99).

#### 논지 = 짝 발화 (캠페인 핀 기하)
| 진입 변형 | 체결 시 레벨 단계 | HARD_INVALIDATION 사건(핀 기하) | 논지선 I |
|---|---|---|---|
| SB-R·SB-S·SB-F | TESTING/HELD/BREAK_FAIL 뒤 | 하향 ACCEPT_against: BEYOND 종가 #1(RISK) + #2. 사이의 DEAD·FAR_HALF 종가는 계수 동결(dwell 3 초과면 BREAK_VOID → HOLD_CHECKPOINT) ∨ RETEST_REJECT(하향 이탈 확인 뒤 [lo − 0.15·A_s, lo] 리테스트, 종가 ≤ lo, REJECT 형태) | I = lo − ε |
| RB-R(ACCEPT 전 체결) | TESTING/BROKEN_PROV | sTF HELD(RF 발화) ∨ BREAK_FAIL(종가 ≤ mid) | 가장 먼 사망선 = lo − ε(ACCEPT 뒤 기준) |
| RB(ACCEPT 후) | 뒤집힌 지지 | 하향 ACCEPT_against(2봉) ∨ RETEST_REJECT | lo − ε |
| SX·RF | 미러 | 미러 | hi + ε |

- RISK 뒤 BREAK_FAIL(종가 ≥ mid)이면 RISK를 해제하고 보유를 유지한다. SB에서는 이것이 스프링 CONFIRMATION 자격이다(T50).
- 1봉 사망안은 절제 ⑧, 돌파형 mid 1종가안은 절제 ⑨로 비교한다(D-23).
- 원 논지가 사망한 캠페인을 반대 논지로 이름만 바꿔 살리지 않는다. 반대 방향은 새 카드·새 캠페인이다.

#### 심볼 안 충돌 해소
| 상황 | 규칙 |
|---|---|
| 계좌 모드 | one-way(net) 고정(D-27) |
| 열린 캠페인 + 반대 방향 카드 TRIGGERED | DENY `OPPOSITE_CAMPAIGN_OPEN`(카드는 기록만, T70) |
| 캠페인을 끝낸 LevelEvent로 반대 진입 | 금지. 다음 사건(새 에피소드의 RETEST_REJECT 등)부터(T52) |
| 열린 캠페인의 T1 구역에 진입 카드 | 억제(그 구역은 관리 카드가 소유). PYRAMID ①과 진입 RB가 겹치면 PYRAMID만(T71) |
| 같은 level_id·같은 방향, 다른 sTF | 캠페인 1개. 기존 캠페인 우선, 같은 봉에서 동시면 4H. 늦은 카드는 `HTF_CONFIRMS/LTF_CONFIRMS` 증거로 흡수(R 추가 0, T72) |
| 같은 level_id, ROLE_FLIP 뒤 같은 방향 거부형(SB-F/RF-F) | 돌파형 캠페인이 열려 있으면 억제. 사건은 그 캠페인의 증거로 기록(R 0) |
| 다른 level_id·같은 방향 | 허용. 캠페인·레이어 원장 분리. 합산 비상선 손실 Σq·\|avg − E_rt\|(R 단위)를 표시만 한다(D-8 측정만) |
| 위·아래 레벨 동시 ARMED(4장) | 먼저 첫 체결된 방향이 심볼을 점유. 반대는 DENY |
| 중복 키 | (symbol, level_id, side, branch). sTF에 걸쳐 적용 |

#### 5심볼 동시 신호 배분
- 결정적 키 `admission_key = (rank 주>부, alignment WITH>NEUTRAL>AGAINST, net_room_r 내림차순, sTF 4H>1H, symbol BTC·ETH·SOL·XRP·BNB, card_id)`. 키 산출은 `crypto-scenario::arbitrate`(순수 함수)가 한다.
- 배분 수행은 `crypto-campaign::approval`의 `allocate`다. 공동 feasibility(증거금 물리 한도·청산가 합산, 아래 「청산 실행 가능성」) 아래에서 키 순서로 탐욕 배분한다.
- 탈락은 `CAPACITY_RANKED_OUT{순위, 잔여 증거금}`으로 기록한다. 수량을 줄여서 통과시키지 않는다(RISK-02). 매 재생 같은 결과여야 한다(T73).

#### 재진입과 TTL
| 직전 종결 | 같은 level·같은 방향 | 반대 방향 |
|---|---|---|
| HARD_INVALIDATION·EMERGENCY | 같은 에피소드 금지, 새 에피소드의 새 카드만 | 같은 사건 금지, 다음 사건부터 |
| 익절·구조선·HOLD_CHECKPOINT·SCOUT_UNCONFIRMED | 새 TOUCH 에피소드면 허용 | 허용(새 사건) |
| 쿨다운 | 없음(새 확정봉 = 새 사건) | 없음 |

- TTL = 1H 카드 24봉, 4H 카드 30봉. sTF 봉 마감 시각으로 센다(결손 봉 포함). 만료는 대기 카드의 소멸이지 보유 캠페인의 청산이 아니다(체결 있음·미TRIGGERED 예외는 위 수명표).
- 만료 뒤에도 레벨이 APPROACHING/TESTING이면 새 TOUCH에서 새 card_id를 만든다(consume_key = touch_id, T60).
- SCOUT 무장은 (card_id, episode_id)당 1회다. 취소되면 그 에피소드의 SCOUT는 끝나고 CONFIRMATION만 남는다.

#### 진입 단계 × 카드 (post-only. 롱 가격, 숏은 미러)
| 단계 | 카드 | 자격 사건 | 주문 가격 | 시간 상자 | 취소 조건 |
|---|---|---|---|---|---|
| SCOUT 40%(PRIMARY만) | SB | TESTING ∧ (5m R(bar) ∨ 1m SWEEP_RECLAIM: 1m low < lo 뒤 1m 5봉 안에 종가 > lo). SB-S는 BROKEN_PROV 중 5m 종가 > lo | `min(best_bid, hi + 0.15·A_s, p*)` 페그 | 트리거 5m 3봉 | sTF RISK · 짝 TRIGGERED · TTL · 창 · kill · mark가 E 관통 |
| SCOUT | RB | sTF ∈ {TESTING, BROKEN_PROV↑} ∧ 15m 종가 ≥ hi + ε_trig ∧ departure_ok | `min(best_bid, hi + 0.15·A_s, p*)`(리테스트 띠) | TRIGGERED·BREAK_FAIL·TTL까지 | 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD · 창 · kill |
| SCOUT | RF / SX | RF: 5m REJECT 미러 ∨ 1m SWEEP_RETURN(1m high > hi 뒤 5봉 안에 종가 < hi). RF-U는 BROKEN_PROV 중 5m 종가 < hi. SX: RB 미러 | `max(best_ask, lo − 0.15·A_s, p*_short)` | 같음 | 미러 |
| CONFIRMATION 35% | SB·RF | TRIGGERED(HELD ∨ 반대 BREAK_FAIL) | SCOUT와 같은 페그 | 1 sTF봉 | 위 + 단계 여지 재검사 실패 |
| CONFIRMATION | RB·SX | TRIGGERED(ACCEPT) | `min(best_bid, hi + 0.15·A_s, p*)`(뒤집힌 구역 띠) | 1 sTF봉 | 같음 |
| CONVICTION 25% | 전부 | TRIGGERED ∧ **sTF 새 HL(k_trail = 2) 확정 > I** ∧ 현재가가 사전 등록 build zone [hi, hi + 0.5·A_s] 안 | `min(best_bid, build_zone_hi, p*)` | 1 sTF봉 | 위 + RISK |

- ε_trig = 0.25·ATR_15m. departure_ok = 돌파 뒤 확정 1m 봉 3개가 연속으로 리테스트 띠 위에 완전히 있음(1m 결손이면 5m 1개, 태그).
- 단계 비율 40/35/25는 계획 1R(R0_plan)의 위험 배분이다(D-18). 각 단계는 별도 `CapitalRequest`이며 **실제 지정가로 여지 게이트를 다시 돌린다.** 실패하면 그 단계는 SKIPPED다(가격 조정·재배분 없음, T67).
- SECONDARY 카드는 SCOUT를 뺀다. 미사용 40%는 재배분하지 않는다. 예외는 하나다: 같은 sTF에서 BTC가 MAJOR 지지 HELD를 확정하면 rank SECONDARY인 알트 SB 카드에 SCOUT를 허용한다(PIT: BTC LevelEvent.available_at ≤ 알트 decision_at, T69).
- T33 금지 범위 = 시장가 추격·돌파 봉 종가 추격. 리테스트 띠의 passive 지정가는 sTF TESTING·BROKEN_PROV 중에도 허용한다.
- RB/SX SCOUT는 "15m CLOSE_BREAK + departure_ok 뒤 띠에 resting"이다. "15m RETEST_HOLD 확인 뒤 게시"안은 절제 ⑩의 한 변형으로 비교한다.
- 단계 체결마다 보호 의무가 생기고 합산 위험을 재승인한다(§8 RISK-00).

#### 논지선 I와 비상선 E
```
I_long  = lo − ε (핀 기하),   I_short = hi + ε
E_long  = min(I_long, sweep_low_since_TOUCH)  − max(m·A_pin, tick),   m = mgmt.emergency_m = 0.5
E_short = max(I_short, sweep_high_since_TOUCH) + max(m·A_pin, tick)
산출 시점 = 단계 주문 게시 시점.
게시~체결 사이 스윕이 E 산출값보다 깊어지면 cancel/replace로 E·q 재산출 + 게이트 재실행(실패 → 취소)(T97).
mark가 E를 관통하면 미체결 주문 취소. 첫 체결 시 E 동결, 이후 enforce_no_retreat(position/stops.py:27)로 조이기만 한다.
불변: |entry − E| > |entry − I| + tick. 위반 = INCOMPLETE_PROFILE (I5)
```
- 카드 4종의 비상선은 이 식 하나로 정한다. 보유 중 보호 2선(S_close·E_rt)의 ratchet은 §6 MGMT-05가 정한다.

#### 사이징 — 최악 손실 = 비상선 기준 1R
```
u(P)     = |P − E| + slip + f_m·P + f_t·E                   // 진입 maker, 비상 청산 taker
slip     = max(spread_p95, 0.5·ATR_1m);  1m 결손: 0.2·ATR_5m
R0_plan  = r_fraction(1%) × Equity_snapshot(첫 CapitalRequest) × m_align{WITH 1.0, NEUTRAL 0.7, AGAINST 0.5} × m_rank{PRIMARY 1.0, SECONDARY 0.7}
           // 캠페인 내내 불변. 곱 하한·클램프 없음
q_stage  = floor_step( R0_plan × s_stage / u(P_stage) ),   s = 0.40 / 0.35 / 0.25
R_filled = Σ_체결 q_i · u_i  ≤ R0_plan                       // PYRAMID 한도의 기준. 미체결 BUILD 예산 이월 금지
최소수량·MIN_NOTIONAL(BTC 50·ETH 20 USDT, §21-3) 미달 → 그 레그 폐기(올려 맞추지 않음, T96)
복기 기록: R_E(u 분모)와 R_I(|P − I| 분모) 둘 다
```
- **1R 보장**: 모든 체결분이 E에서 taker로 청산돼도 손실 = Σ q_i·u_i ≤ R0_plan이다. 분모가 E 기준이므로 2봉 사망 규칙(D-23)의 손실도 계획 1R 안에 묶인다. PYRAMID 뒤에도 캠페인 합산 비상선 손실 ≤ R0_plan이다(§6 MGMT-03, I7).
- 1R 초과는 갭·급변으로 E 너머에서 체결된 경우뿐이며 `PROTECTION_SLIPPAGE_EXCESS`로 기록한다(T46).
- 크기 배수는 m_align·m_rank 둘뿐이다. 이벤트 창 크기 배수는 없다(창 안 위험 증가 자체가 0, D-30).
- SCOUT만 체결된 뒤 손절이면 −R_filled로 기록하고 R0_plan 분모를 병기한다(T102). `R0_plan = 1R × m`, `R_filled = Σq(|P − E| + slip + 수수료) ≤ R0_plan`(T36).
- Equity_snapshot 정의·레버리지는 아래 「청산 실행 가능성」 표를 따른다.

#### 여지 게이트와 room-limit 가격 p*
```
target(P)     = |T1_near − P|
cost(P)       = f_m·P + f_t·T1_near + slip + fund_rate·P
fund_rate     = max(0, f_pay_est) × H_exp / 8h
                H_exp = cost.expected_hold_bars(1H 12 · 4H 18) × sTF 시간; 추정 없음 → 방향 무관 0.01%/8h 지불 가정(ESTIMATED)
net_room_r(P) = (target − cost) / u(P)
통과 ⇔ net_room_r ≥ room_min_r[align] (WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2)  ∧  target ≥ 3·cost
p*_long  = [T1_near(1 − f_t) − slip + r·(E(1 − f_t) − slip)] / [1 + f_m + fund_rate + r(1 + f_m)]
p*_short = [T1_near(1 + f_t) + slip + r·(E(1 + f_t) + slip)] / [1 − f_m − fund_rate + r(1 − f_m)]
           (r = room_min_r[align])
3·cost 하한(롱): p ≤ [T1_near(1 − 3f_t) − 3·slip] / (1 + 3f_m + 3·fund_rate)
모든 진입·추가 주문가 ≤ min(cap, p*) (롱) / ≥ max(floor, p*_short) (숏)   — I17
```
- 수수료 = `app/fees.py:57~58`의 taker 0.0005 / maker 0.0002.
- 비용은 한 번만 센다. 진입 수수료는 손실 쪽(u)과 이익 쪽(cost)에 각각 한 번씩 들어가는 것이 정확한 회계다.
- p*는 가격에 비례하는 수수료·펀딩을 포함한 정확한 선형해다. p* ±1틱에서 통과·실패가 정확히 갈려야 한다(T98).
- 게이트는 가격만 쓰므로 Equity가 필요 없다. 그래서 `emergency_line`·`u_cost`·`entry_cost`·`room_gate`·`room_limit_price`는 `crypto-scenario::risk_geometry`가 소유한다. 호출자 = scenario::book(CREATED/REVISED/단계 재검사)·campaign::sizing(import)(S-02).
- 펀딩은 비용 항으로만 넣는다. 펀딩 정산 시각은 진입 창이 아니다(T86).

**손익분기 적중률** p_be = L/(L + W). W = net_room_r, L = 평균 손실(R_E 단위):

| W | L = 1.0(전부 E) | L = 0.75(2봉 사망 평균 가정) |
|---|---|---|
| 0.6 | 62.5% | 55.6% |
| 0.8 | 55.6% | 48.4% |
| 1.0 | 50.0% | 42.9% |
| 1.2 | 45.5% | 38.5% |
| 1.6 | 38.5% | 31.9% |

게이트는 W의 하한만 보장하는 필요조건이다. 러너 기여는 넣지 않았다. 실측 PB01 승률 30.98% 기준으로는 러너 없이 어떤 문턱도 손익분기가 아니다. 실제 p·L̄·러너 기여는 1급 지표(§10 EVID-00)로 측정한다.

#### 지정가 정책과 체결 모형
| 항목 | 규칙 |
|---|---|
| 게시 | post-only. 시간 상자 안에서 최우선 호가에 페그로 재호가하되 상한은 min(cap, p*). cap = 경계 + 0.15·A_s(`exec.peg_cap`). post-only 거절이면 다음 틱에 재페그 |
| TRIGGERED | 미체결 SCOUT 취소 → CONFIRMATION만 게시(같은 가격에 75% 적층 방지, T68) |
| 스윕 심화 | 위 「논지선 I와 비상선 E」의 cancel/replace |
| 체결 3-arm | TOB(가격 도달) · trade-through(가격을 관통해야 체결, **보수 arm**) · 큐 모형(aggTrades READY 구간만) |
| taker 진입 | 기본 0(D-31). EXEC-02 maker 체결확률이 "측정됨"인 셀의 실험 arm에서만 후보 |
| EXIT 내부 순서 | 증가 주문 취소 → reduce-only 청산 → 보호 재무장(§9 EXEC-04) |
| 가격 배치 비교 | 절제 ⑩: 경계 페그 0.15 / 0.35 / 0.5 / 하반부 / RETEST_HOLD 확인 뒤 게시 |

#### 청산 실행 가능성·레버리지·증거금
- 조건: `|P̄ − liq(Σq, P̄, margin, MMR, cum)| ≥ |P̄ − E_rt| + stress_slip + 0.5·A_s`. 위반이면 DENY `LIQ_BEFORE_EMERGENCY`(T84).
- 레이어를 추가할 때와 같은 심볼의 다른 캠페인까지 합산해 다시 검사한다. `isolated_stop_leverage_cap`의 planned stop 인자는 E다.
- `size_stage`·`liq_feasible`·`leverage_rule`은 `crypto-campaign::{sizing, feasibility}`가 소유한다(S-02). 세부 집행은 §8 RISK-05.

| 키 | 값 | 근거 |
|---|---|---|
| `risk.margin_mode` | ISOLATED | `venue_bracket.py` docstring "margin_mode is fixed isolated" |
| `account.shadow_equity_init` | 10,000 USDT(대표님 변경 가능) | `storage/effect_store.py:976` |
| `account.equity_basis` | `Equity_snapshot = init + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현@mark 1m)`. 미실현 이익은 제외, 미실현 손실은 반영(T132) | 부록 S-13 |
| `risk.max_leverage` | 10 | `risk/models.py:60` |
| `risk.leverage_rule` | `L* = min(max_leverage, isolated_stop_leverage_cap(stop = E_rt, buffer = stress_slip + 0.5·A_s))`. 청산가가 E보다 바깥에 남는 **최고** 레버리지. `L* < 1` → DENY `LIQ_BEFORE_EMERGENCY`. PYRAMID 때 합산 포지션으로 재산출(T131) | `risk/liquidation.py:66` |
| 청산가 | 롱 `(q·P̄ − m)/(q(1 − mmr))`, 숏 `(m + q·P̄)/(q(1 + mmr))`, `m = q·P̄/L*` | `risk/liquidation.py:28-29` |
| 증거금 물리 한도 | `Σ isolated margin + Σ 예상 수수료 ≤ Equity_snapshot`. 위반 → allocate `CAPACITY_RANKED_OUT` | 부록 S-02·S-13 |
| `risk.max_total_margin_fraction` | D-8 A군 정책 플래그(기본 off, 측정만) | D-8 |
| MMR 표 `mmr_table.v1` | BTC 0.004 · ETH 0.005 · SOL 0.010 · XRP 0.006 · BNB 0.010 · cum = 0 · 단일 티어(provenance C_MODELLED, 버전된 정적 config). 심볼 명목 > `venue.max_notional_usdt` → DENY(티어 미상) | `venue_bracket.py` `_MEASURED_MMR_BY_SYMBOL`·`_CONSERVATIVE_FALLBACK_MMR = 0.01`(BNB, A4) |

#### 창·결손에서의 진입
- 거시 창 = 예정 거시 발표만이다: CPI·NFP·PCE −5/+15분, FOMC −15/+30분(D-30). 창 안에서는 SCOUT·CONFIRMATION·CONVICTION·PYRAMID 모두 0이다. 창이 시작되면 걸려 있던 증가 주문을 취소한다. 창은 감축·보호를 막지 않는다(I12).
- 창 안에서 생긴 자격 사건은 소비하지 않는다. 창 종료 뒤 첫 sTF 종가에서 다시 평가하고, 시간 상자는 그때부터 센다.
- 복구 시 소급 진입은 0이다. 재기동 중 경과한 SCOUT 시간 상자는 소급하지 않는다(I15·T93).

| 능력 | 상태 | 카드·진입 규칙 |
|---|---|---|
| D1 | MISSING/STALE | 해당 심볼 NOT_READY, 신규 0 |
| sTF 봉 | GAPPED | L20 전이 보류. TTL은 시각 기준으로 진행, 신규 단계 0(T94) |
| 15m/5m | GAPPED | SCOUT·RB 리테스트 트리거 불가 → CONFIRMATION부터 |
| 1m | MISSING | TOUCH 시각 = 5m 마감. SCOUT = 5m 사건만(1m SWEEP_RECLAIM 불가). CONVICTION은 정상 평가(S-16) |
| BOOK | MISSING | 페그 없이 경계 고정가(롱 `min(hi + 0.15·A_s, p*)`, 숏 `max(lo − 0.15·A_s, p*_short)`). 체결 arm = TOB·trade-through만(큐 arm 불가). 1m SWEEP_RECLAIM SCOUT는 허용. CONVICTION은 정상 평가(S-16·T136) |
| MARK | STALE | feasibility 불가 → CapitalRequest 거절 |
| FUNDING | MISSING | 비용식 펀딩 = 방향 무관 0.01%/8h 지불 가정(`ESTIMATED`) |
| 거시 달력 | 파일 없음 | 부팅 실패(`INCOMPLETE_PROFILE`) |
| TEXT/LLM | FALLBACK | 입력 instrument_ids ∩ CORE에 한해 `llm.fallback_block_s`(1800초) 동안 SCOUT·신규 카드 보류(T106) |
| kill inbox | 판독 불가 | 신규 0(fail-closed). 보호·축소 허용 |

결손은 태그일 뿐 0·NEUTRAL이 아니다(I13). kill 2종(KILL_ENTRIES·KILL_FLATTEN)은 모두 신규 진입 0이며 세부는 §8 RISK-06.

#### 하지 않는 매매 (명시적 비대상)
| # | 하지 않는 것 | 기계 규칙 |
|---|---|---|
| N1 | 레벨 사이 공중 진입 | 활성 구역이 없으면 카드 0 |
| N2 | 돌파 봉 종가 추격, 시장가 추격 | 체결은 리테스트 띠의 post-only뿐. RB-C/SX-C 비활성(T33) |
| N3 | 여지 미달 자리 | 가장 가까운 blocking T1에서 게이트 실패 → 미생성. 먼 레벨로 건너뛰지 않음 |
| N4 | 물타기, 스윕 극점 너머 추가 | 추가는 사전 등록 build zone 안에서만. mark가 E 관통 → 주문 취소 |
| N5 | 같은 사건 역전 | 캠페인을 끝낸 LevelEvent로 반대 진입 0. 다음 사건부터 |
| N6 | 열린 캠페인과 반대 방향 | DENY `OPPOSITE_CAMPAIGN_OPEN` |
| N7 | sTF 미만 구역을 앵커로 삼기 | 15m/5m/1m 구역은 트리거 전용(§3 OBS-03) |
| N8 | 거시 창 안의 위험 증가 | SCOUT·CONFIRMATION·CONVICTION·PYRAMID 0(D-30) |
| N9 | 펀딩·LLM 단독 방향 매매 | §18-2·§19 |
| N10 | CORE 5 밖 심볼 | `SYMBOL_NOT_ALLOWED`(T45) |
| N11 | E·I 산출 불가 | `INCOMPLETE_PROFILE` → 미생성 |
| N12 | 스캘핑, 헤지 | D-3, LAB-R01/R08(D-27) |
| N13 | SECONDARY 카드 SCOUT | 스테이지 스킵(재배분 0). 예외는 BTC MAJOR 지지 HELD 알트 SB뿐 |
| N14 | 최소수량 미달을 올려 맞추기 | 레그 폐기(RISK-02) |

### SC-SB · 지지 반등 LONG (거부형)
| 항목 | 규칙 |
|---|---|
| 접근·짝 | a=ABOVE(위에서 접근, 지지 시험) · 분기 REJECTION · 짝 = SC-SX |
| 레벨 전이(TRIGGERED) | `TESTING → HELD`(L06: 종가 NEAR_OUT ∧ (REJECT ∨ SWEEP_RECLAIM ∨ DEPART)) ∨ `BROKEN_PROV(하향) → BREAK_FAIL`(스프링, 종가 ≥ mid, L14) |
| 변형 | SB-R 거부 · SB-S 스프링 · SB-F 전환 지지 첫 리테스트 |
| 뒷받침 상황(레시피) | SB-R: PB04(레인지 하단)·S·L1·Turtle Soup · SB-S: PB03(Spring) · CONVICTION·PYRAMID ②: PB01 |
| 보조 증거 | 호가 흡수·재적재, CVD/OFI 반전, 테이커 매수 우위, 펀딩 음수 극단·군중 숏 쏠림(RF3·RF4·RF6 = 증거 제공자), OI 감소 후 안정(롱 청산 소진) |
| SCOUT 40%(PRIMARY) | SB-R: TESTING ∧ (5m R(bar) ∨ 1m SWEEP_RECLAIM) · SB-S: BROKEN_PROV 중 5m 종가 > lo → `min(best_bid, hi + 0.15·A_s, p*)` 페그, 시간 상자 5m 3봉 |
| CONFIRMATION 35% | TRIGGERED(HELD ∨ BREAK_FAIL) → SCOUT와 같은 페그, 1 sTF봉 |
| CONVICTION 25% | sTF 새 HL(k_trail) 확정 > I ∧ 현재가 ∈ [hi, hi + 0.5·A_s] → `min(best_bid, build_zone_hi, p*)`, 1 sTF봉 |
| 무효화(논지 사망 = SX 발화) | 하향 ACCEPT_against: BEYOND 종가 #1(RISK) + #2(사이 DEAD·FAR_HALF 종가는 계수 동결, 3봉까지) ∨ RETEST_REJECT. RISK 뒤 종가 ≥ mid면 RISK 해제(T50) |
| 논지선·비상선 | I = lo − ε · E = min(I, sweep_low_since_TOUCH) − max(0.5·A_pin, tick) |
| 목표 | T1 = 앵커 위 가장 가까운 blocking 뷰의 근접 경계(T1.lo). 접근 기원 극점 밴드가 더 가까우면 그것(T64). T2 = 그다음 blocking |
| 정렬별 | WITH: TACTICAL 40 / 러너 60, 크기 ×1.0, PYRAMID 적격(§6 MGMT-03) · NEUTRAL: 60 / 40, ×0.7, PYRAMID는 PROMOTE 뒤에만 · AGAINST(지도 하락 중 반등): T1 전량 resting, 러너 0, ×0.5, PROMOTE 불가, PYRAMID 0 |
| 금지 | 한 틱 터치만으로 진입, 구역 아래 "더 싼 지지" 추가, 스윕 극점 너머 추가(N4), 하락했다는 이유의 구축, 같은 사건 역전(N5) |

### SC-SX · 지지 이탈 SHORT (돌파수용형 · SC-RB의 미러)
| 항목 | 규칙 |
|---|---|
| 접근·짝 | a=ABOVE(위에서 접근, 지지 시험) · 분기 ACCEPTANCE · 짝 = SC-SB |
| 레벨 전이(TRIGGERED) | `BROKEN_PROV(하향) → ACCEPT`(BEYOND 종가 2개 ∨ RETEST_REJECT) → ROLE_FLIP |
| 변형 | SX-A 수용·리테스트 · SX-C 무리테스트(기본 비활성, D-31) |
| 뒷받침 상황 | PB02 미러(CLOSE_BREAK → ACCEPT → 아래에서 RETEST_REJECT) · PB05(방어 HL 붕괴 → 반대 수용 → 리테스트: A6·C1 넥라인·C2 플래그 이탈) |
| 보조 증거 | 테이커 매도 우위, OI 증가 ∧ 가격 하락(신규 숏 유입), 롱 강제청산 프린트, 리테스트에서 흡수 부재 |
| SCOUT 40%(PRIMARY) | sTF ∈ {TESTING, BROKEN_PROV↓} ∧ 15m 종가 ≤ lo − ε_trig ∧ departure_ok(미러) → 리테스트 띠 `max(best_ask, lo − 0.15·A_s, p*_short)` resting, TRIGGERED·BREAK_FAIL·TTL까지. 취소: 15m 종가 ≥ mid · sTF BREAK_FAIL/HELD · 창 · kill |
| CONFIRMATION 35% | TRIGGERED(ACCEPT) → 뒤집힌 저항 띠 `max(best_ask, lo − 0.15·A_s, p*_short)`, 1 sTF봉 |
| CONVICTION 25% | sTF 새 LH(k_trail) 확정 < I ∧ 현재가 ∈ [lo − 0.5·A_s, lo] → `max(best_ask, build_zone_lo, p*_short)`, 1 sTF봉 |
| 무효화(논지 사망 = SB 발화) | ACCEPT 전: HELD ∨ BREAK_FAIL(종가 ≥ mid). ACCEPT 후: 뒤집힌 저항의 상향 ACCEPT_against 2봉 ∨ RETEST_HOLD |
| 논지선·비상선 | I = hi + ε(가장 먼 사망선) · E = max(I, sweep_high_since_TOUCH) + max(0.5·A_pin, tick) |
| 목표 | T1 = 앵커 아래 가장 가까운 blocking 뷰의 근접 경계(T1.hi). T2 = 그다음. 없으면 BLUE_SKY(측정 이동) |
| 정렬별 | WITH(지도 하락): TACTICAL 40 / 러너 60, ×1.0 · NEUTRAL: 60 / 40, ×0.7 · AGAINST(지도 상승 중 이탈): T1 전량 resting, 러너 0, ×0.5, PROMOTE 불가 |
| 금지 | 이탈 봉 종가·시장가 추격(T33), 구역 재진입 뒤 버티기, 이탈했다는 이유의 추가 |

### SC-RB · 저항 돌파 LONG (돌파수용형)
| 항목 | 규칙 |
|---|---|
| 접근·짝 | a=BELOW(아래에서 접근, 저항 시험) · 분기 ACCEPTANCE · 짝 = SC-RF |
| 레벨 전이(TRIGGERED) | `BROKEN_PROV(상향) → ACCEPT`(BEYOND 종가 2개, 돌파 봉 = #1 ∨ RETEST_HOLD) → ROLE_FLIP |
| 변형 | RB-R 돌파 리테스트 · RB-C 무리테스트(기본 비활성, D-31) |
| 뒷받침 상황 | PB02 수축 후 돌파·수용·리테스트(B·BM2 스퀴즈 = 증거·C2) · Break & Protect(돌파 후 호가 재적재) · PB05 미러(하락 방어 LH 붕괴 → 상승 전환 정착) |
| 보조 증거 | 돌파 봉 거래량·테이커 매수, OI 증가 ∧ 가격 상승(신규 롱), 숏 청산 프린트, 리테스트 흡수 |
| SCOUT 40%(PRIMARY) | sTF ∈ {TESTING, BROKEN_PROV↑} ∧ 15m 종가 ≥ hi + ε_trig ∧ departure_ok → 리테스트 띠 `min(best_bid, hi + 0.15·A_s, p*)` resting, TRIGGERED·BREAK_FAIL·TTL까지. 취소: 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD · 창 · kill |
| CONFIRMATION 35% | TRIGGERED(ACCEPT) → 뒤집힌 지지 띠 `min(best_bid, hi + 0.15·A_s, p*)`, 1 sTF봉 |
| CONVICTION 25% | sTF 새 HL(k_trail) 확정 > I ∧ 현재가 ∈ [hi, hi + 0.5·A_s] → `min(best_bid, build_zone_hi, p*)`, 1 sTF봉 |
| 무효화(논지 사망 = RF 발화) | ACCEPT 전: sTF HELD ∨ BREAK_FAIL(종가 ≤ mid). ACCEPT 후: 뒤집힌 지지의 하향 ACCEPT_against 2봉 ∨ RETEST_REJECT. TESTING 중 체결된 SCOUT도 sTF HELD면 EXIT(T108) |
| 논지선·비상선 | I = lo − ε(가장 먼 사망선, ACCEPT 뒤 기준) · E = min(I, sweep_low_since_TOUCH) − max(0.5·A_pin, tick) |
| 목표 | T1 = 앵커 위 가장 가까운 blocking 뷰의 근접 경계(T1.lo). 없으면 BLUE_SKY(가상 목표 = 앵커 먼 경계 + 직전 sTF 확정 레그 높이) + 러너 k_trail 트레일 |
| 정렬별 | WITH: TACTICAL 40 / 러너 60, ×1.0, PYRAMID ①② 적격 · NEUTRAL: 60 / 40, ×0.7, PYRAMID는 PROMOTE 뒤에만 · AGAINST(지도 하락 중 돌파): T1 전량 resting, 러너 0, ×0.5, PROMOTE 불가 |
| 금지 | 돌파 봉 종가·시장가 추격(T33), EXHAUSTED 상태 PYRAMID(§6 MGMT-03 적격 ¬EXHAUSTED), 열린 캠페인 T1 구역의 진입 RB(PYRAMID ①만, T71), 깊은 반대 방향 구축 |

### SC-RF · 저항 돌파 실패 / 거부 SHORT (거부형 · SC-SB의 미러)
| 항목 | 규칙 |
|---|---|
| 접근·짝 | a=BELOW(아래에서 접근, 저항 시험) · 분기 REJECTION · 짝 = SC-RB |
| 레벨 전이(TRIGGERED) | `TESTING → HELD`(L06 미러: 종가 NEAR_OUT ∧ (REJECT ∨ SWEEP_RETURN ∨ DEPART)) ∨ `BROKEN_PROV(상향) → BREAK_FAIL`(업스러스트, 종가 ≤ mid) |
| 변형 | RF-R 거부 · RF-U 업스러스트 · RF-F 전환 저항 첫 리테스트 |
| 뒷받침 상황 | RF-R: S 숏·PB04(레인지 상단)·REJECT 캔들 · RF-U: PB03 미러(Upthrust·위꼬리 스윕 후 복귀) · CONVICTION·PYRAMID ②: PB01 미러 |
| 보조 증거 | 펀딩 양수 극단·군중 롱 쏠림(RF3·RF4·RF6), OI 급증 뒤 가격 정체, 상단 흡수, 테이커 매수 소진 |
| SCOUT 40%(PRIMARY) | RF-R: TESTING ∧ (5m REJECT 미러 ∨ 1m SWEEP_RETURN: 1m high > hi 뒤 1m 5봉 안에 종가 < hi) · RF-U: BROKEN_PROV 중 5m 종가 < hi → `max(best_ask, lo − 0.15·A_s, p*_short)` 페그, 시간 상자 5m 3봉 |
| CONFIRMATION 35% | TRIGGERED(HELD ∨ BREAK_FAIL) → SCOUT와 같은 페그, 1 sTF봉 |
| CONVICTION 25% | sTF 새 LH(k_trail) 확정 < I ∧ 현재가 ∈ [lo − 0.5·A_s, lo] → `max(best_ask, build_zone_lo, p*_short)`, 1 sTF봉 |
| 무효화(논지 사망 = RB 발화) | 상향 ACCEPT_against 2봉 ∨ RETEST_HOLD. 1봉 BEYOND = RISK, 다음 종가 ≤ mid면 RISK 해제 |
| 논지선·비상선 | I = hi + ε · E = max(I, sweep_high_since_TOUCH) + max(0.5·A_pin, tick) |
| 목표 | T1 = 앵커 아래 가장 가까운 blocking 뷰의 근접 경계(T1.hi). 접근 기원 극점 밴드가 더 가까우면 그것. T2 = 그다음 |
| 정렬별 | WITH(지도 하락): TACTICAL 40 / 러너 60, ×1.0 · NEUTRAL: 60 / 40, ×0.7 · AGAINST(지도 상승 중 거부): T1 전량 resting, 러너 0, ×0.5, PROMOTE 불가 |
| 추세 끝물 | UP ∧ HEALTHY ∧ (EXHAUSTED ∨ LATE ∧ near_major)이면 RF = 주, SB·RB = 부(§4 STATE-03 rank 4행). 끝물 롱 차단은 rank와 여지 게이트가 맡는다 |
| 금지 | 윅 하나로 거부 확정, 구역 위 "더 비싼 저항" 추가, 스윕 극점 너머 추가 |

### PB-CORE · 레시피 공통 계약 (모든 플레이북 = 레시피 패밀리의 공통 계약)
하나의 레시피 문서에는 다음 항목이 함께 있어야 한다. 빈칸을 다른 페이지의 암묵적 기본값으로 채우지 않는다.

| 항목 | 반드시 답할 질문 |
|---|---|
| 경제적 가설 | 왜 이 레벨 상태·사건에서 비용을 넘는 보상을 기대하는가? 무엇이 반박하는가? |
| 지원 범위 | 어느 카드 종류(SC-SB/SX/RB/RF)·변형(SB-R 등)·시나리오 TF·정렬·자료 요구에서 쓰이는가? |
| 셋업 | 어떤 레벨 상태와 선행 사건이 있어야 이 레시피를 검토할 수 있는가? |
| 시나리오 | 앵커 구역·접근 방향·짝·분기·논지선 I·비상선 E·T1/T2·여지·TTL은 카드가 준다 — 레시피가 따로 만들지 않는다 |
| 1차·2차·3차 | SCOUT/CONFIRMATION/CONVICTION 중 어느 단계에 어떤 트리거 사건을 공급하는가? 가격·시간 상자·취소 조건은 SC-CORE 단계표를 따르고 레시피가 바꾸지 않는다. 어느 단계를 생략하는가? |
| 불타기 | ① T ACCEPT 뒤 뒤집힌 구역 리테스트 ② PULLBACK_RESUME 중 어느 사건으로 PYRAMID를 요청하는가?(적격·레이어 위험 한도는 §6 MGMT-03, 승인은 §8) |
| 보유·축소·청산 | 정상 역행(RISK)과 논지 사망(짝 발화)을 어떻게 구분하며, T 사건 매트릭스(§6 MGMT-02: TOUCH·T1_NEAR_REJECT·REJECT·ACCEPT·BREAK_FAIL) 중 무엇을 익절 사건으로 쓰는가? |
| 위험·집행 | 보호 2선(§6 MGMT-05)·비용·체결 난도·합산 재고를 어떻게 승인받는가? |
| 재진입·역전 | 어떤 새 레벨 사건·새 카드가 있어야 다시 열 수 있는가? 같은 사건 역전 금지(SC-CORE 재진입 표) |
| 검증 | 계약 반례·비교 기준(카드만 vs 카드+레시피)·중단/기각 조건은 무엇인가? |

`map_revision → level_id/state → episode_id → card_id/revision → recipe_id/version → campaign_id → layer_id → intent_id → approval_id → effect_id`

모든 신원과 관계를 저장한다. 옛 무기를 레시피로 합쳐도 원래 기회·체결·실험 계보는 유지한다. 각 레시피는 Tier A 패키지(`strategies/packages/<ID>/<VER>/strategy.toml`, `ARCHITECTURE.md` §2)로 배포되며 `DRAFT → CONTRACT_TESTED → RESEARCH_EVALUATED → PAPER_CANDIDATE → ACCEPTED/REJECTED`로 움직인다. 명칭 변경으로 승격되지 않는다.

**RecipePackage의 관리 계약 필수축:** `thesis` · `hard_invalidations[]` · `emergency_invalidations[]` · `soft_disqualifiers[]` · `add_blockers[]` · `continuation_proofs[]` · 사전 등록 `build_zones[]`를 선언한다. 각 condition은 최소 `predicate / timeframe / price_basis / required_sequence / confirmation / available_at / reset_condition`을 가진다. **목표 좌표·짝 카드·정렬 태그·논지선 I·비상선 E는 ScenarioCard가 소유하고, 액션 우선순위·R0_plan/R_filled·BUILD/PYRAMID 수학·보호 2선 ratchet·protection debt·승격·회계·복구는 Campaign 공통정책이 소유한다.** 레시피는 공통정책을 **조이기만** 할 수 있고 느슨하게 만들 수 없다(예: `pyramid_allowed=false` 가능, 전역 `max_adds` 상향 금지).

#### 공통 트리거 문법
각 트리거는 `(사전 상태, 앵커, 가격 기준, 사건 순서, 관측 지평, 가용 시점, 유효시간, 실패 조건, 소비 키)`를 갖는다.

`TriggerEvent = predicate(level_state, causal_history, anchor_zone, policy)`

종가 대역(동결 기하, a=BELOW 기준, a=ABOVE는 미러): NEAR_OUT `c < lo` · NEAR_HALF `lo ≤ c ≤ mid` · FAR_HALF `mid < c ≤ hi` · DEAD `hi < c < hi + ε` · BEYOND `c ≥ hi + ε`.

| 사건 | 논리적 정의 | 금지되는 대체 |
|---|---|---|
| LEVEL_APPROACH / LEVEL_LEAVE | APPROACH = 1m 종가와 밴드 거리 ≤ n_arm(1.5)·A_s(L01). LEAVE = sTF 종가 거리 > n_leave(2.0)·A_s(L04·L17, 종가만) | 거리 없이 상시 ARMED |
| TOUCH | 1m 범위가 sTF 뷰 밴드와 겹침(L02). 에피소드 시작, 기하 동결, touch_id 발급. 1m 결손이면 TOUCH 시각 = 5m 마감 | 터치 자체를 모든 레시피의 확증으로 사용 |
| CLOSE_BREAK | 사전엔 경계 안쪽, sTF 확정 종가가 BEYOND(L05). 트리거 TF(15m)에서는 종가 ≥ hi + ε_trig(0.25·ATR_15m) | 미래 종가, 이미 밖에 있던 가격의 가짜 돌파 |
| GAP_THROUGH | 직전 종가 NEAR_OUT, 이번 봉 범위 전체가 BEYOND(L03) → TOUCH+CLOSE_BREAK[GAPPED]. 이 에피소드의 돌파형 SCOUT 0, ACCEPT 계수만(T95) | 갭을 정상 돌파·리테스트로 취급 |
| ACCEPT | BROKEN_PROV에서 BEYOND 종가 2개(돌파 봉 = #1, L10) ∨ RETEST_HOLD(L11). 사이의 DEAD·FAR_HALF 종가는 계수 동결·리셋 없음(L12) | 동일 봉을 폴링마다 새 확증으로 셈 |
| RETEST_HOLD | departure_ok 뒤 봉 저가 ≤ hi + 0.15·A_s ∧ 종가 ≥ hi ∧ HOLD_SHAPE((c − low) ≥ 0.6·(high − low))(L11) | departure 없는 첫 되돌림을 리테스트로 셈, 탐지에서 끝난 리테스트를 무조건 한 번 더 요구 |
| RETEST_REJECT | 이탈 확인(departure_ok 미러) 뒤 [lo − 0.15·A_s, lo] 리테스트, 종가 ≤ lo, REJECT 형태(옛 지지가 저항으로 작동) | RETEST_HOLD의 부정을 자동으로 이것으로 간주 |
| REJECT | sTF 봉 형태. 지지(a=ABOVE): low ≤ hi ∧ c > hi ∧ (c − low) ≥ 0.6·(high − low). 저항은 미러. 종가 NEAR_OUT와 함께 HELD(L06) | 윅 하나로 숨은 방어 주문 확정 |
| SWEEP_RECLAIM / SWEEP_RETURN | sTF 형태: 지지 low < lo ∧ c > hi(L06 HELD 형태). 1m 트리거: 1m low < lo 뒤 1m 5봉 안에 종가 > lo(SB SCOUT). 저항 미러 = SWEEP_RETURN | 밴드 터치와 같은 식으로 별칭만 부여 |
| DEPART | TESTING에서 형태 없이 접근 쪽으로 종가가 1.0·A_s 이상 이탈(지지: c ≥ hi + 1.0·A_s) → HELD{DEPART}(L06, T58) | 유리한 이탈을 LEAVE로 흘려보냄 |
| RECLAIM | 이탈 사건 이후 확정 종가가 회복 경계 반대편으로 복귀. 5m 종가 > lo = SB-S SCOUT 자격. 레벨 결과 전이는 BREAK_FAIL(mid 기준)만 | 선행 이탈 없이 단순 밴드 안 가격 |
| BREAK_FAIL | BROKEN_PROV에서 확정 종가 ≤ mid(상향 돌파 기준, NEAR_HALF ∨ NEAR_OUT)(L14). 새 에피소드, 이번 봉 마감 revision으로 기하 재동결 | 윅 복귀를 실패로 확정, DEAD·FAR_HALF 복귀를 실패로 셈 |
| BREAK_VOID | BROKEN_PROV dwell ≥ 3(DEAD 포함)(L13) → TESTING(count = 0). 돌파형 미체결 취소, 보유분 HOLD_CHECKPOINT(T55) | 사각지대 무한 체류 |
| TEST_TIMEOUT | TESTING dwell ≥ 12(L09) → APPROACHING, 에피소드 종료. 카드 TTL은 유지(T56) | 장기 TESTING을 HELD로 간주 |
| PULLBACK_RESUME | 추세 진행→역행 조정→논지 유지→조정 내부 확정 LH/HL을 종가로 돌파 | 상승 % 또는 1R 도달만으로 불타기 |
| NEW_SWING_CONFIRMED | TRIGGERED 뒤 sTF 새 HL(롱)·LH(숏)가 k_trail(`mgmt.k_trail` = 2) 확정봉으로 확정되고 I 너머(롱 > I, 숏 < I). SC-CORE 「진입 단계 × 카드」 CONVICTION 자격 사건(PULLBACK_RESUME = PYRAMID ② 돌파와 별개) | 미확정 스윙, TRIGGERED 전 스윙, 직전 스윙보다 낮은 저점(롱)을 HL로 셈 |
| INVALIDATE | 논지 사망 = 핀 기하에서 짝 카드 발화(SC-CORE 「논지 = 짝 발화」). 반대편 CLOSE_BREAK 1봉은 RISK | 점수가 조금 낮아졌다는 것과 혼합, 1봉 반대 돌파를 사망으로 셈 |
| STALE/EXPIRE | 데이터·사건·주문·카드 각각의 시계가 만료. 카드 TTL = sTF 봉 마감 시각 기준(결손 봉 포함) | 카드 대기 만료를 보유 전량 청산으로 전환 |

- ε = max(tick, 0.25·A_s)이며 A_s는 에피소드 동결값이다. 자료가 없는 항을 임의 0으로 대체하지 않는다. 구역 불확실성 항을 더한 ε는 절제 ⑯으로만 비교한다.
- 한 sTF 봉에서 종가 기반 결과 전이는 구역당 최대 1개다(I4). 범위 기반 전이(L01·L02)는 1m 시간 순서로 먼저 적용하고, 한 봉이 여러 구역을 관통하면 구역마다 독립으로 처리한다(T61).
- LSM은 종가 기반이라 `ORDER_AMBIGUOUS`를 쓰지 않는다. `ORDER_AMBIGUOUS`는 같은 1m 봉 안의 체결·stop 순서에만 쓰며 stop이 먼저다. 1m/5m 결손으로 sTF 봉 범위만 있으면 사건 시각 = 봉 마감이고 그 봉 안 체결은 0이다. 같은 봉에서 저점 진입→고점 익절 같은 유리한 경로를 가정하지 않는다.
- 전이 키 = (level_id#sub, sTF, episode_id, transition, bar_close_time). 폴링을 반복해도 no-op이다(T06).

고정 '필수 2+보조 1' 규칙은 없다. **각 레시피가 필요한 논리 절과 선택적 증거를 정의**한다. 필수 논리의 실패는 미성립이고, 보조 증거의 불확실성은 `evidence_score`에 반영된다. 트리거 성립과 양의 기대값은 별개다.

#### 사건 문법 번역표 12개념 (실전 체계 → 8칸, `research_crypto_practice.md` §2 · 자막 14편 직독, P2/P3)
| # | 개념 | 8칸 요지(사전 상태 / 앵커 / 가격 기준 / 순서 / 확인 / 무효화 / 목표 / 관리) | 카드·레시피 |
|---|---|---|---|
| 1 | Liquidity Sweep + Displacement(ICT) | 방향 오더플로 구간 / 직전 스윙 극값 / **displacement = 앵커를 바디 종가로 돌파**(꼬리만 = 스윕) / 앵커 형성→접근→(a)바디 돌파→FVG→되돌림 (b)꼬리만→실패 / FVG 생성 ∧ 미충족 고점 / (b)면 폐기 / (a) 다음 유동성 (b) **앵커를 만든 반대편 극값** / 미확인 | SC-SB·SC-RF(PB03) · SC-RB(PB02) |
| 2 | 5단계 SMC 진입 | BOS로 방향 / 임펄스 기원 OB / OB∩FVG 미티게이션 / 유동성→스윕→OB→FVG→되돌림 / MSS(보수) 또는 즉시(공격) / FVG 하단 이탈 / 2R 고정 / 트레일 없음 | PB03 |
| 3 | Second Entry(Brooks) | 첫 신호 실패 후 같은 방향 2차 | PB01 |
| 4·5 | Wyckoff Spring / Upthrust | TR 지지 거짓 이탈→복귀, 이탈 봉 거래량 ≥1.5×, 복귀 봉 저거래량, 저거래 Test 후 진입 / 미러 | SC-SB / SC-RF(PB03) |
| 6 | Multi-level Sweep & Reclaim | **최소 2개 레벨 관통 + 리클레임 레벨 위 종가**; 약한 레벨 1개 꼬리 관통은 버림 | PB03 |
| 7·8 | Break & Protect(호가 리로드) / Path of Least Resistance | 돌파 후 방어 호가 재적재 확인 / 유동성 적은 쪽으로 | SC-RB·SC-SX(PB02) |
| 9 | Turtle Soup(Raschke) | 20기간 극값이 ≥4세션 전 / 극값 관통 후 복귀 / 앵커 위 5~10틱 스톱주문 / SL 극값 1틱 밖 / **2~6봉 내 부분익절** / day2 미체결 취소 | PB03 정본 조상 |
| 10 | Holy Grail(첫 되돌림) | ADX 강세 후 EMA20 첫 되돌림 | PB01 |
| 11 | Coil → Range Expansion(Raschke) | 수축 후 확장 | PB02 |
| 12 | Funding × OI 4사분면 | §18-2 크립토 표 | STATE-01 ⑤ 보조·증거 제공자 |
(개념마다 원 출처가 비운 칸은 `미확인`이며 추측으로 채우지 않았다. 각 개념은 카드의 **트리거 후보**이지 별도 무기가 아니다 — D-4.)

### PB01 · 추세 지속: 눌림 구축과 재개 불타기 (레시피 패밀리)
**가설:** 유지되는 구조 추세 안의 조정이 지도의 지지 구역에서 끝난 뒤 방향 이동이 재개될 수 있다. 검증할 가설이며 모든 눌림이 반등한다는 법칙이 아니다.

**역할:** PB01은 진입 카드가 아니다. TRIGGERED된 카드의 CONVICTION 자격(sTF 새 HL(k_trail) 확정 > I ∧ 현재가가 build zone [hi, hi + 0.5·A_s] 안)과 §6 MGMT-03 PYRAMID ②(PULLBACK_RESUME)의 사건을 공급한다.

**대응 카드:** CONVICTION 공급 = 카드 4종 전부(숏은 새 LH 미러). PYRAMID ② 공급 = (WITH ∨ PROMOTED) 캠페인만(§6 MGMT-03 적격). 눌림 진입 자체는 지지 구역의 SC-SB(SB-R) 카드가 한다. **카드가 없으면 이 레시피는 평가되지 않는다** — 지지 구역이 활성(APPROACHING 이상)이어야 한다. "추세 + 눌림"만 보고 발화하는 경로는 없다.

**사건 순서:** 추세 진행 → 조정 → 구역 TOUCH → HELD(SB-R TRIGGERED, 진입은 SC-CORE 단계표) → 조정 내부 확정 HL(k_trail) > I ∧ build zone 안 = CONVICTION → 이후 조정 내부 확정 LH를 종가로 돌파(PULLBACK_RESUME) = PYRAMID ② 요청. B·C(2차·3차 구역)는 지도에 실제 구조가 있을 때만 쓰고 산술 중간점으로 만들지 않는다.

**불타기 부품:** PYRAMID ② 가격 = 조정 내부 LH + 0.10·A_pin(상한 +0.15·A_pin, p*), 시간 상자 1 sTF봉. 독립 continuation 사건 1회당 1회, 캠페인당 최대 2회. 레이어 위험 ≤ 0.5 × R_filled × 0.5^(n−1)(§6 MGMT-03).

**옛 무기 부품:** A_pullback_swing(SWING 지지 터치 후 1h RECLAIM) · A5_htf_day_pullback(1h EMA 정렬 + 15m 되돌림 돌파 — 동적 앵커는 보조 증거로 강등) · A6_breakdown_short(숏 미러) · L3(추세선 — 연구).

**금지:** 상승 중 일정 %마다 추가, R·시간·MFE 도달만으로 본전·보호선 이동(D-2), 하락했다고 무조건 구축, 뒤늦게 확인한 저점으로 과거 체결 미화.

**검증:** 카드만(REJECT 기본) vs 카드+PB01 레시피, 무추가/재개추가, 구조보호/고정R보호를 사전 등록 비교(§10 EVID-00 절제 ③④). 구축률 R_filled / R0_plan 분포를 1급 지표로 본다.

### PB02 · 변동성 수축 이후 돌파·수용 (레시피 패밀리)
**가설:** 균형·수축에서 벗어난 가격이 지도의 저항(지지) 구역 밖에서 수용되면 확장이 이어질 수 있다.

**대응 카드:** SC-RB(RB-R) · SC-SX(SX-A). 수축(BB 스퀴즈·박스 폭 축소)은 카드의 **보조 증거**이며 그 자체로 방향을 말하지 않는다.

**사건 순서:** 기본 `15m CLOSE_BREAK(ε_trig) → departure_ok → 리테스트 띠 resting(SCOUT) → sTF ACCEPT(BEYOND 종가 2개 ∨ RETEST_HOLD) = TRIGGERED → 뒤집힌 구역 띠 CONFIRMATION`. 무리테스트 경로(RB-C·SX-C, `CLOSE_BREAK → 지속 ACCEPT`, taker 필요)는 기본 비활성이며 EXEC-02 maker 체결확률이 "측정됨"인 셀의 실험 arm에서만 후보다(D-31). 두 경로는 같은 1차의 대안이고 동시에 두 배 구축하는 레그가 아니다. T33 금지 범위는 시장가·돌파 봉 종가 추격이다. 리테스트 띠의 passive 지정가는 sTF TESTING·BROKEN_PROV 중에도 허용한다.

**추가:** T ACCEPT 뒤 뒤집힌 구역 띠의 PYRAMID ①(가격 `min(best_bid, T.hi + 0.10·A_pin, p*)`, 시간 상자 3 sTF봉, §6 MGMT-03)만. 리테스트 종가가 뒤집힌 구역 mid 이하면 그 레이어만 EXIT(`PYRAMID_RETEST_FAIL`). 깊은 반대 방향 구축 금지, PB01형 다층 지지로 자동 변환 금지.

**관리·무효화:** ACCEPT 전 BREAK_FAIL(종가 ≤ mid) ∨ sTF HELD(짝 RF 발화) = 논지 사망. ACCEPT 후 뒤집힌 지지의 하향 ACCEPT_against 2봉 ∨ RETEST_REJECT = 논지 사망. BREAK_VOID(DEAD 포함 dwell 3) = HOLD_CHECKPOINT. 잠깐의 윅과 재수용은 종가 대역·계수 동결 규칙으로 구분한다. T 사건 처리는 §6 MGMT-02.

**옛 무기 부품:** B_breakout_day(SWING 돌파 수용·리테스트 두 경로) · BM2_vol_contraction(스퀴즈 종가 돌파 — 수축 증거 부품) · C2(플래그·삼각 이탈 리테스트).

**검증:** 진입 확인을 늘린 효과 vs 늦어진 가격·미체결·놓친 확장(p_fill·역선택 AS·역사실 MFE/MAE, 절제 ⑩ 가격 배치). 스캘핑 버전 성적을 잇지 않는다.

### PB03 · 실패한 이탈·스윕 후 구조 회복 (레시피 패밀리)
**가설:** 구역 밖 이탈이 유지되지 못하고 기존 구간을 되찾으면 반대 방향 회복이 발생할 수 있다. '스톱 사냥 주체'는 설명 가설이다.

**대응 카드:** SC-SB(SB-S 스프링: BROKEN_PROV(하향) → BREAK_FAIL · SB-R의 1m SWEEP_RECLAIM SCOUT) · SC-RF(RF-U 업스러스트 · RF-R의 1m SWEEP_RETURN SCOUT). 하락 추세 중 로컬 반등 롱은 AGAINST SC-SB로 검토한다(T1 전량 resting, 러너 0, 크기 ×0.5, PROMOTE 불가).

**사건 순서:** 사전 경계 → 침투(SWEEP) → 되찾기(5m 종가 > lo = SCOUT 자격) → sTF BREAK_FAIL(종가 ≥ mid) = TRIGGERED → 후속 구조 확인(새 HL = CONVICTION). 극점 너머를 '더 싼 지지'로 추가해 원 논지를 유지시키지 않는다(N4). 스윕 극점은 비상선에 들어간다: E = min(I, sweep_low_since_TOUCH) − max(0.5·A_pin, tick).

**진입:** SCOUT = 1m SWEEP_RECLAIM ∨ 5m 되찾기, CONFIRMATION = TRIGGERED(HELD ∨ BREAK_FAIL), CONVICTION = 새 HL > I. 게시 뒤 체결 전 스윕이 깊어지면 cancel/replace로 E·q를 재산출하고 게이트를 다시 돌린다(T97). mark가 E를 관통하면 미체결 주문을 취소한다.

**관리:** 첫 반대 blocking(T1)에서 T 사건 매트릭스(§6 MGMT-02)로 처리한다. 보유 목적 확장은 NEUTRAL 캠페인의 T1 ACCEPT + WITH 전환 때 **PROMOTE revision**(§6 MGMT-06, T91)으로만 한다. AGAINST 캠페인은 PROMOTE 대상이 아니다(T90). 자동 스윙 전환은 없다.

**옛 무기 부품:** S_sweep_reversal(SWING·근거리 스윕 0.1~4% 후 15m RECLAIM) · L1_fvg_reclaim(FVG 경계 되찾기 — 경계는 구역, FVG는 기하 특징) · 번역표 1·2·4·5·6·9.

**검증:** 실패 돌파가 실제로 있었는지, 한 봉 내부 순서, 단순 터치와 다른 행동을 만드는지 반례 검증(T50·T53·T54).

### PB04 · 균형구간 회귀·구조 기반 재고 순환 (레시피 패밀리)
**가설:** 지속적으로 검증되는 균형 구간(지도 방향 RANGE)의 외곽 구역에서 내부로 복귀하는 움직임이 비용보다 클 수 있다. 가격이 반드시 평균으로 돌아온다고 가정하지 않는다. 외부 문헌 가설이며 이 시스템의 실측이 아니다(D-37).

**대응 카드:** map_bias = NEUTRAL(출처 RANGE)의 SC-SB(하단)·SC-RF(상단)가 **주 카드**다(§4 STATE-03 rank 2행, D-37). 같은 조건의 SX·RB는 부 카드다. 비교 arm = 절제 ⑱(RANGE 행 SB/RF = 부). 정렬 NEUTRAL이므로 크기 ×0.7, TACTICAL 60 / 러너 40이다.

**진입·구축:** 외곽 구역의 SB-R/RF-R(REJECT·SWEEP) 또는 SB-S/RF-U. NEUTRAL 캠페인은 PROMOTE 전 PYRAMID 0이므로 추가 진입이 없다(§14-0 실측: RANGE ADD 0과 같음). 범위가 가격을 따라 내려가면 같은 박스를 확장하지 않는다. 새 지도 revision의 새 구역만 쓴다.

**목표:** SC-CORE T1 규칙(앵커 너머 가장 가까운 blocking 구역의 근접 경계)을 따른다. 중앙(POC)·반대 외곽을 별도 목표로 지정하지 않는다.

**관리·무효화:** 앵커 반대편 수용(하단 SB라면 하향 ACCEPT_against 2봉 ∨ RETEST_REJECT) = 짝 SX 발화 = 논지 사망(EXIT). 같은 사건으로 반대 진입은 0이고, SX는 다음 사건(RETEST_REJECT)부터다(N5, T52). 보유 중 T1(반대 외곽) ACCEPT는 §6 MGMT-02 ACCEPT 행 + PROMOTE 검사다. 보호는 §6 MGMT-05 보호 2선을 적용한다. "레인지 트레일 금지"안은 절제 ⑲(RANGE 출처 캠페인 ratchet off)로 비교하고 M1 전 기본값은 보호 2선 적용이다(S-14).

**옛 무기 부품:** 없음(스캘핑·평균회귀 무기 RF1·L2·L4·R_gex는 은퇴·연구, §15). 밴드 회귀 탐지 부품은 보조 증거 후보.

**검증:** 범위를 사후에 재그리는 편향, 실현익과 누적 미실현손실의 분리, 마지막 미청산 재고의 평가, 절제 ⑱(주 카드 vs 부 카드).

### PB05 · 기존 추세 무효화 후 전환 정착 (레시피 패밀리)
**가설:** 기존 방향의 방어 구조(마지막 HL/LH 구역)가 깨지고 반대 방향이 재시험에서 유지되면 새 추세가 형성될 수 있다.

**대응 카드:** 방어 구역의 SC-SX(SX-A, 상승 → 하락 전환) · SC-RB(RB-R, 하락 → 상승 전환). STATE-02의 전환 확정과 같은 사건이다.

**사건 순서:** `OLD_STRUCTURE_BREAK(방어 구역 CLOSE_BREAK) → OPPOSITE_ACCEPT(BEYOND 종가 2개 ∨ 리테스트) = 카드 TRIGGERED`. 빠른 반등만 보이면 PB03 로컬 카드이고 PB05는 미성립이다. ADX·RSI·Supertrend 하나로 전환을 선언하지 않는다(BM3는 보조 사건).

**기존 재고:** 같은 심볼에 원 방향 캠페인이 열려 있으면 반대 카드 TRIGGERED는 DENY `OPPOSITE_CAMPAIGN_OPEN`이다(카드는 기록만, T70). 원 캠페인은 자기 논지(짝 발화)로 종료되고, 새 방향 캠페인은 그 종료 사건이 아닌 **다음 사건**(새 에피소드의 RETEST_REJECT/RETEST_HOLD)에서만 연다(N5, T52). 한 주문으로 반대 포지션이 생기는 역전은 금지한다(one-way, D-27).

**추가·관리:** 새 방향의 첫 정착 이후부터 PB01 부품(CONVICTION·PYRAMID ②)을 쓴다. 재시험 실패는 새 논지 사망(짝 발화)이지 원 추세 자동 복구가 아니다.

**옛 무기 부품:** C1_topping_reversal(쌍봉·H&S·웻지 넥라인 이탈 리테스트 — 넥라인 = 방어 구역) · A6(숏 미러) · BM3(보조).

**검증:** 약화/로컬 회복/전환 정착이 서로 다른 카드를 만들며 동일 표본을 세 번 독립 기회로 세지 않는지.

#### 주력 범위
주력 = **카드 4종 × 시나리오 TF 2(1H·4H) × 심볼 5**. 레시피 패밀리 PB01~PB05는 카드에 꽂히는 부품이며 카드 없이 발화하지 않는다.

| 항목 | 내용 |
|---|---|
| 첫 완결 경로 | 원천 → 지도 → 카드 → 단계 진입 → 다음 레벨 관리 → 복기. **BTC 1H의 SC-RB(저항 돌파 → 리테스트)와 SC-SB(지지 반등)** 두 장 |
| 첫 수용 시험 | 사전 등록 config 1회 실행 보고(게이트 아님) + 합성 LSM 반례. FX-0918-A = 2026-09-18~19 BTC 실측 지도·실측 봉의 사건 시각표·카드 결정표 재현(T100). FX-0918-B = 주입 지도·WITH 합성 계약 벡터의 사건·체결 재현(T101). 복기 원문 = `docs/research/2026-09-23-scenario-first-v3/02_trade_postmortem_BTC_20260918.md` |
| FX-0918-A 결과 | 1H 후보 카드 7건 모두 여지 미달(net_room_r −0.13~0.56), 캠페인 0건. 봇의 08:07 77,793.68 진입은 카드가 없어 차단된다. 4H 뷰도 75,975~81,500에 구역 7개가 쌓여 0건이다. 여지를 결정하는 것은 문턱이 아니라 구역 폭과 E 버퍼다 |
| fixture 규칙 | 09-18 fixture를 통과시키려고 파라미터를 바꾸지 않는다(SAF-14). 파라미터 변경은 RESEARCH 창 사건 표본 ≥ 20건(사전 등록)에서 같은 방향 개선이 있을 때만 |
| 지도 밀도 게이트(D-32) | 진행률 30% 체크포인트에서 카드 생성률을 실측한다. 사전 등록 하한 `density.min_cards` = 심볼당 월 1장(1H+4H) `# unverified initial`. 미달이면 밀도 파라미터 조정을 대표님 결정으로 올린다. 자동 조정은 금지한다 |
| 연구군 | 펀딩·옵션·급변 이벤트 전용 알파는 자료 계약을 갖춘 뒤 연구군(R06)으로 진행한다 |
| 카드 추가 | 새 카드 종류는 '빈 시장상황을 모두 채우기 위해' 추가하지 않는다 |

---

## §6. 캠페인 관리 — 진입 후 시나리오 (다음 레벨의 4시나리오)

> v3.1 정본. 이 절의 R0~R19(MGMT-01)와 T 매트릭스(MGMT-02)가 포지션 관리의 유일한 결정표다. §20은 이 절을 가리키는 stub이다. 수치는 모두 §12 PARAM 값이며 근거 열이 없는 값은 `# unverified initial`이다.

### MGMT-00 · 입력 축과 thesis health 4층
목표가가 있다고 그 가격까지 무조건 버티지 않고, 보조지표 하나가 약해졌다고 바로 청산하지도 않는다. 열린 캠페인은 아래 입력 축을 평가마다 다시 읽고 MGMT-01 결정 목록이 결정 묶음 1개를 낸다.

| 축 | 값 |
|---|---|
| thesis health | `EMERGENCY_FAIL / HARD_INVALIDATION / THESIS_DEGRADE / CONTINUATION_PROOF` (아래 표) |
| T 사건 | `NONE · APPROACH · NEAR_REJECT · TOUCH · REJECT(HELD) · CLOSE_BREAK · ACCEPT · RETEST_HOLD · BREAK_FAIL · EXPIRE · LEAVE` |
| 정렬 | `WITH · NEUTRAL · AGAINST` |
| 빌드 | `SCOUT_ONLY · BUILDING · BUILT · PYRAMIDED(n)` |
| 보조 입력 | 보호 상태(`PROTECTED / PENDING / DEGRADED`) · 권한(kill, §8 RISK-06) · 능력(capability) · 이벤트 창 · 앵커 RISK · 타이머(TTL·checkpoint) · R_E 손익 부호 |

| 층 | 술어 | 행동 |
|---|---|---|
| `EMERGENCY_FAIL` | mark 1m high/low가 E_rt 관통 ∨ 청산 버퍼 위반 ∨ 보호 DEGRADED ≥ 5분 | EXIT 전량 |
| `HARD_INVALIDATION` | §5 D-2 짝 발화 ∨ sTF 종가가 S_close 너머 ∨ SCOUT_UNCONFIRMED ∨ 체크포인트 EXIT ∨ KILL_FLATTEN | EXIT 전량 |
| `THESIS_DEGRADE` | 앵커 RISK(1봉 반대 돌파) · flow·OI·펀딩 약화 · 정렬 강등 · room 재검사 실패 · **상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1, D-38)** | 증가 취소, 신규 0, HOLD(청산 아님). 상위 TF 반대 구조는 추가로 러너 0·PROMOTE·PYRAMID 금지(MGMT-01 R7) |
| `CONTINUATION_PROOF` | sTF 새 HL(k_trail) · T ACCEPT · RETEST_HOLD · PULLBACK_RESUME | ratchet(MGMT-05), PYRAMID 후보(MGMT-03) |

- **D-38**: 상위 TF 반대 구조 확정은 논지 사망이 아니다. 구역(논지선 I)이 버티는 동안 청산하면 §5 A-1 논지 단일 정의와 모순되고 조기 손절을 재현한다. 손실은 E로 1R 안에 묶여 있고, 러너를 0으로 두어 수익 반납을 막는다. EXIT안은 절제 ⑰ arm이다.
- **관리 TF = 시나리오 TF(D-14).** 보호선·익절·불타기·무효화는 카드의 sTF 확정봉과 지도 레벨 사건으로만 판정한다. 15m·5m·1m는 집행 정밀도(post-only 배치·취소)와 실시간 보호선 E_rt 관통 판정에만 쓴다.
- **캠페인의 다음 사건은 언제나 관리 목표 T(T1, 연장 뒤 T_k)의 4시나리오다.** 진입 카드가 TRIGGERED 되는 순간 T 구역의 짝 카드(돌파/실패 또는 반등/이탈)가 이 캠페인의 **관리 카드**로 생성되고, T ACCEPT 때마다 다음 blocking 레벨로 다시 생성된다.
- **기존 관리 자산 승계(D-22):** 현행 `position/`의 `THESIS_DISQUALIFIER_FIRED`·`STRUCTURAL_INVALIDATION` → HARD_INVALIDATION 후보, `SIGNAL_DECAY` → THESIS_DEGRADE 후보, `PROFIT_BARRIER_REJECTION` → T REJECT, `HEALTHY_PULLBACK` → HOLD, `PYRAMID_PROOF_READY` → CONTINUATION_PROOF, `SCALE_IN_INVALIDATED` → 미체결 증가 취소, `PROTECTION_DEBT` → R4. KEEP/PORT/ADAPT/DEMOTE/RETIRE 판정은 PLAN `I30-a`가 실제 runtime 코드 기준으로 확정한다.

### MGMT-01 · 결정 목록 R0~R19 (first-match, 평가마다 결정 묶음 1개)
우선순위 문자열은 하나다. §2 용어·MGMT-06·§20-1이 모두 이 문자열을 쓴다.

**`회계·권한·보호 이상 → EMERGENCY → HARD_INVALIDATION → 미체결 증가 주문 정리 → 감축 → 보호 조정 → 승격/재계획 → 신규/추가`** (KILL_FLATTEN은 "권한"에 속한다)

| # | 조건 | 행동 묶음 | reason |
|---|---|---|---|
| R0 | 원장·재고 불일치, 정합 대기 | RECONCILE: 증가 0, 보호 유지, reduce-only 허용 | `ACCOUNTING` |
| R1 | KILL_FLATTEN 래치 | 전 미체결 취소 → reduce-only EXIT | `KILL_FLATTEN` |
| R2 | E_rt 관통(보호 판정기, MGMT-05) | stop 체결 기장 | `EMERGENCY` |
| R3 | 청산 버퍼 위반 | REDUCE → feasible까지, 불가하면 EXIT | `MARGIN` |
| R4 | 보호 PENDING/DEGRADED | < 5분: 재무장, 증가 0 · ≥ 5분: reduce-only EXIT(MGMT-00 EMERGENCY_FAIL) | `PROTECTION_DEBT` / `EMERGENCY` |
| R5 | §5 D-2 짝 발화(ACCEPT_against: BEYOND 종가 #1 + #2, 동결 규칙 ∨ RETEST_REJECT) | 증가 취소 → EXIT | `THESIS` |
| R6 | sTF 종가가 S_close 너머 | 증가 취소 → EXIT | `STRUCTURE_STOP` |
| R7 | 상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1) | 증가 취소, `runner_fraction := 0`(다음 T 사건부터 TACTICAL 100%), PROMOTE·PYRAMID 금지를 **캠페인 래치**로 기록. R10과 같이 아래 감축·보호·재계획 행(R11~R13·R17)은 계속 평가하고 증가 행(R14~R16)만 차단. 해당 행이 없으면 HOLD | `HTF_REVERSAL_DEGRADE` |
| R8 | TTL ∧ 미TRIGGERED ∧ 재고 있음 | 이번 sTF 종가에 EXIT | `SCOUT_UNCONFIRMED` |
| R9 | 앵커 RISK(진입 구역 1봉 반대 BEYOND 종가) | BUILD·PYRAMID 미체결 취소, HOLD | `RISK` |
| R10 | KILL_ENTRIES · DATA_GAP · `MARK_UNAVAILABLE`(MGMT-05) · 이벤트 창(MGMT-07) · 저장 워터마크 W4(§3 OBS-07) · LLM 폴백 · `UNKNOWN_UNSUPPORTED` | 증가 주문 취소. 아래 감축·보호 행은 계속 평가하고 증가 행(R14·R15·R16)만 차단 | 해당 사유 |
| R11 | T 사건(MGMT-02) | 매트릭스 칸 | `T_*` |
| R12 | HOLD_CHECKPOINT 발화(MGMT-07) | `checkpoint_decide` | `CHECKPOINT` |
| R13 | 새 k_trail 스윙 확정 | ADJUST_PROTECTION(MGMT-05 ratchet) | `RATCHET` |
| R14 | PROMOTE 조건(MGMT-06) | `ScenarioChangeRequest(PROMOTE)` | `PROMOTE` |
| R15 | PULLBACK_RESUME ∧ PYRAMID 적격(MGMT-03) | PYRAMID ② CapitalRequest | `PYRAMID` |
| R16 | BUILD 단계 자격(§5 E-1) | BUILD CapitalRequest | `BUILD` |
| R17 | T EXPIRE ∨ 진입 띠와 T 사이 새 blocking | REPLAN(T := 다음 blocking), 보호 불변 | `REPLAN` |
| R18 | THESIS_DEGRADE 단독 | HOLD, ADD_BLOCK | `DEGRADE` |
| R19 | 그 외 | HOLD | — |

- 호환 묶음은 {REDUCE + ADJUST_PROTECTION}, {CANCEL + EXIT}, {REPLAN + ADJUST_PROTECTION}뿐이다. 감축이 있는 묶음에는 증가를 넣지 않는다. 같은 평가에서 상충 효과를 병렬 발행하지 않는다.
- SCOUT_ONLY·BUILDING 상태에서는 R11 처리 전에 미체결 BUILD를 먼저 취소한다.
- 기본 행은 R19 HOLD다. 지원하지 않는 조합은 R10 `UNKNOWN_UNSUPPORTED`로 증가만 차단하고 보호·감축은 계속한다.
- 캠페인 수명(`PLANNED / WORKING / OPEN / REDUCING / CLOSED / INVALIDATED`), 빌드 단계, 보호 상태, 주문 상태(부분체결)는 별도 필드다. 한 문자열에 압축하지 않는다.
- 결정 함수는 순수 함수 `manage_decide`(first-match, 마지막 행 HOLD)·`protection_eval`·`pyramid_check`·`checkpoint_decide`다. crate·모듈 배치는 ARCHITECTURE가 소유한다.

**kill 래치에서 관리가 하는 일** (권한 모형·입력 경로·부팅 규칙의 정본 = §8 RISK-06, 함수·파일 = ARCHITECTURE)

| 권한 상태 | 관리 동작 | 행 |
|---|---|---|
| `KILL_ENTRIES` | shadow 경계에서 위험 증가 의도 전부 거절(`approval.kill_epoch == current`). 증가 방향 미체결 취소. 감축·보호·ratchet·TACTICAL은 정상. 카드는 계산해 why-not에 기록 | R10 |
| `KILL_FLATTEN` | 위 + 전 미체결 취소 → 전 캠페인 reduce-only EXIT. 래치 유지. 해제 = `kill-clear`(대표님) | R1 |
| 텔레그램 `/kill` | KILL_FLATTEN으로 매핑(현행 `storage/kill.py:148` `DEFAULT_EXIT_FLATTEN_PREFIXES`) | R1 |
| 첫 부팅(genesis) · command inbox 판독 불가 | `KILL_ENTRIES`(reason `genesis` / `inbox_unreadable`). 신규 위험은 inbox `KILL_CLEAR`(대표님) 적용 뒤에만. KILL_FLATTEN 자동 해제 경로 0(S-11, T127·T128) | R10 |

**관리 중 특수 사건**

| 사건 | 동작 |
|---|---|
| fingerprint 불일치 | config_hash만 다르면 핀 config로 관리 계속. engine·schema·campaign_policy가 다르면 `PROTECT_ONLY`(S_close·E_rt·논지 규칙 핀 유지, 증가 0, 알림) → explicit migration으로만 해제 |
| 독소 사건 | 같은 event_id에서 panic 3회 → `EventQuarantined{event_id, symbol, panic_hash}`. 해당 심볼의 scenario/campaign reducer만 동결, 보호 판정·알림은 계속. 재생 hash에 격리 사실 포함 |
| LLM 폴백 | 입력 instrument_ids ∩ CORE에 한정해 `llm.fallback_block_s` 동안 SCOUT·신규 카드 보류(R10). 교집합이 비면 알림만. 보호·축소 무영향. 역사 재생은 TEXT capability = MISSING(차단 아님) |

### MGMT-02 · T 사건 × 정렬 매트릭스 (롱 기준, 숏은 미러)
T = 현재 관리 목표(T1, 연장 뒤 T_k). 열 머리의 비율은 TACTICAL / 러너(`mgmt.runner_fraction` WITH 0.6 · NEUTRAL 0.4 · AGAINST 0, 절제 ⑤). R7 래치가 걸린 캠페인은 다음 T 사건부터 모든 열을 AGAINST 열로 처리한다.

| T 사건 | WITH(40 / 60) | NEUTRAL(60 / 40) | AGAINST(100 / 0) |
|---|---|---|---|
| 첫 체결 또는 APPROACH | TACTICAL 몫을 `T_near + 0.10·A_pin`에 post-only resting(현재 재고 기준) | 같음 | 전량 resting |
| **T1_NEAR_REJECT**: T까지 ≤ n_arm·A_pin ∧ T 미터치 ∧ sTF 봉 CLV = (c − low)/(high − low) ≤ 0.3 | TACTICAL 미체결분을 post-only 매도 `max(best_ask, c − 0.25·A_pin)`, 1 sTF봉 → 러너는 아래 REJECT 규칙 | 같음 | 전량 |
| TOUCH(resting 체결) | REDUCE 기장 | 같음 | 전량 → CLOSED |
| REJECT(HELD) | **규칙 C**: `S_cand = 평단 위 최근 k_trail 확정 HL − ε`. `S_cand ≥ 평단 + c_rt`이면 러너 유지, `S := max(S, S_cand)`, E_rt 갱신. 아니면 러너 EXIT(marketable reduce-only) | 같음 | (이미 전량) |
| CLOSE_BREAK | HOLD, resting 유지, 추가 0 | 같음 | — |
| ACCEPT(2봉) | `S := max(S, T.lo − ε)`. 남은 resting 취소. REPLAN(T := 다음 blocking, 관리 카드 재생성). PYRAMID ① resting 게시(MGMT-03) | 같음 + PROMOTE 검사(MGMT-06) | — |
| ACCEPT 뒤 리테스트 봉 | 체결된 PYRAMID ①은 RETEST_HOLD 종가에서 확정. 종가 ≤ 뒤집힌 구역 mid면 레이어만 EXIT(`PYRAMID_RETEST_FAIL`) | PROMOTE 뒤에만 | — |
| BREAK_FAIL | 러너 절반 실현 + `S := max(S, k_trail 스윙 − ε)` | 러너 전량 실현 | — |
| 한 봉 다중 관통(T와 T+1 동시 ACCEPT) | `S :=` 통과 구역 중 가장 높은 `T.lo − ε` | 같음 | — |
| LEAVE(도달 전 반대로 이탈) | HOLD(보호가 담당) | 같음 | 같음 |

- 러너 규칙 대안(절제 ⑦): A 원안(직전 HL − ε로 유지), B 사건형 BE(`S := max(S, 평단 + c_rt)`), 하위 TF 트레일(D-14와 충돌하므로 arm 전용). 기본 = C(D-25).
- T1_NEAR_REJECT 켬/끔은 절제 ⑫, TACTICAL 위치(+0.10·A / −0.10·A / +0.25·폭)는 절제 ⑮, AGAINST 100% resting / 50%+50%는 절제 ⑬이다.
- **진입 구역(원 앵커) 사건**은 이 표가 아니라 MGMT-01에서 처리한다: 1봉 반대 BEYOND 종가 = 앵커 RISK(R9, 증가 취소·HOLD) → 다음 봉 BEYOND 종가 #2 또는 RETEST_REJECT = 짝 발화(R5, 전량 EXIT). RISK 뒤 BREAK_FAIL(종가 ≥ mid)이면 RISK를 해제하고 보유를 유지한다. 15m 이탈만으로는 어느 행도 발동하지 않는다(T31·T32).
- "가격이 +0.5R 움직였다"는 새 정보가 아니며(`GPTfeedback/0916goalfeedback.md:136`) 어떤 행동의 근거도 아니다.

### MGMT-03 · BUILD와 PYRAMID를 분리하고 승자만 확대한다
**BUILD**는 진입 카드가 미리 정의한 `SCOUT 40% → CONFIRMATION 35% → CONVICTION 25%`를 완성하는 단계 구축이다(§5 E-1). 각 단계는 별도 CapitalRequest이고 실제 지정가로 §9 EXEC-00 게이트를 다시 돌린다. CONVICTION 자격은 `TRIGGERED ∧ sTF 새 HL(k_trail) 확정 > I ∧ 현재가가 사전 등록 build zone 안`이다. 단순 하락·평단 개선·손실 복구는 BUILD 근거가 아니다. 미체결 BUILD 예산은 이월하지 않는다(`R_filled = Σ체결 q_i·u_i ≤ R0_plan`, §8 RISK-00).

**PYRAMID**는 구축이 끝난 뒤 구조가 진행된 승자를 키우는 별도 행동이다. 레벨 사건 두 경로만 쓴다.

```
적격: (WITH ∨ PROMOTED) ∧ R_E 손익 > 0 ∧ ¬EXHAUSTED ∧ T 비PROVISIONAL ∧ 새 T 기준 net_room_r ≥ room_min_r
      ∧ 창 밖 ∧ PROTECTED ∧ 미체결 BUILD 회수 완료 ∧ n < 2 ∧ 독립 continuation 사건 1회당 1회 ∧ ¬kill ∧ ¬R7 래치
가격: ① T ACCEPT 뒤 뒤집힌 구역 띠 min(best_bid, T.hi + 0.10·A_pin, p*), 시간 상자 3 sTF봉
      ② PULLBACK_RESUME 뒤 조정 내부 LH + 0.10·A_pin (상한 +0.15·A_pin, p*), 1 sTF봉
레이어: q_add·(|P_add − E_rt| + slip) + f_m·P_add + f_t·E_rt·q_add + funding_add ≤ 0.5 × R_filled × 0.5^(n−1)
        (1차 ≤ 0.5·R_filled, 2차 ≤ 0.25·R_filled — §8 RISK-04 loss_from_now 증가 상한)
캠페인(롱): Σq_i·(P_i − E_rt) + slip·Σq + exit_cost ≤ R0_plan   (숏: Σq_i·(E_rt − P_i) …)
mgmt.add_ratio = 위험 감쇠율(수량 비율 아님). NEUTRAL은 PROMOTE 전 PYRAMID 0. AGAINST는 PYRAMID 0
```

| 순서 | 관측·판정 | 행동 |
|---|---|---|
| 1. 구축 | BUILD 단계 체결·보호 완료 | 논지선 I·비상선 E·R0_plan·보호 2선 저장 |
| 2. 진행 | sTF 새 구조 진전 | 올랐다는 이유만으로 추가·본전 이동 없음(T12) |
| 3-① 돌파 경로 | T ACCEPT(2봉) | PYRAMID ① resting 게시(MGMT-02), RETEST_HOLD 종가에서 확정 · 실패 = `PYRAMID_RETEST_FAIL` |
| 3-② 눌림 경로 | 새 HL 확정 → 조정 내부 확정 LH를 sTF 종가가 돌파(`PULLBACK_RESUME`). 당시 확인 가능한 저점만 사용 | R15 PYRAMID ② (저점 미확정이면 대기, T13) |
| 4. 조립 | 미체결 BUILD·예약 주문을 **먼저 회수** | 위 레이어·캠페인 식 검사 |
| 5. 재승인 | 레이어 식 ∧ 캠페인 식 ∧ 청산 거리·유동성·증거금 feasibility(§8 RISK-05) | 초과 0 |
| 6. 기장 | 체결분만 재고로 기장, 미체결 가상 추가 회계 없음 | T15 |

반례 유지: 캠페인이 이익으로 끝나도 새 레이어는 손실일 수 있다(100 → 110 → 106 → 108). 추가 뒤 "무손실" 주장은 금지하고 합산 재승인만 인정한다(T14·T36).

### MGMT-04 · 익절·러너·목표 연장
- **TACTICAL 비율** = `1 − runner_fraction`(WITH 0.4 · NEUTRAL 0.6 · AGAINST 1.0). 매 T 사건에서 **현재 재고**에 적용한다(기하 감쇠).
- **TACTICAL은 걸어 둔다**: T 안쪽 `T_near + 0.10·A_pin`에 post-only resting maker로 확정 실현한다(D-26). T 도달·돌파 수용은 자동 전량 익절이 아니다(T17, AGAINST 제외).
- **러너는 걸어 두지 않는다**: REJECT(규칙 C)·BREAK_FAIL·S_close·E_rt 사건으로만 처리한다.
- **목표 연장은 T ACCEPT에서만** 한다: T := 다음 blocking 레벨, 관리 카드 재생성, `S := max(S, T.lo − ε)`. 러너는 레벨에서 레벨로 간다.
- **BLUE_SKY**(위쪽 blocking 없음): 가상 목표에 TACTICAL을 걸고 러너는 k_trail 구조 트레일로 둔다. `진입가 × 배수` 목표는 금지한다.
- 상위 TF 반대 구조 확정은 러너 청산이 아니라 R7 래치(러너 0, 다음 T 사건부터 TACTICAL 100%)다.
- 고정 %·고정 R giveback 규칙은 두지 않는다. 포획률(peak 대비)은 최적화 대상이 아니라 지표다(MGMT-07).

### MGMT-05 · 보호 2선 (S_close · E_rt)
| 선 | 발동 | 초기값 | ratchet(후퇴 금지) |
|---|---|---|---|
| `S_close` | sTF 확정 종가 1봉이 선 너머(R6) | 없음(초기 사망은 §5 D-2 2봉 규칙) | 새 k_trail 스윙: `max(S, 저점 − ε)` · T ACCEPT(2봉): `max(S, T.lo − ε)` · PROMOTE: 같음 · 규칙 C 유지: `max(S, S_cand)` |
| `E_rt` | mark 1m high/low 관통(거래소 상주 STOP_MARKET, workingType=MARK 모형)(R2) | §5 E-2의 E: `E_long = min(I_long, TOUCH 이후 스윕 저점) − max(0.5·A_pin, tick)` | `max(E_rt, S_close − 0.5·A_pin)` |

- **구조 ratchet만 쓴다.** 보호선은 새 k_trail(2) 확정 sTF 스윙·T ACCEPT·PROMOTE·규칙 C 사건에서만 오른다. ratchet 사건에서 시간·R·MFE는 제외한다(D-2). `proof_r`는 삭제한다. 구조 ratchet 결과 stop이 평단을 넘으면 그때 BE+가 된다.
- `mgmt.be_fallback_mfe_r 0.75`와 현행 1.0R BE는 D-2 비교 arm(절제 ⑦ B) 전용이다. 정책 경로에서 읽는 코드 0.
- 레인지 출처 캠페인의 ratchet off안은 절제 ⑲(R07 잔여)다. M1 전 기본값은 이 표를 그대로 적용한다.
- 원식 "구역 밖 + 0.75·ATR"은 ε = 0.25·A일 때 E 식과 같고, E 식 하나로 대체한다. 불변식 `|entry − E| > |entry − I| + tick`, 위반 = `INCOMPLETE_PROFILE`.
- 봉 중간 최대 반납은 `S_close − E_rt = 0.5·A_pin + slip`이다.
- `ProtectionState{close_stop, realtime_stop}`의 각 필드가 자기 no-retreat version과 CAS를 가진다. **no-retreat는 모든 stop source의 공통 불변식**이다. 어떤 후보든 마지막에 `enforce_no_retreat` + position revision/CAS 검사를 통과해야 하며, stale 판단이 새 stop을 덮어쓰면 실패다(현행 `position/stops.py:27-83` 의미 승계). 목표를 늘렸다고 스톱을 넓히지 않는다.
- **체결가**(롱) = `min(E_rt, 관통 1m 봉 시가) − 비관 slip`. 갭·급변으로 E 너머에서 체결되면 `PROTECTION_SLIPPAGE_EXCESS`로 기록한다(T46).
- **평가 순서**: 보호 판정기는 `crypto-shadow::protection` 순수 함수이고 커널 step ③(봉 적용 ④보다 먼저)에서 평가한다. map·scenario·campaign에 의존하지 않고 심볼별 fault domain을 가진다. ⑨의 S_close ratchet으로 생긴 새 E_rt는 **다음 1m 경계의 ③부터** 적용한다(최대 1m 지연, 보수적). 같은 1m 경계에서 E_rt 관통과 R6이 동시에 나면 ③ 보호가 먼저 체결되고 R6은 재고 0으로 no-op이다(T130).
- **mark 원천(라이브) 요지**(사슬 정본 = §9 EXEC-01): S1 WS `markPrice@1s` → S2 REST `premiumIndex` 폴링 → S3 REST `markPriceKlines` 1m → S4 REST `klines` last 1m. S2만 있는 분은 `S2 관통 ∨ S4 관통`(`PROT_UNION`)으로 판정한다. 마감 +60초 안에 S3가 놓친 관통을 보이면 소급 체결 `_LATE`((campaign, stop_version) 멱등)를 기록한다. 한 분의 네 원천이 마감 +60초까지 모두 없으면 해당 심볼 신규 0(`MARK_UNAVAILABLE`, R10). 이 호스트의 markPrice WS는 프레임 0(실측)이다. 재생은 아카이브 markPriceKlines 1m이고, 과거 mark가 없으면 last 1m을 `B_RECONSTRUCTED`로 쓴다(T129).

### MGMT-06 · 승격·재계획·전환·청산 사유
판정 순서는 MGMT-01의 우선순위 문자열 하나다.

- **PROMOTE** ⇔ 현재 T 에피소드 ACCEPT ∧ 진입 정렬 ∈ {NEUTRAL, RANGE} ∧ 현재 sTF 마감(D1 마감 포함) 기준 정렬 = WITH ∧ 러너 > 0 ∧ ¬R7 래치.
  - campaign이 `ScenarioChangeRequest(PROMOTE)`를 내고, **ScenarioRevision의 단일 writer인 `crypto-scenario` reducer**가 revision을 쓴다. campaign은 revision을 직접 쓰지 않는다.
  - 러너 정책을 WITH로, PYRAMID를 허용으로 바꾸고, `S := max(S, T.lo − ε)`로 올린다(목표·러너·보호선 갱신).
  - R0_plan·실현손익·campaign_id·`entry_card_pin`은 불변이다. 캠페인은 `entry_card_pin`(진입 당시 영구 불변)과 `current_management_scenario_revision`(명시적 revision만 변경)을 분리 저장한다.
  - AGAINST는 T 전량 resting이라 러너가 0이므로 PROMOTE 대상이 아니다. T35의 대상은 NEUTRAL·레인지 캠페인의 러너 잔존분이다. AGAINST 50% resting + 50% REJECT 조건부안은 절제 ⑬이다.
  - PROMOTE는 합성 fixture(§13 FX 계약 벡터 I-2)로 시험한다. 현행 `trend_regime_started = 청산`은 폐기한다.
- **REPLAN**(R17): T EXPIRE(지도 재계산으로 구역 소멸) ∨ 진입 띠와 T 사이 새 blocking → T := 다음 blocking, 보호 불변.
- **전환**: 반대 방향은 **새 캠페인 + 새 카드 + 새 트리거**로만 연다. 같은 자리 역전 금지(`docs/research/2026-09-15-설계-아이디어-리플레이-수익-전략.md:680-691`). 헤지는 두지 않는다(D-27 심볼당 one-way).
- **무효화 뒤**: 전량 청산·추가 취소. 재진입은 새 레벨 사건과 새 카드가 있어야 한다(§5 D-5). 손절 뒤 쿨다운은 두지 않는다(새 확정봉 = 새 사건). 같은 과거 트리거 재사용 금지(T18).

**청산 사유(닫힌 집합)**
`KILL_FLATTEN · EMERGENCY · MARGIN · THESIS{ACCEPT_AGAINST|BREAK_FAIL|PAIR_HELD|RETEST_REJECT|RETEST_HOLD_AGAINST} · STRUCTURE_STOP · SCOUT_UNCONFIRMED · TACTICAL_TP · T1_NEAR_REJECT · T1_REJECT_RUNNER · T1_FULL(AGAINST) · T1_BREAK_FAIL{HALF|ALL} · PYRAMID_RETEST_FAIL · CHECKPOINT{REDUCE|EXIT}` + 복구 접미사 `_LATE`.

- `HTF_REVERSAL`은 절제 ⑰(R7 EXIT arm)에서만 쓰는 청산 사유다. 정책 경로의 R7 reason `HTF_REVERSAL_DEGRADE`는 청산 사유가 아니다.
- 비용 예산 초과는 체크포인트 발화 조건(MGMT-07)이지 청산 사유가 아니다. `UNKNOWN_UNSUPPORTED`는 보호만 유지하고 신규 0이다.

### MGMT-07 · 수익 반납 제어·HOLD_CHECKPOINT·이벤트·네 개의 시간
**수익 반납 제어(수치 규칙 모음)**
1. TACTICAL은 T 안쪽 resting maker로 확정 실현한다(MGMT-02).
2. T 직전에서 거부되면 T1_NEAR_REJECT가 TACTICAL을 회수한다.
3. T REJECT 때 구조 없는 러너는 0으로 만든다(규칙 C).
4. T ACCEPT면 `S ≥ T.lo − ε`이다.
5. 봉 중간 반납 상한은 `S_close − E_rt = 0.5·A_pin + slip`이다.
6. 트레일은 k_trail(2) 확정 sTF 스윙 − ε이다. 지도 pivot k=4보다 빨라 급등 구간의 무이동 문제에 대응한다.
7. HOLD_CHECKPOINT(아래).

**HOLD_CHECKPOINT (R12)**
```
발화 ⇔ (sTF 경과 ≥ horizon{1H 72, 4H 60} ∨ 누적 펀딩+수수료 ≥ κ(0.25)·R0_plan ∨ BREAK_VOID ∨ EVENT risk=CRITICAL(§19))
        ∧ T 미도달 ∧ 최근 horizon/2 봉 안 CONTINUATION_PROOF 없음
checkpoint_decide(결정적, "지금 진입한다면"):
  room_now = (|T_near − mark| − (f_t·T_near + slip + 다음 H_exp 펀딩)) / (|mark − E_rt| + slip)
  room_now ≥ room_min_r[align] ∧ 비용 예산 미초과 ∧ 연장 < 2 → HOLD(연장+1, 다음 = +horizon/2)
  그 외 ∧ R_E 손익 > 0 ∧ 이번 캠페인 REDUCE 미사용 → REDUCE to runner_fraction[align] (AGAINST → EXIT)
  그 외 → EXIT
```
- REDUCE는 캠페인당 1회다. 다음 발화에서 HOLD가 불가능하면 EXIT다(무한 REDUCE 방지).
- room_min_r = WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2(D-24). horizon·κ·연장 횟수는 `# unverified initial`(§12 PARAM, R07 잔여).

**이벤트·펀딩·거시 vintage**
- 창의 원천은 SCHEDULED_MACRO만이다. CPI·NFP·PCE = −5/+15분, FOMC 성명·회견 = −15/+30분(D-30).
- 창 안: 위험 증가 0(R10). EXIT·EMERGENCY·REDUCE·TACTICAL·ADJUST_PROTECTION은 정상 실행한다. 크기 배수("CONFIRMATION ×0.5")는 두지 않는다.
- 펀딩 정산은 창이 아니다. 비용식(§9 EXEC-00)과 체크포인트 누적에만 쓴다. 정산 주기가 1h로 바뀌면 n_settle만 바뀐다.
- "이벤트 전 트레일 확대"는 no-retreat 위반이므로 삭제한다. "레드폴더 15분 전 BE 미도달 = 플랫"은 RESEARCH_CANDIDATE다.
- 거시 값은 actual = 초판, available_at = 공식 발표 시각이다. 최신 vintage는 금지한다(§18-0, T48은 R06 착수 조건).

**실전 관리 규칙 채택표**(외부 조사 원문 = §23-4, 판정은 여기가 정본)

| 외부 규칙 | v3 판정 | 근거 |
|---|---|---|
| 1R 미만 BE 금지 | 기각 | D-25·MGMT-02 규칙 C. 비교 = 절제 ⑦ arm B |
| 부분익절 ≥ 2R | 기각 | T TACTICAL resting, room_min_r 0.8~1.2 |
| 저항 도달 시 의무 부분익절 | 채택(정렬별 비율) | MGMT-02 TACTICAL 40/60/100% |
| 트레일 3종 중 1 | 채택 | k_trail 구조 트레일(MGMT-05) |
| 레인지 트레일 금지 | R07 잔여 절제 ⑲ | M1 전 기본값 = MGMT-05 적용 |
| 타임스톱 | 채택 | HOLD_CHECKPOINT(R12) |
| MFE 반납 20~40% | 규칙은 기각, 지표로 채택 | 고정 %·R giveback 없음 |
| 이벤트 전 트레일 확대 | 삭제 | no-retreat 위반 |
| 레드폴더 15분 전 BE 미도달 = 플랫 | RESEARCH_CANDIDATE | 근거 미확보 |

**네 개의 시간**: 결정 시각(`decision_at`)·가용 시각(`available_at`)·발화 시각(사건의 확정봉 마감)·체결 시각을 분리해 저장한다. 늦은 자료로 과거 결정을 바꾸지 않는다(복구 체결은 `_LATE` 접미사로 따로 기록).

**완료 시험:** 1R 도달만으로 본전·불타기 없음(T12), 풀백 저점 미확정 시 추가 대기(T13), 추가 뒤 무손실 주장 금지·`R_filled ≤ R0_plan` 합산 재승인(T14·T36), R0_plan 분모 불변(T16), T 도달·돌파 수용에서 자동 전량 익절 아님(T17), 손절 뒤 같은 트리거 재사용 금지(T18), 15m 이탈만으로 청산 없음(T31), ACCEPT_against(BEYOND #1 + #2) ∨ RETEST_REJECT에서 증가 취소 선행 뒤 전량 청산(T32), NEUTRAL·레인지 러너 잔존분의 T ACCEPT에서 PROMOTE·R0 보존(T35), AGAINST 캠페인 T 전량·러너 0(T37), mark 4원천 결손 뒤 복구 원천으로 소급 체결 1회·재체결 0(T129), 같은 1m 경계 E_rt 관통과 R6 동시 = 보호 먼저·R6 no-op·해시 동일(T130), 상위 TF 반대 구조 확정·구역 유지 → EXIT 0·러너 0·PYRAMID 0, 이후 짝 발화 때만 EXIT(T133).

---

## §7. 양방향 누적·무손절 아이디어 연구

### 먼저 정의할 경제적 사실
동일한 선형 계약, 같은 가격 P, 고정 수량 q_L·q_S에서 평가손익의 가격 민감도는 `dΠ/dP = q_L − q_S`다. 같은 양의 롱과 숏을 동시에 보유하면 그 순간 가격 민감도는 상쇄되지만 총재고·수수료·마진·각 방향의 보호 의무가 사라진다는 뜻은 아니다.

가격 100에서 롱 1·숏 1을 동시에 열고 가격 120에서 롱만 +20 익절하면, 남은 숏에는 −20 미실현손익이 있다. 비용 전 계좌 증가는 0이다. 이후 140까지 오르면 남은 숏 손실은 −40이고 누적 +20 실현을 합쳐 −20이다. 이 반례만으로 **‘익절만 기록하면 계좌도 계속 증가한다’는 주장은 성립하지 않는다.**

기존 HTML의 ‘거래소가 단방향이라 헤지가 물리적으로 불가’라는 설명을 보편 사실로 사용하지 않는다. Binance는 one-way와 hedge 모드의 positionSide 계약을 구분한다. 다만 현재 프로젝트의 capability가 양방향 실재고를 지원하는지는 별도이며, 문서 수정이 계좌 모드를 바꾸지는 않는다. [S9]

### LAB-R00 · 사용자 원안: 이익 종료만 허용하는 대조 실험
**원안 가설:** 하락 구역에서 롱을 구축하고 상승 구역에서 숏을 구축하며, 이익인 레이어만 반복 종료해 계좌 전체 성장이 가능한 조건을 찾는다.

격리된 오프라인 simulator에서 자본은 유한, 외부 자금 투입은 0, 수수료·펀딩·마크 평가·유지증거금·청산/파산은 전부 기장한다. 자발적 손절 규칙은 넣지 않는 원안을 하나의 정책으로 보존한다. 주문 여력이 없으면 추가를 거절하고, 강제청산·파산은 실패한 결과로 포함한다. 기간 종료의 잔여 재고를 버리지 않고 마크 평가 및 청산 가정 양쪽으로 보고한다.

이 정책은 **핵심 paper 런타임의 보호 규칙을 우회하는 플래그가 아니라 별도 연구 프로그램의 비교군**이다. 주력 시스템의 주문 capability·kill·SL 계약을 변경하지 않는다.

원안이 모든 경로에서 이익을 보장할 수는 없다. 하락 중 유한자본 롱의 손실·담보 소진, 상승 중 숏의 큰 손실, 박스가 한 방향으로 이동하는 경로를 반례로 포함한다. 어느 가격 과정·비용·자본 조건에서 유리할 수 있는지는 실험 질문으로 남긴다.

### LAB-R01 · 구조 검증형 양방향 재고 순환
원안의 핵심을 **‘하락/상승 자체’가 아닌 ‘하단 회복/상단 거부 사건에서 재고를 구축하는 방식’**으로 구체화한 후보다. PB04를 사용하되 장부는 방향·캠페인·레이어를 분리한다. **v3 운용은 심볼당 one-way 한 방향(D-27)이므로 이 후보의 동시 양방향 재고는 LAB·R08 연구에서만 모의한다.**

| 단계 | 롱 쪽 | 숏 쪽 | 공통 판단 |
|---|---|---|---|
| 기회 관측 | 하단 포켓 진입 | 상단 포켓 진입 | 범위·폭·유동성·변화 적격성 |
| 구축 조건 | 하단 재탈환·반등 구조 | 상단 재거부·하락 구조 | 단순 가격 이동으로 주문하지 않음 |
| 추가 | 다음 실제 지지의 회복 | 다음 실제 저항의 거부 | 유한 layer cap, 합산 worst-case 승인 |
| 회수 | 중앙/반대 구역·구조 약화 | 중앙/반대 구역·구조 약화 | 실현+미실현+모든 비용 합산 |
| 범위 이탈 | 하단 밖 수용이면 추가 중단·감축/종료 검토 | 상단 밖 수용이면 추가 중단·감축/종료 검토 | 박스를 따라 무한 확장하지 않음 |

LAB-R01에는 논지 사망·재고 한계·계좌 보호가 있으므로 **무손절 전략이 아니다.** 원안을 몰래 바꿔 같은 이름으로 보고하지 않고 다른 실험군으로 비교한다.

#### 헤지의 세 가지 의미
1. **경쟁 시나리오:** 반대 방향 계획 둘을 관측하되 아직 체결하지 않는다.
2. **경제적 순노출 조정:** 반대 거래로 기존 재고를 줄인다. 전략별 가상 장부와 실제 거래를 연결한다.
3. **양방향 실제 재고:** 같은 계약의 롱·숏을 별도로 보유한다. 계좌 모드·교차/격리 증거금·잔여 주문·수수료·정산의 규격을 먼저 구현한다.

공통 위험 원장은 `net_delta, gross_notional, long_inventory, short_inventory, pending_exposure, reserved_margin, available_margin, stress_equity`를 모두 관리한다. 계좌 모드에 따라 증거금 상계 방식이 달라질 수 있으므로 단순 합산·자동 상쇄를 가정하지 않는다. 한쪽을 청산하는 것은 순노출을 크게 늘릴 수 있다.

#### 반드시 비교할 기준선
동일한 시장경로·초기자본·최종 재고 평가·비용 가정에서 **원안 R00 / 구조 제한 R01 / 순노출만 운용 / PB01–PB05 단방향 선택 / 무포지션**을 비교한다. 양방향이라는 명칭이 아니라 추가 비용을 넘는 가치가 있는지를 본다.

필수 경로는 장기간 단조 상승·하락, 박스 반복, 박스가 한 방향으로 이동, 급락 후 미회복, 급등 후 미회복, 펀딩 부호/크기 변화, 유동성 악화, 담보 가치 변화다. 출력은 계좌 로그 성장·최대낙폭·회복시간·마진 최저치·강제청산·총회전비용·막힌 자본·최종 잔여 재고다. 익절 건수·실현 승률만을 성공 지표로 쓰지 않는다.

평균회귀의 최적 진입·출구 연구는 특정 확률모형과 거래비용 아래에서 진입과 출구가 함께 결정된다는 예를 제공한다. 연구 대상은 평균회귀 스프레드이며, 코인 가격이 반드시 회귀한다거나 이 양방향 누적법이 유리하다는 증거는 아니다. [S5]

---

## §8. 포트폴리오·리스크·사이징

### RISK-00 · v3.1 사이징·배분·증거금·권한 (D-8·D-16·D-18·D-24·D-27·D-28)
이 조항은 RISK-01~06(v2)과 충돌하면 우선한다. 롱 기준이고 숏은 미러다. 수치는 전부 `# unverified initial`이며 값의 정본은 §12 PARAM-00이다.

**1. 사이징: R0_plan과 R_filled** (v3.1 §E-3)
```
u(P)      = |P − E| + slip + f_m·P + f_t·E           진입 maker, 비상 청산 taker
slip      = max(spread_p95, 0.5·ATR_1m)              1m 결손: 0.2·ATR_5m
R0_plan   = r_fraction(1%) × Equity_snapshot(첫 CapitalRequest 시점) × m_align{1.0, 0.7, 0.5} × m_rank{1.0, 0.7}
q_stage   = floor_step( R0_plan × s_stage / u(P_stage) ),   s_stage = 0.40 / 0.35 / 0.25
R_filled  = Σ(체결) q_i · u_i  ≤ R0_plan
```
- E(비상선)의 정의·동결 규칙은 §5(v3.1 §E-2)가 정본이다. 첫 체결 때 동결하고 이후 조이기만 한다.
- R0_plan은 캠페인 동안 불변인 복기 분모다. 배수 곱에는 클램프가 없다. `EVENT_WINDOW ×0.5`와 곱 하한 0.25는 삭제했다(거시 창 안 위험 증가는 0, D-30).
- m_align = WITH 1.0 · NEUTRAL 0.7 · AGAINST 0.5. m_rank = PRIMARY 1.0 · SECONDARY 0.7.
- R_filled는 PYRAMID 한도의 기준이다. 미체결 BUILD 예산은 다음 단계·PYRAMID로 이월하지 않는다(T83).
- 수량은 거래소 stepSize로 floor한다. 최소수량·MIN_NOTIONAL(BTC 50·ETH 20 USDT, §21-3) 미달 레그는 폐기한다. 올림·클램프는 없다(T96, RISK-02).
- 복기 기록은 R_E(u 분모)와 R_I(P와 논지선 I 사이 거리 분모)를 병기한다. SCOUT만 체결된 뒤 손절이면 −R_filled를 기록하고 R0_plan 분모를 병기한다(T102).
- 갭·급변으로 E 너머에서 체결되면 `PROTECTION_SLIPPAGE_EXCESS`를 기록한다(T46).
- 단계 배분은 SCOUT 40 / CONFIRMATION 35 / CONVICTION 25(%)다. 가격이 내려갈수록 수량이 늘지 않는다(물타기 금지). SECONDARY 카드는 SCOUT 0이고 미사용 40%는 재배분하지 않는다. 예외는 BTC MAJOR 지지 HELD 때의 알트 반등 SECONDARY 하나다.
- 각 단계는 별도 CapitalRequest다. 실제 지정가로 여지 게이트를 다시 돌리고, 실패하면 SKIPPED다(가격 조정·재배분 없음).
- 레버리지는 입력이 아니다(항목 3). `evidence_score`와 확률은 EVID-04 보정 통과 전에는 크기에 쓰지 않는다(I14).

**2. 공동 배분: 결정적 순서** (v3.1 §D-4, RISK-03 보강)

| 항목 | 규칙 |
|---|---|
| 수행 주체 | campaign 승인 단계(증거금이 필요한 배분). 여지 게이트는 가격만 쓰므로 scenario 단계 |
| 결정적 키 | (rank 주 > 부, 정렬 WITH > NEUTRAL > AGAINST, net_room_r 내림차순, sTF 4H > 1H, 심볼 BTC·ETH·SOL·XRP·BNB, card_id) |
| 배분 | 공동 feasibility(증거금·청산가 합산) 아래에서 키 순서로 탐욕 배분 |
| 탈락 | `CAPACITY_RANKED_OUT{순위, 잔여 증거금}` 기록. 수량을 줄여 통과시키지 않는다(RISK-02, T73) |
| 계좌 모드 | 섀도우 one-way, 심볼당 net 방향 ≤ 1(D-27, I8). 같은 심볼 반대 카드 TRIGGERED = DENY `OPPOSITE_CAMPAIGN_OPEN`(T70) |
| 상관 노출 | 5심볼은 BTC 밀접 상관 1그룹이다. 같은 방향 합산 노출은 측정·표시만 한다(`cluster_limit.enabled=false`, D-8 A군). 증거금·청산 feasibility만 합산으로 검사한다 |

**3. 증거금·레버리지·청산 실행 가능성** (v3.1 §E-6 + 부록 S-13, RISK-05 보강)

| 항목 | 값·규칙 |
|---|---|
| 증거금 모드 | ISOLATED(`venue_bracket.py` docstring "margin_mode is fixed isolated") |
| 섀도우 초기 자산 | 10,000 USDT(`storage/effect_store.py:976` `shadow_seed_equity`, 대표님 변경 가능) |
| Equity_snapshot | init + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현@mark). 미실현 이익은 제외하고 미실현 손실은 반영한다(T132) |
| 레버리지 L* | min(max_leverage 10, 청산가가 E_rt 바깥에 남는 **최고** 레버리지). stop 인자 = E_rt, buffer = stress_slip + 0.5·A_s. L* < 1 → DENY `LIQ_BEFORE_EMERGENCY`. PYRAMID 때는 합산 포지션으로 다시 구한다(T131). 근거: `risk/liquidation.py:67` "highest leverage", Arm A 최저 레버리지 솔버는 증거금을 소진해 1포지션에 갇혔다(`storage/config.py:222-225`) |
| 청산가 | 롱 (q·P̄ − m)/(q(1 − mmr)), 숏 (m + q·P̄)/(q(1 + mmr)), m = q·P̄/L*(`risk/liquidation.py:28-29`) |
| MMR | `mmr_table.v1`(§21-3·§12): BTC 0.004 · ETH 0.005 · SOL 0.010 · XRP 0.006 · BNB 0.010, cum 0, 단일 티어. 심볼 명목 > `venue.max_notional_usdt` → DENY(티어 미상) |
| feasibility | 아래 식. 레이어를 추가할 때와 같은 심볼의 다른 캠페인까지 합산해 다시 검사한다. 위반 = `LIQ_BEFORE_EMERGENCY`(T84) |
| 증거금 물리 한도 | Σ isolated margin + Σ 예상 수수료 ≤ Equity_snapshot. 위반 → `CAPACITY_RANKED_OUT` |
| 삭제 | `risk.liq_distance_k 3`(청산 거리 ≥ k × 논지 무효 거리) |

```
feasible ⇔ |P̄ − liq(Σq, P̄, margin, mmr, cum)| ≥ |P̄ − E_rt| + stress_slip + 0.5·A_s
```

**4. PYRAMID 위험 한도** (v3.1 §F-6, RISK-04 보강)
```
레이어 n:   q_add·(|P_add − E_rt| + slip) + f_m·P_add + f_t·E_rt·q_add + funding_add ≤ 0.5 × R_filled × 0.5^(n−1)
            1차 ≤ 0.5·R_filled, 2차 ≤ 0.25·R_filled, n ≤ 2
캠페인(롱): Σq_i·(P_i − E_rt) + slip·Σq + exit_cost ≤ R0_plan          숏: Σq_i·(E_rt − P_i) + slip·Σq + exit_cost ≤ R0_plan
```
- 적격 사건과 주문 가격(① T ACCEPT 뒤 뒤집힌 구역 리테스트, ② PULLBACK_RESUME)은 §6 MGMT-03이 정한다. 이 조항은 위험 한도만 정한다.
- "직전 레이어 × 0.5" 수량 표현은 삭제했다. `mgmt.add_risk_r`는 위험 감쇠율이다.
- 손실 중 PYRAMID는 0이다. NEUTRAL 캠페인은 PROMOTE 전 PYRAMID 0이다.
- 추가 뒤 평균단가와 현재 반납 위험은 RISK-04 식으로 다시 잰다.

**5. 권한·kill** (v3.1 §F-12 + 부록 S-11의 의미. 함수 위치·스키마는 `ARCHITECTURE.md`가 소유한다)

| 사건 | 동작 |
|---|---|
| 승인 증서 | `RiskApproval`은 campaign 승인 단계의 비공개 생성자로만 만든다. shadow 입력은 `ApprovedOrderIntent{intent_hash, kill_epoch, expiry, reservation_id}`뿐이다(I16). 승인 뒤 kill_epoch가 증가하면 효과를 거절한다. reduce-only는 통과한다(T44) |
| KILL_ENTRIES | 모든 위험 증가 의도를 거절하고 증가 방향 미체결을 취소한다. 관리·감축·ratchet·TACTICAL은 정상이다. 카드는 계산해 why-not에 기록한다(T43) |
| KILL_FLATTEN | KILL_ENTRIES + 전 캠페인 reduce-only EXIT. 래치를 유지한다. 해제 = KILL_CLEAR(대표님)(T88) |
| 텔레그램 /kill 기본 | KILL_FLATTEN. 현행 `storage/kill.py:148` `DEFAULT_EXIT_FLATTEN_PREFIXES`의 의미를 보존한다(D-28) |
| 입력 경로 | 1개 = `operator_command(mode ∈ {KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR}, reason, source)`. Arm A 시기에는 기존 병목 `trip_manual`·`clear_manual`(CLI `kill-manual`·`kill-clear`, 텔레그램 `/kill`·`/killall`·`/killclear`·`/killoff`)이 이 함수를 호출한다. KILL_ENTRIES 수동 입력 = `kill-manual --entries-only`. 명령 문구 변경(P7)은 `AGENTS.md` 개정이라 대표님 지시로만 한다 |
| v3 첫 부팅 | genesis AuthorityState = `KILL_ENTRIES{epoch 1, reason "genesis"}`. 이후 상태는 체크포인트에서 복원한다. inbox 행 중 `requested_at ≥ genesis_at`인 것만 seq 순서로 적용한다(genesis 전 kill-clear는 v3 가동 동의가 아니다). 신규 위험은 KILL_CLEAR 행이 적용된 뒤에만 허용한다(T127) |
| inbox 판독 불가 | 현재 mode가 CLEAR면 `KILL_ENTRIES{reason "inbox_unreadable"}` + 알림. KILL_FLATTEN을 자동으로 푸는 경로는 0이다(T128) |
| 기록 실패 | CLI는 exit ≠ 0, 텔레그램은 실패를 회신한다. `./ctl bot status`는 Arm A epoch와 v3 AuthorityState를 나란히 보이고, 불일치면 경보를 띄운다 |
| D-8 B군 | 설정 키가 아니라 코드 불변식이다. `manual_kill`·`thesis_invalidation`·`data_eligibility`·`liquidity_eligibility`·`duplicate_guard` 접두 키가 있으면 부팅 실패다(T105, I19) |
| 거시 창(D-30) | 창 안 위험 증가 0. 창이 시작되면 증가 주문을 취소한다. 감축·보호는 막지 않는다(I12) |
| 비핵심 심볼 | CORE 5 밖 의도 = `SYMBOL_NOT_ALLOWED`(T45) |
| LLM 폴백 | 입력 instrument_ids ∩ CORE에 한정해 `llm.fallback_block_s` 동안 SCOUT·신규 카드를 보류한다. 교집합이 비면 알림만 한다. 보호·축소는 영향이 없다(T106) |

### RISK-01 · 목적함수와 권한
리스크층은 모든 위험 증가 의도의 유일한 승인자다. 플레이북은 상대적 역할·우선순위·허용 구조·의도를 내며, 리스크층이 실제 목표 수량·명목·증거금·레버리지와 각 레이어의 배분을 결정한다. 구조를 좁혀 수량을 맞추는 역산은 하지 않는다.

유효한 정책 π에 대해 계획 지평 H의 목표는 다음과 같이 둔다.

`G(π) = inf_(P∈U_t) E_P[ log(W_(t+H)^π / W_t) ] / H`

W는 현금+마크 평가손익에서 모든 비용·정산을 반영한 계좌 자산이고, U_t는 현재 증거와 양립하는 예측 분포 집합이다. 실제 미래의 모든 분포를 포함한다고 주장하지 않는다. 파산은 실패한 terminal이며 W≤0을 작은 양수로 바꿔 유한 로그 손익으로 숨기지 않는다. 강건 로그 성장의 연구 근거는 분포 불확실성을 다룰 수 있다는 것이지, 입력 분포가 틀려도 미래 수익을 보장한다는 뜻은 아니다. [S2]

위험 선호는 수학이 유일하게 정하지 못한다. 캠페인 손실 한계·계좌 낙폭 허용·총재고·증거금·스트레스 기준은 버전된 정책으로 등록한다. **D-8 정합(2026-09-16)**: "캠페인 손실 한계" = 포지션 단위 논지 무효화(B, 유지) · "계좌 낙폭 허용"과 heat/cluster 상한 = **자동 차단 게이트로 쓰지 않는다**(측정·표시만, A 제거) · 총재고·증거금·스트레스 = 실행 가능성·회계 계약(유지). 낙폭 제약 Kelly·쿠션 비례 노출(§23-1 #20·#25)은 **연구 후보**이지 운용 계약이 아니다. 낙폭 제한이 있는 Kelly 연구도 성장과 위험의 교환을 다루며 그 확률 보장은 해당 모형 가정 아래의 결과다. [S3]

### RISK-02 · 상대 비교와 무매매
각 상태에서 HOLD를 포함한 허용 행동 집합을 먼저 만든다. 추가 의도는 `ΔG = G(add+protection) − G(hold)`를 비교하고 모든 제약을 충족해야 한다. 종료·감축은 지금부터의 가치와 보호 필요로 판정하며, 이전 손실을 복구해야 한다는 이유는 가치 항이 아니다.

미측정 / 불확실 / 측정된 비양수 / 측정된 양수의 네 상태를 구분한다. 미측정에 검증된 전략과 같은 크기를 일괄 지급하지 않는다. 새 셀은 실제 자본 없는 shadow/replay에서 연구할 수 있다. 별도 모의 연구 정책으로 정한 크기는 ‘검증된 운영 크기’와 다르게 기록한다. 모의 체결 표본은 실체결의 증거가 아니다.

크기를 축소해 최소 주문에도 못 미치면 허용량을 올려 맞추지 않는다. 경제적 순가치가 음수인 거래를 아주 작게 하는 것으로 양수라고 만들지 않는다.

### RISK-03 · 공동 배분
후보를 하나씩 탐욕적으로 승인하기 전에 기존 재고·현재 미체결·공유 자본을 포함한 집합으로 평가한다. 전략별 결과를 합산할 때 같은 원천·앵커·시장사건의 중복 노출과 심볼 간 동시 손실을 포함한다.

| 검사 축 | 요구 |
|---|---|
| 전체 자산 | 현금과 미실현·실현·펀딩·비용의 동일 snapshot |
| 캠페인 | 원 초기 위험·실현·현재 재고·예정 추가·취소중 주문 포함 |
| 심볼/상관 | 같은 논지 중복 제거, 상관 추정 불확실성과 공통 충격 포함 |
| 순/총 노출 | net delta와 gross notional을 별도 제약으로 관리 |
| 체결 용량 | 관측 깊이·참여율·지연·충격의 유효 범위 |
| 마진·청산 | 계약·계좌 모드·구간별 유지증거금·담보·미체결 예약 |
| 보호 | 기존 및 추가 레이어의 잔량·커버리지·관통 위험 |
| 경합 | 승인 이후 다른 체결·취소·규격변경이 생겼는지 |

최종 수량은 모든 제약이 유효한 집합 안에서만 선택한다. 상한을 단계마다 잘라서 전체 해가 항상 최적이라고 주장하지 않는다. 이산 수량·부분체결 때문에 전역 최적 해를 구하지 못하면 해법·목적값·feasible 여부·solver gap/미측정 상태를 기록한다.

초기 구현은 사전 정의한 소수 행동·노출 후보에 대해 공동 경로 평가와 제약 검사를 수행할 수 있다. 이후 연속/혼합정수 최적화로 바꾸더라도 같은 입력·출력·한계 계약을 유지한다. 검증되지 않은 거대 optimizer를 첫 필수 부품으로 만들지 않는다.

### RISK-04 · 추가진입 후 위험은 처음부터 다시 잰다
선형 계약의 새 평균단가는 `P̄_new = Σ(q_i P_i) / Σq_i`다. q와 가격은 같은 계약 단위이며, inverse/quanto 계약에는 별도 평가 함수를 사용한다.

기존 이익을 ‘공짜 위험’으로 쓰지 않는다. 적어도 다음 세 값을 구분한다.

**원 위험 기준:** 캠페인 최초 승인 시의 R0/현금 위험. 복기 분모로 불변이다.

**현재 반납 위험:** 현재 W_t에서 보호 체결·스트레스 경로의 W_s까지 감소하는 금액.

**캠페인 종료 손익:** 원 진입부터 실현·미실현·추가·비용·펀딩을 합친 전체 결과.

`loss_from_now(s) = max(0, W_t − W_s)`

새 구조 스톱에서 원 거래가 이익으로 끝날 수 있어도 현재 평가자산에서는 큰 반납이 될 수 있다. 마크 수익을 확정 담보처럼 두 번 예약하지 않는다. 하나의 미래 경로에서 상충하는 모든 주문이 동시에 체결될 수 있는지까지 검사하고, 가능하다면 그 조합을 최악 상태에 포함한다.

### RISK-05 · 레버리지·증거금·청산
레버리지는 승인된 명목을 담기 위한 증거금 설정이지 독립적인 수익 배수 입력이 아니다. 같은 명목·같은 가격 변화의 가격손익은 레버리지 숫자만 바꿔 늘지 않는다. 반면 마진·청산 가능성은 설정과 계좌 구조에 의존한다.

계약 metadata가 없거나 유지증거금 계산이 불가능한 모의 경로는 ‘청산 안전’이라고 판정하지 않는다. 실제 계정 전용 자료를 가져올 capability가 없는 환경에서는 외부 입력한 규격을 연구 가정으로 표시한다. 현재 시스템이 서명 endpoint를 호출할 수 있다고 가정하지 않는다.

기본 정책에는 신원 없는 무한 위험 확대가 없다. 수익 목표를 달성하기 위해 부족한 거래 수에 레버리지를 추가 곱하거나 일 손실액을 다음 크기에 입력하지 않는다. 모형 변화·유동성 악화·수수료 상승은 같은 불확실성 사유로 두 번 축소하지 않도록 기여 계보를 남긴다.

### RISK-06 · 승인과 보호 우선 경로
Approval은 `intent_hash, policy_version, scenario_revision, portfolio_revision, reservation_id, kill_epoch, metadata_revision, quantities, prices, constraints, expiry`에 묶인 일회용 증서다. 검사와 소진이 한 효과 경계에 있어야 한다. 복구 시 같은 승인으로 경제 효과가 두 번 생기면 실패다.

리스크 의도와 실제 포트폴리오를 바꾸지 않는 읽기·모형 계산은 분리한다. 위험 축소는 신규 엣지 적격성에 막히지 않지만 잔량·신원·전체 포트폴리오 영향은 검사한다. kill은 신규 위험을 막으며 기존 보호와 필요한 정리를 가두지 않는다.

**완료 시험:** 반대 레이어 청산 후 순노출 증가, 동시 승인 자본 중복, 최소 수량 올림 금지, 추가 후 본전 오표시, 부분체결 상태의 한계 위반, metadata 변경, kill 재가동 세대, 오래된 승인 재사용.

---

## §9. 집행·보호·회계·복구

### EXEC-00 · v3.1 지정가·가격 상한·보호 실행·mark·복구 (L4 집행)
이 조항은 EXEC-01~05(v2)와 충돌하면 우선한다. 롱 기준이고 숏은 미러다. 수치는 전부 `# unverified initial`이다. 실제 private endpoint·서명 capability는 없다(`AGENTS.md` §1·§2). 실제 체결이 있었다는 가정 없이 체결을 발명하지 않는다.

**1. 가격 상한 p*** (v3.1 §E-4)
여지 게이트(D-17·§5 SC-CORE)의 `net_room_r(P) ≥ room_min_r[정렬] ∧ target ≥ 3·cost`를 주문가 P에 대해 정확히 푼 값이다. 모든 진입·추가 주문가는 롱 `≤ min(cap, p*)`, 숏 `≥ max(floor, p*_short)`다(I17).
```
fund_rate = max(0, f_pay_est) × H_exp / 8h      H_exp = cost.expected_hold_bars × sTF 시간. 추정 없음 → 0.01%/8h 방향 무관 지불 가정
r         = room_min_r[정렬]
p*_long   = [T1_near(1 − f_t) − slip + r·(E(1 − f_t) − slip)] / [1 + f_m + fund_rate + r(1 + f_m)]
p*_short  = [T1_near(1 + f_t) + slip + r·(E(1 + f_t) + slip)] / [1 − f_m − fund_rate + r(1 − f_m)]
3·cost 하한(롱): p ≤ [T1_near(1 − 3f_t) − 3·slip] / (1 + 3f_m + 3·fund_rate)
```
- 수수료는 maker 0.0002 · taker 0.0005다(`app/fees.py:57-58`). 비용은 한 번만 센다. 진입 수수료는 손실 쪽(u)과 이익 쪽(cost)에 각각 한 번 들어간다.
- p*는 가격에 비례하는 수수료·펀딩을 포함한 정확한 선형해다. p* ±1틱에서 게이트 통과·실패가 정확히 갈린다(T98).
- 게이트는 이익 폭 W의 하한만 보장하는 필요조건이다. 손익분기 적중률 p_be = L/(L + W)이고, W 0.8 · L 1.0이면 55.6%다. 러너 기여는 넣지 않는다. 실제 적중률·평균 손실·러너 기여는 EVID-00 1급 지표로 잰다.

**2. 단계별 주문 가격·시간 상자** (v3.1 §E-1 가격 열·§H-1 `exec.time_box`. 자격 사건은 §5 SC-CORE 단계표가 정본)

| 단계 | 주문 가격(post-only 페그) | 시간 상자 | 취소 조건 |
|---|---|---|---|
| SCOUT · SB | min(best_bid, hi + 0.15·A, p*) | 트리거 5m 3봉 | sTF RISK · 짝 TRIGGERED · TTL · 거시 창 · kill · mark가 E 관통 |
| SCOUT · RB | min(best_bid, hi + 0.15·A, p*)(리테스트 띠) | TRIGGERED·BREAK_FAIL·TTL까지 | 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD · 거시 창 · kill |
| SCOUT · RF·SX | max(best_ask, lo − 0.15·A, p*_short) | RF는 SB, SX는 RB와 같음 | 미러 |
| CONFIRMATION | SB·RF = SCOUT와 같은 페그, RB·SX = 뒤집힌 구역 띠 min(best_bid, hi + 0.15·A, p*) | 1 sTF봉 | 위 + 단계 여지 재검사 실패 |
| CONVICTION | min(best_bid, build_zone_hi, p*) | 1 sTF봉 | 위 + RISK |
| PYRAMID ① | min(best_bid, T.hi + 0.10·A_pin, p*) | 3 sTF봉 | MGMT-03 |
| PYRAMID ② | 조정 내부 LH + 0.10·A_pin(상한 +0.15·A_pin, p*) | 1 sTF봉 | MGMT-03 |

- `exec.chase_cap`(구역 경계 + 0.25·ATR_trigger)은 삭제했다. 상한은 `exec.peg_cap` 0.15·A_s와 p* 중 작은 값이다.

**3. 주문 위생·체결 모형** (v3.1 §E-5)

| 항목 | 규칙 |
|---|---|
| 게시 | post-only. 시간 상자 안에서 최우선 호가에 재페그하고 상한은 min(cap, p*)다. post-only 거절이면 다음 틱에 재페그한다 |
| TRIGGERED | 미체결 SCOUT를 취소하고 CONFIRMATION만 게시한다. 같은 가격에 75%가 쌓이는 것을 막는다(T68) |
| 스윕 심화 | 게시~체결 사이 스윕이 E 산출값보다 깊어지면 cancel/replace로 E·q를 다시 구하고 게이트를 다시 돌린다(실패 → 취소). mark가 E를 관통하면 취소한다(T97) |
| 체결 3-arm | TOB(가격 도달) · trade-through(가격을 관통해야 체결, 보수 arm) · 큐 모형(aggTrades READY 구간만, 현행 `execution/queue_model.py` 의미 계승) |
| BOOK 결손 | 페그 없이 경계 고정가(롱 min(hi + 0.15·A, p*), 숏 max(lo − 0.15·A, p*_short)). 체결 arm은 TOB·trade-through만(큐 arm 불가) |
| taker | 기본 0(D-31). EXEC-02 maker 체결확률이 "측정됨"인 셀의 실험 arm만 |
| EXIT 내부 순서 | 증가 주문 취소 → reduce-only 청산 → 보호 재무장. 같은 틱에 논지 EXIT와 미체결 CONFIRMATION이 겹치면 증가 취소가 먼저이고 결정은 1개다(T99) |
| 역사실 | 결정마다 maker 경로 / taker형 섀도우 경로 / 무거래 경로를 기록해 집행 알파와 전략 알파를 분리한다 |
| LimitPricePolicy 입력 | 공정가·microprice·spread·top-N 불균형·큐 추정(`D_ESTIMATED`)·여지·긴급도·카드 잔여 수명·이벤트/유동성 상태 |

**4. 보호 2선 실행 모형** (v3.1 §F-2·부록 S-03, EXEC-04 보강. 선을 언제 올리는지는 §6 MGMT-05가 정본)

| 선 | 판정 입력 | 발동 | 체결가(롱) |
|---|---|---|---|
| S_close | sTF 확정 종가 | 종가 1봉이 선 너머 | 다음 결정의 reduce-only 청산 |
| E_rt | mark 1m high/low | 관통(거래소 상주 STOP_MARKET, workingType=MARK 모형) | min(E_rt, 관통 1m 봉 시가) − 비관 slip |

- 두 선 모두 후퇴하지 않는다. `ProtectionState{close_stop, realtime_stop}`의 각 필드가 자기 no-retreat version과 CAS를 가진다(I6).
- 보호 판정기는 순수 함수이고 map·scenario·campaign reducer와 독립이다(I20). 커널 step의 ③ 단계(봉 적용 ④보다 먼저)에서 평가하고, 심볼별 fault domain으로 격리한다. 프로세스가 죽으면 supervisor가 체크포인트에서 같은 함수로 보호 전용 커널을 띄운다.
- S_close ratchet으로 생긴 새 E_rt는 다음 1m 경계의 ③부터 적용한다. E_rt는 오르기만 하므로 지연은 최대 1m이고 보수적이다.
- 같은 1m 경계에서 E_rt 관통과 R6(종가 S_close 너머)이 함께 나면 ③ 보호가 먼저 체결되고 R6은 재고 0으로 no-op이다. 결정 묶음은 1개이고 재생 해시는 같다(T130).
- 봉 중간 반납 상한은 S_close − E_rt = 0.5·A_pin + slip이다. 보호 미검증 상태가 `prot.unverified_alert`(5분)를 넘으면 알린다.

**5. mark 원천 사슬** (부록 S-12)

| 순위 | 원천 | 1m OHLC 생성 | 태그 | 이 호스트 |
|---|---|---|---|---|
| S1 | WS `markPrice@1s` | 1초 집계 | MARK_WS | no_delivery(ctl census) |
| S2 | REST `premiumIndex` 5초 폴링 | 샘플 극값 | MARK_SAMPLED | 작동. 가중치는 I34-a에서 확인 |
| S3 | REST `/fapi/v1/markPriceKlines` 1m | 공식 1m | MARK_OFFICIAL | 미확인. v3 `PublicEndpoint` 허용목록에 신규 등록 필요 |
| S4 | REST `klines` last 1m | 공식 last | LAST_1M(B_RECONSTRUCTED) | 작동(Arm A 사용) |

- 닫힌 1m 봉마다 판정한다. 마감 시점 판정 원천은 S1, 없으면 S2다.
- S2만 있는 분은 `trigger = S2 관통 ∨ S4 관통`(보수 합집합, 태그 `PROT_UNION`)이다. 샘플은 봉 중간 극값을 놓치기 때문이다.
- 마감 +60초 안에 S3를 받았고, S3가 관통을 보이는데 앞선 판정이 놓쳤으면 소급 체결 `_LATE`를 기록한다. 체결 키는 (campaign, stop_version) 멱등이다. 체결가는 항목 4의 식을 그 분에 판정한 원천으로 계산한다.
- 한 분에 대해 마감 +60초까지 S1~S4가 모두 없으면 해당 심볼은 신규 0(`MARK_UNAVAILABLE`) + 알림이다. 원천이 복구되면 밀린 분을 순서대로 판정한다. 미평가로 남는 분은 0이다(T129).
- 원장에는 원천 전이(`ProtectionSourceChanged`, 히스테리시스 60초)만 기록한다. 분마다 쓰지 않는다.
- 재생: 과거 = 아카이브 markPriceKlines 1m(A_OFFICIAL). 라이브 녹화 Tape = 녹화된 원천 그대로. 과거 mark가 없으면 last 1m을 `B_RECONSTRUCTED`로 쓴다.

**6. 재기동 복구·격리** (v3.1 §C-8·§F-12, EXEC-05 보강)
1. 체크포인트에서 `LsmState`(동결 기하·계수)와 캠페인 핀을 복원한다.
2. 정지 중 마감된 봉은 순서대로 처리한다(available_at = received_at, LATE).
3. **소급 진입은 0이다.** 정지 중에 시간 상자가 끝난 단계는 게시하지 않는다(T93).
4. **소급 위험 축소는 즉시 한다.** 정지 중 성립한 논지·구조선 청산을 복구 첫 결정에서 실행한다(`*_LATE`).
5. E_rt는 mark 1m 백필로 소급 체결을 판정한다. 체결가는 재생과 같다(T47).
6. fingerprint 규칙은 §12 PARAM-00(변경 등급 2개)을 따른다.
7. 정합 전 신규는 0이다.
- 독소 사건: 같은 event_id에서 3회 panic이면 `EventQuarantined{event_id, symbol, panic_hash}`를 기록한다. 해당 심볼의 scenario·campaign reducer만 동결하고 보호 판정·알림은 계속한다. 격리 사실은 재생 hash에 들어간다(T104).

### EXEC-01 · 가격 기준을 분리한다
셋업·확정봉 사건은 관측 계약의 가격, 의사결정 비용 기준은 지정된 mid, 시장가 모의 실행은 bid/ask와 깊이, 평가자산·청산은 mark 및 계약 평가 규칙을 사용한다. 서로 같을 수 있어도 다른 필드이며 자동 치환하지 않는다.

TriggerEvent에는 어떤 가격·시각·원천을 썼는지 저장한다. 승인 뒤 실행가능 가격이 달라지면 허용 구역·비용·위험을 재검사한다. ‘과거에 트리거가 맞았다’는 이유로 지금 밴드 밖에서 임의 추격하지 않는다.

### EXEC-02 · 경로를 총비용으로 비교
시장가·수동 지정가·분할 실행·대기 취소는 같은 후보·목적 수량·의사결정 시각·평가 지평에서 비교한다. 트리거가 빨리 소멸하는지, 리테스트를 기다릴 수 있는지가 경로의 기본 성격이다.

간단한 전량체결/미체결 두 상태의 설명식은 `C_wait = p C_filled + (1−p) C_fallback`이다. 실제 모델에서는 부분체결 수량·각 시점 가격·비용·잔량 대기·취소 경합을 경로별로 적분/시뮬레이션한다. p 하나로 부분체결 경제를 대체하지 않는다.

C에는 같은 기준 mid 대비 체결가격 차이, 수수료, 지연·기회비용, 역선택/후속 가격 경로를 **중복 없이** 포함한다. 수수료 차이가 0이어도 다른 항이 다르면 지정가가 유리할 수 있으므로 수동 선택을 자동 금지하지 않는다.

지정가 통계가 없으면 ‘열위’가 아니라 ‘미측정’이다. 별도 연구용 모의 주문으로 경로를 관측해 bootstrap 순환을 끊되 그 표본이 모델 산출이라는 사실을 유지한다. 충분한 근거가 없는 경로는 검증된 정책의 대안으로 승격하지 않는다.

### EXEC-03 · 모의 체결의 한계와 스트레스
시장데이터 재생에서는 보낸 가상 주문이 과거 시장을 바꾸지 못한다. 호가 queue·지연·부분체결의 가정에 따라 결과가 달라질 수 있다는 점은 HftBacktest 공식 문서에서도 명시한다. 따라서 queue 앞쪽이라고 임의 가정하거나 touch=fill로 단정하지 않는다. [S8]

기본·불리한 지연·낮은 지정가 체결·높은 충격/수수료·펀딩 스트레스 결과를 함께 보고한다. 스트레스 범위는 실측/규격 또는 명시한 연구 가정이고 실제 분포 상한이라는 보장이 아니다. OHLCV-only 구간은 증거 등급을 낮추며, 같은 봉 손절·익절 동시 도달은 더 높은 시간 해상도의 체결·호가 자료로 순서를 확인하거나 보수적 분기와 모호성을 남긴다.

### EXEC-04 · 주문과 보호의 상태기계
`INTENT_DURABLE → APPROVED → SUBMIT_PENDING → ACK/WORKING → PARTIAL/FILLED/CANCEL_PENDING/CANCELED/REJECTED/EXPIRED → RECONCILED`

취소 요청과 체결은 경쟁한다. 늦은 체결은 삭제하지 않고 실제 재고로 기장한 뒤 보호·정리한다. ACK는 체결이 아니고 FILLED 응답을 못 받았다는 것이 미체결의 증명도 아니다.

최초·추가의 실제 체결량마다 보호 의무가 생긴다. 기존 보호 취소와 새 보호 생성 사이에 보호 공백이 생길 수 있는 순서를 검사한다. paper 내 원자적 이벤트라도 외부 거래소의 원자성으로 일반화하지 않는다. 보호 미정합 상태에서는 새 위험 증가를 막고 정합·정리 경로를 우선한다.

Hedge 모드와 one-way 모드는 같은 주문 플래그로 처리하지 않는다. Binance 문서에서는 positionSide와 reduceOnly 사용 제약을 별도로 정의한다. 이 문서는 그 의미를 모의 어댑터에 반영할 설계만 요구하며 실제 주문 endpoint 사용을 추가하지 않는다. [S9]

### ACCOUNT-01 · 회계 항등식
선형 계약·동일 결제 통화의 예:

`Wallet_t = Wallet_0 + deposits − withdrawals + realized_price_pnl − fees + signed_funding − other_cash_costs`

`Equity_t = Wallet_t + unrealized_price_pnl(mark_t)`

격리 증거금 이동·예약은 자산 자체의 손실이 아니다. 실현손익은 체결가격 기준이고, 이미 그 가격에 반영된 spread/slippage를 현금 비용으로 다시 빼지 않는다. 결정 mid 대비 실행비용은 진단용 별도 분해표로 둔다. 기간말 예상 청산비용을 차감한 자산은 표준 mark 자산과 다른 지표다.

캠페인 손익·전략 귀속·계좌 손익 합계는 내부 이전·기여 배분을 제거한 뒤 대사된다. 같은 계좌에서 한 전략이 가상으로 다른 전략에 재고를 넘겼다면 이를 외부 체결·추가 독립 수익으로 만들지 않는다. partial close를 독립 승리 거래로 쪼개 성공률을 올리지 않는다.

### EXEC-05 · 복구 계약
이벤트는 덧붙이기 전용으로 저장하고, 상태는 이벤트+스냅샷으로 재생 가능해야 한다. idempotency key는 사건·레이어·의도·정책 revision을 구분하되 재시도만으로 새로운 경제 효과 키를 만들지 않는다.

복구 매트릭스는 승인 직후, 모의 제출 직후, 응답 유실, 부분체결 직후, 취소중 체결, 보호 재무장 직전, raw 기록 실패, 디스크 full, 오래된 snapshot 복원, metadata 변경을 포함한다. 어떤 경계에서 죽어도 재고·잔량·예약·보호가 대사되거나 명시적 정합 대기로 닫혀야 한다.

**완료 시험:** 순손익 항등식, 비용 이중 차감 없음, 세대/판본 불일치 차단, 손실/청산 terminal 보존, partial fill·late fill 재현, 보호 잔량 대사, 동시 소비에서도 효과 1회.

---

## §10. 알파를 찾는 검증 인프라

### EVID-00 · v3.1 검증 사다리·holdout·절제 축·1급 지표 (D-20·D-21·D-32~D-36)
**같은 커널로 재생한다.** 재생·백테스트·라이브 섀도우는 `rust/crypto-runtime`의 한 상태전이를 쓴다(`ARCHITECTURE.md` §5). 같은 Event Tape + 같은 semantic fingerprint + 같은 패키지 집합 → 같은 decision hash(T38). 불일치는 어느 계약 축이 달랐는지(divergence axis)를 남긴다.

**순서(PLAN I33)**: ① 자료 무결·PIT ② 지도 Python 참조구현 parity(지도만. 옛 무기 parity는 하지 않는다) ③ 카드 단독(standalone, 심볼별 $10k 격리) ④ 절제(ablation) ①~⑲ ⑤ 레짐 버킷(D1 UP/DOWN/RANGE) ⑥ 비용·펀딩·슬리피지 스트레스 ⑦ 공유 자본 5심볼 $50k ⑧ historical FINAL 1회 개봉(holdout 원장) ⑨ 전방 섀도우 P6(진입 = D-33: M0 PASS ∧ M1 ≠ FAIL) ⑩ Arm A divergence census I36(비게이트, D-36).

**P5 산출은 3값이다**: PASS / FAIL / `INCONCLUSIVE_NO_UNTOUCHED`. `INCONCLUSIVE_NO_UNTOUCHED`면 P6 진입은 허용하되 목적을 M1 forward-shadow 측정으로 한정한다.

**M1 판정 대상** (부록 S-07)
- 대상 = `policy_fingerprint`(SemanticFingerprint에서 `latency_model_version`을 뺀 해시. latency는 Tape 속성)이며 capability mask = **H1 tier**{BOOK: MISSING, aggTrades 수신시각: MISSING, TEXT: MISSING, mark: A_OFFICIAL 아카이브 또는 B_RECONSTRUCTED}다.
- full-tier(호가 페그·큐 arm) 정책은 M1 PASS를 승계하지 않는다. 호가 페그는 체결률과 역선택을 바꾸는 정책 변경이기 때문이다.
- I34-b 1차 운용 정책 = H1 mask fingerprint다. 라이브에서도 호가를 결정에서 가리고 경계 고정가를 쓴다. full-tier fingerprint는 I34-b 시작 시각에 자기 forward 창을 선언해야 한다(`declare-forward`).
- EVALUATION_WINDOW 소비자는 I36·T38(라이브 Tape 재생 = 라이브 원장 체인)로 한정한다. 대상 = soak 5일 Tape, 상한 1.5GB.

**holdout 원장과 분류** (D-34·D-35, 부록 S-08)
- 원장 = `config/v3/holdout_ledger.jsonl`(git 추적, `prev_sha256` 체인). writer = `crypto-runtime holdout` 하나. 행 변조는 부팅 실패다(T123).
- 분류 4값 = BURNED / RESEARCH / VALIDATION / FINAL_UNTOUCHED. 단위 = (심볼, 시간창)이며 venue와 무관하다.
- **세션 기록으로 열람 여부를 확정할 수 없는 (심볼, 창)은 BURNED다.** BURNED 창 안의 FINAL 개봉·로드 요청은 로더가 거부한다(T134).
- BURNED 시드(I21-a에서 등재, C10-11):

| id | 심볼 | 창 | 식별·근거 |
|---|---|---|---|
| B01 | BTC | 2020-01-01~2024-12-31 | `session_20260916T154512Z_lab_5y_actual.md:4` Kraken XBTUSD 15m |
| B02 | BTC·ETH·SOL | support_bounce 1h 5년(정확한 날짜 미확인, B03에 포함되는 것으로 보수 처리) | v3.1 §H-0 |
| B03-01 | BTC | 2021-06-02~2026-07-30 | `BTCUSDT_2021-06-02_…_0cab132a439e`. manifest 없음 → I21-a에서 디렉터리 트리 sha256 |
| B03-02 | BTC | 2021-08-01~2026-07-30 | `…c2eb4576c7f9` digest `f490a1492feeaf3a…` |
| B03-03 | ETH | 2021-06-02~2026-07-30 | `…a1a8ee8aadf8`. manifest 없음 |
| B03-04 | ETH | 2021-08-01~2026-07-30 | digest `b3ac144e13a55380…` |
| B03-05 | ETH | 2021-12-01~2026-07-30 | `a8d19119d0294c5a…` |
| B03-06 | ETH | 2026-08-02~08-31 | `8c8d5c585f9761a9…` |
| B03-07 | ETH | 2026-08-25~08-31 | `1b5adfc62a121a48…` |
| B03-08 | ETH | 2026-08-29~09-04 | `59d9ce02acc3263a…` |
| B03-09 | SOL | 2021-06-02~2026-07-30 | `…fc72f95d9b3e`. manifest 없음 |
| B03-10 | SOL | 2021-08-01~2026-07-30 | `c1b6a5940fe5d739…` |
| B03-11 | SOL | 2021-12-01~2026-07-30 | `a619e86d77972f2c…` |
| B03-12 | XRP | 2021-06-02~2026-07-30 | `…1713db415e28`. manifest 없음 |
| B03-13 | XRP | 2021-08-01~2026-07-30 | `3086ab30de66b2c8…` |
| B03-14 | XRP | 2021-12-01~2026-07-30 | `bcb1d9bc32942078…` |
| B04 | BTC·ETH·SOL·XRP | 2026-08-12T17:00Z~2026-09-16T04:30Z | LAB Phase-1 frozen manifest |
| B05 | 5심볼 전부 | min(Arm A 저장소 최초 행 시각, 로그 최초 start 마커 2026-08-08T06:30:07Z, 세션 기록 최초일 2026-05-25T00:00Z) ~ `T_stop_final`(열린 구간). 측정 전 기본 시작 = 2026-05-25T00:00Z | Arm A 노출 창. 저장소 최초 행은 I21-a에서 인덱스 MIN 조회(전체 스캔 금지) |
| B06 | BTC | 2026-09-18(fixture, B05 안) | v3.1 FX-0918-A/B |
| B07 | 미확인 | CORE_BO50 TEST 창 | 날짜 미확인 → I21-a에서 세션 파일로 확정 |
| B08 | 4심볼 | 2025-04-01~09-30 LAB FINAL · 2025-03-27~31 격리 | `phase2_prereg_v1.md:25-26`. v3 사용 금지(D-34) |

- `T_stop_final` 확정 조건: `./ctl bot status` "미가동" 실측 + 그 시각부터 24h 동안 `crypto_ctl start` 마커 0. 확정되면 `T_stop_final` = 마지막 "runtime phase -> stopping" 시각이다. 현재 후보 = 2026-09-23T05:24:01Z(14:24:01 KST). 확정 전에는 측정할 때마다 "~ 측정 시각(KST 병기)"으로 연장한다.
- 2025-01-01~12-31 중 B08 밖 구간은 세션 기록으로 열람 여부를 확인한 뒤 분류하고, 확정할 수 없으면 BURNED다.
- 결과: B03이 BTC·ETH·SOL·XRP의 2021-06-02~2026-07-30을 덮으므로 Binance perp에서 남는 FINAL 후보는 2021-06-01 이전과 BNB(B05 이전 구간, 노출 여부는 I21-a에서 확인)뿐이다.

**historical FINAL(D-35 (a))**: Kraken 2018-01-01~2019-12-31 BTC/ETH/XRP(현물 USD, H1 tier) + I21-a가 확정한 미노출 Binance perp 셀(BNB, 2021-06-02 이전 ETH/SOL/XRP)을 같은 1회 개봉으로 잠근다. 선행 조건 = LAB Phase-2 ERA-A를 2013-10-06~2017-12-31로 줄이는 prereg v2. 채택되면 forward 창은 보강 증거로 강등된다. 셀 조건:
- 한 셀 안에서 지도와 체결 모의는 같은 venue 시리즈를 쓴다.
- 4H는 Kraken 1h native에서 결정적으로 리샘플한다(Kraken 240m native는 2024년부터만, `phase2_prereg_v1.md:29-31`).
- 1H 봉 결측률 > 5%인 (심볼, 연) 셀은 `DATA_UNAVAILABLE`로 뺀다. 1m 결측은 봉 단위로 5m 폴백 태그를 붙인다.
- 비용은 Binance 선물 fee(`app/fees.py:57-58`), 펀딩은 0.01%/8h 지불 가정, mark는 last 1m(B_RECONSTRUCTED)이다.

**Arm A 비교(D-36)**: 기준선 창 = 2026-09-18T08:07Z ~ 2026-09-22T22:40:29Z(`logs/v3_runtime.log:2709603` "runtime phase -> stopping", 닫힘). I36 = 기준선 창 입력으로 v3를 재생한 결과 대 봉인한 Arm A 원장(같은 기준선 창)의 divergence census이며 게이트가 아니다. Arm A 라이브와 Arm A forward 재생은 하지 않는다(과거 Arm A 재생 run 1개 = 22GB). 22:40:29Z ~ `T_stop_final` 구간은 "기준선 밖·BURNED 안"이다.

**튜닝 규약** (v3.1 §H-0, 부록 S-17)
- R07 사전 등록 목록(R07-a, §12 PARAM-00)에서만 선택한다. 시행 수 N = 38이고 DSR의 N으로 쓴다. RESEARCH 창에서 1요인씩 돌리고, 상호작용 모서리(⑦×⑧×⑭)만 소규모 요인 실험을 한다. VALIDATION에서 선택안 대 기준을 1회 확인하고 동결한 뒤 FINAL은 1회만 본다.
- DSR/PBO를 보고한다. purge/embargo = 최대 보유 지평. **결과를 본 뒤 격자를 바꾸지 않는다.** 목록 밖 config_hash로 재생을 요청하면 거부한다(T135).
- 선택 기준(사전 등록): RESEARCH 창 D-1식 일 로그수익 하한(arm ③)의 DSR 조정값 최대. 동률이면 바뀐 파라미터가 적은 쪽.
- R05·R07은 RESEARCH/VALIDATION 창만 쓴다. 산출 해시는 FINAL 개봉 전에 fingerprint에 동결한다.
- 파라미터 변경은 RESEARCH 창 사건 표본 ≥ 20건(사전 등록)에서 같은 방향 개선이 있을 때만 가능하다. 선택에 쓰지 않는 귀속 절제(①~⑥, ⑪)의 결과로 동결 설정을 바꾸는 것은 사후 확장이라 금지한다.

**fixture 강등** (SAF-14)
- BTC 2026-09-18 사례는 이 설계에 사용된 사건이므로 `CONTRACT_REGRESSION_FIXTURE`다. FX-0918-A(실측 지도·실측 봉)와 FX-0918-B(주입 지도·합성 계약 벡터)로 나눠 동결한다(TEST-03).
- 두 fixture는 **사전 등록 config 1회 실행 보고**이며 게이트가 아니다(T100·T101). fixture를 통과시키려고 파라미터를 바꾸는 것은 금지한다.
- 복기 문서의 27.7R/35R 가정값은 M1 edge·파라미터 선택·holdout 성과에서 제외한다.

**절제 축**

| 절제 축 | 끄면 / 대안 arm | 답하는 질문 |
|---|---|---|
| ① 지도(D1 이상 레벨) | 4H·1H 구역만 | 큰 봉 지도가 끝물 진입을 실제로 줄이는가 |
| ② 여지 게이트 | 카드 무제한 생성 | 거래 수 감소 대비 R 개선이 있는가 |
| ③ 단계 진입 | 단일 진입 100% | 스테이징이 비용 대비 유리한가 |
| ④ 불타기 ①② | 추가 없음 | 추가 레이어의 한계 R(marginal R) |
| ⑤ 정렬별 러너 | 고정 TP 40/60 | 러너가 추세일 수익을 실제로 늘리는가 |
| ⑥ sTF 관리 | 3분봉 관리(현행 방식) | 관리 자(尺)의 차이 |
| ⑦ 러너 규칙(D-25) | 기본 C / A / B(사건형 BE) / 하위 TF 트레일 | T1 REJECT 때 러너 처리의 기대값 차이 |
| ⑧ 거부형 논지(D-23) | 기본 2봉 / 1봉 | 휩쏘 생존과 손실 크기의 교환 |
| ⑨ 돌파형 ACCEPT 후 논지(D-23) | 기본 뒤집힌 구역 2봉 / mid 1종가 | 같은 교환(돌파형) |
| ⑩ 가격 배치 | 기본 경계 페그 0.15 / 0.35 / 0.5 / 하반부 / RETEST_HOLD 확인 뒤 게시 | 체결률과 역선택(AS)의 교환 |
| ⑪ R 분모 | 기본 E / I | 크기 차이의 귀속(선택에 안 씀) |
| ⑫ T1_NEAR_REJECT(D-26) | 기본 켬 / 끔 | T1 직전 반납 회수 효과 |
| ⑬ AGAINST T1 실현(D-26) | 기본 100% resting / 50% resting + 50% REJECT 조건부 | 역방향 캠페인의 러너 가치 |
| ⑭ 지도 밀도(D-32) | τ_max · churn · 단일 상위 TF 피벗 blocking | 카드 생성률과 카드 품질 |
| ⑮ TACTICAL 위치(D-26) | 기본 T1_near + 0.10·A / −0.10·A(선행) / +0.25·폭 | 익절 체결률 |
| ⑯ 구역 기하(D-29) | 기본 sTF 투영 / 지도 원폭 + ε uncertainty(c_eps 1.0) | 논지선·비상선 역전 제거 효과 |
| ⑰ R7 상위 TF 반대 구조(D-38) | 기본 THESIS_DEGRADE 강등 / EXIT(`HTF_REVERSAL`) | 조기 손절 대 반납 |
| ⑱ RANGE 출처 SB·RF(D-37) | 기본 주 카드 / 부 카드 | PB04 가설의 실측 |
| ⑲ RANGE 출처 캠페인 구조 ratchet | 기본 MGMT-05 적용 / ratchet off(레인지 트레일 금지) | 레인지 트레일의 비용(R07 잔여, M1 이후) |
| ⑳ 컨텍스트 펀딩(I38-a) | 기본 실제 펀딩(FUNDING READY) / 끔(0.01%/8h 가정) | 실제 펀딩의 비용 판정 기여 |
| ㉑ 컨텍스트 증거 RF3·RF4·RF6(I38-a) | 기본 카드 증거 기록 / 끔 | 포지셔닝·테이커 증거의 기여 |
| ㉒ 컨텍스트 미세구조 체결 흐름(I38-a) | 기본 CVD·테이커 비중 / 끔 | 체결 흐름 증거·SCOUT 경로의 기여 |
| ㉓ 자체 청산맵(I38-b, 생산자 7) | 기본 카드 증거 `LIQ_PRESSURE` / 끔 | 청산 밀집 구역 증거의 기여(지지이탈·저항돌파 = 지지, 지지반등·돌파실패 = 반대 가설 — 반대 해석 '쓸고 되돌림'도 비교) |
| ㉔ 이벤트 창(I38-c, D-30) | 기본 켬 / 끔(정본 개정 없이 운용 불가 — 비교 전용) | 발표 창 진입 금지의 비용·이득 |
| ㉕ 거시 레짐 증거(I38-c) | 기본 카드 증거 `MACRO_REGIME` / 끔 | RISK_ON/OFF 증거의 기여(BTC = 광의 시장 베타 가설, §21-2) |
| ㉖ 거시 서프라이즈 증거(I38-f) | 기본 카드 증거 `MACRO_SURPRISE`(발표 뒤 24h, Kalshi `MARKET_IMPLIED` 대비 초판 z) / 끔 | 발표 서프라이즈 증거의 기여 |
| ㉗ 텍스트 층(I38-d, §19) | 기본 카드 증거 `EVENT_IMPACT` + 폴백 보류 / 끔 | 뉴스·공시 분류의 기여(전진 수집 뒤) |
| ㉘ 옵션 컨텍스트(I38-e) | 기본 카드 증거 `VOL_REGIME`(DVOL 백분위)·`OPTIONS_GAMMA`(구역 안 감마 벽) / 끔 | 변동성 레짐·감마 벽 증거의 기여(GEX 부호 규약은 미 지수옵션 실증 — 크립토 미검증) |
| ㉙ 거래소 간 컨텍스트(I38-e) | 기본 카드 증거 `CROSS_VENUE`(코인베이스 프리미엄) / 끔 | 거래소 간 괴리 증거의 기여 |

**1급 지표(EVID-05에 추가)**: 회전율·거래/일 · 수수료/총이익 비율 · R 분포(캠페인, R_E와 R_I 병기) · 포획률·반납률(실현 / peak MFE, 규칙 아닌 지표) · 레벨 적중 통계(TF별 반등·이탈·돌파·실패 비율 = 보정 재료) · **끝물 롱 회피 건수**(MAJOR 저항 근접 상승 눌림에서 카드 미생성) · 좋은 거래 오거절(카드 없어 놓친 ≥ 2R 이동) · 카드 생성률(심볼·sTF·월, D-32) · 카드 생존·무효·만료 · 승격 횟수와 결과 · 불타기 한계 R · 러너 기여 · 정렬 버킷별 손익 · 접근 성격별 적중률 · 비용 스트레스 곡선. 집행 지표(v3.1 §E-8):

| 지표 | 정의 | 용도 |
|---|---|---|
| p_fill(카드·단계·배치) | 체결 수 / 주문 수 | 배치 절제 ⑩ |
| AS(역선택) | E[R_cf 미체결] − E[R 체결]. R_cf = 트리거 시점 taker 역사실 | AS > 0이면 체결이 실패 경로에 몰림 |
| 단계 EV | p_fill·(E[R 체결] − c_m) 대 E[R_taker] − c_t | taker 후보 판정(측정 셀만) |
| 구축률 | R_filled / R0_plan 분포 | 단계 진입 실현성(절제 ③) |
| 역사실 MFE/MAE | 미체결 주문의 이후 경로 | 배치 판정 |

**조기 경제성 판정(C50-14, 부록 S-18)**: 50% 눈금의 check다. 보고서가 나오면 green이고, 판정 결과는 60% 착수를 막는 조건으로만 쓴다.
- 명령: `crypto-runtime replay --stage scenario --run-manifest <m>`. map·scenario만 돌리고 캠페인·섀도우는 0이다.
- 범위: 5심볼 × {1H, 4H}. 창은 BURNED ∪ RESEARCH만 쓴다. VALIDATION·FINAL은 로더가 거부한다.
- 카드별 산출: 생성 시각, 정렬, rank, 생성 시 net_room_r, T1_near, E, TRIGGERED 시각, 그리고 TRIGGERED 이후 1m 봉에서 먼저 닿은 쪽(T1_near 선도달 / E 선도달 / horizon_bars 안 미도달 TIMEOUT). 같은 1m 봉에 둘 다 닿으면 E 선도달로 센다(보수).
- 리포트(`python/src/crypto_research/early_edge.py`): (심볼, sTF, 정렬)별 n, T1 선도달률 p̂(Wilson 95%), E 선도달률, TIMEOUT률, 중앙 net_room_r W̃, 월당 카드 수.
- **사전 등록 계속 조건**: WITH ∧ PRIMARY 카드를 심볼·sTF에 걸쳐 합쳐 `n ≥ 30 ∧ p̂ ≥ p_be(W̃) − 0.05`, `p_be = 1/(1 + W̃)`(W̃ 0.8이면 50.6%). n < 30이면 D-32 결정을 요청한다. p̂ 미달이면 60% 착수 전에 D-24·D-32 결정을 요청하고 그동안 막대는 50%에 멈춘다.
- 한계: 체결·러너·비용 경로를 뺀 필요조건 선별이며 M 판정이 아니다. 결과를 보고 R07-a를 설계하는 것은 RESEARCH 창에 한해서만 허용한다.

**보정(R05)**: `evidence_score` 버킷별 실현 결과, 레벨 강도 튜플 대 실제 반응, 접근 성격 대 결과를 오프라인으로 측정한다. reliability·Brier가 기준을 통과한 (카드 종류 × sTF × 정렬) 셀에서만 `calibrated_probability`를 채우고 크기 배수 입력으로 승격한다(EVID-04).

### EVID-01 · 연구 단위
알파는 지표 개수·전략 개수가 아니라 **실행 가능한 의사결정의 비용 후 추가 가치**로 검증한다. 시장 수익에 노출되어 번 것과 전략 고유의 조건부 효과를 비교한다. 공유 자본·동시 포지션·잔량을 제외한 독립 백테스트 수익 합계를 계좌 성과로 쓰지 않는다.

기회 단위는 같은 앵커·같은 사건·같은 캠페인 논지를 반복 스캔한 횟수가 아니다. 구조적 기회 ID와 정책별 평가 ID를 분리한다. 부분청산·재실행·같은 데이터로 만든 100회 실험은 100개의 독립 시장 표본이 아니다.

전체 퍼널은 `관측 적격 → 셋업 → 시나리오 → 트리거 → 경제성·용량 → 승인 → 체결 → 보호·관리 → 종결·평가`다. 단계마다 분모·거절/대기 이유·경계까지의 거리·후속 결과를 남긴다. 후보가 안 생긴 것과 생겼으나 위험으로 탈락한 것을 분리한다.

### EVID-02 · 세 가지 재생
**계약 재생:** 같은 사실에서 같은 상태·행동·회계가 나오는지 검증. 합성 반례·과거 결함 재현을 사용해도 알파 표본으로 세지 않는다.

**연구 재생:** 후보를 만들고 파라미터·설계 가설을 비교. 결과를 본 구간은 이미 사용된 데이터다.

**승격 평가:** 동결된 정책을 아직 선택에 사용하지 않은 구간·전방 paper·전체 비용·용량·공유 자본으로 평가. 경제적 지표의 계산기와 필요한 입력이 없으면 PASS가 아니라 INCONCLUSIVE다. 이 세 용도의 분리는 기존 문서에서 유지하는 계약이다. [O1]

### EVID-03 · 실험 전 등록
`hypothesis, economic_mechanism, baseline, changed_components, fixed_components, instruments, timeframe_profile, data_windows, training/validation/holdout_ids, label_horizon, purge_basis, costs, size_policy, experiment_budget, metrics, failure_rule, seed, code/config/data_hash`를 먼저 등록한다.

실패한 실험·사람이 검토한 대안·LLM이 제안한 후보도 시행 계보에 남긴다. 동일 데이터를 보고 가설을 바꿨다면 새 독립 검증으로 주장하지 않는다. 여러 전략을 시도한 뒤 최고 성적만 고르는 문제는 백테스트 과적합 연구의 핵심이며, 일반적인 단일 홀드아웃만으로 충분하다고 단정할 수 없다. [S6]

시간 분할은 순서를 보존한다. 정답 지평·보유 기간이 겹치면 경계에서 purge하고 필요한 embargo를 문서화한다. bootstrap은 시간·심볼의 공통 충격을 보존하도록 동기화된 블록을 사용하며 블록 길이 민감도를 보고한다. 결과가 나온 뒤 유리한 길이를 고르지 않는다.

### EVID-04 · 보정 모델과 예측 확률
초기 후보는 단순 조건부 분포·정규화 회귀·계층적 수축 모델이다. 전략×국면×방향×지평을 세분화하면 셀이 희소해질 수 있으므로 상위 풀과 부분 공유를 하되 새 셀의 불확실성을 표시한다. 많은 보조 지표를 독립 곱으로 결합하지 않는다.

예측 목표는 horizon별 순수익 분포·경로별 MFE/MAE·보유시간·체결률·관통 손실처럼 명시한다. ‘상승 확률’의 기준 가격·기간·비용 포함 여부를 정의하지 않은 숫자는 출력하지 않는다. 보정은 out-of-fold/표본 밖 예측으로 평가하고 reliability·Brier/log loss·성능 변화와 미측정 범위를 보고한다. 확률 모델이 없으면 규칙값을 73% 같은 확률로 꾸미지 않는다.

### EVID-05 · 반드시 생산할 지표
| 묶음 | 지표 | 해석 주의 |
|---|---|---|
| 계좌 | 전체 달력기간 로그 성장·순수익·최대낙폭·회복시간 | 무거래일·미청산 재고·파산 포함 |
| 캠페인 | 순기대값·분산·유효 표본·수익/손실 분포·꼬리 | partial close 중복 금지 |
| 관리 | MFE/MAE·반납·조기종료·추가의 한계 가치 | 사후 최고점은 실현가능 목표가 아님 |
| 집행 | 가격차·수수료·펀딩·체결률·대기·관통 | 가상 체결/관측 자료의 등급 구분 |
| 용량 | 총재고·증거금 최저치·depth 참여·자본시간 | net delta만 보면 부족 |
| 통계 | 신뢰구간·선택/다중시험 보정·DSR/PBO 등 해당 요건 | 단일 통계량이 미래 수익확률은 아님 |
| 재현 | 시점 계보·코드/설정/자료 판본·실험 재생 | 검증하지 않은 상태에 완료 표시 금지 |

DSR은 선택 편향과 비정규성에 따른 성과 과장을 다루는 통계적 도구로 연구되어 있다. 이 문서에서는 도구의 존재만으로 승인하지 않고 적용 가정·시행 수·비교 기준을 요구한다. 이번 외부 확인은 공개 초록/소개 범위이며 실제 구현 산식·표본 가정 검수는 W1의 명시 작업이다. [S7]

### EVID-06 · 비교·승격·롤백
승격 판단은 PASS / FAIL / INCONCLUSIVE / DATA_UNAVAILABLE를 구분한다. 측정값 생산자·표본·유효기간·입력 지문이 없는 소비형 게이트를 만들지 않는다. 정책을 바꾼 뒤 재사용한 holdout을 새 증거로 포장하지 않는다.

경제성 수정은 같은 기준선과 비교하고, 정확성 수정은 수익 증가를 요구하지 않는다. 미래 참조·가짜 체결·누락 비용을 고쳐 성적이 나빠지는 것은 측정 교정의 성공일 수 있다. 단일 변경 외 상호작용이 중요한 경우 사전 등록한 소규모 요인 실험으로 비교한다.

전방 감시는 데이터·비용·분포의 변화와 정책 허용 범위 이탈을 구분한다. 가설 검정을 수시 반복할 때는 선택적 중단/다중 관측에 맞는 오류 관리 규칙을 명시한다. 근거 없이 UCB/e-process라는 이름만 붙이지 않는다. 소프트 경고→신규 추가 보류→모의 운용 중단/복구의 전이와 해제 조건을 사전 등록한다.

**M 사다리의 재정의:** M0=측정 정합, M1=정해진 범위의 비용 후 경제적 근거, 그 이후=용량·안정성·높은 수익 목표 평가. 기존 일/월 수익 목표는 역사 목표로 보존하되 이번 2주 개발 완료 조건과 섞지 않는다. 적절한 표본 규모는 효과 크기·의존성·허용 오류에 따라 산출하고 ‘거래 N건이면 완성’ 같은 보편 숫자를 두지 않는다.

---

## §11. 관제·LLM·코드·문서 운영

### OPS-01 · 30초 안에 답할 화면
각 캠페인에서 **왜 들어왔나 / 지금 어떤 상태인가 / 무엇을 기다리나 / 추가와 보호는 어디인가 / 무엇이 깨지면 나가나 / 비용 후 얼마인가**를 같은 시각으로 읽을 수 있어야 한다.

전역 브리핑은 상태·중요 이벤트·보유 재고·오늘의 순손익만 먼저 보여준다. 상세는 해당 플레이북의 셋업·시나리오 개정·레이어 트리거·관리 사건으로 연결된다. 지표 수·카드 수·빈 패널 수를 완료 지표로 사용하지 않는다.

판단 화면은 저장된 ReadModel을 읽는다. 동일 as_of·frame·policy·scenario revision을 보여주고 화면에서 이동평균·R·가격대를 따로 재계산하지 않는다. 거래 목록은 페이지 단위, 상세는 선택 항목만 열어 누적 스크롤을 억제한다. 임시 검토 메모와 실제 구현 상태는 별개다.

### OPS-02 · LLM의 역할
LLM은 원문 요약·설명·반증 후보·연구 초안·테스트 초안을 제안할 수 있다. 단독으로 현재가·포지션·주문을 발명하거나 크기를 승인하지 못한다. 출력은 엄격 스키마·근거 ref·모델/프롬프트 버전·생성 시각·가용 시각·만료·상태를 갖는다.

장애·시간 초과·스키마 위반이면 미리 정의한 결정적 경로로 fallback한다. 제안은 durable outbox에 남고 승인된 코드/정책 변경을 거쳐야 효력이 생긴다. 실시간 자연어 한 문장으로 보호선을 넓히거나 무효화된 논지를 살리는 경로는 없다. 원문의 악성 지시·뉴스 안 명령은 자료일 뿐 시스템 지시가 아니다.

### OPS-03 · 코드 경계
권장 개념 구조는 `market_data / structure / market_state / playbooks / campaign / risk / execution / storage / research / read_models`다. **v3 코드 경계는 `ARCHITECTURE.md` §1의 Rust crate 10개가 소유한다(D-20).** 이는 실제 저장소의 재배치 명령이 아니라 소유권 지도다. 현재 파일과 책임이 맞으면 새 폴더를 만들 필요가 없다.

플레이북 묶음은 `contract / setup / scenario / triggers / management / tests`를 가진 의미 단위로 정의한다. 공통 트리거·기하·회계·승인 메커니즘은 재사용한다. 두 곳에서 같은 무효화 규칙을 별도로 계산하지 않는다. 큰 리팩터링과 매매 행동 변경을 같은 diff에 섞지 않는다.

각 변경에는 소유 파일·금지 영역·계약시험·경제 비교·구판 제거·롤백을 붙인다. 전역 임계값 변경은 어떤 플레이북이 영향을 받는지 기계적으로 찾을 수 있어야 한다. 테스트가 통과한다는 말은 실제 실행 명령·결과·commit·조건과 연결한다.

### OPS-04 · 목표·계획의 단일 기준
본 산출물의 `TARGET_STATE.md`는 목표 문서, `PLAN.md`는 미완료 실행 큐다. `plan.html`은 이 둘과 이관 데이터를 읽기 좋게 묶은 스냅샷이다. 실제 저장소 반영 후에는 권위 있는 목표·계획 원천에서 생성하는 방식으로 연결해 독립 수정을 금지한다.

완료 항목은 활성 계획에서 제거한다. 다만 git·기존 변경 이력·검증 근거는 삭제하지 않는다. 새 목표가 추가 검증을 요구하면 과거 완료를 미완료로 조용히 바꾸지 않고 별도의 재검증 작업을 연다. 미완료 계획의 중복은 새 ID 한 곳으로 병합하고 모든 옛 ID는 이관표에서 찾을 수 있어야 한다.

목표를 바꾸면 `왜 / 근거 / 대안 / 영향 계약 / 검증 / 발효 / 기존 캠페인 처리`를 남긴다. 문서가 ‘미배포’라고 쓰면서 이미 코드가 작동하는 경우에는 코드 검수로 현행 상태를 먼저 판정한다.

---

## §12. 파라미터·미정값의 처리

### PARAM-00 · v3.1 파라미터 표 (전부 `# unverified initial` — 값의 권위는 I33 재생 절제·R07 튜닝)
A_s = 카드 sTF의 동결 ATR, A_pin = 캠페인 핀 ATR이다. "후보 격자" 열은 사전 등록 때 R07-a 목록(아래)에서만 쓴다. 격자가 "—"인 값은 R07 잔여(M1 이후)이며 그전에는 고정이다.

| 이름 | 초기값 | 단위 | 근거 | 후보 격자(사전 등록 시 R07-a 목록에서만 사용) |
|---|---|---|---|---|
| `map.atr` | Wilder 14, 확정 sTF | 봉 | `market_data/horizons.py:277` | 계약 고정 |
| `map.pivot_k` | 1H 4 · 4H 4 · D1 5 · W1 2 · 15m 3 · 5m 3 | 봉 | `market_data/horizons.py:216-219` | 1H {3, 4, 5} |
| `map.min_history` | MO1 24 · W1 52 · D1 365 · 4H 540 · 1H 720 | 봉 | OBS-02 | — |
| `map.lookback` | OBS-03 생산자별 탐색 범위 | 일 | OBS-03 | ±50% |
| `map.member_w` | 0.5 | ×A_s | 구 `map.k_zone` 대체(OBS-04) | {0.35, 0.5, 0.75} |
| `map.link` | 0.5 | ×A_s | v3.1 설계(edge안) | {0.35, 0.5, 0.75} |
| `map.core_cap` | 1.0 | ×A_s | v3.1 설계(edge안)·FX-0918-A 지도 | {0.75, 1.0, 1.5} |
| `map.min_width` | 0.25 | ×A_s | 조각 방지(v3.1 §B-3 실측) | — |
| `map.fatigue_tau_max` | 3(sTF와 같은 TF의 MINOR만) | 교차 횟수 | 78,314.9 반례(T78) | {2, 3, 5, ∞} |
| `map.churn` | 끔(arm: 24봉 안 2회) | — | v3.1 설계(contract안) | 절제 ⑭ |
| `map.single_htf_pivot_blocking` | 엄격(전부 blocking) | — | v3.1 설계(edge arm B) | 절제 ⑭ |
| `map.near_major` | 1.0 | ×A_s | ENTRY-15 | {0.5, 1.0, 1.5} |
| `map.vp_window` | 1H 168 · 4H 180 | 확정봉 | SAF-11 | — |
| `map.major_rule` | D1+ 멤버 ∨ (4H 터치 ≥ 2 ∧ 반응 ≥ 1·ATR_4H) ∨ 부모 MAJOR | — | 구 PARAM-00 확장 | — |
| `lsm.eps_k` | 0.25(uncertainty 항 삭제) | ×A_s | 구 `lsm.eps` 수정 | {0.15, 0.25, 0.40} |
| `lsm.n_arm` / `lsm.n_leave` | 1.5 / 2.0 | ×A_s | ENTRY-13 | n_arm {1.0, 1.5, 2.0} |
| `lsm.accept_bars` | 2(돌파 봉 = #1) | sTF봉 | 구 PARAM-00 명시 | {2, 3} |
| `lsm.retest_dwell_max` / `lsm.test_dwell_max` | 3 / 12 | sTF봉 | ENTRY-08·13 | {2, 3, 5} / {8, 12, 24} |
| `lsm.shape_k` | 0.6 | 범위비 | ENTRY-09 | {0.5, 0.6, 0.7} |
| `lsm.depart_k` | 1.0 | ×A_s | v3.1 설계(trader안) | {0.75, 1.0, 1.5} |
| `lsm.retest_band_k` | 0.15 | ×A_s | ENTRY-19 | — |
| `lsm.sep_1m` | 3(1m 결손: 5m 1) | 봉 | SAF-12 | — |
| `lsm.approach_char_bars` | 15 | 1m봉 | SAF-12 | — |
| `micro.flow_window_1m` / `micro.recent_window_1m` | 15 / 5 | 1m봉 | 접근 성격 15봉(`lsm.approach_char_bars`) / SCOUT 1m 창(`trig.sweep_reclaim_bars`) — I28 2026-09-26 | — |
| `micro.taker_dominance` | 0.5(엄격 과반) | 테이커 비중 | RF3 flow flip 부호 검정(`RF3 detectors.py:266-283`); §23-4 CVD·테이커 임계 미수집 | — |
| `micro.absorption_ratio` / `micro.reload_consumed_ratio` / `micro.reload_refill_ratio` | 1.0 / 0.5 / 1.0 | × 창 시작 호가량 | 출처 없음(정의상 손익분기: 흡수 = 표시량 이상 체결, 재적재 = 시작 호가량 회복) — R05·R07 전 증거 기록만(I14) | — |
| `trig.eps_k` | 0.25 | ×ATR_15m | v3.1 신규 | — |
| `trig.sweep_reclaim_bars` | 5 | 1m봉 | v3.1 설계(contract안) | {3, 5, 10} |
| `card.room_min_r` | WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2 | R_E | D-24 | {0.6, 0.8, 1.0, 1.2, 1.6} |
| `card.cost_multiple` | 3 | 배 | 구 PARAM-00 | {2, 3, 4} |
| `card.ttl` | 1H 24 · 4H 30 | sTF봉 | 구 PARAM-00 | — |
| `card.stage_split` | 40 / 35 / 25 | % of R0_plan | 구 PARAM-00(BT01 시드) | 절제 ③ |
| `card.build_zone` | 0.5 | ×A_s | ENTRY-11 | {0.5, 0.75, 1.0} |
| `card.tf_conflict_bars` | 24 | sTF봉 | v3.1 설계(contract안) | — |
| `exec.peg_cap` | 0.15(그리고 p* 이하) | ×A_s | ENTRY-19 | {0.15, 0.35, 0.5} |
| `exec.time_box` | SCOUT(SB/RF) 5m 3봉 · SCOUT(RB/SX) TRIGGERED까지 · CONFIRMATION/CONVICTION 1 sTF봉 · PYRAMID① 3 sTF봉 · PYRAMID② 1 sTF봉 | 봉 | v3.1 통합 | — |
| `exec.slip` | max(spread_p95, 0.5·ATR_1m) / 1m 결손 0.2·ATR_5m | 가격 | v3.1 설계(contract안) | 비관 arm |
| `fees` | maker 0.0002 · taker 0.0005 | 비율 | `app/fees.py:57-58` | 스트레스 |
| `risk.r_fraction` | 1 | % 자산 | 구 PARAM-00(현행 `style_base_r` 승계) | 대표님 결정 |
| `risk.alignment_mult` · `risk.rank_mult` | 1.0 / 0.7 / 0.5 · 1.0 / 0.7 | — | 구 PARAM-00, 클램프 삭제 | — |
| `risk.liq_buffer` | 청산가와 평단 거리 ≥ 평단과 E_rt 거리 + stress_slip + 0.5·A_s | 가격 | MGMT-03 | 계수 {0.25, 0.5, 1.0} |
| `risk.margin_mode` | ISOLATED | — | `venue_bracket.py` docstring | 계약 고정 |
| `account.shadow_equity_init` | 10,000 | USDT | `storage/effect_store.py:976` | 대표님 변경 가능 |
| `account.equity_basis` | init + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현@mark) | USDT | S-13(보수) | 계약 고정 |
| `risk.max_leverage` | 10 | 배 | `risk/models.py:60` | — |
| `risk.leverage_rule` | L* = 청산가가 E_rt 바깥에 남는 최고 레버리지(≤ max_leverage). L* < 1 → DENY | — | `risk/liquidation.py:67` | 계약 고정 |
| `mmr_table.v1` | BTC 0.004 · ETH 0.005 · SOL 0.010 · XRP 0.006 · BNB 0.010 · cum 0 · 단일 티어 | 비율 | `venue_bracket.py` `_MEASURED_MMR_BY_SYMBOL`, BNB = `_CONSERVATIVE_FALLBACK_MMR` 0.01(provenance C_MODELLED) | 버전된 정적 config |
| D-8 A군 플래그 | `daily_loss_kill.enabled` · `heat_limit.enabled` · `cluster_limit.enabled` · `risk.max_total_margin_fraction` = false(측정·표시만) | — | D-8. B군은 설정 키 없음(T105) | — |
| `mgmt.emergency_m` | 0.5(논지선 I 기준) | ×A_pin | ENTRY-04·MGMT-02 | {0.35, 0.5, 0.75} |
| `mgmt.k_trail` | 2 | sTF봉 | MGMT-07 | {1, 2, 3} |
| `mgmt.runner_rule` | C | — | D-25 | 절제 ⑦ |
| `mgmt.runner_fraction` | WITH 0.6 · NEUTRAL 0.4 · AGAINST 0 | — | 구 PARAM-00 | 절제 ⑤ |
| `mgmt.tp_offset` | +0.10 | ×A_pin | D-26 | 절제 ⑮ |
| `mgmt.near_reject` | CLV ≤ 0.3, floor c − 0.25·A_pin, 켬 | — | v3.1 설계(edge안) | 절제 ⑫ |
| `mgmt.add_risk_r` / `mgmt.max_adds` | 0.5(감쇠 0.5) / 2 | R_filled / 회 | MGMT-06 finding | {0.25, 0.5} |
| `mgmt.horizon_bars` | 1H 72 · 4H 60 | sTF봉 | MGMT-09 finding | {48, 72, 120} |
| `mgmt.checkpoint_ext` | 2(REDUCE 1회) | 회 | v3.1 통합 | {1, 2} |
| `campaign.cost_budget_r` (κ) | 0.25 | ×R0_plan | MGMT-10 finding | {0.15, 0.25, 0.40} |
| `cost.expected_hold_bars` | 1H 12 · 4H 18 | sTF봉 | v3.1 설계(contract안) | 실측으로 교체 |
| `cost.funding_fallback` | 0.01%/8h 지불 가정 | — | §21-3 | — |
| `maturity` | 중앙값 5(최소 3), 실패 연장 0.25·A_s | — | ENTRY-16 | — |
| `alignment.rule` | map_bias = D1 → W1 폴백, flow = 4H | — | STATE-04(정렬 단일 규칙이 정본) | — |
| `event.window` | CPI·NFP·PCE −5/+15 · FOMC −15/+30 | 분 | D-30 | — |
| `prot.unverified_alert` | 5 | 분 | SAF-06 | — |
| `llm.fallback_block_s` | 1800 | 초 | SAF-15 | — |
| `density.min_cards` | 심볼당 월 1장(1H+4H) | 장/월 | D-32 | 대표님 결정 |
| `mgmt.be_fallback_mfe_r` | 0.75 | R | D-2 비교 arm 전용(절제 ⑦ B). 정책 경로에서 읽는 코드 0 | — |

**삭제한 키**: `exec.chase_cap` · `risk.liq_distance_k` · `event.window_policy`(SCOUT 금지 · 배수 0.5) · `lsm.eps`의 uncertainty 항 · `mgmt.emergency_buffer` 0.75(구역 밖, 논지선 I 기준 0.5로 대체) · 곱 클램프 0.25 · `proof_r` · `mgmt.add_ratio`의 수량 의미(위험 감쇠율 `mgmt.add_risk_r`로 재정의).

**R07-a 사전 등록 목록(선택 가능한 설정 = DSR의 N = 38)** (부록 S-17). 기준 설정에서 1요인씩 바꾸고, 상호작용 모서리만 예외다.

| # | 축 | 값 | 개수 |
|---|---|---|---|
| 1 | 기준(위 표 초기값) | — | 1 |
| 2-4 | `card.room_min_r`(WITH/NEUTRAL/AGAINST) | 0.6/0.8/1.0 · 1.0/1.2/1.4 · 1.2/1.4/1.6 | 3 |
| 5-6 | `mgmt.emergency_m` | 0.35 · 0.75 | 2 |
| 7-9 | 러너 ⑦ | A · B · 하위 TF 트레일 | 3 |
| 10 | ⑧ 거부형 논지 1봉 | — | 1 |
| 11 | ⑨ 돌파형 mid 1종가 | — | 1 |
| 12-13 | `map.core_cap` | 0.75 · 1.5 | 2 |
| 14-15 | `map.fatigue_tau_max` | 2 · 5 | 2 |
| 16 | ⑭ 단일 상위 TF 피벗 MAJOR만 blocking | — | 1 |
| 17-18 | `map.link` | 0.35 · 0.75 | 2 |
| 19-21 | 페그 ⑩ | 0.35 · 0.5 · 확인 뒤 게시 | 3 |
| 22-23 | `mgmt.k_trail` | 1 · 3 | 2 |
| 24-25 | horizon(1H/4H) | 48/40 · 120/100 | 2 |
| 26-27 | κ | 0.15 · 0.40 | 2 |
| 28 | ⑰ R7 EXIT(D-38 대안) | — | 1 |
| 29 | ⑫ T1_NEAR_REJECT 끔 | — | 1 |
| 30-33 | ⑦{C, B} × ⑧{2봉, 1봉} × ⑭{엄격, MAJOR만}에서 2요인 이상 바뀐 모서리 | — | 4 |
| 34-35 | `lsm.eps_k` | 0.15 · 0.40 | 2 |
| 36-37 | `lsm.n_arm` | 1.0 · 2.0 | 2 |
| 38 | ⑱ RANGE 행 SB/RF 부 카드(D-37 대안) | — | 1 |

- R07 잔여(M1 이후, 그전에는 `# unverified initial` 고정): pivot_k, lookback, member_w, near_major, accept·dwell·shape·depart, sweep_reclaim, cost_multiple, stage_split ③, build_zone, liq_buffer, runner_fraction ⑤, tp_offset ⑮, add_risk, checkpoint_ext, ⑬ ⑯ ⑲.
- 선택에 쓰지 않는 귀속 절제(EVID-00 ①~⑥, ⑪, 비용 스트레스)는 N에 넣지 않는다.
- 목록 밖 config_hash로 재생을 요청하면 `crypto-runtime replay`가 거부한다(T135).

이 표의 값은 카드·캠페인 revision에 `config_hash`로 고정되고 semantic fingerprint에 들어간다(`ARCHITECTURE.md` §5). 값을 바꾸면 새 fingerprint이며 열린 캠페인은 자동 이관하지 않는다. 변경 등급은 2개다(MGMT-18 finding, T89): ① `config_hash`만 다르면 열린 캠페인은 핀 config로 관리를 계속한다. ② engine·schema·campaign_policy가 다르면 PROTECT_ONLY(S_close·E_rt·논지 규칙 핀 유지, 증가 0, 알림)이고 explicit migration으로만 해제한다.

### PARAM-01 · 숫자의 상태를 기록한다
각 값은 `name / owner / type / unit / permitted_range / initial_value? / rationale / evidence_status / dependencies / invalid_config_behavior / version`을 갖는다. `미정`에는 답할 사람 또는 실험과 종료 기준을 붙인다. 값이 없어도 되는 선택적 특징과, 없으면 위험 계산이 안 되는 필수 값은 구분한다.

| 파라미터 묶음 | 이번 설계의 구체화 | 성격 |
|---|---|---|
| 사건 시계·정산 달력 | 원천 시각·UTC 저장, KST 보고일을 별도 투영 | 계약 |
| 시간대 역할 | **v3(D-14)**: 지도 MO1/W1/D1 · 흐름 4H · 시나리오 TF 4H·1H(관리 TF = 시나리오 TF) · 발화 15m/5m/1m · 집행 호가. v2 "구조 4H/1H·셋업 15m·트리거 5m"은 역사 | 계약(위계) + 미검증 초기값(최소 이력) |
| 가격·수량 단위 | 가격=호가통화, 수량=계약별 정의, multiplier 필수 | 계약 |
| 최초 구축 레이어 | 최대 3개를 지원, 실제 유효 구조 수만 사용, 3개 강제 금지 | 사용자 의도 반영 정책 |
| 불타기 횟수 | 독립 재개 사건당 1회, 캠페인별 유한 상한 설정 필수 | 계약+운용 정책 |
| 피벗 확정 | 좌/우 확인 k와 available_at 저장, 실행 후보 k는 지평 프로필에 등록 | 검출 모형 파라미터 |
| 노이즈 버퍼 | 틱·앵커 불확실성·동일 지평 변동성 기반 값의 max | 산식 제안 |
| ATR 버퍼 비교군 | 기존 연구 초기값을 참고해 0.15/0.25/0.40배를 좁은 연구 비교 후보로만 | 예시 연구 격자, 운영 권장 아님 |
| 확증 | 플레이북별 Boolean/sequence 규칙, 전역 ‘필수2+보조1’ 없음 | 계약 |
| 가격 수용 | 종가·시간/체결 체류 중 무엇인지, 최소 기간·reset 조건 명시 | 전략별 미검증 정책 |
| 트리거 수명 | 사건 시점부터, 구조 무효화와 freshness 만료를 별도 처리 | 계약+지평 정책 |
| 주문 대기 | 실행 경로의 비용·소멸 지평, 취소 ACK 전 예약 유지 | 계약+모형 값 |
| 캠페인 재평가 | 중요 사건·새 확정봉·자료 만료에서, 빈 scan으로 계획 삭제 금지 | 계약 |
| 원 위험 R0 | 최초 승인 당시 정의를 불변 저장 | 회계 계약 |
| 비용 | 해당 계약·가정·계정 티어/연구요율 판본, 미확인 요율은 연구 가정 | 외부 사실/실험 입력 |
| 마진·청산 | 계약·계좌 모드·담보·유지증거금 구간별 함수 | 외부 규격+회계 |
| 캠페인·계좌 위험 한계 | B_campaign = 포지션 논지 무효화 거리(B, 필수) · max gross·margin reserve = 실행 가능성 제약(필수) · drawdown/stress criterion = **측정 지표(자동 차단 아님, D-8)** | 선택 정책, 시장에서 유일해를 구할 수 없음 |
| 경제성 하한 | 동일 정책·지평·비용 기준의 0 대비 판단, 표본/오류 방식 선언 | 추정·검정 계약 |
| 확률·분포 | 없으면 null+사유. 규칙점수를 확률로 변환 금지 | 계약 |
| 연구 반복·holdout | 후보 상한·시행계보·열람 이력·시간 분할을 사전 등록 | 검증 계약 |

#### 실행 가능 프로필의 조건
미확정 위험 한계·계약 평가식·필수 비용을 포함한 프로필은 `INCOMPLETE_PROFILE`로 실행 불가다. 이는 매매를 소액으로 강제한다는 뜻이 아니라 **권위 없는 값으로 승인하지 않는다는 뜻**이다. 연구용 프로필도 값과 가정은 완결해야 하며, 전방 주력 프로필과 다른 이름으로 저장한다.

파라미터의 실제 최적값을 이론만으로 단정하지 않는다. 이번 주의 설계 완료는 필수값을 선정·승인하거나, 선택 기능을 명시적으로 제외하거나, 연구군을 격리하여 **실행 경로에 해석 불가능한 빈칸이 없게 하는 것**이다.

---

## §13. 시장상황·반례·완료 시험

### COVER-01 · 모든 상황의 의미
시장 상태의 조합 전체를 미리 이름 붙일 수는 없어도 입력 적격성과 지원하는 상태 조합의 경계를 정의할 수 있다. 지원 범위 밖은 `UNKNOWN_UNSUPPORTED`로 보내 신규 위험을 만들지 않고 기존 보호·정합 정책으로 처리한다. ‘모든 상황 대응’은 ‘모든 상황에서 수익’과 다르다.

| 상황 | 신규/추가 | 기존 재고 관리 | 검증할 실패 모드 |
|---|---|---|---|
| 정상 상승·하락 추세 | PB01, 정착한 PB02 | 구조 러너·재개 추가 | 미세 조정에서 과도한 보호 이동 |
| 상위 하락+로컬 반등 | PB03 또는 적격 PB04 롱, 상위 숏 시나리오 동시 관측 | 각 캠페인 지평과 반대 장애물 유지 | HTF 방향으로 모든 롱 일괄 차단 |
| 넓은 균형 구간 | PB04 | 중앙·외곽 회수, 범위 이탈 감시 | 실현익만 증가하고 재고 손실 누적 |
| 수축 뒤 확장 | PB02 | 수용/실패 분기 | 돌파 직후 무조건 추격 |
| 실패한 돌파·스윕 | PB03 | 회복 후 새 구조 평가 | 한 봉 터치를 스윕과 동일 처리 |
| 추세 약화·전환 | PB05는 정착 사건까지 대기 | 기존 논지와 새 논지 분리 | 약화만 보고 역전·스윙 전환 |
| 급변 이벤트·갭 | 지원한 연구/보호 정책 외 추가 보류 | 관통·미체결·마진 재평가 | 종가 대기 중 보호 미작동 |
| 양방향 가설 충돌 | 경쟁 가설 유지, 경제·자본 공동 선택 | 한쪽 감축 후 순노출 재검사 | 롱/숏 둘 다 강하니 무조건 둘 다 매수 |
| 유동성 악화 | 용량·비용 적격성에 따라 대기 | 현실적 감축 비용과 보호 | spread가 커졌는데 mid로 체결 |
| 데이터 누락·미동기 | 해당 소비자 미적격, 핵심 권위 상실 시 신규0 | 상태를 꾸미지 말고 보호·정합 | unknown을0·neutral로 세탁 |
| 모델 드리프트·표본 부족 | 검증/연구 상태로 강등 | 기존 정책의 범위·보호 유지 | 낮아진 확신을 무한 증량으로 회복 |
| 재시작·디스크 실패 | 재고·예약·보호 대사 전 신규0 | 내구 이벤트로 복구 | 효과 중복·유령 포지션 |

### TEST-01 · 필수 반례 T01~T42 (v3.1 추가분 T43~T137 = TEST-03)
| ID | 주입할 상황 | 기대 결과 |
|---|---|---|
| T01 | 사건은 과거지만 available_at은 결정 이후 | 과거 결정에 미포함 |
| T02 | 최근 피벗이 미래 확인봉으로 확정됨 | 확인 시각 이전 조회에 없음 |
| T03 | 호가 증분 순번 갭 | book invalid, 모의 체결 중지, 재동기 |
| T04 | 펀딩·뉴스만 늦고 가격은 정상 | 필드별 상태 분리, 프레임 전체 왜곡 없음 |
| T05 | 필요한 이력이 수집 바닥보다 큼 | 이력 요구 반영 또는 명시 미적격 |
| T06 | 같은 종가를 여러 번 평가 | 확증·기회·추가 중복 없음 |
| T07 | 원 시나리오와 현재 구조 판본 다름 | 원 규칙 보존+현재 유효성 재평가 |
| T08 | 1차·2차 사이 실제 앵커 없음 | 보간 성공 대신 해당 레이어 없음 |
| T09 | 4H 하락, 적격 15m 회복 롱 | PB03 후보 평가, 전역 방향 차단 없음 |
| T10 | 같은 봉에서 스윕·진입·익절·손절 모두 가능 | 사건 순서 모호 기록, 최선 경로 가정 금지 |
| T11 | 트리거와 논지 무효화가 동시 | 무효화 우선, 추가 없음 |
| T12 | 상승 1R 도달, 아직 풀백 없음 | 자동 본전·불타기 없음 |
| T13 | 풀백 중, 저점 미확정 | 추가 대기, 원 보호 유지 |
| T14 | 재개 확인, 추가 후 평균가가 보호선보다 위 | 무손실 주장 금지, 합산 위험 재승인 |
| T15 | 추가 미체결, 기존 보호만 이동 | 독립 타당성 검사, 가상 추가 회계 없음 |
| T16 | 2차 후 original R0를 새 스톱 거리로 바꾸려 함 | 불변 분모 유지 |
| T17 | 목표 도달과 돌파 수용 | HOLD/러너와 회수 비교, 자동 전량익절 아님 |
| T18 | 손절 후 같은 과거 트리거 재등장 | 재사용 금지, 새 사건 필요 |
| T19 | 동시에 같은 승인 소비 | 경제 효과1회 |
| T20 | 취소 요청 후 늦은 체결 | 실제 재고·예약·보호 대사 |
| T21 | 부분체결 뒤 보호 수량 부족 | 신규 추가 금지, 정합/정리 우선 |
| T22 | 헤지 한쪽만 익절(v3는 심볼당 one-way라 해당 없음. D-27 → LAB-R01·R08 연구 전용) | 남은 방향 위험·미실현 포함 |
| T23 | 순노출0, 총재고/마진 큼 | 총노출·마진 한계 계속 검사 |
| T24 | 체결 PnL에서 slippage를 한 번 더 차감 | 회계 항등식 실패로 탐지 |
| T25 | LLM time-out/조작 문구/잘못된 스키마 | 무권한 제안으로 격리, 결정적 fallback |
| T26 | 디스크 full/프로세스 중지/오래된 snapshot | 미기록 효과 탐지, 복구 전 신규0 |
| T27 | holdout 이름만 변경·실패 시행 삭제 시도 | 계보·소비기록 유지, 평가 거부 |
| T28 | 무손절 원안에서 추세가 계속 역행 | 평가손실·마진 소진·terminal 실패를 숨기지 않음 |
| T29 | 주봉 MAJOR 저항 T1까지 `net_room_r < room_min_r`인 1H 상승 눌림 | 반등 카드 미생성(여지 게이트), 저항 구역의 돌파/실패 카드만 ARMED |
| T30 | 지지 구역 APPROACHING | 반등·이탈 짝 카드 2장 동시 ARMED, 한쪽 TRIGGERED 시 다른 쪽은 무효 감시자 |
| T31 | 15m 종가만 구역 이탈, sTF 종가는 구역 안, 비상 손절 미접촉 | 논지 무효 아님, 보유 유지 |
| T32 | ACCEPT_against(BEYOND #1 + #2, 동결 규칙) ∨ RETEST_REJECT | 전량 청산, 증가 주문 먼저 취소 |
| T33 | 저항 CLOSE_BREAK 직후(PROVISIONAL) | 시장가·돌파 봉 종가 추격 진입 0(리테스트 띠 passive SCOUT 지정가는 허용), ACCEPT/RETEST_HOLD 뒤에만 CONFIRMATION |
| T34 | 저항 ACCEPTED 뒤 첫 리테스트 | 역할 전환 이력 보존, 새 SC-SB 카드는 리테스트 TOUCH에서만 생성 |
| T35 | NEUTRAL·레인지 캠페인의 러너 잔존분 보유 중 T1 ACCEPT ∧ 정렬 WITH 전환(AGAINST는 러너 0이라 대상 아님) | 청산 아닌 PROMOTE revision, R0·실현손익·캠페인 ID 불변 |
| T36 | PYRAMID ①② 체결 | R0_plan = 1R × 배수, R_filled = Σq·(P와 E 사이 거리 + slip + 수수료) ≤ R0_plan, 캠페인 합산 E_rt 손실 ≤ R0_plan, **손실 중 PYRAMID 0**, 미체결 BUILD/예약 회수 선행 |
| T37 | AGAINST_MAP 카드 TRIGGERED | 목표 = 첫 반대 레벨 전량, 러너 0, 크기 배수 0.5, 불타기 금지 |
| T38 | 같은 Event Tape + 같은 semantic fingerprint로 2회 재생 | 동일 decision hash, 지도 revision은 소유 TF 마감·레벨 사건에서만 |
| T39 | 관리 워커 예외 반복(재시작 한도 소진) | 보호전용 모드 + 알림, 영구 정지 0, 신규 위험 0 |
| T40 | 캠페인 비용 예산 초과 / 목표 거리 < 3 × 왕복비용 | 신규 레그 거절 / 카드 미생성 |
| T41 | 상장 이력 < 52주 심볼 | MO1/W1 MISSING 태그, 정렬 태그는 D1 이하로, 지도 등급 강등 |
| T42 | 1m 결손과 호가(BOOK) 결손을 따로 주입 | 1m 결손: SCOUT = 5m 사건만(1m SWEEP_RECLAIM 불가). BOOK 결손: 페그 없이 경계 고정가, 체결 arm = TOB·trade-through. 두 경우 모두 CONVICTION은 정상 평가, 카드 태그 기록 |

#### TEST-02 · 반례 T01~T42 현행 판정 (D07 실측 2026-09-16 · research/research-auditor · pytest 미실행, 소스 assert 존재 기준)

**COVERED 21 · PARTIAL 5 · MISSING 16 (v2 T01~T28: COVERED 21 · PARTIAL 5 · MISSING 2 + v3 신규 T29~T42 = MISSING 14).** COVERED = 그 기대 결과를 assert 하는 테스트가 존재(오늘 green 여부는 별개). v2 판정은 현행 Python V3 기준(2026-09-16 실측)이고 v3 신규 반례는 `rust/` 커널이 구현·검증한다(`PLAN.md` I20~I37). 경로는 `00_auto_trade/src/auto_trade/` · `tests/auto_trade/` 기준.

| T | 판정 | 근거 테스트 | 구현 | 부족한 것 → PLAN |
|---|---|---|---|---|
| T01 | COVERED | `storage/test_source_availability_queries.py::test_future_visibility_is_excluded_before_group_limiting_and_series_filtering` · `app/test_source_catalog.py::test_real_scan_publishes_catalog_metadata_at_capture_cutoff_with_two_bar_fixture` | `app/source_catalog.py:622` · `storage/source_availability.py:1038-1041` | — |
| T02 | COVERED | `structure/test_swing_levels.py::test_unconfirmed_newest_pivot_is_not_published_no_lookahead` | `structure/swing.py:238-240,479-482` | — |
| T03 | COVERED | `market_data/test_orderbook_sync.py::test_sequence_gap_marks_book_gapped_and_requires_resync` · `execution/test_passive_fill.py::test_cursor_gap_between_batches_is_fail_closed` | `market_data/orderbook.py:151,182-185,206-209` · `execution/queue_model.py:258-262` | 체결 중지는 tape 갭 기준. depth GAPPED→모의체결 중지 직접 배선 미발견 → I01 |
| T04 | COVERED | `market_data/test_health.py::test_optional_missing_field_makes_health_partial` · `strategies/test_requirements.py::test_closed_session_does_not_mask_an_independent_feed_gap` | `market_data/health.py` · `strategies/requirements.py:160-195` | — |
| T05 | COVERED | `strategies/test_requirements.py::test_parameter_bound_candle_requirement_expands_with_configured_lookback` | `strategies/requirements.py:32-46,190-196` | — |
| T06 | COVERED | `storage/test_scenario_store.py::test_same_setup_same_geometry_is_a_replay_noop_across_frames` · `entry/test_lifecycle.py::test_duplicate_event_is_idempotent_before_revision_check` · `position/test_adds.py::test_pyramid_permission_never_reissues_a_consumed_rung_id` | `entry/lifecycle.py:165-166` · `position/service.py:2548-2552` | — |
| T07 | COVERED | `entry/test_premise.py::test_a_changed_birth_declaration_cancels_with_the_birth_axis` | `entry/premise.py:20-50` | — |
| T08 | **MISSING** | 반대 증거 `setup/test_ladder_primitive.py::test_long_rung_is_a_pullback_between_entry_and_invalidation` | `setup/geometry_primitives/ladder.py:243-245` `center = entry_ref − rung_depth_frac × gap` | 2차 rung은 **설계상 보간**(갭 고정 비율). 사이 실구조 조회 없음 → **I03** |
| T09 | PARTIAL | `risk/test_joint_allocation.py::test_the_tilt_is_zero_until_its_coefficient_is_measured` | `risk/joint_allocation.py:1609` · `app/opportunity_gate.py:4-6` | 전역 방향 veto 부재는 확인. 무기 `allowed_regimes`가 실질 차단 가능. "4H 하락+15m 회복 롱 후보 평가" assert 없음 → I05 |
| T10 | PARTIAL | `execution/test_protective_trigger.py::test_same_candle_stop_and_take_profit_is_stop_first_independent_of_input_order` | `execution/shadow.py:554-578` (STOP-first) | 최선 경로 가정 금지는 충족. **순서 모호 기록 필드 없음** → I04 |
| T11 | COVERED | `position/test_adds.py::test_blocking_fact_present_abstains_thesis_broken` · `position/test_conflict_matrix.py::test_invalidation_flatten_outranks_a_concurrent_partial` | `position/adds.py` · `position/priority.py` | — |
| T12 | **MISSING** | 반대 증거 `position/test_adds.py::test_pyramid_fires_on_continuation_break_without_a_pullback` · `position/test_charter_thresholds.py`(BREAKEVEN_EARNED) | `position/soft_facts.py:123` `be_earn_r=1.0` · `position/payoff.py:1207-1243` · `position/adds.py:1152-1155` | **1R 도달만으로 자동 BE, 풀백 없는 돌파 불타기 허용**(D-2 비교군). 행동 변경 = 기존 테스트 수정 동반 → **I05** |
| T13 | COVERED | `position/test_adds.py::test_ladder_abstains_on_bare_touch_without_resume_bar` · `position/test_rung_preserving_stop.py::test_the_cap_never_retreats_an_existing_stop` | `position/adds.py:79,847` · `position/stops.py:80` | — |
| T14 | COVERED | `risk/test_management_intent.py::test_blended_liquidation_denies_even_when_add_leg_alone_passes` · `app/test_manage_add_execution.py::test_add_fills_blends_and_zeros_protection_debt` | `risk/management.py:481-505` · `app/manage_execution.py:7359` | — |
| T15 | COVERED | `position/test_rung_preserving_stop.py::test_a_long_tighten_is_capped_at_the_invalidation` | `position/service.py` `_tighten_invades_add_band` · `risk/management.py:221` | — |
| T16 | COVERED | `app/test_manage_execution.py::test_favorable_r_denominator_stays_original_entry_risk_after_add` | `app/manage_execution.py:364-379` (DENOMINATOR LOCK) | — |
| T17 | COVERED | `position/test_classifier.py::test_end_to_end_lone_tp1_yields_hold` · `position/test_playbook.py::test_partial_exits_cannot_consume_the_full_position` | `position/priority.py` `TP1_REACHED:(P4, HOLD)` · `position/payoff.py:1247` | — |
| T18 | COVERED | `entry/test_lifecycle.py::test_terminal_state_cannot_rearm_and_late_fill_requires_protective_reconcile` · `storage/test_scenario_store.py::test_trigger_identity_change_is_not_the_same_trade` | `entry/lifecycle.py:165-172` | 손절 후 쿨다운 없음(의도: 새 확정봉 = 새 트리거) |
| T19 | COVERED | `storage/test_effect_store.py::test_effect_claim_is_exactly_once_and_requires_current_fencing_token` | `storage/effect_store.py` · `storage/scenario_store.py:709` | — |
| T20 | COVERED | `execution/test_lifecycle.py::test_cancel_then_late_fill_is_adopted_but_status_regression_is_rejected` | `execution/lifecycle.py:39-81,394-399` | — |
| T21 | COVERED | `execution/test_protection.py::test_partial_fill_rearms_protection` · `risk/test_management_intent.py::test_protection_debt_blocks_add` | `risk/management.py:248-249` · `execution/lifecycle.py:449-452` | — |
| T22 | PARTIAL | `risk/test_exposure_target.py::test_long_short_and_profit_side_stops_are_symmetric_without_netting_hedge_loss` | `risk/portfolio_reducer.py:334-337` · `risk/joint_allocation.py:1363` | "한쪽 익절 뒤" 주입 케이스 없음 → I10 |
| T23 | COVERED | `risk/test_exposure_target.py::test_hedged_zero_net_keeps_gross_and_leveraged_notional` | `risk/joint_allocation.py:1815-1816` · `risk/models.py:1179` | — |
| T24 | PARTIAL | `storage/test_shadow_account_ledger.py::test_mixed_maker_blended_fee_net_pnl_identity` · `::test_cumulative_fee_on_filled_event_double_counts_the_partial_delta` | `execution/shadow.py:252-264` (slippage는 체결가 내재) | slippage 이중 차감 항등식 테스트 없음 → I11 |
| T25 | PARTIAL | `position/test_llm_clamp.py::test_stale_mismatched_or_low_confidence_proposal_falls_back` | `position/llm.py:171-218` | **라이브 manage 레인에 LLM 생산자 배선 미발견**(호출자 = `research/learn/semantic_replay.py`·테스트). timeout 경로 없음 → I15 |
| T26 | COVERED | `app/test_boot_reconcile_i5.py::test_boot_rearm_store_fault_stays_degraded_fail_closed` · `risk/test_engine.py::test_stale_portfolio_or_protection_debt_denies_new_risk` | `app/boot.py:193-291` · `storage/effect_store.py` | 디스크 full은 store-fault 대리 검증(ENOSPC 전용 없음) → I01 |
| T27 | COVERED | `research/learn/test_acceptance_trials_pit.py::test_a_renamed_campaign_and_holdout_cannot_reopen_the_same_data` | `research/learn/trials.py:85-115,346-356` | — |
| T28 | COVERED | `research/replay/test_report.py::test_a_bankrupt_account_is_a_terminal_row_not_a_finite_return` · `position/test_classifier.py::test_liquidation_and_tp1_fire_on_exact_boundary_touch` | `position/classifier.py:69-98` · `risk/portfolio_reducer.py:334` | 무손절 포지션은 protection_debt로 차단되므로 원안(R00) 재현은 격리 simulator에서만 → R01 |
| T29 | **MISSING**(v3 신규) | — | v3 커널 `rust/crypto-scenario`(미구현) | 여지 게이트 → **I26** |
| T30 | **MISSING**(v3 신규) | — | `rust/crypto-map` LSM + `crypto-scenario` 짝 카드 | **I24·I26** |
| T31 | **MISSING**(v3 신규) | 반대 증거 `entry/invalidation.py:276`(트리거 TF 종가 무효) | `rust/crypto-campaign` | sTF 무효화 → **I30** |
| T32 | **MISSING**(v3 신규) | — | `rust/crypto-campaign` | **I30** |
| T33 | **MISSING**(v3 신규) | 부분 유사 `B_breakout_day` acceptance 경로 | `rust/crypto-map` PROVISIONAL | **I24·I27** |
| T34 | **MISSING**(v3 신규) | 반대 증거 `position/payoff.py:634-640`(위치로만 역할 재분류) | `rust/crypto-map` role_history | **I24** |
| T35 | **MISSING**(v3 신규) | 반대 증거 `trend_regime_started` = 청산(2026-09-19 BTC 원장) | `rust/crypto-campaign` PROMOTE | **I30** |
| T36 | **MISSING**(v3 신규) | 부분 유사 `risk/management.py:481-505`(합산 청산 검사) | `rust/crypto-campaign` | **I29·I30-a·I30** |
| T37 | **MISSING**(v3 신규) | — | `rust/crypto-scenario`·`crypto-campaign` | **I26·I29** |
| T38 | **MISSING**(v3 신규) | 부분 유사 `research/replay`(source digest) | `rust/crypto-runtime` decision hash | **I32** |
| T39 | **MISSING**(v3 신규) | 반대 증거 `app/worker_group.py:83-100`(한도 소진 = 영구 정지, 2026-09-18 실사고) | `rust/crypto-runtime` supervisor · 현행 봇은 2026-09-23 정지(핫픽스 없음) | **I34** |
| T40 | **MISSING**(v3 신규) | — | `rust/crypto-scenario`·`crypto-campaign` | **I26·I29** |
| T41 | **MISSING**(v3 신규) | — | `rust/crypto-map` | **I23** |
| T42 | **MISSING**(v3 신규) | — | `rust/crypto-scenario` | **I26·I28** |

#### 계약 실재 확인 (D07)
| 계약 | 구현 | 대표 테스트 |
|---|---|---|
| PIT `available_at` | `storage/source_availability.py:1038-1041` · `app/source_catalog.py:622-623` | `storage/test_source_availability_queries.py::test_future_visibility_is_excluded_…` |
| 승인 일회성 · kill epoch | `storage/kill.py:250,638,795` + effect claim fencing | `storage/test_effect_store.py::test_kill_epoch_advance_denies_stale_order` |
| SL no-retreat | `position/stops.py:27,52-80` · 소비 `position/intent.py:832` · `position/llm.py:199` | `position/test_stops.py::test_long_retreat_clamps_to_no_improvement_noop` |
| 부분체결 · late fill · cancel race | `execution/lifecycle.py:39-81,449-452` | `execution/test_lifecycle.py::test_cancel_then_late_fill_is_adopted_…` |
| 크래시 복구 | `app/boot.py:193-291` | `app/test_boot_reconcile_i5.py::test_boot_rearm_store_fault_stays_degraded_fail_closed` |
| LLM fallback | `position/llm.py:171-218` (`DETERMINISTIC_FALLBACK`) — 라이브 배선 미발견 | `position/test_llm_clamp.py::test_stale_mismatched_or_low_confidence_proposal_falls_back` |
| holdout 계보 | `research/learn/trials.py:85-115,346-356` | `research/learn/test_acceptance_trials_pit.py::test_a_renamed_campaign_and_holdout_cannot_reopen_the_same_data` |

미확인: 테스트 381파일 중 ~30파일만 열람(반증 grep `interpolat|rung|ladder`, `breakeven|be_earn_r|pyramid` 0건) · pytest 미실행 · `pipeline/results/session_*` 미조회 · T12 상위 lattice(priority/service) 추가 게이트 전수 미추적.

#### 설계·구현·경제성 완료는 분리한다
설계 완료에는 용어·책임·상태 전이·산식·필수 설정·미측정 처리·원본 매핑·반례가 필요하다. 구현 완료에는 실제 코드 경로·회귀·E2E·복구 결과가 필요하다. 경제성 완료에는 동결 정책·적격 자료·미사용 평가·총비용·유효 표본·불확실성이 필요하다. 세 배지를 하나의 완료율로 합치지 않는다.

### TEST-03 · v3.1 반례 T43~T137
- 번호: T43~T49 = SAF finding 번호 그대로, T50~T109 = v3.1 신규, T110~T125 = 데이터 수명주기 시험(부록 S-06), T126~T137 = 부록 S. TEST-01 T01~T42와 번호가 겹치지 않는다(T01~T137 연속).
- 판정: 전부 **MISSING**(v3 설계, 2026-09-23). 구현은 `rust/` 커널·`python/`이 한다. "PLAN·check" 열은 수용 작업(PLAN ID) 또는 진행률 check다.
- 출처 열의 §기호는 v3.1 설계 원문(`docs/research/2026-09-23-scenario-first-v3/`)의 절이고, S-NN은 부록 S다.
- 생성기(`scripts/viz/build_cryptoplan.py`)는 D08-b(2026-09-24)부터 이 절을 읽는다(T01~T137과 접미 `T112c` 등 링크).

| ID | 주입할 상황 | 기대 결과 | 출처 | PLAN·check |
|---|---|---|---|---|
| T43 | BUILD 대기 중 KILL_ENTRIES | 증가 취소, 신규 0, 보호·TACTICAL 유지 | SAF-01 | I29 |
| T44 | 승인 뒤 kill_epoch 증가 | 효과 거절(reduce-only는 통과) | SAF-01 | I29 |
| T45 | 비핵심 심볼 의도 | `SYMBOL_NOT_ALLOWED` | SAF-01 | I22·I29 |
| T46 | 전 단계 체결 뒤 (a) E 체결 (b) 종가 관통 청산 | 손실 ≤ R0_plan × (1 + slip_allow). 초과는 `PROTECTION_SLIPPAGE_EXCESS` 기록 | SAF-05 | I29 |
| T47 | mark WS 0 + REST timeout 중 E 관통 | 복구 뒤 소급 체결, 재생과 같은 체결가 | SAF-06 | I31 |
| T48 | 거시 actual 수정치 | 발표 시각 결정에 미포함 | SAF-07 | R06 착수 조건 |
| T49 | 반응·등급을 미래 창으로 소급 | 불가, revision 시계열로만 | SAF-11 | I23 |
| T50 | SB 보유, sTF 1봉 BEYOND 하향 뒤 다음 종가 ≥ mid | 보유 유지, 스프링 CONFIRMATION | §C | I24 |
| T51 | D1 멤버 구역을 쓰는 1H SB, 윅이 I와 E 사이 | 보유. 종가 R(bar)면 HELD | §C·§E-2 | I24 |
| T52 | HELD → 재접촉 → 2봉 BEYOND 하향 | SB EXIT. 같은 사건의 SX 진입 0, 다음 RETEST_REJECT에서만 | §C·§D-2 | I24 |
| T53 | BREAK_FAIL 뒤 새 BEYOND | 새 break_id → ACCEPT → RB TRIGGERED | §C | I24 |
| T54 | BROKEN_PROV 뒤 DEAD / FAR_HALF / ≤ mid 종가 | 동결 / 동결 / BREAK_FAIL | §C-3 | I24 |
| T55 | BROKEN_PROV dwell 3(DEAD 포함) | BREAK_VOID → TESTING. 체결분은 HOLD_CHECKPOINT | §C | I24 |
| T56 | TESTING 12봉 무결과 | APPROACHING. 다음 TOUCH = 새 에피소드 | §C | I24 |
| T57 | APPROACHING 종가 거리 > n_leave | IDLE | §C | I24 |
| T58 | TESTING, 형태 없이 접근 쪽으로 1.0·A 이탈 | HELD(DEPART) → 거부형 TRIGGERED | §C | I24 |
| T59 | SCOUT 체결, 형태·DEPART 없이 TTL | 다음 sTF 종가 EXIT(`SCOUT_UNCONFIRMED`) | §D-1 | I26 |
| T60 | TTL 만료 뒤 새 TOUCH | 새 card_id | §D-6 | I26 |
| T61 | 09-18 13:00 1H 봉(구역 5개 관통) | 구역별 독립 전이. sTF 범위만 있으면 봉 안 체결 0 | §C-5·FX-0918-A | I24 |
| T62 | 에피소드 중 ATR 급변·병합 | 동결 기하·계수 승계, 같은 hash | §B-3 | I23 |
| T63 | 비용 하한에 못 미치는 가까운 MINOR blocking | 카드 미생성(건너뛰기 0) | §B-6 | I23 |
| T64 | 거부형: 미확정 접근 기원 고점이 진입 위 24 USD | T1 = 그 고점 → 미생성 | §B-4 | I23 |
| T65 | 돌파형: 접근 기원 극점 | 미적용 | §B-4 | I23 |
| T66 | 진입 띠와 T1 사이 새 blocking 확정 | 카드 REVISED / 캠페인 REPLAN | §B-6 | I23 |
| T67 | CONVICTION 지정가 여지 재검사 실패 | SKIPPED, 재배분 0 | §E-1 | I27·I28 |
| T68 | TRIGGERED 순간 미체결 SCOUT | 취소, CONFIRMATION만 게시 | §E-5 | I27·I28 |
| T69 | SECONDARY 카드 | SCOUT 0. 예외는 BTC MAJOR 지지 HELD 알트 반등 SECONDARY만 | §E-1 | I27·I28 |
| T70 | 롱 캠페인 중 같은 심볼 반대 카드 TRIGGERED | DENY `OPPOSITE_CAMPAIGN_OPEN` | §D-3 | I26 |
| T71 | 열린 캠페인 T1 구역의 진입 RB와 PYRAMID ① 동시 | PYRAMID만 | §D-3 | I26 |
| T72 | 같은 level_id에 1H·4H 롱 | 캠페인 1개. 늦은 쪽은 증거 흡수(R 0), 같은 봉이면 4H | §D-3 | I26 |
| T73 | 5심볼 동시 HELD, 증거금 3개분 | 매 재생 같은 3개 + `CAPACITY_RANKED_OUT` | §D-4·S-02 | I29 |
| T74 | BTC 1H MAJOR 저항 TESTING + ETH AGAINST 롱 | AGAINST 유지 | §D-0 | I25 |
| T75 | rank 함수 입력 전 조합 | 모든 조합에 값이 정의됨(속성 시험) | §D-0 | I25 |
| T76 | LATE 뒤 EMA 깜빡임 | 레그 수 유지 | §D-0 | I25 |
| T77 | 위쪽에 blocking 후보 4종 혼재 | T1 = 가장 가까운 blocking | §B-4 | I23 |
| T78 | τ 필터 적용 | sTF와 같은 TF의 MINOR만 제거. 4H PH 78,314.9 유형은 유지 | §B-3 | I23 |
| T79 | T1 REJECT: 평단 위 확정 HL 없음 / 있음 | 러너 EXIT / S := S_cand 유지 | §F-4 | I30 |
| T80 | T1_NEAR_REJECT(CLV ≤ 0.3, 미터치) | TACTICAL 미체결분 post-only 실현 | §F-4 | I30 |
| T81 | T1 ACCEPT 2봉(리테스트 없음) | S ≥ T1.lo − ε | §F-4 | I30 |
| T82 | 구조 ratchet 뒤 봉 중 급락 | E_rt(= S − 0.5·A_pin)에서 체결 | §F-2 | I31 |
| T83 | 잠긴 이익을 넘는 위험의 PYRAMID / 미체결 BUILD 예산 이월 | 거절 / 거절 | §F-6 | I29 |
| T84 | 청산가가 E_rt 안쪽 | `LIQ_BEFORE_EMERGENCY` | §E-6·S-13 | I29 |
| T85 | 창 안 T1 REJECT / 창 안 PULLBACK_RESUME | REDUCE 정상 / 창 뒤 재평가 | §F-9 | I30 |
| T86 | 펀딩 정산 시각의 sTF 종가 | 크기 불변 | §F-9 | I30 |
| T87 | 72봉 무사건 | room_now로 HOLD/REDUCE/EXIT 결정적. 비용 κ 초과 → HOLD 불가. REDUCE 1회 뒤 EXIT | §F-8 | I30 |
| T88 | KILL_FLATTEN / KILL_ENTRIES | 전 캠페인 reduce-only EXIT·미체결 취소·래치 유지 / 보유 유지 | §F-12 | I30·I30-a |
| T89 | config_hash만 변경 / engine 변경 | 핀 config로 관리 지속 / PROTECT_ONLY | §F-12 | I30 |
| T90 | AGAINST T1 도달 | resting 100% 실현, PROMOTE 대상 아님 | §F-10 | I30 |
| T91 | NEUTRAL 러너 + T1 ACCEPT + WITH 전환 | PROMOTE, S 상향, R0 불변 | §F-10 | I30 |
| T92 | 같은 시각 묶음 사건 셔플 | 같은 hash | §C-7·S-03 | I32·I34 |
| T93 | 재기동 중 경과한 SCOUT 시간 상자 | 소급 진입 0. 소급 위험 축소 즉시(`_LATE`) | §C-8 | I32·I34 |
| T94 | sTF 봉 GAPPED | 전이 보류, 신규 0, 보호 유지 | §C-6 | I24 |
| T95 | GAP_THROUGH | GAPPED 태그, 돌파형 SCOUT 0, ACCEPT 계수만 | §C-5 | I24 |
| T96 | 배수 곱 결과가 최소수량 미달 | 레그 폐기(클램프 없음) | §E-3 | I29 |
| T97 | 게시 뒤 체결 전 스윕 심화 / mark가 E 관통 | cancel/replace로 E·q 재산출 + 게이트 재실행 / 취소 | §E-2 | I27·I28 |
| T98 | p* ±1틱 가격 | 게이트 통과·실패가 정확히 갈림(정확 선형식) | §E-4 | I29 |
| T99 | 같은 틱 논지 EXIT + 미체결 CONFIRMATION | 증가 취소가 먼저, 결정 1개 | §E-5·§F-3 | I30 |
| T100 | FX-0918-A 사건 시각표·카드 결정표 | 재현(게이트 아님, 1회 보고) | §I-1a | I23·I33 |
| T101 | FX-0918-B 사건·체결 벡터 | 재현(수량 양자화 뒤 20% 체크포인트에서 재동결) | §I-1b·S-01 | I33 |
| T102 | SCOUT만 체결 후 손절 | −R_filled 기록, R0_plan 분모 병기 | §E-3 | I29 |
| T103 | +0.7R에서 새 HL | ratchet(proof_r 없음) | §F-2 | I30 |
| T104 | 독소 사건 3회 panic | `EventQuarantined`, 심볼 reducer 동결, 보호 판정 계속 | §F-12 | I32·I34 |
| T105 | D-8 B군 설정 키 존재 | 부팅 실패 | §F-12 | I22 |
| T106 | LLM 폴백 | instrument_ids ∩ CORE에 fallback_block_s 동안 SCOUT·신규 보류, 보호 무영향 | §F-12 | I30 |
| T107 | HELD 다음 종가 BEYOND | 같은 봉 새 에피소드 TOUCH + CLOSE_BREAK | §C-4 | I24 |
| T108 | RB SCOUT(TESTING 중 체결) 뒤 sTF HELD(저항 거부) | RF 발화 = RB 논지 사망 → EXIT | §D-2 | I24 |
| T109 | map_bias_source = TRANSITION | 4카드 전부 SECONDARY(RANGE 행보다 우선) | §D-0 | I25 |
| T110 | 용량 plateau: 가상 시계로 3일 재생, 모든 스트림 가동 | store별 바이트가 예산 안에서 평탄, `retention_debt` 1일 이내 | S-06 | C100-08 |
| T111 | 레지스트리 도달성: 보존 정책 없는 테이블·스트림 추가 | 컴파일 실패. 스키마 불일치면 부팅 실패 | S-06 | C20-12 |
| T112 | 정비 멱등성: compaction·봉인 2회 실행 | 매니페스트·논리 해시 동일, 2회차 no-op | S-06 | C90-11 |
| T113 | 크래시 수렴: staging 쓰기·rename·매니페스트 교체·삭제 각 지점에 kill 주입 | 재실행하면 같은 최종 상태, 고아 staging은 GC | S-06 | C90-11 |
| T114 | 논리 해시 불변: 시간 세그먼트 → 일 compaction → ZSTD 재압축 | Merkle root 동일, decision hash 동일(T38) | S-06 | C20-09 |
| T115 | PIT revision: 라이브 봉(WS 결손) 뒤 공식 백필을 별도 revision으로 적재 | 재생은 available_at ≤ decision_at revision만 보고 라이브 decision hash와 일치 | S-06 | C20-10 |
| T116 | 원장 행 상한 초과 페이로드(17KB) | 거부, digest 경로로 우회 | S-06 | C80-05 |
| T117 | P0 격리: 체크포인트·대량 revision 쓰기 도중 ADJUST_PROTECTION | P0 commit p99가 예산 안. 지연 중 기존 stop 유효·degraded 표시 | S-06 | C80-05 |
| T118 | 능력 진동: markPrice 재연결 100회 | durable 사건 ≤ 평활 전이 수(히스테리시스) | S-06 | C80-10 |
| T119 | 워터마크 가드: 가짜 여유 공간 제공자로 W0→W5 | 단계별 차단 순서가 `ARCHITECTURE.md` §3 표와 일치, W4에서 신규 위험 0 | S-06 | C90-11 |
| T120 | ENOSPC 주입 | ballast 해제 → P0 commit 성공 → 보호 전용 모드 | S-06 | C90-11 |
| T121 | 원장 회전: 열린 캠페인을 둔 채 회전 조건(`ARCHITECTURE.md` §3 저장 계약) 도달 | 새 세그먼트에 이월, 해시 체인 연속, 행 삭제 0 | S-06 | C90-11 |
| T122 | 백업 복원: COLD 세그먼트와 체크포인트 복원 | 해시 체인 검증 → 캠페인·섀도우 주문·예약·보호 대사 일치 | S-06 | C100-09 |
| T123 | holdout 무결: JSONL 행 변조 | prev_sha256 불일치 탐지 → 부팅 실패 | S-06 | C20-11 |
| T124 | DuckDB 읽기 전용: 카탈로그 rw 열기 시도, 재생성 중 읽기 | rw 거부. 리더는 구 세대 또는 신 세대 중 하나만 봄 | S-06 | C20-09 |
| T125 | small-file: 8MB 미만 파일이 봉인 창을 지남 | 다음 정비에서 병합 | S-06 | C90-11 |
| T126 | 교차 golden(정수 e8): SHORT, P 82,150, E 82,680, slip 20, f_m 0.0002, f_t 0.0005, R0_plan 70 USDT, s_stage 0.40, step 0.001, min_notional 50 | u = 607.77(u_e8 60,777,000,000), q = 0.046(q_e8 4,600,000). 비교 exact | S-01 | C60-03 |
| T127 | v3 첫 부팅(inbox 행 0 ∨ inbox 부재 ∨ Arm A 래치 ON) | 신규 0, KILL_CLEAR 적용 뒤에만 신규 | S-11 | C60-07·C90-10 |
| T128 | 가동 중 inbox 판독 불가 | 다음 step KILL_ENTRIES, 보호·축소 유지, FLATTEN 자동 해제 0 | S-11 | C90-10 |
| T129 | mark 4원천 10분 결손 중 가격이 E 관통 | 먼저 복구된 S4로 소급 체결, 체결가 = EXEC-00 식, 태그 LAST_1M. 나중에 S3가 복구돼도 재체결 0. 손실 > R0_plan이면 `PROTECTION_SLIPPAGE_EXCESS` | S-12 | C80-03 |
| T130 | 같은 1m 경계에서 E_rt 관통과 R6(종가 S_close 너머) 동시 | ③ 보호가 먼저 체결, R6은 재고 0으로 no-op. 결정 묶음 1개, 재생 해시 동일 | S-03 | C80-07 |
| T131 | BNB 행(mmr 0.010) 적용 | L* = E-먼저 조건을 만족하는 최고 레버리지. L* < 1이면 DENY `LIQ_BEFORE_EMERGENCY` | S-13 | C60-05 |
| T132 | 미실현 이익 / 미실현 손실 | R0_plan을 늘리지 않음 / 줄임 | S-13 | C60-03 |
| T133 | 1H SB 보유 중 4H 반대 구조 확정, 구역 유지 | EXIT 0, runner 0, PYRAMID 0. 이후 짝 발화 때만 EXIT | S-15(D-38) | I30 |
| T134 | BURNED 창 안의 FINAL 개봉·로드 요청 | 로더 거부 | S-08 | C10-11·C20-11 |
| T135 | R07-a 목록 밖 config_hash로 재생 요청 | `crypto-runtime replay` 거부(N 초과 방지) | S-17 | C90-03 |
| T136 | BOOK만 결손 / 1m·BOOK 모두 결손 | 1m SWEEP_RECLAIM SCOUT 허용·경계 고정가 / 5m SCOUT. 두 경우 모두 CONVICTION 25% 정상 | S-16 | C60-02 |
| T137 | crate 의존 그래프 검사(arch_deps) | `domain←data←map←scenario←campaign←shadow`의 부분그래프, scenario→campaign 0 | S-02 | C10-10 |

#### FX 계약 벡터 요약 (v3.1 §I 작동 예시. 전문은 `docs/research/2026-09-23-scenario-first-v3/` 원문)
- 수량은 BTCUSDT stepSize 0.001로 floor한 값이다(부록 S-01 N-1). 손익은 양자화 전 수량으로 계산한 v3.1 원문 값이며, 양자화 수량으로 다시 계산해 20% 체크포인트에서 재동결한다. 재동결 전에는 손익 칸을 기대값으로 쓰지 않는다.

| 벡터 | 종류 | 입력 요지 | 기대 요지 | 상태 |
|---|---|---|---|---|
| FX-0918-A (T100) | 실측 지도·실측 봉, BTC 1H 2026-09-18~19 | D1·W1 TRANSITION → map_bias NEUTRAL, 출처 TRANSITION → 4카드 SECONDARY(SCOUT 0, m 0.49). A_1H 366.3 | 1H 후보 카드 7건 전부 ROOM_FAIL/COST_FAIL(net_room_r −0.131~0.561), 4H 뷰도 0건, 캠페인 0. 봇의 08:07 77,793.68 진입 시점에 Ztop은 TESTING, 카드 없음 | 1회 보고(게이트 아님) |
| FX-0918-B (T101) | 주입 지도 + WITH, 합성 계약 벡터(실측 봉) | Z_B [77,291.2, 77,477.4], T1 [78,131.7, 78,314.9], R0_plan 100 | SCOUT 77,532.3 체결(q 0.065, 원문 0.06583) → TACTICAL 78,168.3 체결 → CONFIRMATION·CONVICTION SKIPPED → 12:00 T1 HELD, 규칙 C로 러너 EXIT. 원문 손익 +31.9 USDT | 재동결 대기 |
| I-2 | 합성: 레인지 역행 SB → 박스 상단 ACCEPT → PROMOTE → PYRAMID | RANGE(NEUTRAL, PRIMARY), R0_plan 70, 지지 [75,000, 75,200], T1 [77,050, 77,550], T2 [78,700, 78,900] | q SCOUT 0.048 · CONFIRMATION 0.039 · PYRAMID① 0.029(원문 0.04892 · 0.03936 · 0.02904). PROMOTE 때 R0·실현 불변. 원문 결과 약 +218 = 3.1 R0_plan | 재동결 대기 |
| I-3 | 실측: 추세 끝물 롱 차단, BTC 2026-09-19 18:00 UTC | 뷰 [81,093.4, 81,512.5] MAJOR, SB 기준가 81,565.6, E 80,827.7 | T1 후보 3개 net_room_r −0.117 / 0.132 / 0.563 → 모든 문턱(≥ 0.6)에서 미생성. 역사실은 E 관통(−1 R_E) 경로 | 확정(수량 없음) |
| I-4 | 합성: 가짜 돌파 숏(RF-U) | RANGE(NEUTRAL), R0_plan 70, 저항 [82,000, 82,200], T1 [80,800, 81,000] | q SCOUT 0.046 · CONFIRMATION 0.036(원문 0.04607 · 0.03615). 원문 경로별 손익 (a) T1 +55.6 (b) 논지 사망 −24.5 (c) 봉 중 스파이크 E_rt −52.5 = R_filled (d) 1봉 arm −22.9 | 재동결 대기 |
| I-5 | 합성: 정체 체크포인트 + 이벤트 창 | 1H SB WITH, R0_plan 100, 0.17 BTC @ 76,000, T1 [77,500, 77,700] | 72봉 HOLD(room_now 1.38) → 108봉 HOLD → 144봉 REDUCE 40% → 다음 발화 EXIT. CPI 12:30 UTC 창 [12:25, 12:45]에서 증가 취소·TACTICAL 체결 허용, FOMC 18:00 창 [17:45, 18:30] | 확정(규칙 벡터) |
| T126 | 교차 golden | TEST-03 T126 행 | u_e8 60,777,000,000, q_e8 4,600,000 | exact |


---

## §14. 시나리오 × 레시피 × 현행 코드 — 카드 → 레벨 상태 → 단계 → 관리 (v3)

> v3(2026-09-23). 이 절은 §5 카드·레시피 계약을 **현행 Python V3 코드(Arm A) 위에 올려놓은 것**이다. 열 "현행 코드"는 코드가 지금 하는 일(2026-09-16·09-23 실측), "목표"는 §3~§6 계약, "차이 → PLAN"은 `PLAN.md` v3 ID(I20~I37·R05~R09)가 닫을 간격이다. v3 커널은 `rust/`에 새로 쓰므로(D-20) "차이"는 **Python 수정이 아니라 Rust 구현 대상**이다. 경로는 `00_auto_trade/src/auto_trade/` 기준. 읽지 않은 것은 §14-7에 적었다.

### §14-0. 모든 카드가 공유하는 공통 엔진 (현행 실측 → v3)

| 단계 | 정책 | 현행 코드 | 현행 값·규칙 | 목표(§3~§6·§8)와의 차이 → PLAN |
|---|---|---|---|---|
| 지도 | 레벨 TF | `structure/book.py:50-62` | 구조창 TF = M1·M3·M5·M15·H1·H4(각 100봉). D1은 스냅샷에 안 들어오고(`app/loops/scan_loop.py:737-782`) W1·MO1은 정책 표(`market_data/horizons.py:78-81,176-179`)에 행이 없어 KeyError | **MO1/W1/D1 지도 신설**(OBS-02·03). D1은 fetch floor + 장부 표 1행, W1은 정책 표 3개 + retention·pivot_k, MO1은 D1 재집계 → **I23** |
| 지도 | 레벨 생산자 | `structure/swing.py:87-89,146-316` · `structure/profile.py:342` · `structure/naked_poc.py:135-188` · `structure/round_grid.py:136` | 스윙 클러스터(터치·거부·held 계보), VPVR 240bin, 일 세션 naked POC, 라운드 | 재사용(TF 확장). 기간 레벨(전일/전주/전월 고저·시가) 신설 → **I23** |
| 지도 | 구역 정체성·강도 | `structure/models.py:76-155` · `structure/book.py:365-425` | zone lo~hi, `base_strength` = n/(n+1), 교차 TF 병합(대표 = 느린 TF) | 강도 **튜플**(TF 등급·반응×유지율·피로도·최근성), MAJOR/MINOR, `role_history` → **I23** |
| 지도 | 레벨 상태 | 없음 — 장부는 스캔마다 무상태 재계산. 뚫림 = 종가 2봉(`swing.py:150,300-316`), 역할 = 위치(`position/payoff.py:634-640`) | 상태기계·역할 전환 이력 부재 | **레벨 상태기계 + LevelEvent 원장**(OBS-05) → **I24** |
| 추세 | 방향·전환 | `market_data/market_view.py:364-418` · `market_data/conditions.py:747-` | EMA20/50 ∧ 기울기 방향, held 확인, ADX+Hurst 국면(방향 없음), H4=structure/H1=context/M15=setup/M5=trigger 하드코딩(`market_view.py:134-135`) | 5상태(위치·건강도·**성숙도**·전환 위험) + HH/HL 분류기 + 정렬 태그 + BTC 컨텍스트(STATE-01~04) → **I25** |
| 시나리오 | 가설 생성 | `setup/materializer.py:112-232` `build_hypothesis_set(state, opinions)` · `app/loops/scan_loop.py:1903-1915` | **무기 opinion에서** 가설 생성, "not an order gate" | **카드는 지도·레벨 상태에서 생성**(D-13). 여지 게이트·짝 카드·주/부·TTL·revision(SC-CORE) → **I26** |
| 시나리오 | 관문형 실험 | `crypto-scenario-v1` `scenario_intelligence/engine.py:544-580` `gate_opinion` | 전략 발화 뒤 ABSTAIN만 가능, 보정표 없으면 OBSERVE_ONLY | **폐기**(D-13). Interpretation 필드(성숙도·전환 위험·여지)는 STATE-01로 흡수 |
| 발화 | 무기 평가 | `strategies/evaluator.py` · `strategies/confluence.py:24-29,173` | 45초마다 19무기 × 2방향 × 5심볼, 선언 증거 집합 전부 충족 검사 | **ARMED 카드에 붙은 레시피만** 평가(§5). 무기 → 레시피 패키지(TOML) 9 + 증거 3 → **I27** |
| 발화 | 트리거·무효 | `entry/trigger.py:104-191` · `entry/invalidation.py:267-344` | mark-in-band, leg TF 확정봉 되찾기, **트리거 TF 종가 무효** | 트리거 문법 v3(RETEST_REJECT·BREAK_FAIL·LEVEL_APPROACH 추가), 무효화 3층(sTF thesis · pre-trigger · emergency) → **I27·I30** |
| 발화 | 미세구조 | `market_data/orderbook.py` · `execution/queue_model.py:1-34` · BAR_FLOW(RF3) | 호가 동기·큐 모델·테이커 흐름 존재 | SCOUT 타이밍 사건(1m 스윕·흡수·불균형) → **I28** |
| 기하 | 구조 손절·목표 | `setup/geometry_primitives/structural_stop.py:89,98,116-126,375-408` · `structural_target.py:305-342` · `setup/structure_location.py:339-485` | 버퍼 0.25·바닥 0.5·도달 한계 3.0 ATR **트리거 TF 기준**, 받침 = 트리거 TF 피벗 ∨ H1+ 장부 중 가까운 쪽, 목표 = 비용 넘는 최근접(TF 무필터 무기 11개) | 자 = **시나리오 TF**, 목표 = **지도의 다음 레벨**(SC-CORE) → **I26·I30** |
| 레이어 | 사다리·ADD | `setup/geometry_primitives/ladder.py:22-33,69-81,105-120,243-245` · `position/adds.py:1-88,282,1334-1391` · `position/charter.py:166` | 2차 rung = 갭 50% **산술점**, 불타기 = 0.5R proof + 되돌림 밴드(M3 스윙), 확인창 M3 | BUILD 40/35/25 + PYRAMID ①②(레벨 사건) + 총위험 불변(MGMT-03·RISK-00), 기존 세부는 I30-a에서 이관 판정 → **I29·I30-a·I30** |
| 관리 | BE·트레일·부분익절 | `position/payoff.py:485-536,554-679,1200-1261` · `position/soft_facts.py:123` · `position/barrier_facts.py:209-268` | BE 1.0R 고정, 트레일 앵커 = **M3 스윙**(k=2) ∨ H1+ HVN 중 타이트, 부분익절 고정 비율, 거부 판정 M3 | 보호 = 2선(S_close 구조 ratchet: 새 k_trail(2) 스윙 − ε, R 문턱 없음 · E_rt, MGMT-05), 익절 = T1 안쪽 TACTICAL resting T1_near + 0.10·A_pin(MGMT-02), 러너 = 규칙 C(D-25) → **I30** |
| 관리 | 구조 반전 청산 | `position/disqualifiers.py:38-56` · `app/manage_execution.py:1065,2559` | H1/H4 EMA 반전 2봉 = P1 전량, `trend_regime_started` = 청산 | 전환 CONFIRMED만 청산, 레짐 전환은 **승격**(MGMT-06) → **I30** |
| 리스크 | 사이징·한도 | `risk/models.py:42-74,164,175,194` · `risk/joint_allocation.py` | `style_base_r` 1%, heat 6%/4%(D-8로 비활성 대상), 레버리지 10, 청산버퍼 1% | 정렬 배수·단계·E 기준 feasibility(청산가가 E_rt 바깥, RISK-00)·비용 예산 → **I29** |
| 집행 | 지정가 | `entry/execution_policy.py:151-267` · `app/entry_execution.py:3166-3231` | AGGRESSIVE 기본 taker, ADAPTIVE 9무기(측정 없으면 taker), PASSIVE 선언 0 | 구역 안 post-only 기본·추격 상한·시간 상자·3-arm(EXEC-00) → **I31** |
| 검증 | 재생 | `research/replay/` · `crypto-scenario-v1/research/fast_ab`(Rust, A_pullback parity 100%) | Python production 재생 30틱 424초, Rust는 admission seam + 무기 parity | **동일 커널 재생**·decision hash·절제 6축(EVID-00). 무기 parity 중단(D-20) → **I32·I33** |
| 운영 | 워커 정지 | `app/worker_group.py:83-100,465-477` | 재시작 한도 5 소진 → 영구 정지 + kill trip(2026-09-18 34h 실사고) | 보호전용 모드 + 알림(T39). 현행 봇은 2026-09-23 대표님 지시로 정지(핫픽스 없음), v3 = **I34** |

### §14-1. PB01 · 추세 지속: 눌림 구축과 재개 불타기 → SC-SB(WITH) · SC-RF 미러
| 단계 | 목표(§5 PB01·§6) | 현행 코드 | 차이 → PLAN |
|---|---|---|---|
| 가설 | 지도 지지 구역에서 조정이 끝난 뒤 재개 | A `strategies/trend_resume/A_pullback_swing/manifest.py:50-52` · A5 `:59-61` · A6 `:87-89` · L3 `:41-43`(`thesis_kind=CONTINUATION`) | 4무기 → PB01 레시피 1(+A6 숏 미러). L3(추세선)은 연구(§15) |
| 카드 | SC-SB가 ARMED(지지 APPROACHING)일 때만 평가, 주봉 저항 근접이면 여지 게이트로 미생성 | `allowed_regimes` A: TREND·TRANSITION·RANGE(`:70-72`) — 카드 개념 없음, 레벨 근접 조건은 detector 내부 | 카드 결합(§5) → **I26·I27** · 여지 게이트(T29) → I26 |
| 셋업 | 조정이 무효화 경계 안, 지도 지지 구역 접근 | `PullbackStructureDetector`·`TrendContinuationQualityDetector`(`manifest.py:118`) · `HtfDayPullbackStructureDetector` · `BreakdownShortStructureDetector` | detector 본문 미확인(§14-7). 레시피 이식 시 사건 순서만 옮긴다 |
| 기하 | 앵커 = 지도 구역, B·C = 실제 구조만, 목표 = 다음 저항(지도) | `setup/blueprint.py:109-118`(A: AT_STRUCTURE·runner 0.6·BOTH) · A5 `:73-80` · A6 `:97-108` · rung = 갭 50%(`ladder.py:243-245`) | 산술 rung 폐기(T08), 목표 지도화 → **I26·I30** |
| 단계·트리거 | SCOUT = 1m/5m 되찾기 ∨ REJECT · CONFIRMATION = sTF 종가 위 + HELD · CONVICTION = 새 HL ∨ 소저항 CLOSE_BREAK | 트리거 `("touch_anchor","close_reclaims_anchor")`(A `blueprint.py:251-256`, 고정 `"1h"`) · `a5_pullback_breakout_limit` · `a6_*_retest_limit` | 단계 3분할·사건 문법 이식 → **I27** |
| 불타기 | ② 눌림 재개(확정 LH 종가 돌파)당 1회, 레이어 위험 ≤ 0.5·R_filled × 0.5^(n−1), 최대 2, 캠페인 합산 E_rt 손실 ≤ R0_plan | ADD = CONT 3유닛(1.0/0.5/0.25), `pyramid_proof_r 0.5R`, 되돌림 0.2~0.5R, M3 확인창(`position/adds.py`) | R 도달 불타기 = 비교군(D-2), 레벨 사건 불타기(① T ACCEPT 뒤 리테스트 · ② PULLBACK_RESUME, 위험 단위 한도, RISK-00·MGMT-03) 신설 → **I30** |
| 관리 | T1 4시나리오(MGMT-02), 보호선 = sTF 스윙 − ε | BE 1.0R(`position/soft_facts.py:123`) · 구조 트레일 M3(`position/payoff.py:539-679`) · tp1 0.5 | 자(尺) 교체·승격 → **I30** |
| 무효화·재진입 | thesis = sTF 종가 구역 하단 − ε · emergency = 스윕 극점 − 버퍼 · 재진입 = 새 카드 | `closed_bar_beyond_boundary`(A `:113`, 트리거 TF) · 쿨오프 `entry/watcher.py:374-382` | 3층 무효화 → **I30** · 소비 키(T18) → I27 |
| 검증 | 카드만 vs 카드+PB01, 무추가/재개추가/가격추가, 구조보호/고정R보호 | `tests/auto_trade/strategies/test_a_pullback_near_setup.py`·`test_a5_htf_day_pullback.py`·`test_a6_breakdown_short.py` | 절제 ③④(EVID-00) → **I33** |

### §14-2. PB02 · 변동성 수축 이후 돌파·수용 → SC-RB · SC-SX
| 단계 | 목표 | 현행 코드 | 차이 → PLAN |
|---|---|---|---|
| 가설 | 지도 저항(지지) 밖 수용이면 확장 | B `strategies/breakout/B_breakout_day/manifest.py:40-42` · BM2 `:53-55`(MOMENTUM) · BM1 `:45-47`(`location_type=NONE`) | B·BM2 → PB02 레시피, BM1 은퇴(위치 근거 없음) |
| 카드 | SC-RB/SC-SX가 ARMED, CLOSE_BREAK 뒤 PROVISIONAL 동안 진입 0(T33) | B: TREND·TRANSITION(`:51`) · BM2: RANGE·TRANSITION·TREND(`:69-71`) · acceptance zone 자체 판정 | PROVISIONAL·ACCEPT 2봉·RETEST_HOLD를 레벨 상태기계로 → **I24·I27** |
| 셋업 | 수축(스퀴즈)·박스 상단 다중 터치 = 보조 증거 | `BreakoutAcceptanceDetector`·`BreakoutFlowQualityDetector`(STRUCTURE+VOLUME_FLOW) · `VolatilityContractionStructureDetector` | 수축 = 증거 제공자 → **I27** |
| 기하 | 기본 `CLOSE_BREAK→ACCEPT→RETEST_HOLD`, 실험 = 지속 ACCEPT | B `setup/blueprint.py:92-113`(AT_STRUCTURE·runner 0.5·PYRAMID_ADD) `breakout_retest`/`breakout_acceptance` 두 경로 실재 | 두 경로 = 같은 1차의 대안, 동시 구축 금지 검사 → **I27** |
| 단계·불타기 | SCOUT = 리테스트 유지 1m/5m · 불타기 ① = 다음 저항 ACCEPT+RETEST_HOLD | ADD = MOM 2유닛 · B만 PYRAMID_ADD | 레벨 사건 불타기 → **I30** |
| 관리·무효화 | BREAK_FAIL = 논지 사망(→ SC-RF), blue sky = 측정 이동 + 러너 | `closed_bar_beyond_boundary`(B `:108`) · `bm2_closed_bar_breaks_structural_stop` | 체류(ACCEPT) 규칙 명시 → **I24** · blue sky 목표 → **I26** |
| 검증 | 확인 증가 효과 vs 늦은 가격·미체결·놓친 확장 | `tests/auto_trade/strategies/test_bm2_vol_contraction.py` · B 전용 테스트 미발견 | BTC 2026-09-18 복기 재현(77,150 돌파→리테스트) = 첫 수용 시험 → **I33** |

### §14-3. PB03 · 실패한 이탈·스윕 후 구조 회복 → SC-SB · SC-RF
| 단계 | 목표 | 현행 코드 | 차이 → PLAN |
|---|---|---|---|
| 가설 | 이탈 미유지·구간 회복 → 반대 회복 | S `strategies/failed_auction/S_sweep_reversal_swing/manifest.py:35-37`(MEAN_REVERSION) · L1 `L1_fvg_reclaim_day/manifest.py:40-42` · L4 `mean_reversion/L4_scalp3m_mr_scalp/manifest.py:40-42` | S·L1 → PB03 레시피, L4 은퇴(극점 너머 포켓 = §5 금지) |
| 카드 | SC-SB(지지 스윕) · SC-RF(저항 Upthrust). AGAINST면 T1 전량 | S: RANGE·TRANSITION(`:46`) · L1: TREND·TRANSITION · 사건 순서(스윕 0.1~4% → 다음 15m RECLAIM, `detectors.py:50-83`) | 카드 결합·정렬 태그 → **I26·I27** |
| 셋업 | 경계·침투·회복의 시간 순서, 한 봉 내부 불명 = ORDER_AMBIGUOUS | `RangeEdgeSweepDetector`·`SweepReclaimQualityDetector`(STRUCTURE+EXECUTION_LIQUIDITY) · `FVGReclaimDetector` | 순서 모호 기록(T10) → **I27** |
| 기하 | 극점 I, 회복 띠 = 구역, 목표 = 지도 다음 레벨. 극점 너머 추가 금지 | S `setup/blueprint.py:67-76`(AT_STRUCTURE·runner 0.35·NONE·`max_holding_seconds=14400`) · L1 `:44-55` | 보유 시간 상한 폐기(HOLD_CHECKPOINT로 대체, MGMT-07) → **I26** |
| 단계·트리거 | SCOUT = 1m/5m 되찾기 · CONFIRMATION = sTF 종가 + HELD/FAILED · 2차 = 회복 구역 재시험 | `liquidity_sweep_reclaim`/`close_reenters_range_after_sweep`(S `:69`) · `fvg_reclaim_entry_window`(L1 `:47`) | 단계 이식 → **I27** |
| 관리 | 첫 반대 구조(T1) 재평가, 1H/4H 반전 확인 시 **PROMOTE** | MR 1유닛 · runner 0.35 · SCALP/SWING 청산 스타일 | 승격 revision → **I30** |
| 무효화 | thesis = sTF 종가 구역 반대편 · emergency = 극점 ± 버퍼 | `closed_bar_beyond_boundary`(S `:71`) · `closed_bar_beyond_fvg_far_edge` | 3층 무효화 → **I30** |
| 검증 | 실패 돌파 실재·봉 내부 순서·단순 터치와 다른 행동 | `tests/auto_trade/strategies/test_fvg_reclaim.py` · S 전용 미발견 | → **I33** |

### §14-4. PB04 · 균형구간 회귀·구조 기반 재고 순환 → RANGE의 SC-SB(하단) · SC-RF(상단)
| 단계 | 목표 | 현행 코드 | 차이 → PLAN |
|---|---|---|---|
| 가설 | 검증된 균형 구간 외곽→내부 복귀가 비용보다 큼. D-37: RANGE 출처 SB·RF = 주 카드 유지. "대형 코인 = 모멘텀"(§23-1)은 외부 문헌 가설이라 절제 ⑱(부 카드)로 비교 | RF1 `mean_reversion/RF1_band_fade_scalp/manifest.py:54-56` · L2 `:36-38` · R_gex `:90-92`(`style=day`) · RF3·RF4·RF6(crowding) | RF1·L2·R_gex 은퇴/연구, RF3·RF4·RF6 = **증거 제공자**(펀딩·군중 쏠림) |
| 카드 | 지도 방향 RANGE → NEUTRAL, 러너 40%, 목표 = POC/반대 외곽 | RF1·L4: RANGE만 · L2·R·RF3·RF4·RF6: RANGE·TRANSITION | 카드 결합 → **I26** |
| 셋업 | 외곽 접촉 후 내부 RECLAIM/REJECT | `KeltnerRsiBandReentryDetector`·`VwapSigmaBandReversionDetector`·`NakedPocMagnetDetector`·`GexExpiryPinFadeDetector`·`CrowdTopDivergenceFadeDetector` | 밴드 회귀 탐지 = 보조 증거 후보 → **R06** |
| 기하 | 하단 롱·상단 숏 각각 관측. 실재고는 심볼당 one-way 한 방향(D-27), 동시 양방향은 LAB-R01·R08 연구 전용 | 전 무기 OWN_STRUCTURE·second_entry NONE | 양방향 = **R08** |
| 레이어 | 추가 없음 | ADD = MR 1유닛, RANGE면 0(`setup/materializer.py:433-439`) | 정합. 유지 |
| 관리 | 중앙·반대 외곽 = 부분 실현, 박스 밖 ACCEPT = SC-SX/SC-RB CONFIRMATION → 승격 후보 | runner 0.35 · SCALP 청산(scalp 선언 6종) | 승격 경로 → **I30** |
| 검증 | 범위 사후 재그리기 편향, 실현익/미실현손 분리, 잔여 재고 | `tests/auto_trade/strategies/test_rf1_band_fade.py`·`test_naked_poc.py`·`test_rf3_crowd_fade.py` | → **I33** |

### §14-5. PB05 · 기존 추세 무효화 후 전환 정착 → 방어 구역의 SC-SX · SC-RB
| 단계 | 목표 | 현행 코드 | 차이 → PLAN |
|---|---|---|---|
| 가설 | 방어 HL/LH 구역 붕괴 + 반대 재시험 유지 → 새 추세 | C1 `strategies/breakout/C1_topping_reversal_swing/manifest.py:49-51`(`STRUCTURE_RECLAIM_FAILED_BREAK`) · BM3 `:38-40` · A6 | C1·A6 → PB05 레시피, BM3 = 보조 사건 |
| 카드 | 방어 구역의 SC-SX/SC-RB = STATE-02 전환 확정과 동일 사건 | C1·BM3: TREND·TRANSITION | 전환 3사건 분리·레벨 문법 → **I25·I26** |
| 셋업 | `OLD_STRUCTURE_BREAK→OPPOSITE_ACCEPT→RETEST_HOLD` | 6종 패턴 detector(`:114-121`) · `SupertrendFlipStructureDetector` | 넥라인 = 방어 구역으로 등록 → **I27** |
| 기하 | 기존 방향 종료 의도와 새 방향 개시 의도 분리, 한 주문 역전 금지 | C1 `setup/blueprint.py:17-35`(BOTH) · BM3 `:51-75`(NONE) | 새 캠페인 분리·같은 자리 역전 금지 → **I30** |
| 관리 | 첫 정착 후 PB01 재개 부품 · 재시험 실패 = 새 논지 사망 | 공통 엔진(§14-0) | → **I30** |
| 검증 | 약화/로컬 회복/전환 정착이 같은 표본을 3번 세지 않는지 | `tests/auto_trade/strategies/test_c1_topping_reversal.py`·`test_bm3_day5m_transition.py` | → **I33** |

### §14-6. 새 목표와 충돌하는 현행 정책 (v3 판정, I-작업 입력)
1. **가설이 전략 뒤에 온다** — `build_hypothesis_set(state, opinions)`(`setup/materializer.py:112-232`)는 관측 전용. v3 카드는 지도에서 생성(D-13). Python 수정 없이 Rust 커널이 대체(I26).
2. **지도 TF가 없다** — D1은 fetch floor 밖, W1·MO1은 정책 표 KeyError(`market_data/horizons.py`, `market_data/builder.py:288-313`). Rust 지도가 소유(I23).
3. **자(尺)가 트리거 TF·3분봉** — 손절 ATR·무효화 = 트리거 TF, 트레일·불타기·BE 유예 = M3(`structural_stop.py:375-380`, `payoff.py:624-626`, `charter.py:166`). v3 = 시나리오 TF(I30).
4. **레짐 전환 = 청산** — `trend_regime_started` 무효 조건(2026-09-19 BTC 청산 사유). v3 = 승격(MGMT-06, I30).
5. **관리 워커 영구 정지** — 재시작 한도 소진 시 자동 복구 없음(`app/worker_group.py:83-100`, 2026-09-18 34h 실사고). 현행 봇은 2026-09-23 대표님 지시로 정지했고 핫픽스하지 않는다. v3 런타임은 보호전용 모드(T39, I34).
6. **19무기 Rust parity 작업 방향** — `crypto-scenario-v1/research/fast_ab`의 A_pullback 100% parity는 전략 우선 의미론 보존. v3는 중단하고 지도 parity만 한다(D-20, EVID-00).
7. **1:1 전략↔도면 부팅 불변식**(`strategies/registry.py:28-44`) — 현행 봇에는 그대로 두고(로스터 불변, D-3) v3 카드 소유권 계약(D-4)은 Rust에서 구현.
8. **RR 게이트 부재**(S03 거부권 박탈) — 유지. v3 여지 게이트는 카드 생성 조건이므로 별개(D-17).

### §14-7. 미확인 영역 (이 절의 주장이 닿지 않는 범위)
detector 본문 19개 중 S·A·B 외 16개(대응 판정은 manifest `mechanism` 문구 기반) · blueprint `materialize()` 본문 17개 · `risk/sizing.py`·`risk/engine.py`·`position/service.py` 본문 · `crypto-scenario-v1`의 커밋되지 않은 변경 · 운영 저장소의 D1 백필 실적재 여부 · maker 경로 실제 선택 빈도(원장 미조회) · 코인별 W1·MO1 이력 길이(상장일) · `A_pullback_swing/manifest.py:63`("level's own TF")와 `blueprint.py:255`(고정 `"1h"`)의 불일치 의도.

### §14-8. I30-a 관리 코드 이관 처분표 (C30-10 · 2026-09-25)

> 원천 = `legacy_git_sha = 75116beb8fe6ab5d638705c7f7fea422ee4e874a`(C10-14 커밋 a29b3043 뒤 HEAD, 두 커밋 사이 `00_auto_trade/` 변경 0). 문서가 아니라 이 커밋의 git 객체를 읽는다 — 작업 트리의 다른 세션 미커밋 변경(`storage/scenario_store.py`)은 보지 않는다. 경로는 `00_auto_trade/src/auto_trade/` 기준.
> **범위 44모듈** = `position/*.py` 29 · `risk/management.py` · `execution/protection.py` · `entry/{lifecycle,premise,invalidation}.py` · `setup/geometry_primitives/*.py` 7 · `structure/swing.py` · `storage/kill.py`(flatten 정책) · `app/manage_execution.py`(kill-exit). 공개 최상위 def/class 309 + 대문자 상수 125 = **434 심볼, runtime-reachable 396**. D97~D103은 필수 점검(부팅 대사·exactly-once·회계·청산가·수량 양자화)의 범위 밖 원천이다.
> **도달성**(`scripts/research/manage_disposition_audit.py`): ① import 도달 = `app/__main__` + 조립 walk(`app/composition.py`가 `strategies/<family>/<weapon>/manifest.py`를 import)에서 import 엣지(함수 안 지연 import 포함) ② 심볼 도달 = 그 모듈들의 이름 참조 그래프(클래스는 메서드 전부 포함, 타입 주석만·`__init__` 재수출 import만의 참조는 제외). 정적 과대 근사이므로 조립에서 주입이 꺼진 경로는 따로 적는다: `position/playbook.py`는 참조는 있으나 **라이브 미주입**이다(`app/bootstrap.py:791` `playbook=None` 기본, `app/__main__.py:386` 미전달, `app/manage_execution.py:2589` `self._playbook is not None` 분기 = Replay Lab 전용) → 가동자산으로 올리지 않는다. `position/llm.py`는 참조 자체가 0이다.
> **판정 5등급**: KEEP-AS-IS = 값·목록을 그대로 옮김 · PORT-SEMANTICS = Rust로 다시 쓰되 입력→출력 의미 동일(golden exact) · ADAPT = 불변식은 승계하고 입력·단위·규칙은 v3 계약으로 바꿈 · DEMOTE-TO-EVIDENCE = 결정 권한 0, 증거·지표·절제 arm·why-not으로만 · RETIRE-RESEARCH = v3 정책에 없음, Arm A 기록으로만 남음. owner 표기 `campaign::m` = `crypto-campaign` crate의 `m`(ARCH §1-3, `scenario`·`shadow`·`runtime`·`map`·`domain`·`store`·`data`도 같음). golden = `tests/v3/golden/primitive/<p>/cases.jsonl`(목록 `golden_list.json`, 생성 `scripts/research/golden_export_<p>.py`). 제거 조건 끝의 C100-10 = P7 legacy authority zero(`00_auto_trade/` → legacy/).

| # | 모듈 | legacy symbol | 판정 | v3 owner | semantic delta | golden | 제거 조건 |
|---|---|---|---|---|---|---|---|
| D01 | `app/manage_execution.py` | `AuthorityKillExitSource` `KillExitFlatten` `KillExitSource` `AuthorityKillExitSource.flatten_decision` `ManageExecutionPipeline._kill_exit_decision` | PORT-SEMANTICS | `runtime::control`(AuthorityState) · `campaign::manage` R1 | 사유 prefix 판정(금지 veto 우선) → mode 판정. KILL_FLATTEN = 전 미체결 취소 → reduce-only EXIT·래치 유지. 권한 1회 읽기(Slice-9)·kill_epoch·가용 앵커 기록 승계 | — (mode 기반) | C70-05 green(T88) → C100-10 |
| D02 | `app/manage_execution.py` | `KillExitObservation` `AuthorityKillExitSource.observe_reason` | DEMOTE-TO-EVIDENCE | `shadow::counterfactual` | 관찰 사유(drawdown:)의 would-flatten 반사실 → EXEC-00 §3 역사실 경로, 결정 권한 0 | — | C80-04 green → C100-10 |
| D03 | `app/manage_execution.py` | `ManageExecutionPipeline` `ManageExecutionPipeline.run_once` `ManageExecutionPipeline._manage_position` | ADAPT | `runtime` step ⑨ · `campaign::manage` | 케이던스 manage 틱·reducer 락·lease·틱당 결정 1개 → 커널 step 단일 스레드, 평가마다 결정 묶음 1개(MGMT-01), 보호 판정은 ③에서 먼저(ARCH §5-5) | — | C70-01·C80-07 green → C100-10 |
| D04 | `app/manage_execution.py` | `ManageExecutionPipeline.reconcile_boot_protection` | PORT-SEMANTICS | `runtime::recovery` | 재기동 때 UNKNOWN 주문 종결·보호 재무장·부채 재산정, 미정합 = 보호전용 시작(fail-closed), kill 불변 → 체크포인트 + 전이 apply → 대사 → 정합 전 신규 0(ARCH §6-4, EXEC-05) | — | I34-b `recovery` green(T26) → C100-10 |
| D05 | `app/manage_execution.py` | `defers_ordinary_reduction` | ADAPT | `campaign::manage` | P1보다 낮은 감축을 캠페인 레인으로 이양 → 캠페인 1개·결정 묶음 1개(레인 이원화 없음) | — | C70-01 green → C100-10 |
| D06 | `app/manage_execution.py` | `InvalidationDecisivenessConfig` | RETIRE-RESEARCH | — | 종가 이탈이 0.25·0.5 ATR을 넘어야 무효(S1 chop 게이트) → 무효화 = 구조선 + ε(MGMT-05)·앵커 BEYOND #1+#2(R9→R5), ATR 결정성 밴드 없음 | — | C100-10 |
| D07 | `app/manage_execution.py` | `ManageExecutionReport` | DEMOTE-TO-EVIDENCE | `runtime::projection` | 틱 카운트 → readmodel 지표 | — | C100-10 |
| D08 | `app/manage_execution.py` | `DepthSource` `VenueBracketSource` `FlowReadsSource` `ManageLeaseStore` `SnapshotSource` `AddAdmissionPort` `CampaignAllocationPort` | ADAPT | `runtime` 커널 입력(ARCH §3-3) · `campaign::approval` `allocate` | 주입 포트(Protocol, 타입 주석 전용 = 비도달) → Tape 입력·step 순서, lease → 단일 writer 커널, ADD 공동 배분 포트 → allocate(CAPACITY_RANKED_OUT) | — | C60-07·C80-07 green → C100-10 |
| D09 | `entry/invalidation.py` | `closed_boundary_invalidation_evaluator` `closed_boundary_invalidation_held` | ADAPT | `campaign::thesis_health`(R6·R9→R5) · `map::lsm` | 무효 판정 TF = 트리거 TF → 시나리오 TF(D-14, T31). held(직전 봉도 경계 너머 = 2연속 종가) → 앵커 RISK(R9) 뒤 BEYOND #2 = 짝 발화(R5), 복귀 기준 = 경계 안 → 구역 mid(BREAK_FAIL) | — | C70-03 green(T31·T32) → C100-10 |
| D10 | `entry/invalidation.py` | `closed_boundary_invalidation_decisive` | RETIRE-RESEARCH | — | ATR 결정성 밴드 → 폐기(D06과 같은 이유) | — | C100-10 |
| D11 | `entry/invalidation.py` | `InvalidationEvaluatorRegistry` `ClosedBarTerminalEvaluator` `ClosedBarValidation` | ADAPT | `scenario::trigger` · `scenario::recipe` | 무기별 문자열 키 무효 평가자·사후 fold → 레시피 TOML 사건 문법(PB-CORE)의 pre-trigger 무효, 컴파일 시 fail-closed | — | C50-06·C50-08 green → C100-10 |
| D12 | `entry/invalidation.py` | `closed_bar_grid_floor` | PORT-SEMANTICS | `data::bars` | UTC 봉 격자, W1 = 월요일 00:00 UTC 앵커 → 봉 SSOT의 같은 경계 | — | C20-10 green → C100-10 |
| D13 | `entry/lifecycle.py` | `reduce_leg` `LegRuntime` `EntryEvent` `EntryEventType` `LegState` | PORT-SEMANTICS | `scenario::book`(단계·consume_key) · `shadow::fills`(EXEC-04) | event_id 멱등(중복 = no-op, revision 검사보다 먼저, T06) · revision +1 · 시각 역행 거부 · 종결 뒤 재무장 금지(T18) · 종결 뒤 늦은 체결 = 보호 대사(T20). v3는 사전 트리거 상태와 주문 상태를 두 reducer로 나눈다 | `leg_lifecycle` | C50-06·C80-02 green ∧ golden PASS(C50-09) → C100-10 |
| D14 | `entry/lifecycle.py` | `can_publish_setup_terminal` | PORT-SEMANTICS | `scenario::book` | watch 레인이 무효·만료를 게시할 수 있는 상태 집합 → 카드 INVALIDATED·EXPIRED revision의 단일 writer(scenario reducer) | `leg_lifecycle` | C50-06 green ∧ golden PASS(C50-09) → C100-10 |
| D15 | `entry/premise.py` | `build_premise_set` `birth_premise_digest` `semantic_revision_of` `trigger_premise_digest` `birth_breach` `trigger_breach` | ADAPT | `campaign::promotion` · `scenario::book` revision | 탄생·트리거 전제 digest를 실행 직전 재검사 → 카드 pin{map_revision, recipe versions, config_hash} ≠ current = 미체결 단계 취소, 보유 캠페인은 원 규칙 보존 + 재평가(T07) | — | C70-06 green(T07) → C100-10 |
| D16 | `entry/premise.py` | `persistent_premise_digest` `conditions_premise_digest` `gating_overlay_values` `persistent_breach` `observable_conditions` | RETIRE-RESEARCH | — | 레짐(ADX·Hurst) 오버레이 전제 → 정렬 태그·추세 5상태(STATE-01~04)가 대체 | — | C100-10 |
| D17 | `entry/premise.py` | `structure_breach` `CANCELLING_STRUCTURE_CODES` | ADAPT | `scenario::book` 단계 재검사 | 살아 있는 구조가 진입 좌표를 반증(U3e) → 단계마다 실제 지정가로 여지 게이트·p* 재실행, 실패 = SKIPPED(T67) | — | C50-07 green(T67) → C100-10 |
| D18 | `entry/premise.py` | `premise_refusal` `premise_refusal_within` `is_premise_refusal` `unwrap_reason` `REASON_WRAPPERS` `AXIS_BIRTH` `AXIS_CLOCK` `AXIS_PERSISTENT` `AXIS_STRUCTURE` `AXIS_TRIGGER` | ADAPT | `campaign::approval` DenialReason | 문자열 prefix·래퍼 거절 사유 → 닫힌 enum | — | C60-07 green → C100-10 |
| D19 | `execution/protection.py` | `plan_protection` `protection_ack_event` `protection_lost_from_cancellation` `protection_consumed_from_fill` `protection_lost_event` | PORT-SEMANTICS | `shadow::protection` · `campaign::protection_debt` | 누적 체결 > 보호량이면 보호 의무(부분체결 재무장, T21), ack된 stop만 credit, 0체결 취소 = credit 상실, 체결 = credit 소진(같은 트랜잭션) → ProtectionState PROTECTED/PENDING/DEGRADED + R4 | — | C60-07·C80-03 green → C100-10 |
| D20 | `execution/protection.py` | `plan_protection_topology` `protection_child_id` `ProtectionExpectationV1` `PROTECTION_QUANTITY_TOLERANCE` | ADAPT | `shadow::protection` | 잔량을 여러 부모에 결정적 id 순서로 배분, 부족 = fail-closed → 캠페인 1개의 reduce-only 보호 1벌(레이어 합산), 허용오차 1e-9 → 정수 Qty exact | — | C80-03 green → C100-10 |
| D21 | `position/adds.py` | `evaluate_add_situations` `classify_add_situations` | ADAPT | `campaign::pyramid` `pyramid_check` | PYRAMID_PROOF_READY(0.5R proof + 얕은 되돌림 + 재개봉, M3 확인창) → 레벨 사건 2경로(① T ACCEPT 뒤 리테스트 ② PULLBACK_RESUME = 새 HL 확정 뒤 조정 내부 LH를 sTF 종가 돌파). 재개 확인봉 요구(맨 터치 기권, T13)는 승계, R 도달 불타기 = 절제 ④ 비교 arm(D-2), PLANNED_LADDER_READY 폐기(T08) | — | C70-04 green(T12·T13) → C100-10 |
| D22 | `position/adds.py` | `proof_preserving_add_quantity_cap` | ADAPT | `campaign::pyramid` · `campaign::sizing` | 추가 뒤에도 peak R ≥ proof_r가 되게 하는 수량 상한 → 레이어 위험 ≤ 0.5·R_filled·0.5^(n−1) ∧ 캠페인 합산 E_rt 손실 ≤ R0_plan ∧ 손실 중 PYRAMID 0(RISK-00 §4). proof_r 삭제(MGMT-05) | — | C70-04 green(T36) → C100-10 |
| D23 | `position/adds.py` | `pyramid_permission` `family_units_on` `PlannedAddLeg` `PYRAMID_LEG_PREFIX` `SECONDARY_LEG_PREFIX` | ADAPT | `campaign::pyramid` | Turtle 유닛 상한 3·소비 rung id 재발급 금지(T06) → n ≤ 2, 독립 continuation 사건 1회당 1회, 소비 키 | — | C70-04 green → C100-10 |
| D24 | `position/adds.py` | `pyramid_add_band` | ADAPT | `campaign::pyramid`(가격) | M3 스윙 되돌림 밴드 → ① min(best_bid, T.hi + 0.10·A_pin, p*) ② 조정 내부 LH + 0.10·A_pin(상한 +0.15·A_pin, p*), sTF(EXEC-00 §2) | — | C70-04 green → C100-10 |
| D25 | `position/adds.py` | `add_favorability` | RETIRE-RESEARCH | — | 소프트 합성 호의도(−1~+1)가 추가를 가중 → 크기·발화 근거 아님(evidence_score는 EVID-04 전 미사용) | — | C100-10 |
| D26 | `position/adds.py` | `AddConfig` `ADD_CONFIRM_WINDOW_SECONDS_KEY` `PYRAMID_MAX_ADDS_KEY` `PYRAMID_PROOF_R_KEY` `PYRAMID_RETRACE_MAX_R_KEY` `PYRAMID_RETRACE_MIN_R_KEY` `SECONDARY_MAX_ADDS_KEY` `SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY` | DEMOTE-TO-EVIDENCE | `config/v3/ablation/`(절제 ④ 가격추가 arm) | R·M3 기반 추가 다이얼 → PARAM-00 비교 arm 값, 정책 경로 0 | — | C70-10 green → C100-10 |
| D27 | `position/barrier_facts.py` | `classify_profit_barrier_read` `classify_profit_barrier_situation` `BarrierRejectionRead` | ADAPT | `campaign::manage` T 매트릭스 REJECT(HELD) · `map::lsm` | 가장 가까운 MAJOR VPVR 장벽의 wick 관통·종가 복귀 = P3 부분익절 → 관리 목표 T(지도 다음 blocking)의 sTF LEVEL_HELD{REJECT} = TACTICAL resting 선실현 + 러너 규칙 C(D-25). min_favorable_r(R 문턱) 삭제, 패닉 접근 억제 → 접근 성격은 R05 전 기록만 | — | C70-02 green(T17) → C100-10 |
| D28 | `position/barrier_facts.py` | `pyramid_structure_reads` `PyramidStructureReads` | ADAPT | `campaign::pyramid` 적격 | 장벽까지 ATR 여지 → 새 T 기준 net_room_r ≥ room_min_r(D-24) | — | C70-04 green → C100-10 |
| D29 | `position/barrier_facts.py` | `ProfitBarrierConfig` `PROFIT_BARRIER_MIN_FAVORABLE_R_KEY` `PYRAMID_MIN_ROOM_ATR_KEY` | DEMOTE-TO-EVIDENCE | PARAM-00 비교 값 | R·ATR 문턱 → room_min_r 정렬별(0.8/1.0/1.2) | — | C70-10 green → C100-10 |
| D30 | `position/charter.py` | `PositionManagementCharter` `resolve_management_charter` `charter_payload` `serialize_charter` `deserialize_charter` `charter_digest` `validate_charter` `load_charter` `CHARTER_VERSION` `SUPPORTED_CHARTER_VERSIONS` | ADAPT | `campaign` 포지션 pin(ARCH §5-10) · `runtime` fingerprint | 진입 체결 때 1회 계산·동결·digest 결속은 승계. 레거시는 해석 불가·검증 실패 charter를 거부하고 BOOK 문턱으로 강등(경고만) → v3는 pin 불일치 2등급: config만 = 핀 config로 계속, engine·schema·policy = PROTECT_ONLY(증가 0, 더 보수적). 내용(책 상수 × κ·ρ·φ 출생 정규화) → pin{map_revision, recipe versions, config_hash, emergency_px, calibration_artifact_id} + A_pin | — | C70-05·C70-06 green → C100-10 |
| D31 | `position/charter.py` | `effective_proof_r` `effective_giveback_cap_r` `effective_rebound_retrace_min_r` `effective_barrier_bank_min_favorable_r` `effective_add_unit_budget` `effective_min_bars` `signal_window_seconds` `kappa_scale_for` `CharterBook` `AddLadderPlan` `KAPPA_SCALE_SIGNATURE` | RETIRE-RESEARCH | — | R·κ 정규화 문턱(proof·giveback·되돌림·장벽 bank·유닛 예산·BE 유예·신호 창) → 정책 경로의 R 문턱 삭제(MGMT-05 proof_r 삭제, MGMT-04 giveback 규칙 없음), PARAM-00 + ε·A_pin | — | C100-10 |
| D32 | `position/charter.py` | `effective_be_earn_r` | DEMOTE-TO-EVIDENCE | `config/v3/ablation/`(⑦ B) | 1.0R BE 문턱 → 절제 ⑦ arm B 전용, 정책 경로 0(T12) | — | C70-10 green → C100-10 |
| D33 | `position/charter.py` | `MANAGE_TIMEFRAME` | RETIRE-RESEARCH | — | 관리 TF M3 하드코딩 → 관리 TF = 시나리오 TF(D-14, §14-6 ③) | — | C100-10 |
| D34 | `position/classifier.py` | `evaluate_hard_situations` `classify_hard_situations` | ADAPT | `campaign::thesis_health` · `campaign::manage` | 하드 사실 → R: 청산 임박 → R3 MARGIN, kill → R1, 구조 무효 → R6·R5, 보호 부채 → R4, 시나리오 만료 → R8(재고 있음·미TRIGGERED만, 보유 캠페인 만료 청산 없음), TP1 → T 사건, 시간 예산 → R12 HOLD_CHECKPOINT(자동 청산 아님), mark 없음 → MARK_UNAVAILABLE(R10) + R4 | — | C70-01·C70-02 green → C100-10 |
| D35 | `position/conviction.py` | `synthesize_conviction` `thesis_group_weights` `ConvictionGroup` `GroupEvidence` `Conviction` `DEFAULT_GROUP_WEIGHTS` | DEMOTE-TO-EVIDENCE | `runtime::attribution` · R05 보정 입력 | 소프트 확신도 δ가 트레일 폭·부분익절 비율·시간 예산을 조절 → 결정 입력 아님, 기록·보정 특징만 | — | C100-10 |
| D36 | `position/evidence.py` | `build_group_evidence` `ManageEvidenceConfig` `MANAGE_CANDLE_WINDOW_BARS` | DEMOTE-TO-EVIDENCE | `runtime::attribution` · R05 보정 입력 | 4그룹(모멘텀·구조·거래량·파생) 정규화 → 기록 특징 | — | C100-10 |
| D37 | `position/disqualifiers.py` | `evaluate_disqualifier_situations` `classify_disqualifier_situations` `known_disqualifier_labels` `unevaluable_disqualifier_labels` `DisqualifierConfig` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` THESIS_DEGRADE 후보(D-22) | 무기 선언 disqualifier = P1 FULL_EXIT → 증가 취소·HOLD(청산 아님) 후보. `trend_regime_started` = 청산 폐기 → PROMOTE(MGMT-06, T35). HARD_INVALIDATION = 짝 발화·S_close·SCOUT_UNCONFIRMED·체크포인트·KILL_FLATTEN만 | — | C70-02·C70-06 green(T35) → C100-10 |
| D38 | `position/evaluations.py` | `PredicateState` `build_producer_batch` `build_fact_projection_batch` `compose_producer_facts` `PredicateEvaluationV1` `ProducerEvaluationBatchV1` | ADAPT | `campaign::thesis_health` · `domain` 능력 태그 | 3상태 술어(발화·미발화·판정 불가) — 결측을 음성으로 접지 않는다(승계) → 능력 결손 = NOT_READY·why-not | — | C70-01 green → C100-10 |
| D39 | `position/evaluations.py` | `evaluation_input_digest` `replay_payload_json` `replay_payload_value` `ResolverReplayInputsV1` `manage_semantic_code_digest` `manage_semantic_source_identities` | ADAPT | `runtime::chain` · SemanticFingerprint(ARCH §5-6·§5-7) | Python JSON digest·태그 디코드·`position/*.py` glob 소스 digest → 정준 JSON + DecisionHash 체인 + fingerprint(engine·policy versions), 소스 digest → ReleaseBundle(git tree hash) | — | C80-06 green(T38) → C100-10 |
| D40 | `position/flow_facts.py` | `evaluate_flow_factors` `evaluate_adverse_situation` `classify_adverse_situation` `validate_flow_factor_evaluations` `bar_flow_evidence` `FlowReads` `FlowMetricEvidence` `FactorEvaluationState` `FlowFactorEvaluation` `AdverseFlowConfig` `FLOW_FACTOR_IDS` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` THESIS_DEGRADE(flow·OI·펀딩 약화) | ADVERSE_LIQUIDITY_SHIFT = P2 부분청산 → 증가 취소·HOLD(감축 없음). OI·테이커·펀딩 z 산식은 증거 제공자(RF3·RF4 계열) 후보 | — | C70-01 green → C100-10 |
| D41 | `position/flow_facts.py` | `evaluate_reversal_categories` `evaluate_reversal_situation` `classify_reversal_situation` `ReversalCategoryEvaluation` `ReversalConfig` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` | REVERSAL_EVIDENCE(이질 3범주 합류) = P2 EXIT_ONLY → 청산 권한 없음. 반전 처리 = 상위 TF 반대 구조 CONFIRMED(R7 래치, D-38) 또는 짝 발화(R5)만 | — | C70-02 green(T133) → C100-10 |
| D42 | `position/intent.py` | `build_tighten_directive` `TightenDirective` `REASON_ACCEPTED` `REASON_STALE_VERSION` `REASON_NO_IMPROVEMENT` | PORT-SEMANTICS | `campaign::ratchet` | 모든 stop 후보가 version CAS 한 깔때기를 통과(stale = 거부, 비개선 = no-op), 첫 설치도 버전 검사, 손실 측 검사 → S_close·E_rt 필드별 version + CAS(MGMT-05) | `stop_no_retreat` | C70-03 green ∧ golden PASS(C70-09) → C100-10 |
| D43 | `position/intent.py` | `build_rearm_directive` `build_protect_or_exit_directive` `RearmDirective` `REASON_NO_IMPROVEMENT_REARM_PROCEEDED` `REASON_NO_STOP_SOURCE` | PORT-SEMANTICS | `campaign::manage` R4 · `shadow::protection` | 보호 부채 재무장은 개선 불요(같은 stop 재무장), 후퇴만 차단, stop 원천 없음 = 청산 → R4: 5분 미만 재무장·증가 0, 5분 이상 reduce-only EXIT(EMERGENCY_FAIL), 원천 없음 = 즉시 EXIT | `stop_no_retreat` | C60-07·C70-01 green → C100-10 |
| D44 | `position/intent.py` | `build_flatten_directive` `FlattenDirective` `build_reduce_directive` `ReduceDirective` `BracketSupersede` `SupersedeScope` `DirectiveOutcome` `DUST_RESIDUAL_FRACTION` | ADAPT | `campaign::manage` DecisionBundle · `shadow` | 감축 지시 + 보호 bracket supersede(잔량 재무장), 먼지 잔량 = 전량 → EXIT 내부 순서 = 증가 취소 → reduce-only 청산 → 보호 재무장(EXEC-00 §3, T99), 먼지 = stepSize·MIN_NOTIONAL 미달 레그 폐기(RISK-00) | — | C70-01·C80-02 green → C100-10 |
| D45 | `position/intent.py` | `build_cancel_resting_directive` `CancelRestingDirective` | ADAPT | `campaign::manage`(R5·R6·R9 증가 취소 선행) | 논지 무효 때 계획 rung 영구 은퇴(leg CAS INVALIDATED) → 미체결 BUILD·PYRAMID 취소가 EXIT보다 먼저(T32·T99) | — | C70-03·C70-06 green(T32·T99) → C100-10 |
| D46 | `position/intent.py` | `ManageIntent` `build_add_intent` `canonical_add_intent_payload` `manage_intent_payload_digest` | ADAPT | `domain` CapitalRequest · `campaign::approval` intent_hash | 수량·레버리지 없는 ADD 의도 + 정준 payload digest(06 재검증) → PYRAMID CapitalRequest{campaign_id, layer_id, intent_hash, expiry}, 승인 비공개 생성자 | — | C60-07 green → C100-10 |
| D47 | `position/journal.py` | `ManageDecisionRecord` `DecisionContextSnapshotV1` `DecisionFactSnapshot` `GroupEvidenceSnapshot` `build_decision_record` `build_decision_context_snapshot` `serialize_decision_record` `deserialize_decision_record` `serialize_decision_context` `deserialize_decision_context` `decision_record_digest` `decision_context_digest` `decision_context_semantic_digest` | ADAPT | `domain` DurableTransition(ManageIntent) · `store` 원장 · `runtime::attribution` | append-only 결정 귀속 레코드(결정 시점 값만, 재계산 0, available_at 제외 digest) → 원장 전이 + DecisionHash 체인. PIT·append-only 불변식 승계 | — | C80-05·C80-06 green → C100-10 |
| D48 | `position/journal.py` | `legacy_inclusive_record_digest` | RETIRE-RESEARCH | — | Slice-10 구 digest(available_at 포함) → 봉인 원장 판독 전용 | — | I20-e(C20-13) COLD 이관 → C100-10 |
| D49 | `position/kill_counterfactual.py` | `estimate_kill_flatten` `KillFlattenEstimate` `DISPOSITION_FLATTENED` `DISPOSITION_OBSERVED` `FILL_MODEL` | DEMOTE-TO-EVIDENCE | `shadow::counterfactual`(C80-04) | kill 청산 반사실(반대 호가 walk·지연 λ·taker·깊이 소진 보고) → 결정마다 maker·taker형·무거래 경로 기록(EXEC-00 §3) | — | C80-04 green → C100-10 |
| D50 | `position/lifecycle.py` | `LifecycleState` `classify_lifecycle` `classify_lifecycle_transition` `LifecycleTransition` `illegal_prior_reason` `*CONST` | ADAPT | `campaign` 캠페인 수명(MGMT-01) | 7상태 → PLANNED/WORKING/OPEN/REDUCING/CLOSED/INVALIDATED + 빌드 단계 별도 필드. R 기반 상태(PROOF·TREND_ALIVE·EXHAUSTION) 폐기, UNKNOWN_RECONCILE → R0 RECONCILE, EXIT_PENDING → REDUCING. 결정적·멱등·불법 전이 거부 승계 | — | C70-01 green → C100-10 |
| D51 | `position/lifecycle.py` | `LifecyclePendingFacts` | PORT-SEMANTICS | `runtime::recovery` | 재기동이 복원할 durable 과정 사실(진행 중 청산·체결 유예) → 체크포인트 + 이후 전이 apply(ARCH §6-4) | — | I34-b `recovery` green → C100-10 |
| D52 | `position/lifecycle.py` | `propose_campaign_actions` | ADAPT | `campaign::manage` → `ScenarioChangeRequest` | 캠페인·결정 revision 제안(순수, 승인·취소 확인 아님) → campaign은 revision을 쓰지 않고 요청만(ARCH §1-1), scenario reducer가 단일 writer | — | C70-06 green → C100-10 |
| D53 | `position/llm.py` | `clamp_management_proposal` `LLMManagementProposal` `ClampedManagementProposal` `LLMClampReplayV1` `ProposalSource` | RETIRE-RESEARCH | — | 참조 0(라이브 배선 0, T25 PARTIAL). v3 LLM = TEXT 분류 subprocess만(§19·OPS-02), 관리 제안 경로 없음, LLM 폴백 = R10 증가 차단 | — | C100-10 |
| D54 | `position/models.py` | `DownstreamRoute` `ACTION_ROUTE` | PORT-SEMANTICS | `campaign`(증가 = approval → shadow, 감소 = campaign → shadow) | 위험 증가는 새 승인 필수, 위험 감소는 kill에 막히지 않음 → AGENTS §4 v3 흐름 그대로 | — | C60-07·C70-01 green → C100-10 |
| D55 | `position/models.py` | `ManageAction` `Situation` `SituationFact` `Priority` `ACTION_RISK_ORDER` `ManageDecision` `ProposedGeometry` `proposed_geometry_digest` `MANAGE_POLICY_VERSION` | ADAPT | `domain` ManageIntent·DecisionBundle(action = MGMT-01, ExitReason = MGMT-06) | 상황 27종 × P0~P5 격자·틱당 결정 1개 → R0~R19 first-match + 우선순위 문자열 1개, 호환 묶음 3종, 정책 버전 → campaign_policy_version(fingerprint) | — | C70-01 green → C100-10 |
| D56 | `position/models.py` | `ManageMode` | RETIRE-RESEARCH | — | LATTICE/PLAYBOOK_ONLY 채점 모드(라이브 = LATTICE 고정) → 절제 arm = config 변형(C70-10), 모드 분기 0 | — | C100-10 |
| D57 | `position/models.py` | `TradeCampaignParent` `TradeCampaignView` `TradeCampaignState` `CampaignActionPlan` `CampaignAddOriginRef` `campaign_rebalance_bracket_digest` | ADAPT | `campaign` Campaign·Layer · `campaign::accounting` | 물리 부모 여러 개·취소 대기 잔량 → 캠페인 1개 + 레이어 원장(entry_card_pin·R0_plan·R_filled), 제안 ≠ 승인 승계 | — | C70-07·C70-08 green → C100-10 |
| D58 | `position/outlook.py` | `compose_position_outlook` `PositionOutlook` `OUTLOOK_AXIS_WEIGHTS` | RETIRE-RESEARCH | — | 서사 적합도가 P2/P3 대안·부분익절 비율·P5 호의도를 조절(S10) → 결정 입력 아님 | — | C100-10 |
| D59 | `position/payoff.py` | `runner_trail_stop` `runner_trail_stop_outcome` | ADAPT | `campaign::ratchet` S_close | 앵커 = M3 확정 스윙(k=2) ∨ H1+ HVN 중 타이트 + ATR 버퍼 × 확신도 × 러너 slack → 새 k_trail(2) 확정 sTF 스윙 − ε(`max(S, 저점 − ε)`), R·확신도·slack 없음(MGMT-05) | — | C70-03 green(T31) → C100-10 |
| D60 | `position/payoff.py` | `net_breakeven_price` | ADAPT | `campaign::manage` 규칙 C 문턱 · 절제 ⑦ B | X = E(1+f)/(1−f)(대칭 편도 비용 f = 왕복/2) → 진입 f_m·청산 f_t·slip 분리 일반식, f_m = f_t = f·slip 0에서 같은 값 | `net_breakeven_line` | C70-02 green ∧ golden PASS(C70-09) → C100-10 |
| D61 | `position/payoff.py` | `breakeven_stop` `breakeven_stop_outcome` `stop_at_or_beyond` `MIN_SECONDS_BEFORE_BREAKEVEN_KEY` | DEMOTE-TO-EVIDENCE | `config/v3/ablation/`(⑦ B) | BREAKEVEN_EARNED 뒤 net-BE로 stop 이동 → 정책 경로 0(T12), 절제 arm만. 1e-9 상대 허용 비교 → 정수 Px 비교 | — | C70-10 green → C100-10 |
| D62 | `position/payoff.py` | `noise_floor_distance` `noise_floored_stop` `noise_floored_stop_outcome` | RETIRE-RESEARCH | — | mark 기준 최소 생존 거리(왕복 비용 × 1/0.33 ∨ 0.5 ATR) → 보호선은 구조 사건으로만 오르고 봉 중간 반납 상한 = 0.5·A_pin + slip(MGMT-05) | — | C100-10 |
| D63 | `position/payoff.py` | `scaling_cap_active` `rung_preserving_stop` `rung_preserving_stop_outcome` | RETIRE-RESEARCH | — | 2차 rung 구간 밖에 stop 유지 → 산술 rung 폐기(T08), 미체결 BUILD는 ratchet 전 취소·체결분만 기장(T15) | — | C100-10 |
| D64 | `position/payoff.py` | `tp1_scaleout_fraction` `TP1_SCALEOUT_BASE_KEY` | RETIRE-RESEARCH | — | 정도 가변 부분익절 비율 0.3~0.7 → TACTICAL = 1 − runner_fraction(WITH 0.4·NEUTRAL 0.6·AGAINST 1.0, MGMT-04) | — | C100-10 |
| D65 | `position/payoff.py` | `PayoffConfig` `StopCandidateOutcome` `*CONST` | DEMOTE-TO-EVIDENCE | why-not cause · PARAM-00 비교 값 | stop 후보 기권 사유 코드·트레일 다이얼 → DecisionBundle cause·절제 arm 값 | — | C70-10 green → C100-10 |
| D66 | `position/payoff.py` | `campaign_breakeven_price` | DEMOTE-TO-EVIDENCE | `campaign::accounting` 지표 | 캠페인 누적 현금 기준 손익분기(비도달, stop 미사용) → 회계·surface 지표 | — | C70-08 green → C100-10 |
| D67 | `position/playbook.py` | `overlay_playbook` `is_playbook_decision` `ManagementPlaybook` `PlaybookStep` `PlaybookAction` `PlaybookDecision` `*CONST` | RETIRE-RESEARCH | — | **라이브 미주입**(위 도달성 주석). R 좌표 선언 스텝(부분청산·stop 이동)은 MGMT-02("+0.5R은 새 정보가 아니다")와 충돌, 레시피는 공통정책을 조이기만(PB-CORE) | — | C100-10 |
| D68 | `position/ports.py` | `PositionSnapshot` `ManageFrame` `MARK_BASES` | ADAPT | `domain` CampaignView·ProtectionState · 커널 step 입력 | 틱당 불변 관리 프레임 → step 입력(Mark·Bar·AuthorityChanged) + ProtectionState, MARK_BASES → mark_source{MARK_WS, MARK_SAMPLED, MARK_OFFICIAL, LAST_1M}(EXEC-00 §5) | — | C70-01·C80-03 green → C100-10 |
| D69 | `position/priority.py` | `resolve_manage_action` `situation_priority` | ADAPT | `campaign::manage` `manage_decide` | P0 안전 > P1 하드 무효 > P2 강제 감축 > P3 이익 보호 > P4 HOLD > P5 추가 격자 → R0~R19 first-match(마지막 행 HOLD). "무효화가 부분익절보다 우선"·"TP1 = HOLD"(T17) 승계 | — | C70-01·C70-02 green(T17) → C100-10 |
| D70 | `position/priority.py` | `is_exit_substitute_tighten` `is_manual_only_suppressed` `suppress_manual_only_decision` | RETIRE-RESEARCH | — | 청산 대용 tighten 판별·PLAYBOOK_ONLY 억제 → 청산은 청산, 모드 없음 | — | C100-10 |
| D71 | `position/secondary.py` | `classify_secondary_relation` `SecondaryRelation` `FreshScenarioRead` | ADAPT | `scenario::arbitrate` `arbitrate_symbol`(CampaignView 입력) | SAME·OPPOSITE·CORRELATED 분류 → 열린 캠페인 + 반대 카드 = DENY `OPPOSITE_CAMPAIGN_OPEN`(T70), 같은 level·같은 방향 = 증거 흡수 R 0(T72), 다른 level·같은 방향 = 별도 캠페인 | — | C50-04 green(T70·T72) → C100-10 |
| D72 | `position/secondary.py` | `secondary_permission` `secondary_add_band` `secondary_chase_beyond_band` `secondary_units_on` `secondary_add_cap_reached` `secondary_rung_id` `elect_secondary_read` `secondary_support_fact` `evaluate_secondary_situations` `classify_secondary_situations` | RETIRE-RESEARCH | — | 같은 방향 새 시나리오 = 열린 포지션에 SECONDARY ADD(포지션당 3유닛·추격 밴드) → 열린 캠페인의 같은 방향 증액은 PYRAMID ①②뿐 | — | C100-10 |
| D73 | `position/service.py` | `run_manage_tick` `ManageTickPlan` `ManageJournalEntry` `_cap_partial_directive_to_runner_floor` | ADAPT | `campaign::manage` `manage_decide` · step ⑨ | 순수 1틱 조립(하드 → 생애 → 격자 → 지시)·모든 결과 저널·durable 러너 바닥 → first-match 묶음 1개 + why-not, 러너 = runner_fraction × 현재 재고(정렬별, T17). "침묵 no-op 금지" 승계 | — | C70-01·C70-02 green(T17) → C100-10 |
| D74 | `position/service.py` | `more_protective_stop` | PORT-SEMANTICS | `campaign::ratchet` | 방향별 max/min, 단독 비None 선택 | `stop_no_retreat` | C70-03 green ∧ golden PASS(C70-09) → C100-10 |
| D75 | `position/service.py` | `ManageHoldContext` | RETIRE-RESEARCH | — | 지수·뉴스·거시 문맥으로 홀드 연장 → 거시는 이벤트 창 R10(증가 0)만(D-30) | — | C100-10 |
| D76 | `position/service.py` | `add_lane_deferred_reason` `no_stop_candidate_reason` `_tighten_invades_add_band` `*CONST` | ADAPT | `campaign` why-not cause(닫힌 enum) | 문자열 사유 코드 → DecisionBundle cause·DenialReason 닫힌 집합. tighten이 추가 밴드를 침범하면 ADD 억제(T15) → 미체결 BUILD 선취소·체결분만 기장 | — | C70-04 green(T15) → C100-10 |
| D77 | `position/signal_exit.py` | `evaluate_signal_exit` `classify_signal_exit` `signal_exit_fraction` `ratchet_base_quantity` `hold_full_health_for` `style_gamma` `SignalExitConfig` `*CONST` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` THESIS_DEGRADE 후보(D-22) | SIGNAL_DECAY = 건강도 비례 무상태 감축 → 감축·청산 권한 없음(HOLD·ADD_BLOCK), 곡선은 연구 특징 | — | C70-01 green → C100-10 |
| D78 | `position/signal_health.py` | `signal_health` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` 증거 | ThesisKind별 신호 건강도 → THESIS_DEGRADE 증거 후보 | — | C100-10 |
| D79 | `position/signal_flow.py` | `signal_arrivals` `flow_excess` `SignalArrival` `SignalFlowCensus` `SignalFlowExcess` `cluster_map_degenerate` `SIGNAL_BASELINE_WINDOW_HOURS_KEY` | DEMOTE-TO-EVIDENCE | `runtime::projection` 지표 | 포지션별 신호 도착 census·초과 판정(S7/S8) → 관측 지표, 결정 권한 0 | — | C100-10 |
| D80 | `position/soft_facts.py` | `evaluate_soft_situations` `classify_soft_situations` `SoftFactConfig` `BREAKEVEN_EARNED_R_KEY` | DEMOTE-TO-EVIDENCE | `campaign::thesis_health` · 절제 ⑦ B | BREAKEVEN_EARNED(1.0R) → ⑦ B arm, EXHAUSTION_GIVEBACK → 폐기(고정 R giveback 없음), TREND_ALIVE → CONTINUATION_PROOF는 구조 사건만, HEALTHY_PULLBACK → R19 HOLD, REGIME_TRANSITION → R7·PROMOTE는 지도 사건만, MACRO_FAVORABLE_HOLD → 폐기 | — | C70-10 green → C100-10 |
| D81 | `position/stops.py` | `enforce_no_retreat` `apply_stop_update` `StopUpdateOutcome` | PORT-SEMANTICS | `campaign::ratchet` · `shadow::protection` | float → 정수 Px 비교, stop 1개 → 2선(S_close·E_rt) 각각 version + CAS, 비정상 가격은 버전 비교 전에 거부 | `stop_no_retreat` | C70-03 green ∧ golden PASS(C70-09) → C100-10 |
| D82 | `position/zone_facts.py` | `evaluate_judgment_zone_situations` `classify_judgment_zone_situations` | ADAPT | `map::lsm` LEVEL_APPROACH · `campaign::manage` T 매트릭스 | 목표 구역 도달·무효 구역 접근 = P4 HOLD 관측 → T APPROACH(TACTICAL resting)·T1_NEAR_REJECT(CLV ≤ 0.3), 무효 접근 = 앵커 RISK(R9) | — | C70-02 green → C100-10 |
| D83 | `risk/management.py` | `evaluate_management_intent` | ADAPT | `campaign::approval` · `campaign::{feasibility, protection_debt, sizing}` | 위험 증가 거절 축 보존(보호 부채·kill·미확인 주문·무보호·밴드의 stop 관통·stale 버전·소비 leg·심볼·만료·합산 청산 버퍼). 사이징(min-combine·F4 R 순감·heat) → R0_plan·R_filled·레이어 한도·L*(RISK-00), heat 게이트 없음(D-8) | `add_risk_gate` | C60-07·C70-04 green ∧ golden PASS(C60-09·C70-09) → C100-10 |
| D84 | `risk/management.py` | `build_open_position_context` | ADAPT | `domain` CampaignView | durable 스칼라 → 캠페인 요약(리터럴 0 금지 승계) | — | C60-07 green → C100-10 |
| D85 | `setup/geometry_primitives/ladder.py` | `ladder_legs_and_allocation` `add_rung_band` `apply_ladder_economics` `ladder_add_trigger` `ladder_split` `opinion_confidence` `LadderPolicy` `LadderConfig` `*CONST` | RETIRE-RESEARCH | — | 2차 rung = 갭 50% 산술점(보간, T08)·확신도 가변 LEG1/ADD 분할 → BUILD 40/35/25는 실구조 앵커가 있을 때만 | — | C50-03 green(T08) → C100-10 |
| D86 | `setup/geometry_primitives/opinion_anchor.py` | `require_opinion_anchor` `require_micro_anchor` | RETIRE-RESEARCH | — | 무기 opinion이 지목한 앵커 id 정확히 1개 → 카드는 지도 ZoneView에서 생성(D-13) | — | C50-01 green → C100-10 |
| D87 | `setup/geometry_primitives/pattern_retest.py` | `build_pattern_retest_candidate` `build_short_pattern_retest_candidate` | ADAPT | `scenario::recipe`(C1·C2 이식, §15) | 차트 패턴 리테스트 후보 → 넥라인 = 방어 구역, 지속 패턴 = CLOSE_BREAK 보조 형태(레시피 사건 문법) | — | C50-08 green → C100-10 |
| D88 | `setup/geometry_primitives/single_leg.py` | `build_single_leg_candidate` | ADAPT | `scenario::cards` stages | 단일 레그 후보(B·S) → 카드 단계 SCOUT/CONFIRMATION/CONVICTION | — | C50-03 green → C100-10 |
| D89 | `setup/geometry_primitives/structural_stop.py` | `resolve_structural_stop` `apply_structural_stop` `StructuralStopPolicy` `StructuralStopVerdict` `worst_entry_reference` `target_bands` `*CONST` | ADAPT | `scenario::risk_geometry` `emergency_line` | 받침(트리거 TF 피벗 ∨ H1+ 장부) + 버퍼 0.25·바닥 0.5·도달 3.0 ATR(트리거 TF) → E = min(I, TOUCH 뒤 스윕 저점) − max(0.5·A_pin, tick)(§5 E-2, 자 = 시나리오 TF), 불변식 = entry–E 거리 > entry–I 거리 + tick, 최악 진입 기준 → u(P) | — | C50-02·C60-03 green → C100-10 |
| D90 | `setup/geometry_primitives/structural_target.py` | `nearest_target_clearing_cost` `target_clears_cost` `target_reward_fraction` `StructuralTargetPolicy` `DEFAULT_STRUCTURAL_TARGET_POLICY` | ADAPT | `scenario::risk_geometry` `room_gate`·`room_limit_price` | 비용 하한을 넘는 최근접 레벨(TF 무필터) → 목표 = 지도 T1(blocking), 여지 게이트 net_room_r ≥ room_min_r ∧ target ≥ 3·cost, p* 정확 선형식(T40·T98) | — | C50-02·C60-04 green → C100-10 |
| D91 | `setup/geometry_primitives/structural_target.py` | `add_rung_reward_fraction` | RETIRE-RESEARCH | — | 사다리 rung 가격 개선 비율 → rung 폐기 | — | C100-10 |
| D92 | `storage/kill.py` | `trip_manual` `clear_manual` `MANUAL_KILL_REASON_PREFIX` `MANUAL_ENTRIES_KILL_REASON_PREFIX` `OperatorInboxWriteError` | PORT-SEMANTICS | `runtime::control`(operator_command inbox → AuthorityState, epoch 단일 writer) | manual: = KILL_FLATTEN, manual_entries: = KILL_ENTRIES(청산 0), 해제 = KILL_CLEAR(대표님). C10-14: 두 병목이 inbox를 먼저 기록(실패 = exit ≠ 0) | — (mode 기반, python/tests/test_operator_inbox_single_writer.py) | I34-b `authority_inbox` green(T127·T128) → C100-10 |
| D93 | `storage/kill.py` | `reason_demands_flatten` `snapshot_demands_flatten` `DEFAULT_EXIT_FLATTEN_PREFIXES` `FORBIDDEN_EXIT_KILL_PREFIXES` | PORT-SEMANTICS | `campaign::manage` R1·R10 · `runtime::control` | 사유 prefix 판정(금지 veto 우선, 비활성 래치 청산 0) → mode 판정(KILL_FLATTEN만 청산). /kill 기본 = KILL_FLATTEN(D-28, `storage/kill.py:159`), daily_loss: 청산 축은 v3에 없음 | — (mode 기반) | C70-05 green(T88) → C100-10 |
| D94 | `storage/kill.py` | `KillPolicy` `KillPolicyTuning` `KillProducer` `run_kill_producers` `apply_recovery_kill` `claims_in_window` `ClaimRateCounts` `derive_entry_rate_count` `derive_add_rate_count` `clear_metric_reason` `DEFAULT_EXIT_OBSERVE_PREFIXES` `ENTRY_RATE_KILL_REASON_PREFIX` `ADD_RATE_KILL_REASON_PREFIX` `REDUCER_KILL_REASON_PREFIX` `REDUCER_UNAVAILABLE_REASON` `OPERATOR_CLEARABLE_METRIC_PREFIXES` `DEFAULT_ENTRY_RATE_COUNT` `DEFAULT_ADD_RATE_COUNT` | RETIRE-RESEARCH | — | 지표 kill 축(daily_loss·drawdown·entry_rate·add_rate·recovery·reducer·worker_critical) 자동 트립·해제 → v3 권한 입력 = operator_command 1개(RISK-00 §5), D-8 A군 측정만, 시스템 열화 = R10(DATA_GAP·MARK_UNAVAILABLE·W4)·보호전용 모드(T39) | — | C100-10 |
| D95 | `storage/kill.py` | `AuthorityVersionStore` `AuthorityVersionSnapshot` `KillFacts` `AuthorityStoreUnavailable` | ADAPT | `runtime::control` AuthorityState · `shadow::effect_gate` | SQLite 단일 행·축 2개(manual·metric) → AuthorityState{kill_epoch, mode, reason, tripped_at, available_at} + 원장 AuthorityChanged. epoch 증가 = 기존 승인 무효(T44), 판독 불가 = KILL_ENTRIES{inbox_unreadable}(T128), genesis = KILL_ENTRIES(T127) | — | C60-07·I34-b `authority_inbox` green → C100-10 |
| D96 | `structure/swing.py` | `build_swing_levels` `SwingTouch` `SwingLevelFacts` | PORT-SEMANTICS | `map::producers`(pivots·cluster, OBS-03) | 확정 스윙 피벗 클러스터(확인봉 뒤 공개, T02) → e8·PIT available_at. 관리용 k_trail(2) sTF 스윙도 같은 확인 규칙 | I23 지도 parity(C30-05, 이 목록 밖) | C30-05 mismatch 0 → C100-10 |
| D97 | `app/boot.py` | `AppBoot` `AppBoot.reconcile` | PORT-SEMANTICS | `runtime::recovery` | 정합(UNKNOWN 주문·보호 부채·상태 parity) 전 신규 0, 미정합 = 보호전용 시작, 부팅이 durable kill을 풀지 않음(첫 부팅 초기화만) → cold boot = 체크포인트 + apply → 대사 → 정합 전 신규 0, genesis = KILL_ENTRIES | — | I34-b `recovery` green(T26) → C100-10 |
| D98 | `storage/effect_store.py` | `SqliteEffectStore.claim` `SqliteEffectStore.prepare` | PORT-SEMANTICS | `shadow::effect_gate` · `store` 원장 writer | 승인 1회 소비(fencing token·kill epoch 대조, T19) → effect_gate(kill_epoch 대조, 위험 축소·보호 면제) + 단일 writer(BEGIN EXCLUSIVE) | — | C80-02·C80-05 green(T19) → C100-10 |
| D99 | `execution/lifecycle.py` | `apply_execution_event` `apply_protection_event` `ExecutionStatus` | PORT-SEMANTICS | `shadow::fills` · `shadow::protection` | 단조 상태 reducer: 취소 뒤 늦은 체결 채택·상태 후퇴 거부(T20), 부분체결 보호 재무장(T21) → EXEC-04 상태기계 | — | C80-02 green(T20·T21) → C100-10 |
| D100 | `storage/trade_campaign_ledger.py` | `CampaignManagementJournal` | ADAPT | `campaign::accounting` · `store` 원장 | 효과 트랜잭션 안 캠페인 관계 기장 → Money e16 회계 항등식(C70-08), partial을 독립 승리로 쪼개지 않음(ACCOUNT-01) | — | C70-07·C70-08 green → C100-10 |
| D101 | `risk/liquidation.py` | `projected_liquidation_price` | PORT-SEMANTICS | `campaign::feasibility` `liq_feasible` | 격리 청산가(유지증거금 정액 생략) = mmr_cum 0 단일 티어의 v3 식 | `isolated_liquidation_price` | C60-05 green ∧ golden PASS(C60-09) → C100-10 |
| D102 | `risk/liquidation.py` | `isolated_stop_leverage_cap` | ADAPT | `campaign::feasibility` `leverage_rule` | 최고 레버리지 탐색(stop에서 MM + 명목 비율 버퍼) → L* = min(10, 청산가가 E_rt 바깥에 남는 최고값), buffer = stress_slip + 0.5·A_s(가격 거리), L* < 1 = DENY | — | C60-05 green(T84·T131) → C100-10 |
| D103 | `risk/models.py` | `VenueBracket.quantize_quantity` `VenueBracket.meets_venue_minimums` | PORT-SEMANTICS | `domain` InstrumentSpec · crypto-py `quantize_from_f64_snap` | floor(q/step), step의 1e-9 이내 부족만 보정, 올림 금지, 미달 = 0, 최소 수량·명목 필터 → 커널 정수 경로는 snap 없는 floor_qty(ARCH §5-2) | `venue_qty_filter` | C60-03 green ∧ golden PASS(C60-09) → C100-10 |

**필수 점검 → 처분 행**

| 필수 점검(plan I30-a) | 처분 행 | 요지 |
|---|---|---|
| no-retreat + position revision/CAS | D42·D74·D81 | PORT, golden `stop_no_retreat` |
| proof-preserving add 수량 상한 | D22 | ADAPT → RISK-00 §4 레이어·캠페인 식, proof_r 삭제 |
| add 합산 청산/feasibility | D83·D101·D102 | 합산 청산 버퍼 거절 = golden `add_risk_gate`, 청산가 = golden `isolated_liquidation_price`, L* = ADAPT |
| protection debt | D19·D43·D83 | 증가 거절·재무장 의미 PORT, R4 5분 규칙 |
| partial/runner | D44·D64·D73·D77 | 러너 바닥 → runner_fraction × 재고, 정도 가변 비율 폐기, SIGNAL_DECAY 감축 강등 |
| profit barrier rejection | D27·D28 | T REJECT(HELD) + 규칙 C |
| structural/thesis invalidation | D09·D10·D34·D37·D41 | 청산 = sTF·ε·짝 발화만, 나머지는 THESIS_DEGRADE |
| secondary same-direction add | D71·D72 | 흡수(R 0)·별도 캠페인, 열린 캠페인 증액은 PYRAMID만 |
| charter/policy pin | D30·D31·D55·D67 | 출생 동결·digest 결속 승계, 무효 charter의 BOOK 강등 → PROTECT_ONLY로 강화, R 정규화·playbook 폐기 |
| boot reconcile fail-closed | D04·D51·D97 | PORT → `runtime::recovery` |
| exactly-once/accounting/recovery | D13·D98·D99·D100 | PORT/ADAPT, golden `leg_lifecycle` |
| kill.py flatten 정책·manage kill-exit | D01·D02·D92~D95 | manual 축 PORT(mode 판정), 지표 축 RETIRE |

**T 반례별 legacy source** (`NEW` = v3 행동에 레거시 원천 없음 또는 레거시가 반대)

| T | legacy source | 판정 | 근거 |
|---|---|---|---|
| T12 | NEW — 레거시는 반대: `position/soft_facts.py::evaluate_soft_situations`(BREAKEVEN_EARNED 1.0R) · `position/adds.py::evaluate_add_situations`(PYRAMID_PROOF_READY 0.5R) | 레거시 = 절제 ⑦ B·④ 비교 arm(D61·D26) | MGMT-03·05, D-2 · `tests/auto_trade/position/test_adds.py::test_pyramid_fires_on_continuation_break_without_a_pullback` |
| T13 | `position/adds.py::evaluate_add_situations`(재개 확인봉 없으면 기권) · `position/stops.py::enforce_no_retreat` | ADAPT(D21) · PORT(D81) | `tests/auto_trade/position/test_adds.py::test_ladder_abstains_on_bare_touch_without_resume_bar` |
| T15 | `position/service.py::_tighten_invades_add_band` · `execution/protection.py::plan_protection`(체결분만 보호) | ADAPT(D76) · PORT(D19) | `tests/auto_trade/position/test_rung_preserving_stop.py::test_a_long_tighten_is_capped_at_the_invalidation` |
| T17 | `position/priority.py::resolve_manage_action`(TP1 = P4 HOLD) · `position/service.py::_cap_partial_directive_to_runner_floor` | ADAPT(D69·D73) | `tests/auto_trade/position/test_classifier.py::test_end_to_end_lone_tp1_yields_hold` |
| T21 | `risk/management.py::evaluate_management_intent`(protection_debt 거절) · `execution/protection.py::plan_protection` · `position/intent.py::build_rearm_directive` | ADAPT(D83, golden `add_risk_gate`) · PORT(D19·D43) | `tests/auto_trade/risk/test_management_intent.py::test_protection_debt_blocks_add` · `tests/auto_trade/execution/test_protection.py::test_partial_fill_rearms_protection` |
| T31 | NEW — 레거시는 반대: `entry/invalidation.py::closed_boundary_invalidation_evaluator`(트리거 TF 종가 무효) | ADAPT(D09, TF = sTF) | MGMT-02, D-14 |
| T32 | NEW(부분 원천) — `entry/invalidation.py::closed_boundary_invalidation_held`(2연속 종가) · `position/intent.py::build_cancel_resting_directive`(증가 취소 선행) | ADAPT(D09·D45) | MGMT-01 R5·R9 |
| T35 | NEW — 레거시는 반대: `position/disqualifiers.py::evaluate_disqualifier_situations`(`trend_regime_started` = 청산) | DEMOTE(D37) | MGMT-06 PROMOTE |
| T36 | NEW(부분 원천) — `risk/management.py::evaluate_management_intent`(합산 청산 버퍼·기존 레그 R 순감) · `position/adds.py::proof_preserving_add_quantity_cap` | ADAPT(D83·D22) | RISK-00 §4 |

**C30-11 소비 ID별 golden 목록**(동결 = `tests/v3/golden/primitive/golden_list.json`, 한 줄 = ARCH §7-2 golden.v1, 비교 방식 `exact`·`e8_round`·`reject`·`deny_superset`·`control`은 목록 파일에 정의)

| 소비 ID | golden primitive(행 수) | 대조 check |
|---|---|---|
| I27 | `leg_lifecycle`(24) | C50-06 · C50-09 |
| I29 | `isolated_liquidation_price`(18) · `venue_qty_filter`(24) · `add_risk_gate`(17) | C60-03 · C60-05 · C60-07 · C60-09 |
| I30 | `stop_no_retreat`(30) · `net_breakeven_line`(13) · `add_risk_gate`(17) | C70-02 · C70-03 · C70-04 · C70-09 · C70-10 |

- 사례 입력은 `crypto_etl export-fixture`(§7-2 ①)가 아직 없어 각 생성 스크립트 안의 대표·경계 사례로 고정했다. 생성기는 불러온 `auto_trade` 원천 파일 전부가 `legacy_git_sha`와 같은지 `git diff`로 대조한 뒤에만 쓴다.
- kill flatten(D01·D92·D93)은 v3 판단 입력이 사유 문자열이 아니라 mode라서 golden을 두지 않았다. 지도 스윙(D96)은 I23 지도 parity가 소유한다.
- **미확인**: 정적 도달성은 문자열 키 dispatch(`getattr`·레지스트리 문자열)와 config로 꺼진 경로를 구분하지 못한다 — 라이브 미주입은 `playbook`만 조립 코드로 확인했고 나머지 396개는 "참조 경로 있음"까지다. 비공개(`_`) 함수는 필수 점검에 걸린 것만 행에 올렸다.

## §15. 무기 19 처분과 코드 경로 (v3 · D-19)

> 처분 = v3 §5 카드·레시피 계약 + 코드 실측(`docs/research/2026-09-23-scenario-first-v3/03_legacy_code_map.md`). 상태 = `manifest.py` `state=` 실측(ACTIVE 8 · PASSIVE_OBSERVE 11). **이 표는 현행 봇 로스터를 바꾸지 않는다**(D-3) — 처분은 v3 커널의 레시피 패키지 이식 대상을 정한다. 경로는 `strategies/<family>/<id>/` 아래 `manifest.py`·`blueprint.py`·`detectors.py`, 테스트는 `tests/auto_trade/strategies/`.

| 무기 | 폴더 | 상태 | style·TF | 도면(location/thesis/runner/2차) | 트리거 → 무효화 | 새 귀속 | 처분 | 근거·조건 |
|---|---|---|---|---|---|---|---|---|
| A_pullback_swing | trend_resume | ACTIVE `manifest.py:65` | swing M15+H1 → 1h | AT_STRUCTURE/CONT/0.6/BOTH | `touch_anchor`+`close_reclaims_anchor` → `closed_bar_beyond_boundary` | SC-SB · PB01 | **레시피 이식** | 지지 구역 터치 후 sTF 되찾기. 카드 ARMED일 때만 평가. 근거리(M1~M15) 목표 폐기 |
| A5_htf_day_pullback | trend_resume | ACTIVE `:69` | day M15+H1 → 15m | OWN/CONT/0.6/BOTH | `a5_pullback_breakout_limit` → `a5_closed_bar_breaks_pullback_swing` | SC-SB · PB01 | **레시피 이식**(동적 EMA 앵커 = 보조 증거) | 수평 구역 없는 EMA 되돌림은 카드가 없으면 발화 안 함 |
| A6_breakdown_short_swing | trend_resume | ACTIVE `:95` | swing M15+H1+H4 → 15m | OWN/CONT/0.6/BOTH | `a6_*_retest_limit` → `a6_closed_bar_*_stop` | SC-SX · SC-RF · PB01/PB05 | **레시피 이식**(숏 미러) | 방어 HL 붕괴 뒤 리테스트 거부 |
| L3_trendline_bounce_day | trend_resume | PASSIVE `:51` | day M15 | OWN/CONT/0.6/BOTH | `trendline_retest_hold` → `closed_bar_beyond_projected_trendline_buffer` | 연구 | **은퇴·연구** | 빗각은 지도 레벨이 아님(OBS-03). 동적 앵커 추가 가치는 R06 |
| C2_bear_continuation_swing | trend_resume | PASSIVE `:64` | swing M15 → 15m | OWN/CONT/0.6/BOTH | `c2_*_cont_retest` → `closed_15m_*_continuation_boundary` | SC-SX · SC-RB · PB02 | **레시피 이식**(지속 패턴 리테스트) | 플래그·삼각 이탈 = 구역 CLOSE_BREAK의 보조 형태 |
| B_breakout_day | breakout | ACTIVE `:50` | day M15 → 15m | AT_STRUCTURE/MOM/0.5/PYRAMID_ADD | `breakout_retest` · `breakout_acceptance` → `closed_bar_beyond_boundary` | SC-RB · SC-SX · PB02 | **레시피 이식**(핵심) | 두 경로(리테스트/수용) = 같은 1차의 대안. PROVISIONAL 추격 금지 추가 |
| BM2_vol_contraction_scalp | breakout | ACTIVE `:63` | scalp M15+H1 → 15m | OWN/MOM/0.5/NONE | `bm2_squeeze_breakout_limit` → `bm2_closed_bar_breaks_structural_stop` | SC-RB · SC-SX · PB02 | **레시피 이식**(수축 = 증거) | 스캘핑 출구는 이식하지 않음. 현행 ACTIVE 강등은 OWN-A(별도 승인) |
| BM1_momentum_burst_scalp | breakout | PASSIVE `:57` | scalp M15+H1 | OWN/MOM/0.5/NONE · `location_type=NONE` | `bm1_shallow_impulse_retrace` → `closed_15m_breaks_impulse_origin_…` | 연구 | **은퇴** | 위치 근거 없는 임펄스. 특징만 연구 부품 |
| BM3_day5m_transition_day | breakout | PASSIVE `:59` | day M5+H1 → 5m | OWN/CONT/0.6/NONE | `bm3_supertrend_flip_limit` → `bm3_closed_bar_breaks_supertrend_line` | PB05 보조 | **은퇴(보조 사건만)** | Supertrend flip은 전환 확정이 아님(STATE-02) |
| C1_topping_reversal_swing | breakout | PASSIVE `:66` | swing M15 → 15m | OWN/CONT/0.6/BOTH | `c1_*_neckline_retest` → `closed_15m_*_pattern_boundary` | SC-SX · SC-RB · PB05 | **레시피 이식**(넥라인 = 방어 구역) | thesis 재선언(반전). 관찰 상태 자동 승격 금지 |
| L1_fvg_reclaim_day | failed_auction | ACTIVE `:48` | day M15 → 15m | OWN/CONT/0.6/NONE | `fvg_reclaim_entry_window` → `closed_bar_beyond_fvg_far_edge` | SC-SB · SC-RF · PB03 | **레시피 이식**(경계 되찾기) | FVG = 기하 특징, 미체결 주문 증거 아님. 구역과 결합해야 발화 |
| S_sweep_reversal_swing | failed_auction | ACTIVE `:45` | swing M15(22봉) → 15m | AT_STRUCTURE/MR/0.35/NONE · 보유 ≤ 4h | `liquidity_sweep_reclaim` → `closed_bar_beyond_boundary` | SC-SB · SC-RF · PB03 | **레시피 이식**(핵심) | 스윕→되찾기. 보유 시간 상한은 HOLD_CHECKPOINT(MGMT-07)로 대체 |
| L4_scalp3m_mr_scalp | mean_reversion | PASSIVE `:50` | scalp **M3** | OWN/MR/0.35/NONE · deeper pocket | `scalp3m_closed_rejection_entry` → `closed_3m_breaks_rejection_extreme_…` | 연구 | **은퇴** | 극점 너머 포켓 추가 = §5 금지. 데이터 보존 |
| RF1_band_fade_scalp | mean_reversion | PASSIVE `:67` | scalp M15 | OWN/MR/0.35/NONE | `rf1_band_reentry_limit` → `closed_bar_breaks_band_fade_boundary` | 연구 | **은퇴** | 밴드 회귀 탐지는 PB04 보조 증거 후보(R06) |
| L2_naked_poc_magnet_scalp | mean_reversion | PASSIVE(목표 0.30ATR < 왕복) `:44-46` | scalp H1+M15 | OWN/MR/0.35/NONE | `npoc_reversal_entry_window` → `closed_break_or_poc_pretouch` | 지도 부품 | **은퇴(POC 생산자만 재사용)** | naked POC 좌표는 OBS-03 생산자 4로 남는다 |
| R_gex_reversal_scalp | mean_reversion | PASSIVE(설계 RR≈0.3) `:106-108` | **style=day** M15 | OWN/MR/0.3/NONE | `r_gex_pin_fade_limit` → `r_gex_closed_bar_runs_past_swing_from_pin` | R09 | **은퇴·연구** | 만기·옵션 알파는 자료 계약 뒤 연구군 |
| RF3_crowd_fade_scalp | crowding | ACTIVE `:105` | scalp M15+BAR_FLOW | OWN/MR/0.35/NONE | `rf3_crowd_fade_limit` → `closed_bar_breaks_crowd_fade_boundary` | 증거 제공자(SC-SB·SC-RF) | **증거 강등** | 군중 쏠림 z = 카드 supporting/conflicting 증거. 트리거 권한 0. 2026-09-18 BTC 진입 무기(저항 밑 역추세) — 카드 문법이면 미발화 |
| RF4_funding_fade_scalp | crowding | PASSIVE `:79` | scalp M15+H1 | OWN/MR/0.35/NONE | `rf4_funding_fade_limit` → `closed_bar_breaks_funding_fade_boundary` | 증거 제공자 | **증거 강등** | 펀딩 극단 = 증거. 정산·비용·지평 검증은 R09 |
| RF6_lsr_flat_funding_scalp | crowding | PASSIVE `:70-72` | scalp M15+H1 | OWN/MR/0.35/NONE | `rf6_lsr_fade_limit` → `closed_bar_breaks_lsr_fade_boundary` | 증거 제공자 | **증거 강등** | LSR 극단 = 증거. RF 계열 중복 가설은 하나로 |

집계: **레시피 이식 9**(A·A5·A6·C2·B·BM2·C1·L1·S) · **증거 제공자 3**(RF3·RF4·RF6) · **은퇴/연구 7**(L3·BM1·BM3·L4·RF1·L2·R_gex). 카드별 레시피 = SC-SB 5(A·A5·L1·S·PB04 하단) · SC-RB 3(B·BM2·C2) · SC-SX 4(A6·C1·C2·B 미러) · SC-RF 3(S·L1·PB04 상단). 매핑의 1차 근거 = `thesis_kind`·`family`·트리거/무효화 쌍(§14) + `03_legacy_code_map.md` B표. 현행 ACTIVE 8의 상태 변경(특히 BM2·RF3)은 `PLAN.md` §3 OWN-A로 별도 승인.
## §16. 코드 지도와 데드코드

> **v3 주석(2026-09-23)**: 이 절은 **현행 Python V3(Arm A)**의 코드 지도다. 이관 뒤에도 Arm A가 기준선으로 가동되는 동안 유효하며, v3 커널의 crate 지도는 `ARCHITECTURE.md` §1이 소유한다. 여기의 "정본 절" 표기 중 §5·§6은 v2 절 번호이고 v3에서는 같은 이름의 절(레시피·캠페인 관리)에 대응한다.

> 실측 2026-09-16(research/research-lead + lead 스크립트). 범위 = `00_auto_trade/src/auto_trade/**` **367 파일 / 187,471 줄 전수**, import 엣지 1,941행, 모듈 docstring 575행. "책임" = 모듈 docstring 첫 줄. "importer" = 실제 import 엣지에서 이 모듈을 쓰는 비테스트 패키지(약어: md=market_data · st=structure · sg=strategies · wp=무기 · su=setup · en=entry · rk=risk · ex=execution · po=position · rl=research.learn · rp=research.replay · sto=storage · app). "정본 절" = 이 모듈이 구현하는 §. **상태**: ● 활성 · ○ 재수출/외부 표면(런타임 import 0) · ◐ 테스트·스크립트 전용 · ✕ 참조 0(데드 후보) · ⇢ legacy shim.

### §16-0. 레인별 호출 순서 (app 조립 → 10단)

```
app/__main__.py:42 build_runtime ← app/bootstrap.py (단일 composition root)
  bootstrap.py:42 assemble_weapons ← app/composition.py (무기 fail-closed 등록, 패키지 walk)
  bootstrap.py:65 ScanPipeline ← app/loops/scan_loop.py · :68 RuntimeTicks ← app/ticks.py · :74 AppWorkerGroup ← app/worker_group.py
app/worker_group.py:196 _build_loops → CadencedLoop 13 (+macro 1)
```
| 레인 | tick(`app/ticks.py`) | 호출 순서 (file:line) | 계약 |
|---|---|---|---|
| scan | `scan_tick:593` | `loops/scan_loop.py:1205 run_scan` → `:1681 build_symbol_frame`(`market_data/capture.py:240`, 01) → `:1780 build_level_book`(`structure/book.py`, 02) → `:1826 evaluator.evaluate`(`strategies/evaluator.py`, 03) → `:1865/1877 MaterializationAction`(`setup/materializer.py`, 04) → `:2017 _write_dispositions`(`research/learn/scan_disposition.py`) | 관측→구조→의견→후보 |
| watch | `watch_tick:629` | `:658 snapshot_registry.latest` → `:662 lookahead guard` → `:718 overlay_live_quote`(`market_data/live_frame.py`) → `:1036 run_scenario_watch_tick`(`loops/watch_loop.py:187`) → `:373 watch_leg`(`entry/watcher.py`) → `:478 opportunity_gate.admit`(`app/opportunity_gate.py:294/454`) → `:1076 watch_disposition` | 트리거·무효화 우선순위 |
| entry | `entry_tick:759` (reducer 락 `:760`) | `entry_execution.py:718 run_once` → `:954 _process_intent` → `:1253 _prepare_and_claim` → `entry_service.py:319,345 evaluate_entry_intent`(**`risk/engine.py:79`**, 06) → `entry_service.py:477 effect_store.prepare` → `entry_execution.py:1490 effect_store.claim` → `:706 record_execution`(07) → `:3898 _place_protection` → `:4012 record_protection` | **리스크 증가 05→06→07** |
| manage | `manage_tick:804` (같은 락 `:813`) | `manage_execution.py:1554 run_once` → `:1583 read_open_protective_positions` → `:2198 _manage_position` → `position/service.py run_manage_tick` → `:1869,7623,7678 evaluate_management_intent`(**`risk/management.py:105`**, 06) → `:1526/1542 record_execution(_batch)`(07) → `storage/decision_journal.py` | **08→06→07 (ADD)** · **08→07 (축소·SL 조임)** |
| exit | `exit_tick:772` | `exit_execution.py:271 run_once` → `:315 _close_if_triggered` → `:451 accrue_exact_position_funding` → `execution/shadow.py simulate_aggressive_fill` → `:259 record_execution_batch`(07) → `:405 advance_protective_eval_watermark` | **리스크 감소 08→07** |
| kill | `kill_tick:824` → `:1236 _run_kill_sync` → `storage/kill.py AuthorityVersionStore` | 신규 위험 차단, 탈출 허용 | |
| 기타 | `passive_tape_tick`·`clock_tick`·`calibration_tick`·`exit_review_tick`·`graduation_proof_tick`·`candle_backfill_tick`·`_macro_tick:329` | `worker_group.py:241-315` | 계측·복기·백필 |

**06 게이트 우회 불가**: `risk/engine.py:79 evaluate_entry_intent` 호출자 = `app/entry_service.py:319,345` + `app/opportunity_gate.py:1049`(digest 재현) 뿐 — src 전수 grep. `risk/management.py:105` 호출자 = `app/manage_execution.py:1869,7623,7678` · `app/opportunity_gate.py:808`.

### §16-1. 루트 (3) — 정본 §9·§11
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 7 | Greenfield V3 trading system package | — | — | ○ |
| `_legacy_paths.py` | 74 | 옛 패키지 경로 → 새 경로 별칭(R1) | `alias_package` `alias_children` `alias_module` | 별칭 10 + `app/scan.py` `app/watch.py` | ⇢ (`position/evaluations.py:90-94` 문자열 허용목록이 replay 디코드에 의존 → **삭제 금지**) |
| `execution_costs.py` | 591 | 왕복 집행 비용의 정확식 | `RoundTripCostRates` `PassiveFillStatistics` `entry_leg_cost_quote` | rk·ex·en·su·sto·rl·app | ● |

### §16-2. `market_data/` (49) — 정본 §3 OBS
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 50 | Timestamped market facts and data-health contracts | 재수출 | 0 | ○ |
| `builder.py` | 342 | Deterministic coherent SymbolSnapshot assembly | `build_symbol_snapshot` `coherent_watermark` | md | ● |
| `capture.py` | 667 | Single-symbol SymbolSnapshot assembly — production capture call-site | `build_symbol_frame` `MARK_FIELD` `FUNDING_FIELD` | md·po·app | ● |
| `cascade.py` | 193 | LIQUIDATION_CASCADE judgment | `LiquidationCascadeFact` | md·app | ● |
| `conditions.py` | 931 | Market-condition facts: 2-axis regime + hysteretic overlays | `classify_market_conditions` | md | ● (§4 STATE-02 레짐) |
| `event_window.py` | 549 | EVENT_WINDOW — versioned provenance axis for macro events (P2-O6) | `EventWindowFact` `EventWindowPublisher` | md·rk·app | ● |
| `gamma_fact.py` | 185 | Sign-free options-pin fact | `GammaPinFact` `abstain` | sg·app | ● |
| `health.py` | 195 | Data-health aggregation from field requirements and provenance | `DataHealthState` `FieldRequirement` `describe_data_health` | md·st·su·en·sg·rk·sto·app | ● (OBS-01 usable) |
| `horizons.py` | 373 | TF 시간지평 정책 SSOT — 봉 개수가 아니라 시간 | `bars_in` `required_window_bars` `PIVOT_K` | 전 계층 | ● (OBS-03) |
| `hyperliquid_collector.py` | 178 | Hyperliquid cohort discovery 15-min capture | `HyperliquidCohortCollector` | `scripts/ops/crypto_desk.py:446`·`desk_jobs.py:50` | ◐ 데스크 잡 |
| `indicators.py` | 1155 | Layer-neutral pure indicator math | `wilder_atr` `build_bar_flow_facts` `confirmed_swing_highs/lows` | md·st·su·en·po·sg·app | ● (OBS-04) |
| `kinetics.py` | 687 | 관측 kinetics — level/velocity/acceleration (U4) | `build_kinetics_facts` | md·app | ● |
| `latest_context.py` | 167 | Latest O6 MarketContext holder | `LatestMarketContextHolder` | app | ● |
| `level_regime.py` | 187 | Index LEVEL → regime vs own history | `classify_level_regime` | md | ● |
| `liquidation_estimate.py` | 1614 | Assumption-conditional liquidation ESTIMATE | `LiquidationEstimate` | sto·app | ● (파일 밖 참조 0 심볼 4) |
| `live_frame.py` | 224 | Live decision frame — re-anchored on fresh quote (PIT) | `overlay_live_quote` | app | ● |
| `macro_alignment.py` | 272 | Typed raw US cross-asset frame (N5) | `MacroAlignmentFact` | sg·app | ● |
| `macro_calendar.py` | 601 | US macro event calendar | `EventWindow` `resolve_event_context` | md·rk | ● |
| `macro_collector.py` | 941 | O6 macro-context collector | `MacroContextCollector` | app | ● |
| `macro_relation.py` | 386 | Causal rolling relation macro↔crypto marks | `MacroRelationReader` | sg·app | ● |
| `market_context.py` | 150 | Symbol-agnostic O6 market context | `MarketContext` `MacroField` | md·po·app | ● |
| `market_view.py` | 826 | Cross-symbol market view — BTC bias + RS readings | `MarketViewHolder` `BIAS_UP/DOWN` | po·app | ● |
| `models.py` | 2401 | Immutable leaf models for normalized market facts | `SymbolSnapshot` `CandleBar` `MarketRegime` | 전 패키지 | ● (계약 객체) |
| `news_severity.py` | 332 | Deterministic crypto news severity | `classify_news` | md·rk | ● |
| `option_gamma.py` | 536 | Dealer GEX profile — pure math | `GammaProfile` `OptionChain` | md | ● |
| `orderbook.py` | 273 | Binance USD-M local order-book sync state machine | `OrderBookSnapshot` | md | ● (OBS-07, T03) |
| `orderbook_imbalance.py` | 250 | Order-book imbalance census | `OrderBookImbalanceFact` | md | ● |
| `quality.py` | 172 | Field provenance and freshness classification | `Observed` `FieldQuality` `FreshnessPolicy` | 전 패키지 | ● (OBS-01) |
| `regression.py` | 302 | 실제 시각 축 log-가격 최소자승 + HAC t-stat | `trend_angle_readings` | md·rp | ● (OBS-04 기울기) |
| `risk_score.py` | 250 | US-macro risk-score synthesizer (soft prior) | `synthesize_risk_score` | po·app | ● |
| `robust_stats.py` | 76 | z-score / percentile SSOT | `robust_zscore` `MAD_TO_SIGMA` | md·app | ● (OBS-04 표준화) |
| `source_fields.py` | 330 | Source/field-name constants | `MARK_FIELD` `field_freshness_policy` | md·po·sto·app·wp | ● |
| `us_session.py` | 468 | US equity session + macro-freshness state machine | `UsSessionState` | md·app | ● |
| `sources/__init__.py` | 43 | Injectable-transport sources | 재수출 | 0 | ○ |
| `sources/base.py` | 192 | Transport port + cooldown contract | `PublicRestTransport` `CooldownRequired` | md·app·rp | ● |
| `sources/binance_rest.py` | 1780 | Binance USD-M public GET payloads → Observed | `BinancePublicRestSource` | md·po·app·rp | ● |
| `sources/binance_streams.py` | 1583 | Public multi-stream collector | `MarketStreamCollector` | app | ● (참조 0 심볼 6) |
| `sources/binance_ws.py` | 612 | Force-order (liquidation) stream collector | `ForceOrderCollector` | md·app | ● |
| `sources/coinglass_source.py` | 105 | CoinGlass model1 decoding | — | 테스트만 | ◐ |
| `sources/deribit_options.py` | 278 | Deribit options chain parse | `DeribitOptionChainSource` | md | ● |
| `sources/deribit_transport.py` | 198 | Key-less Deribit GET transport | `DeribitPublicRestTransport` | md | ● |
| `sources/exchange_clock.py` | 402 | Wall clock on the EXCHANGE timeline | `ExchangeClock` `now_with_monotonic` | rk·app | ● (MGMT-06 시계) |
| `sources/hyperliquid_source.py` | 513 | Hyperliquid parsers/reducers | — | md·sto | ● |
| `sources/hyperliquid_transport.py` | 213 | Hyperliquid public transport | — | md | ● |
| `sources/macro_sources.py` | 430 | O6 macro feeds parse | `MacroFetchError` | md | ● |
| `sources/macro_transport.py` | 210 | Finnhub/FRED GET transport | `MacroRestTransport` | md | ● |
| `sources/onchain_source.py` | 237 | Glassnode/CryptoQuant scalar series | — | 테스트만 | ◐ |
| `sources/provider_models.py` | 192 | Provider deliveries + strict JSON normalization | — | md·app | ● |
| `sources/urllib_transport.py` | 252 | stdlib public REST transport (allowlisted GET) | `UrllibPublicRestTransport` | md·app·rp | ● (§9 endpoint 허용목록) |

### §16-3. `structure/` (9) — 정본 §3 OBS-05
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 35 | Structural price-level contracts | 재수출 | 0 | ○ |
| `book.py` | 702 | Single assembler for immutable level books | `build_level_book` | st·su·app | ● |
| `config.py` | 110 | Validated replayable level config | `LevelConfig` | st·app | ● (§12 PARAM) |
| `models.py` | 352 | Level contracts | `Level` `LevelBook` `LevelKind` | 전 계층 | ● (계약 객체) |
| `naked_poc.py` | 238 | UTC-session naked POC facts | `build_naked_poc_facts` | st·wp(L2) | ● |
| `profile.py` | 393 | Volume-at-price profile from closed candles | `build_volume_profile` | st | ● (OBS-05 근사 프로파일) |
| `query.py` | 495 | Pure queries over a LevelBook | `structure_ahead` `TargetStructure` | st·su·po·wp | ● |
| `round_grid.py` | 178 | 라운드 넘버 그리드 | `build_round_levels` | st | ● |
| `swing.py` | 530 | 확정 스윙 피벗 클러스터 (SWING 계보) | `build_swing_levels` | st | ● (T02 피벗 확인) |

### §16-4. `strategies/` (114 = 코어 14 + family 5 + 무기 19×5) — 정본 §5·§14·§15
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 86 | Strategy evidence/spec/evaluation contracts | 재수출 + 패키지 walk 대상 | app(composition:14)·sg·rp | ● |
| `confluence.py` | 252 | Evidence grouping and explicit abstention | `combine_detections` | sg | ● (§14-0 증거 판정) |
| `detector.py` | 158 | Pure detector protocol | `Detector` `DetectionContext` | sg·wp·app | ● |
| `evaluator.py` | 124 | Roster-bound detector execution | `StrategyEvaluator` | app·rl·rp | ● |
| `macro_relation_detector.py` | 104 | Unregistered N5 detector | `MacroLeadRelationDetector` | 테스트 1 | ◐ |
| `manifest.py` | 500 | Weapon assembly contracts + 9 boot invariants | `WeaponManifest` | wp·app | ● (1:1 불변식 `:141-159,461-488`) |
| `migration_manifest.py` | 385 | Legacy strategy migration accounting | `build_legacy_migration_manifest` | **0 (테스트도 0)** | **✕ 최우선 삭제 후보** |
| `models.py` | 339 | Strategy evidence and opinion contracts | `StrategyOpinion` `Side` `EvidenceGroup` | 전 패키지 | ● (계약 객체) |
| `pattern_primitives.py` | 1764 | Causal geometry for chart-pattern weapons | `PatternGeometry` `classify_approach_character` | sg·su·po·wp | ● (참조 0 심볼 3) |
| `primitives.py` | 367 | Closed-bar math primitives for detectors | `detection` `abstain` `candles` | sg·wp | ● |
| `promoted_parameters.py` | 321 | 무기 다이얼 접근자 계약 SSOT (AST) | `parameter_bound_violations` | app | ● (§12) |
| `registry.py` | 122 | Fail-closed registry + strategy-blueprint bijection | `StrategyRegistry` | sg·app | ● (D-4 변경 지점) |
| `requirements.py` | 289 | Strategy-declared observation requirements | `requirement_disqualifiers` `effective_candle_bars` | sg·app | ● (T04·T05, 레짐 게이트) |
| `spec.py` | 580 | Strategy roster specifications | `StrategySpec` `StrategyState` `StrategyFamily` | 전역 | ● |
| `{breakout,crowding,failed_auction,mean_reversion,trend_resume}/__init__.py` | 1×5 | family 패키지 | — | walk | ● |
| 무기 19 × (`__init__` `manifest` `detectors` `blueprint` `evaluators`) | 95 | 선언 → 종가 증거 → 기하 → 트리거/무효화 평가자 | §15 표 | **정적 import 0, `app/composition.py` walk로 적재** | ● (데드 아님) |

무기 파일 줄수: B 98/374/303/37 · BM1 134/614/184/20 · BM2 146/575/264/18 · BM3 145/483/274/18 · C1 128/949/114/29 · RF3 181/417/277/18 · RF4 160/376/270/18 · RF6 154/346/262/18 · L1 100/225/265/49 · S 81/247/170/18 · L2 85/240/128/81 · L4 96/341/204/38 · R_gex (init 52) 154/531/326/23 · RF1 142/541/300/18 · A 125/421/325/17 · A5 151/404/296/29 · A6 256/697/345/38 · C2 124/841/101/25 · L3 122/460/255/25 (manifest/detectors/blueprint/evaluators).

### §16-5. `setup/` (19) — 정본 §5 시나리오·기하
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 57 | Blueprints and trade-plan geometry | 재수출 | 0 | ○ |
| `arbiter.py` | 252 | Arbitration across competing opportunities | `OpportunityArbiter` | rk·app | ● (§4 STATE-03 경쟁) |
| `blueprint.py` | 202 | Strategy-owned scenario blueprint protocol | `ScenarioBlueprint` `LocationRule` | su·sg·en·wp | ● (D-4) |
| `edge.py` | 173 | Calibrated after-cost edge estimate | `CellKey` `EdgeEstimate` | su·en·ex·rk·po·sto·rl·app | ● (§10 EVID-04) |
| `feasibility.py` | 159 | Pre-trade execution cost/capacity | `ExecutionFeasibility` | su·rk·app | ● (§9 EXEC-02) |
| `feasibility_builder.py` | 214 | Feasibility from public book | `build_execution_feasibility` | app | ● |
| `geometry.py` | 112 | Side-specific geometry checks | `validate_scenario_geometry` | su | ● |
| `materializer.py` | 745 | StrategyOpinion → ScenarioCandidate boundary | `MaterializationAction` | rl·app | ● (§14-0 순서) |
| `models.py` | 966 | Scenario geometry and thesis-plan contracts | `ScenarioCandidate` `ThesisKind` `ExitPolicy` `TradeCampaignSpec` | 전 계층 | ● (계약 객체) |
| `registry.py` | 46 | Fail-closed blueprint registry | `BlueprintRegistry` | su·app | ● |
| `structure_location.py` | 505 | 진입 위치 × 구조 정합 단일 게이트 (U12) | — | su·en·app | ● |
| `weights.py` | 732 | Bounded scenario-weight updating (U6) | `closed_setup_window_digest` | su·app | ● (STATE-03 log-odds) |
| `geometry_primitives/__init__.py` | 1 | 공용 기하 | — | — | ● |
| `geometry_primitives/ladder.py` | 418 | 2nd-entry/ADD ladder assembly | `LadderPolicy` `LadderConfig` | su·wp·app | ● (T08 MISSING 지점 `:243-245`) |
| `geometry_primitives/opinion_anchor.py` | 43 | 03 opinion-anchor resolution | `require_micro_anchor` | su·wp | ● |
| `geometry_primitives/pattern_retest.py` | 376 | Chart-pattern retest materialization | `build_pattern_retest_candidate` | wp(C1·C2) | ● |
| `geometry_primitives/single_leg.py` | 133 | Single-leg assembly | `build_single_leg_candidate` | wp(B·S) | ● |
| `geometry_primitives/structural_stop.py` | 480 | 구조 스탑 + 추격 금지 단일 관문 (U13) | — | su | ● |
| `geometry_primitives/structural_target.py` | 352 | TP1 비용 하한 | `StructuralTargetPolicy` | su·en·rk·wp·app | ● |

### §16-6. `entry/` (9) — 정본 §5 트리거 문법
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 30 | Entry timing and intent contracts | 재수출 | 0 | ○ |
| `execution_policy.py` | 343 | Entry tick execution resolver (maker E) | `EntryExecutionPlan` `entry_region_verdict` | ex·rk·app | ● (§9 EXEC-02 경로) |
| `idempotency.py` | 194 | Entry-intent identity and payload hashing | `build_entry_intent` | en·rk·sto | ● (T19) |
| `invalidation.py` | 411 | Fail-closed invalidation evaluator registry | `InvalidationEvaluatorRegistry` | en·wp·app | ● (INVALIDATE) |
| `lifecycle.py` | 202 | Replayable leg lifecycle reducer | `LegState` `reduce_leg` | en·sto·app | ● (T06·T18) |
| `models.py` | 295 | Entry-layer contracts | `EntryIntent` `TriggerEvidence` `PremiseSet` | 전 계층 | ● (계약 객체) |
| `premise.py` | 578 | Entry premises, re-checkable at execution | `build_premise_set` | en·app | ● (T07; 참조 0 심볼 5) |
| `trigger.py` | 223 | Fail-closed trigger evaluator registry | `TriggerEvaluatorRegistry` | en·wp·app | ● (TOUCH/RECLAIM…) |
| `watcher.py` | 447 | Scenario-leg watcher, hard invalidation precedence | `watch_leg` `QUARTER_COOLOFF_SECONDS` | en·app·rp | ● (T11) |

### §16-7. `risk/` (13) — 정본 §8
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 30 | Risk approval contracts | 재수출 | 0 | ○ |
| `economic_geometry.py` | 1162 | 공통 경제기하 계약 (S03) | `EconomicGeometry` `solve_economic_geometry` | rk·app | ● (§14-0 RR 게이트 박탈 근거) |
| `edge_policy.py` | 143 | Calibration-band sizing + trade cap | `edge_sizing` | rk·app | ● (RISK-02) |
| `engine.py` | 531 | Min-combine evaluation for entry intents | **`evaluate_entry_intent`** | app(entry_service·opportunity_gate) | ● (06 단일 게이트) |
| `hazard_sizing_policy.py` | 325 | Hazard → size multiplier only | `hazard_size_multiplier` | app | ● |
| `heat.py` | 118 | Cash heat budget | `HeatBudget` | rk·su·app | ● (RISK-03) |
| `joint_allocation.py` | 2374 | Correlation-aware JOINT allocation (R4 §2-c) | `AllocationBinding` `reconcile_exposure_target` | rk·po·sto·rl·app | ● (RISK-03 공동 배분; T09·T23) |
| `liquidation.py` | 107 | Isolated-margin stop buffer | `isolated_stop_leverage_cap` | rk·app | ● (RISK-05) |
| `management.py` | 678 | Single risk gate for 08 ADD intents | **`evaluate_management_intent`** | app(manage_execution·opportunity_gate) | ● (T14·T15·T21) |
| `models.py` | 1437 | Risk context/reservation/approval | `RiskLimits` `RiskApproval` `ExposureTarget` | 전역 | ● (계약 객체; §14-0 다이얼) |
| `portfolio_reducer.py` | 764 | Portfolio risk read-model from durable facts | `SqlitePortfolioSnapshotStore` | app | ● (ACCOUNT-01; T22) |
| `sizing.py` | 704 | Min-combine sizing core | `resolve_leg_sizing` | rk·app | ● (RISK-04) |
| `units.py` | 126 | Dimensionally explicit stop-risk | `risk_geometry` `quantity_from_risk` | rk·sto·app | ● |

### §16-8. `execution/` (8) — 정본 §9
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 63 | Approval-bound execution contracts | 재수출 | 0 | ○ |
| `approval.py` | 35 | Approval conflict/claim context | `ApprovalContext` | sto·app | ● (RISK-06) |
| `lifecycle.py` | 510 | Monotonic execution/protection reducers | `ExecutionEvent` `ExecutionStatus` | ex·rk·sto·app | ● (EXEC-04; T20·T21) |
| `models.py` | 1145 | Order payload at the execution boundary | `ApprovedOrder` `OrderKind` `PositionRef` | 전역 | ● (계약 객체) |
| `passive_measurement.py` | 456 | MODEL cost measurement | `PassiveMeasurementSpec` | sto·app | ● (EXEC-02 지정가 관측) |
| `protection.py` | 318 | Protection planning/ack events | `plan_protection` | sto·po·app | ● (참조 0 심볼 `protection_lost_event:199`) |
| `queue_model.py` | 327 | Passive (maker) queue fill reducer (X7) | `advance_passive_fill` | ex·sto·app | ● (EXEC-03; T03 tape 갭) |
| `shadow.py` | 647 | Public-book shadow fills, no network effect | `simulate_aggressive_fill` | ex·po·sto·rl·app | ● (T10 STOP-first `:554-578`) |

### §16-9. `position/` (29) — 정본 §6
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 86 | Position-management decision core | 재수출 | 0 | ○ |
| `adds.py` | 1423 | P5 add-precondition classifier (42i-f) | `AddConfig` | po·app | ● (MGMT-03; T12 반대 증거 `:1152-1155`) |
| `barrier_facts.py` | 602 | Structure-aware profit-barrier rejection | `ProfitBarrierConfig` | po·app | ● (MGMT-04) |
| `charter.py` | 1076 | Per-position management charter (S1) | `CharterBook` `effective_be_earn_r` | po·rl·app | ● (MGMT-05 생성 시점 정책 고정) |
| `classifier.py` | 237 | Hard-fact classifier | `classify_hard_situations` | po | ● (T28) |
| `conviction.py` | 255 | Soft-conviction synthesizer | `Conviction` | po·app | ● |
| `disqualifiers.py` | 632 | Thesis-disqualifier evaluator | `DisqualifierConfig` | po·rl·app | ● (INVALIDATE) |
| `evaluations.py` | 553 | Three-state predicate evaluations + semantic digest | `manage_semantic_code_digest` | po·rl·app | ● (legacy 문자열 허용목록 `:90-94`; `position/*.py` glob digest `:98-107`) |
| `evidence.py` | 622 | Soft-conviction evidence producer | `ManageEvidenceConfig` | app | ● |
| `flow_facts.py` | 1005 | P2 forced-reduce detectors (ADVERSE/REVERSAL) | `FlowReads` `ReversalConfig` | po·app | ● |
| `intent.py` | 998 | ManageDecision → downstream directive (42f) | `ManageIntent` | po·rk·sto·app | ● (`stops` 소비 `:832`) |
| `journal.py` | 1803 | Append-only decision-attribution contract | `ManageDecisionRecord` | sto·rl·app | ● (MGMT-05 불변 과거) |
| `kill_counterfactual.py` | 314 | Cost-honest kill-exit flatten evaluator | — | rl·app | ● |
| `lifecycle.py` | 591 | 7-state lifecycle reducer | `LifecycleState` `propose_campaign_actions` | po·sto·app | ● (MGMT-01 캠페인 수명) |
| `llm.py` | 229 | LLM proposal with deterministic clamp | `clamp_management_proposal` | po·rl | ◐ **라이브 배선 0**(T25 PARTIAL → I15) |
| `models.py` | 638 | Situations and one-action decision | `ManageDecision` `ManageAction` `TradeCampaignParent` | 전역 | ● (계약 객체) |
| `outlook.py` | 285 | PositionOutlook narrative (S9 계측) | `compose_position_outlook` | po·app | ● |
| `payoff.py` | 1295 | Payoff calculators for winner/loser asymmetry | `PayoffConfig` | po·app | ● (BE·트레일·부분청산 §14-0) |
| `playbook.py` | 697 | ManagementPlaybook — 전략별 사전 선언 관리 매뉴얼 | `ManagementPlaybook` | rl·rp·app | ● (§5 PB-CORE 관리 정책 자리) |
| `ports.py` | 295 | Read-only management frame | `ManageFrame` `PositionSnapshot` | po·app | ● |
| `priority.py` | 982 | Risk-reduction priority lattice | `resolve_manage_action` | po·sto·rl | ● (§2 판정 우선순위; T11·T17) |
| `secondary.py` | 685 | Secondary-signal resolver | `SecondaryRelation` | po·sto·app | ● |
| `service.py` | 3236 | One-tick management orchestration | `run_manage_tick` `ManageTickPlan` | po·rl·rp·app | ● (T15 `_tighten_invades_add_band`) |
| `signal_exit.py` | 555 | Signal-driven scale-out (S4) | `SignalExitConfig` | po·app | ● |
| `signal_flow.py` | 386 | Per-position SIGNAL FLOW (S7 계측) | `SignalFlowCensus` | po·sto·app | ● |
| `signal_health.py` | 181 | Signal-health per ThesisKind | `signal_health` | po | ● |
| `soft_facts.py` | 548 | Soft-fact classifier | `SoftFactConfig` `evaluate_soft_situations` | po·app | ● (BE 게이트 `:123,149-153`) |
| `stops.py` | 86 | Monotonic stop helpers + CAS | `enforce_no_retreat` `apply_stop_update` | po | ● (SL no-retreat) |
| `zone_facts.py` | 79 | Strategy-coordinate observations | `evaluate_judgment_zone_situations` | po | ● |

### §16-10. `research/` (36) — 정본 §10
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` · `learn/__init__.py` | 1 · 84 | 통합 패키지 · PIT evidence contracts | 재수출 | 0 | ○ |
| `learn/acceptance.py` | 693 | Frozen campaign acceptance + disposition | `AcceptanceSpec` `evaluate_partial_acceptance` | rp | ● (EVID-06 PASS/FAIL/INCONCLUSIVE) |
| `learn/attribution.py` | 1387 | Decision attribution + deterministic replay | `replay_decision_journal` `PositionAttribution` | rl·rp | ● (계약 객체) |
| `learn/calibration.py` | 3377 | PIT CellKey calibration and edge production | `SqliteCalibrationStore` `derive_shrinkage_k` | rl·app·rp | ● (EVID-04) |
| `learn/capture_completeness.py` | 1102 | Expected-vs-written capture accounting | `SqliteCaptureCompletenessManifest` | rl·app | ● (EVID-1; T26) |
| `learn/counterfactual.py` | 398 | Counterfactual outcome contract | `SqliteCounterfactualOutcomeStore` | rl·app | ● |
| `learn/cross_symbol_predictive.py` | 1010 | 교차심볼 예측력 채점기 (S10) | `circular_block_ci` | rl | ● (R03; 참조 0 심볼 3) |
| `learn/effective_n.py` | 197 | Effective sample size | `effective_sample_size` | rl·rp·app | ● (EVID-05) |
| `learn/events.py` | 200 | Event envelope | `EventEnvelope` | rl·app | ● |
| `learn/excursion_stats.py` | 1317 | Excursion census + management coefficients | `SqlitePositionExcursionStore` | rl·app | ● (EVID-05 MFE/MAE) |
| `learn/exit_review.py` | 2217 | Post-hoc exit-review plane | `SqliteExitReviewStore` | rl·rp·app | ● (참조 0 심볼 4) |
| `learn/graduation_proposals.py` | 357 | Graduation-proposal plane (record-only) | `SqliteGraduationProposalStore` | app | ● |
| `learn/join_closure.py` | 1320 | Closure of decisions to outcomes | `build_join_closure_manifests` | `scripts/analysis/daily_self_review.py:79,522` | ◐ 오프라인 복기 (참조 0 심볼 9) |
| `learn/ledger.py` | 331 | Reference event ledger | `SqliteEventLedger` | app | ● |
| `learn/paired_block.py` | 400 | Paired circular-block bootstrap (R4 §4) | — | rl·rp | ● (EVID-03 동기 블록) |
| `learn/point_in_time.py` | 46 | PIT feature selection | `latest_available` | rl | ● |
| `learn/risk_decisions.py` | 788 | 06 verdict plane (거절 포함 1행) | `SqliteRiskDecisionStore` | rl·rp·app | ● (EVID-01 퍼널 분모) |
| `learn/scan_disposition.py` | 1750 | scan DENOMINATOR per frame×strategy×side | `SqliteScanDispositionStore` | rp·app | ● |
| `learn/semantic_replay.py` | 380 | Semantic replay for stored contexts | `SemanticReplayResult` | rl | ● (EVID-02 계약 재생) |
| `learn/trials.py` | 959 | Campaign/trial/holdout access ledger | `SqliteTrialLedger` | rl·rp | ● (T27) |
| `learn/watch_disposition.py` | 208 | Watch-lane DEFER census | `SqliteWatchDispositionStore` | app | ● |
| `replay/__init__.py` | 34 | Replay Lab | `StrategyBundle` | `scripts/replay/run_one.py:95` | ○ |
| `replay/_cli.py` | 24 | Console setup for CLI | `configure_utf8_console` | rp | ● |
| `replay/batch.py` | 700 | 전략 성적표 배치 러너 | `run_batch` | `scripts/replay/*`·`crypto_desk.py:1396` | ◐ 스크립트 |
| `replay/book_model.py` | 206 | 모델 북 — 명시된 가정 | `ModeledBook` | rp | ● (EXEC-03) |
| `replay/bundle.py` | 228 | StrategyBundle 실행 단위 | `StrategyBundle` | rp·scripts | ● |
| `replay/clock.py` | 120 | VirtualClock | `VirtualClock` | rp | ● |
| `replay/dataset.py` | 1585 | DatasetManifest + 아카이브 다운로더 | `DatasetManifest` | rp·scripts | ● (참조 0 심볼 4) |
| `replay/decision_audit.py` | 104 | Management semantic replay audit CLI | `audit_decision_journal` | **0** | **✕ 데드 CLI** |
| `replay/driver.py` | 1985 | 프로덕션 런타임 그대로 재생 | `run_replay` | rp·scripts | ● (EVID-02) |
| `replay/experiment.py` | 834 | A/B 대조 실험 러너 (Δℓ_d) | `run_experiment` | 테스트만 (`-m` CLI) | ◐ 수동 CLI (I14 소비자) |
| `replay/loader.py` | 1241 | 데이터셋 → HistoricalTransport | `load_dataset` | rp·scripts | ● |
| `replay/report.py` | 3262 | 리플레이 정량 성적표 | — | rp·scripts | ● (EVID-05; 참조 0 심볼 13) |
| `replay/transport.py` | 1455 | HistoricalTransport | `KLINES_SERIES` | rp·scripts | ● |
| `replay/universe.py` | 483 | 다중 데이터셋 = 하나의 재생 대상 (S04) | `universe_data_identity` | rp | ● |

### §16-11. `storage/` (37) — 정본 §9 EXEC-05·ACCOUNT-01·§11
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 41 | Infrastructure contracts | 재수출 | 0 | ○ |
| `analytics_transport.py` | 528 | Bounded analytics GETs | `AnalyticsTransport` | 테스트 2 | ◐ |
| `briefing_observations.py` | 499 | Desk macro/public-post observation stores | `BriefingObservationStore` | `scripts/macro`·`scripts/social`·`dashboard` | ◐ 데스크 |
| `candle_history.py` | 1628 | 로컬 캔들 이력 저장소 | `CandleHistoryPort` | md·app | ● (OBS-03; 참조 0 심볼 5) |
| `capture_receipts.py` | 353 | Source-WAL capture receipts | `read_capture_receipt` | sto·rl·app | ● (PERF-1 영수증) |
| `config.py` | 654 | Runtime configuration | `RuntimeConfig` `CORE_SYMBOLS` `NUMERIC_TUNING_KEYS` | sto·app·rp | ● (§12) |
| `decision_journal.py` | 1105 | Manage decision journal (M9-a) | `SqliteDecisionJournal` | rp·app | ● |
| `deribit_endpoints.py` | 104 | Deribit endpoint allowlist | `is_allowlisted_path` | md | ● |
| `effect_store.py` | 11822 | Reservation/approval/effect-outbox persistence | `SqliteEffectStore` | 전역 | ● (RISK-06·EXEC-05; T19) — **파일 크기 경고선 초과** |
| `endpoints.py` | 28 | Public-data endpoint contract | `PublicMarketDataEndpoint` | sto·md·rp | ● (§2 허용목록) |
| `exposure_targets.py` | 1544 | DX05 target facts | `ExposureTargetsStore` | sto·app | ● (참조 0 심볼 3) |
| `flow_observations.py` | 826 | Flow-observation history | `SqliteFlowObservationStore` | app | ● |
| `gex_observations.py` | 396 | Dealer GEX observations | `SqliteGexObservationStore` | md·app | ● |
| `health.py` | 113 | Runtime health snapshot | `build_health_snapshot` | sto·app | ● |
| `hyperliquid_endpoints.py` · `hyperliquid_observations.py` | 38 · 300 | Hyperliquid endpoints / captures | — | md | ● |
| `kill.py` | 1594 | Entry-authority versions (kill) | `AuthorityVersionStore` `snapshot_demands_flatten` | sto·rk·app | ● (kill epoch `:250,638,795`) |
| `liquidation_estimates.py` | 834 | Liquidation-ESTIMATE surfaces | `SqliteLiquidationEstimateStore` | app | ● |
| `macro_endpoints.py` · `macro_observations.py` · `news_observations.py` | 162 · 358 · 224 | O6 allowlist / observations / news | — | md·app | ● |
| `market_data.py` | 163 | Public Binance request builder | `PublicMarketDataRequestBuilder` | sto·md·app·rp | ● |
| `notify.py` | 1274 | Telegram notifications | `TelegramNotifier` | sto·app·rp | ● |
| `observation_snapshots.py` | 1165 | Per-symbol observation-summary history | `observation_read_snapshot` | sto·rp·app | ● (OPS-01) |
| `ownership.py` | 151 | Owner leases with fencing tokens | `SqliteOwnershipStore` | sto·app | ● |
| `passive_measurement_store.py` | 720 | paper_queue_model observations | `SqlitePassiveMeasurementStore` | sto·app | ● |
| `process_lock.py` | 181 | Process singleton lock | `ProcessLease` | sto·app | ● |
| `recovery.py` | 117 | Recovery policy from health | `decide_recovery` | sto·app | ● (EXEC-05) |
| `resolver.py` | 142 | Resilient DNS resolution | `install_resilient_resolver` | app | ● |
| `scenario_store.py` | 3768 | ScenarioStore + leg-runtime CAS + TTL reaper | `SqliteScenarioStore` | sto·app | ● (T06·T18·T19; 참조 0 심볼 4) |
| `source_availability.py` | 1147 | Source revisions/receipts/visibility | `SourceAvailabilityStore` | md·app | ● (OBS-01 available_at; T01) |
| `sqlite_conn.py` | 395 | Thread-local SQLite pool | `SqliteConnectionPool` | 전역 | ● |
| `telegram_desk.py` · `telegram_ssl.py` | 1360 · 70 | Telegram command desk / SSL | `TelegramCommandDesk` | app | ● |
| `trade_campaign_ledger.py` | 3053 | Campaign relationships in effect transaction | `CampaignManagementJournal` | sto·rl·app | ● (MGMT-01 캠페인 원장; 참조 0 심볼 5) |
| `visibility_clock.py` | 69 | Clock fence for visibility attestations | `attest_visibility_clock` | sto·app | ● |
| `windows_stop.py` | 102 | Windows graceful-stop signal | `WindowsStopEvent` | app | ● |

### §16-12. `app/` (31) — 정본 §11 (조립·레인만)
| 파일 | 줄 | 책임 | 핵심 심볼 | importer | 상태 |
|---|---|---|---|---|---|
| `__init__.py` | 49 | Orchestration contracts | 재수출 | 0 | ○ |
| `__main__.py` | 578 | CLI entrypoint (`kill-manual`·`kill-clear`) | — | 프로세스 진입 | ● |
| `boot.py` | 304 | BootPort — singleton·ownership·reconcile | `AppBoot` | app | ● (T26) |
| `bootstrap.py` | 1971 | 모든 concrete port를 배선하는 단일 자리 | `build_runtime` | app·rp | ● |
| `composition.py` | 494 | Weapon discovery + fail-closed registry | `assemble_weapons` | app·rp | ● |
| `entry_execution.py` | 4161 | Entry execution tick (05→06→07) | `EntryExecutionPipeline` | app | ● — **크기 경고선 초과** |
| `entry_service.py` | 578 | 05→06→07 effect preparation | `EntryPreparationService` | app | ● |
| `execution_capture.py` | 179 | Capture accounting around execution writes | `ExecutionCapture` | app | ● |
| `exit_execution.py` | 776 | Exit tick (protective-close lane) | `ExitExecutionPipeline` | app | ● |
| `fees.py` | 168 | Fee SSOT | — | app | ● |
| `flow_reader.py` | 669 | Flow-observation reader → FlowReads | `FlowObservationReader` | app | ● |
| `gamma_pin.py` | 237 | GEX plane → pin facts | `GammaPinReader` | app | ● |
| `manage_execution.py` | 8111 | Manage execution tick (08 판단 레인) | `ManageExecutionPipeline` | app | ● — **크기 경고선 초과**(참조 0 심볼 8) |
| `opportunity_gate.py` | 1963 | Watch-tick opportunity arbitration | `ArbiterOpportunityGate` | app | ● |
| `passive_tape.py` | 724 | Maker-order aggTrades collector | `PassiveTapeCollector` | app | ● |
| `ports.py` | 84 | Dependency protocols | `BootPort` `WorkerGroupPort` | app | ● |
| `reservation_reader.py` | 32 | Reservation reader for the reducer | `EffectStoreReservationReader` | app | ● |
| `runtime.py` | 247 | Lifecycle controller | `RuntimeController` | app | ● |
| `scan.py` · `watch.py` | 6 · 6 | alias shim → `loops/*` | `alias_module` | 테스트만 | ⇢ |
| `snapshot_registry.py` | 116 | Latest-snapshot SSOT | `CoherentSnapshotRegistry` | app | ● |
| `source_catalog.py` | 634 | REST evidence capture + cutoff metadata | `BinanceSourceCatalog` | app | ● (T01) |
| `supervisor.py` | 216 | Async worker supervision | `TaskSupervisor` | app | ● |
| `ticks.py` | 1536 | The six loop ticks | `RuntimeTicks` | app | ● |
| `types.py` | 404 | Runtime-only state | `TickContext` `ScanReport` | app·rp | ● |
| `venue_bracket.py` | 460 | Venue bracket adapter + quantity filters | — | app·rp | ● (§8 거래소 규격) |
| `worker_group.py` | 480 | Cadenced runtime loops | `AppWorkerGroup` | app | ● |
| `loops/__init__.py` · `loops/cadence.py` | 15 · 145 | 케이던스 프리미티브 | `CadencedLoop` | app | ● |
| `loops/scan_loop.py` | 3032 | ScanPipeline: capture → levels → strategy → materialize | `run_scan` | app | ● — **크기 경고선 초과** |
| `loops/watch_loop.py` | 561 | Scenario watch tick | `run_scenario_watch_tick` | app | ● |

별칭 패키지 10(`observe levels strategy weapons scenario execute manage learn replay infra`, 각 10~32줄) ⇢ 비테스트 import 0. 옛 경로 문자열은 레포 전체 426건/94파일이나 `.py`는 `position/evaluations.py:90-94`(허용목록)·`scripts/ops/refactor_move_packages.py`·테스트뿐, 나머지는 `.md`.

### §16-13. 데드코드 판정표
| # | 대상 | 근거(rg) | 판정 | 처리 |
|---|---|---|---|---|
| 1 | `strategies/migration_manifest.py` 385줄 (클래스 6·함수 4) | `rg migration_manifest` = 자기 파일 + 주석 1 (`mean_reversion/R_gex_reversal_scalp/manifest.py:100`) · 테스트 0 | **✕ 데드** | 삭제 후보 1순위 (I17 구판 제거) |
| 2 | `research/replay/decision_audit.py` 104줄 | 호출 0 · 스크립트 0 · docstring 언급 1 (`storage/decision_journal.py:474`) | **✕ 데드 CLI** | 삭제 또는 `scripts/diagnostics/` 배선 결정 |
| 3 | `strategies/macro_relation_detector.py` 104줄 | 테스트 1 (`test_macro_relation_detector.py:10`) | ◐ 테스트 전용 | R02 연구 입력이면 유지, 아니면 삭제 |
| 4 | `storage/analytics_transport.py` 528줄 | 테스트 2 | ◐ 테스트 전용 | 소비자 없으면 삭제 |
| 5 | `market_data/sources/coinglass_source.py` 105 · `onchain_source.py` 237 | 테스트만 | ◐ | OBS-02 선택 원천 — 소비자 생기기 전 유지 여부 결정 |
| 6 | `research/replay/experiment.py` 834줄 | 테스트 + `-m` CLI, 스크립트 0 | ◐ 수동 CLI | I14 동결 정책 비교의 소비자로 배선 |
| 7 | `app/scan.py` · `app/watch.py` | 테스트 3 | ⇢ shim | 한 릴리스 후 제거(테스트 경로 갱신 동반) |
| 8 | 별칭 패키지 10 | 비테스트 import 0, `evaluations.py:90-94` 문자열 의존 | ⇢ **삭제 금지** | replay 디코드 허용목록을 유지하는 한 보존 |
| 9 | `hyperliquid_collector` · `briefing_observations` · `join_closure` · `replay/batch` | `scripts/`·`dashboard/` 소비자 실재 | 데드 아님 | 매매 파이프라인 밖(데스크·복기) |
| 10 | 패키지 `__init__.py` 재수출 11개 | src 내 `from auto_trade.<pkg> import` 0 | ○ 외부 표면 | 삭제 대상 아님 |

**공개 심볼 전수 카운트**(lead 스크립트, 최상위 `def`/`class` 2,864개, 단어 일치 기준): 다른 src 파일이 참조하지 않는 공개 심볼 **427**, 그중 테스트·스크립트·대시보드에서도 참조 0 = **174(77파일)**. 이 목록은 "자기 파일 내부에서만 쓰이는" 반환형·프로토콜을 포함하는 **후보**이며 삭제 판정은 파일 단위 검토가 필요하다. 후보가 많은 파일: `research/learn/cross_symbol_predictive.py` 23 · `research/replay/report.py` 21 · `research/replay/dataset.py` 17 · `storage/scenario_store.py` 14 · `research/learn/join_closure.py` 13 · `storage/candle_history.py` 12 · `app/manage_execution.py` 11. 전수 표 = `docs/research/2026-09-16-target-v1/dead_symbols.md`.

**파일 크기 경고선**(`AGENTS.md` §4: 파일 500 · 엔진 800): `storage/effect_store.py` 11,822 · `app/manage_execution.py` 8,111 · `app/entry_execution.py` 4,161 · `storage/scenario_store.py` 3,768 · `research/learn/calibration.py` 3,377 · `research/replay/report.py` 3,262 · `position/service.py` 3,236 · `storage/trade_campaign_ledger.py` 3,053 · `app/loops/scan_loop.py` 3,032. 리팩터링은 매매 행동 변경과 같은 diff에 섞지 않는다(OPS-03).

### §16-14. 미확인 영역
무기 95파일은 `app/composition.py` 패키지 walk로 적재(정적 엣지 0, walk 본문 미확인) · `promoted_parameters.py:105,115`는 AST로 소스를 읽음 · `position/evaluations.py:98-107`은 `position/*.py`를 glob해 digest에 넣음(파일 삭제 = digest 변경) · 함수-지역 지연 import 40+건(`trade_campaign_ledger.py` 등) · evaluator registry 문자열 키 도달 여부 · 데스크 측 `importlib.import_module` 지연 로드(`crypto_desk.py:1386,1411`) · `research/replay/{driver,transport,dataset,batch,report}.py`의 `app.bootstrap` 역방향 import 정합 미판정 · 줄수는 `rg -c "^"` 기준.

---

## §17. 출처·근거 범위

### O1 · 사용자 제공 원본
`cryptoplan.html`, 화면 기준 2026-09-15 15:31 KST. 194개 목표 노드, 미정 문구 159개, 원본 판정 gap 65·missing 19·unused 4를 프로그램으로 추출했다. 원본 판정은 정적 대조 보고서이며 이번 작업의 저장소 재검증 결과가 아니다. 원본 목표와 수치가 서로 충돌할 수 있으므로 그대로 승인값으로 쓰지 않는다.

원본의 활성 상세 ID 표에서 확인한 미완료 항목은 PIPE 9 + EVID 4 + PERF 1 + DESK 5 + DOC 8 + OWN 3 = **30건**이다. 상단 KPI의 ‘50’과 일치하지 않는다. 20개가 유실됐다고 단정하지 않으며, 집계 정의·중복·원본 PLAN.md의 추가 항목을 저장소에서 대조해야 한다. 확인하지 않은 20개의 이름을 만들어 넣지 않았다.

완료 42건은 새 활성 큐에서 제외하고 `archive/COMPLETED_20260915.txt`로 보존했다. 입력 원본 HTML도 archive에 그대로 보존했다. 저장소의 기존 PLAN.md·CHANGELOG.md를 직접 삭제·수정하지 않았다.

### 근거 사용 방식
현재 문서의 플레이북·상태기계·위험·시나리오 개정은 **사용자 요구에 맞춘 설계 제안**이다. 아래 연구는 제한된 방법론의 근거이지 PB01–PB05·양방향 재고의 수익성 증거가 아니다. 구체적인 가격 예시는 계산 설명이며 관측된 거래가 아니다. 논문 전체를 정독했다고 주장하지 않으며 이번에 확인한 범위를 각 출처에 표시한다.

#### 기존 표현 중 새 목표에서 고친 것
관측 특징만으로 숨은 주문·큰손 의도 확정, 등급은 설명용이면서 등급으로 진입 차단, 모든 전략에 같은 확증 개수, 모든 시나리오의 2차 강제, 고정 R 도달로 관리, 본전과 구조선 혼용, 희망 수익률과 개발 완료 혼용, 평균회귀·헤지의 무손실 보장은 채택하지 않는다.

‘목표에 없으니 아무 원천도 수집하지 않는다’ 대신, 실행 소비자 또는 명시한 연구 소비자·보존 목적이 있어야 한다. 연구 데이터 수집을 막아 새로운 알파 탐색이 불가능해지는 순환은 만들지 않는다.
#### S1 · Multi-Period Trading via Convex Optimization
Boyd et al., 2017

다기간 비용·위험·보유비용을 고려한 재계획 프레임. 예측 알파 자체는 논문의 해결 범위가 아니다.

확인 범위: 초록/저자 설명 확인

https://arxiv.org/abs/1705.00109

#### S2 · Distributional Robust Kelly Gambling
Sun & Boyd, 2018/2019

불확실한 분포 집합에 대한 최악 기대 로그 성장. 집합이 참 분포를 보장한다는 뜻은 아니다.

확인 범위: 저자 소개·초록 확인

https://web.stanford.edu/~boyd/papers/robust_kelly.html

#### S3 · Risk-Constrained Kelly Gambling
Busseti, Ryu & Boyd, 2016

모형 아래의 낙폭 제약과 성장 교환. 본 시스템의 실제 청산 확률 보증으로 이식하지 않는다.

확인 범위: 저자 소개·초록 확인

https://web.stanford.edu/~boyd/papers/kelly.html

#### S4 · Bayesian Online Changepoint Detection
Adams & MacKay, 2007

온라인 변화점·run length 분포. 추세 방향의 알파 증명은 아니다.

확인 범위: 초록 확인

https://arxiv.org/abs/0710.3742

#### S5 · Optimal Mean Reversion Trading with Transaction Costs and Stop-Loss Exit
Leung & Li, 2014/2015

특정 평균회귀 스프레드 모형의 비용·진입·출구 결합. 코인 단일가격의 무조건 회귀 근거가 아니다.

확인 범위: 초록 확인

https://arxiv.org/abs/1411.5062

#### S6 · The Probability of Backtest Overfitting
Bailey, Borwein, López de Prado & Zhu, 2015

투자전략 선택과 백테스트 과적합의 문제·평가. 프로젝트의 개별 성과를 확인하지 않았다.

확인 범위: 저자 논문 저장소 소개 확인

https://scholarworks.wmich.edu/math_pubs/42/

#### S7 · The Deflated Sharpe Ratio
Bailey & López de Prado, 2014

선택편향·비정규성의 보정 목적만 인용. 본문 접근 실패; 구현 산식 재검토를 계획에 명시.

확인 범위: 검색의 공개 초록 확인; 본문 미열람

https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551

#### S8 · Order Fill
HftBacktest 공식 문서

재생 주문의 시장 영향·부분체결·queue 가정 한계. 이 라이브러리 도입을 요구하는 것은 아니다.

확인 범위: 공식 문서 확인

https://hftbacktest.readthedocs.io/en/latest/order_fill.html

#### S9 · USDⓈ-M Futures Trade API
Binance 공식 문서

one-way/hedge positionSide, reduceOnly 등 계약 차이. 현재 프로젝트의 실제 계정·capability는 검증하지 않았다.

확인 범위: 공식 문서 확인 2026-09-16

https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/trade

#### S10 · How to manage a local order book correctly
Binance 공식 문서

증분 연결 순번과 스냅샷 재동기화 계약.

확인 범위: 공식 문서 확인 2026-09-16

https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly

---

### v3 근거 (2026-09-23 조사, `docs/research/2026-09-23-scenario-first-v3/`)
| 출처 | 내용 | 사용 |
|---|---|---|
| S11 · `01_conflict_matrix_and_answers.md` | 기존 설계 문서 vs 대표님 구상 충돌 18건 · GPT `docs/research/2026-09-23-scenario-first-v3/gpt/CLAUDE_READ_SCENARIO_FIRST.md` 질문 12개 답 · 누락 계약 · 복잡도 감사 | D-13~D-20 결정 근거 |
| S12 · `02_trade_postmortem_BTC_20260918.md` | BTC 롱 +14.09R 원장 복기(관리 워커 34h 정지·저항 밑 역추세 진입·사후 대안 27.7R/35R 가정 계산) | §1 진단 · MGMT-06 승격 · T35·T39 |
| S13 · `03_legacy_code_map.md` | 현행 코드 부품표(재사용/수정/폐기)·19무기 × 4시나리오 대응·D1/W1/MO1 확장 시 막히는 지점 11개·손절·관리 자(尺) 실측 | §14·§15 · `PLAN.md` I20~I25 |
| S14 · `04_stockbot_transfer.md` | 스톡봇 설계 이식표(Family 8종·PROVISIONAL→COMMIT·트랜치·불타기 수학·손절 올리기만·조건부 예약) + 비이식 5종 | OBS-05 · MGMT-03 · RISK-00 |
| S15 · `05_weekend_gpt_artifacts.md` | 주말 GPT 산출물 실체(관문형 scenario_intelligence·fast_ab A_pullback parity·LAB 측정 A PF 0.548 / PB01 PF 0.639) | D-13 관문형 폐기 · D-20 parity 중단 · EVID-00 |

---

## §18. 이벤트·지표 결정 규칙 (LLM 없음 · 수치만)

### §18-0. 원칙
1. **입력은 세 수치**: 이전값(prior) · 예상값(consensus, **발표 전 저장본만**) · 실제값(actual) + 발표 시각(available_at). 발표 후 갱신된 컨센서스는 쓰지 않는다(§3 OBS-01).
2. **서프라이즈 표준화**: `z = (actual − consensus) / σ_surprise`, σ는 같은 지표의 과거 (actual − consensus) 표준편차(창 = 최근 N회, N·최소 표본은 §12 PARAM). `Δprior = actual − prior`는 방향 보조. 지표마다 **부호 규약**을 선언한다(예: CPI 상회 = 위험자산 악재, NFP 상회 = 혼합 → 금리 경로 의존, 실적 EPS 상회 = 호재).
3. **예상 변동성**: 발표 전 `σ_event = 지표별 과거 발표 후 h분 실현변동 분포(분위)` + 옵션 implied move(있으면, 미장·BTC DVOL). 출력 = `expected_move_pct(h)` 분위 3개(p25/p50/p75).
4. **판정 = 조회표**(학습 아님): `(지표, |z| 구간, 부호, 국면) → (방향 라벨: 호재/악재/중립, 강도 0~3, 관련 대상군)`. 표는 **버전된 산출물**(`event_lookup_v<N>`, 소유자 = 이벤트 파이프라인 I-작업)이며 **아직 존재하지 않는다** — §18-1·§18-2는 골격과 후보값이다. 조회표에 없는 칸 = `UNMEASURED` → `direction=UNKNOWN, strength=UNKNOWN` → **ABSTAIN(신규 위험 증가 금지, 보호 유지)**. `NEUTRAL`은 측정 결과가 실제로 중립일 때만이며 `UNMEASURED`와 합치지 않는다(§13 COVER-01 "unknown을 0·neutral로 세탁 금지").
5. **행동은 플레이북을 거친다**: 이벤트 판정은 **신규 셋업 후보를 만들거나(PB06) 기존 캠페인의 컨텍스트를 바꾸는 사건**이지 직접 주문이 아니다. 진입은 여전히 트리거 문법(§5)·리스크 승인(§8)·집행(§9)을 탄다.
6. **블랙아웃은 정책**: 발표 ±N분 신규 진입 보류는 기본 정책(N = §12 PARAM), 발표 후 방향 확정(첫 5m/15m 봉 수용)이 PB06 트리거.
7. **값의 상태 태그(필수)**: §18의 모든 수치는 `CONTRACT`(계산·정보시점 규약) / `EXTERNAL_SPEC`(거래소·달력 규격) / `POLICY_APPROVED`(대표님 승인 정책값) / `RESEARCH_CANDIDATE`(P2/P3 근거 후보, `runtime_allowed=false`) / `UNMEASURED` 중 하나를 달고, `RESEARCH_CANDIDATE`·`UNMEASURED`는 실험 ID 없이 런타임에 들어가지 못한다(§12 PARAM-01 `evidence_status`).
8. **거시 수치의 vintage**: actual = 초판, available_at = 공식 발표 시각. 최신 vintage는 금지한다(ALFRED `realtime_start ≤ 발표 시각` 또는 발표 당시 저장본만). 수정치가 발표 시각 결정에 들어가지 않는 것(T48)이 R06 착수 조건이다.

### §18-1. 이벤트 종류 × 시장 × 입력 × 행동 (골격 — 값은 §18-2에서)
| 이벤트 | 시장 | 입력 수치 | 판정식 | 대상군 | 행동(플레이북) | LLM |
|---|---|---|---|---|---|---|
| CPI·PCE·NFP·FOMC 금리·점도표·GDP·ISM | 크립토(미 거시 컨텍스트) | prior/consensus/actual, 금리선물 내재 확률 변화, SPY/QQQ·DXY·VIX 반응 | z 구간 + 부호 규약 + 금리 경로 변화 | BTC·ETH(광의 시장 베타), 알트는 BTC 베타 경유 | PB06-MACRO: 변동성 레짐 스위치 + 발표 후 첫 확정봉 수용(가설) | 없음 |
| 크립토 공지·뉴스(거래소 상장/상폐·해킹·규제·ETF 흐름·프로토콜 업그레이드·토큰 언락) | 크립토 | 원문 텍스트 + 수치(언락 물량/유통량, ETF 순유입 USD) | 수치가 있으면 조회표, 없으면 §19 분류 | 해당 심볼·BTC/ETH 베타 | PB06-NEWS | **원문 해석만** |
| 펀딩·OI·청산 캐스케이드 | 크립토 | funding, OI Δ%, 청산 USDT/분 | 극단 z(§4 포지셔닝 축) | 해당 심볼 | PB04(포지셔닝 페이드)/PB03(캐스케이드 후 회복) | 없음 |
| 펀딩 정산·옵션/선물 만기·CME 갭·주말 | 크립토 | 달력·규격 | 규칙 | — | 홀딩 창·블랙아웃·집행 규격만 | 없음 |
| 뉴스(비정형) | 크립토 | 원문 텍스트 | §19 분류 → 사건 종류·방향·강도·위험도 | 분류 결과가 지정 | PB06-NEWS: 강도 ≥ 2 ∧ 위험도 판정 → 후보, 아니면 컨텍스트만 | **있음(분류만)** |

### §18-2. 근거 표 (외부 조사 2026-09-16 · 원문 = `docs/research/2026-09-16-target-v2-research/`)
공통(학술, `research_academic.md` #61-67): `z=(actual−consensus)/σ_surprise` · 악재 반응 > 호재 · 이벤트 창 −10~+20분 · 금리 서프라이즈 앵커 −25bp ↔ 주가 +1%(미국 주식) · CPI/FOMC의 크립토 **방향 효과는 상충**(변동성·거래량 급증만 합의) → PB06-MACRO는 방향 베팅이 아니라 **변동성 레짐 스위치 + 첫 확정봉 수용 가설**.

**미 거시 → 크립토 컨텍스트(`research_us_llm.md` §2 거시 행만 · 계수는 미국 주식 기준, 크립토 계수는 자체 추정)**
| 이벤트 | 입력 수치 | 판정식 초안 | 크립토 행동 | LLM | 상태 |
|---|---|---|---|---|---|
| CPI(08:30 ET = 21:30/22:30 KST) | actual·consensus·prior·σ → z · 국면 플래그(고인플레/정상) | `z ≤ −1` ∧ 고인플레 → risk-on / `z ≥ +1` → risk-off(비대칭, 악재 > 호재) | 창 −5/+15분 위험 증가 0(D-30) · 방향은 첫 확정봉 수용(가설) · 이벤트 전 부분익절(후보). 이벤트 전 트레일 확대는 no-retreat 위반이라 삭제 | 불필요 | RESEARCH_CANDIDATE |
| NFP | z + 경기국면 | 호황: 실업↑ = 완만한 호재 / 침체: 악재 → **국면 스위치 필수** | 국면별 부호표 | 불필요 | RESEARCH_CANDIDATE |
| FOMC(14:00 ET = 03:00/04:00 KST) | 2년물 당일 Δy | `ΔSPY ≈ −2.5%×(Δy/100bp)`, 10bp 서프라이즈 → 5분 −46bp, 악재 2배 · 긴축 서프라이즈 = 크립토 리스크 축소 트리거(P1 초록) | 첫 5분 관망, 5~60분 변동성 구간 · BTC = 광의 시장 베타(QQQ 헤지 설계 금지) | 불필요 | RESEARCH_CANDIDATE |
| FOMC 전일 drift | 캘린더 | 최근 소멸 가능 | 기본 OFF | 불필요 | RESEARCH_CANDIDATE(OFF) |
| 미 개장·마감(09:30/16:00 ET)·MWCB(S&P −7/−13/−20%) | 시각·지수 낙폭 | 세션 변동성 창 · MWCB = 위험자산 전역 SHOCK | SHOCK 레짐 처리(§20) | 불필요 | EXTERNAL_SPEC + CONTRACT(SHOCK 처리) |

**크립토 무기한선물(`research_crypto_practice.md` §2-B·#12 · 임계값 미검증)**
| 이벤트 | 입력 수치 | 판정식 초안 | 행동 | LLM | 상태 |
|---|---|---|---|---|---|
| 펀딩 × OI 4사분면 | 펀딩(집계)·OI 수준·청산 클러스터 위치 | 펀딩↑·OI↑ = 공격적 롱 / 펀딩↓·OI↑ = 공격적 숏 / 펀딩↑·OI↓ = 차익실현 / 펀딩↓·OI↓ = 캐피출레이션 · 신고가 + 펀딩 상승 정지 = 다이버전스 | **펀딩 단독 거래 금지**(맥락 지표). 포지셔닝 축 입력 → PB04 페이드/PB03 회복 컨텍스트 | 불필요 | RESEARCH_CANDIDATE |
| 펀딩 극단 | 8h 펀딩 · 30일 z · cap/floor 도달 · 주기 전환(8h→1h) | 실무 밴드 +0.01~0.05% 롱 과열·−0.01~−0.03% 숏 과밀·|0.1%| 초과 = 스트레스(P3) · **고펀딩을 필터로 차단하면 성과 악화**(P3 백테스트, 역추세 단독 승률 53.8%) · cap 도달 = 주기 1h 전환 | 사이즈 축소 레짐(§23-1 BIS carry) + 반전 가설은 실험군 | 불필요 | RESEARCH_CANDIDATE |
| 청산 캐스케이드 | 분당 청산 USDT·OI Δ%·호가 깊이·스프레드 | 10/10 실측: 20:50→21:15 UTC 1분 $3.21B, 깊이 −98%, 스프레드 1,321배, OI −25%; 선행 = 테이커 흐름 분산 압축(§23-1) · **절대 금액 상수 금지**(출처별 $9.89B~$40B) | SHOCK 레짐: 추가 0, 보호 관통·마진 재평가, 회복은 PB03 후보 | 불필요 | RESEARCH_CANDIDATE |
| 정산·만기·세션 | 정산 00/08/16 UTC(5종 8h, 라이브 확인) · 미 개장 · CME 갭 · 주말 | 정산 직전 보유 = 펀딩 부과(정산은 창이 아니라 비용식·체크포인트 누적에만 반영, D-30) · 이벤트 전 트레일 확대(P3)는 no-retreat 위반이라 삭제 | 홀딩 창·롤오버 정책 | 불필요 | EXTERNAL_SPEC + POLICY(홀딩 창) |
| CPI/FOMC | §18-2 공통 | 변동성 급증만 합의, 방향 상충 | 레드폴더 15분 전 + BE 미도달 = 플랫(P3 공통) = RESEARCH_CANDIDATE(`runtime_allowed=false`). 트레일 확대는 삭제 | 불필요 | CONTRACT(z·블랙아웃) + RESEARCH_CANDIDATE(방향) |

### §18-3. PB06 · 이벤트 드리프트 (§5 플레이북 문법 · 세 시장 공통 계약, 값은 시장 어댑터)
**가설:** 예정 발표(미 거시)나 비예정 사건(크립토 공지·뉴스·해킹·규제)이 컨센서스와 크게 어긋나면(|z| 큼) 가격은 발표 후 일정 지평 동안 같은 방향으로 이동(드리프트)하거나, 첫 반응이 과하면 되돌린다. 어느 쪽인지는 지표·시장·|z| 구간별 실증(§18-2)이 정하며 "호재면 오른다"를 법칙으로 두지 않는다.
**셋업:** ① 사건이 `available_at`에 도착 ② §18-0 조회표가 방향·강도 ≥ 2 ③ 대상군(심볼·BTC/ETH 베타)이 유동성·자료 적격 ④ 블랙아웃 창 밖(또는 창 종료 직후).
**시나리오:** 앵커 = 발표 직전 기준가(prior_close 또는 발표 시각 mid) · 허용 구역 = 첫 확정봉(5m/15m, 시장별) 범위 · 무효화 I = 첫 확정봉의 반대편 극점 − 버퍼 · 목표 T = §18-2 드리프트 분위(p50 이동 폭) 또는 다음 구조 장애물 · 지평 = INTRADAY/DAYS(이벤트 종류별).
**1차:** `EVENT → 첫 확정봉이 방향쪽 ACCEPT`(종가가 앵커 밖·방향 일치) → 진입 의도. 발표 직후 첫 틱 추격 금지(알고 프론트런 구간). 거시 이벤트는 방향 효과가 상충(§23-1)하므로 **변동성 레짐 스위치가 기본, 방향 진입은 가설·실험군**.
**2차:** 발표 후 첫 되돌림이 앵커(또는 첫 봉 중간)에서 RETEST_HOLD 될 때만. 되돌림 없이 확장하면 2차 없음(추격 금지).
**불타기:** 없음(이벤트 지평이 짧다). DAYS 지평(예: ETF 흐름·규제)만 PB01 재개 부품 재사용.
**관리:** 구조 트레일(§6) · 반대 봉 확정(앵커 재이탈) = 논지 사망 → EXIT · 지평 만료 = 재평가(TARGET_REACHED와 동일 비교) · 다음 사건 도착 = 컨텍스트 재판정.
**재진입·역전:** 첫 봉이 반대 방향 수용이면 같은 사건으로 반대 캠페인 가능(새 시나리오·새 승인). 같은 사건 재사용 금지.
**금지:** 발표 전 방향 베팅(블랙아웃) · 컨센서스 사후 갱신본 사용 · LLM이 수치 지표를 해석 · 강도 1 사건으로 진입 · 대상군 밖 종목 매수("변동성 높은 종목 매수"는 §18-2에서 실증된 대상군 규칙으로만).
**검증:** 사건 종류 × |z| 구간 × 지평별 비용 후 순수익 분포·드리프트 vs 반전 비율·발표 후 슬리피지, 무포지션·블랙아웃만 정책 대비. 표본 = 사건 수(스캔 횟수 아님).
**값(§12 PARAM):** 확정봉 TF(5m/15m), 블랙아웃 N, 대상군 매핑(BTC/ETH 베타·해당 심볼), 정산·미 세션 경계.

---

## §19. LLM 배치 계약 (시장 해석 상주 금지)

> **2026-09-27 대표님**: 상주는 **분류기만** — Ollaya(생성 없음, enum·점수·예/아니오 + 확률, 메모리 작음)가 텍스트 사건 도착 시 분류한다. Ollama(생성형)는 컴퓨터 부하가 없을 때만 공시·뉴스의 인용·근거를 배치로 붙인다. 위험·미장·BTC 상황 브리핑은 규칙 계산 수치를 템플릿 자연어로 쓴다(LLM 없음). 아래 호출 조건·스키마·권한·기록·폴백 계약은 두 경로 모두에 그대로 적용한다. 실행 = PLAN I38-d.

| 항목 | 계약 |
|---|---|
| 호출 조건 | **텍스트 사건 도착 시에만**: 크립토 뉴스 헤드라인+본문, 거래소·프로토콜 공지(상장/상폐·유지보수·업그레이드·언락), 규제 발표문, 거시 성명문(FOMC 성명·의사록). 주기적 상주·"시장 해석" 호출·가격/지표 해석 호출 = 금지. |
| 입력 | `{source_id, instrument_ids, published_at, received_at, available_at, text(원문), text_hash, market}` — 가격·포지션·계좌를 넣지 않는다(LLM은 포지션을 모른다). |
| 출력 스키마(엄격) | **본체 `EventClassificationV1`(10필드, 순서 고정 = 근거→추론→결론)**: `evidence_quotes[≤3]`(원문 인용, 문자열 대조) → `reasoning`(≤400자 자유 서술, 감사용·판정 미소비) → `event_kind ∈ {LISTING, DELISTING, HACK_EXPLOIT, REGULATORY, ETF_FLOW, PROTOCOL_UPGRADE, TOKEN_UNLOCK, EXCHANGE_NOTICE, MACRO_STATEMENT, PARTNERSHIP, OTHER}` · `direction ∈ {POSITIVE, NEGATIVE, MIXED, UNCLEAR}`(위험자산/해당 심볼 기준) · `magnitude ∈ {0,1,2,3}`(0 = 촉매 없음) · `risk ∈ {UNKNOWN, LOW, MEDIUM, HIGH, CRITICAL}`(CRITICAL = 상폐·해킹·거래소 출금 중단·디페그 등 보유 재고의 즉시 위험) · `horizon ∈ {INTRADAY, DAYS, WEEKS, UNKNOWN}` · `affected ⊆ 입력 instrument_ids` · `confidence ∈ [0,1]` · `policy_tone ∈ {HAWKISH, NEUTRAL, DOVISH, NOT_STATED}`(MACRO_STATEMENT 외에는 NOT_STATED). **봉투 `ClassificationEnvelopeV1`**(메타, 별도): `classification`(본체 또는 null) · `validation_status ∈ {VALID, FALLBACK}` · `fallback_reason ∈ {TIMEOUT, SCHEMA_INVALID, ENUM_INVALID, QUOTE_MISMATCH, LOW_CONFIDENCE, STALE_INPUT, NOT_CALLED}` · `model` · `prompt_version` · `input_hash` · `generated_at` · `available_at` · `expires_at`. 스키마 밖 필드·새 enum = 거부. |
| 검증 | JSON Schema 강제(Ollama `format`) + enum 검사 + `evidence_quotes`가 원문에 실제로 존재하는지 문자열 대조 + `confidence < c_min`(§12) → 무효. 무효·타임아웃(§12 `llm.timeout_s`)·미호출 = **결정적 폴백 1경로**: 봉투 `validation_status=FALLBACK` + `fallback_reason` 기록, `classification=null`(부분 값을 채우지 않는다) → 소비자는 `UNKNOWN`으로 읽고 신규 위험 증가 금지·기존 보호 유지·사람 알림. 폴백 봉투도 스키마를 통과한다(strict schema 위반 없음). |
| 권한 | 제안만. 최종 행동은 §18-1 조회표 → 플레이북 → 리스크 승인. `risk=CRITICAL`은 **위험 축소 후보**(REDUCE/EXIT 검토)를 만들 뿐 자동 전량 청산이 아니다(대표님 KILL_FLATTEN과 구분, RISK-00). 보호선 후퇴·무효화 취소는 어떤 출력으로도 불가(현행 `position/llm.py:199` no-retreat 소비 유지). |
| 기록 | durable outbox: 입력 해시·출력·모델·프롬프트 버전·지연·검증 결과·폴백 여부. 리플레이는 저장된 출력을 재사용(재호출 금지 = 룩어헤드 차단). |
| 평가 | 분류 정확도(사람 라벨 표본) · 폴백률 · 지연 p95 · 잘못된 CRITICAL 비율. 임계는 §12. |
| 현행 코드 | `position/llm.py`(clamp·fallback, 라이브 배선 0 — §13 T25) · `market_data/news_severity.py`(결정적 심각도) · `market_data/macro_calendar.py`·`event_window.py`(달력·창) → 재사용. |

**§19-1. 쓰는 자리 3곳(크립토, `research_us_llm.md` §3 구조 차용)** — A. 거래소·프로토콜 공지 분류(상장/상폐·유지보수·업그레이드·언락·규제 조치) B. 뉴스 촉매 유효성(해킹·규제·ETF·기관 흐름 헤드라인, `catalyst_strength ∈ {none,weak,moderate,strong}`) C. 거시 성명문 톤(FOMC 성명·의사록 — 수치가 없는 문장만, `tone ∈ {hawkish,neutral,dovish,not_stated}`). 그 밖(수치 지표·펀딩/OI 해석·진입가·손절·사이즈·최종 집행·멀티스텝 루프·백테스트 성과 인용)은 **금지**.
**§19-2. 계약 불변식(코드로 강제)** — ① strict JSON Schema + enum, JSON mode 단독 금지, `parallel_tool_calls:false` ② 본체 스키마 평탄(≤10필드)·재귀 금지, 메타는 봉투로 분리 ③ **필드 순서 = `evidence_quotes[] → reasoning → 결론 enum들 → confidence`**(결론 선행 = 사후합리화; `reasoning`은 "자유 서술 후 제약 객체" 합의점(§23 C8)이며 판정은 enum만 소비) ④ refusal·파싱 실패·confidence 미달·stale 입력 → **정적 폴백 1경로 + `unknown` 명시 기록** ⑤ 입력에 판단 시각 이후 데이터 금지, 오프라인 평가는 모델 컷오프 이후 구간만 ⑥ enum·confidence 분포 상시 로깅(분포 이동 = 모델 열화 신호) ⑦ 호출 = 파이프라인당 1회, 재시도 = 검증 오류 피드백 1회(97%^10 = 74%) ⑧ 타임아웃 A/C 8초·B 5초(§12) ⑨ 티커·코인명 익명화 + 수치 사실만(Glasserman·Lin) ⑩ 두 프로젝트가 같은 Ollama(`OLLAMA_MAX_LOADED_MODELS=1`)를 쓰므로 호출 큐·타임아웃은 공유 자원 계약.
**§19-3. Projection 계약(본체 → 소비자; 1:1 파생 불가한 값은 본체 필드로 승격했다)** — `CatalystProjectionV1`(뉴스 촉매 소비자): 입력 = 봉투 · 규칙 = `validation_status≠VALID → none`, 아니면 `magnitude 0→none, 1→weak, 2→moderate, 3→strong` · 소비자 = PB06-NEWS 셋업·§18 조회표. `MacroToneProjectionV1`(거시 성명문 소비자): 입력 = 봉투 · 규칙 = `event_kind≠MACRO_STATEMENT 또는 FALLBACK → NOT_STATED`, 아니면 `policy_tone` 그대로(정책 톤과 시장 방향 `direction`은 서로 파생하지 않는 별개 필드) · 소비자 = §18-2 거시 표 국면 플래그 보조. projection은 새 정보를 만들지 않으며 본체와 같은 `input_hash`를 인용한다.

---

## §20. 포지션 관리 우선순위 결정표 (모든 경우 × 행동, LLM 없음)

v3.1부터 정본은 §6 MGMT(v3.1 §F-3 결정 목록·§F-4 T 매트릭스)다. 이 절은 참조 보존용 stub이며 결정 행을 따로 두지 않는다. 화면용 파생 표는 `scripts/viz/build_cryptoplan.py`가 §6 MGMT-01·02에서 생성한다(D08-b, 수기 편집 금지. 생성기 수정은 0% 게이트 열린 항목).

### §20-0. 축
→ §6 MGMT-00 입력 축(thesis health 4층 × T 사건 × 정렬 × 빌드 + 보조 입력). 구 `손익 위치 … proof_r` 축은 삭제한다(ratchet은 구조 사건만, MGMT-05).

### §20-1. 판정 순서(불변)와 기본 행
→ §6 MGMT-01 우선순위 문자열과 R0~R19. 기본 행 = R19 HOLD. 지원하지 않는 조합 = R10 `UNKNOWN_UNSUPPORTED`(증가만 차단, 보호·감축 계속). 구 기본 행(WAIT)은 삭제한다.

### §20-2. 매트릭스 (플레이북 공통 · 예외는 §20-3)
→ §6 MGMT-01 R0~R19 + MGMT-02 T 사건 × 정렬 매트릭스. 구 헤지 행(T22)은 D-27(심볼당 one-way)에 따라 R08로 이관한다.

### §20-3. 플레이북별 예외
→ 카드 변형별 논지·BUILD 차이 = §5 D-2 짝 발화 표·E-1 단계표, 이벤트 창 = §6 MGMT-07. 별도 예외 표는 두지 않는다.

### §20-4. 현행 코드와의 차이(요약 — §14-0에서 상세)
→ §14. v3.1 대응: 1R 자동 BE → 구조 ratchet(MGMT-05) · R 도달 불타기 → 레벨 사건 PYRAMID(MGMT-03) · TP1 고정 비율 → T TACTICAL resting(MGMT-02) · 계좌 킬 폐지(D-8).

### §20-5. 대표님 원칙 → 매트릭스 행 (검수용 대조)
| 대표님 문장 | 정답지 규칙 | 매트릭스 행 / 절 |
|---|---|---|
| "하락을 한다? 지지선 닿을때까지 기다리거나 반등신호 오면 매수" | 하락 중 추격 금지. 셋업 = 지지 구역 접근(SC-SB) · 트리거 = TESTING→HELD 또는 스윕 뒤 BREAK_FAIL(스프링) 확인 뒤 post-only 단계 주문 | §5 PB-CORE SC-SB · §5 E-1 단계표 · §6 MGMT-01 R16 |
| "돌파매수라던가 지지선 매수하면 미친듯한 하락을 맞이하지 않을거" | 진입 = 사건 확인(BROKEN_PROV→ACCEPT / TESTING→HELD), 논지선 I와 비상선 E 명시 | §5 공통 트리거 문법 · §5 E-2 · A2·A5 |
| "진입할때 무효화 조건을 둘거아니야" | 무효화(= 짝 발화) 없는 카드는 생성 불가(`INCOMPLETE_PROFILE`, 불변식 `\|entry − E\| > \|entry − I\| + tick`) | §12 실행 가능 프로필 · A16 · §6 MGMT-01 R5 |
| "손절라인 매우 정교하게, 먼지같은 휩쏘에 털리지 않게" | 논지 사망 = sTF 확정 종가 2봉(BEYOND #1 + #2) ∨ RETEST_REJECT, 윅 1개로 발화 안 함. 실시간 선 E_rt = I − 0.5·A_pin(스윕 저점 포함)으로 급락만 보호 | §6 MGMT-05 보호 2선 · MGMT-01 R2·R5·R6·R9 · §5 D-2 · A19 |
| "하락추세면 분할로 모아간다거나 일정 범위 이상 떨어지면 손절" | BUILD = 사전 등록 단계(SCOUT 40 → CONFIRMATION 35 → CONVICTION 25)만, 미체결 예산 이월 금지 · 논지선 I 이탈 = EXIT(증가 취소 선행) | §6 MGMT-03 BUILD · MGMT-01 R16·R5·R6 |
| "상승중이면 돌파매수하고 지지선에서 2차매수" | SC-RB 1차(BROKEN_PROV→ACCEPT) · 2차 = T ACCEPT 뒤 뒤집힌 구역 PYRAMID ①(RETEST_HOLD 종가 확정) 또는 PULLBACK_RESUME PYRAMID ② | §5 PB-CORE SC-RB · §6 MGMT-02 ACCEPT·리테스트 행 · MGMT-01 R15 · MGMT-03 |
| "무효화조건뜨면 2차매수는 보류하거나 관망하거나 손절" | 트리거·무효화 동시 = 무효화 우선(T11) · 앵커 RISK·약화 = 증가 취소·HOLD · 짝 발화 = EXIT | §6 MGMT-01 R9·R18(보류·관망) · R5·R6(손절) |
| "무조건 아무거나 오래 홀딩 반대" | HOLD_CHECKPOINT(지평·비용 예산·BREAK_VOID·CRITICAL 이벤트 → HOLD/REDUCE/EXIT 결정적 판정) · T 사건마다 TACTICAL 실현 · 상위 TF 반대 구조 확정 = 러너 0(D-38) | §6 MGMT-07 HOLD_CHECKPOINT · MGMT-01 R12·R7 · MGMT-02 |
| "시드 팍팍 들어가고 2차진입 팍팍" | 사이징 = `R0_plan ÷ u(P)`. **일손실·heat·cluster의 고정 계좌 상한은 쓰지 않는다.** 가용 자본·증거금·청산 가능성·유동성 용량·보호 정합이 정하는 실행 가능 수량 제한과 PYRAMID 합산 재승인(`R_filled ≤ R0_plan`)은 유지 | D-8 · §8 RISK-00·03·04 · §6 MGMT-03 |
| "일에 시드의 10퍼씩만 먹어도 년에 몇천퍼" | M3 = 일 기하평균 하한 10% 판정식 그대로 | D-1 |

---

## §21. 크립토 밖 컨텍스트(미 거시·지수)와 거래소 규격

> D-9: 이 정본은 크립토만 다룬다. 국장·미장 주식 매매는 여기 없다(각 프로젝트 소관). 여기 남는 것은 **크립토 가격에 영향을 주는 외부 컨텍스트**(미 거시 지표·지수·달러·금리·미 세션)와 **Binance 규격**뿐이다.

### §21-1. 시간표(KST) · 이벤트 동시성
| 시각(KST) | 크립토 | 외부 사건 | 처리 |
|---|---|---|---|
| 00:00 / 08:00 / 16:00 UTC(09/17/01 KST) | 펀딩 정산(5종 8h, cap 도달 시 1h 전환) | — | 정산 직전 보유 = 펀딩 부과. 창이 아니라 비용식·체크포인트 누적에만 반영(D-30) |
| 21:30(22:30 겨울) | 24h | 미 CPI·NFP·GDP(08:30 ET) | CPI·NFP = 창 −5/+15분 위험 증가 0(D-30), 변동성 레짐. GDP는 초기 창 집합에서 제외 |
| 22:30(23:30) | 24h | 미 정규장 개장(09:30 ET) | 세션 변동성 창(B7·B8) |
| 03:00(04:00) | 24h | FOMC(14:00 ET) | 창 −15/+30분 위험 증가 0(D-30). 트레일 확대는 no-retreat 위반이라 삭제 |
| 05:00(06:00) | 24h | 미 마감(16:00 ET), CME 선물 갭 | CME 갭 회귀 가설(§23-5) |
| 토·일 | 24h(유동성 저하) | CME 휴장 | 주말 레짐(사이즈·스프레드) |
(서머타임 = 3월 둘째 일요일~11월 첫째 일요일. 값은 §12 PARAM 달력 계약.)

### §21-2. 미 거시·지수 상관 (컨텍스트 축, 방향 신호 아님)
근거(`research_us_llm.md` §1-D): BTC–주식 롤링 상관 2018 0.13 → 2022 0.87 → 2024 0.76(P2) · Dow 통제 후 NASDAQ 베타 무의미 → BTC = **광의 시장 베타**(QQQ 헤지 설계 금지, Chicago Fed WP 2026-16 P1) · CPI·Fed 발표가 BTC–주식 동조를 장기 horizon에서 증폭(P2) · 긴축 서프라이즈 = 크립토 리스크 축소 트리거(P1 초록). → **상관 0.7~0.9 구간에서는 미 지수 급변을 크립토 SHOCK 레짐 입력으로**(값 = 정책). 기존 `market_data/market_view.py`(BTC bias·RS)·`macro_alignment.py`·`risk_score.py`(soft prior)가 이 축의 현행 코드다.

### §21-3. 거래소 규격
**크립토(Binance USDⓈ-M, `research_crypto_practice.md` §3 — 전부 공식 문서·라이브 exchangeInfo/premiumIndex/fundingInfo, P1)**
| 항목 | 값 | 함정 |
|---|---|---|
| 펀딩 공식(2025-09-18) | `F = [avg Premium Index + clamp(interest − P, ±0.05%)] / (8/N)` · 이자율 0.01%/8h(**BNBUSDT 0%**) · 평균은 최근 가중(1분 5,760샘플) | clamp는 `interest − P` 항에만 |
| 펀딩 주기·정산 | 5종 모두 8h(00/08/16 UTC) · cap/floor 도달 시 **1h 전환**, ≤0.025% 16회 연속이면 4h 복귀 | 주기는 상수가 아님(라이브 782종: 4h 466·8h 311) |
| cap/floor | BTC·ETH ±0.30% · SOL·XRP·BNB ±0.375%(per 8h) = 0.75×MMR | 구 ±0.75% 폐기 |
| 펀딩 금액 | `Nominal(mark×size) × rate`, 트레이더 간 직접 이전(수수료 아님) | 레버리지 배수 아님 |
| Mark | `median(Price1, Price2, Contract)` · Price2 = index + MA(**30초** basis, 2025-09-18) · 인덱스 15거래소 가중 | 1분 basis 구현은 구판 |
| **청산 트리거** | **mark price** · Margin Ratio = MM/Margin Balance 100% · `MM = Notional×MMR − cum` · isolated면 TMM=UPNL=0 | **API `workingType` 기본 = CONTRACT_PRICE**(S1 함정) · cum 누락 = MM 과대 |
| 브래킷(tier1) | BTC·ETH 0~300k MMR 0.40% 101~150x · SOL 0~50k / XRP 0~40k / BNB **0~10k** 0.50% | BNB tier1 cap 매우 작음 |
| v3 MMR 모형 `mmr_table.v1` | BTC 0.004 · ETH 0.005 · SOL 0.010 · XRP 0.006 · **BNB 0.010** · cum 0 · 단일 티어(provenance C_MODELLED, 버전된 정적 config, `venue_bracket.py` `_MEASURED_MMR_BY_SYMBOL`·`_CONSERVATIVE_FALLBACK_MMR` 0.01). 모든 심볼이 위 tier1 값 이상이라 보수적이다. 심볼 명목 > `venue.max_notional_usdt` → DENY | leverageBracket은 SIGNED endpoint라 조회 0. 실측값이 아니라 모형값 |
| liquidationFee | 1.25%(SOL 1.50%) | 심볼별 |
| MIN_NOTIONAL | **BTC 50 · ETH 20** USDT(라이브) | "전부 5" 아님 |
| 청산 절차·ADL | 미체결 취소 → IOC 1회 → 잔량 보험기금 → ADL(`ranking = PNL% × 유효레버리지`, 파산가 체결·수수료 0) | **수익 크고 고레버리지일수록 먼저 잘림** = 수익 반납 방지의 구조적 근거 |
| 모드·주문 | One-way 기본, Hedge는 `reduceOnly` 전송 불가(positionSide 반대 주문) · `closePosition`은 quantity 동시 불가 · 타입 7종·TIF `GTC/IOC/FOK/GTX(post-only)/GTD(≥600초)` | §7 양방향 장부 설계 입력 |

## §22. 애매한 계약 규약 확립 목록 (하나씩 계약/정책/가설로 못 박는다)

| # | 애매했던 것 | 확립(계약/정책/가설) | 값·출처 | 코드 |
|---|---|---|---|---|
| A1 | "RR 게이트"가 진입을 막는가 | **계약**: 진입 판정 = 순보상 > 0 ∧ 엣지 LCB(§10) — RR 다이얼은 비교 기준선 | §14-0 | `risk/models.py:78-85` |
| A2 | 확증 개수 규칙 | **계약**: 플레이북이 선언한 논리 절 전부 충족만. 전역 개수 규칙 없음 | §5 PB-CORE | `strategies/confluence.py:173` |
| A3 | 본전 이동 시점 | **정책 버전 2개**: 핵심 = 구조 보호선(§6), 비교군 = 1.0R BE(현행). 실험 §10 | D-2 | `position/soft_facts.py:123` |
| A4 | 불타기 조건 | **계약**: 재개 확증(확정 LH/HL 돌파) 사건 소비 + 합산 위험 재승인. 비교군 = R 도달+리트레이스 | MGMT-02 | `position/adds.py` |
| A5 | 2차 진입 좌표 | **계약**: 실구조 앵커만(B·C). 산술 rung은 구조 부재 시 `없음` | T08 | `ladder.py:243` |
| A6 | 전략↔도면 소유권 | **계약**: 플레이북 1:N 템플릿, 실현 시나리오 1 = 템플릿 1 | D-4 | `strategies/registry.py` |
| A7 | 스캘핑의 자리 | **정책**: 주력 로스터 제외(연구·부품만). 강등 = 재기동 승인 | D-3 | manifest state |
| A8 | 계좌 자동 킬 | **정책(D-8·D-28)**: 계좌 자동 킬 폐지. 수동 kill 2종 = KILL_ENTRIES(신규 위험 0, 보유·보호 유지) / KILL_FLATTEN(+ 전 캠페인 reduce-only EXIT, 래치 유지). 텔레그램 /kill 기본 = KILL_FLATTEN. 입력 경로 1개(`operator_command`, RISK-00). 실거래 차단 유지 | D-8·D-28 | `storage/kill.py:148` |
| A9 | LLM 역할 | **계약(D-10)**: 텍스트 사건 분류만, 상주 금지, 결정적 폴백 | §19 | `position/llm.py` |
| A10 | 지표 발표 판단 | **계약**: 수치 조회표(§18), 발표 전 컨센서스만 | §18 | 신규 |
| A11 | 목표 도달 행동 | **계약**: TARGET_REACHED = 사건, HOLD/PARTIAL/TRAIL/EXIT 비교 | MGMT-04 | `position/payoff.py:1247` |
| A12 | 같은 봉 순서 모호 | **계약**: `ORDER_AMBIGUOUS` 기록 + STOP-first 보수 분기 | T10 | `execution/shadow.py:554` |
| A13 | 수익 목표 숫자 | **계약(D-1)**: 측정 사다리 M3 = 일 기하평균 하한 10% | §0-2 | — |
| A15 | 성적표 분리 | **계약**: 주력·연구·전방 모의는 같은 성적표 금지, 시장별 분리 | §1·§21 | `research/learn/trials.py` |
| A16 | 데이터 결측 처리 | **계약**: 0·중립 세탁 금지, 소비자별 미적격, 보호는 차단 안 함 | COVER-01 | `strategies/requirements.py` |
| A17 | 재진입 | **계약**: 소비된 사건 재사용 금지, 새 트리거 필요, 쿨다운 없음 | T18 | `entry/lifecycle.py:165` |
| A18 | 부분청산 비율 | **정책**: 레이어 목적·노출 목표·비용에서; 50%/1R은 기준선 | MGMT-04 | `payoff.py:287` |
| A19 | 노이즈 버퍼 | **산식**: `max(틱, 앵커 불확실성, 변동성 기반)`; 현행 `max(왕복비용×3.03, ATR×0.5)`·U13 0.25/0.5 ATR 통일 | §12 | `payoff.py:238`·`structural_stop.py:89` |
| A20 | 이벤트 블랙아웃 | **정책(D-30)**: 예정 거시 발표만 창. CPI·NFP·PCE −5/+15분, FOMC −15/+30분. 창 안 위험 증가 0(걸린 증가 주문 취소), EXIT·EMERGENCY·REDUCE·TACTICAL·보호 조정은 정상. 펀딩 정산은 창이 아니다 | D-30 · §12 `event.window` | `market_data/event_window.py` |

---

## §23. 근거 대장 (외부 조사 2026-09-16) — 판정: 계약 / 정책 / 가설 / 기각

> 원문 = `docs/research/2026-09-16-target-v2-research/research_academic.md`(77건·URL 115, 초록 직접 확인 10건, SSRN·ScienceDirect 403) · `research_crypto_practice.md` · `research_kr.md` · `research_us_llm.md`. 등급 P1 동료심사·공식 / P2 워킹페이퍼·저명 실무서 / P3 실무자 / P4 익명. **수치는 원문 재확인 전까지 확정 파라미터가 아니다**(§12 evidence_status).

### §23-1. 학술 (research_academic.md, #번호 = 그 파일 항목)
| 절 | 항목 | 근거 | 판정 | 정답지 반영 |
|---|---|---|---|---|
| §8 사이징 | 드로다운 확률 제약 Kelly `max E[log(1+f·r)] s.t. P(DD≥D)≤ε` — 볼록, 같은 DD에서 fractional Kelly보다 우수 | Busseti·Ryu·Boyd arXiv:1603.06183 (P1, 초록) [#20] | **연구 후보(RESEARCH_CANDIDATE)** | 계좌 킬의 대체가 아니라 §8 사이징 목적함수 실험군. 운용 계약 승격은 §10 실험 후 |
| §8 | 고점 쿠션 비례 노출 `w ∝ (D_max − D_t)` | [#25] P2 | 연구 후보 | 운용 계약 아님(D-8은 자동 계좌 축소도 두지 않는다). 실험군으로만 |
| §8 | 변동성 타게팅 `notional = target_vol/σ̂ × equity` | [#26] P1 | 연구 후보(R06) | 사이징 기본식은 RISK-00 `R0_plan ÷ u(P)` 하나다. 변동성 타게팅은 R06 비교군 |
| §8 | 추정오차 축소 `f = k(N,σ̂)·f_Kelly`, 풀 Kelly 금지·fractional ≤ 0.5 | [#22-24] | 연구 후보 | EVID-04 통과 전 크기에 확률 사용 금지(I14). RISK-02 "미측정 셀에 검증 크기 금지"와 정합 |
| §5 PB01 | 눌림 진입 학술 실증 **없음**; "buy the dip" 196변형 Sharpe −0.20 vs 추세추종 | AQR 2025·EFM 2024 (P2, 스니펫) | **가설 강등** | PB01 = 추세 정렬 필터(HTF 구조 유지) 필수 + 실험군. 대표님 "지지선 매수" 철학과 충돌 아님(추세 안 눌림만) |
| §5 PB03 | 스톱 클러스터 = 라운드넘버 바로 너머, 익절 = 라운드넘버 | Osler 2003 JF 9,655 실주문 (P1) [#10-12] | 계약 | 스윕 셋업 = "레벨 너머 스톱 클러스터 추정 ∧ 재수용"; **보호선 라운드넘버 너머 배치 금지**(A19에 추가) |
| §5 PB02 | 돌파 봉 거래량 배수 c — 외부 "2배"는 P4 | [#19] | 가설 | c는 자체 데이터 추정(§12 미측정) |
| §5 PB04 | 대형 코인 = 모멘텀, 반전은 소형·저유동 | [#13-15] P1/P2 | 가설(다수설) | 외부 문헌 가설이며 이 시스템 실측이 아니다. **D-37: RANGE 출처 SB·RF는 주 카드 유지**, 절제 ⑱(부 카드)로 비교 |
| §6 관리 | 손절 정당화 = 레짐 자기상관 ρ>0; 랜덤워크에서 0/1 손절은 기대값 감소 | Kaminski·Lo (P1) [#29] | 계약 | 레인지(PB04)에서 타이트 스톱 금지, 무효화 = 구조 이탈로만 |
| §6 | 스톱·목표 갱신 = MFE/MAE·도달시간 분포(자체 원장), 부분익절 기본 off·켜면 ≥50% | [#34-36] | 정책 | MGMT-04 후보 비교의 입력 |
| §6 | BE 이동·피라미딩 기대값 학술 근거 **미발견** | (A)2·3 | 미확인 | D-2 비교군 실험으로만 판정 |
| §9 집행 | `Δp ≈ β·OFI/depth`(깊이 반비례), 충격 ≈ `σ(Q/V)^½` | Cont·Kukanov·Stoikov 2014 (P1) [#47-48] | 계약 | 슬리피지 예측·분할 집행 판정·스윕 확인 정량화 |
| §9 | `TP_min > 2·taker + eff_spread + slippage + funding×hold` — 실효 스프레드는 자체 로그 | [#49-52] | 계약 | `structural_target.py` 비용 하한과 통일 |
| §9 | 정시·15/30/45분 경계 직후 1분 비용 급증 | [#41] | 정책 | 현행 `entry/watcher.py` 10초 쿨오프 → 60초 후보(§12) |
| §10 검증 | M1 = DSR > 0.95(시도 수 N 기록) ∧ PBO < 0.5(CSCV) · MinTRL(왜도·첨도) · CPCV(purge+embargo) · 신규 채택 t > 3.0 · 비용 차감 + 롱/숏 분해 | Bailey·López de Prado; Harvey·Liu·Zhu RFS 2016; ESWA 2024 (P1) [#54-59] | **계약** | D-1 측정 사다리 수식 확정: M1 게이트 = DSR·PBO·t 세 조건, 관찰기간 = MinTRL |
| §4 레짐 | 표본 외 성과 상충(Sharpe −1.65 vs 0.83) | [#37-39] | 계약 | 레짐은 **사이즈 축소용**, 방향 신호 금지(STATE-02와 정합) |
| §18 이벤트 | `z=(actual−consensus)/σ`, 악재 반응 > 호재, 창 −10~+20분, 금리 −25bp ↔ 주가 +1% 앵커 | Andersen·Bollerslev·Diebold·Vega AER 2003; Bernanke·Kuttner (P1) [#61-62,67] | 계약 | §18-0 표준화·부호 규약·창 확정 |
| §18 | CPI/FOMC 크립토 **방향 효과 충돌**, 변동성·거래량 급증만 합의 | [#64-65] | **기각(방향)** | PB06-MACRO = 변동성 레짐 스위치 + 첫 확정봉 수용 **가설**만. 발표 전 방향 베팅 기각 |
| §18 | pre-FOMC drift 소멸 가능 | [#63] | 보류 | 채택 안 함 |
| §4 크립토 | 높은 carry(funding/basis)가 미래 급락 예측 | BIS WP 1087 (P1, 요약) [#45] | 가설 | 포지셔닝 축: funding/basis 확대 = 청산 위험 레짐 → 사이즈 축소 |
| §4 크립토 | 청산 캐스케이드 선행 = 테이커 주문흐름 분산 압축 + 레버리지(OI), 집단 지표 | arXiv:2607.27070 (P1, 초록) [#44] | 가설 | STATE-01 포지셔닝 축 후보(개별 예측기 아님) |
| §19 LLM | 헤드라인 적중 ~90%는 "거래 불가한 초기 반응" 기준; 익명화가 성과 개선; 언어적 확신 ≠ 확률 | Lopez-Lira·Tang; Glasserman·Lin; Alpha Illusion (P2) [#68-75] | 계약 | §19: 분류만·티커 익명화·얕은 스키마+enum·2단 변환·**백테스트에 LLM 사용 금지**(전진 섀도우만) |

### §23-2. 반증·미확인 (정답지에 남기는 빈칸)
눌림 재개 실증 없음 · 불타기/BE 수식 없음 · perp 실효 스프레드 자릿수 충돌(자체 측정) · 수축→확장 표준 문헌 URL 미수집 · "돌파 80% 실패"·"JSON 강제 열화"·"나이브 CV R²" 수치는 2차 주장이라 제외.

### §23-3. 미 거시·LLM (`research_us_llm.md`, 74건 중 크립토 컨텍스트·LLM 행만 채택 — 주식 매매 행은 D-9로 범위 밖)
| 절 | 항목 | 근거 | 판정 | 반영 |
|---|---|---|---|---|
| §18 | FOMC 행동 = f(실제−예상), 10bp → 5분 −46bp, 악재 2배 | P1 | 계약(크립토 계수 재추정) | PB06-MACRO |
| §18 | NFP 국면 스위치 없이는 부호 오류 | P1 | 계약 | 국면 플래그 |
| §18 | FOMC 전일 drift 소멸 가능 | P2 | 보류 | OFF |
| §19 | LLM 3자리·불변식 10 | P2 (#53-64) | 계약 | §19-1·§19-2 |
| §21-2 | BTC = 광의 시장 베타(상관 0.7~0.9, Dow 통제 후 NASDAQ 베타 무의미), 긴축 서프라이즈 = 리스크 축소 | P1/P2 | 정책 | SHOCK 입력 |
| §21-1 | MWCB −7/−13/−20% = 위험자산 전역 충격 | P1 | 정책 | SHOCK 레짐 |
범위 밖(원문 보존만): PDT 폐지·LULD·SSR·실적/8-K/PEAD·지수 편입·프리마켓 스캔 등 미장 주식 규칙 — `stockbot-v3` 소관.
### §23-4. 크립토 실전 (`research_crypto_practice.md`, 표 204행, 유튜브 자막 14편 직독, Binance 규격 61행)
| 절 | 항목 | 근거 | 판정 | 반영 |
|---|---|---|---|---|
| §5 | 사건 문법 12개념 8칸 번역 | P2/P3 자막 | 트리거 후보(가설) | §5 번역표 |
| §5 PB03 | 스윕 = 다중 레벨 관통 + 리클레임 종가 · FVG 유효성 = displacement 단일 판정 · Turtle Soup 조상 | P3/P2 | 계약(사건 정의) | SWEEP_RECLAIM 정의 강화 |
| §6 | 1R 미만 BE 금지(5출처 공통) · 부분익절 ≥2R · 트레일 3종 중 1 · 레인지 트레일 금지 · 타임스톱 · MFE 반납 20~40% 정상 | P3 | 항목별: 1R 미만 BE 금지 = **기각**(D-25·MGMT-02, 비교는 절제 ⑦ arm B) · 부분익절 ≥2R = **기각**(T1 TACTICAL, room_min_r 0.8~1.2) · 트레일 3종 중 1 = 채택(k_trail 구조 트레일) · 레인지 트레일 금지 = R07 잔여 절제 ⑲(M1 전 기본값 = MGMT-05 적용) · 타임스톱 = 채택(HOLD_CHECKPOINT) · MFE 반납 20~40% = 규칙 기각, 지표 채택 | MGMT-05·MGMT-07 |
| §8 | 터틀 유닛·½N 불타기·4유닛·상관 6유닛·만재 총리스크 고정 · DCA 1거래 | P2/P3 | 정책(비교군) | MGMT-07·RISK-04 |
| §21-3 | Binance 펀딩 공식·주기 전환·cap/floor·mark 30초 basis·청산 mark·`workingType` 기본 CONTRACT_PRICE·MIN_NOTIONAL BTC 50/ETH 20·ADL 랭킹·Hedge reduceOnly 불가 | **P1** | **계약** | §21-3 · §9 EXEC-04 · §7 양방향 |
| §18 | 펀딩×OI 4사분면·고펀딩 필터 차단 시 성과 악화·캐스케이드 10/10 미시구조 | P2/P3 | 가설 | §18-2 크립토 표, 절대 청산금액 상수 금지 |
| §21-3 | CORE 5종 = 상관 1그룹 | 터틀+프랍펌 | 정책(측정만) | 동시 진입 캡 아님: `cluster_limit.enabled=false`(D-8 A군, 측정·표시만). 합산은 증거금·청산 feasibility로만 검사(RISK-00) |
미수집: X 직접 채널(쿠키) · 청산가 대수식 본문(이미지) · CVD/taker 임계값 · 청산 시간대 군집 통계. 충돌 16건은 원문 §4-B(양쪽 보존).
