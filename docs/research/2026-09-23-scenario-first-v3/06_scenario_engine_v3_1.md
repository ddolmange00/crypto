---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 시나리오 엔진 v3.1 통합 설계(3안 패널 → 심사 → 통합) 원문 보존(D-6).

# 시나리오 엔진 v3.1: 진입·포지션 관리 상세 설계 (통합 최종본 후보)

- 역할: pm-strategy / product-lead. 시나리오 엔진 최종 통합 설계자.
- 입력: 설계안 3종(trader·contract·edge), 심사 결과(winner = contract), accepted finding 63건(ENTRY 23·MGMT 20·SAF 20).
- 반영 대상: STRATEGY.md §3~§6·§8·§9·§12·§13·§18~§20·§22·§23. 인접 계약은 ARCHITECTURE.md·PLAN.md·plan/scenario_first_v3.md.
- 수치: 모든 수치는 `# unverified initial`이다. 롱 기준으로 쓰고 숏은 미러다.
- 작업 방식: 저장소 파일 수정·생성은 0건이다(임시 파일 포함). 수치는 `data/auto_trade_runtime/candle_history.sqlite3?mode=ro`의 BTCUSDT 1h·4h·15m·5m 봉을 stdin 파이프 계산으로 다시 산출했다.

## 결론

1. **뼈대는 contract 안이다.**
   - graft 14건을 모두 이식했다.
   - 심사 충돌 15건을 결정했다(§K-2, 결정마다 근거 1줄).
   - 설계안 오류 15건을 정정했다(§K-3).
   - accepted 63건 전부에 반영 위치를 지정했다(§K-1).
   - 진입·관리 의미론 밖의 finding(SAF-08·09·10·13·15·16·18·20)은 §L-5에 인접 문서 계약으로 해결안을 적었다. AGENTS.md·review_stack.md 수정분은 대표님 지시 사항으로 분리했다.
2. **핵심 계약 10개**
   - ① 구역 기하는 sTF 뷰다. 폭·ε·비상선 E를 모두 ATR_sTF로 재고, 상위 TF의 의미는 등급·blocking·강도로만 전달한다.
   - ② 레벨 상태기계(LSM)는 21행 전함수다. 에피소드마다 기하를 동결하고, HELD·FAILED를 흡수 상태에서 뺐으며, DEPART 전이를 추가했다.
   - ③ 논지 사망은 "핀으로 고정한 기하에서 짝 카드가 발화한 사건" 하나로 정의한다. 1봉 반대 돌파는 RISK 상태로만 둔다.
   - ④ R의 분모는 `|P−E| + slip + 수수료`다. E는 논지선 바깥 0.5·ATR_sTF에 두고 첫 체결 때 동결한다.
   - ⑤ T1은 가장 가까운 blocking 구역의 근접 경계다. 여지 문턱은 정렬별로 두고, 모든 주문가를 room-limit 가격 p*(정확한 선형식) 이하로 묶는다.
   - ⑥ 체결은 post-only 경계 페그다(상한 = 경계 + 0.15·ATR_sTF). TRIGGERED 순간 미체결 SCOUT는 취소한다. taker 진입은 기본 0이다.
   - ⑦ 관리 카드는 첫 체결 때 만든다. 관리 결정은 first-match 전함수다(R0~R19).
   - ⑧ 보호는 두 선이다. S_close는 종가 기준, E_rt는 실시간 mark 기준의 상주 stop 모형이며 둘 다 후퇴하지 않는다.
   - ⑨ 익절은 T1 안쪽에 걸어 두는 maker 주문과 T1_NEAR_REJECT로 한다. 러너는 규칙 C를 따르고, PYRAMID는 위험 단위 식으로 제한한다.
   - ⑩ 심볼당 one-way 한 방향만 허용하고, 5심볼은 결정적으로 배분한다. kill은 2종으로 나누고, 이벤트 창은 예정 거시 발표만으로 정한다.
3. **실측으로 다시 계산한 결과(FX-0918-A)**: 이 설계의 초기값을 09-18~19 BTC 실측 지도에 적용하면 1H 후보 카드 7건이 모두 여지 미달이다(net_room_r −0.13~0.56). 캠페인은 0건이다.
   - 봇의 08:07 77,793.68 진입은 카드가 없어 차단된다.
   - 4H 뷰도 75,975~81,500 구간에 구역 7개가 쌓여 있다(구역 사이 간격 ≤ 0.4·ATR_4H). 그래서 역시 0건이다(§I-1a).
   - 여지는 문턱(0.6~1.2)이 아니라 구역 폭(최대 2·ATR)과 E 버퍼가 결정한다.
   - **이 설계는 밀집 지도에서 거래하지 않는다.** 그래서 D-32(지도 밀도·카드 생성률 게이트)를 추가했다.
4. **FX-0918-B(주입 지도·WITH, 합성 계약 벡터)**: 진행은 다음과 같다.
   - 05:45 SCOUT가 77,532.3에 체결된다.
   - 08:45 TACTICAL이 78,168.3에 체결된다.
   - 12:00 T1 HELD가 나고, 규칙 C에 따라 러너를 청산한다.
   - 결과는 +31.9 USDT다(+0.32 R0_plan, +0.80 R_filled). 규칙 B였다면 13:00 폭등 구간에 러너를 들고 있었다(참고 추가 약 +140). 반대로 contract §I-1 경로에서는 규칙 B가 가장 나빴다.
   - 표본이 각각 1건이라 기본값은 C로 두고, 판정은 절제 ⑦에서 한다.
5. **대표님 결정 10건** (번호 충돌을 없애려고 한 번에 다시 매겼다)

| # | 쟁점 | 권장 기본값 | 대안(절제 arm) | 근거 1줄 |
|---|---|---|---|---|
| D-23 | 논지 확인 봉 수 | 거부형: 2봉 반대 수용. 돌파형: ACCEPT 전 FAILED·HELD, ACCEPT 후 뒤집힌 구역 2봉 | 1봉(⑧), 돌파형 mid 1종가(⑨) | "먼지같은 휩쏘에 털리지 않게"(STRATEGY.md:1823). 손실은 E 분모로 계획 1R 안에 묶인다 |
| D-24 | 정직한 R과 여지 문턱 | 분모 = E 기준. room_min_r은 WITH 0.8 / NEUTRAL 1.0 / AGAINST 1.2 | 격자 {0.6,0.8,1.0,1.2,1.6} | 0.6이면 T1에 먼저 닿을 확률이 55.6~62.5% 필요하다. 실측 PB01 승률은 30.98% |
| D-25 | T1 REJECT 때 러너 | 규칙 C(평단 위 확정 HL − ε ≥ 평단 + 비용일 때만 유지) | A 원안, B 사건형 BE, 하위 TF 트레일(⑦) | MGMT-05 "새 구조 확정 때만 stop 상향"·D-2와 정합 |
| D-26 | T1 익절 주문 | TACTICAL 몫은 T1 안쪽 resting post-only(T1_near + 0.10·A_pin). T1_NEAR_REJECT 켬. AGAINST는 전량 resting, PROMOTE 불가 | 선행 배치·0.25 폭(⑮), AGAINST 50/50(⑬), T1_NEAR_REJECT 끔(⑫) | MGMT-02 "구역 하반부 예약" 유지, D-21 비용 |
| D-27 | 계좌 모드 | 섀도우 one-way 고정, 심볼당 한 방향 | hedge = LAB-R01 | §21-3 기본값. 원장과 실재고 불일치 차단 |
| D-28 | kill | KILL_ENTRIES / KILL_FLATTEN 2종. 텔레그램 /kill 기본 = KILL_FLATTEN. 입력은 기존 `kill-manual/kill-clear` CLI를 v3 inbox까지 확장해 1개로 | ctl kill 신설 | kill.py:148 `DEFAULT_EXIT_FLATTEN_PREFIXES`에 manual이 들어 있음. 현행 ctl에는 kill 서브커맨드가 없음(ctl:4) |
| D-29 | 구역 기하 | sTF 투영(폭·ε·E를 ATR_sTF로) | 지도 원폭 + ε uncertainty 항(⑯) | D1 구역의 1H 카드에서 비상선·논지선이 역전되는 문제 제거(ENTRY-04·MGMT-02) |
| D-30 | 이벤트 창 | 예정 거시 발표만. CPI·NFP·PCE −5/+15분, FOMC −15/+30분. 창 안 위험 증가 0. 펀딩은 비용으로 처리 | 폭 격자 R07 | 펀딩 창이 4H 종가 6개 중 3개와 겹침(ENTRY-20) |
| D-31 | taker 진입 | 기본 비활성. EXEC-02 maker 체결확률이 "측정됨"인 셀에서만 후보 | — | D-21: 수수료 798 > 실현 +18(STRATEGY.md:39) |
| D-32 | 지도 밀도 게이트(신규) | 30% 게이트에서 카드 생성률을 실측한다. 사전 등록 하한 미달이면 밀도 파라미터 조정을 대표님 결정으로 올린다(자동 조정 금지) | — | §I-1a: 09-18~19 1H·4H 카드 0건 |

6. **확인 범위**: 다음을 읽었다.
   - STRATEGY.md 해당 줄(:299, :312, :326, :330, :909~917, :1823은 직접 확인. 나머지는 finding 인용 줄)
   - ARCHITECTURE.md:5·27~38·65·89·91·98, PLAN.md:17~76, plan/scenario_first_v3.md:100·120
   - 코드: ctl:1~24, crypto_ctl.py:570·599·719, app/__main__.py:7·9, storage/kill.py:148, app/fees.py:57~58, position/stops.py:27, market_data/horizons.py:216~219·277

   **미확인**:
   - VP HVN 좌표와 W1·MO1 스윙 피벗(FX 계산에서 제외했다. I23에서 포함해 다시 동결한다)
   - 이 호스트의 markPriceKlines REST 응답 여부
   - maker 체결확률(측정 28건 수준, edge 인용)
   - 텔레그램 /killall의 현행 매핑(SAF-02 인용)
   - BTC를 뺀 4심볼의 지도 밀도

---

## §A 시나리오 체계

### A-1 공통 원칙
| 항목 | 규칙 | 근거 |
|---|---|---|
| 카드 종류 결정 | APPROACH 시점의 접근 방향 a(= relative_position)로 짝을 정한다. a=ABOVE(위에서 접근, 지지 시험)이면 SB/SX, a=BELOW(아래에서 접근, 저항 시험)이면 RB/RF. `structural_role`은 ACCEPT→ROLE_FLIP에서만 바뀌는 이력 속성이다. 카드 종류·T1·blocking 판정에는 쓰지 않는다 | ENTRY-07. OBS-04:223과 ARCHITECTURE.md:65의 충돌을 이 한 문장으로 통일한다 |
| 에피소드 | (level_id#sub, sTF)마다 `episode_id`를 둔다. TOUCH에서 시작하고 결과 전이(HELD·BREAK_FAIL·ACCEPT·LEAVE·TEST_TIMEOUT·EXPIRE)에서 끝난다. 다음 TOUCH, 또는 HELD 뒤 BEYOND 종가가 새 에피소드다 | ENTRY-07·18 |
| 분기 | REJECTION(HELD ∨ 반대 돌파의 BREAK_FAIL) / ACCEPTANCE(ACCEPT). `hypothesized_branch` 3값을 2값으로 줄인다 | STRATEGY.md:314. SC-RF(:377)는 이미 HELD ∨ FAILED를 한 카드로 둔다 |
| 짝 | a=ABOVE: SB(REJECTION·LONG) ↔ SX(ACCEPTANCE·SHORT). a=BELOW: RF(REJECTION·SHORT) ↔ RB(ACCEPTANCE·LONG) | D-15 유지 |
| 논지 원칙 | 캠페인의 논지 사망 ⇔ 첫 체결 에피소드의 **핀 기하**에서 짝 카드의 발화 사건이 확정됨. 반대편 CLOSE_BREAK 1봉은 RISK(증가 주문 취소, 신규 0, 보호 불변) | ENTRY-02·MGMT-04·SAF-04, D-23 |
| 계좌 | 섀도우 one-way. 심볼당 열린 캠페인은 한 방향 | D-27 |

### A-2 코어 카드 4종
| 카드 | 방향 | 틀 | 접근 | TRIGGERED 사건 | 논지 사망(= 짝 발화, 핀 기하) | 짝 |
|---|---|---|---|---|---|---|
| **SC-SB** 지지 반등 | LONG | 거부형 | ABOVE | TESTING→HELD ∨ BROKEN_PROV(하향)→BREAK_FAIL(스프링) | ACCEPT_against 하향: CLOSE_BREAK 종가 #1과 BEYOND 종가 #2(사이의 DEAD·FAR_HALF 종가는 계수 동결, 3봉까지) ∨ RETEST_REJECT | SX |
| **SC-SX** 지지 이탈 | SHORT | 돌파형 | ABOVE | BROKEN_PROV→ACCEPT(2봉 ∨ RETEST_REJECT) | ACCEPT 전: HELD(SB 발화) ∨ BREAK_FAIL(종가 ≥ mid). ACCEPT 후: 뒤집힌 저항의 상향 ACCEPT_against 2봉 ∨ RETEST_HOLD | SB |
| **SC-RB** 저항 돌파 | LONG | 돌파형 | BELOW | BROKEN_PROV→ACCEPT(2봉 ∨ RETEST_HOLD) | ACCEPT 전: HELD(RF 발화) ∨ BREAK_FAIL(종가 ≤ mid). ACCEPT 후: 뒤집힌 지지의 하향 ACCEPT_against 2봉 ∨ RETEST_REJECT | RF |
| **SC-RF** 돌파 실패 | SHORT | 거부형 | BELOW | TESTING→HELD ∨ BROKEN_PROV(상향)→BREAK_FAIL(업스러스트) | 상향 ACCEPT_against 2봉 ∨ RETEST_HOLD | RB |

문구 교정(ENTRY-22):
- SX CONFIRMATION = `ACCEPT(2봉 ∨ RETEST_REJECT)`. "RETEST_HOLD 실패"는 문법 :423이 금지한 부정 간주이므로 삭제한다.
- SX 무효화 = "(= BREAK_FAIL → SC-SB 활성)".
- SC-RF의 "(= 돌파 수용 → SC-RB)"는 "상향 ACCEPT_against(= SC-RB 발화)"로 바꾼다.
- OBS-05 FAILED 행 = "돌파 실패(SC-RF)/이탈 실패(SC-SB) 카드 TRIGGERED".

### A-3 하위 변형(진입 경로)과 레시피 대응
| 카드 | 변형 | 레벨 경로 | SCOUT 자격 | CONFIRMATION 자격 | 레시피(§15) | 허용 조건 |
|---|---|---|---|---|---|---|
| SB | SB-R 거부 | TESTING→HELD | 5m R(bar) ∨ 1m SWEEP_RECLAIM | HELD | PB04(레인지 하단)·S·L1·Turtle Soup | 전 정렬 |
| SB | SB-S 스프링 | BROKEN_PROV(하향)→BREAK_FAIL | BROKEN_PROV 중 5m 되찾기(종가 > lo) | BREAK_FAIL(종가 ≥ mid) | PB03 | 전 정렬 |
| SB | SB-F 전환 지지 첫 리테스트 | ROLE_FLIP 뒤 a=ABOVE 첫 에피소드 | SB-R과 같음 | HELD | T34 | 같은 level_id·같은 방향의 캠페인이 열려 있으면 억제(§D-3) |
| SX | SX-A 수용·리테스트 | BROKEN_PROV(하향)→ACCEPT | 15m CLOSE_BREAK 하향 + 이탈 확인 뒤 리테스트 띠에 매도 resting | ACCEPT | PB02·PB05(방어 HL 붕괴)·A6·C1·C2 | 전 정렬 |
| SX | SX-C 무리테스트 수용 | ACCEPT 뒤 되돌림 없음 | 없음 | taker 필요 | PB02 실험 | **기본 비활성(D-31)** |
| RB | RB-R 돌파 리테스트 | BROKEN_PROV(상향)→ACCEPT | 15m CLOSE_BREAK 상향 + 이탈 확인 뒤 리테스트 띠에 매수 resting | ACCEPT | PB02·B·BM2(증거)·C2·PB05 미러 | 전 정렬 |
| RB | RB-C 무리테스트 | ACCEPT 뒤 되돌림 없음 | 없음 | taker 필요 | STRATEGY.md:366 실험 | **기본 비활성** |
| RF | RF-R 거부 | TESTING→HELD | 5m R(bar) 미러 ∨ 1m SWEEP_RETURN | HELD | S 숏·PB04 상단 | 전 정렬 |
| RF | RF-U 업스러스트 | BROKEN_PROV(상향)→BREAK_FAIL | BROKEN_PROV 중 5m 복귀(종가 < hi) | BREAK_FAIL(종가 ≤ mid) | PB03 미러 | 전 정렬 |
| RF | RF-F 전환 저항 첫 리테스트 | ROLE_FLIP 뒤 a=BELOW 첫 에피소드 | RF-R과 같음 | HELD | — | SX 캠페인과 같은 level이면 억제 |

PB01 PULLBACK_RESUME은 진입 카드가 아니다. CONVICTION(새 HL)과 PYRAMID ②의 공급자다(STRATEGY.md:523 유지).

### A-4 명시적 비대상(하지 않는 매매)
| # | 하지 않는 것 | 기계 규칙 |
|---|---|---|
| N1 | 레벨 사이 공중 진입 | 활성 구역이 없으면 카드 0(STRATEGY.md:75) |
| N2 | 돌파 봉 종가 추격, 시장가 추격 | 체결은 리테스트 띠의 post-only뿐. RB-C/SX-C 비활성(T33 한정 교정) |
| N3 | 여지 미달 자리 | 가장 가까운 blocking T1에서 게이트 실패 → 미생성. 먼 레벨로 건너뛰지 않음 |
| N4 | 물타기, 스윕 극점 너머 추가 | BUILD는 사전 등록 build zone 안에서만. mark가 E 관통 → 주문 취소 |
| N5 | 같은 사건 역전 | 캠페인을 끝낸 LevelEvent로 반대 진입 0. 다음 사건부터(§D-5) |
| N6 | 열린 캠페인과 반대 방향 | DENY `OPPOSITE_CAMPAIGN_OPEN` |
| N7 | sTF 미만 구역을 앵커로 삼기 | 15m/5m/1m 구역은 트리거 전용(OBS-03 #6) |
| N8 | 거시 창 안의 위험 증가 | SCOUT·CONFIRMATION·CONVICTION·PYRAMID 0(D-30) |
| N9 | 펀딩·LLM 단독 방향 매매 | §18-2·§19 유지 |
| N10 | CORE 5 밖 심볼 | `SYMBOL_NOT_ALLOWED` |
| N11 | E·I 산출 불가 | `INCOMPLETE_PROFILE` → 미생성 |
| N12 | 스캘핑, 헤지 | D-3, LAB-R01/R08 |
| N13 | SECONDARY 카드 SCOUT | 스테이지 스킵(재배분 0). 예외는 §D-0 BTC 지지 HELD 알트 반등뿐 |
| N14 | 최소수량 미달을 올려 맞추기 | 레그 폐기(RISK-02) |

---

## §B 레벨·구역 선정 알고리즘

### B-1 척도 (모두 확정봉, `available_at` = 봉 마감)
| 기호 | 정의 | 초기값 | 근거 |
|---|---|---|---|
| A_s | ATR_sTF = Wilder ATR14(확정 sTF 봉) | 14 | horizons.py:277 `"atr", (14,)`. 09-18 02:00 1H 봉 기준 Wilder 366.3(실측). finding은 399를 인용해 산식이 정해지지 않았음을 드러냈다 |
| A_trig | ATR_15m Wilder14 | 14 | 신규 |
| ε | max(tick, 0.25·A_s). **uncertainty 항 삭제**(구역 폭에 이미 들어 있음) | 0.25 | MGMT-02 검증자 부가 권고 |
| ε_trig | max(tick, 0.25·A_trig) | 0.25 | 신규 |
| w_m | 멤버 밴드 폭 0.5·A_s(= k_zone) | 0.5 | STRATEGY.md:224 |
| link | 단일 연결 간격 0.5·A_s | 0.5 | edge §B |
| core_cap | 코어(앵커 가격 범위) 상한 1.0·A_s | 1.0 | edge §B |
| min_w | 뷰 최소 폭 0.25·A_s | 0.25 | 신규 |
| n_arm / n_leave | 1.5 / 2.0 × A_s | — | ENTRY-13 |
| 리테스트 띠 | 상향 돌파 [hi, hi+0.15·A_s], 하향 돌파 [lo−0.15·A_s, lo] | 0.15 | ENTRY-19 |
| pivot_k | 1H 4 · 4H 4 · D1 5(horizons.py:216~219) · W1 2 · 15m 3 · 5m 3 | — | 현행 승계, W1은 신규 |
| k_trail | 관리·빌드 스윙 확인 k = 2(sTF) | 2 | MGMT-07 |

### B-2 생산자와 탐색 범위
| sTF 카드 | 포함 생산자(TF ≥ sTF만) | 탐색 범위 |
|---|---|---|
| 1H | 1H 스윙 피벗 · 4H 피벗 · D1 피벗 · W1 피벗 · PDH/PDL · PWH/PWL/PWC · PMH/PML/PMC · VP HVN(1H 창·D1 세션) · naked POC(목표 후보) | 1H 7일 · 4H 28일 · D1 180일 · W1 365일 · 기간 레벨은 직전 기간 |
| 4H | 4H 피벗 · D1 피벗 · W1 피벗 · 위 기간 레벨 · VP HVN(4H 창·W1 세션) | 4H 28일 · D1 180일 · W1 365일 · MO1 3년 |

- sTF 미만 생산자는 넣지 않는다.
- 일 시가는 맥락 전용이다.
- 근거: STRATEGY.md:216 Context Pyramid.

### B-3 두 층 구조
- **1층, 지도 LevelZone(OBS-04 유지)**: TF와 무관한 신원을 가진다(level_id는 가격과 무관하다). 생산자별 정체성 병합, 대표 TF = 최고 TF, 강도 튜플(TF 등급, 반응×유지율, 피로도, 최근성)을 둔다. 폭은 OBS-03 생산자 열을 권위로 한다(ENTRY-18).
- **2층, sTF 뷰(LSM·카드가 보는 유일한 기하)**: 결정 시각 T, sTF s에서 다음 순서로 산출한다.

```
1 멤버: 생산자에서 available_at ≤ T인 앵커 p, 유형(HIGH·LOW·CENTER), TF, 형성 시각
2 피로도: TF = s인 MINOR 스윙 멤버만 τ(형성 뒤 s 종가가 멤버 밴드를 한쪽에서 반대쪽으로 넘은 횟수) > τ_max(3)이면 제외
   (TF > s 멤버·기간 레벨은 제외하지 않음 — 4H PH 78,314.9 반례)
3 단일 연결: 앵커 오름차순, 인접 간격 ≤ link·A_s 이면 같은 사슬
4 코어 상한: 사슬 (max p − min p) > core_cap·A_s → 최대 내부 간격에서 재귀 분할(동률 = 낮은 가격 쪽)
5 밴드 = 멤버 밴드 합집합. 극점형 안쪽 배치: HIGH [p−w_m, p], LOW [p, p+w_m], CENTER(PWC·PMC·POC) [p−w_m/2, p+w_m/2]
6 겹침: 인접 밴드가 겹치면 약한 쪽(강도 사전식: 최고 멤버 TF, 멤버 수, 최신 형성) 가장자리를 강한 쪽 가장자리까지 자른다.
   앵커가 잘린 영역에 든 멤버는 그 가격을 포함하는 구역으로 재배정. 남은 폭 < min_w·A_s 이면 강한 쪽에 흡수(강한 쪽은 흡수 앵커 가격까지만 확장)
7 신원: 뷰 id = (부모 level_id, sub_index). 부모 = 뷰 앵커 멤버(최고 TF, 가장 오래된 형성)가 속한 1층 LevelZone.
   grade·blocking = max(자기 멤버 판정, 부모 판정)
결과 폭: min_w·A_s ~ 2.0·A_s(코어 1.0 + 양쪽 안쪽 패드). 폭 > 2.0·A_s는 구성상 불가
```

- 뷰는 IDLE·APPROACHING 동안 sTF 마감마다 다시 계산한다. TOUCH 순간 {lo, hi, mid, ε, A_s}를 에피소드에 동결하고 checkpoint에 저장한다.
- **6단계를 바꾼 이유(실측)**: contract식 "겹침 중점 절단"을 09-18 지도에 그대로 적용하면 폭 0.26·A 조각([77,048.5, 77,143.8], 03:00 지도)과 0.08·A 조각([77,048.5, 77,094.3], 16:00 지도)이 생긴다. LSM이 판정할 수 없는 조각이라 약자 절단·흡수로 바꿨다.
- **효과**: D1·W1 구역도 1H 카드의 ε·폭은 1H 척도가 된다. 이것으로 ENTRY-04·MGMT-02의 역전과 ENTRY-08의 "넓은 구역 상단 종가 = FAILED" 과민 판정이 없어진다. ENTRY-04 검증자는 "D1 돌파 의미가 바뀐다"고 우려했다. 그러나 LSM 상태는 원래 sTF별로만 존재하므로(STRATEGY.md:225) 바뀌는 의미는 없다.

### B-4 blocking 판정표
| 후보 | blocking | 비고 |
|---|---|---|
| 확정 스윙 클러스터(단일 피벗 포함), TF ≥ sTF | 예 | 절제 ⑭: 단일 상위 TF 피벗은 MAJOR일 때만 blocking |
| D1 이상 기간 레벨(PDH/PDL/PWH/PWL/PMH/PML·주/월 마감) | 예 | — |
| VP HVN, TF ≥ sTF | 예 | — |
| VP LVN · 라운드 · 근거리 다중 터치 · sTF 미만 구역 | 아니오 | 라운드는 강도 보정만 |
| naked POC | 아니오 | TACTICAL·목표 후보 |
| **접근 기원 극점**(SB·RF 카드의 T1 계산에서만) | 예(`provisional`) | 마지막 반대 확정 피벗 이후, APPROACH 직전까지의 확정봉 극값. available_at = 그 봉 마감. 앵커·논지 근거로는 쓰지 않음. 확정되면 정식 구역으로 대체되고, 넘어서면 소멸. **RB·SX에는 적용하지 않음**(ENTRY-06 검증자 안) |
| τ > τ_max인 sTF 같은 TF의 MINOR 멤버 | 제외 | B-3 2단계 |
| churn(24 sTF봉 안에 양쪽 ε 밖 교차 2회 이상) | 기본 끔 | 절제 ⑭ |
| ACCEPT 없이 반대편으로 떠난 구역 | 예 + `role_uncertain` | ENTRY-07 |
| structural_role | 판정에 쓰지 않음 | 롱이면 relative_position=ABOVE인 blocking이 모두 장애물 |

### B-5 등급과 합류
- `grade = MAJOR` ⇔ (구성원에 TF ≥ D1 기간 레벨·피벗 포함) ∨ (4H 구성원 ≥ 2 ∧ 반응 ≥ 1·ATR_4H) ∨ 부모 LevelZone이 MAJOR.
  - 반응은 PIT revision 값만 쓴다(B-7, STRATEGY.md:904 유지).
- 합류는 폭이 아니라 등급·강도·`confluence_families`(스윙·VP·기간·POC 계열 수. 같은 원자료는 1로 센다)로만 반영한다.
- 합류는 `evidence_score`에만 들어간다. 크기·확률에는 EVID-04 통과 전까지 쓰지 않는다.

### B-6 활성 레벨, T1, T2와 여지 게이트의 관계
```
active_below/above = 현재가 아래/위 가장 가까운 앵커 적격 blocking 뷰(sTF별 ≤ 2 → 카드 ≤ 4)
T1 = 앵커 너머 진입 방향 가장 가까운 blocking 뷰 (거부형은 접근 기원 극점 밴드도 후보, 둘 중 가까운 것)
T1_near = 근접 경계(롱 T1.lo, 숏 T1.hi) — target 기준
T2 = T1 다음 blocking. 없으면 BLUE_SKY: 가상 목표 = 앵커 far 경계 ± 직전 sTF 확정 레그 높이
게이트 실패 → 그 카드 미생성(T1을 건너뛰지 않음). STRATEGY.md:330 "비용 하한을 넘는 가장 가까운 것" 삭제(ENTRY-05)
인접(간격 0) 뷰가 T1이면 target ≤ 0 → 미생성: 적층 지도 안쪽에서는 거래하지 않는다(설계 의도)
```
- **REVISED/REPLAN(ENTRY-06 검증자 (2))**: 진입 띠와 T1 사이에 새 blocking 뷰가 확정되면 다음처럼 처리한다.
  - 카드: `REVISED(T1 := 새 뷰)`. 미체결 단계의 여지를 다시 검사하고, 실패하면 그 단계는 SKIPPED다.
  - 열린 캠페인: `REPLAN`. 관리 카드를 새 T1로 옮기고 보호선은 그대로 둔다.

### B-7 PIT 산출 시점 (SAF-11)
| 산출물 | available_at | 규칙 |
|---|---|---|
| 스윙 피벗 | k번째 우측 확정봉 마감 | 예: 1H PH 77,149.8(09-17 12:00 봉) → 09-17 17:00 |
| 기간 레벨 | 기간 마감(D1 00:00 UTC, W1 월요일, MO1 1일) | 결정적 달력 |
| VP HVN/LVN/POC | 창의 마지막 확정 sTF 봉 마감 | 창 = 확정 sTF 봉 N개(1H 168, 4H 180). 잠정봉 제외. 세션 POC·naked POC는 세션 마감 뒤 공개 |
| 반응·유지율·grade | 반응을 잰 봉의 마감마다 LevelZone revision | 반응 = 터치 뒤 decision_at까지 확정봉 누적 최대 우호 이동. 미래 창 소급 금지(T49) |
| 접근 기원 극점 | 극값 봉 마감 | 진행 중인 봉은 제외 |
| 뷰 revision | 소유 sTF 마감, D1/W1/MO1 마감, 레벨 사건 | T38 유지 |

I23 지도 parity에 "revision 시계열 재생 = 일괄 계산 결과" 대조를 추가한다.

### B-8 Rust 순수 함수 (crypto-map)
```rust
fn collect_members(t: Ts, stf: Tf, facts: &PitFacts, p: &MapPrm) -> Vec<Member>          // 불변: available_at ≤ t
fn fatigue_filter(m: Vec<Member>, closes: &[Bar], stf: Tf, p: &MapPrm) -> Vec<Member>    // 불변: TF=stf MINOR만 제거
fn build_views(m: &[Member], stf: Tf, atr: Px, parents: &[LevelZone], p: &MapPrm) -> Vec<ZoneView> // 불변: 겹침 0, min_w ≤ 폭 ≤ 2·A
fn classify_blocking(v: &ZoneView, card: Option<CardKind>) -> Blocking
fn select_t1(anchor: &ZoneView, side: Side, views: &[ZoneView], prov: Option<ProvExt>) -> T1Pick   // 근접 경계 반환
```

---

## §C 레벨 상태기계 전이표

### C-1 상태
- `LsmState(level_id#sub, sTF)`의 필드: `phase` · `a{ABOVE,BELOW}` · `episode_id` · `geom{lo,hi,mid,ε,A}`(TOUCH에서 동결) · `break_id` · `accept_count` · `dwell` · `retest_count` · `fail_count` · `departure_ok` · `pending_expire` · `role_uncertain` · `role_history`.
- **저장되는 phase** = {IDLE, APPROACHING, TESTING, HELD, BROKEN_PROV, EXPIRED}.
- ACCEPT·BREAK_FAIL은 **LevelEvent 종류**이고 같은 평가에서 다음 phase로 넘어간다. ACCEPT는 IDLE(a 반전)으로, BREAK_FAIL은 TESTING(새 에피소드)으로 간다. contract §C-1의 enum에서 ACCEPTED가 빠졌던 불일치를 이렇게 없앴다.

### C-2 가격 원천 (SAF-12)
| 전이 | 가격 원천 | 시점 |
|---|---|---|
| APPROACH·TOUCH·재접촉 분리 | 확정 1m 봉 범위. 결손이면 5m, 그것도 없으면 sTF 봉 범위(capability 태그) | 그 봉 마감 |
| HELD·CLOSE_BREAK·ACCEPT·BREAK_FAIL·LEAVE·DEPART | sTF 확정 종가(+ 그 봉 고저) | sTF 마감 |
| 트리거 TF 돌파·이탈 확인 | 15m 확정봉 / 1m(결손 시 5m) | 봉 마감 |
| 비상선 E_rt | mark 1m(상주 stop 모형, §F-2) | 실시간 + 복구 소급 |

### C-3 종가 대역과 형태 (동결 기하, a=BELOW 기준. a=ABOVE는 미러)
| 대역 | 조건 | 의미 |
|---|---|---|
| NEAR_OUT | c < lo | 접근 쪽 바깥 |
| NEAR_HALF | lo ≤ c ≤ mid | 구역 안, 접근 쪽 절반 |
| FAR_HALF | mid < c ≤ hi | 구역 안, 먼 쪽 절반 |
| DEAD | hi < c < hi + ε | 경계 밖이지만 ε 이내 |
| BEYOND | c ≥ hi + ε | CLOSE_BREAK 영역 |

| 형태 | 정의(a=BELOW, 저항) | 미러(a=ABOVE, 지지) |
|---|---|---|
| REJECT | high ≥ lo ∧ c < lo ∧ (high − c) ≥ 0.6·(high − low) | low ≤ hi ∧ c > hi ∧ (c − low) ≥ 0.6·(high − low) (ENTRY-09 식) |
| SWEEP_RETURN / SWEEP_RECLAIM | high > hi ∧ c < lo | low < lo ∧ c > hi |
| DEPART | c ≤ lo − 1.0·A | c ≥ hi + 1.0·A |
| HOLD_SHAPE(리테스트) | (c − low) ≥ 0.6·(high − low) | (high − c) ≥ 0.6·(high − low) |
| departure_ok | 돌파 뒤 확정 1m 봉 3개가 연속으로 리테스트 띠 위에 완전히 있음(1m 결손: 5m 1개, 태그) | 미러 |

### C-4 전이표 (전함수. 한 sTF 봉에서 종가 기반 결과 전이는 구역당 최대 1개)
| # | 상태 | 조건 | 다음 상태 | LevelEvent | 카드·캠페인 효과 |
|---|---|---|---|---|---|
| L01 | IDLE | 1m 종가와 밴드 거리 ≤ n_arm·A(현 revision) | APPROACHING(a = 가격 쪽) | LEVEL_APPROACH | 짝 카드 생성 평가(§D-1) |
| L02 | IDLE·APPROACHING | 1m 범위가 밴드와 겹침 | TESTING(episode++, 기하 동결, touch_id) | (APPROACH→)TOUCH | 거부형 SCOUT 평가 시작, 돌파형 15m 감시 |
| L03 | IDLE·APPROACHING | GAP_THROUGH: 직전 종가 NEAR_OUT, 이번 봉 범위 전체가 BEYOND | BROKEN_PROV(count=1) | TOUCH+CLOSE_BREAK[GAPPED] | 이 에피소드의 돌파형 SCOUT 0, ACCEPT 계수만. 거부형 보유분 RISK |
| L04 | APPROACHING | sTF 종가 거리 > n_leave·A | IDLE | LEVEL_LEAVE | 미체결 카드 EXPIRED(ENTRY-13) |
| L05 | TESTING | 종가 BEYOND | BROKEN_PROV(count=1, dwell=0, break_id++) | CLOSE_BREAK | 거부형 보유분 = RISK(증가 주문 취소, 신규 0, 보호 불변). 돌파형 = PROVISIONAL(리테스트 띠 resting만) |
| L06 | TESTING | 종가 NEAR_OUT ∧ (REJECT ∨ SWEEP_RETURN ∨ DEPART) | HELD | LEVEL_HELD{REJECT·SWEEP·DEPART} | 거부형 TRIGGERED. **돌파형 보유분 = 짝 발화 → HARD_INVALIDATION**(trader 설계안 오류 3 정정) |
| L07 | TESTING | 종가 NEAR_OUT, 형태 없음, DEPART 미달 | TESTING(dwell++) | — | — |
| L08 | TESTING | 종가 ∈ {NEAR_HALF, FAR_HALF, DEAD} | TESTING(dwell++) | — | — |
| L09 | TESTING | dwell ≥ 12 | APPROACHING(에피소드 종료) | TEST_TIMEOUT | 카드 TTL 유지. 다음 TOUCH = 새 에피소드 |
| L10 | BROKEN_PROV | 종가 BEYOND(count→2) | IDLE(a 반전, role 전환, role_history) | ACCEPT, ROLE_FLIP | 돌파형 TRIGGERED. 거부형 보유분 HARD_INVALIDATION |
| L11 | BROKEN_PROV | departure_ok ∧ 봉 저가 ≤ hi + 0.15·A ∧ c ≥ hi ∧ HOLD_SHAPE | L10과 같음 | ACCEPT(RETEST_HOLD), ROLE_FLIP | L10과 같음 |
| L12 | BROKEN_PROV | 종가 ∈ {DEAD, FAR_HALF}(L11 미충족) | BROKEN_PROV(count 동결, dwell++) | RETEST_PENDING | 사각지대 봉은 계수도 리셋도 하지 않음(ENTRY-08) |
| L13 | BROKEN_PROV | dwell ≥ 3(DEAD 포함) | TESTING(count=0) | BREAK_VOID | 돌파형 미체결 취소. **거부형·돌파형 보유분 모두 HOLD_CHECKPOINT 즉시**(trader C12/C15 무한 체류 정정) |
| L14 | BROKEN_PROV | 종가 ≤ mid(NEAR_HALF ∨ NEAR_OUT) | TESTING(**새 에피소드**, fail_count++, 이번 봉 마감 revision으로 기하 재동결) | BREAK_FAIL | 거부형 TRIGGERED(SB-S/RF-U). 돌파형 보유분 HARD_INVALIDATION. FAILED 뒤 체류 공백 없음(trader 오류 정정) |
| L15 | HELD | 종가 BEYOND(재접촉 분리 없이) | BROKEN_PROV(새 에피소드, 같은 봉 TOUCH+CLOSE_BREAK) | TOUCH, CLOSE_BREAK | ENTRY-07 HELD→BROKEN_PROV |
| L16 | HELD | 분리(1m 3개가 연속으로 터치 띠 밖) 뒤 1m 재접촉 | TESTING(새 에피소드, retest_count++) | TOUCH(retest) | 새 짝 카드(중복 가드 §D-3) |
| L17 | HELD | sTF 종가 거리 > n_leave·A | IDLE | LEVEL_LEAVE | 미발화 EXPIRED, 발화 캠페인 유지 |
| L18 | IDLE·APPROACHING | revision에서 구역 소멸 | EXPIRED | LEVEL_EXPIRE | 미체결 EXPIRED. 캠페인 T1이면 REPLAN |
| L19 | TESTING·HELD·BROKEN_PROV | 구역 소멸 | 유지 + pending_expire | — | 동결 기하로 결과 전이까지 간 뒤 EXPIRED |
| L20 | 임의 | 해당 sTF 봉 GAPPED | 전이 없음(dwell 미증가) | CAPABILITY_GAP | 신규 단계 0. 복구 뒤 늦은 봉을 순서대로 처리(LATE 태그) |
| L21 | IDLE·APPROACHING | 가격이 기록된 a의 반대편에서 발견됨(ACCEPT 없이, 결손 경로) | a := 현재 쪽 | ROLE_UNCERTAIN | `role_uncertain=true`, blocking 유지 |

- **히스테리시스**: 진입은 n_arm 1.5, 이탈은 n_leave 2.0(종가만). TESTING에서 접근 쪽으로 멀어지면 1.0·A에서 DEPART(HELD)가 먼저 잡는다. 그래서 contract의 "TESTING→IDLE" 행은 L06에 흡수했다.
- **멱등성**: 전이 키 = (level_id#sub, sTF, episode_id, transition, bar_close_time). 폴링을 반복해도 no-op이다(T06).

### C-5 특수 경로
| 경로 | 규칙 |
|---|---|
| 한 봉 다중 전이(ENTRY-14) | 범위 기반(L01·L02)을 1m 시간 순서로 먼저 적용한다. 종가 기반 결과는 구역당 1개다. 한 봉이 여러 구역을 관통하면 구역마다 독립으로 처리한다. 1m/5m 결손으로 sTF 봉 범위만 있으면 사건 시각 = 봉 마감이고 **그 봉 안 체결은 0**이다 |
| 장기 TESTING | L09(12봉) → APPROACHING. 카드 TTL이 지난 뒤 레벨이 APPROACHING/TESTING이면 새 TOUCH에서 새 card_id(consume_key = touch_id) |
| 재접촉 | L16(분리 1m 3개, conflict 15) |
| FAILED 뒤 재돌파 | L14 → TESTING → L05(새 break_id) |
| TF 간 상태 충돌 | 같은 level_id라도 1H·4H LSM은 독립이다. 서로 읽지 않는다. 최근 24 sTF봉 안에 다른 sTF에서 반대 분기가 TRIGGERED됐으면 새 카드에 `TF_CONFLICT`를 달고 rank := SECONDARY |
| ORDER_AMBIGUOUS | LSM은 종가 기반이라 쓰지 않는다. 같은 1m 봉 안 체결·stop 순서에만 쓰고, 이때는 stop이 먼저다(`execution/shadow.py` 의미 승계, A12) |
| 접근 성격 | TOUCH 직전 1m 봉 15개로 산출(ORDERLY/PANIC). **R05 전까지 기록만** 하고 SCOUT를 막지 않는다(SAF-19) |

### C-6 결손 자료 태그
| 능력 | 상태 | LSM | 카드 | 캠페인 |
|---|---|---|---|---|
| D1 | MISSING/STALE | 해당 심볼 NOT_READY | 신규 0 | 관리 계속(핀 기하), 증가 0 |
| sTF 봉 | GAPPED | L20 | TTL은 시각 기준으로 진행, 신규 단계 0 | 논지 판정은 복구 즉시 소급(위험 축소), E_rt는 백필로 소급 |
| 15m/5m | GAPPED | 무관 | SCOUT·RB 리테스트 트리거 불가 → CONFIRMATION부터 | — |
| 1m·BOOK | MISSING | TOUCH 시각 = 5m 마감 | SCOUT는 5m 사건만, 페그 없이 경계 고정가, CONVICTION 미승격(T42) | — |
| MARK | STALE | — | feasibility 불가 → CapitalRequest 거절 | 상주 stop 모형. 백필이 5분 이상 안 되면 `PROTECTION_UNVERIFIED` |
| FUNDING | MISSING | — | 비용식 펀딩 = 방향 무관 0.01%/8h 지불 가정(`ESTIMATED`) | 체크포인트 누적도 같은 값 |
| 거시 달력 | 파일 없음 | — | 부팅 실패(`INCOMPLETE_PROFILE`) | — |
| TEXT/LLM | FALLBACK | — | 입력 instrument_ids ∩ CORE에 한해 `llm.fallback_block_s` 동안 SCOUT·신규 카드 보류(SAF-15) | 보호 무영향 |
| kill inbox | 판독 불가 | — | 신규 0(fail-closed) | 보호·축소 허용 |

### C-7 동시 사건 순서 (SAF-09)
- 전순서 키 = `(available_at, class_rank[Authority < Capability < Bar(MO1>W1>D1>4H>1H>15m>5m>1m) < Book < Deriv < Text], symbol_ordinal[BTC,ETH,SOL,XRP,BNB], venue_seq, ingest_seq)`.
- **같은 시각 묶음은 2단계로 처리한다.**
  - ① 상태 적용: 봉·LSM·추세·정렬·BTC 컨텍스트.
  - ② 결정 1회: 캠페인 관리(청산이 신규보다 먼저) → 카드 수명 → 진입 의도 → 공동 배분(§D-4).
- 라이브는 봉 마감 barrier를 둔다(deadline은 I34에서 측정한 뒤 잠근다). 미도착 심볼은 STALE 마스크로 기록하고, 재생도 같은 마스크를 쓴다.
- 결정 경로의 컬렉션은 순서를 보장하는 자료구조(BTreeMap)를 쓴다.

### C-8 재기동 복구
1. checkpoint에서 `LsmState`(동결 기하·계수)와 캠페인 핀을 복원한다.
2. 정지 중 마감된 봉은 순서대로 처리한다(available_at = received_at, LATE).
3. **소급 진입은 0이다.** 정지 중에 시간 상자가 끝난 단계는 게시하지 않는다.
4. **소급 위험 축소는 즉시 한다.** 정지 중 성립한 논지·구조선 청산을 복구 첫 결정에서 실행한다(`*_LATE`).
5. E_rt는 mark 1m 백필로 소급 체결을 판정한다(재생과 같은 체결가).
6. fingerprint 규칙은 §F-12를 따른다.
7. 정합 전 신규는 0이다.

```rust
fn lsm_on_1m(s: &LsmState, v: &ZoneView, b: &Bar1m, p: &LsmPrm) -> (LsmState, Vec<LevelEvent>)
fn lsm_on_stf_close(s: &LsmState, v: &ZoneView, b: &BarStf, trig: &TrigCtx, p: &LsmPrm) -> (LsmState, Vec<LevelEvent>)
// 불변: 결과 전이 ≤1/봉·구역, 에피소드 내 동결 기하 불변, 같은 입력 → 같은 출력, 소비 키 유일
```

---

## §D 카드 수명·충돌 해소

### D-0 카드 생성 입력
- **map_bias와 출처**: D1 방향. D1 ∈ {RANGE, UNKNOWN, TRANSITION}이면 W1을 보고, 그것도 해당하면 NEUTRAL. `map_bias_source` ∈ {D1, W1, RANGE, TRANSITION}이고, D1·W1 중 하나라도 TRANSITION이면 TRANSITION이다(conflict 11).
- **정렬(ENTRY-23)**: flow = 4H 추세다(1H 전용 조항은 삭제).
  - WITH ⇔ 카드 방향 = map_bias ∧ flow ∈ {같음, RANGE}.
  - NEUTRAL ⇔ map_bias = NEUTRAL ∨ flow 반대.
  - AGAINST ⇔ 카드 방향 ≠ map_bias ≠ NEUTRAL.
- **BTC 컨텍스트(ENTRY-12)**: 알트 카드에만 적용한다.
  - 같은 sTF의 BTC가 MAJOR 저항 TESTING/BROKEN_PROV면 알트 롱은 `alignment := min(alignment, NEUTRAL)`이다. 숏은 MAJOR 지지로 미러한다. 순서는 AGAINST < NEUTRAL < WITH다.
  - BTC가 같은 sTF에서 MAJOR 지지 HELD를 확정하면, **rank SECONDARY인 알트 반등(SB) 카드에 SCOUT 예외를 허용**한다(STRATEGY.md:299 한정).
  - PIT 조건: BTC LevelEvent.available_at ≤ 알트 decision_at.
- **성숙도(ENTRY-16)**:
  - 추세 기점 = 현 방향 구조를 연 마지막 반대 확정 스윙(STATE-02 `opposite_structure_confirmed`의 available_at).
  - ① 방향이 TRANSITION으로 깜빡여도 레그 계수는 유지하고, 반대 구조가 확정될 때만 리셋한다.
  - LATE ⇔ 확정 레그 ≥ 3 ∨ 현재 레그 ≥ 2×중앙값. 중앙값은 같은 방향 최근 5개이고, 3개 미만이면 UNKNOWN(아래 표에서 MID로 취급).
  - EXHAUSTED ⇔ LATE ∧ 실패한 연장(직전 임펄스 극점이 이전 스윙을 0.25·A_s 이상 못 넘음 ∨ 레그 목표 구역 BREAK_FAIL) ∧ near_major.
  - near_major ⇔ 가장 가까운 MAJOR 반대 구역까지 ≤ 1.0·A_s.

**rank 전함수(first-match, conflict 11)**: 위 행이 먼저 이긴다. 건강도·성숙도는 카드 sTF 기준이다.

| 순위 | 조건 | SB | SX | RB | RF |
|---|---|---|---|---|---|
| 1 | hazard HIGH ∨ map_bias_source = TRANSITION ∨ TF_CONFLICT | 부 | 부 | 부 | 부 |
| 2 | map_bias = NEUTRAL(출처 RANGE) | 주 | 부 | 부 | 주 |
| 3 | UP ∧ health ∈ {WEAKENING, BROKEN, UNKNOWN} | 부 | 부 | 부 | 부 |
| 4 | UP ∧ HEALTHY ∧ (EXHAUSTED ∨ LATE∧near_major) | 부 | 부 | 부(ACCEPT 뒤에만 의미) | **주** |
| 5 | UP ∧ HEALTHY ∧ (EARLY ∨ MID ∨ UNKNOWN ∨ LATE∧¬near_major) | 주 | 부 | 주 | 부 |
| 3′~5′ | DOWN: 3~5의 완전한 미러(SB↔SX, RB↔RF, MAJOR 저항↔지지) | | | | |

속성 시험 T75: 모든 (map_bias × source × health × maturity × near_major) 조합에서 rank가 하나로 정의되어야 한다.

### D-1 카드 수명 전이표
| 상태 | 사건 | 다음 | 효과 |
|---|---|---|---|
| — | LEVEL_APPROACH(또는 L02 소급) ∧ 활성 레벨 ∧ 여지 게이트 통과(§E-4, 기준가 = 첫 계획 단계의 허용 최악가) ∧ 필수 능력 READY ∧ 중복 가드 통과 | CREATED→ARMED | 짝 2장. 창 안이면 주문만 보류 |
| — | 게이트 실패 | 미생성 | `ROOM_FAIL`·`COST_FAIL` 퍼널 기록(why-not) |
| ARMED | 뷰 기하 변경(APPROACHING 중) | REVISED | 게이트 재실행. 실패하면 INVALIDATED(ROOM) |
| ARMED | 거부형: HELD ∨ 반대 BREAK_FAIL / 돌파형: ACCEPT | TRIGGERED | **미체결 SCOUT 취소**, CONFIRMATION 게시. 짝은 감시자로 |
| ARMED | 짝이 먼저 TRIGGERED ∧ 자기 체결 0 | INVALIDATED(PAIR) | 미체결 취소 |
| ARMED·TRIGGERED | 첫 단계 체결 | 캠페인 OPEN | **관리 카드 생성**(ENTRY-09·MGMT-15). I·E·기하 핀 |
| ARMED(체결 0) | TTL(1H 24 · 4H 30 sTF봉) | EXPIRED | — |
| ARMED(체결 있음, 미TRIGGERED) | TTL | 다음 sTF 종가에 EXIT(`SCOUT_UNCONFIRMED`), 미체결 취소 | 유리한 이탈은 L06 DEPART가 이미 TRIGGERED로 잡으므로 "확인 없는 보유" 상태가 없다(conflict 4) |
| TRIGGERED | 미체결 단계 시간 상자 만료 | 해당 단계 SKIPPED | 재배분 0 |
| 임의 | 캠페인 CLOSED | CLOSED | — |

### D-2 논지 = 짝 발화 (캠페인 핀 미니 LSM)
| 진입 변형 | 체결 시 레벨 단계 | HARD_INVALIDATION 사건(핀 기하) | E 구성용 사망선 I |
|---|---|---|---|
| SB-R·SB-S·SB-F | TESTING/HELD/BREAK_FAIL 뒤 | 하향 ACCEPT_against: BEYOND 종가 #1(RISK) + #2, 사이의 DEAD·FAR_HALF 동결(dwell 3 초과면 BREAK_VOID → HOLD_CHECKPOINT) ∨ RETEST_REJECT(하향 이탈 확인 뒤 [lo−0.15A, lo] 리테스트, 종가 ≤ lo, REJECT 형태) | I = lo − ε |
| RB-R(ACCEPT 전 체결) | TESTING/BROKEN_PROV | sTF HELD(RF 발화) ∨ BREAK_FAIL(종가 ≤ mid) | 가장 먼 사망선 = lo − ε(ACCEPT 뒤 기준) |
| RB(ACCEPT 후) | 뒤집힌 지지 | 하향 ACCEPT_against(2봉) ∨ RETEST_REJECT | lo − ε |
| SX·RF | 미러 | 미러 | hi + ε |

- RISK 뒤 BREAK_FAIL(종가 ≥ mid)이면 RISK를 해제하고 보유를 유지한다. SB에서는 이것이 스프링 CONFIRMATION 자격이다(T50).
- 1봉 사망안은 절제 ⑧, 돌파형 mid 1종가안은 절제 ⑨다(D-23).

### D-3 심볼 안 충돌 해소 (ENTRY-10·MGMT-12)
| 상황 | 규칙 |
|---|---|
| 계좌 모드 | one-way(net) 고정(D-27) |
| 열린 캠페인 + 반대 방향 카드 TRIGGERED | DENY `OPPOSITE_CAMPAIGN_OPEN`(카드는 기록만) |
| 캠페인을 끝낸 LevelEvent로 반대 진입 | 금지. 다음 사건(RETEST_REJECT 등, 새 에피소드)부터 |
| 열린 캠페인의 T1 구역에 진입 카드 | 억제(그 구역은 관리 카드가 소유). PYRAMID ①과 진입 RB가 겹치면 PYRAMID만 |
| 같은 level_id·같은 방향, 다른 sTF | 캠페인 1개. 기존 캠페인 우선, 같은 봉에서 동시면 4H. 늦은 카드는 `HTF_CONFIRMS/LTF_CONFIRMS` 증거로 흡수(R 추가 0) |
| 같은 level_id, ROLE_FLIP 뒤 같은 방향 거부형(SB-F/RF-F) | 돌파형 캠페인이 열려 있으면 억제. 사건은 그 캠페인의 증거로 기록(R 0) |
| 다른 level_id·같은 방향 | 허용. 캠페인·레이어 원장 분리. 합산 비상선 손실 Σq·\|avg−E_rt\|(R 단위) 표시(D-8 측정만, MGMT-13) |
| 위·아래 레벨 동시 ARMED(4장) | 먼저 첫 체결된 방향이 심볼을 점유. 반대는 DENY |
| 중복 키 | (symbol, level_id, side, branch). sTF에 걸쳐 적용 |

### D-4 5심볼 동시 신호 우선순위 (ENTRY-21)
- 결정적 키 = `(rank 주>부, alignment WITH>NEUTRAL>AGAINST, net_room_r 내림차순, sTF 4H>1H, symbol BTC·ETH·SOL·XRP·BNB, card_id)`.
- 공동 feasibility(증거금·청산가 합산) 아래에서 이 순서로 탐욕 배분한다.
- 탈락은 `CAPACITY_RANKED_OUT{순위, 잔여 증거금}`으로 기록한다.
- 수량을 줄여서 통과시키지 않는다(RISK-02).

### D-5 재진입
| 직전 종결 | 같은 level·같은 방향 | 반대 방향 |
|---|---|---|
| HARD_INVALIDATION·EMERGENCY | 같은 에피소드 금지, 새 에피소드의 새 카드만 | 같은 사건 금지, 다음 사건부터 |
| 익절·구조선·HOLD_CHECKPOINT·SCOUT_UNCONFIRMED | 새 TOUCH 에피소드면 허용 | 허용(새 사건) |
| 쿨다운 | 없음(새 확정봉 = 새 사건, STRATEGY.md:599) | 없음 |

### D-6 TTL과 재생성
- TTL은 sTF 봉 마감 시각으로 센다(결손 봉 포함).
- 만료 뒤에도 레벨이 APPROACHING/TESTING이면 새 TOUCH에서 새 card_id를 만든다.
- SCOUT 무장은 (card_id, episode_id)당 1회다. 취소되면 그 에피소드의 SCOUT는 끝나고 CONFIRMATION만 남는다.

```rust
fn card_step(c: &Card, inp: &CardInput, p: &CardPrm) -> (Card, Vec<CardEffect>)     // 상태 3축 분리, revision append-only
fn rank(ctx: &TrendCtx, src: MapBiasSource, kind: CardKind) -> Rank                 // 전함수(T75)
fn arbitrate_symbol(cs: &[CardTrig], camps: &[CampaignView]) -> Vec<Admit|Deny>       // net 방향 ≤1/심볼
fn allocate(cands: &[Cand], acct: &AcctSnap) -> Vec<Grant|Denial>                     // 키 순서 결정적
```

---

## §E 진입 결정

### E-1 단계 × 카드 (post-only. 롱 가격, 숏은 미러)
| 단계 | 카드 | 자격 사건 | 주문 가격 | 시간 상자 | 취소 조건 |
|---|---|---|---|---|---|
| SCOUT 40%(PRIMARY만) | SB | TESTING ∧ (5m R(bar) ∨ 1m SWEEP_RECLAIM: 1m low < lo 뒤 1m 5봉 안에 종가 > lo). SB-S는 BROKEN_PROV 중 5m 종가 > lo | `min(best_bid, hi + 0.15·A, p*)` 페그 | 트리거 5m 3봉 | sTF RISK · 짝 TRIGGERED · TTL · 창 · kill · mark가 E 관통 |
| SCOUT | RB | sTF ∈ {TESTING, BROKEN_PROV↑} ∧ 15m 종가 ≥ hi + ε_trig ∧ departure_ok | `min(best_bid, hi + 0.15·A, p*)`(리테스트 띠) | TRIGGERED·BREAK_FAIL·TTL까지 | 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD · 창 · kill |
| SCOUT | RF / SX | RF: 5m REJECT 미러 ∨ 1m SWEEP_RETURN(1m high > hi 뒤 5봉 안에 종가 < hi). RF-U는 BROKEN_PROV 중 5m 종가 < hi. SX: RB 미러 | `max(best_ask, lo − 0.15·A, p*_short)` | 같음 | 미러 |
| CONFIRMATION 35% | SB·RF | TRIGGERED(HELD ∨ 반대 BREAK_FAIL) | SCOUT와 같은 페그 | 1 sTF봉 | 위 + 단계 여지 재검사 실패 |
| CONFIRMATION | RB·SX | TRIGGERED(ACCEPT) | `min(best_bid, hi + 0.15·A, p*)`(뒤집힌 구역 띠) | 1 sTF봉 | 같음 |
| CONVICTION 25% | 전부 | TRIGGERED ∧ **sTF 새 HL(k_trail) 확정 > I** ∧ 현재가가 사전 등록 build zone [hi, hi + 0.5·A] 안 | `min(best_bid, build_zone_hi, p*)` | 1 sTF봉 | 위 + RISK. "첫 소구역 CLOSE_BREAK" 자격은 삭제(ENTRY-11) |

공통 규칙:
- SECONDARY 카드는 SCOUT를 뺀다(미사용 40%는 재배분하지 않음. 예외는 §D-0).
- 각 단계는 별도 CapitalRequest이고, **실제 지정가로 §E-4 게이트를 다시 돌린다.** 실패하면 SKIPPED다(가격 조정·재배분 없음).
- T33은 "시장가·돌파 봉 종가 추격 금지"로 한정한다. 리테스트 띠의 passive 지정가는 sTF TESTING·BROKEN_PROV 중에도 허용한다(ENTRY-01 검증자).
- ENTRY-01 검증자 (1)은 "15m RETEST_HOLD 확인 뒤 게시"였다. 이 설계는 "15m CLOSE_BREAK + 이탈 확인 뒤 띠에 resting"으로 바꿨다. 이유: 확인 뒤 게시하면 두 번째 하락이 있어야 체결된다. 확인 뒤 게시안은 절제 ⑩의 한 변형으로 둔다.

### E-2 논지선 I와 비상선 E
```
I_long = lo − ε (핀 기하), I_short = hi + ε
E_long = min(I_long, sweep_low_since_TOUCH) − max(m·A_pin, tick),  m = 0.5
E_short = max(I_short, sweep_high_since_TOUCH) + max(m·A_pin, tick)
산출 = 단계 주문 게시 시점. 게시~체결 사이 스윕이 E 산출값보다 깊어지면 cancel/replace로 E·q 재산출 + 게이트 재실행(실패 → 취소).
       mark가 E 관통 → 주문 취소. 첫 체결 시 E 동결, 이후 enforce_no_retreat(position/stops.py:27)로 조이기만.
불변: |entry − E| > |entry − I| + tick. 위반 = INCOMPLETE_PROFILE
```
- 원식(구역 밖 + 0.75·ATR)은 ε = 0.25·A일 때 이 식과 같다.
- 카드 표의 세 가지 표현(STRATEGY.md:341, :355·:369, :383)과 SC-CORE :328, MGMT-05 :591을 이 식 하나로 대체한다(ENTRY-04·MGMT-02·SAF-04 검증자).
- 게시 시점과 체결 시점 사이의 스윕 심화 규칙은 "세 안 공통 오류 14"를 정정한 것이다.

### E-3 사이징 (ENTRY-03·MGMT-01·MGMT-16·MGMT-20·SAF-05)
```
u(P)      = |P − E| + slip + f_m·P + f_t·E              // 진입 maker, 비상 청산 taker
slip      = max(spread_p95, 0.5·ATR_1m);  1m 결손: 0.2·ATR_5m
R0_plan   = r_fraction(1%) × Equity_snapshot(첫 CapitalRequest) × m_align{1.0,0.7,0.5} × m_rank{1.0,0.7}   // 클램프 없음, 불변
q_stage   = floor_step( R0_plan × s_stage / u(P_stage) ),  s = 0.40/0.35/0.25
R_filled  = Σ_체결 q_i · u_i  ≤ R0_plan          // PYRAMID 한도 기준. 미체결 BUILD 예산 이월 금지
최소수량·MIN_NOTIONAL(BTC 50·ETH 20 USDT, §21-3) 미달 → 레그 폐기
복기 기록: R_E(위 분모)와 R_I(|P − I| 분모) 둘 다
```
- "EVENT_WINDOW ×0.5"와 "곱 하한 0.25"는 삭제한다.
- 갭·급변으로 E 너머에서 체결되면 `PROTECTION_SLIPPAGE_EXCESS`로 기록한다(T46).

### E-4 비용·여지 게이트, room-limit 가격, 기대값
```
target(P)     = |T1_near − P|
cost(P)       = f_m·P + f_t·T1_near + slip + fund_rate·P,  fund_rate = max(0, f_pay_est) × H_exp/8h
                (H_exp = cost.expected_hold_bars × sTF 시간; 추정 없음 → 0.01%/8h 방향 무관 지불 가정)
net_room_r(P) = (target − cost) / u(P)
통과 ⇔ net_room_r ≥ room_min_r[align] (WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2) ∧ target ≥ 3·cost
p*_long  = [T1_near(1−f_t) − slip + r·(E(1−f_t) − slip)] / [1 + f_m + fund_rate + r(1+f_m)]
p*_short = [T1_near(1+f_t) + slip + r·(E(1+f_t) + slip)] / [1 − f_m − fund_rate + r(1−f_m)]
그리고 3·cost 하한: p ≤ [T1_near(1 − 3f_t) − 3·slip] / (1 + 3f_m + 3·fund_rate) (롱)
모든 진입·추가 주문가 ≤ min(cap, p*) (롱) — INV-17
```
- 수수료는 `app/fees.py:57~58`의 taker 0.0005 / maker 0.0002다.
- 비용은 한 번만 센다. 진입 수수료는 손실 쪽(u)과 이익 쪽(cost)에 각각 한 번씩 들어가는 것이 정확한 회계다. edge 안의 G3·유도식 재차감은 뺐다(오류 10).
- p*는 p에 비례하는 수수료·펀딩을 포함한 정확한 선형해다(trader 근사 오류 15 정정).

**손익분기 적중률** p_be = L/(L + W). W = net_room_r, L = 평균 손실(R_E 단위):

| W | L = 1.0(전부 E) | L = 0.75(2봉 사망 평균 가정) |
|---|---|---|
| 0.6 | 62.5% | 55.6% |
| 0.8 | 55.6% | 48.4% |
| 1.0 | 50.0% | 42.9% |
| 1.2 | 45.5% | 38.5% |
| 1.6 | 38.5% | 31.9% |

게이트는 W의 하한만 보장하는 필요조건이다. 러너 기여는 넣지 않았다. 실측 PB01 승률 30.98%(05_weekend:51, edge 인용) 기준으로는 러너 없이는 어떤 문턱도 손익분기가 아니다. 실제 p·L̄·러너 기여는 I33 1급 지표로 측정한다.

### E-5 주문 위생과 체결 모형
| 항목 | 규칙 |
|---|---|
| 게시 | post-only. 시간 상자 안에서 최우선 호가에 페그로 재호가하되 상한은 min(cap, p*). post-only 거절이면 다음 틱에 재페그 |
| TRIGGERED | 미체결 SCOUT 취소 → CONFIRMATION만 게시(같은 가격에 75% 적층 방지) |
| 스윕 심화 | E-2(cancel/replace) |
| 체결 3-arm | TOB(가격 도달) · trade-through(가격을 관통해야 체결, **보수 arm**) · 큐 모형(aggTrades READY 구간만) |
| taker | 기본 0(D-31). EXEC-02 maker 체결확률이 "측정됨"인 셀의 실험 arm만 |
| EXIT 내부 순서 | 증가 주문 취소 → reduce-only 청산 → 보호 재무장(EXEC-04) |

### E-6 청산 실행 가능성 (MGMT-03)
- 조건: `|P̄ − liq(Σq, P̄, margin, MMR, cum)| ≥ |P̄ − E_rt| + stress_slip + 0.5·A_s`.
- 레이어를 추가할 때와 같은 심볼의 다른 캠페인까지 합산해 다시 검사한다.
- 위반이면 `LIQ_BEFORE_EMERGENCY`다. `isolated_stop_leverage_cap`의 planned stop 인자는 E다.
- `risk.liq_distance_k 3`은 삭제한다(STRATEGY.md:913).

### E-7 창과 결손에서의 진입
- 거시 창 안에서는 모든 위험 증가가 0이다. 창이 시작되면 걸려 있던 증가 주문을 취소한다.
- 창 안에서 생긴 자격 사건은 소비하지 않는다. 창 종료 뒤 첫 sTF 종가에서 다시 평가하고, 시간 상자는 그때부터 센다.
- 결손은 §C-6을 따른다.

### E-8 1급 사전 등록 지표 (graft: edge §E-5)
| 지표 | 정의 | 용도 |
|---|---|---|
| p_fill(카드·단계·배치) | 체결 수 / 주문 수 | 배치 절제 ⑩ |
| AS(역선택) | E[R_cf \| 미체결] − E[R \| 체결]. R_cf = 트리거 시점 taker 역사실 | AS > 0이면 체결이 실패 경로에 몰림 |
| 단계 EV | p_fill·(E[R\|체결] − c_m) 대 E[R_taker] − c_t | taker 후보 판정(측정 셀만) |
| 구축률 | R_filled / R0_plan 분포 | 단계 진입 실현성(절제 ③) |
| 역사실 MFE/MAE | 미체결 주문의 이후 경로 | ENTRY-19 |
| 포획률·반납률 | 실현 / peak MFE | MGMT-07(규칙 아닌 지표) |

```rust
fn emergency_line(side: Side, i: Px, sweep: Option<Px>, a_pin: Px, p: &MgmtPrm) -> Px
fn room_gate(side: Side, basis: Px, e: Px, t1_near: Px, cost: &CostModel, align: Align, p: &CardPrm) -> Result<Room, Denial>
fn room_limit_price(side: Side, t1_near: Px, e: Px, cost: &CostModel, r: f64) -> Px     // 정확 선형해
fn size_stage(r0_plan: Cash, s: f64, px: Px, e: Px, cost: &CostModel, inst: &Instrument) -> Result<Qty, Denial>
fn liq_feasible(pos: &AggPos, e_rt: Px, stress: Px, a: Px, meta: &Bracket) -> Result<(), Denial>
```

---

## §F 포지션 관리 결정표

### F-1 입력 축과 thesis health 4층
- 입력 축: thesis health × T1 사건 {NONE, APPROACH, NEAR_REJECT, TOUCH, REJECT(HELD), CLOSE_BREAK, ACCEPT, RETEST_HOLD, BREAK_FAIL, EXPIRE, LEAVE} × 정렬 {WITH, NEUTRAL, AGAINST} × 빌드 {SCOUT_ONLY, BUILDING, BUILT, PYRAMIDED(n)}
- 보조 입력: 보호 상태, 권한(kill), 능력, 창, 앵커 RISK, 타이머(TTL·checkpoint), R_E 손익 부호.

| 층 | 술어 | 행동 |
|---|---|---|
| EMERGENCY_FAIL | mark 1m high/low가 E_rt 관통 ∨ 청산 버퍼 위반 ∨ 보호 DEGRADED ≥ 5분 | EXIT 전량 |
| HARD_INVALIDATION | §D-2 짝 발화 ∨ 종가가 S_close 너머 ∨ SCOUT_UNCONFIRMED ∨ 상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1) ∨ 체크포인트 EXIT ∨ KILL_FLATTEN | EXIT 전량 |
| THESIS_DEGRADE | 앵커 RISK(1봉 반대 돌파) · flow·OI·펀딩 약화 · 정렬 강등 · room 재검사 실패 | 증가 취소, 신규 0, HOLD(청산 아님) |
| CONTINUATION_PROOF | sTF 새 HL(k_trail) · T ACCEPT · RETEST_HOLD · PULLBACK_RESUME | ratchet, PYRAMID 후보 |

### F-2 보호 2선 계약 (MGMT-05, SAF-06, SAF-17)
| 선 | 발동 | 초기값 | ratchet(후퇴 금지) |
|---|---|---|---|
| S_close | sTF 확정 종가 1봉이 선 너머 | 없음(초기 사망은 §D-2 2봉 규칙) | 새 k_trail 스윙: `max(S, 저점 − ε)` · T ACCEPT(2봉): `max(S, T.lo − ε)` · PROMOTE: 같음 · 규칙 C 유지 시 `max(S, S_cand)` |
| E_rt | mark 1m high/low 관통(거래소 상주 STOP_MARKET, workingType=MARK 모형) | §E-2의 E | `max(E_rt, S_close − 0.5·A_pin)` |

- `ProtectionState{close_stop, realtime_stop}`이고, 각 필드가 자기 no-retreat version과 CAS를 가진다.
- 체결가는 min(E_rt, 관통 1m 봉 시가) − 비관 slip이다(롱).
- 라이브는 WS mark → REST premiumIndex 순서로 쓴다. 결손 구간은 복구 뒤 markPriceKlines 1m으로 소급 판정한다(이 호스트의 REST 응답은 미확인이고, lead 실측으로 markPrice WS는 0이다).
- 재생은 같은 1m mark 시리즈를 쓴다. 과거 mark가 없으면 last 1m을 `B_RECONSTRUCTED`로 쓴다(가정).
- 보호 판정기는 `crypto-shadow::protection`의 순수 함수다. map·scenario·campaign에 의존하지 않고 supervisor의 별도 task에서 돈다.
- ratchet 사건에서 시간·R·MFE는 제외한다(D-2). `proof_r`는 삭제한다(MGMT-17).

### F-3 결정 목록 (first-match, 평가마다 결정 묶음 1개)
우선순위 문자열은 하나다(MGMT-19 검증자). §2:176·MGMT-06:595·§20-1에 같은 문자열을 쓴다.
**`회계·권한·보호 이상 → EMERGENCY → HARD_INVALIDATION → 미체결 증가 주문 정리 → 감축 → 보호 조정 → 승격/재계획 → 신규/추가`** (KILL_FLATTEN은 "권한"에 속한다)

| # | 조건 | 행동 묶음 | reason |
|---|---|---|---|
| R0 | 원장·재고 불일치, 정합 대기 | RECONCILE: 증가 0, 보호 유지, reduce-only 허용 | ACCOUNTING |
| R1 | KILL_FLATTEN 래치 | 전 미체결 취소 → reduce-only EXIT | KILL_FLATTEN |
| R2 | E_rt 관통(보호 판정기) | stop 체결 기장 | EMERGENCY |
| R3 | 청산 버퍼 위반 | REDUCE → feasible까지, 불가하면 EXIT | MARGIN |
| R4 | 보호 PENDING/DEGRADED(< 5분) | 재무장, 증가 0 | PROTECTION_DEBT |
| R5 | §D-2 짝 발화 | 증가 취소 → EXIT | THESIS |
| R6 | 종가가 S_close 너머 | 증가 취소 → EXIT | STRUCTURE_STOP |
| R7 | 상위 TF 반대 구조 CONFIRMED | EXIT | HTF_REVERSAL |
| R8 | TTL ∧ 미TRIGGERED ∧ 재고 있음 | 이번 sTF 종가에 EXIT | SCOUT_UNCONFIRMED |
| R9 | 앵커 RISK | BUILD·PYRAMID 미체결 취소, HOLD | RISK |
| R10 | KILL_ENTRIES · DATA_GAP · 창 · LLM 폴백 · UNKNOWN_UNSUPPORTED | 증가 주문 취소. 아래 감축·보호 행은 계속 평가하고 증가 행(R14·R15·R16)만 차단 | 해당 사유 |
| R11 | T 사건(§F-4) | 매트릭스 칸 | T_* |
| R12 | HOLD_CHECKPOINT 발화(§F-8) | checkpoint_decide | CHECKPOINT |
| R13 | 새 k_trail 스윙 확정 | ADJUST_PROTECTION | RATCHET |
| R14 | PROMOTE 조건(§F-10) | ScenarioChangeRequest(PROMOTE) | PROMOTE |
| R15 | PULLBACK_RESUME ∧ PYRAMID 적격 | PYRAMID ② CapitalRequest | PYRAMID |
| R16 | BUILD 단계 자격(§E-1) | BUILD CapitalRequest | BUILD |
| R17 | T EXPIRE ∨ 진입 띠와 T 사이 새 blocking | REPLAN(T := 다음 blocking), 보호 불변 | REPLAN |
| R18 | THESIS_DEGRADE 단독 | HOLD, ADD_BLOCK | DEGRADE |
| R19 | 그 외 | HOLD | — |

- 호환 묶음은 {REDUCE + ADJUST_PROTECTION}, {CANCEL + EXIT}, {REPLAN + ADJUST_PROTECTION}뿐이다. 감축이 있는 묶음에는 증가를 넣지 않는다.
- SCOUT_ONLY·BUILDING 상태에서는 R11 처리 전에 미체결 BUILD를 먼저 취소한다.

### F-4 T 사건 × 정렬 매트릭스 (롱, 숏은 미러. T = 현재 관리 목표 T1, 연장 후 T_k)
| T 사건 | WITH(TACTICAL 40 / 러너 60) | NEUTRAL(60 / 40) | AGAINST(100 / 0) |
|---|---|---|---|
| 첫 체결 또는 APPROACH | TACTICAL 몫을 `T_near + 0.10·A_pin`에 post-only resting(현재 재고 기준) | 같음 | 전량 resting |
| **T1_NEAR_REJECT**: T까지 ≤ n_arm·A_pin ∧ T 미터치 ∧ sTF 봉 CLV = (c−low)/(high−low) ≤ 0.3 | TACTICAL 미체결분을 post-only 매도 `max(best_ask, c − 0.25·A_pin)`, 1 sTF봉 → 러너는 아래 REJECT 규칙 | 같음 | 전량 |
| TOUCH(resting 체결) | REDUCE 기장 | 같음 | 전량 → CLOSED |
| REJECT(HELD) | **규칙 C**: `S_cand = 평단 위 최근 k_trail 확정 HL − ε`. S_cand ≥ 평단 + c_rt이면 러너 유지, S := max(S, S_cand), E_rt 갱신. 아니면 러너 EXIT(marketable reduce-only) | 같음 | (이미 전량) |
| CLOSE_BREAK | HOLD, resting 유지, 추가 0 | 같음 | — |
| ACCEPT(2봉) | S := max(S, T.lo − ε). 남은 resting 취소. REPLAN(T := 다음 blocking, 관리 카드 재생성). PYRAMID ① resting 게시(§F-6) | 같음 + PROMOTE 검사 | — |
| ACCEPT 뒤 리테스트 봉 | 체결된 PYRAMID ①은 RETEST_HOLD 종가에서 확정. 종가 ≤ 뒤집힌 구역 mid면 레이어만 EXIT(`PYRAMID_RETEST_FAIL`) | PROMOTE 뒤에만 | — |
| BREAK_FAIL | 러너 절반 실현 + S := max(S, k_trail 스윙 − ε) | 러너 전량 실현 | — |
| 한 봉 다중 관통(T와 T+1 동시 ACCEPT) | S := 통과 구역 중 가장 높은 T.lo − ε | 같음 | — |
| LEAVE(도달 전 반대로 이탈) | HOLD(보호가 담당) | 같음 | 같음 |

- 러너 규칙 대안(절제 ⑦): A 원안(직전 HL − ε로 유지), B 사건형 BE(S := max(S, 평단 + c_rt)), 하위 TF 트레일(D-14와 충돌하므로 arm 전용).

### F-5 익절·러너·목표 연장
- TACTICAL 비율 = 1 − runner_fraction(WITH 0.6 · NEUTRAL 0.4 · AGAINST 0, STRATEGY.md:915). 매 T 사건에서 **현재 재고**에 적용한다(기하 감쇠).
- 러너는 걸어 두지 않는다. REJECT·BREAK_FAIL·S_close·E_rt 사건으로만 처리한다(MGMT-11 검증자).
- 목표 연장은 T ACCEPT에서만 한다. BLUE_SKY는 가상 목표에 TACTICAL을 걸고 러너는 k_trail 트레일로 둔다. `진입가 × 배수` 목표는 금지한다.

### F-6 PYRAMID (MGMT-06·16)
```
적격: (WITH ∨ PROMOTED) ∧ R_E 손익 > 0 ∧ ¬EXHAUSTED ∧ T 비PROVISIONAL ∧ 새 T 기준 net_room_r ≥ room_min_r
      ∧ 창 밖 ∧ PROTECTED ∧ 미체결 BUILD 회수 완료 ∧ n < 2 ∧ 독립 continuation 사건 1회당 1회 ∧ ¬kill
가격: ① T ACCEPT 뒤 뒤집힌 구역 띠 min(best_bid, T.hi + 0.10·A_pin, p*), 시간 상자 3 sTF봉
      ② PULLBACK_RESUME 뒤 조정 내부 LH + 0.10·A_pin (상한 +0.15·A_pin, p*), 1 sTF봉
레이어: q_add·(|P_add − E_rt| + slip) + f_m·P_add + f_t·E_rt·q_add + funding_add ≤ 0.5 × R_filled × 0.5^(n−1)
        (1차 ≤ 0.5·R_filled, 2차 ≤ 0.25·R_filled — RISK-04 loss_from_now 증가 상한)
캠페인(롱): Σq_i·(P_i − E_rt) + slip·Σq + exit_cost ≤ R0_plan   (숏: Σq_i·(E_rt − P_i) …)
"직전 레이어 × 0.5" 수량 표현 삭제 — mgmt.add_ratio = 위험 감쇠율. NEUTRAL은 PROMOTE 전 PYRAMID 0
```

### F-7 수익 반납 제어 (수치 규칙 모음)
1. TACTICAL은 T 안쪽 resting maker로 확정 실현한다.
2. T 직전에서 거부되면 T1_NEAR_REJECT가 TACTICAL을 회수한다.
3. T REJECT 때 구조 없는 러너는 0으로 만든다(규칙 C).
4. T ACCEPT면 S ≥ T.lo − ε이다.
5. 봉 중간 반납 상한은 S_close − E_rt = 0.5·A_pin + slip이다.
6. 트레일은 k_trail(2) 확정 sTF 스윙 − ε이다. 지도 k=4보다 빨라 급등 구간의 무이동 문제에 대응한다(MGMT-07 (b)).
7. HOLD_CHECKPOINT(§F-8).

고정 %·R giveback은 두지 않는다. §23-4의 "타임스톱"은 HOLD_CHECKPOINT로 **채택**하고, "MFE 반납 20~40%"는 **규칙으로는 기각**하며 지표로만 쓴다(MGMT-07 fix 5).

### F-8 HOLD_CHECKPOINT (MGMT-09·10 병합)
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
- STRATEGY.md:1827(§20-5)의 없는 "MGMT-06 체크포인트" 참조와 :1150·:1207의 "TTL·T1 사건으로 대체" 문구를 이 조항으로 바꾼다.

### F-9 이벤트·펀딩·거시 vintage
- 창의 원천은 SCHEDULED_MACRO만이다. CPI·NFP·PCE는 −5/+15분, FOMC 성명·회견은 −15/+30분이다(D-30. 45분은 §18-2 근거 밖이고, GDP·ISM은 초기 집합에서 뺐다).
- 창 안: 위험 증가 0. EXIT·EMERGENCY·REDUCE·TACTICAL·ADJUST_PROTECTION은 정상 실행한다. STATE-05·§18·§21-1·A20의 문구를 하나로 맞춘다. MGMT-08 검증자안의 "CONFIRMATION ×0.5"는 기각한다.
- 펀딩 정산은 창이 아니다. 비용식(§E-4)과 체크포인트 누적에만 쓴다. 1h 주기로 바뀌면 n_settle만 바뀐다.
- §18-2의 "이벤트 전 트레일 확대"는 no-retreat 위반이므로 삭제한다. "레드폴더 15분 전 BE 미도달 = 플랫"은 RESEARCH_CANDIDATE로 둔다.
- §18-0에 한 줄을 추가한다(SAF-07): actual = 초판, available_at = 공식 발표 시각. 최신 vintage는 금지한다(ALFRED realtime_start ≤ 발표 시각 또는 발표 당시 저장본만). T48은 R06 착수 조건이다.

### F-10 승격·재계획 (MGMT-11)
- **PROMOTE** ⇔ 현재 T 에피소드 ACCEPT ∧ 진입 정렬 ∈ {NEUTRAL, RANGE} ∧ 현재 sTF 마감(D1 마감 포함) 기준 정렬 = WITH ∧ 러너 > 0.
  - campaign이 `ScenarioChangeRequest(PROMOTE)`를 내고, scenario reducer가 revision을 쓴다.
  - 러너 정책을 WITH로, PYRAMID를 허용으로 바꾸고, S := max(S, T.lo − ε)로 올린다.
  - R0_plan, 실현손익, campaign_id, entry_card_pin은 불변이다. §2 승격 정의(:165)는 "목표·러너·**보호선** 갱신"으로 고친다.
- AGAINST는 T1 전량 resting이라 러너가 0이므로 **PROMOTE 대상이 아니다**(옵션 (a)). T35의 대상은 "NEUTRAL·레인지 캠페인의 러너 잔존분"으로 한정한다. 50% resting + 50% REJECT 조건부안은 절제 ⑬이다.
- MGMT-06(:596)의 "09-18 = PROMOTE fixture" 서술은 삭제한다. PROMOTE는 합성 fixture(§I-2)로 시험한다.

### F-11 청산 사유 (닫힌 집합)
`KILL_FLATTEN · EMERGENCY · MARGIN · THESIS{ACCEPT_AGAINST|BREAK_FAIL|PAIR_HELD|RETEST_REJECT|RETEST_HOLD_AGAINST} · STRUCTURE_STOP · HTF_REVERSAL · SCOUT_UNCONFIRMED · TACTICAL_TP · T1_NEAR_REJECT · T1_REJECT_RUNNER · T1_FULL(AGAINST) · T1_BREAK_FAIL{HALF|ALL} · PYRAMID_RETEST_FAIL · CHECKPOINT{REDUCE|EXIT}` + 복구 접미사 `_LATE`.

비용 예산 초과는 체크포인트 발화 조건이지 청산 사유가 아니다. `UNKNOWN_UNSUPPORTED`는 보호만 유지하고 신규 0이다.

### F-12 kill·권한·fingerprint·독소 사건·LLM·D-8
| 사건 | 동작 |
|---|---|
| KILL_ENTRIES | shadow 경계에서 모든 위험 증가 의도 거절(`approval.kill_epoch == current`, reduce-only·보호는 면제). 증가 방향 미체결 취소. 관리·감축·ratchet·TACTICAL 정상. 카드는 계산해 why-not에 기록 |
| KILL_FLATTEN | 위 + 전 캠페인 reduce-only EXIT. 래치 유지. 해제 = `kill-clear`(대표님) |
| 텔레그램 /kill 기본 매핑 | KILL_FLATTEN(현행 의미 보존: kill.py:148 `DEFAULT_EXIT_FLATTEN_PREFIXES = frozenset({MANUAL_KILL_REASON_PREFIX, "daily_loss:"})`). ctl status 실측 "다음 manage tick에 전 포지션 청산"과 일치(D-28) |
| 입력 경로 | **1개**. 현행 ctl은 `bot start|stop|restart|status`뿐이고(ctl:4), crypto_ctl.py는 kill을 읽기만 한다(`kill_state()`:570, `kill_flattens()`:599). 정본 명령은 `python3 -m auto_trade.app kill-manual/kill-clear`(app/__main__.py:7·9). 권장: 이 CLI가 dual-run 동안 Arm A 저장소와 v3 command inbox에 차례로 기록하도록 확장(I34). 대안: ctl kill 신설. 둘 다 AGENTS §1·§13 문구 변경이 필요해 대표님 지시 사항. contract §F-12의 "`./ctl kill` 한 곳"은 존재하지 않는 경로라 정정 |
| D-8 B군 | `manual_kill·thesis_invalidation·data_eligibility·liquidity_eligibility·duplicate_guard` 접두 키가 있으면 부팅 실패. 설정 키가 아니라 코드 불변식(SAF-03) |
| fingerprint | config_hash만 다르면 핀 config로 관리를 계속한다. engine·schema·campaign_policy가 다르면 PROTECT_ONLY(S_close·E_rt·논지 규칙 핀 유지, 증가 0, 알림) → explicit migration으로 해제(MGMT-18) |
| 독소 사건 | 같은 event_id에서 3회 panic이면 `EventQuarantined{event_id, symbol, panic_hash}`. 해당 심볼의 scenario/campaign reducer만 동결하고 보호 판정·알림은 계속. 재생 hash에 격리 사실 포함(SAF-17) |
| LLM 폴백 | 입력 instrument_ids ∩ CORE에 한정해 `llm.fallback_block_s` 동안 SCOUT·신규 카드 보류. 교집합이 비면 알림만. 보호·축소 무영향. 역사 재생은 TEXT capability = MISSING(차단 아님)(SAF-15) |

```rust
fn manage_decide(c: &CampaignView, inp: &ManageInputs, p: &MgmtPrm) -> DecisionBundle   // first-match, 마지막 행 HOLD
fn protection_eval(ps: &ProtectionState, mark_1m: &[MarkBar], p: &ExecPrm) -> Option<StopFill>
fn pyramid_check(c: &CampaignView, add: &AddPlan, p: &MgmtPrm) -> Result<Grant, Denial>
fn checkpoint_decide(c: &CampaignView, mark: Px, p: &MgmtPrm) -> Hold|Reduce|Exit
```

---

## §G 불변식과 새 반례

### G-1 불변식
| # | 불변식 |
|---|---|
| I1 | 판단 입력은 전부 available_at ≤ decision_at |
| I2 | 같은 Tape·fingerprint → 같은 LevelEvent·카드 revision·결정·체결·회계(T38·T92) |
| I3 | 에피소드 기하는 TOUCH부터 결과 전이까지 불변. 캠페인 핀 기하는 영구 불변 |
| I4 | (구역, sTF, 에피소드, 봉)당 종가 기반 결과 전이 ≤ 1. 전이 키 멱등 |
| I5 | \|entry − E\| > \|entry − I\| + tick |
| I6 | S_close·E_rt 후퇴 0(CAS·version) |
| I7 | R_filled ≤ R0_plan. PYRAMID 두 제약 |
| I8 | 심볼당 net 방향 ≤ 1. 같은 사건 역전 0 |
| I9 | T1 = 상대 위치 기준 가장 가까운 blocking의 근접 경계. 여지 미달이면 카드 0 |
| I10 | 모든 OPEN 캠페인은 관리 카드를 가짐 |
| I11 | 관리 결정 목록은 전함수 |
| I12 | 창 안 위험 증가 0. 창은 감축·보호를 막지 않음 |
| I13 | 결손은 태그일 뿐 0·NEUTRAL이 아님 |
| I14 | CORE 5만. evidence_score는 크기에 쓰지 않음(EVID-04 전) |
| I15 | 복구 시 소급 진입 0, 소급 위험 축소 즉시 |
| I16 | `RiskApproval`은 campaign::approval의 비공개 생성자로만 만든다. shadow 입력은 `ApprovedOrderIntent{intent_hash, kill_epoch, expiry, reservation_id}`뿐 |
| I17 | 모든 진입·추가 주문가 ≤ min(cap, p*)(롱) / ≥ max(floor, p*_short) |
| I18 | TACTICAL + 러너 + 실현 = 체결 재고 |
| I19 | D-8 B군은 설정 키가 없는 코드 불변식 |
| I20 | 보호 판정기는 map·scenario·campaign reducer와 독립 |

### G-2 새 반례 (T43~T49는 SAF 번호 그대로, T50부터 신규)
| T | 주입 → 기대 |
|---|---|
| T43 | BUILD 대기 중 KILL_ENTRIES → 증가 취소, 신규 0, 보호·TACTICAL 유지 |
| T44 | 승인 뒤 kill_epoch 증가 → 효과 거절(reduce-only 통과) |
| T45 | 비핵심 심볼 의도 → `SYMBOL_NOT_ALLOWED` |
| T46 | 전 단계 체결 뒤 (a) E 체결 (b) 종가 관통 청산 → 손실 ≤ R0_plan×(1+slip_allow). 초과는 `PROTECTION_SLIPPAGE_EXCESS` 기록 |
| T47 | mark WS 0 + REST timeout 중 E 관통 → 복구 뒤 소급 체결, 재생과 같은 체결가 |
| T48 | 거시 actual 수정치 → 발표 시각 결정에 미포함(R06 착수 조건) |
| T49 | 반응·등급을 미래 창으로 소급 → 불가, revision 시계열로만 |
| T50 | SB 보유, sTF 1봉 BEYOND 하향 → 다음 종가 ≥ mid → 보유 유지, 스프링 CONFIRMATION(T32b) |
| T51 | D1 멤버 구역을 쓰는 1H SB, 윅이 I와 E 사이 → 보유. 종가 R(bar)면 HELD |
| T52 | HELD → 재접촉 → 2봉 BEYOND 하향 → SB EXIT. 같은 사건의 SX 진입 0, 다음 RETEST_REJECT에서만 |
| T53 | BREAK_FAIL → 새 BEYOND → 새 break_id → ACCEPT → RB TRIGGERED |
| T54 | BROKEN_PROV 뒤 DEAD / FAR_HALF / ≤ mid 종가 → 동결 / 동결 / BREAK_FAIL |
| T55 | BROKEN_PROV dwell 3(DEAD 포함) → BREAK_VOID → TESTING. 체결분 HOLD_CHECKPOINT |
| T56 | TESTING 12봉 무결과 → APPROACHING. 다음 TOUCH = 새 에피소드 |
| T57 | APPROACHING 종가 거리 > n_leave → IDLE |
| T58 | TESTING, 형태 없이 접근 쪽으로 1.0·A 이탈 → HELD(DEPART) → 거부형 TRIGGERED |
| T59 | SCOUT 체결, 형태·DEPART 없이 TTL → 다음 sTF 종가 EXIT(`SCOUT_UNCONFIRMED`) |
| T60 | TTL 만료 뒤 새 TOUCH → 새 card_id |
| T61 | 09-18 13:00 1H 봉(구역 5개 관통) → 구역별 독립 전이(§I-1a). sTF 범위만 있으면 봉 안 체결 0 |
| T62 | 에피소드 중 ATR 급변·병합 → 동결 기하·계수 승계, 같은 hash |
| T63 | 비용 하한에 못 미치는 가까운 MINOR blocking → 카드 미생성(건너뛰기 0) |
| T64 | 거부형: 미확정 접근 기원 고점이 진입 위 24 USD → T1 = 그 고점 → 미생성 |
| T65 | 돌파형: 접근 기원 극점 미적용 |
| T66 | 진입 띠와 T1 사이 새 blocking 확정 → 카드 REVISED / 캠페인 REPLAN |
| T67 | CONVICTION 지정가 여지 재검사 실패 → SKIPPED, 재배분 0 |
| T68 | TRIGGERED 순간 미체결 SCOUT 취소, CONFIRMATION만 게시 |
| T69 | SECONDARY 카드 → SCOUT 0. 예외는 BTC MAJOR 지지 HELD 알트 반등 SECONDARY만 |
| T70 | 롱 캠페인 중 반대 카드 TRIGGERED → DENY `OPPOSITE_CAMPAIGN_OPEN` |
| T71 | 열린 캠페인 T1 구역의 진입 RB와 PYRAMID ① 동시 → PYRAMID만 |
| T72 | 같은 level_id에 1H·4H 롱 → 캠페인 1개. 늦은 쪽은 증거 흡수(R 0), 같은 봉이면 4H |
| T73 | 5심볼 동시 HELD, 증거금 3개분 → 매 재생 같은 3개 + `CAPACITY_RANKED_OUT` |
| T74 | BTC 1H MAJOR 저항 TESTING + ETH AGAINST 롱 → AGAINST 유지 |
| T75 | rank 함수 전 조합 정의(속성) |
| T76 | LATE 뒤 EMA 깜빡임 → 레그 수 유지 |
| T77 | 위쪽에 blocking 후보 4종 혼재 → T1 = 가장 가까운 blocking |
| T78 | τ 필터: sTF 같은 TF MINOR만 제거. 4H PH 78,314.9 유형은 유지 |
| T79 | T1 REJECT: 평단 위 확정 HL 없음 → 러너 EXIT / 있음 → S := S_cand 유지 |
| T80 | T1_NEAR_REJECT(CLV ≤ 0.3, 미터치) → TACTICAL 미체결분 post-only 실현 |
| T81 | T1 ACCEPT 2봉(리테스트 없음) → S ≥ T1.lo − ε |
| T82 | 구조 ratchet 뒤 봉 중 급락 → E_rt(= S − 0.5·A_pin)에서 체결 |
| T83 | 잠긴 이익을 넘는 위험의 PYRAMID → 거절. 미체결 BUILD 예산 이월 → 거절 |
| T84 | 청산가가 E_rt 안쪽 → `LIQ_BEFORE_EMERGENCY` |
| T85 | 창 안 T1 REJECT → REDUCE 정상. 창 안 PULLBACK_RESUME → 창 뒤 재평가 |
| T86 | 펀딩 정산 시각의 sTF 종가 → 크기 불변 |
| T87 | 72봉 무사건 → room_now로 HOLD/REDUCE/EXIT 결정적. 비용 κ 초과 → HOLD 불가. REDUCE 1회 뒤 EXIT |
| T88 | KILL_FLATTEN → 전 캠페인 reduce-only EXIT·미체결 취소·래치 유지. KILL_ENTRIES → 보유 유지 |
| T89 | config_hash만 변경 → 핀 config로 관리 지속. engine 변경 → PROTECT_ONLY |
| T90 | AGAINST T1 → resting 100% 실현, PROMOTE 대상 아님 |
| T91 | NEUTRAL 러너 + T1 ACCEPT + WITH 전환 → PROMOTE, S 상향, R0 불변 |
| T92 | 같은 시각 묶음 사건 셔플 → 같은 hash |
| T93 | 재기동 중 경과한 SCOUT 시간 상자 → 소급 진입 0. 소급 위험 축소 즉시(`_LATE`) |
| T94 | sTF 봉 GAPPED → 전이 보류, 신규 0, 보호 유지 |
| T95 | GAP_THROUGH → GAPPED 태그, 돌파형 SCOUT 0, ACCEPT 계수만 |
| T96 | 배수 곱 결과가 최소수량 미달 → 레그 폐기(클램프 없음) |
| T97 | 게시 뒤 체결 전 스윕 심화 → cancel/replace로 E·q 재산출 + 게이트 재실행. mark E 관통 → 취소 |
| T98 | p* ±1틱에서 게이트 통과·실패가 정확히 갈림(정확 선형식) |
| T99 | 같은 틱 논지 EXIT + 미체결 CONFIRMATION → 증가 취소가 먼저, 결정 1개 |
| T100 | FX-0918-A(§I-1a) 사건 시각표·카드 결정표 재현(게이트 아님, 1회 보고) |
| T101 | FX-0918-B(§I-1b) 사건·체결 벡터 재현 |
| T102 | SCOUT만 체결 후 손절 → −R_filled 기록, R0_plan 분모 병기 |
| T103 | +0.7R에서 새 HL → ratchet(proof_r 없음) |
| T104 | 독소 사건 3회 panic → `EventQuarantined`, 심볼 reducer 동결, 보호 판정 계속 |
| T105 | D-8 B군 설정 키 존재 → 부팅 실패 |
| T106 | LLM 폴백 → instrument_ids ∩ CORE에 fallback_block_s 동안 SCOUT·신규 보류, 보호 무영향 |
| T107 | HELD 다음 종가 BEYOND → 같은 봉 새 에피소드 TOUCH + CLOSE_BREAK |
| T108 | RB SCOUT(TESTING 중 체결) 뒤 sTF HELD(저항 거부) → RF 발화 = RB 논지 사망 → EXIT |
| T109 | map_bias_source = TRANSITION → 4카드 전부 SECONDARY(RANGE 행보다 우선) |

### G-3 기존 반례 문구 개정
- T32: "ACCEPT_against(BEYOND #1 + #2, 동결 규칙) ∨ RETEST_REJECT → 전량 청산, 증가 주문 먼저 취소".
- T35: 대상을 "NEUTRAL·레인지 러너 잔존분"으로 한정.
- T36: "R0_plan = 1R×m, R_filled = Σq(|P−E| + slip + 수수료) ≤ R0_plan".

---

## §H 파라미터 표

### H-0 튜닝 규약 (graft: edge §H)
- 모든 값은 `# unverified initial`이다.
- R07 사전 등록 격자로 RESEARCH 창에서 1요인씩 돌린다. 상호작용 축(⑦×⑧×⑭)만 소규모 요인 실험을 한다. VALIDATION에서 선택하고 동결한 뒤 FINAL은 1회만 본다.
- 시행 예산은 ≤ 40 설정이다. DSR/PBO를 보고한다. purge/embargo = 최대 보유 지평. **결과를 본 뒤 격자를 바꾸지 않는다.**
- **BURNED**(SAF-13 검증자):
  - BTC 2020-01-01~2024-12-31(LAB)
  - BTC/ETH/SOL 1h PDL/PWL 5년(support_bounce)
  - 2026-09-18 BTC(fixture)
  - Arm A 운영 구간 2026-09-18 08:07Z~2026-09-23 01:10:04Z(22:40:44Z~22:49:36Z 정지 공백 포함)
  - CORE_BO50 TEST 창
- 2025-01-01~12-31은 세션 기록으로 열람 여부를 확인한 뒤 FINAL 후보와 BURNED 중 하나로 분류한다.
- R05·R07은 RESEARCH/VALIDATION 창만 쓴다. 산출 해시는 FINAL 개봉 전 fingerprint에 동결한다.
- P5 산출은 3값이다: PASS / FAIL / `INCONCLUSIVE_NO_UNTOUCHED`(P6 진입은 허용하되 목적을 M1 forward-shadow 측정으로 한정).
- 09-18 fixture를 통과시키려고 파라미터를 바꾸는 것은 금지한다(SAF-14). 파라미터 변경은 RESEARCH 창 사건 표본 ≥ 20건(사전 등록)에서 같은 방향 개선이 있을 때만 가능하다.

### H-1 파라미터
| 이름 | 초기값 | 단위 | 근거 | R07 격자 |
|---|---|---|---|---|
| map.atr | Wilder 14, 확정 sTF | 봉 | horizons.py:277 | 계약 고정 |
| map.pivot_k | 1H 4 · 4H 4 · D1 5 · W1 2 · 15m 3 · 5m 3 | 봉 | horizons.py:216~219 | 1H {3,4,5} |
| map.lookback | §B-2 | 일 | STRATEGY.md:216 | ±50% |
| map.member_w | 0.5 | ×A_s | STRATEGY.md:224 | {0.35, 0.5, 0.75} |
| map.link | 0.5 | ×A_s | edge | {0.35, 0.5, 0.75} |
| map.core_cap | 1.0 | ×A_s | edge·§I-1a | {0.75, 1.0, 1.5} |
| map.min_width | 0.25 | ×A_s | 신규(조각 방지 실측) | — |
| map.fatigue_tau_max | 3(sTF 같은 TF MINOR만) | 교차 횟수 | edge·78,314.9 반례 | {2, 3, 5, ∞} |
| map.churn | 끔(arm: 24봉 안 2회) | — | contract | 절제 ⑭ |
| map.single_htf_pivot_blocking | 엄격(전부) | — | edge arm B | 절제 ⑭ |
| map.near_major | 1.0 | ×A_s | ENTRY-15 | {0.5, 1.0, 1.5} |
| map.vp_window | 1H 168 · 4H 180 | 확정봉 | SAF-11 | — |
| map.major_rule | D1+ 멤버 ∨ (4H ≥ 2 ∧ 반응 ≥ 1·ATR_4H) ∨ 부모 MAJOR | — | STRATEGY.md:904 | — |
| lsm.eps_k | 0.25 | ×A_s | STRATEGY.md:907 수정 | {0.15, 0.25, 0.40} |
| lsm.n_arm / n_leave | 1.5 / 2.0 | ×A_s | ENTRY-13 | n_arm {1.0, 1.5, 2.0} |
| lsm.accept_bars | 2(돌파 봉 = #1) | sTF봉 | STRATEGY.md:911 명시 | {2, 3} |
| lsm.retest_dwell_max / test_dwell_max | 3 / 12 | sTF봉 | ENTRY-08·13 | {2, 3, 5} / {8, 12, 24} |
| lsm.shape_k | 0.6 | 범위비 | ENTRY-09 | {0.5, 0.6, 0.7} |
| lsm.depart_k | 1.0 | ×A_s | trader | {0.75, 1.0, 1.5} |
| lsm.retest_band_k | 0.15 | ×A_s | ENTRY-19 | — |
| lsm.sep_1m | 3(1m 결손: 5m 1) | 봉 | SAF-12 | — |
| lsm.approach_char_bars | 15 | 1m봉 | SAF-12 | — |
| trig.eps_k | 0.25 | ×ATR_15m | 신규 | — |
| trig.sweep_reclaim_bars | 5 | 1m봉 | contract | {3, 5, 10} |
| card.room_min_r | WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2 | R_E | D-24 | {0.6, 0.8, 1.0, 1.2, 1.6} |
| card.cost_multiple | 3 | 배 | STRATEGY.md:908 | {2, 3, 4} |
| card.ttl | 1H 24 · 4H 30 | sTF봉 | STRATEGY.md:909 | — |
| card.stage_split | 40/35/25 | % | STRATEGY.md:910 | 절제 ③ |
| card.build_zone | 0.5 | ×A_s | ENTRY-11 | {0.5, 0.75, 1.0} |
| card.tf_conflict_bars | 24 | sTF봉 | contract | — |
| exec.peg_cap | 0.15(+p*) | ×A_s | ENTRY-19 | {0.15, 0.35, 0.5} |
| exec.time_box | SCOUT(SB/RF) 5m 3봉 · SCOUT(RB/SX) TRIGGERED까지 · CONF/CONV 1 sTF · PYR① 3 · PYR② 1 sTF | 봉 | 통합 | — |
| exec.slip | max(spread_p95, 0.5·ATR_1m) / 0.2·ATR_5m | 가격 | contract | 비관 arm |
| fees | maker 0.0002 · taker 0.0005 | 비율 | app/fees.py:57~58 | 스트레스 |
| risk.r_fraction | 1 | % 자산 | STRATEGY.md:911 | 대표님 결정 |
| risk.alignment_mult · rank_mult | 1.0/0.7/0.5 · 1.0/0.7 | — | STRATEGY.md:912, 클램프 삭제 | — |
| risk.liq_buffer | \|P̄−E_rt\| + stress_slip + 0.5·A_s | 가격 | MGMT-03 | {0.25, 0.5, 1.0} |
| mgmt.emergency_m | 0.5(I 기준) | ×A_pin | ENTRY-04·MGMT-02 | {0.35, 0.5, 0.75} |
| mgmt.k_trail | 2 | sTF봉 | MGMT-07 | {1, 2, 3} |
| mgmt.runner_rule | C | — | D-25 | 절제 ⑦ |
| mgmt.runner_fraction | 0.6 / 0.4 / 0 | — | STRATEGY.md:915 | 절제 ⑤ |
| mgmt.tp_offset | +0.10 | ×A_pin | D-26 | 절제 ⑮ |
| mgmt.near_reject | CLV ≤ 0.3, floor c − 0.25·A_pin, 켬 | — | edge | 절제 ⑫ |
| mgmt.add_risk_r / max_adds | 0.5(감쇠 0.5) / 2 | R_filled / 회 | MGMT-06 | {0.25, 0.5} |
| mgmt.horizon_bars | 1H 72 · 4H 60 | sTF봉 | MGMT-09 | {48, 72, 120} |
| mgmt.checkpoint_ext | 2(REDUCE 1회) | 회 | 통합 | {1, 2} |
| campaign.cost_budget_r (κ) | 0.25 | ×R0_plan | MGMT-10, conflict 5 | {0.15, 0.25, 0.4} |
| cost.expected_hold_bars | 1H 12 · 4H 18 | sTF봉 | contract | 실측으로 교체 |
| cost.funding_fallback | 0.01%/8h 지불 가정 | — | §21-3 | — |
| maturity | 중앙값 5(최소 3), 실패 연장 0.25·A_s | — | ENTRY-16 | — |
| event.window | CPI·NFP·PCE −5/+15 · FOMC −15/+30 | 분 | D-30 | — |
| prot.unverified_alert | 5 | 분 | SAF-06 | — |
| llm.fallback_block_s | 1800 | 초 | SAF-15 | — |
| density.min_cards | 심볼당 월 1장(1H+4H) | 장/월 | D-32 | 대표님 결정 |
| mgmt.be_fallback_mfe_r | 0.75 | R | D-2 비교 arm 전용 | — |

### H-2 PARAM-00에서 삭제
`exec.chase_cap` · `risk.liq_distance_k`(:913) · `event.window_policy ×0.5` · lsm.eps의 uncertainty 항 · `mgmt.emergency_buffer 0.75(구역 밖)`(:917, I 기준 0.5로 대체) · 곱 클램프 0.25 · `proof_r` · `mgmt.add_ratio` 수량 의미(:914, 위험 감쇠율로 재정의).

### H-3 절제 축 (EVID-00 기존 ①~⑥에 추가)
- ⑦ 러너 규칙 C / A / B / 하위 TF 트레일
- ⑧ 거부형 논지 2봉 / 1봉
- ⑨ 돌파형 ACCEPT 후 논지: 2봉 / mid 1종가
- ⑩ 가격 배치: 경계 페그 0.15 / 0.35 / 0.5 / 하반부 / RETEST_HOLD 확인 뒤 게시
- ⑪ R 분모 E / I(크기만 다름)
- ⑫ T1_NEAR_REJECT 켬 / 끔
- ⑬ AGAINST T1 100% resting / 50%+50%
- ⑭ 지도 밀도(τ_max·churn·단일 상위 TF 피벗)
- ⑮ TACTICAL 위치 +0.10·A / −0.10·A(선행) / +0.25·폭
- ⑯ 구역 기하 sTF 투영 / 지도 원폭 + ε uncertainty(c_eps 1.0)

---

## §I 작동 예시

### I-1a FX-0918-A: BTC 2026-09-18~19 실측 지도·실측 봉 (1H, NEUTRAL, TRANSITION 출처)
- **정렬**: D1은 EMA20 76,835.3 > EMA50 73,670.3인데 3일 기울기가 −264.7이다(실측). 방향이 불일치해 TRANSITION이다. W1도 TRANSITION이다(edge 인용). 그래서 map_bias는 NEUTRAL, 출처는 TRANSITION이고, rank 1행에 따라 4카드 모두 SECONDARY다(SCOUT 0, m = 0.7 × 0.7 = 0.49).
- **지도**(03:00 결정, A_1H = 366.3, §B 규칙, VP·W1 피벗 제외):

| 뷰 | 폭/A | 등급 | 구성(τ로 제외된 것) |
|---|---|---|---|
| Zlow [76,566.0, 77,149.8] | 1.59 | MAJOR | 4H PL 76,649·76,853.1·76,947.2, 1H PL 76,667.3, 1H PH 76,749.1, PWC 76,805.0, PDH·1H PH 77,149.8 |
| Ztop [77,149.8, 77,783.2] | 1.73 | MAJOR | 1H PH 77,321.0·77,323.6·77,427.4·77,477.4, 1H PL 77,441.6, 4H PL 77,600.0·77,600.1 (제외: 1H PH 77,291.2 τ4, 1H PL 77,129.0 τ5·77,025.1 τ5·76,837.8 τ5) |
| T78315 [78,131.8, 78,314.9] | 0.50 | MINOR | 4H PH 78,314.9(08-29) |
| [78,458.0, 78,801.2] | 0.94 | MAJOR | PMC 78,549.6, 4H PL 78,618.1 |
| [79,045.4, 79,570.9] · [79,570.9, 79,859.8] | 1.43 · 0.79 | MAJOR | 4H PH 79,228.5~79,859.8, D1 PH 79,455.0 |
| [79,983.9, 80,167.0] | 0.50 | MINOR | 4H PH 80,167.0 |
| Z3 [80,227.7, 80,536.1] | 0.84 | MAJOR | PWH 80,410.8, 4H PH 80,536.1 |
| [81,087.4, 81,270.5] · [81,316.9, 81,500.0] | 0.5 · 0.5 | MIN · MAJ | 4H PH 81,270.5 / 4H·D1 PH·PMH 81,500.0 |

- **LevelEvent 시각표**(UTC, 봉 마감 = 사건 시각):

| 구역 | 사건 | 시각 | 판정 |
|---|---|---|---|
| Zlow(a=BELOW) | TOUCH / CLOSE_BREAK / ACCEPT·ROLE_FLIP | 01:xx / 04:00 / 05:00 | 동결 A 371.5, 문턱 77,242.7. 03:00 종가 77,349.0 → 04:00 종가 77,545.4 |
| Ztop(a=BELOW) | TOUCH | 03:15 | 5m 03:10 고가 77,292.0. 동결 A 366.3, ε 91.6, mid 77,466.5, 문턱 77,874.8 |
| Ztop | TESTING 유지 | 04:00~08:00 | 종가 77,349.0 / 77,545.4 / 77,457.7 / 77,561.3 / 77,776.1 (모두 구역 안) |
| Ztop | CLOSE_BREAK / ACCEPT·ROLE_FLIP | 09:00 / 10:00 | 08:00 종가 78,229.0 / 09:00 종가 78,168.8 |
| T78315 | TOUCH / HELD(REJECT) | 08:45~09:00 / 12:00 | 11:00 봉 종가 78,031.0 < lo, 형태비 (78,400−78,031)/(78,400−77,988.9) = 0.898 |
| T78315 | 새 에피소드 TOUCH+CLOSE_BREAK / ACCEPT | 14:00 / 15:00 | L15. 13:00 종가 80,046.5 → 14:00 종가 80,906.0 |
| [78,456.8~79,859.8] 3개(13:00 지도) | TOUCH+CLOSE_BREAK / ACCEPT | 14:00 / 15:00 | 13:00 봉 한 봉 다중 전이(T61) |
| [79,981.5, 80,167.0] | TESTING / CLOSE_BREAK / ACCEPT | 14:00 / 15:00 / 16:00 | 13:00 종가 NEAR_HALF |
| Z3 [80,225.3, 80,536.1](13:00 지도, A 371.0) | TOUCH→TESTING | 14:00 | 13:00 고가 80,486.5, 종가 80,046.5 NEAR_OUT, 형태비 0.17 → HELD 아님 |
| Z3 | CLOSE_BREAK / ACCEPT·ROLE_FLIP | 15:00 / 16:00 | 14:00 종가 80,906.0 ≥ 80,628.9, 15:00 종가 80,688.7 BEYOND |
| Z3(a=ABOVE, 새 에피소드) | TOUCH·HELD | 18:00 | 17:00 저가 80,532.3 ≤ hi, 종가 80,977.9, 형태비 0.98. 복기의 "80,486 retest"에 해당 |
| [≈81,555, 81,732.4](1H PH 09-19 01:00, 06:00 공개) | HELD(REJECT) | 09-19 18:00 | 16:00 종가 81,795.1 DEAD → 17:00 종가 81,426.0, 형태비 0.94. "81,934 reject"에 해당 |

- **카드 결정표**: 전부 게이트 실패로 캠페인 0건이다. 봇의 08:07 77,793.68 진입 시점에 Ztop은 TESTING이었고 카드가 없었다(ROOM_FAIL). 따라서 0건이다.
  - slip은 03:00·08:00 행에서 0.2·ATR_5m 실측값(15.3·22.1)을 썼다. 13:00 이후 행은 20을 가정했다. 실제 5m ATR은 더 커서 여지는 더 작다.

| 카드 | 기준가 P | E | T1_near | u | 목표 | 비용 | net_room_r | 판정 |
|---|---|---|---|---|---|---|---|---|
| Zlow RB | — | — | 77,149.8(= 자기 hi, 인접) | — | ≤ 0 | — | — | ROOM_FAIL |
| Ztop RB(03:00) | 77,838.1 | 76,875.1 | 78,131.8 | 1,032.4 | 293.7 | 81.6 | 0.205 | ROOM_FAIL |
| Ztop RF | 77,094.9 | 78,057.9 | 77,149.8 | 1,032.8 | −54.9 | — | −0.131 | ROOM_FAIL |
| T78315 RB(08:00, A 362.7) | 78,369.3 | 77,859.8 | 78,458.0 | 586.2 | 88.7 | 88.8 | ≈0 | COST_FAIL |
| T78315 RF | 78,077.4 | 78,586.9 | 77,783.2 | 586.5 | 294.2 | 88.3 | 0.351 | ROOM_FAIL |
| Z3 RB(13:00) | 80,591.8 | 79,947.1 | 81,085.0 | 720.8 | 493.2 | 88.7 | 0.561 | ROOM_FAIL(0.6에서도) |
| Z3 SB(17:00, ROLE_FLIP 뒤, A 567.6) | 80,621.2 | 79,459.1 | 80,988.3 | 1,238.0 | 367.1 | 88.7 | 0.225 | ROOM_FAIL |

- **4H 뷰**(09-18 04:00, A_4H 873.7): [75,975, 76,787] · [76,787, 77,384.1] · [77,600, 77,878] · [77,878, 79,055] · [79,055, 79,730.1] · [79,730.1, 80,536.1] · [80,833.6, 81,500]. 구역 사이 간격이 ≤ 0.4·A라 RB는 목표 84.8 < 3×비용이다. 4H도 0건이다.
- **결론**: 09-18의 이익은 13:00 한 봉이 구역 5개를 관통한 데서 나왔다(78.0k → 80.5k). 레벨에서 레벨로 여지를 요구하는 설계는 적층된 지도 안에서 이 이익을 잡지 않는다. 이것은 "나쁜 자리 금지"의 대가다. 정량 판단은 D-32 밀도 게이트로 넘긴다. contract §I-1의 "16:00 RB-Z3 체결 +8.95"는 이 규칙에서 생성되지 않는다(0.561).

### I-1b FX-0918-B: 주입 지도 + WITH (합성 계약 벡터, 실측 봉)
- 주입 조건:
  - Z_B = [77,291.2, 77,477.4]: 1H PH 77,291.2~77,477.4 클러스터, 안쪽 배치, 폭 0.51·A.
  - T1 = [78,131.7, 78,314.9]. 사이에 다른 구역은 없다.
  - map_bias UP, flow UP → WITH. rank PRIMARY. 1R = 100 → R0_plan 100.

| 시각(UTC) | 사건 | 수치 |
|---|---|---|
| 02:xx | APPROACH → RB 생성 게이트(기준 cap 77,532.3, E 77,016.5) | net 0.883 ≥ 0.8 → ARMED |
| 03:15 | TOUCH(5m 03:10 고가 77,292.0), 기하 동결 | A 366.3 · ε 91.6 · mid 77,384.3 · 문턱 77,569.0 · 띠 [77,477.4, 77,532.3] |
| 04:00·05:00 | 1H 종가 77,349.0(NEAR_HALF)·77,545.4(DEAD) → TESTING | — |
| 05:00 | 15m 04:45 종가 77,545.4 ≥ 77,520.9(= hi + 0.25×173.9) → 15m CLOSE_BREAK | — |
| 05:35 | departure_ok(5m 05:30 저가 77,539.8 > 77,532.3). 스윕 저점 77,188.0 → E = 77,004.9. slip 26.1(0.2×130.4) | p*(r 0.8) = 77,544.0 > cap → P = 77,532.3 · u 607.6 · net 0.835 · q = 40/607.6 = **0.06583 BTC**(명목 5,104) |
| 05:45~05:50 | 5m 저가 77,452.8 관통 → SCOUT 체결(trade-through arm) → OPEN | 관리 카드 T1. TACTICAL 40% = 0.02633을 78,168.3에 resting |
| 06:00~08:00 | 종가 77,457.7(FAR_HALF)·77,561.3(DEAD)·77,776.1(BEYOND → CLOSE_BREAK) | — |
| 08:45~09:00 | 15m 고가 78,249.9 > 78,168.3 → TACTICAL 체결 | **+15.9**(수수료 차감) |
| 09:00 | 08:00 종가 78,229.0 → ACCEPT → TRIGGERED. CONFIRMATION 35% 77,532.3, 1 sTF봉 | 09:00 봉 저가 77,970 → **SKIPPED**. CONVICTION: build zone [77,477.4, 77,660.6] 밖 → SKIPPED |
| 12:00 | T1 HELD(11:00 형태비 0.898). 규칙 C: 1H 저점 77,364.4 → 77,526.3 → 77,627.6 → 77,970.0 → 78,049.9 → 77,988.9 중 k=2 확정 HL 없음 | 러너 0.03950 EXIT ≈ 78,004.9 → **+16.5** |
| 합계 | 펀딩 −0.5(08:00 정산, 0.01% 가정) | **+31.9 USDT = +0.32 R0_plan = +0.80 R_filled(40)** |
| 참고 arm B | S = 평단 + c_rt ≈ 77,612.9, E_rt ≈ 77,429.8 → 13:00 저가 77,923.5에서 생존 → 13:00 폭등 구간 보유 | 09-19 20:00 종가 81,131.0에 청산했다고 치면 추가 약 +140. 절제 ⑦ 판정 대상 |

### I-2 합성: 레인지 역행 SB → 박스 상단 돌파·수용 → PROMOTE → PYRAMID
- 조건: RANGE(NEUTRAL, 출처 RANGE)이고 SB는 PRIMARY, m = 0.7이므로 R0_plan = 70이다.
- 구역: 지지 [75,000, 75,200], A 400, ε 100. T1 = [77,050, 77,550], T2 = [78,700, 78,900].
- 비용 가정: slip 20, 펀딩 0.01%/8h.

| 단계 | 수치 |
|---|---|
| SCOUT | 1m 스윕 74,950 → 되찾기. 주문 min(bid 75,200, cap 75,260) = 75,200. E = min(74,900, 74,950) − 200 = 74,700. u 572.4. net 3.08. q **0.04892** |
| CONFIRMATION | HELD, 75,250. u 622.4. 재검사 2.76. q **0.03936** |
| CONVICTION | HL 75,600 확정 때 가격 76,050 > build zone 상단 75,400 → SKIPPED |
| 재고 | 0.08828 @ 75,222.3, R_filled 52.5 ≤ 70. HL ratchet → S_close 75,500, E_rt 75,300 |
| T1 | TACTICAL 60%(0.05297) resting 77,090 체결 → **+97.3** |
| T1 수용 | 종가 77,700(#1) → 77,800(#2) → ACCEPT. S = 76,950, E_rt 76,750. REPLAN T := T2 |
| PROMOTE | D1 마감에서 map_bias UP → WITH ∧ 러너 0.03531 > 0 → PROMOTED(R0 70·실현 97.3 불변) |
| PYRAMID ① | 뒤집힌 띠 77,580 체결. u_add 903.9. 한도 0.5×52.5 = 26.25 → q_add **0.02904**. 새 평단 76,286.3 < E_rt → 캠페인 제약 충족(Σq(avg−E_rt) = −29.8). T2 여지 1.14 ≥ 0.8 |
| T2 | TACTICAL 40% × 0.06435 = 0.02574 resting 78,740 → **+62.4**. REJECT 뒤 HL 78,100 확정 → S_cand 78,000 ≥ 평단 + c_rt → 러너 유지, S 78,000, E_rt 77,800 |
| 종료 | 1H 종가 77,950 < S → STRUCTURE_STOP. 러너 0.03861 @ 약 77,930 → **+61.4** |
| 결과 | 펀딩 전 +221.1, 펀딩 약 −3 → 약 **+218 = 3.1 R0_plan** |

### I-3 실측: 추세 끝물 롱 차단 (BTC 2026-09-19 18:00 UTC)
- 뷰 [81,093.4, 81,512.5]: MAJOR. 4H PH 81,270.5, 1H PH·PDH 81,386.2, 4H/D1 PH·PMH 81,500, 1H PH 81,512.5, 1H PL 81,142.7. A 354.2, ε 88.6, a = ABOVE(16:00 종가 81,795.1). TOUCH는 17:xx(저가 81,400.2).
- SB 기준가는 81,565.6, E는 80,827.7이다.

| T1 후보 | T1_near | 목표 | net_room_r | 판정 |
|---|---|---|---|---|
| 1H PH 81,732.4 뷰(06:00 공개) | 81,555.3 | −10.3 | −0.117 | 미생성 |
| (없다면) 접근 기원 극점 81,933.9 | 81,756.8 | 191.2 | 0.132 | 미생성 |
| (둘 다 없다면) 4H·D1 82,282.8 | 82,105.7 | 540.1 | 0.563 | 모든 문턱(≥ 0.6)에서 미생성 |

- **역사실**: 18:00 이후 최고가는 81,505.8로 T1에 닿지 않았다. 09-20 02:00 봉 저가 80,230.6이 E 80,827.7을 관통한다. 롱을 탔다면 −1 R_E였을 경로를 차단했다.

### I-4 합성: 가짜 돌파 숏 (RF-U)
- 조건: RANGE(NEUTRAL)이고 RF는 PRIMARY, R0_plan 70이다.
- 구역: 저항 [82,000, 82,200], A 400, ε 100, mid 82,100. T1 = 지지 [80,800, 81,000].

| 단계 | 수치 |
|---|---|
| 생성 | floor 81,940, E_create 82,500 → u 637.6, 목표 940, 비용 89.2, net 1.334 ≥ 1.0 → ARMED |
| CLOSE_BREAK | 1H 종가 82,350(≥ 82,300), 윅 82,480 |
| SCOUT | BROKEN_PROV 중 5m 복귀 → 매도 82,150. E = max(82,300, 82,480) + 200 = 82,680. u 607.8. net 1.745. q **0.04607** |
| BREAK_FAIL | 다음 종가 82,080 ≤ mid → RF TRIGGERED(RB INVALIDATED). CONFIRMATION 82,080. u 677.8. net 1.462. q **0.03615** |
| 재고 | 0.08222 @ 82,119.2, R_filled 52.5 |
| (a) T1 도달 | TACTICAL 60% resting 80,960 → **+55.6**. HELD → 확정 LH 81,700 → S_cand 81,800 → 러너 유지 |
| (b) 논지 사망 | 82,320(#1, RISK) → 82,250(DEAD, 동결) → 82,340(#2) → EXIT 약 82,360 → **−24.5 = −0.35 R0_plan** |
| (c) 봉 중 82,700 스파이크 | E_rt 체결 82,700 → **−52.5 = R_filled 정확히**(T46 구성 확인) |
| (d) 1봉 arm | 82,320 종가에서 청산 → −22.9. 이후 (a) 경로의 +55.6을 잃음 |

### I-5 합성: 정체 체크포인트 + 이벤트 창
- **(a) 정체**: 1H SB WITH, R0_plan 100, 0.17 BTC @ 76,000(u 약 573, R_filled 97.4), E_rt 75,500, T1 [77,500, 77,700].

| 시점 | 상태 | 판정 |
|---|---|---|
| 72봉(mark 76,300) | room_now = (1,200 − 70.2)/820 = 1.38 ≥ 0.8. 누적 비용 14.2 < κ·R0 25 | HOLD(연장 1) |
| 108봉(mark 76,050) | 2.42 | HOLD(연장 2) |
| 144봉 | 연장 소진, 손익 > 0 | REDUCE 40%(러너 60% 유지) |
| 이후 발화 | HOLD 불가 | EXIT |
| 펀딩 0.05%/8h일 때 | 정산당 6.46 → 4번째 정산(약 32시간)에서 κ 초과로 조기 발화, HOLD 불가 | REDUCE → 다음 발화 EXIT |

- **(b) 이벤트 창**: CPI 12:30 UTC → 창 [12:25, 12:45].
  - 12:25 CONVICTION 대기 매수 취소.
  - 12:31 T1 TOUCH → resting TACTICAL 체결(허용).
  - 12:33 ETH 5m REJECT → SCOUT 차단, 사건 미소비.
  - 13:00 1H HELD → CONFIRMATION 허용.
  - FOMC 18:00 → 창 [17:45, 18:30]. 18:00 종가 PULLBACK_RESUME은 19:00 종가에서 다시 평가한다.

---

## §J 현 정본 대비 변경점
| 절 | 판정 | 내용 |
|---|---|---|
| §0 D-8(:27) | 수정 | A군 = 정책 플래그(기본 false, 측정만) / B군 = 코드 불변식(설정 키 금지)(SAF-03) |
| §0 D-17(:35) | 수정 | risk_value = u(P)(E 기준). target은 T1 근접 경계. room_min_r은 정렬별(D-24). 펀딩은 보유 시간 모형 |
| §0 D-18(:37) | 수정 | R0_plan / R_filled 분리. PYRAMID는 위험 단위. 미체결 예산 이월 금지 |
| §0 신설 | 추가 | D-23~D-32 |
| §2 승격 정의(:165) | 수정 | "목표·러너·보호선 갱신" |
| §3 OBS-03(:205~217) | 수정 | 생산자별 탐색 범위 확정, 기간 레벨 = 점 앵커 + 안쪽 배치(시가·마감·POC만 중심) |
| §3 OBS-04(:218~225) | 수정 | 2층 구조, sTF 뷰 7단계, blocking 판정표, relative_position 문장 통일(ARCH:65 동시 수정), 부모 등급 상속 |
| §3 OBS-05(:227~249) | 교체 | §C 21행, 가격 원천, 대역·형태 식, 에피소드 동결, 한 봉 다중 전이, GAP_THROUGH, DEPART, BREAK_VOID |
| §3 OBS-07(:254) | 추가 | §C-6 결손 표 |
| §4 STATE-01 ④(:271) | 수정 | 성숙도 기점·실패 연장·중앙값 |
| §4 STATE-03(:282~288) | 교체 | first-match rank 전함수 + map_bias_source |
| §4 STATE-04(:293~299) | 수정 | 정렬 단일 규칙, BTC min() + SECONDARY SCOUT 예외 한정, :297 인용 교정("5년 BTC/ETH/SOL 1h·PDL/PWL, n=652/264, 24h 중첩 67.6%, 원 정의 RSI/거래량/6h 낙폭 — v3 정의와 다름, 수치 미적용 가설", SAF-19) |
| §4 STATE-05(:304) | 수정 | 예정 거시 발표만, 펀딩 제외, 창 안 증가 0 |
| §5 SC-CORE(:312~330) | 수정 | ① relative_position·중복 키, 분기 2값, 단계표(§E-1), 무효화 3층 → 짝 발화 + E 단일식, 관리 카드 = 첫 체결, :330 목표 조항 교체, :326 SECONDARY SCOUT 예외 명시 |
| §5 카드 4종(:332~386) | 수정 | SB 전이(스프링), SX 문구(RETEST_REJECT·"SC-SB 활성"), RB SCOUT 리테스트 띠, RF "(= 돌파 수용)" 삭제, emergency 행 단일식 |
| §5 트리거 문법(:410~436) | 수정 | ACCEPT 계수(돌파 봉 #1), RETEST_HOLD "별도" = departure_ok, BREAK_FAIL = mid, LEAVE = n_leave, ε 식 |
| §5 PB02(:470)·주력 범위(:524) | 수정 | T33은 시장가·종가 추격만 금지. 첫 수용 시험은 "사전 등록 config 1회 실행 보고"(FX-0918-A/B) + 합성 LSM 반례 |
| §6 MGMT-00~07(:530~607) | 교체 | §F(우선순위 문자열, 결정 목록, T 매트릭스, 보호 2선, PYRAMID 식, HOLD_CHECKPOINT, PROMOTE, 청산 사유, §23-4 채택/기각) |
| §8 RISK-00(:657~664) | 수정 | E 분모, 클램프·EVENT 배수 삭제, feasibility E 기준, 합산 E 손실 표시 |
| §8 RISK-03·04·06(:686~731) | 수정 | 결정적 배분 키, R0 이원화, AuthorityState·kill_epoch·KILL 2종 |
| §9 EXEC-00·01·04(:736~791) | 수정 | 페그 가격식·p*·시간 상자·taker 조건, 상주 stop 보호 모형, EXIT 내부 순서 |
| §10 EVID-00(:794~815) | 수정 | 절제 ⑦~⑯, 1급 지표(§E-8), fixture 강등, BURNED 시드, P5 3값 |
| §12 PARAM-00(:899~923) | 교체 | §H. :923 "자동 이관 안 함"에 config/engine 2등급 추가 |
| §13 | 수정·추가 | T32·T35·T36 문구, T43~T109 |
| §14 :1150·:1207 | 수정 | "TTL·T1 사건으로 대체" → HOLD_CHECKPOINT |
| §18 | 수정 | §18-0 actual 초판 vintage. 트레일 확대 삭제. BE 플랫은 RESEARCH_CANDIDATE |
| §19 :1753 | 수정 | "(KILL_FLATTEN과 구분)" |
| §20 | 수정 | 손익 축 `< −R_E(보호 미발화) / −R_E~0 / 0~T / ≥ T`, proof_r 삭제, KILL 2종 × 상태 행, OPEN(SCOUT only)·HOLD_CHECKPOINT 행, "ADVANCE·any·새 HL → ADJUST_PROTECTION", 헤지 2행은 LAB-R01로, §20-5 참조 교정 |
| §22 A8·A20, §23-4 :1948 | 수정 | kill 2종, 창 규칙, `cluster_limit.enabled=false(측정만)` |
| PLAN I24(:57) | 수정 | "9 전이" → 21행. I29(:62) "청산 k=3" → E 기준. I33(:67)·plan:100 fixture 문구 → FX-0918-A/B. plan:120 "표본 3일" → "5년" |

---

## §K 반영표

### K-1 accepted finding 63건
| finding | 반영 위치 | 처리 |
|---|---|---|
| ENTRY-01 | §E-1 RB SCOUT, §C L11, §B-1 ATR, §I-1a/b, §J | 채택. fixture를 FX-0918-A(실측)와 FX-0918-B(주입)로 동결. "80,486/81,934"는 선행 구역 사건(Z3 HELD 18:00, 81,732.4 뷰 HELD 09-19 18:00)으로 고정. 관리 카드 T1은 실제 blocking(78,314.9) |
| ENTRY-02 | §A-2, §D-2, T50 | 채택(D-23, 2봉) |
| ENTRY-03 | §E-3·E-4 | 채택. "논지선에 실제 스톱"안 기각(검증자 동의) |
| ENTRY-04 | §B-3 뷰, §E-2 | 채택. ε 캡 대신 구조로 해결(D-29), uncertainty 항은 절제 ⑯ |
| ENTRY-05 | §B-6, T63 | 채택. :330 교체 |
| ENTRY-06 | §B-4, §B-6 REVISED/REPLAN, T64·T65 | 검증자안 채택(거부형 한정) |
| ENTRY-07 | §C L14~L16·L21, §A-1, §B-4 | 채택. 같은 사건의 SX CONFIRMATION은 금지(같은 사건 역전) → 다음 사건(T52) |
| ENTRY-08 | §C-3, L10~L14 | 채택. mid 규칙 + 동결 + dwell 3 |
| ENTRY-09 | §D-1, §C L06 DEPART, T58·T59 | 채택. 단 EXPIRED_WITH_POSITION은 DEPART로 대체(conflict 4) |
| ENTRY-10 | §D-3 | 채택(D-27) |
| ENTRY-11 | §E-1 CONVICTION·재검사·build zone | 채택 |
| ENTRY-12 | §D-0 BTC 컨텍스트 | 채택 |
| ENTRY-13 | §C L04·L09·L17, §D-6 | 채택 |
| ENTRY-14 | §C-5, T61 | 채택 |
| ENTRY-15 | §D-0 rank 표, T75 | 채택(first-match) |
| ENTRY-16 | §D-0 성숙도, T76 | 채택 |
| ENTRY-17 | §B-4, T77·T78 | 채택 + τ·churn arm |
| ENTRY-18 | §B-3, I3, T62 | 채택. 폭 권위: 지도 = OBS-03 생산자 열, 카드 = sTF 뷰 규칙 |
| ENTRY-19 | §E-1·E-5·E-8, 절제 ⑩ | 채택. taker 기본값은 기각(D-31) |
| ENTRY-20 | §F-9, §E-7 | 채택(D-30) |
| ENTRY-21 | §D-4, T73 | 채택 |
| ENTRY-22 | §A-2·A-3 | 채택 |
| ENTRY-23 | §D-0 정렬 | 채택 |
| MGMT-01 | §E-3, §J §20 | 채택. R_I·R_E 병기 |
| MGMT-02 | §E-2 | 채택 |
| MGMT-03 | §E-6, T84 | 채택 |
| MGMT-04 | §D-2, D-23 | 발화 규칙 통일은 채택. 1봉 권고는 기본값 아님(절제 ⑧, 대표님 결정) |
| MGMT-05 | §F-2, T82 | 채택 |
| MGMT-06 | §F-6, T83 | 채택 |
| MGMT-07 | §F-4 규칙 C·ACCEPT 시 S·T1_NEAR_REJECT, §F-7, 절제 ⑦ | 검증자안(규칙 C) 채택. 사건형 BE는 arm B |
| MGMT-08 | §F-9 | 채택. "창 안 CONF ×0.5"는 기각(ENTRY-20의 전부 0과 통일) |
| MGMT-09·10 | §F-8, T87 | HOLD_CHECKPOINT 한 사건으로 병합 |
| MGMT-11 | §F-4·F-5·F-10, D-26 | 채택(옵션 (a), (b)는 절제 ⑬) |
| MGMT-12 | §D-3 | 채택 |
| MGMT-13 | §D-3 표시, §J §23-4 | 채택 |
| MGMT-14 | §F-12, D-28 | 채택. I30-a 범위에 kill.py flatten 정책·manage_execution kill-exit golden vector 추가(§L-2) |
| MGMT-15 | §D-1, T59 | 채택 |
| MGMT-16 | §E-3, T102 | 채택 |
| MGMT-17 | §F-2, §J §20, T103 | 채택 |
| MGMT-18 | §F-12, T89 | 채택(2등급) |
| MGMT-19 | §F-3 문자열, §E-5 | 채택 |
| MGMT-20 | §E-3, T96 | 채택 |
| SAF-01 | §F-12, I16, T43~T45, §L-5 | 채택. 입력 경로는 D-28(`./ctl kill` 전제 정정) |
| SAF-02 | §F-12, §J §19·§20 | 채택. AGENTS:17 정정은 대표님 지시 |
| SAF-03 | §F-12, I19, T105 | 채택 |
| SAF-04 | §D-2 | 채택(D-23) |
| SAF-05 | §E-2·E-3, T46 | 채택. room_min 재시드는 D-24 |
| SAF-06 | §F-2, §C-6, T47 | 검증자안(상주 stop 모형) 채택. mid 강등안은 기각 |
| SAF-07 | §F-9 | 채택(R06 착수 조건) |
| SAF-08 | §L-5 | 인접 계약으로 해결안 명시 |
| SAF-09 | §C-7, T92, §L-5(crate 의존) | 채택 |
| SAF-10 | §C-2·C-8, §L-4 | 채택 |
| SAF-11 | §B-7, T49 | 채택 |
| SAF-12 | §C-2·C-3·C-5 | 채택. 단 (경계, 경계+ε] 종가의 "카운트 리셋"만 기각: 돌파 증거를 버리고, 동결 + dwell 3 상한이면 무한 대기가 없다(ENTRY-08 검증자와 세 설계안 공통) |
| SAF-13 | §H-0 | 채택(BURNED 시드, P5 3값) |
| SAF-14 | §I-1, §H-0, §J | 채택 |
| SAF-15 | §C-6, §F-12, §L-5 | 채택 |
| SAF-16 | I16, §L-5 | 채택 |
| SAF-17 | §F-2, §F-12, T104 | 채택 |
| SAF-18 | §L-5 | 인접 계약(대표님 지시 사항) |
| SAF-19 | §C-5, §J STATE-04 | 채택 |
| SAF-20 | §L-5, §H-0 기준선 | 인접 계약. 기준선 종료 2026-09-23T01:10:04Z |

### K-2 심사 충돌 15건 결정
| # | 쟁점 | 결정 | 근거 1줄 |
|---|---|---|---|
| 1 | room_min_r | WITH 0.8 / NEUTRAL 1.0 / AGAINST 1.2, 격자 {0.6~1.6}, D-24 | 0.6은 T1 선도달 55.6~62.5%가 필요한데 PB01 실측 30.98% |
| 2 | T1 REJECT 러너 | 규칙 C, A·B는 절제 ⑦ | MGMT-05·D-2 정합. 표본은 양쪽 1건씩(§I-1b 참고) |
| 3 | TACTICAL 위치 | T1_near + 0.10·A_pin(구역 안) + T1_NEAR_REJECT, 선행·0.25 폭은 ⑮ | MGMT-02 "하반부 예약", 폭과 무관한 ATR 척도 |
| 4 | SCOUT only + TTL | DEPART = HELD, 나머지는 TTL에서 EXIT | "확인 없는 보유" 상태 제거 |
| 5 | HOLD_CHECKPOINT | contract room_now 비교, κ 0.25, horizon {48,72,120} | 여지 게이트와 같은 식이라 일관 |
| 6 | 돌파형 ACCEPT 후 논지 | 뒤집힌 구역 2봉, mid 1봉은 ⑨ | "먼지 휩쏘"(STRATEGY.md:1823) |
| 7 | SECONDARY SCOUT | 0(BTC 지지 HELD 알트 반등만 예외) | STRATEGY.md:326·299 |
| 8 | 같은 level·같은 방향 다른 sTF | 기존 캠페인 우선, 같은 봉이면 4H, 늦은 쪽 증거 흡수 | edge "4H 우선"의 기존 캠페인 관계 모호성 제거 |
| 9 | 추격 상한 | 0.15·A + p*, 격자 {0.15, 0.35, 0.5} | 체결률·AS 지표로 판정 |
| 10 | 지도 기하·과밀 | contract 2층 구조 + trader 안쪽 배치 + edge 연결·코어 상한 + 약자 절단·흡수, τ는 같은 TF MINOR만, churn arm | 중점 절단은 0.08~0.26·A 조각을 만듦(§B-3 실측) |
| 11 | TRANSITION 출처 NEUTRAL | map_bias_source 태그, TRANSITION 행 최우선 | rank 행 겹침 제거 |
| 12 | 결정 번호 | D-23~D-32 단일 목록 | — |
| 13 | 슬리피지 | contract slip + edge 수수료 항(u) | 비용 단일 계상 |
| 14 | 이벤트 창 | CPI·NFP·PCE −5/+15, FOMC −15/+30, GDP·ISM 제외 | §18-2 근거가 "첫 5분 관망·−10~+20분"이라 45분은 근거 밖 |
| 15 | build zone·재접촉 분리 | build zone 0.5(격자 {0.5, 0.75, 1.0}), 분리 = 1m 봉 3개 | SAF-12 |

### K-3 설계안 오류 15건 정정
| 오류 | 정정 위치 |
|---|---|
| trader FX-0918-B의 p*를 r=1.0으로 계산 | §E-4 정확식, §I-1b는 r 0.8로 재계산(P = cap 77,532.3, q 0.06583) |
| trader C12/C15 DEAD 무한 체류, FAILED 뒤 체류 | L13(dwell에 DEAD 포함), L14(BREAK_FAIL → 새 에피소드 TESTING) |
| trader RB 논지에 HELD 없음 | L06·§D-2(RF 발화 = RB 사망), T108 |
| trader SECONDARY RB SCOUT | §E-1, T69 |
| trader T1 HELD 사건형 BE | 규칙 C 기본값, B는 arm |
| contract `./ctl kill` | §F-12, D-28 |
| contract phase enum에 ACCEPTED 없음 | §C-1(ACCEPT·BREAK_FAIL = 사건, phase 6개) |
| contract/trader rank 행 겹침 | §D-0 first-match |
| contract RB-B 목표 586.6 | 582.9가 맞음. 새 지도에서는 해당 카드 없음(§I-1a) |
| edge 비용 이중 계상 | §E-4 단일 계상 |
| edge τ가 78,314.9 제거 | §B-3 2단계, T78 |
| edge b_E 날짜 | 09-19 21:00 저가 80,875.0(§I-3의 E 80,827.7과 47 USD 차이) |
| edge scratchpad 파일 작성 | 본 통합은 파일 생성 0(stdin 파이프 계산) |
| 세 안 공통: 게시~체결 사이 스윕 심화 | §E-2 cancel/replace, T97 |
| trader p* 근사 | §E-4 정확 선형해, T98 |

### K-4 이 통합본이 새로 제안한 것 (finding 없음, 검수 필요)
- 뷰 6단계 약자 절단·흡수와 min_w
- 코어 상한 뒤 최대 폭 2·A
- L15(HELD → 같은 봉 BEYOND)
- L14 새 에피소드 재동결
- departure_ok = 1m 3개
- PYRAMID ① 리테스트 실패 레이어 EXIT
- 체크포인트 REDUCE 1회
- 펀딩 결손 시 방향 무관 지불 가정
- D-32 밀도 게이트
- TF_CONFLICT → SECONDARY
- rank 1행에 TF_CONFLICT 포함

---

## §L 구현 매핑

### L-1 Rust와 Python의 역할 분담
| 환경 | 맡는 것 | 이유 |
|---|---|---|
| Rust 커널(`rust/`) | §B~§F 전부: 지도·LSM·카드·게이트·사이징·관리·보호·섀도우·재생 | 결정론(BTreeMap, clippy `disallowed-methods`로 `Utc::now`·`SystemTime::now`·`rand::rng`·HashMap 반복 금지), 라이브·재생 동일 함수, 24/7 |
| Python 오프라인(`python/`) | 절제·DSR/PBO·밀도 보고·보정(R05)·튜닝(R07)·LLM 분류(one-shot) | Polars/DuckDB 분석 생산성. 커널 원장 쓰기 0 |
| 저장 | 원장·체크포인트 = SQLite WAL(append-only, 소형). 입력 Tape·연구 = Parquet/ZSTD + DuckDB 카탈로그 | per-tick 쓰기 금지(ARCH §3) |

### L-2 절 → crate·모듈·PLAN ID·수용 반례
| 절 | 소유 crate::모듈 | PLAN ID | 수용 반례 |
|---|---|---|---|
| 계약 타입(ZoneView, LsmState, EpisodeGeom, Card, Campaign, Layer, ProtectionState 2선, AuthorityState, DenialReason·ExitReason 닫힌 enum, CORE_SYMBOLS) | crypto-domain | I22 | T38, T45, T105 |
| §B 생산자·τ·뷰·blocking·등급·T1 | crypto-map::{producers, views, blocking} | I23 | T49, T62~T66, T77, T78, T100 |
| §C LSM | crypto-map::lsm | I24 | T50~T58, T61, T94, T95, T107, T108 |
| §D-0 추세·성숙도·정렬·BTC·rank | crypto-map::trend + crypto-scenario::rank | I25 | T74~T76, T109 |
| §D-1~6 카드 수명·중복·배분 | crypto-scenario::{book, arbitrate} | I26 | T29, T30, T37, T40, T59, T60, T70~T73 |
| §E-1 트리거·단계 의도 | crypto-scenario::{triggers, recipes} | I27·I28 | T33, T67~T69, T97 |
| §E-2~E-4·E-6 사이징·게이트·feasibility·kill epoch | crypto-campaign::{sizing, gate, approval} | I29 | T43~T46, T83, T84, T96, T98, T102 |
| §F 관리 결정·T 매트릭스·PYRAMID·체크포인트·PROMOTE | crypto-campaign::{manage, pyramid, checkpoint} | I30-a(동결) · I30 | T79~T81, T85~T91, T99, T103, T106 |
| I30-a 추가 범위 | storage/kill.py `DEFAULT_EXIT_FLATTEN_PREFIXES`, app/manage_execution.py kill-exit, position/stops.py:27 no-retreat → golden vector | I30-a | T88 |
| §E-5 주문 위생·3-arm, §F-2 보호 판정기 | crypto-shadow::{orders, fill, protection} | I31 | T47, T82 |
| §C-7 순서·barrier, §C-8 복구, supervisor·격리 | crypto-runtime::{scheduler, recovery, supervisor} | I32 · I34 | T38, T92, T93, T104 |
| why-not 퍼널(ROOM_FAIL 등) | crypto-surface | I35 | T25 |
| 절제·밀도·DSR/PBO·FX 1회 보고 | python/crypto_research | I33 · R05 · R07 | T100, T101 |

### L-3 진행률 게이트 (이 레인: 시나리오 엔진 진입·관리. 각 %는 산출물·green 반례가 있을 때만)
| % | 도달 조건(증거) |
|---|---|
| 0 | 현재: 정본 v3 초안, 이 통합 설계 미반영 |
| 10 | 이 설계 대표님 승인 + D-23~D-32 결정 기록 + STRATEGY·ARCHITECTURE·PLAN 반영 diff(D08) |
| 20 | crypto-domain 계약 타입 + PARAM-00 사전 등록 config_hash + FX-0918-A/B 수치 동결 + T43~T109 사양 동결 + BURNED 원장 시드(I21·I22) |
| 30 | crypto-map 생산자·sTF 뷰·blocking·PIT + Python 참조 parity + **5심볼 × (1H, 4H) × 전 이력 밀도 보고**(blocking 간격/ATR 분포, ROOM_FAIL 비율, 월당 카드 수). 하한 미달이면 D-32로 대표님 결정(I23) |
| 40 | LSM 21행 + T50~T58·T61·T94·T95·T107·T108 green(I24) |
| 50 | 추세·정렬·rank·BTC + 카드 수명·중복·5심볼 배분 + T70~T76·T109 green(I25·I26) |
| 60 | 트리거 문법·단계 의도·레시피 9종·SCOUT 타이밍 + T67~T69·T97 green(I27·I28) |
| 70 | 사이징·R0 이원화·feasibility·kill epoch·비용 게이트 + T43~T46·T83·T84·T96·T98·T102·T105 green(I29) |
| 80 | I30-a 이관 동결 + 관리 결정·T 매트릭스·보호 2선·PYRAMID·체크포인트·PROMOTE·이벤트 창 + T79~T91·T99·T103·T106 green(I30-a·I30) |
| 90 | 섀도우 집행·3-arm·재생 hash·동시각 순서·복구 + T38·T47·T92~T94·T100·T101·T104 green, 절제 ⑦~⑯ 등록(I31·I32) |
| 100 | I33 사다리 PASS/FAIL/INCONCLUSIVE 원장 기록 + 대표님 OK |

### L-4 데이터 소비 계약 (DB 무한 증가 방지, graft: edge §J)
- **커널 입력은 이것뿐이다**:
  - 확정봉 1m~MO1
  - mark 1m
  - 결정·주문 시각의 top-N 호가 스냅샷
  - 주문 주변 aggTrades(큐 arm, READY 구간만)
  - capability·AuthorityChanged·TEXT 분류 봉투
- depth diff 전량은 결정에 필요하지 않다. 사건 주변 슬라이스만 보존한다.
- **보존**:
  - 원장(LevelEvent·카드 revision·캠페인·레이어·주문·체결)은 append-only SQLite다.
  - 결정 입력 Tape는 Parquet ZSTD 일 파티션으로 롤링 N일 보관하고, 캠페인·사건 주변 슬라이스만 장기 보존한다.
  - N과 일일 바이트 예산은 I34에서 측정한 뒤 잠근다. 초과하면 `CapabilityDegraded` 알림을 낸다(SAF-10).
- **라이브와 재생의 시각 기준**: 라이브 봉 available_at = received_at이다. 역사 봉은 close_time + 측정한 REST 지연 p95이고, 지연 모형 버전을 fingerprint에 넣는다. 라이브에 없는 stream(aggTrades·mark WS)은 parity 재생에서도 같은 마스크로 끈다.
- 현행 `data/auto_trade_runtime` 대형 저장소(lead 실측: runtime.sqlite3 23.2GB 외, 디스크 여유 17GB)는 v3 커널 입력이 아니다. 보존·정리는 운영 레인(I21·I37) 소관이다.

### L-5 인접 문서 계약 (진입·관리 밖 accepted finding의 해결안)
| finding | 대상 문서 | 계약 |
|---|---|---|
| SAF-01 | ARCHITECTURE §2·§6 | `AuthorityState{kill_epoch:u64, mode:KILL_ENTRIES\|KILL_FLATTEN\|CLEAR, reason, tripped_at, available_at}`(crypto-domain). `AuthorityChanged`를 durable 전이에 추가하고 전순서 최우선. CapitalRequest/Grant/RiskApproval에 kill_epoch·intent_hash·expiry. CORE_SYMBOLS는 crypto-data 구독과 campaign 승인 두 곳에서 강제 |
| SAF-08 | ARCHITECTURE:5, PLAN:90, crypto-data | 공개 API = `PublicEndpoint` enum(host+path, GET 고정) + WS stream 허용목록. Client·임의 URL은 비공개. reqwest·tokio-tungstenite 직접 의존은 crypto-data만(`cargo metadata` 테스트). Cargo.lock에 hmac·ed25519-dalek·jsonwebtoken·ring 서명 사용 crate 금지. 텍스트 스캔은 v3 전 디렉터리를 대소문자 무시로, 토큰에 `x-mbx-apikey`·`signature`·`/dapi/`·`/papi/`·`/sapi/`·`testnet`·`order.place` 추가. Arm A `test_binance_rest.py:125` allowlist는 KEEP-AS-IS로 이관. "컴파일 타임" 문구 → "cargo test 트립와이어 + 의존 그래프 테스트". hook 범위·testnet 문구는 대표님 지시 |
| SAF-09 | ARCHITECTURE §1 | map·scenario·campaign·shadow는 domain(+IO 없는 봉 집계 모듈)에만 의존. crypto-data 의존 제거. RNG = decision seed ChaCha. DataFusion은 ORDER BY·단일 파티션 로딩만 |
| SAF-10 | ARCHITECTURE §3, I34 | L-4 |
| SAF-13 | PLAN I21·I33, EVID-00 | §H-0 |
| SAF-15 | ARCHITECTURE:91 | crypto-runtime이 TEXT 사건 수신 시 `python -m crypto_semantic classify --input <manifest>` subprocess를 띄운다(동시성 1~2, timeout = §12 llm.timeout_s). 산출 `ClassificationEnvelopeV1`은 outbox 파일로만 쓰고, runtime이 `EventEnvelope(TEXT_CLASSIFICATION, C_MODELLED)`로 적재한 뒤 Rust가 schema·enum·quote hash를 재검증 |
| SAF-16 | ARCHITECTURE §1·§2, crypto-store·py | `LedgerWriter::open`에서 lockfile(pid·boot_id) 배타 획득 + `BEGIN EXCLUSIVE`. surface는 `LedgerReader`(`SQLITE_OPEN_READ_ONLY`)만. crypto-py는 `live` feature 없이 빌드하고 운영 원장 경로 인자를 거부 |
| SAF-18 | AGENTS §10·§11, review_stack §1 | S0 구역에 `rust/crypto-campaign/` `rust/crypto-shadow/` `rust/crypto-runtime/` `rust/crypto-data/` `config/v3/` 추가. 전략 구역에 `rust/crypto-map/` `rust/crypto-scenario/` `strategies/packages/` 추가. §10에 `cargo test -p <crate>`·clippy·부재/의존 그래프 테스트. **지침 수정이므로 대표님 지시로만(D08 포함)** |
| SAF-20 | PLAN I20(:53), plan:25~28, ARCH:12, STRATEGY:38 | I20을 🟡로 되돌린다. 기준선 종료 = 2026-09-23T01:10:04Z, 22:40:44Z~22:49:36Z 정지 공백은 결손 구간. 07:49 재기동 주체는 미확인(lead 실측: PID 31784, 07:49:36 KST 기동). I20 수용 = "동결 시각 이후 crypto_ctl start 마커 0 + ctl status 정지 실측(시각 표기)". "현재 정지" 문장에 측정 시각 부착 |

### L-6 남은 위험
1. **지도 밀도(최대 위험)**: 초기값에서 BTC 09-18~19는 1H·4H 모두 카드 0이었다. 5심볼 × 5년에서도 비슷하면 "비용 후 수익" 목적을 달성할 표본이 없다. D-32 게이트를 30%에 둔 이유다. 조정 레버는 core_cap·link·τ_max·단일 상위 TF 피벗 blocking·emergency_m이고, 조정은 R07 사전 등록으로만 한다.
2. **규칙 C와 추세 포획**: FX-0918-B에서 규칙 C는 13:00 폭등을 놓쳤다. 절제 ⑦의 결과에 따라 D-25를 다시 결정할 수 있다.
3. **FX 수치의 한정 조건**: VP·W1 피벗을 제외한 수기 계산이다. I23 구현 뒤 사전 등록 config로 1회 실행해 다시 동결해야 한다(게이트 아님).
4. **보호 판정의 호스트 제약**: 이 호스트는 markPrice WS 0이다. markPriceKlines REST 백필 가능 여부는 미확인이며, I34 capability census의 진입 조건이다.
5. **실행 여부**: 이 설계는 코드·테스트를 실행하지 않았다(읽기 전용 지시).