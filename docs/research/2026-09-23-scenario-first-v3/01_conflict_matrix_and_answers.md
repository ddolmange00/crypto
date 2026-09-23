---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, scenario-first, conflict-matrix, gpt-review]
---

# 01 · 충돌 행렬 · 누락 계약 · 복잡도 감사 · GPT 질문 12개 답

> 대상: `STRATEGY.md` v2(2026-09-16) · `gpt/CRYPTO_FINAL_DESIGN_VNEXT.md`(GPT 09-23) · `gpt/SCENARIO_FIRST_MASTER_SPEC.md`(GPT 09-22) · `01_flow_V3/04_scenario/Goal.md` · `docs/research/2026-09-15-설계-아이디어-*.md` · `GPTfeedback/*` · 스톡봇 `STRATEGY.md`. 조사 = research/research-lead(opus) 2건 + lead 대조. 판정의 정본 반영 = `STRATEGY.md` v3 §0-2 D-13~D-21.
> 약어: ST = STRATEGY v2 · SF = SCENARIO_FIRST_MASTER_SPEC · VN = VNEXT · SG = 04_scenario/Goal · I15 = 09-15 리플레이·수익·전략 아이디어 · G16 = GPTfeedback/0916_position_management_cross_playbook · E14 = session_20260914_entry_structure_pipeline · GU = DESIGN_GROUND_UP · CP = research_crypto_practice.

## A. 대표님 구상 vs 기존 설계 — 충돌 행렬 18건과 v3 판정

| # | 쟁점 | 기존 문서들 | v3 판정(근거) |
|---|---|---|---|
| C-1 | 권위 순서 | `AGENTS.md` §6(PHASE → 01_flow_V3/PLAN) ↔ ST D-5(루트 STRATEGY) ↔ VN:1557(SPEC 승격) ↔ VN:7(권한 불변) | **STRATEGY → PLAN**(D-5 v3). PHASE·01_flow_V3는 Arm A 운용 문서 |
| C-2 | 시나리오의 주인 | SG:28,136-137(전략 = 도면, 1:1 전단사) ↔ ST D-4(플레이북 1:N) ↔ SF:21·VN:76(시나리오 먼저, 전략 = 도구) ↔ I15:884(주인 = 구간) | **레벨(구간)**. 카드 1 = 레벨·방향·분기·정책 1(D-4 v3). SG는 역사 |
| C-3 | TF 역할 | ST:185(구조 4H/1H·셋업 15m·트리거 5m) ↔ G16:34(4H = 시나리오, 1H = 기회 지도) ↔ SF:151-155(1H = 방향·전환) ↔ 대표님(1H = 시나리오 수립, 월·주·일 = 지도) | **지도 MO1/W1/D1 · 흐름 4H · 시나리오 TF 4H+1H · 발화 15m/5m/1m**(D-14). 관리 TF = 시나리오 TF |
| C-4 | 확인 개수 | ST:305·1645(전역 규칙 없음) ↔ SG:702(필수2+보조1) ↔ E14:188(3중 2) | 전역 규칙 없음 유지. 레시피별 논리 절 + 증거 점수 |
| C-5 | 상위 추세로 신규 차단 | E14:172-173(차단) ↔ ST:255 STATE-04·GU:528(폐기안)·SP:319-320 | **차단 안 함**. 정렬 태그가 목표·러너·배수만 조정(D-16) |
| C-6 | 무효화 후 즉시 반대 전환 | E14:189-190·PB:84(즉시 전환·연속 러너) ↔ I15:680-691(스위칭 기각)·ST:1573·MG:38-39 | **새 캠페인만**(MGMT-06). 같은 자리 역전 금지 |
| C-7 | RR/여지 게이트 | SG:367·SR:305-306(RR_floor 거부) ↔ ST:1644 A1(RR 거부권 박탈)·GU:532 | **여지 게이트 = 카드 생성 조건**(D-17). A1(진입 후보의 사후 RR 필터)은 그대로 — 두 규칙은 층이 다르다 |
| C-8 | 손절 멀면 보류 | 현행 U13 K=3.0 → DEFER(ST:885) ↔ GU:531(거리는 사이즈 입력) | v3: 손절 = 시나리오 TF 무효가. 거리는 수량 입력(RISK-00). 3 ATR(트리거 TF) 도달 한계 폐기 |
| C-9 | 확인 후 진입 vs 즉시 | I15:657-667(피벗 확정 지연으로 확인 후 진입 산술 불가) ↔ ST:329(한 틱 터치 금지)·GU:530 | 해법 = **미리 그려둔 구역 + 1m/5m 타이밍 사건 + 구역 안 지정가**(SC-CORE SCOUT). 확정은 CONFIRMATION 단계에서 |
| C-10 | 추가 진입의 성격 | SF:81-89(증거 늘 때만) ↔ ST:1568·1594(하락 분할 BUILD, 손실 중 허용)·I15:497(평단 낮추는 2차) | **손실 중 추가 0, 사전 등록 실구조(B·C)에서만 단계 진입, 총위험 1R 불변**(D-18). 대표님 09-16 "하락추세면 분할로 모아간다"는 = 단계 진입(SCOUT→CONFIRMATION)이지 물타기가 아니다 |
| C-11 | BE 시점 | 현행 1.0R(ST:891) ↔ D-2 구조 보호선 ↔ CP:87(1.5R)·CP:90(1R 금지) | 구조 우선, 폴백 0.75R `# unverified`(MGMT-05). 1.0R BE는 비교군 |
| C-12 | 불타기 트리거 | 현행 R 도달 + 되돌림 밴드(ST:889) ↔ MGMT-02 확정 LH 돌파(ST:425) | **레벨 사건 2종**(돌파→수용→리테스트 / 눌림 재개). R 도달은 비교군(D-2) |
| C-13 | 불타기 계획 소유 | SG:444-484(04 AddSpec) ↔ SG:638(08 소유) | 캠페인(관리 카드)이 소유, 레시피는 사건 공급자(PB-CORE) |
| C-14 | 유닛 크기 | Turtle 동일 4유닛(CP:77) ↔ 체감(CP:86·ST:477) ↔ 현행 (1.0,0.5,0.25) | 체감 0.5×, 최대 2(MGMT-03) `# unverified` |
| C-15 | 1·2차 비율 | I15:452(40/60) ↔ SG:415-417 ↔ BT:51(40/35/25) ↔ SP:395(20/30/50 예시) | 40/35/25(BT01 시드) `# unverified`, 절제 ③으로 정함 |
| C-16 | 저항 도달 익절 | CP:82-83(의무 부분익절) ↔ ST:447(자동 전량 금지)·G16:112(TARGET_EXTEND) | **T1 4시나리오 비교**(MGMT-02·04). AGAINST/NEUTRAL만 부분익절 기본 |
| C-17 | 레벨 가중 | LG:56(계열 합산 금지)·LC:2652(순위 튜플) ↔ I15:408(반응×유지율 단일) | 순위 튜플(TF 등급·반응×유지율·피로도·최근성)(OBS-04) |
| C-18 | 대상 심볼 | SF:6(4종 먼저) ↔ AGENTS §1 CORE 5 | 5심볼(대표님 "심볼 수는 5개로도 충분") |

## B. GPT 설계 vs 대표님 구상 — 틀리거나 빠진 것

| # | 문제 | 근거 | v3 처리 |
|---|---|---|---|
| G1 | 관문형(Arm B = V3 + admission layer) | SF §11 · `crypto-scenario-v1` `scenario_intelligence/engine.py:544-580` `gate_opinion`(ABSTAIN만), `scan_loop.py:1858-1862`(무기 판단 뒤 호출) | 기각(D-13) |
| G2 | 시간봉 위계 없음(데이터 목록만) | VN §6-5·§6-6 | OBS-02(D-14) |
| G3 | 시나리오 종류 미정의(예시 A/B/C = 지지 쪽 3개) | VN §8-2 | 4카드 = 레벨 상태기계 분기(D-15) |
| G4 | 시나리오가 매 사실마다 revision → churn | VN §8-3 | revision은 소유 TF 마감·레벨 사건에서만(T38) |
| G5 | 작업 방향 반대: A_pullback Rust 100% parity(전략 우선 의미론 보존) | SF §22~31 | 중단(D-20). 지도 parity만 |
| G6 | 문서 대부분이 플랫폼(13 crate·Platform-100), 손절·익절 자(尺) 미정의 | VN 전체 | crate 10으로 축약(ARCHITECTURE §1), 자 = 시나리오 TF |
| G7 | 20/30/50 단계 비중을 읽는 코드 0, 보정표 없으면 OBSERVE_ONLY | `engine.py:58-103`, `bootstrap.py:1465-1481` | 단계는 캠페인 계약으로(RISK-00) |
| 승계 | EventEnvelope·4 clocks·PIT·능력 레지스트리·품질 상태·증거 단계·revision 사건·전략 패키지(TOML)·position pin·섀도우 3-arm·역사실·이벤트 소싱·fingerprint/ReleaseBundle·failure matrix·LLM authority 0·확률 표기 금지 | VN §5·§6·§9·§11·§13·§17 | STRATEGY §3·§5·§9·§10, ARCHITECTURE §2·§5·§6 |

## C. 누락 계약(Missing Contract) — v3에서 신설한 것
| 축 | 누락 | v3 |
|---|---|---|
| 지도 | MO1/W1/D1 레벨·기간 레벨(전일/전주/전월 고저·시가) | OBS-02·03 |
| 레벨 상태 | 터치→돌파→수용→리테스트 durable 상태기계, 역할 전환 이력 | OBS-05, `LevelEvent` |
| 시나리오 | 4카드 enum, 짝 카드, 주/부, 여지 게이트, TTL, 무효화 3층 | SC-CORE |
| 관리 | 관리 TF = 시나리오 TF, 다음 레벨 4시나리오 관리 문법, 승격(PROMOTE) revision | MGMT-01·02·06 |
| 집행 | 구역 안 post-only·추격 상한·시간 상자 | EXEC-00 |
| 운영 | 워커 정지 = 보호전용 모드 | T39, ARCHITECTURE §4 |
| 검증 | 절제 6축·1급 지표(회전율·수수료/총이익·끝물 롱 회피·좋은 거래 오거절) | EVID-00 |
| 능력 결손 | MO1/W1 결손·1m/호가 결손의 카드 태그 강등 규칙 | OBS-07, T41·T42 |

## D. 복잡도 감사
- VN 13 crate → **10**: `crypto-state`+해석 → `crypto-map`, `crypto-portfolio`+`crypto-position` → `crypto-campaign`, `crypto-execution` → `crypto-shadow`(섀도우 전용임을 이름으로), `crypto-replay` → `crypto-runtime` 모드. 같은 불변식을 더 적은 경계로.
- Fast Research Plane(별도 엔진) → 없음. 같은 커널의 배치 모드.
- Kafka/Redis/NATS 없음(VN과 동일). SQLite per-tick write 없음.
- Python 두 번째 트레이딩 엔진 없음. 현행 V3는 기준선 원장으로만.
- 무기 19 → 레시피 9 + 증거 3 + 은퇴 7. 카드 4종 × 틀 2(거부형·돌파수용형).

## E. `gpt/CLAUDE_READ_SCENARIO_FIRST.md` 질문 12개 답
1. **Scenario-first 책임과 기존 HypothesisSet/ScenarioCandidate 중복?** 현행 `build_hypothesis_set(state, opinions)`(`setup/materializer.py:112-232`)는 무기 opinion에서 사후 생성되고 주문 관문이 아니다(`scan_loop.py:1913-1915`); `ScenarioCandidate`는 opinion의 구체화다. 즉 이름만 겹치고 **순서가 반대**. v3는 카드를 지도에서 생성하고 옛 둘은 Arm A에 남긴다(마이그레이션 어댑터에서만 대응).
2. **합쳐야 단순해지는 crate?** D항 — 13 → 10.
3. **EventEnvelope/PIT/watermark/resync 빠진 계약?** 봉 revision(late tick) 사건, MO1 재집계 시리즈 identity, 시나리오 TF별 레벨 상태, 능력 결손 → 카드 태그 강등 규칙, ORDER_AMBIGUOUS의 저장 필드(현행 T10 PARTIAL).
4. **Capability Registry가 BTC/ETH 옵션과 알트 결손을 격리?** 예, 단 카드 단위로: 옵션은 optional 증거, 결손은 카드 태그. 추가로 MO1/W1(상장 이력) 결손 규칙 신설(T41).
5. **Strategy Package가 19무기/5패밀리/C-E1 보존?** 의미 보존이 아니라 **처분**(D-19): 레시피 9·증거 3·은퇴 7. C-E1(LAB CORE)은 LAB에서 직접 수정 금지 유지, v3 커널과 무관.
6. **Scenario revision과 Position Manager 단일 ownership?** 카드(대기·트리거)는 `crypto-scenario`, 캠페인 개시 뒤 revision(PROMOTE 포함)은 `crypto-campaign`이 발행하되 사건 원천은 `crypto-map`의 LevelEvent 하나. 관리 카드는 캠페인이 소유.
7. **shared capital + staged entry가 기존 campaign/accounting과 충돌?** R0 불변 분모(T16)·체결분만 기장(T15)·조건부 예약 → 확정 예약(스톡봇)·총위험 불변 식으로 해소. 현행 50% 산술 rung(T08)은 폐기.
8. **3-arm이 maker/taker/partial/adverse selection 검증에 충분?** 최소한이다. 큐 모델은 D_ESTIMATED로 표기, 역사실 3경로로 집행 알파 분리, OHLCV-only 구간은 증거 등급 강등(EXEC-03 유지).
9. **Fast Plane을 영구 두 번째 엔진으로 안 만드는 최단 경로?** 만들지 않는다 — 같은 Rust 커널을 배치 모드로. fast_ab는 FactSchema/PIT 컴파일러 아이디어만 흡수하고 무기 parity는 중단.
10. **Python Golden oracle authority 0 시점?** P7(I37) — dual-run 비교표 + 5일 soak 뒤. 그 전엔 Arm A 기준선 원장으로만 쓴다(재생 oracle로 쓰지 않음).
11. **Platform-100에 빠진 fault/ops gate?** 워커 반복 예외(보호전용 모드), 캠페인 비용 예산, 능력 결손 카드 강등, 지도 재계산 시 레벨 소멸(LEVEL_EXPIRE) 처리 — ARCHITECTURE §6·STRATEGY T39~T42.
12. **더 적은 프로세스·crate·저장소?** 프로세스 2(runtime·surface) + one-shot, crate 10, 저장소 3(Parquet·SQLite·DuckDB 연구). 그 이하로는 읽기 전용 화면 분리(안전)와 연구 SQL(속도)을 잃는다.

## F. 의미·검증·운영 감사 요약
- 의미: 19무기 중 수평 레벨 무기 3(A·B·S)만 4카드에 직접 대응(03 문서 B표). Interpretation(성숙도·전환 위험·여지)은 detector와 겹치지 않도록 STATE-01 한 곳에.
- 검증: parity 표본이 candidate만 보고 abstain을 놓치는 문제 → v3는 퍼널 분모(관측 적격→…→종결)를 전량 기록(I32). holdout 원장 append-only(EVID-06 유지).
- 운영: 관리 워커 영구 정지(2026-09-18 실사고)가 가장 큰 운영 결함 → 2026-09-23 대표님 지시로 현행 봇 정지(핫픽스 없음), v3 supervisor(I34)로 해소.

## 미확인
- `crypto-scenario-v1` 미커밋 변경 내용 · `CRYPTO_FINAL_DESIGN 9/20` 이전 판 원본 위치 · 스톡봇 코드(문서만 읽음) · 문서 속 수치(74%/69%, 40:60 등)의 재검증 · VN §2~§6-4·§12~§17 일부는 조사팀이 읽지 않음(범위 = 조사 보고서 E항).
