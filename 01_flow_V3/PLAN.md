---
type: board
status: active
updated: 2026-07-26
tags: [crypto, flow_v3, plan, checklist, rebuild, aggressive, selectivity]
---
# 01_flow_V3 — V3 세부 실행 계획 (PLAN)

> **코드 도착지:** `00_auto_trade/src/auto_trade/` (번호 폴더는 층 인덱스, 생산 import는 유효한 Python 패키지명 사용)
> **층별 목표:** `01_flow_V3/<NN_*>/Goal.md`
> **V2:** 라이브 코드(`trade/`·`bot_app/`)는 `5dbc104`로 purge(2026-07-20 대표님 지시). `flow_V2/`만 역사 문서로 보존.
> **체크:** `[ ]` 미착수 · `[~]` 진행중 · `[x]` 완료(증거 있을 때만) · `[-]` 보류
> **대표님 지시 수행판:** [`CHECKLIST.md`](CHECKLIST.md) — 한 줄 판정에서 이 문서·layer plan·증거로 이동
> **2026-07-16 변경:** 구 `05_fire` → `**05_entry` 합침**, 이후 번호 한 칸씩 당김 (최종 **00~10**).
> **2026-07-16 방향 (대표님):** **공격형 봇** — 적은 심볼·선별된 고품질 기회를 hard ceiling 안에서 집중한다. 아래 §설계 철학이 캠페인의 상위 계약이다.
> **시나리오 정수·스키마 SSOT:** [`04_scenario/Goal.md`](04_scenario/Goal.md) · 구현 체크 [`04_scenario/plan.md`](04_scenario/plan.md).

---

## 🎯 최종 목표 · 큰 그림 (기준점 — 2026-07-16)

> **이 절이 설계·자료조사의 북극성이자 경계다.** 아래 상세(§설계 철학·§파이프라인·§Phase)와 각 층 `plan.md`은 이 그림을 구체화한 것일 뿐이다. **이 그림 안에서는 자유롭게·풍부하게·창의적으로 발산하라** — 넘지 못하는 선(§8 anti-idea·안전 불변식·env 정책)만 밖이다. 좁은 문자 구현이 아니라 폭넓은 조사와 발산이 기본값이다.

### 1. 무엇을 만드는가 (북극성 = 돈을 번다)

코인선물 자동매매 봇 — **공격형 고수익 알파.** 적은 심볼(코어 6)·큰 진입·큰 레버리지로 **고품질 진입을 반복해 큰 수익**을 낸다. make-money가 궁극 목표이고, 안전은 목표가 아니라 못 넘는 제약이다.

**시스템의 정체 (골격 8단):**
`observe`(시점·출처·품질 있는 관측) → `strategy`(탐지기 조합 → 등급 의견) → `scenario`(전략 1:1 도면 · SL/TP 창의적 산출) → `entry`(정밀 자리 1·2차) → `risk`(공격 티어 + 하드 안전선) → `execute`(**paper 섀도우 @ mainnet 실환경** — 실발주만 차단) → `manage`(payoff 심화 · winner 크게) → `learn`(복기 · 티어 보정). **엔진 = 탐지기로 강등**(독립 발주권 회수) · **전략을 폴더에 넣으면 자연히 발화**(플러그인, env=전략층 on/off만).

**★ 구조 확정 5건 (2026-07-17 — 각 층 설계가 이를 따른다):**
1. **2축 구조 = organ × weapon.** 11층 = 공유 장기(organ: 계약·기하검증·게이트·워처·브로커). 전략 = **`weapons/<strategy_id>/` 수직 플러그인 1폴더**(spec + detectors + blueprint + trigger/invalidation 선언 = `WeaponManifest` 1개 export). app이 discovery→레지스트리 조립→**완전성 boot fail-closed**(하나라도 미해결 = 기동 실패). *근거: R1(blueprint 5/8 사망) = 전략이 4곳(families·blueprints·trigger registry·watcher)에 발려 있던 스미어링의 구조적 필연 — 콜로케이션으로 원천 봉쇄. "폴더에 넣으면 발화"의 literal 구현.*
2. **mutation 단일경로 재정의.** 모든 포지션 mutation = 07 경유. **리스크-증가**(진입·불타기) = `(05|08)→06 승인 필수→07`. **리스크-감소**(청산·SL 타이트닝) = `08→07 보호경로 — kill도 차단 불가`(kill=진입 차단이지 탈출 차단 아님). 보호주문 생애: **07이 체결과 원자 배치 → 08 tighten-only 수정 → 06은 증가만 게이트** (R3 소유권 확정).
3. **edge 게이트 부트스트랩.** 페이퍼 학습기 = 스타일 base_R 고정(grade 배율 1.0×)·edge **기록**, 셀(전략×regime×side×style)별 `n_eff≥임계` 졸업 시 **그 셀부터** edge 게이트+티어 배율 arm(단조 검증 후). liquidity·event는 Stage 4 검증/보고 축이며 졸업 PK가 아니다. *근거: "net_lcb>0 통과 뒤"는 n=0에서 충족 불가 → 설계된 매매0(V2 병 재발). 셀별 명시 졸업 기준 = anti-idea "record-only 무기한 shadow"와 구분.*
4. **venue = paper 섀도우 @ mainnet 실환경, 단일 (대표님 2026-07-17 — testnet 완전 제거).** testnet 호가창은 얇아 검증 무효(2026-06-29 기판정 — codex 설계가 재도입한 것 교정). **mainnet 실거래 환경과 똑같이 구현하되(mainnet 공개 데이터·실호가·실체결 스트림 기반 fill/보호주문 시뮬), 매매 기록 = 섀도우, 실거래 발주만 구조적 차단.** 결과: 외부 주문 어댑터 = **0**(testnet 포함 — 유일 executor는 섀도우 시뮬레이터), `RuntimeMode.BINANCE_VIRTUAL`·`EffectEndpoint(demo-fapi)`·X8 testnet adapter = **삭제 처분**, testnet API 키 = **.env에서 삭제 완료**. mainnet 실발주 차단 불변식은 "주문/서명 코드 부재 + arch test(S2-9)"로 강제 — 하위 문서의 testnet/binance_virtual 문구는 이 확정이 override하며 Stage 2 착수 시 각 문서 정정.
5. **진입 차단 권한 = 무효화 조건만, 점수는 차단 금지 (대표님 2026-07-17).** 진입을 차단할 수 있는 것은 **binary·검증가능한 사유 둘뿐**: ①**하드 안전선**(kill·청산버퍼·heat/margin cap·mainnet) ②**구조적 무효화/결격**(무효화 가격 이탈 · 전략 선언 required evidence 부재/상충 · anchor 부재 · geometry 불가(target≤entry, gross RR<1) · 구조<노이즈(atr_floor) · TTL 만료 · 데이터 stale/gap). **연속 점수(strength·confluence·conviction·grade)로는 진입을 차단하지 않는다** — 점수의 권한 = 기록·귀속·(셀 졸업 후) 사이징 티어 입력뿐. *근거: 점수 기준이 캘리브레이션되기 전의 점수-임계 하드게이트 = 검열(censoring) — 차단된 진입의 결과가 안 남아 그 점수가 진짜 나쁜지 영원히 검증 불가(기준을 잡을 데이터가 안 쌓이는 순환 = V2 매매0 변형).* **구분선**: 탐지기의 정의적 발화 조건(예: RSI<35에서만 탐지 — 탐지의 정체성)은 허용, **발화된 CANDIDATE를 후단에서 점수로 죽이는 필터는 금지.** 철학의 "저품질=진입 0"에서 저품질 = **구조적 결격**이지 낮은 점수가 아니다. **모든 차단(deny)은 사유와 함께 09 원장 기록**(BindingTelemetry) — 졸업 후 edge 게이트 deny도 기록해 사후 검증 가능(검열 방지). 졸업 후 LCB 게이트는 실측 기반이라 예외가 아니라 이 원칙의 적용례(실측 n_eff가 쌓인 셀에서만·deny 기록 유지).

**"다 됐다"의 정의 (검증 가능):** 페이퍼에서 (전략 × 상황)별 net-R·payoff가 목표를 넘고 · 저품질 = 진입 0 / 고품질 = 크게 · 안전 불변식(mainnet 차단·kill·SL no-retreat·청산버퍼)이 코드에 실재 · 각 전략이 자기 최적 시나리오·관리와 1:1로 묶여 발화.

### 2. 왜 처음부터 다시 짓는가 (V2의 병)

V2는 **작게 넣어도 안정적으로 손실이 누적되어 사망**했다. 근본은 사이즈가 아니라 ①진입 좌표 단일공장(no_target_zone → 매매 0) ②엔진 병렬 발주 ③payoff &lt; 1 드래그 ④계약의 소비자만 있고 생산자가 없음. **안정성 = 작은 사이즈가 아니라 진입 선별력** — 그래서 부분 수술이 아니라 전면 교체(관측-병행 이행 금지, cutover 전까지 V2 무손상 유지).

### 3. 이것을 위해 뭘 했나 (2026-07-20 현재)

- **설계·승인:** 00~10 Goal/plan/research와 횡단 계약 확정, 대표님 구현 착수 승인 완료.
- **기초 구현:** R1~R7 주요 계약, 18 ACTIVE weapon, public-data observe, shadow execution·보호·원장 구현.
- **단일 파이프라인:** I-1~I-5와 run_forever 조립, crash/fault smoke 완료.
- **관리 심화:** 42a~42h·42i(a~h)·42j(a~d) 완결 — 슬라이스 42 전체(`1bb4e22`, 2209). 상세 커밋·테스트는 §2 표와 session result가 소유한다.
- **학습 귀인:** M9-a/b/c 완결(durable 결정 저널·09 원장·attribution/replay — `87d3df6`, grok 최중검수 S0 lookahead=0).
- **Phase 1 완료·cutover:** Phase 1(V3 이론적 완성) 게이트 7/7 통과(2026-07-20) → 같은 날 05:04 V3 단독 운영 cutover(대표님 지시, V2 봇 중단). 이후 대표님 지시로 V2 코드가 `5dbc104`로 전면 purge됨. 현재 `tests/auto_trade` **3515 passed**(2026-07-26 lead 실행).

### 4. 뭐부터 하나 (작업 순서)

> **🔴 2026-08-01 대표님 방향 전환 (아래 구 큐를 override):** "전략은 일단 다 없애버리고 아예 그냥
> 백테스팅 프로그램 개발하고 거기서 백테스트 돌리면서 전략 하나하나 수립하는거로 하자."
> → **현행 실행 큐 = [`11_replay/plan.md`](11_replay/plan.md)** (R0 조사 → R1 Replay Lab 뼈대 →
> R2 전략 재수립 루프 → R3 코덱스 findings 해소 + A-트랙 앱 네이티브화·최적화 병행).
> 봇 정지 상태(2026-08-01, 포지션 0) · 재가동 roster = 백테스트 통과 전략만. 아래 구 P2 큐는
> Replay Lab과 겹치는 항목(P2-D0 증거·재현성 등)을 R-슬라이스가 흡수하며, 잔여는 R3 재분류를 따른다.

#### (구 큐 — 2026-07-26, 상기 전환으로 동결)

1. **Phase 2 승격용 데이터 준비:** 아래 단일 큐 P2-D0→O6→M10→M6→KX→M7→D1을 구현·재생 검증한다.
   flow producer·ADVERSE/REVERSAL 소비와 `manual:` kill flatten은 이미 실배선이라 다시 만들지 않는다.
2. **promotion-grade 데이터 누적:** D1 통과시각을 기준선으로 기록한다. 기존 누적분은 결정론적 manager
   진단용 provisional 데이터로 보존한다.
3. **후속 알림 슬라이스:** core 준비 큐 뒤 V3 일일 다이제스트·풍부화 알림을 진행한다.
4. **Stage 4:** 충분한 표본 뒤 nested WFA·untouched holdout·net-R 수익 게이트를 실행한다.

### Phase 2 승격용 데이터 준비 큐 (2026-07-26)

> 상세 감사: [`session_20260726_0730_deferred_contract_shadow_readiness_audit.md`](../pipeline/results/session_20260726_0730_deferred_contract_shadow_readiness_audit.md).
> **캠페인 게이트 SSOT(대표님 승인 07-26)**: 이 큐는 [`DESIGN_PROFIT_BREAKTHROUGH.md`](DESIGN_PROFIT_BREAKTHROUGH.md)
> G0~G5의 G0에 해당한다. 승인 4건: G3 사이징 상시승인(점화=G1 실측)·drawdown/daily_loss 실처분
> (KX 후 적용)·M7 외부 LLM 실호출·게이트 SSOT 편입. P2-D0-a(스캔 분모)는 `8c2a16d2`로 배포·수집 개시.
> 구조·생산자·journal·replay·검증기는 데이터 전에 완성한다. 데이터 뒤로 미루는 것은 임계 튜닝, 실제
> `drawdown:` flatten 승격(🔒대표님 승인), LLM 신뢰 가중과 최종 성능 판정뿐이다.

1. [ ] **P2-D0 evidence capture:** scan 분모(candidate/abstain/defer/reject/error), decision-time feature·
   missingness·threshold margin, 06 deny, actual fill, counterfactual, capture-completeness를 append-only 보존.
   **DC1+Capture/Join [~] (2026-08-09):** manage flow 원자료·표본/기준선·PIT availability, 전 producer의 exact
   versioned 3상태 배치, firing/elected/suppressed lattice, resolved config/input/code cohort를 기존 decision journal의
   원자적 1:1 child로 배선했다. 저장 입력만 쓰는 classifier→resolver→playbook full replay와 read-only journal audit,
   scan/manage/risk/effect/fill/funding/outcome/exit-review/counterfactual capture receipt, append-only effect transition,
   revision-aware fee·funding·slippage·book economics, calibration/exit-review content-bound source join까지 착지했다.
   전체 P2-D0는 exact multi-parent protection expectation, capture root/content digest 완전 결속, suppressed/reversal
   counterfactual, disk-full·backup/restore recovery matrix가 남아 계속 열린다.
   소유=[09 plan](09_learn/plan.md#phase-2-선행-p2-d0--승격용-evidence-capture-계약-2026-07-26)+
   [10 plan](10_infra/plan.md#i10a-phase-2-evidence-durability--recovery-matrix-2026-07-26).
2. [ ] **P2-O6 EVENT_WINDOW:** credential-free 일정 producer와 versioned `EventWindowFact`를
   snapshot→scenario→risk→manage→journal의 한 revision으로 연결. 소유=[01 plan](01_observe/plan.md#o6-현행-감사와-구현-계약-2026-07-26).
3. [ ] **P2-M10 lifecycle/stress umbrella:** **08 manage-core는 완료**(pending lifecycle 영속화·journal·새
   handle 전 상태 restart·실 CAS·NaN/inf·statement crash). 2026-08-06에는 watcher closed-bar 생산과
   entry claim/accept/fill terminal TOCTOU·restart도 추가 잠금했다. **umbrella 잔여는 10 I10a:**
   `CaptureCompletenessManifest`, cross-WAL join/conflict, disk-full/journal failure, out-of-order publication,
   backup manifest 전 장애 증명. [08-06 증거](../pipeline/results/session_20260806_0558_watcher_entry_terminal_fsm.md).
   소유=[08 plan](08_manage/plan.md#phase-2-이월-계약-실행-슬라이스-2026-07-26)+[10 plan](10_infra/plan.md#i10a-phase-2-evidence-durability--recovery-matrix-2026-07-26).
4. [ ] **P2-M6 secondary/reverse:** SAME/OPPOSITE/CORRELATED producer, secondary add geometry,
   terminal-proof `ReverseProposal`; 청산 종단 후 fresh 03→06→07만 허용. 소유=[08 plan](08_manage/plan.md#phase-2-이월-계약-실행-슬라이스-2026-07-26).
5. [ ] **P2-KX drawdown counterfactual:** 실행가능 가격·비용을 반영한 would-flatten outcome join.
   실제 `drawdown:`/`daily_loss:` 처분 변경은 별도 🔒대표님 승인. 소유=[08 plan](08_manage/plan.md#phase-2-이월-계약-실행-슬라이스-2026-07-26).
6. [ ] **P2-M7 LLM proposal:** durable outbox/trace, strict parser, deterministic fallback, 기존 manage
   lane 재주입; 노출증가는 06→07, risk-reduce는 기존 protective lane. 소유=[08 plan](08_manage/plan.md#phase-2-이월-계약-실행-슬라이스-2026-07-26)·[06 plan](06_risk/plan.md#m7-llm-proposal-consumer-계약-2026-07-26).
7. [ ] **P2-D1 data-ready E2E:** scan→manage→risk→effect→journal→outcome→restart semantic replay,
   PIT 위반 0·조용한 sink gap 0·필수 join closure를 증명한 뒤 promotion-grade 누적 기준시각을 기록.

### 5. 이 문서를 어떻게 쓰나 (기준점 + 발산)

- **읽는 순서**: 이 절(북극성·경계) → §설계 철학(상위 계약) → §파이프라인·§Phase(상세) → 각 층 `plan.md`(슬라이스).
- **발산은 권장이다**: 매 슬라이스마다 idea-research 1회(생성적 렌즈) · SOTA/문헌 재조사 → 1:1 비교 → 실보완 · **예시는 포인터일 뿐 문자 구현 금지.** "1을 시키면 10" — 좁게 구현하지 말고 폭넓게 조사해 풍부하게.
- **넘지 못하는 선(밖)**: §8 anti-idea 원장(기각된 것 되살리기 금지) · 안전 불변식(mainnet·kill·SL·청산버퍼) · env 정책(파이프라인 토글 신설 금지, 전략층만 on/off).

---

## ★ 설계 철학 — 공격성 × 선별 (대표님 2026-07-16, 캠페인 상위 계약)

> 이 절이 PLAN·전 층 Goal 위에 얹히는 **북극성 계약**이다. 각 층 설계가 이 철학과 충돌하면 이 절이 이긴다.

### 북극성

**적은 심볼(코어 6) · 큰 진입 · 큰 레버리지 · 고품질 진입 다회 → 큰 수익.**
이 봇을 만드는 이유 자체가 "좋은 자리를, 크게, 반복해서" 잡기 위함이다. 소극적 분산·소액 연습이 아니다.

### 모순 해소 — 안정성은 "작은 사이즈"가 아니라 "진입 선별"에서 온다

지난 실패의 정체: 전략·관리가 부실한 상태에서 시드 10%·1배로 들어가도 **안정적으로 손실이 누적되어 사망**했다.
작게 넣는 것은 사망 *속도*만 늦출 뿐 *방향*을 못 바꾼다.

- **작은 사이즈는 리스크 관리가 아니다.** 부실한 엣지를 작게 반복 = 안정적 마이너스 = 결국 사망.
- **진짜 리스크 관리 = 진입 선별력.** 어차피 잃을 자리(불나방)엔 **아예 안 들어간다.** 저품질 신호 = 진입 0. 작게도 안 넣는다. **단 "저품질"의 정의 = 구조적 결격(무효화 조건·required evidence 부재·geometry 불가 — §최종목표 구조확정 5)이지 낮은 점수가 아니다** — 점수-임계로 진입을 차단하면 그 점수가 진짜 나쁜지 검증할 데이터가 영원히 안 쌓인다(검열). 점수는 차단 권한 없음, 무효화 조건이 차단한다.
- 공격적이라고 이상한 신호에 매매하지 않는다. 공격성 ≠ 남발.

### 공격성의 자리 = 검증된 순비용 edge를 하드 상한 안에서 활용

- 공격성은 `EdgeEstimate.net_lcb_after_cost > 0`과 `ExecutionFeasibility`를 통과한 뒤 적용한다. 신호 grade는 설명·귀속용이며 경제적 edge나 사이즈의 대리변수가 아니다. **단 콜드스타트(페이퍼 학습기)는 §최종목표 구조확정 3(부트스트랩)을 따른다** — edge 게이트는 셀별 n_eff 졸업 후 arm, 그 전엔 base_R 고정 + 기록(게이트가 n=0에서 매매0을 만드는 순환 차단).
- 최종 허용량은 `min(edge_budget, depth_capacity, margin_cap, trade_risk_cap, liquidation_cap)`이다. Kelly와 grade는 이 하드 상한을 올릴 수 없다.
- 큰 레버리지 = 큰 notional을 제한 증거금으로 감당하는 **수단**. **실제 트레이드 리스크 = notional × SL 거리(R).** 따라서 레버가 클수록 **SL 규율 + 청산버퍼**가 *더* 중요하다. 공격성은 이 하드 안전선 **안**에서만 커진다.

### 골격 최우선 — 좋은 전략이 빛나려면 마찰 0의 뼈대

신호를 부드럽고 정교하게 **관측·포착·조합**하는 골격이 먼저다. 골격이 정교해야 제대로 된 전략이 빛난다.

```text
observe    신호 수집  — 기존 신호 엔진 = 탐지기(detector)로 강등, 독립 "발주" 권한 회수
   ▼
strategy   전략별 detector 실행 → 구조화 의견  — 단일 엔진 발주 불가, 전략별 필수 증거 계약
   ▼
scenario   그 진입신호 기준 매매 도면 1장 — SL/TP 창의적 산출·1·2차·불타기
   ▼
manage     시나리오 기준 포지션 관리 심화 — winner를 크게(payoff 소유), SL no-retreat
```

**엔진 개혁의 핵심:** 지난 "전략 개판"의 정체 = 엔진들이 각자 독립 발주하거나 서로 다른 주문 경로를
가진 구조다. V3는 엔진을 **의견 생산자**로 제한하고 주문 권한을 05→06→07에 집중한다. 전략별로 필요한
evidence와 disqualifier를 명시하되 보편적인 탐지 개수 K-of-N은 두지 않는다. 강한 standalone 전략도 자기
AcceptanceSpec과 비용후 edge를 통과할 수 있고, 약한 탐지를 여러 개 모았다는 이유만으로 통과할 수 없다.

### 진짜 알파가 사는 곳 (창의·딥)

전략 조합 규칙 · 시나리오 설계 · **SL/TP 산출** · 관리 심화 — 여기가 깊고 창의적이어야 한다.
수익은 사이징 공식이 아니라 **이 품질**에서 나온다. 사이즈/레버는 그 품질을 증폭할 뿐이다.

### 불변 (공격성이 못 넘는 하드 안전선)

mainnet 차단 · kill 우회 금지 · **mutation 단일경로(모든 mutation=07 경유; 리스크-증가=(05|08)→06 필수, 리스크-감소=08→07 보호경로·kill 불차단 — §최종목표 구조확정 2)** · SL no-retreat · **청산버퍼(큰 레버리지의 생명선)**.
공격성은 사이즈/레버 노브이지, 이 하드 안전선을 여는 열쇠가 아니다.

### ★★ env 정책 — 하나의 시스템, 전략층만 on/off (대표님 최우선 원칙)

> **이게 제일 중요하다.** 파이프라인은 기능 모음이 아니라 **하나의 매매 시스템**이다.

- **파이프라인 각 층(01·02·04·05·06·07·08·09·10·00)은 시스템의 필수 장기(organ)다** — 켜고 끄는 선택 기능(feature toggle)이 아니다. observe·levels·scenario·entry·risk·execute·manage·learn·infra·app 은 **항상 있는 뼈대+살**이지, `*_ENABLED`로 끌 수 있는 옵션이 아니다.
- `***_ENABLED` 방식 토글 신설 금지** (파이프라인 전체). 구식→신식 개편은 토글이 아니라 **교체**(구 코드 삭제, 되돌림=git revert). *(구 live의 ~60개 `CRYPTO_*_ENABLED` 방식 플래그를 V3로 이식하지 않는다 — 대부분 항상-ON 시스템으로 흡수하거나 삭제.)*
- **on/off가 허용되는 유일한 곳 = 전략층(03)** — 개별 전략/무기를 로스터 `state`(ACTIVE/DISABLED)로 활성·비활성. 그게 "무기 선택". 이것만 켜고 끄는 대상.
- **env에 들어가는 것 = 세부 튜닝 수치값만** (theta·k·weights·buffer·fraction·threshold·밴드). 이건 섀도우로 돌리는 **다이얼**이지 기능 **스위치**가 아니다. "하드코딩 금지 진의 = 직관 magic number 금지이지 튜닝 수치 env 노출 금지가 아님."
- 안전 clamp([0,1] 등)·runtime 상태(kill 활성/포지션 상태)는 토글도 튜닝도 아니다 — 시스템 불변 장치.

### 수익 게이트 (배관검증 ≠ 수익검증)

각 층 완성조건의 "스모크 통과"는 골격이 도는 증거일 뿐, 돈 버는 증거가 아니다.
**cutover 전, 페이퍼에서 (전략×상황)별 net-R·payoff가 목표를 넘겨야 한다**(§3 Phase 6 · §4 횡단). 큰 레버리지는 엣지를 증폭하므로, 엣지가 음수면 증폭도 음수다 — 수익 게이트는 공격형에서 더 중요하다.

---

## 0. 구축 방법론 (전체 시스템)

```text
① 최종 구현 형태 (각 층 Goal.md)     ← 상위 철학 반영 완료
② 세부 구현 계획 (층별 plan / 슬라이스)
③ 슬라이스마다 자료조사 → 구체화 → 구현 → 검수 → 계약·안전·회귀 확인
```

- **Goal = "다 됐을 때 시스템이 무엇인가"** — 입출력·경계·불변·완성조건 + **이 층이 수익 4레버(빈도·payoff·승률·비용) 중 무엇을 움직이나**.
- **Plan = Goal을 체크리스트·순서로 쪼갠 것** — Goal과 충돌 시 Goal 우선 개정.
- **코드 = Plan 슬라이스 단위** — 라이브 V2(`trade/`·`bot_app/`)는 `5dbc104`로 purge됨(이관 완료). 성능 방향 변경은 전체 파이프라인과 shadow 체결 모델이 닫힌 뒤 AcceptanceSpec으로만 한다.
- 순서 감각: 형태 확정(전 층 Goal) → **골격 마찰 제거(01·03 신호 파이프)** → 중심(04·03) → 벽(06·07) → 진입(05) → 관리 심화(08) → app 조립.

### 층별 Goal 최종형태 상태


| #   | 층        | Goal 최종형태      | 비고                                 |
| --- | -------- | -------------- | ---------------------------------- |
| 00  | app      | [x] 2026-07-16 | 오케스트레이션 only                       |
| 01  | observe  | [x] 2026-07-16 | 시점·출처·품질이 있는 사실만                   |
| 02  | levels   | [x] 2026-07-16 | VPVR major SSOT (SL/TP 앵커)         |
| 03  | strategy | [x] 2026-07-16 | detector 실행 → 구조화 전략 의견            |
| 04  | scenario | [x] 2026-07-16 | ★사건·자본·불타기·SL/TP 정수                |
| 05  | entry    | [x] 2026-07-16 | Fire + leg 요청 (정밀 자리)              |
| 06  | risk     | [x] 2026-07-16 | edge/capacity min-combine + 하드 안전선 |
| 07  | execute  | [x] 2026-07-16 | paper 섀도우 @ mainnet only (구조확정 4) |
| 08  | manage   | [x] 2026-07-16 | **관리 심화 · payoff 소유**              |
| 09  | learn    | [x] 2026-07-16 | point-in-time 원장 + AcceptanceSpec  |
| 10  | infra    | [x] 2026-07-16 | env·state·ws (코어 6)                |


**다음 단계:** 전체 작업 순서·방향·목표 = **§2 작업 순서 (마스터 로드맵)**. 현 위치 = Stage 0(설계·조사 완성). 세부 슬라이스 설계는 그 순서를 따른다.

---

## 1. 파이프라인 맵 (번호 SSOT)

```text
00_app        루프 조립만 (마지막)
01_observe    시장·거시 + 순수 심볼 관측 사실
02_levels     큰 S/R · VPVR (SL/TP·앵커 좌표)
03_strategy   전략 detector 실행 → 구조화 의견     ★골격 품질
04_scenario   전략 1:1 시나리오 · 도면 SSOT       ★중심 (SL/TP 산출)
05_entry      Fire(존·무효) + 1·2차 진입 함수 (정밀 자리)
06_risk       edge/capacity 기반 sizing + 하드 안전선 ★공격성의 자리
07_execute    섀도우 executor (paper @ mainnet 데이터 — 실발주 차단, 구조확정 4)
08_manage     동적 21 상황 → 액션 · winner 극대화   ★payoff
09_learn      불변 사건·귀속 + anti-overfit 검증
10_infra      env 코어6 · state · ws
```


| #   | Goal                                       | 코드                                  |
| --- | ------------------------------------------ | ----------------------------------- |
| 00  | [00_app/Goal.md](00_app/Goal.md)           | `00_auto_trade/src/auto_trade/app/` |
| 01  | [01_observe/Goal.md](01_observe/Goal.md)   | `…/observe/`                        |
| 02  | [02_levels/Goal.md](02_levels/Goal.md)     | `…/levels/`                         |
| 03  | [03_strategy/Goal.md](03_strategy/Goal.md) | `…/strategy/`                       |
| 04  | [04_scenario/Goal.md](04_scenario/Goal.md) | `…/scenario/`                       |
| 05  | [05_entry/Goal.md](05_entry/Goal.md)       | `…/entry/`                          |
| 06  | [06_risk/Goal.md](06_risk/Goal.md)         | `…/risk/`                           |
| 07  | [07_execute/Goal.md](07_execute/Goal.md)   | `…/execute/`                        |
| 08  | [08_manage/Goal.md](08_manage/Goal.md)     | `…/manage/`                         |
| 09  | [09_learn/Goal.md](09_learn/Goal.md)       | `…/learn/`                          |
| 10  | [10_infra/Goal.md](10_infra/Goal.md)       | `…/infra/`                          |


**mutation 단일경로:** 모든 mutation = `07` 경유 — 리스크-증가 `(05|08)→06→07` · 리스크-감소 `08→07`(보호경로, kill 불차단). (§최종목표 구조확정 2)
**신호 흐름:** `01 시장 사실 → 03 detector 실행·조합·등급 → 04 도면 → 05 fire`.
**무기 축(직교):** `…/weapons/<strategy_id>/` = spec+detectors+blueprint+trigger/invalidation 선언 1폴더 → app이 조립·완전성 boot fail-closed. 층은 organ(공유), 전략은 weapon(수직 플러그인). (§최종목표 구조확정 1)

---

## 2. 작업 순서 (마스터 로드맵 — 현 위치 → cutover)

> **이 절이 전체 작업 순서·방향·목표의 SSOT다.** 세부 슬라이스 설계는 이 순서를 따라 각 층 `plan.md`에서 진행한다(로드맵 확립 → 세부 설계, 역순 금지).
> **현 위치**: Stage 0~3 완료. **Phase 1(V3 이론적 완성) 게이트 7/7 통과(2026-07-20)** → 같은 날
> 05:04 V3 단독 운영 cutover(대표님 지시). 현재 = **Phase 2 paper-shadow 검증·수익 게이트 데이터
> 누적**. 최신 완료 증거 = 슬라이스 42 전체 완결(`1bb4e22`, 2209)·M9 학습 귀인(`87d3df6`)·슬라이스 43
> TP/SL 판단구역과 ADD retry 원자성 봉합·현재 스위트 `3515 passed`다. 전체 제품 단계는 루트
> [`PHASE.md`](../PHASE.md)가 소유한다.
> *(원래 층 빌드순서 Phase 0-6 = 코어 구축 순서, 완료분은 §3 체크리스트에 보존.)*

### Stage 0 — 전 11층 설계·조사 완성 ✅ 완료 2026-07-17 (증거 = `pipeline/results/session_20260717_stage0_design_complete.md`)
- **방향**: 구현 전 **00~10 열한 개 층 전부**의 설계(plan 슬라이스=구현가능)·조사(research)를 완성한다. 횡단 설계(엔진분배·사이징·SL/TP)와 검수 findings(R1~R8)는 **해당 층에 녹여넣는다**(별도 트랙 아님). 발산·문헌조사 무겁게(§최종목표 5).
- **목표(done-when)**: **00~10 각 층** `plan.md` 슬라이스 = 구현가능 + `research.md` 완성 + R1~R8·횡단설계 반영. → Stage 1 단일 승인.
- **★ 각 층 설계 = 3-part (대표님 2026-07-16 — 기존 구현 검토 포함):** 각 층은 세 가지를 반드시 통과한다.
  1. **기존 구현 검토** — codex가 방향 확정 **전에** 만든 `00_auto_trade/<layer>` 코드가 **현 방향(북극성·설계결정·엔진분배·사이징·SL/TP)과 맞는지** file:line 대조. (4채널 검수의 R1~R8은 안전/정확성 축 — 여기선 **방향-정합** 축.)
  2. **보완 발굴** — 재조사 → SOTA/현 설계 1:1 비교 → **더 나은 아이디어·빠진 것**(생성적 렌즈, §최종목표 5).
  3. **설계 완성** — ①②+findings 반영해 plan 슬라이스를 구현가능 상태로. 기존 코드 처분 = 유지/수정/교체/폐기 명시.
  > 기존 코드는 출발점이지 정답이 아니다. Stage 2 구현 = 검토된 코드의 최소수정/교체(§9 재설계 도리), scratch 재작성 아님.
- **실행 순서 (설계 의존 웨이브 — 전 층 커버. 중간 "뭐부터" 확인 없음):** 각 층은 그 층 담당 채널이 위 3-part로 설계 완성. `[x]`=완료, `[~]`=진행, `[ ]`=대기.

  **Wave 1 — 기초층 + 횡단 조사 (병렬):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **01 observe** | 관측사실 계약 + **R6 lookahead 봉합** + split-9 수용(O7) | Claude | [x] 07-17 3-part |
  | **02 levels** | 좌표 계약(VPVR·SL/TP 앵커) + L6a LVN회피 쿼리·L6b uncertainty | Claude | [x] 07-17 3-part |
  | **10 infra** | durable store/outbox/env 코어6 + **R8 outbox·4축 AuthorityStore** | Claude+Codex | [x] 07-17 3-part |
  | 횡단→03 **엔진분배** | 57=전부 detector·observe-fact 0 확정 + split 9 | researcher | [x] A1 |
  | 횡단→06 **R4 사이징** | LCB=게이트·티어·shrinkage | Grok+Fable | [~] A2 이론 |
  | 횡단→04 **SL/TP** | 3자소유·VPVR·산출 알고 | Grok | [x] A3 |
  | 횡단→전층 **구조확정 3건** | weapons 플러그인·mutation 경로·부트스트랩 (§최종목표) | Fable(lead) | [x] 2026-07-17 |

  **Wave 2 — 신호·리스크·집행 (◄Wave1):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **03 strategy** | S9 weapons 콜로케이션(declared_trigger_keys·boot 불변식7)+S10 하베스트 H1~H4 | Codex+Claude | [x] 07-17 3-part |
  | **06 risk** | 티어 R4-a~e(calibration_band 채택)·부트스트랩 분기·R4'/R4'' 관리경로 | Fable+Claude | [x] 07-17 3-part |
  | **07 execute** | X5b 보호경로(closePosition·debt exact 0)·X5c kill 불차단 레인·X2b 양자화·X4b stop/TP 시뮬 | Codex+Claude | [x] 07-17 3-part |

  **Wave 3 — 시나리오·관리·학습 (◄Wave2):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **04 scenario** | G1~G10: geometry fail-closed·gross-RR 바닥(S2-2 처방교정)·sl_tp.py·사다리 LVN-skip·fee 2분할·G8=A안 | Claude+Fable | [x] 07-17 3-part |
  | **08 manage** ★ | payoff 실체화: conviction soft-band·구조트레일·조건부 2차·06/07 라우팅(MF1~5) | Fable | [x] 07-17 3-part |
  | **09 learn** | L4b 셀원장·졸업(arm)≠캠페인(promote)·CalibrationStore(CellKey) | Claude | [x] 07-17 3-part |

  **Wave 4 — 진입·조립 (◄Wave3):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **05 entry** | E3b 불변식⑧(invalidation 대칭)·E4b watcher 재배치·E5b dedup=intent_id·E5c CellKey resolve | Claude+Codex | [x] 07-17 3-part |
  | **00 app** | Task4.6~4.10: weapons discovery(불변식7)·RecoveryDecision·escalation 단일화·PortfolioSnapshotPort | Claude | [x] 07-17 3-part |

  > 횡단 조사(엔진분배·R4·SL/TP)는 Wave 1에서 완료돼 해당 층(03·06·04) 설계와 session result에 흡수됐다.

### Stage 1 — 대표님 설계 승인 (게이트)
- Stage 0 **전체 설계 완성 → 단일 승인**(대표님 2026-07-16: 조각별 승인 아님). 설계파일 검토 → 승인. **승인 전 구현 착수 금지.**

### Stage 2 — 구현 (bot off · 순서 중요) — ✅ 대표님 착수 승인 2026-07-17

> **★ 슬라이스 진행 현황 (SSOT — 매 슬라이스 완료 시 이 표 즉시 갱신. 상세 증거 = pipeline/results/session_*)**
>
> | # | 슬라이스 | 상태 | 커밋 | 테스트 |
> |---|---|---|---|---|
> | 1 | R6 lookahead 봉합 (field watermark gate) | ✅ 07-17 | 0f45bd9 | — |
> | 2 | R7 kill CAS + R2 store (AuthorityVersionStore 4축) | ✅ 07-17 | 6819fd5 | 416 |
> | 3 | R2 kill 생산자 (KillPolicy·5사유·recovery 브리지) | ✅ 07-17 | 02533b9 | 439 |
> | 4 | R3 보호주문 substrate (X5b 빌더·X5c 보호레인) | ✅ 07-17 | 22b64cc | 455 |
> | 5 | X5b-b 관리 prepare 레인 (reservation-free·cap 불소비) | ✅ 07-17 | 515e3fa | 467 |
> | 6 | R1a WeaponManifest + boot 불변식 8종 | ✅ 07-17 | d863b17 | 496 |
> | 7 | R1b-1 weapons/ 콜로케이션 + discovery + defaults 해체 | ✅ 07-17 | d4dcf9b | 508 |
> | 8 | R1b-2 → 0-A STOP (죽은 5종 blocker 확정, 승격 0) | ✅ 07-17 | dba5471 | 509 |
> | 9 | 트리거 계약 확장(E-TC) + 4종 승격 → 7/8 ACTIVE | ✅ 07-17 | e10dc6a | 522 |
> | 10 | R4 사이징 티어 + EdgeEstimate 부트스트랩 | ✅ 07-17 | 6a05f5f | 550 |
> | 11 | 섀도우 계좌 원장 + PortfolioSnapshot reducer (R2 종결) | ✅ 07-17 | ac69842 | 569 |
> | 12 | X4b 보호 stop/TP 체결 시뮬 (부트스트랩 순환 차단) | ✅ 07-17 | 33f23f3 | 614 |
> | 13 | E5c CellKey + CalibrationStore 졸업 생산자 | ✅ 07-18 | 89fb55f | 634 |
> | 14 | I3b-a reservation lifecycle (prepare-crash cap 봉합) | ✅ 07-18 | 0805711 | 651 |
> | 15 | S10-H1 설계 패스 (C1/C2 — 판정 10+2건) | ✅ 07-18 | (설계) | — |
> | 16 | S10-H1 구현 (C1/C2 무기, 로스터 9 ACTIVE) | ✅ 07-18 | 5292cc9 | 685 |
> | 17 | H2 gap 정정 (RF4/RF6/RF3 = O2 생산자 선행 확정) | ✅ 07-18 | 1da3341 | — |
> | 18 | H2a RF1_band_fade (로스터 10 ACTIVE — 역할배분 v2 첫 완주) | ✅ 07-18 | 4d49742 | 707 |
> | 19 | O2 코어필드 생산자 (5 필드 Observed — H2b/H4 언블록) | ✅ 07-18 | c0f04e2 | 754 |
> | 20 | H2b RF4·RF6 (첫 field-based 무기 — 로스터 12 ACTIVE, 2렌즈 S0=0) | ✅ 07-18 | 0822998 | 809 |
> | 21 | H3a A5·BM2 + organ 2종 (로스터 14 ACTIVE·H3 분할·BM7 보류 판정) | ✅ 07-18 | a49a4d6 | 843 |
> | 22 | H3b BM3 SuperTrend + M5 최초 선언 (로스터 15 ACTIVE·H1 절단 버그 봉합) | ✅ 07-18 | 5ed32a3 | 863 |
> | 23 | H3c A6 설계 패스 (스코프 컷 판정 10건 — score/D1/div/strong_buy 제외·H4 최초·organ 2종 확정) | ✅ 07-18 | e523f00 | (설계) |
> | 24 | H3c A6 구현 (로스터 16 ACTIVE·SL 앵커 번역·H4 최초 — **H3 완주**, BM7 보류) | ✅ 07-18 | (직전) | 898 |
> | 25 | L2 evaluator 2종+선터치 3구간 불변식 (**로스터 17 ACTIVE 전 가동·DISABLED 0**) | ✅ 07-18 | (직전) | 916 |
> | 26 | X7 passive maker 큐 시뮬 (worst-adverse markout·X9 배선 차단항 3건 이관) | ✅ 07-18 | (직전) | 955 |
> | 27 | H2c RF3 판정 = READY (rolling-z=bounded-window 재유도·observe 파생 스칼라 소유) | ✅ 07-18 | 849a216 | (판정) |
> | 28 | H2c RF3 구현 (**로스터 18 ACTIVE — 전략층 하베스트 완주**·SL wick floor·min-clock) | ✅ 07-18 | (직전) | 1010 |
> | 29 | Stage 3 착수 판정 (이관 원장 → I-1~I-5 의존 순 확정 — §Stage 3 착수 판정 SSOT) | ✅ 07-18 | (직전) | (판정) |
> | 30 | I-1a REST transport+klines 변환기 (V3 최초 네트워크 seam·LSR 미등록 규약 lock) | ✅ 07-18 | (직전) | 1091 |
> | 31 | O5 MarketConditionSet 생산자 (regime 2축+overlay 2종·observe/indicators 신설 — I-2 STOP 해소) | ✅ 07-18 | (직전) | 1137 |
> | 32 | I-2 ScanPipeline 조립 (**첫 회로 통전** — capture·scan·ScanReport·arsenal-유도 limits·per-weapon 격리) | ✅ 07-18 | (직전) | 1173 |
> | 33 | I-3a 배선-전 계약 수정 6건 (deny-마스킹 봉합·fee flow-through·as_of 가드·freshness 게이트) | ✅ 07-18 | (직전) | 1193 |
> | 34 | I-3b ScenarioStore+watch tick (durable lane·CAS·per-leg 격리 — intent 증폭=I-3c 1급 판정 이관) | ✅ 07-18 | (직전) | 1216 |
> | 35 | I-3c 설계 패스 (판정 4건: 06 symbol_position_exists·feasibility 부트스트랩·intent outbox·entry-fill-v1) | ✅ 07-18 | (직전) | (판정) |
> | 36 | I-3c-1 계약·생산자 (symbol_position_exists dedup·feasibility·intent outbox — 2렌즈 S0=0) | ✅ 07-18 | (직전) | 1256 |
> | 37 | I-3c-2 오케스트레이터 (**X9 완성** — 첫 완전 주문 체인·kill resume 차단·crash 멱등) | ✅ 07-18 | (직전) | 1277 |
> | 38 | I-4a concrete 5건 (snapshot SSOT·ReservationReader·bracket·health·fee — 2렌즈 S0=0) | ✅ 07-18 | (직전) | 1316 |
> | 39 | I-4b run_forever 프로세스화 + **codex/grok S0 봉합 통합**(kill TOCTOU·timestamp·partial 검열·boot fresh — 4채널 S0=0) | ✅ 07-19 | (직전) | 1341 |
> | 40 | I-5 스모크+X10 10종 (**🏁 Stage 3 완주** — 한 바퀴 회계 닫힘·crash 복원·src 결함 0) | ✅ 07-19 | (직전) | 1353 |
> | 41 | 08 manage/exit tick + TP bracket (exit_execution 신설 — 닫힘 사이클 완성·SL-only 손실편향 봉합·calibration 자동 유입. 2렌즈 S0=0·보완 5건) | ✅ 07-19 | (직전) | 1360 |
> | 42 | **08 manage 판정 전체** — 42a~42h ✅, 42i 설계 ✅, 42i-a~c ✅(R/MFE 원장·position_version·TP1 멱등·time budget·conviction 4그룹·실 LevelBook, `3379de9`, 1740), **42i-d ✅**(soft fact 5종+REGIME_TRANSITION 라이브 점화·3채널 봉합 8건, `13b4798`, 1781 — [결과](../pipeline/results/session_20260719_slice42id_soft_facts.md)), **42i-e ✅**(THESIS_DISQUALIFIER P1 registry·평가5/unevaluable26 정직 이관·만료 시나리오 join 갭 봉합·grok S1 3건 봉합, `a30e00f`, 1809 — [결과](../pipeline/results/session_20260719_slice42ie_disqualifiers.md)), **42i-f ✅**(ADD 전제 조립 — P5 생산자 2종·이중 ADD 잠금(가용상태 SSOT+rung-stable digest)·원-R 분모 확정·≤P2 생산 억제, `c55d8bd`, 1847 — [결과](../pipeline/results/session_20260719_slice42if_add_assembly.md)), **42i-g ✅**(ADD 실행 닫힌 경로 + ENTRY/ADD 다중-parent 보호 완결 — 증강 레인·keystone e2e·크래시 회귀 3종·grok probe S1 2건 봉합, `a172f09`, 1859 — [결과](../pipeline/results/session_20260719_slice42ig_add_execution.md)), **42i-h ✅(detector/seam)**(kill_exit allowlist·REVERSAL 3-합류·ADVERSE flow 2-합류, `8564cf9`, 1905 — [결과](../pipeline/results/session_20260719_slice42ih_killexit_flow.md); **07-26 현행=flow 실배선·manual flatten 활성, drawdown counterfactual/승격 잔여**). **batch-3 ✅**(grok 델타 MAJOR 2건+blended reduce 사이징 결함, `60e91e5`, 1909), **42j-a+b ✅**(MF6 231쌍 전수 property-lock(feasible 169)·carve-out 2쌍(TP1∩BE graft·LADDER 우선)·CANCEL_RESTING companion 레인(#22 SCALE_IN_INVALIDATED·rung CAS 은퇴)·grok S1 봉합, `4598041`, 2182 — [결과](../pipeline/results/session_20260720_slice42jab_conflict_matrix.md)). **42j-c/d ✅**(F3-stale pure-layer 억제(경계 byte-동일 probe)·add-후-EXH 원-R 불변 lock·§4.4 P0/P1 예외 정밀화·kill 셀 2(DEBT∩KILL=KILL 승 carve-out·DEGRADED∩KILL=유예 유지), `1bb4e22`, 2209 — **🏁 슬라이스 42 전체(a~j) 완결**) | [x] 07-20 | 1bb4e22 | 2209 |
>
> | 43 | **TP/SL 구조좌표 판단구역** — 좌표 도달=P4 판단 개시, 기존 signal/structure/add가 HOLD·부분익절·2차진입 선출, hard SL/P0/P1 불변. 구조 목표 runtime fee/durable precommit·ADD retry/crash-resume·expired READY 원자 release까지 봉합 | ✅ 07-26 | `44a0c7e5` | **3515** · [결과](../pipeline/results/session_20260726_tp_sl_judgment_zone_and_cost_floor.md) |
> | 44 | **X7 maker 프로덕션 배선 A~E + coverage conflict 운영 종결** — aggTrades typed tape·durable cursor·04→05→06→07 선언/승인/accept·delta maker fill·generation STOP·partial reservation·terminal/taker fallback. E-7 REFUTE 봉합 뒤 explicit RECOVER/ABANDON request·raw aggregate proof 재검증·fenced economic convergence·durable audit·pending cancel/supersede CLI까지 완결 | ✅ 08-05 | `bf19b080` + 후속 | 전체 pytest EXIT=0 · [E 결과](../pipeline/results/session_20260805_maker_campaign_slice_e.md) · [운영 종결](../pipeline/results/session_20260805_passive_conflict_resolution.md) |
>
> **다음 대기열:** Phase 2 승격용 데이터 준비(P2-D0→O6→M10→M6→KX→M7→D1) → promotion-grade 데이터 누적 → Stage 4 수익 게이트.
> 세부 계약과 이관 원장은 [`08_manage/plan.md`](08_manage/plan.md) §4가 소유한다.
- **방향**: 기초(안전·계약) 먼저 → 전략 → 잔여. 슬라이스마다 TDD(RED→GREEN) + 4채널 검수(writer ≠ reviewer).
- **목표**: 슬라이스 TDD GREEN + S0=0 + `pytest tests/auto_trade` PASS.
- **★ 구현 도리 (대표님 2026-07-17 — "20년차 전문 트레이더"):**
  1. **매매 상황 전수 대처.** 단순 퀀트가 아니라 노련한 트레이더의 상황 판단을 구현한다 — 불타기/2차진입은 선 터치 즉시가 아니라 **눌림-재개 확인** 후, add×TP1 겹침 같은 **액션 충돌은 해소 규칙을 사전 설계**, 일어날 수 있는 매매 상황을 전략별 워크스루로 **전수 발굴·대처**. **21상황 = 하한이지 상한 아님**(발굴된 신규 상황은 lattice에 추가). 상세 = 08 plan §MF6.
  2. **구현 루프 = 조사→문서→구현 반복.** 각 알고리즘 구현 시 자료조사 선행 + 해당 층 `Goal/plan/research` 갱신(더 풍부·창의·정교·고수익·노련하게) 후 구현. 문서가 코드를 못 따라가는 상태 금지.
  3. **역량 자가확장.** 스킬/CLI/플러그인 제약에 막히면 설치·업그레이드하며 진행 — 후보 발굴→**`건의사항.md`에 기록→대표님 승인 후 설치**(보안민감 필수 경유). 발전을 막는 구식 지침 발견 시에도 같은 채널로 건의.
  4. **건의 채널 = `/Users/ljm/CRYPTO_PROJECT/건의사항.md`.** 외부 API·터미널 설치·지침 개선·스킬 업그레이드 등 대표님 액션 필요 항목을 루프마다 기록, 대표님이 승인/거절/다운완료 코멘트 → 매 루프 시작 시 확인·실행.
- **작업 (의존 순)**:
  1. **기초 봉합** — R6 lookahead → R2+R7 kill → R3 protection(보호경로=구조확정 2) → **R1 = `weapons/` 콜로케이션 재배치 + boot fail-closed 조립**(레지스트리 패치 아님 — 구조확정 1). (소비자만 있고 생산자 없는 구멍 = 생산자 구축, 배선 전 필수)
  2. **사이징·edge** — R4 + EdgeEstimate.
  3. **엔진 분배 실행 + 로스터 24 하베스트** — observe/strategy 이관.
  4. **잔여 R5/R8** — units/heat 이원화 · holdout 영속 · 상태전이 · 복구.

### Stage 3 — 통합 (single pipeline)
- **방향**: `01→…→07` 섀도우 한 바퀴 + `fill→08→06→07` 단일 mutation.
- **목표**: 모든 결정 09 원장 기록 · stale/restart에서 위험 증가 0.
- **★ 착수 판정 (2026-07-18 슬라이스 29 — Stage 2 이관 원장 의존 순 정리, SSOT):**
  1. **I-1 transport·producer 실공급**: klines bootstrap/WS 라이브 transport + M5(BM3)·H4(A6) 캔들 + topLSR·파생 2필드(RF3 — +2콜/심볼 예산 1000req/5min 내 스케줄) + **LSR 600s 다이얼×watermark frame 정책 동시 재설계**(슬라이스 20 이관 — required-field 등록 시 usable 180s가 600s를 사문화하는 충돌).
  2. **I-2 ScanPipeline 조립**: `build_level_book`·`DetectionContext`·materializer·watcher의 생산 호출자 신설(현재 테스트만 — 전 무기 공통 dead-path 해소). noise_buffer 소비자 의미 확정 포함.
  3. **I-3 X9 실행 통합**: 05 EntryIntent→06→07 + **차단항 3건 선해소**(markout↔X6 slippage 부호 단일화 · ShadowBook watermark/coherence 가드(lookahead-class, X6 공유) · maker fee flow-through(effect_store 단일 rate)) + X9 수렴(zero-fill RELEASED·requery) + G2 gross-RR 바닥(04 공유) + TIGHTEN 경로 분리 + protection_lost 배선.
  4. **I-4 루프 배선**: run_kill_producers app tick(R2 잔여) · registry 실소비 · PortfolioRiskSnapshot reducer 소비 · calibration refresh↔proof cadence(REFUTE 재실행 lock).
  5. **I-5 섀도우 한 바퀴 스모크 + X10 crash/fault** → Stage 4 진입.
  - 규율: 각 I-슬라이스 = 기존 슬라이스 규율 동일(브리프→opus 구현→2렌즈→커밋). I-3 차단항은 배선 **전** 해소(quant blocking-at-wiring 판정 채택).

### Stage 4 — 검증·수익 게이트
- **방향**: nested walk-forward + untouched holdout + AcceptanceSpec + (전략×상황) net-R/payoff.
- **목표**: 페이퍼에서 수익 게이트 통과 (배관검증 ≠ 수익검증, §최종목표 "다 됐다").

### Stage 5 — cutover (대표님 명시 승인 후)
- **방향**: V2 freeze → state migrate/drain → V3 paper-섀도우(mainnet 데이터) entrypoint 전환.
- **목표**: 이중 submit 0 · 어떤 결과도 mainnet/live 승격 근거 아님.

### 의존

```text
01 Observe (시점·출처·품질이 있는 시장 사실)
     │
     ▼
03 Strategy (탐지기 조합 → 등급 진입신호)   ◄── 02 Levels
     │
     ▼
04 Scenario (전략 1:1 도면 · SL/TP) ◄── 02 Levels
     │
     ▼
05 Entry(Fire+집행요청) ─► 06 Risk(공격 티어+안전선) ─► 07 Exec
                                   ▲
08 Manage(심화·payoff) ◄── Position · 04 상속       │
09 Learn(point-in-time 원장 + AcceptanceSpec) ───────┘ (allowlisted numeric proposal)
00 App    ◄── 01~10 시그니처 확정 후
10 Infra  ── 배관 (코어6 env 조기 가능)
```

---

## 3. 구현 체크리스트

세부 상태와 잔여 작업의 SSOT는 각 층 `plan.md`다. 여기서는 횡단 완성도만 기록한다.

### Phase 0 - 문서·계약 기반

- [x] 00~10 모든 층 `Goal.md`, `research.md`, `plan.md` 존재
- [x] 생산 package를 `00_auto_trade/src/auto_trade/`로 고정
- [x] 01 facts / 03 detector ownership / 04 coordinate ownership 경계 확정
- [x] 전략 ID와 ScenarioBlueprint의 exact 1:1 registry 계약
- [x] `TradeabilityState`, `EdgeEstimate`, `ExecutionFeasibility`, `OpportunityArbiter` 계약
- [x] 명시적 risk 단위, approval source binding, 21상황 관리 우선순위, AcceptanceSpec 설계

### Phase 1 - 순수 도메인 코어

- [x] 01 immutable snapshot·freshness·health·order-book sequence·coherent deterministic builder core
- [x] 02 immutable LevelBook·profile/build/query core
- [x] 03 detector/spec/roster/exact runner/side별 opinion·abstention/confluence core;

  보편 hard K-of-N 없음
- [x] 04 blueprint registry·geometry·PIT/current-tail edge·capacity·cluster-aware arbiter core; 기본 3 blueprint
- [x] 05 trigger registry·leg lifecycle·quantity-free idempotent EntryIntent core
- [x] 06 explicit-unit sizing·allocation/group budget·portfolio/cluster heat·stale/protection-debt·

  transaction-level shared portfolio/cluster/margin reservation caps·same-intent duplicate deny·
  single-bracket planned-stop MM+buffer·hard-cap approval core

- [~] 08 exact 21 situations·one-action lattice·SL no-retreat·bounded LLM proposal core; 06/07 routing 잔여
- [~] 09 point-in-time event/correction ledger·frozen AcceptanceSpec·trial/holdout core; 통계 엔진 잔여

### Phase 2 - 효과·내구성·복구

- [x] 07 proof-bound payload, one-use CAS, durable outbox, UNKNOWN/late/partial fill,
protection projection과 concrete paper-shadow adapter 완료(X9/X10 포함; 외부 testnet adapter 없음)
- [~] 10 typed mode/core6/endpoints, health/recovery, atomic effect store, monotonic fencing;
process flock/startup/market adapter 미완료
- [~] 00 readiness-aware lifecycle controller·non-overlapping cadence·bounded TaskSupervisor·
typed 05→06→07 prepare service; full composition/watchdog 미완료
- [~] reservation+approval+effect outbox+shared group/portfolio/cluster/margin caps+execution/protection projection transaction;
position/accounting projection 잔여
- [~] aggregate owner lease·fencing token·stable-inode process flock·crash rollback;
boot adapter·migration 잔여

### Phase 3 - 전략·시나리오 완성

- [x] 파일럿 3전략의 6개 closed-bar detector와 long/short mirror, exact strategy-owned registry
- [x] 파일럿 StrategyOpinion anchor를 3개 전용 Blueprint가 정확히 소비하고 nearest fallback을 거부
- [x] breakout Blueprint가 exact anchor의 방향별 실제 돌파를 재검증하고 미돌파 long/short를 typed reject
- [x] legacy 33 strategy/57 engine 전수 inventory 및 pure/coordinate/execution/data/duplicate 분류
- [x] 33/57 disposition manifest와 typed field/candle requirement, causal micro-anchor,

  mandatory/alternative anchor 선행 계약
- [x] L1 FVG reclaim을 첫 원자 이관: `FVGSignal` predicate 재작성, exact micro-anchor Blueprint,

  long/short causal·freshness·geometry 반례
- [x] L3 trendline bounce 원자 이관: trigger-excluded constrained log fit, replayable dynamic anchor,

  bounded touch/deep-penetration reject, next-index retest Blueprint와 long/short/self-reference 반례
- [x] L2 naked POC 원자 이관: UTC daily completed profile identity, POC-bin touch lifecycle,

  closed M15 reversal evidence, exact target/reversal/invalidation Blueprint
- [x] L4 native 3m MR 원자 이관: trigger-excluded frozen BB, RSI/ATR closed evidence,

  band-walk/overlay/cadence fail-close, finite two-leg S7 Blueprint, exact 05 watcher evaluator
- [x] BM1 momentum burst 원자 이관: closed H1/M15 slow-momentum confirmation, trigger-excluded

  median RVOL, controlled impulse anchors, bounded S6 retrace와 exact new-M15 watcher evaluator
- [ ] 나머지 25개 전략 disposition/detector 하베스트와 33개 전체 parity
- [ ] production scan composition에서 01→03→04 단일 호출경로 배선

- [ ] 확정 strategy roster와 각 전략의 exact one blueprint 전체 구현
- [ ] trend/range/transition/shock/drought/cascade/dislocation/contagion/event 상태별 long·short coverage matrix 충족
- [ ] 모든 blueprint의 구조 SL, multi-target payoff, add constraints, expiry/invalidation 테스트
- [ ] 비용·market impact·queue/fill 분포의 state/size-conditioned calibration adapter

### Phase 4 - 단일 파이프라인 조립

- [x] public mainnet read-only collector -&gt; 01 coherent snapshot (Stage 3 I-1~I-2)
- [x] 01 -&gt; 02 -&gt; 03 -&gt; 04 -&gt; 05 -&gt; 06 -&gt; 07 shadow effect 한 바퀴 (Stage 3 I-5 스모크)
- [x] fill/position -&gt; 08 -&gt; 06 -&gt; 07 단일 mutation path (42h~42i-g — 게이트 감사 2026-07-20 PASS)
- [x] 모든 결정을 09 raw event에 point-in-time 기록 (M9-b durable 원장+bootstrap 완결, `87d3df6`)
- [x] stale/UNKNOWN/protection debt/restart에서 신규 위험 증가 0 (게이트 5 회귀 테스트 전수 매핑 PASS)

### Phase 5 - 검증·cutover

- [ ] nested purged walk-forward + untouched holdout + fixed AcceptanceSpec
- [ ] regime×side×liquidity×event cell별 n_eff·net-R LCB·PF LCB·tail/capacity/cost stress
- [ ] shadow fill realism과 Binance virtual lifecycle 검증
- [ ] V2 scan freeze·state migrate/drain·open-state reconcile·owner transfer·이중 submit 0
- [ ] 대표님 명시 승인 후 V3 paper-섀도우(mainnet 데이터) entrypoint 전환
- [ ] 어떤 결과도 mainnet/live/real/prod 주문 승격 근거가 되지 않음

---

## 4. 횡단 체크 (매 Phase)

- [ ] 상위 철학(공격성×선별) 준수 — 저품질 진입 0, 공격성은 사이즈/레버로만
- [ ] **env 정책 준수** — 파이프라인 `*_ENABLED` 방식 토글 신설 0 (on/off는 전략층 로스터만), env=튜닝 수치만
- [ ] Goal 범위 준수 · 주문 단일경로 (05→06→07)
- [ ] mainnet/LIVE 신설 0 · 시크릿 로그 0
- [ ] 하드 안전선(SL no-retreat·청산버퍼) 불변
- [ ] 테스트/스모크 증거 + 계약·안전·회귀 확인 (성능 판정은 최종 AcceptanceSpec)
- [ ] 대표님 감시 슬라이스면 브리핑

---

## 5. OPEN 이슈


| ID     | 이슈                                                                           | 층           | 상태                  |
| ------ | ---------------------------------------------------------------------------- | ----------- | ------------------- |
| O1     | 승인된 strategy roster와 strategy별 blueprint 연구·구현                                | 03/04       | **CLOSED — 18 ACTIVE, Stage 2 하베스트 완료** |
| O2     | Stage 2에서만 확정할 numeric risk/cost/fill calibration                            | 04/06/07/09 | DEFERRED            |
| O3     | durable transactional store/outbox/ownership fencing                         | 07/10       | **CLOSED — I3b/I3c/I4/I5** |
| O4     | concrete public-data/shadow adapters (binance_virtual=구조확정 4 삭제)       | 01/07/10    | **CLOSED — I1/I2/X6/X7/I5** |
| O5     | 08 LLMManagementProposal의 schema/clamp/risk routing                          | 08          | OPEN                |
| O6     | V2 open-state migration과 V3 composition root                                 | 00/10       | OPEN                |
| **R1** | WeaponManifest·weapons 콜로케이션·trigger 계약·L2 lifecycle·production scan composition까지 슬라이스 6~9·25·32에서 구현·배선. | 05/04/03/00 | **CLOSED** |
| **R2** | kill 생산자 → **✅ 완전 종결 2026-07-17**(Stage2 슬라이스3+11): KillPolicy/Producer(5사유)+durable 섀도우 계좌 원장(회계 손계산 검증·crash 원자성)+PortfolioRiskSnapshot reducer(KillFacts 실조립·kill 필드 AuthorityStore 기원·debt=open 기준) — 2렌즈 S0=0. 잔여=app tick 배선(Stage 3, run_kill_producers 단일 진입점) | 06/07/10 | **CLOSED(배선=Stage3)** |
| **R3** | 보호주문 구성 불가 → **substrate+prepare 레인 완결 2026-07-17**(Stage2 슬라이스4·5): X5b 빌더/생산자(debt exact 0)+X5c 보호레인(kill 불차단)+X5b-b 관리 prepare 레인(reservation-free·cap 불소비·브래킷/재arm 충돌 해소·단일경로 가드·구스키마 migration) — 슬라이스별 2렌즈+2R 검수 S0=0. **잔여=배선**: 데드맨·protection_lost·adapter 계약·⚠️X4b debt 합산에서 보호 projection 제외(07 plan §X5b) | 07 | **PARTIAL→배선만** |
| **R4** | edge_risk_slope 과민 → **✅ 봉합 2026-07-17**(Stage2 slices10+13): style×calibration_band 티어+부트스트랩 분기+HeatBudget 단일소스에 이어 digest-bound 4축 CellKey, PIT CalibrationStore, per-cell graduation/전이원장까지 배선. 잔여는 부트스트랩 기아 여부의 Stage4 실측뿐 | 06·09 | **CLOSED** |
| R5     | 생산자·계약 미강제 패턴 → **부분 해소 07-17~18**: units/heat 이원화=R4′ 해소(슬라이스10)·PIT=E5c 배선(13)·fee=원장 회계(11). 잔여=holdout영속·geometry fail-hard·RR바닥(층 plan §검수반영) | 03~09 | **PARTIAL** |
| **R6** | 미래 필드 lookahead → **✅ 봉합 2026-07-17** (Stage2 슬라이스1 — skew 공유 경계·HEALTHY 불변식·2렌즈 2라운드 검수) | 01          | **CLOSED** |
| **R7** | kill claim TOCTOU → **✅ 봉합 2026-07-17**(Stage2 슬라이스2): claim BEGIN IMMEDIATE 내 4축 durable CAS + 레거시 context-gate 삭제 + 단일 DB 소유(split-brain 차단). 2렌즈(grok+codex) REFUTE S0=0 | 07 | **CLOSED** |
| R8     | 상태전이·동시성·복구 묶음 → **2026-08-06 추가 봉합**: intent후 closed-bar invalidation 생산, claim/passive-accept/taker-fill terminal CAS, cancel-pending partial sticky, restart parity 완료. 잔여=06/07→EntryEvent production feedback adapter·동시 watcher identity·tick예외 전달·음수 ES(X9/Stage3 배선과 동시) | 05/07/09 | **PARTIAL** |

> **R6~R8 = codex 4번째 채널(모델-독립) 재검수 발견** — Grok·Claude가 공유한 맹점. 상세·lead 검증 = [`pipeline/results/session_20260716_codex_4th_channel_review.md`](../pipeline/results/session_20260716_codex_4th_channel_review.md). **R6(lookahead)은 quant/Grok이 candle만 확인하고 field 우회를 놓친 것** — 4채널 프로토콜의 순가치 실증.


> **R1~R5 = 3채널 REFUTE 검수(9ef201d, 2026-07-16) findings.** 상세·file:line = 각 층 `plan.md §검수 결과 반영`. lead 실코드 재대조 완료. **공통 진단: 소비자 게이트는 정교하나 생산자·계약 강제가 통째로 빠짐**(테스트 391 전통과가 못 잡는 클래스 — 단일모델 자기리뷰 사각). R1~R3 = 배선 전 필수 해소, R4 = 조사+shrinkage 설계결정.

---

## 6. 현재 스냅샷 (2026-07-26 갱신 — 상세 = §2 슬라이스 진행 현황 표)


| 항목       | 상태                                                             |
| -------- | -------------------------------------------------------------- |
| 문서 00~10 | 각 층 Goal/research/plan 존재                                      |
| 생산 코드    | `src/auto_trade` 11 package + 단일 app composition + durable shadow effect/position 원장 + learning 플레인(결정 저널·09 원장·attribution) |
| 자동 검증    | 슬라이스 43 최종 경계감사·S1 봉합 후 현재 `tests/auto_trade` **3515 passed**(EXIT=0, 2026-07-26 lead 실행) |
| 현재 운영 코드 | **V3 단독 가동** — `run_forever` runtime + 대시보드(V3 직독). V2 봇 중단(코드·데이터 보존, 정리=Phase 5). 운영 cutover 07-20 05:04(대표님 지시) |


### 다음 1칸 (2026-07-26)

**Phase 1(V3 이론적 완성) 완료 → V3 단독 cutover 완료.** 슬라이스 42 전체(a~j)·M9-a/b/c 학습
귀인 닫힘, 게이트 7/7 통과. 현재는 **Phase 2 = 승격용 데이터 준비 → 데이터 누적 → 수익 게이트**로 간다.
현행 잔여는 §Phase 2 큐의 P2-D0/O6/M10/M6/KX/M7/D1이다. flow 이력 producer와
ADVERSE/REVERSAL 소비, `manual:` kill flatten은 07-26 실코드 대조로 이미 배선됐음을 확인했다.
과거 완료 큐를 이 절에 재기재하지 않는다.
*(Stage 0 ✅·Stage 1 승인 ✅·Stage 2 ✅·Stage 3 I-1~I-5 ✅·Phase 1 게이트 ✅·cutover ✅.)*

---

## 7. 갱신 규칙

1. 완료 시 체크 `[x]` + 날짜.
2. 상세는 Goal 또는 층 plan/result.
3. 라이브 `trade` 와 V3 이관 섞지 않음.
4. cutover = 대표님 지시 후에만 Phase 6.
5. **철학 절(§설계 철학)이 각 층 Goal 위에 얹힌다** — 충돌 시 철학 절 우선, Goal 개정.

---

## 8. 캠페인 anti-idea 원장 (flow_V2 하베스트 — 되살리지 말 것)

> 구 flow_V2가 실측·적대검증으로 **기각한** 것들. V3 구현 중 "좋아 보여서" 다시 넣지 않는다(각 층 Goal §하베스트에 상세).


| 기각 대상                       | 이유                         | 대체                                                    |
| --------------------------- | -------------------------- | ----------------------------------------------------- |
| 11인자 곱연쇄 사이징                | 사이즈 0 붕괴(반-공격성)            | 단일 Kelly + min-combine (06)                           |
| 고정 등급배수(1.20/…/0.25) 하드코딩   | 비단조(4.8× 역전)               | 실측 WR 단조성 검증 후 티어 (06·09)                             |
| **무조건** stop-entry 돌파 추격    | 제네릭 추격 −EV(phantom fill)   | retest-limit 기본 + **강한 돌파는 강도게이트 추격**(섀도우 학습, 04 S1ⓑ) |
| 제네릭 k×ATR SL / 고립 SL 확대     | RR 붕괴→진입 역감소               | 구조 무효화 + 버퍼, holistic set (04·05)                     |
| born_pct·engine-name 라우팅    | breakout 굶김·byte-identical | situation_archetype (04)                              |
| 단일 엔진 독립 발주                 | 노이즈·평행 주문경로                | 구조화 StrategyOpinion→공통 04→05→06→07 (03)               |
| 하드 AND 관리 게이트               | 0발화                        | 단일 conviction 연속 soft-band (08)                       |
| min_sl floor 상향             | 패자 2/3=방향오류, 순손실           | 진입 selectivity + maker (04·08)                        |
| 피보/엘리엇 **진입** 좌표            | 반증(익절 참조만 유효)              | 수평 S/R·VPVR (03)                                      |
| event-bus 전면전환·ML meta·grid | 재작성 리스크&gt;이득·E=0          | loop 오케스트레이터 (00)                                     |
| record-only 무기한 shadow 검증   | n&lt;50→1년+ 불가             | 오프라인 replay(상대순위) (09)                                |
| 방식 env 토글(dual-path)        | 이원화                        | 구식 삭제, 되돌림=git revert (전층)                            |


> 단, **세부 튜닝 수치(theta/k/weights)의 env 노출은 유지**(하드코딩 금지 진의=직관 magic number 금지이지 튜닝 노출 금지 아님).
