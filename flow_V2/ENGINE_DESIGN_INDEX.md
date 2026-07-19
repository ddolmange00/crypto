---
type: design
status: active
updated: 2026-07-15
tags: [crypto, flow_v2, engine-design, index, ssot]
---

# flow_V2 — 엔진 전체 설계 인덱스

> **trade/ 자동매매 엔진 구성·캠페인의 루트 지도.**  
> 세부 슬라이스는 **각 `NN_*/` 폴더**에만 적는다.  
> 프로젝트 전체 큰 주제(텔레그램·API·Wave 완주) = `PHASE.md`.
> 시스템 횡단(안전·단일경로·P0~P6) = **`flow_V2/SYSTEM_FLOW_MAP.md`** (구 flow/ 이전).

---

## 0. 문서 배치 (대표님 2026-07-14 — 에이전트 필독)

| 층 | 파일 | 쓰는 내용 |
|---|---|---|
| **Phase** | `PHASE.md` | API·텔레그램·대시보드·Wave·알파 같은 **큰 주제** 상태만 |
| **System map** | `flow_V2/SYSTEM_FLOW_MAP.md` | 단일경로·안전·P0~P6 (구 `flow/SYSTEM_FLOW_MAP.md` 이전) |
| **이 파일** | `flow_V2/ENGINE_DESIGN_INDEX.md` | **엔진 전체 설계 + 세부 작업 큐 §8 (통합 SSOT)** |
| **세부 엔진 근거** | `flow_V2/01_…` ~ `08_…` | plan / research / result |
| **구 flow 아카이브** | `flow_V2/_legacy_from_flow/` | 01~10·infra 원본 (읽기 전용) |
| **캠페인 README** | `flow_V2/README.md` | Wave 재구축 이력 |

**금지:** PROGRESS에 엔진 슬라이스 디테일 · `flow/` 에 신규 문서 · 루트 계획 파일 추가 난립.

**엔진 작업 시작:** 이 파일 §3·§8(Track ID) → 폴더 plan/result.

---

## 1. 목표 아키텍처 (한 장)

```
Observe(시장·심볼) → Levels(좌표 SSOT)
  → Strategy(의견만 — StrategySpec/엔진 발화)
  → Scenario 공장(도면 권위: enter1/enter2·SL·TP·leg·확증)
  → RiskGate → Entry/Execution → Manage(도면 상속·21결정) → Learn
```

| 소유 | 담당 | 금지 |
|---|---|---|
| 레벨 생산 | `trade/levels` | 전략·시나리오가 레벨 수식 재발명 |
| 주문 도면 | `trade/strategy/scenario` | 전략마다 `compute_sl` 복제 |
| 의견·국면 | StrategySpec + engines | 전략 전용 주문 경로 |
| 리스크·발주 | risk / entry / broker | 시나리오 우회 |
| 보유 중 | manage | 진입 SL을 넓히는 재발명 |

**불변:** paper/testnet 전용 · mainnet 주문 차단 · kill_switch · no-retreat SL.

---

## 2. trade/ ↔ flow_V2 폴더 지도

| flow_V2 | trade/ (현 코드) | Wave | 상태 | 세부 SSOT |
|---|---|---|---|---|
| `01_observation/` | `trade/observe/` | 5 | ✅ 이주 | plan · result |
| `02_levels/` | `trade/levels/` | 1 | ✅ | plan · result · DESIGN in trade |
| `03_strategy_scenario/` | `trade/strategy/` + scenario | 2 | ✅ 이주 · **뼈대 B 진행** | plan · result · **PIPELINE_SKELETON_PLAN** · SCENARIO_ARCHETYPE |
| `04_entry/` | `trade/entry/` | 3 | ✅ | plan · result · DESIGN |
| `05_risk/` | `trade/risk/` | 5 | ✅ | plan · result (W5 통합 기록 08) |
| `06_manage/` | `trade/manage/` | 3 | ✅ 이주 · **21결정 캠페인 활성** | plan · result · **POSITION_MGMT_REDESIGN** |
| `07_learn/` | `trade/learn/` | 4 | ✅ | plan · result |
| `08_infra_ops/` | execute · infra · ops | 5 | ✅ | plan · result · defer 표 |

시각 맵: `PIPELINE_FLOW_MAP.html` (오버레이 스냅샷 = `live_overlay_snapshot.json`).

---

## 3. 활성 엔진 캠페인 (세부 우선순위)

> **⭐ 오너 매매 생애주기 계약 (2026-07-15, 최우선 정합):**  
> **`03_strategy_scenario/OWNER_TRADING_LIFECYCLE.md`**  
> 전략↔시나리오 1:1 · SL=전략 무효화 · 1·2차 **구간(band)** · RR=2차 평단 · WAIT_BETTER/FORCE_AT_EDGE ·  
> 진입 후 레벨(피보·이평·볼밴·매물대…) 근접 시 익절/손절/불타기 **계획적 동적 관리** ·  
> 돌파 OK · **소진 끝물 추세추종 NO** · 스윙에 분단위 전역 salvage 금지.  
> Phase A(스윙 ELC·소진게이트·scale_in) → B(EntryBand) → C(Invalidation 1:1) → D(Manage playbook).

> **대표님 2026-07-14 엔진 우선순위 록 (알파보다 뼈대):**  
> ① 어떤 전략을 꽂아도 **잘 꺼내 씀** (의견→시나리오 공장 소비)  
> ② **시나리오 생성** (1/2차·확증·큐·도면) 운영 정합  
> ③ **포지션관리** 비대칭 완주  
> ④ 그 다음에 기존 전략 보완 / **알파** / **전략별 레버 분배**(성적 관측 후)  
> 전략 알파 팩토리·전략별 leverage 테이블 = **E-ALP / D-RSK 계열 · 최후**.  
> **행 단위 작업 ID = 본 파일 §8 Track A~F.**

| 우선 | 캠페인 | 상태 | 다음 (큰 칸만) | §8 ID |
|---|---|---|---|---|
| **P0** | 파이프라인 뼈대 (소비·시나리오) | 슬라이스 A~G0 ✅ · **운영 갭** | C-ZS1 · C-Q · C-EXP · 소비 경로 smoke | `A-*` · `C-*` |
| **P1** | 관리 21 + 손익 비대칭 | 핵심 동적 ✅ | B-TH · 운영 residual · UI 정합 | `B-*` |
| **P2** | 도면 생산·관측 정직 | 진행 | zs 빈도 · export · 풀브리핑 | `C-*` |
| **P3** | Stage-2 / 학습 실측 | D-WR ✅ · D-EV 보류 | 관측만 · prior hard 비적용 | `D-*` |
| **P∞** | 알파 · 전략별 레버 · 전략 보완 | ⬜ **잠금** | 뼈대·관리 운영 정합 후 | `E-ALP` · `D-RSK` · `A-W2-*` |

---

## 4. 폴더별 “다음에 볼 파일” (에이전트 진입점)

| 작업이 이거면 | 먼저 열어라 |
|---|---|
| 시나리오·1·2차·style·leg | **`03_strategy_scenario/OWNER_TRADING_LIFECYCLE.md`**(오너 계약) → PIPELINE_SKELETON · plan/result |
| 오너 매매 생애주기 전체 | **`03_strategy_scenario/OWNER_TRADING_LIFECYCLE.md`** |
| 관리 21·트레일·BE·time-stop | `06_manage/POSITION_MGMT_REDESIGN.md` → plan/result |
| 사이징·EV·등급 | `04_entry/plan.md` · `trade/entry/DESIGN.md` |
| 레벨·SR | `02_levels/` · `trade/levels/` |
| 리스크·킬·청산 | `05_risk/` · W5 `08_infra_ops/result.md` |
| 학습·rollup | `07_learn/` |
| 브로커·대시보드 export·인프라 | `08_infra_ops/` · `dashboard/` · `ops/dashboard.md` |
| 관찰 데이터 | `01_observation/` · `trade/observe/` |

---

## 5. Wave 재구축 상태 (요약 — 이력은 README)

- Wave 1~5: **완료** (levels → strategy → entry/manage → learn → observe/risk/infra).  
- 서사·커밋·검증: **`flow_V2/README.md`** (장문 이력 SSOT).  
- 이 인덱스는 **완료 후 엔진 고도화** 진입용.

---

## 6. 대시보드 · 시각화 (엔진 관찰 면)

| 산출 | 경로 |
|---|---|
| 운영 대시보드 | `dashboard/` · `python3 -m dashboard.app` → :9102 |
| 파이프라인 맵 | `flow_V2/PIPELINE_FLOW_MAP.html` |
| 운영 문서 | `ops/dashboard.md` |

---

## 7. 갱신 규칙

1. 엔진 캠페인 시작/종료 → **이 파일 §3 표만** 상태 한 줄 수정.  
2. 슬라이스 완료 → **해당 폴더 result.md** + (필요 시) plan 체크.  
3. 큰 주제가 끝남 (예: 텔레그램 캠페인 완료) → **PROGRESS** 만 갱신.  
4. 안전·spine 변경 → **SYSTEM_FLOW_MAP**.  

**작성자 체크:** “이 문장이 PROGRESS에 들어가면 너무 세분한가?” → 세분하면 flow_V2 폴더로.

---

갱신: 2026-07-14 — 신설 (대표님: Phase=큰 주제 / flow_V2 루트=엔진 전체 설계 / 폴더=세부).

---

## 8. 통합 세부 작업 큐 (전 Track)

> 아래는 구 `ENGINE_DESIGN_INDEX.md` (§8 작업 큐) 본문 통합(2026-07-14). 원본 폴더 plan/result는 근거 SSOT로 유지.

> **흩어진 계획·잔여·defer를 한 장으로 종합** (2026-07-14).  
> 본문 디테일·근거는 원본 plan/result/session에 두고, **여기는 실행 큐 SSOT**.  
> 큰 주제(텔레그램·알파 캠페인 완주 여부) = `PHASE.md`.  
> 지도·배치 = `ENGINE_DESIGN_INDEX.md`. 시스템 횡단 = `flow_V2/SYSTEM_FLOW_MAP.md`.

**갱신 규칙:** 슬라이스 완료 시 해당 행 상태만 ✅로 바꾸고, 원본 `result.md`에 증거 1줄.  
**금지:** PROGRESS에 이 표 복붙 · 새 난립 계획 파일 생성.

---

## 0. 실행 순서 (권장 — 2026-07-14 뼈대 우선 록)

```
Track A+C  전략 소비 + 시나리오 공장 + 도면 생산/관측   ← 본진 ①②
Track B    관리·손익 비대칭 완주                          ← 본진 ③
Track D    Stage-2 관측 (차단 정책 성급 적용 금지)
Track E    텔레그램·대시보드 마무리 → 알파(최후)
Track F    조건부·defer
```

| 병행 가능 | 비고 |
|---|---|
| A∥B∥C | 파일 충돌 시 lead 직렬 (scenario vs manage 공유 시) |
| D | 봇 paper ON 중 상시 관측 (env prior 자동 변경 금지) |
| E-ALP / 전략별 레버 | **뼈대·관리 운영 정합 후** · 성적 보고 나서 |

---

## 1. Track A — 파이프라인 뼈대 (시나리오 공장)

**원본:** `03_strategy_scenario/PIPELINE_SKELETON_PLAN.md` · `SCENARIO_ARCHETYPE_REDESIGN.md` · plan/result

| ID | 작업 | 상태 | 완료 정의(요약) | 원본 |
|---|---|---|---|---|
| **A-B** | Phase B 공장 정본 B1~B5 | ✅ | style fail-closed · SL 프로 계약 · tight/deep · leg_policy · sweep family | SKELETON 로그 2026-07-14 |
| **A-C1** | Phase C 확증 스테이지 일반화 | ✅ | `confirm.py` SSOT · zone_touch/retest_reclaim · 상태의미표 · breakout_stop 확증필수 · pytest | SKELETON §Phase C 2026-07-14 |
| **A-C2** | Breakout raw default OFF 유지 · retest 경로 설계 | ✅ | raw OFF pin · level-retest retest_reclaim 강제 · path env 롤백 · pytest | SKELETON B-3.5 2026-07-14 |
| **A-C3** | 큐 상태(WATCH→…→ENTER_1/2) ↔ 대시보드 plan 표시 | ✅ | plan_brief queue_state_ko + confirm_mode · queue 병합 | dashboard 2026-07-14 |
| **A-D1** | Phase D 전략→시나리오 의견 배선 강화 | ✅ | StrategySpec min_rr/scenario_types/manage 힌트 builder 소비 · pytest 교차 | SKELETON §D 2026-07-14 |
| **A-D2** | S-fire K-of-N 물질화 (선언→발화) | ✅ | **하드 경로 폐기** · 승계=consensus_size_mult · k_of_n 선언 금지 pin | A-D2 2026-07-14 |
| **A-E1** | Phase E 관리 상속 (시나리오 도면→manage) | ✅ | scenario_inherit · fire→Order→Position · exit_route 소비 · 교차 pytest | SKELETON §E 2026-07-14 |
| **A-F1** | Phase F 관찰 스키마·6심볼 focus | ✅ | observe_schema SSOT · decision 키 · focus 6 · dashboard 부착 | A-F1 2026-07-14 |
| **A-G0** | paper smoke 게이트 (캠페인 종료 조건) | ✅ | pipeline_paper_smoke.py · 단일경로·S0=0 · pytest pin | A-G0 2026-07-14 |

**Wave2 잔여 (전략층, A와 병행 가능):**

| ID | 작업 | 상태 | 원본 |
|---|---|---|---|
| **A-W2-1** | style 3엔진(Spring·UTAD·Elliott) scalp↔swing 임계 오프라인 검증 | ⬜ | 03 result |
| **A-W2-2** | RangeBundle 발화빈도·count-ladder 판정 | ⬜ | 03 result · PROGRESS 구 등록 |
| **A-W2-3** | S9 defer: leg2-duplicate-block-blended-ev 등 (Wave3 배정분) | ⬜/배정 | 03 result S9 표 |

---

## 2. Track B — 관리 21 · 손익 비대칭

**원본:** `06_manage/POSITION_MGMT_REDESIGN.md` §8 · session_20260708 · session_20260714 · plan/result

### B-1. 라이브 동적 완료 (참고 — 재작업 금지)

동적 라이브(요약): **3·4·5·6·7·8·11·14·16·17·20** (+ 19 이벤트 축소 이미 라이브 안전) · 하드 1·10.

### B-2. 잔여 / defer 실행 큐

| ID | # | 작업 | 상태 | 선결 | 원본 |
|---|---|---|---|---|---|
| **B-BE** | 9 | BE 이동 conviction 배선 (`apply_breakeven_r`+θ) | ✅ | conviction≥θ → extra_R · monitor 배선 · pytest | redesign §8 2026-07-14 |
| **B-ELC** | 2 | 조기손절 soft-prior 재개 | ⏸️ defer | 팔레트 forward IC | §8 |
| **B-LDR** | 12 | planned ladder wait/cancel conviction | ⏸️ defer | pullback_queue **enforce** + paper-resting | §8 |
| **B-PR13** | 13 | hold 중 역conviction 부분축소 | ⏸️ defer | soft-prior (slice2b 클래스) | §8 |
| **B-LIQ** | 15 | 청산가 근접 디레버 | ❌ decline | redundant (via-negativa) | §8 |
| **B-FUND** | 18 | 펀딩 hold-cost exit | ⏸️ defer | funding IC | §8 |
| **B-RE** | 21 | stop 후 재진입 | ⏸️ scope-out | **entry/strategy 층** | §8 |
| **B-0** | — | 비대칭 방식 env토글 위반 3건 → **코드 교체** | ✅ | persona widen-only 제거·pre-TP 구조 교체·Kelly scout 제거(+SIZE)·conviction 구식복원 토글 삭제(θ만 존치) | session_20260708 · 2026-07-14 재검증 |
| **B-TR** | — | 구조 트레일 (ATR→구조) 방식 교체·배선 | ✅ | `compute_structural_trail_candidate`→pre_tp · loops candles_15m 공급 · ATR mark-추종 삭제 · B-WOT 별도 | session_20260708 · 2026-07-14 재검증 |
| **B-PYR** | — | 불타기 조건부 고도화 (비대칭 D) | ✅ | evaluate_addon 4조건+conviction 라이브 · commands_state R-SSOT 표시 정합(구 % 거짓말 제거) | session_20260708 · 2026-07-14 |
| **B-PRO** | — | 단타→스윙 승격 (비대칭 E) | ✅ | check_promotion conviction/타점/secure floor · entry_trade_style · 표시 DAY·진입태그 정합 | session_20260708 · 2026-07-14 |
| **B-SW** | — | swing SL 과도 타이트 + 2차 미도달 근본원인 | ✅ | min_sl style scale(enter1) · enter2 glue=base floor 분리 · leg2 창 style-aware · B3 tight=레벨무효화만 | session 2026-07-14 residual |
| **B-WOT** | — | ATR wider-of-two 트레일 후보 | ✅ | offline paper n=60 wire · `compute_wider_of_two_trail_candidate`→pre_tp · peak-ATR mult env | session 2026-07-14 |
| **B-TH** | — | time-stop θ 후속 (/deep-review exhaustion cohort) | 🔁 | paper cohort | session_20260714 |

---

## 3. Track C — 도면 생산 · 관측 · 대시보드

| ID | 작업 | 상태 | 완료 정의 | 원본 |
|---|---|---|---|---|
| **C-ZS1** | zone_scenario observe 성공률↑ (focus 6) | 🔶 측정 배선 ✅ | zs_ok/block_reason emit · NO PLAN 원인 표시 · **실측 빈도=봇 ON 후** | engine_profile · codec · panel 2026-07-14 |
| **C-ZS2** | leg_policy·tp2·family 항상 emit (신규 스캔) | 🔶 | codec 키 추가 ✅ · 라이브 누적 확인 | codec · engine_profile |
| **C-Q** | scenario_queue 활성 도면 = 대시보드 plan SSOT | ✅ 코드 | 큐 병합 + 큐파일 존재 시 빈 큐=빈 도면 · pytest | crypto_dashboard_state 2026-07-14 |
| **C-UI1** | 대시보드 탭 다이어트 · 포지션 히어로 · export age | ✅ 1차 | :9102 운영 | dashboard · ops/dashboard |
| **C-UI2** | 시나리오 풀브리핑(enter1/2·평단·관리21) 정합 | 🔶 카드 강화 ✅ | 포지션 카드 enter1/2·계획평단·plan_brief · catalog Track B 정합 · **육안 1건 잔여** | index.html · catalog 2026-07-14 |
| **C-EXP** | export 신선도 (봇 루프·STALE 운영) | 🔶 코드 ✅ | 10s 루프 기존 · export_stale 알림 추가 · **일상 age&lt;15m=봇 ON** | derive_health_alerts |
| **C-SEP** | 스톡봇 분리 마무리 (PROGRESS ④) | 🔶 | 문서/습관 STOCKBOT 9101 비권위 | PROGRESS · ops |

---

## 4. Track D — Stage-2 · 학습 실측

| ID | 작업 | 상태 | 선결 | 원본 |
|---|---|---|---|---|
| **D-WR** | L1 게이트 후 추세 WR paper 재측정 | ✅ | paper n=256 · trend n=79 WR0.392 · **regime 분할 추가**(up_trend sink) | session 2026-07-14 stage2_n50 · regime_prior_zip |
| **D-EV** | EV PRIOR 문헌/이론 정박 | 🔶 | paper raw 불신 → **문헌 이론 표**(`stage2_lit_prior_theory.json`) 우선 · 글로벌 0.40 은 부분해만 · env 미적용 | win_prior · 04 research 2026-07-14 |
| **D-IC** | 팔레트 factor forward IC (funding/OI/LSR…) | ⬜ | record-only 축적 | manage redesign 후속 |
| **D-RSK** | 전략 risk budget / 전략별 레버 | ⏸️ **성적 후·최후** | 발화 성과 관측 후 (알파 전 가능하나 뼈대 우선) | P3-④ map · 대표님 2026-07-14 |
| **D-HEAT** | F4 상관 heat (ρ 연속) | ⏸️ | 다심볼 확장 전 | map F4 |

---

## 5. Track E — 마감 라인 (PROGRESS 큰 주제)

| ID | 작업 | 상태 | 원본 |
|---|---|---|---|
| **E-ALP** | 전략 알파 팩토리 상시 루프 | ⬜ **최후·잠금** | 뼈대·관리 운영 정합 후 · session 알파 research |
| **E-TG** | 텔레그램 알림 포맷/UI + 오류 문구 sweep | ⬜ | PROGRESS ③ · 유령포지션 오해 문구類 |
| **E-DOC** | 백서 01/05/08 정오표 · docstring 구경로 | ⬜ | 08 result defer |
| **E-O6** | O-6 소속 재배치 4건 | ⬜ | 08 result |

---

## 6. Track F — 층별 defer 묶음 (원본 유지, 여기 인덱스만)

| 층 | ID 접두 | 잔여 요약 | 원본 |
|---|---|---|---|
| levels | **L-** | D4-b zstr AUC · 페이퍼 성적 defer(long 편향 등) · F-1 facade 격리 | 02 plan/result · README R-4/R-5 일부 |
| strategy | **S-** | 위 A-W2-* · TrendInitiation 소속(성적 후) | 03 result · 구 PROGRESS spine |
| entry | **N-** | fee_edge marginal→size **단일경로** ✅ · p̂/EV/SEQ soft 잔여 · entry_score · funding | 04 result · executor 2026-07-14 |
| risk | **R-** | (Wave5 통합) risk budget·F4는 Track D | 05 / map |
| learn | **K-** | DESIGN 잔여 게이트 · trials suppression 자동OFF 미배선 유지 | 07 result · DESIGN |
| infra | **I-** | ghost restart 멱등 · pending jsonl · 문서 정오 | 08 result defer |
| map | **M-** | P4 Slice-2c leg2 scenario · prior ①승격 · P6 F5/F11 | SYSTEM_FLOW_MAP |

상세 행은 각 폴더 result/plan — **중복 전개 금지**, 착수 시 원본 열고 이 표에 상태만 갱신.

---

## 7. 즉시 착수 후보 (대표님 한 방 선택용 — 뼈대 우선)

| 순위 | 추천 ID | 한 줄 이유 |
|---|---|---|
| 1 | **C-ZS1** + **C-Q** + **C-EXP** | 시나리오를 “만들어 꺼내 쓰는” 운영 정합 (NO PLAN·STALE) |
| 2 | **C-UI2** + manage residual (**B-TH**) | 도면→관리 풀브리핑·time-stop 관측 |
| 3 | 진입 과차단 soft 전환 (N-계열, 별도) | 전략 발화는 열고 사이즈로 차별 (알파 아님) |
| 4 | **E-TG** | 운영 문구 (엔진 본진 다음) |
| 5 | **E-ALP** / 전략별 레버 | **잠금** — 성적 관측 후 |

---

## 8. 완료·비대상 (재오픈 금지 목록 요약)

| 구분 | 내용 |
|---|---|
| Wave 1~5 이주 | engine/ 소멸 · AST 이주 완료 |
| Phase B B1~B5 | style·SL·leg·sweep family |
| 관리 동적 11+ | 3·4·5·6·7·8·11·14·16·17·20 등 |
| P0~P2 핵심 · P4·P5 | map 기준 완주 |
| 15 청산가 디레버 | decline-negativa 기각 |
| 21 재진입 | entry 스코프 (manage 밖) |

---

## 9. 소스 맵 (이 파일이 흡수한 곳)

| 소스 | 흡수 내용 |
|---|---|
| PROGRESS / DETAIL | 큰 주제·마감 순서 → Track E · §0 |
| SYSTEM_FLOW_MAP Part D | P 잔여 → Track D·F |
| PIPELINE_SKELETON | Phase C~F → Track A |
| POSITION_MGMT §8 | 21 disposition → Track B |
| 03/04/06/08 result defer | Track A-W2 · N · B · I |
| ENTRY/SCENARIO redesign | A-C · N 연계 |
| session_20260708/14 | B-0 · B-SW · B-TH |
| dashboard 세션 작업 | Track C |

폴더 plan/result **삭제하지 않음** — 여전히 근거 SSOT.  
이 파일 = **실행 큐 종합본**.

---

갱신: 2026-07-14 — 초판 (대표님: 흩어진 계획 → 전체 세부 작업 통합).
