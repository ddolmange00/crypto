---
type: board
status: active
updated: 2026-09-23
tags: [crypto, phase, roadmap, ssot]
---

# CRYPTO_PROJECT — 제품 전체 작업 계획

> **역할:** 대표님이 확인하는 제품 전체 보드(현재 단계·승격 조건·역사). **v3 목표와 실행 순서의 정본은 이 파일이 아니다.**
> v3(2026-09-23~) 권위 = `STRATEGY.md` → `ARCHITECTURE.md` → `PLAN.md` → `plan/scenario_first_v3.md` → `pipeline/results/session_*`.
> `01_flow_V3/PLAN.md`와 계층 plan은 **현행 Python V3(Arm A)의 역사·유지보수 레인**만 소유하며 새 v3 슬라이스를 받지 않는다.
> 대표님 지시별 수행 여부는 [`01_flow_V3/CHECKLIST.md`](01_flow_V3/CHECKLIST.md)에서 파생 view로 확인한다.

## 1. 현재 실행 커서

| Field | Value |
|---|---|
| Active Phase | **v3.1 설계 확정안 반영 — 진행률 0%(설계 동결), 대표님 최종 OK 대기(2026-09-23).** `STRATEGY.md` v3.1(D-13~D-38) · `ARCHITECTURE.md` v3.1(crate 10·저장 계약표·자동 압축 보관·워터마크) · `PLAN.md` §1 진행률 10행(10%~100%) · `plan/scenario_first_v3.md`(체크포인트·UI 기능명세서). 현행 Python V3 = Arm A 기준선 자산, 라이브 영구 정지(D-36, 봇 정지 14:24 KST·자동기동 결함 `b70d00fa` 제거). 근거 = `docs/research/2026-09-23-scenario-first-v3/`. |
| 최신 UI 재요청 | 09-10 과업형5화면·고정 스크롤·좌우 페이지·거절 사후 결과·백테스트 날짜 재구성 배포. Desk/복기401회귀·watch65·실제2폭16조합 검증, 봇PID/보유/KILL 유지. [증거](pipeline/results/session_20260910_task_workbench.md) |
| Immediate next task | **D08 최종본 준비 완료 — 대표님 확인 대기(2026-09-23).** GPT↔Claude 교차검토와 독립 최종 반증 결과 **P0=0/P1=0**, HTML exact parity·prompt drift PASS. 승인·실행됨: `rust/` workspace 골격(I22 🟡) · 봇 정지(I20 ✅) · GPT 문서 이동. 대표님 확인 뒤 = P0 I21 capability-tier 레이크+holdout 선잠금 → P1 지도 → P2 scenario → P3 I29→**I30-a 기존 관리논리 이관 freeze**→I30 → P5 M1 게이트. 이전 Python 큐는 `01_flow_V3/PLAN.md`에서 Arm A 역사로 보존. |
| 이전 Phase (이월 보존) | **Phase 2-G0 — promotion-grade evidence closure.** F축은 2026-08-18 완료했고, 중단한 5년 Replay 캠페인의 런·데이터셋·Replay Lab은 보존한다. **2026-09-03 현재 실행선은 실가동 관제·라이브 결함 수술로 옮겨가 있다**(봇 paper-shadow 실가동 중) — 아래 promotion-grade 큐는 그대로 열린 이월이다. |
| 이전 실행 커서 (09-05~09-07, 현재 권위 아님) | **(09-05 저녁) 캠페인 4차 = 라이브 결정 프레임(watch/manage 가 45s 스냅샷 mark 대신 ≤1s 스트림 호가 mid 를 PIT-정직하게 판정) + HTF 구조 반전 disqualifier — 코드·회귀·2렌즈 검수 반영 완료, 봇 재기동 완료(대표님 직접, 09-05 22:05·23:51 KST) — 첫 3.5h 실측: watch 심볼-틱 99.7% 스트림 호가 판정(median 1.06 bps) · 04 물질화 109(전부 A6 XRP long) · 05 봉경계 쿨오프 hold 4 → 인텐트 0 · 06 도달 0. `/loop` 1회차(09-06) 원인 확정 = opportunity gate `market_view:not_selected`(대표님 채택 V-3 유니버스가 유일 셋업 XRP long 을 배제) — 3.5h 무음 보류의 관측 구멍 봉합(`watch_dispositions.sqlite3` 원장·60s census·래치 로그·일일 리포트 실건수, PLAN #16) · 🔒 유니버스 규칙 ⓐ유지/ⓑ확대/ⓒ소프트 대표님 판정(추천 ⓐ) · 종료 경로 잔여(데스크 롱폴 vs 15s 종료 예산) 해소(PLAN #17) · 3차 이월 κ 정규화 분모·giveback 자체 k 구현 + 2렌즈 반영(승격 전 k 하한 150 = 라이브 가중 불변, PLAN #18) · RS 입력 기록·무효화 폴백 census(PLAN #19·#20) · **`/loop` 종료 09-06 04:31 — 커밋 7건, 라이브 PID 14096 은 라이브 프레임+HTF 코드까지만 반영, 나머지 6 커밋은 🔒 재기동 대기** · 다음 수술 = 선별 심볼 위 03/04 공급(유니버스 판정 ⓐ 전제)** · **2차 재기동 09-06 09:34 KST(PID 31716, 7커밋 전부 라이브)** → 첫 체결 2건(ETH A6 long 스톱 12회 전진·부분청산 / BNB L1 short) · 06 7일 census deny 683 최다 = `size_below_economic_floor` 345(🔒 다이얼 판정) · 05 깔때기 census(PLAN #21 `f3d2e6c8`) · manage 저널 divergence 클래스 제거 + 결정-시각 호가 읽기(PLAN #22 `2caca58d`, 🔒 재기동 시 반영) · **대표님 일괄 승인(09-06 13:0x) → 3차 재기동 13:54 KST(PID 27036, #21·#22 라이브)** · push · `deepseek-r1:7b` · 사이즈 하한 변경 없음 · 유니버스 ⓐ 확정 · **03 근접-실패 census**(PLAN #23 `69bef305`: 14/19 무기 후보 0 의 '어느 가드' 를 원장에 — ✅ 4차 재기동 14:47 KST PID 37760 로 가동, 첫 2스캔 96행 → ACTIVE 7/7 `accb6b1a` → **PASSIVE 12/12 `a721e103` = 19/19 계측, 6차 재기동 09-07 00:09 KST PID 36000 으로 `uninstrumented` 0 착륙**; manage 레인 수정 사후 검증 = XRP 숏 2건 저널 130/130 호가 basis·DIVERGENCE 0) · 잔여 위험 해소 `f440e75d`(복합 코드 19곳 분리·리포트 frames 정직화·push, 7차 재기동 01:07 KST) · census 예비 판독 = 임계 단일 병목 RF3/RF4/RF6(100%)·RF1(94%)·BM1(92%)·L3(62%)·B(44%) → **마진 분포 계측 PLAN #24 구현·착륙(`af8a4b0d`, 8차 재기동 02:10 KST, 19무기 79 사이트·5빈 원장·리포트 `relax_admits`)** → **PLAN #25 `1a1a6da4` = Replay Lab 완화 채점 경로(force_state·MFE/MAE·excursions) + 파일럿: RF3 z 완화·BM1 형상 완화 데이터로 기각(후보 +0), AND 복합 3곳 분리 `f8f52c42`** → 다음 = 09-08 00:05 리포트 `relax_admits` 로 `0.95-1.00` 빈이 실린 셀만 리플레이 채점(`01_flow_V3/PLAN.md` #15 · 증거 `pipeline/results/session_20260905_2000_live_decision_frame.md` §6; 대표님 북극성 = **일일 +50% 이상**). 그 앞 3차 = **(09-05 오전) +30%/일 캠페인 3차 = 부검·갈아엎기 배치 1~3 가동(07:38 KST) + 2렌즈 검수 교정 반영(회귀 → 커밋 → 재기동):** 시장관 층(BTC bias·RS 선별·노출 예산 R 단위/gross 3R)·06 RR 게이트(불리한 진입가 앵커, 진입+ADD 레인)·로스터 ACTIVE 7/PASSIVE 12(+04 강등무기 deny-list)·공개 WS 평면(이 호스트 = bookTicker/depth 만)·excursion 기반 유동 관리·일일 자가복기 00:05 KST. 다음 = 일일 리포트로 06 deny/04 defer census·E[R] **2주 표본 실측**(공급 축소 5중 복합 감시) → κ 정규화 분모·giveback 자체 k·RS 초과수익 분모 교정 → keepalive 활성(control 레지스트리, 타 세션) → 공격 티어 다이얼·`max_daily_loss_fraction`(대표님 판정) → 결함 B 수술 → P2-D0/I10a → O6 → M7 → D1. 증거 = `pipeline/results/session_20260905_full_audit_and_surgery_plan.md` |
| **✅ 채택(09-08) · 🟡 실행 중 — V2 전면 재설계(Phase "V2 rebuild")** | 대표님 지시로 Claude Fable × Codex Astra 가 공동 작성한 [`01_flow_V3/DESIGN_V2_REBUILD.md`](01_flow_V3/DESIGN_V2_REBUILD.md) — 대표님 판정 5건(09-08): 측정 정의 채택·계획 채택·위임표 항목별 발효(§15.5)·Codex 일꾼 유지·**루프 착수**. 대표님이 정한 위험·안전 수치 계약은 구속 해제(실거래 차단만 절대, §15.2). 실행 큐 = PLAN.md §V2 rebuild(S01~S18), 브랜치 `feature/v2-rebuild`. **09-09 인수: S01~S05·S07~S09 및 S16 주요 구현 반영, S06·S10·S12 기존 구현 인수·교정 및 전체 회귀 7194 passed, 1 skipped. 세 슬라이스의 잔여 계약은 진행 중. Fable 한도 이후 Codex 병렬 구현 + GPT Web 검수 사용; 완료/미완 세부 상태는 실행 큐와 각 세션 결과가 소유한다.** 증거 = [세션 결과](pipeline/results/session_20260907_v2_rebuild_joint_plan.md) |
| 09-11 연구 보강 1차 반영 | 포획률 단위·역사값 소비·현금 대사·시나리오 생성 후 침범/의미 구분·L1/L2 배선 교정. **엔진7435 passed/1 skipped + 소비자172 passed**, 검증 전후 소스·테스트655파일 변경0. 운영 재시작 미실시. 현금 경로·영속 시점 계약 등 후속은 중앙 PLAN에 유지한다. [증거](pipeline/results/session_20260911_algorithm_improvements.md) |
| 09-11 후속 통합 검증 | 영속 진입 이력·현금 경로/peak·복기 소비·nq 및 실제 tape/book 재생 보완. **엔진7669 passed/1 skipped + 소비자177 passed**, 659파일 검증 중 변경0·검증 소스 보존. 당시 통합 기준이며 이후 S11/S12 검증은 아래 최신 결과로 구분한다. 운영 재시작 미실시. [증거](pipeline/results/session_20260911_algorithm_continuation.md) |
| 09-11 S11/S12 통합 검증 (당시) | S11 관측 근거·개정·물리 가시성·소비자·복구 계약과 S12 합성 기능 검증 반영. **엔진7740 passed/1 skipped + 소비자347 passed**, 663파일 동일. skip은 Windows symlink 권한 부족이다. S11 패밀리와 S12 경제 비교는 열린 상태이며 운영 재시작 미실시. [검증](pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/results.md) |
| 09-11 실행 선언 철회 최종 회귀 | 원 episode의 미체결 ENTRY 권한 철회와 수락된 maker 대사·보호를 분리했다. **엔진7830 passed/1 skipped·소비자347 passed**, 663파일 동일·R2 두 S1 종결. skip은 Windows symlink 권한 부족이다. 운영 재시작 미실시, 최종 문서·증거 봉인은 lead가 별도 수행한다. [구현·검수·검증](pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/results.md) |
| V3 target runtime | `paper-shadow @ mainnet public data` (주문·서명 코드 0) |
| V2 cutover state | 운영 cutover 완료(07-20 05:04) — V2 봇 중단 · V2 코드는 `5dbc104`로 전면 purge(대표님 지시 선집행) |
| Mainnet/live trading | 영구 차단 — 공개 시장데이터 읽기만 허용 |
| Phase update source | 실코드 + `python3 -m pytest` 결과 + `pipeline/results/session_*` |

Phase 1(V3 이론적 완성)은 2026-07-20 완료됐고(§4 게이트 7/7), 같은 날 05:04 대표님 지시로 V3 단독
운영 cutover가 이뤄졌다(V2 봇 중단). 이후 07-20 대표님 지시로 V2 코드·데이터·테스트가 `5dbc104`로 전면
purge됐다. 최신 증거 = 슬라이스 42 전체(a~j)·M9-a/b/c 학습 귀인(`1bb4e22`·`87d3df6`)과
슬라이스 43 TP/SL 판단구역·구조 목표 비용 하한·ADD retry 원자성 봉합이다. 최신 저장된 전체 회귀 증거는
캠페인 4차 세션의 **`6417 passed, 1 skipped`**(2026-09-05, `tests/auto_trade`,
`pipeline/results/session_20260905_2000_live_decision_frame.md` §4)이며, 이후 변경은 각 슬라이스의 표적 검증과
최종 전체 회귀로 다시 증명한다.

**2026-09-03 실행선 실측.** 봇이 paper-shadow 로 실가동 중이고(하트비트 정상·kill_entries=0·열린 포지션 2),
이 국면의 작업은 문서 큐가 아니라 라이브가 드러낸 결함이 순서를 정한다(§3-O⑥ — 정적 검수가 못 잡는
환경·시간 개입 계열). 9월 진행분: CR-4 배선 전 MAJOR 3건(`session_20260902_cr4_prewiring_majors.md`) ·
CR-2 관제 배선과 실가동 재개·결함 A(호스트 시계) 종결(`session_20260903_cr2_control_wiring.md`) ·
봇-앱 수명 분리와 모바일 데스크 보강(`29a4f031`·`72d7a781`) · **리플레이 기본 채점 권한을 LATTICE(라이브
거울)로 개정**(`7260e210` — 대표님 (b) "지금 돌고 있는 봇 그대로를 백테스트로 검증", report 5/batch 7).
관제 큐(CR-*) SSOT 는 `~/orca/control/tasks/crypto.jsonl` 이며 이 파일은 그 큐를 복제하지 않는다.
잔여 계약의 횡단 순서는 `01_flow_V3/PLAN.md`, 세부 소유는 `01_observe`·`06_risk`·`08_manage`·
`09_learn`·`10_infra`의 `plan.md`다. 2026-07-26 감사로 기존 이월 문구 중 **flow 이력 생산자와
ADVERSE/REVERSAL 소비 배선은 이미 완료**, `manual:` kill_exit도 이미 실제 활성임을 재확인했다.

## 2. 문서 권위와 읽는 순서

```text
[v3 목표/구현]
STRATEGY.md
  무엇을 만들지 · 매매 의미론
└─ ARCHITECTURE.md
   crate/계약/소유권
   └─ PLAN.md
      열린 실행 큐
      └─ plan/scenario_first_v3.md
         승인된 ID 상세
         └─ pipeline/results/session_*
            완료 증거

[Arm A 역사/유지보수]
PHASE.md
└─ 01_flow_V3/PLAN.md
   └─ 01_flow_V3/<NN_layer>/{plan,Goal,research}.md
```

- 구현 사실의 최종 권위는 현재 코드와 테스트다. 문서 의도·정적 등록·테스트 전용 배선·실제 runtime
  composition을 구분한다.
- 완료 증거는 `pipeline/results/session_*`, 과거 원문은 Git 이력에 둔다.
- `docs/research/2026-08-08-flow-v2-archive/flow_V2/`는 역사 설계 문서다. 라이브 V2 코드(`trade/`·`bot_app/`·`bot.py`·`main.py`·`backtest.py`)는
  2026-07-20 커밋 `5dbc104`로 전면 purge됐다(대표님 지시 "V2 지워버리자"). V3 목표·진행 권위가 아니다.

## 3. 전체 승격 순서

| Phase | 목표 | 현재 판정 | 상세 |
|---|---|---|---|
| **1** | V3 단일 폐회로의 이론적 완성 | **✅ 완료 (2026-07-20)** | §4 게이트 7/7 · `01_flow_V3/PLAN.md` |
| **2** | paper-shadow 최종 검증·수익 게이트 | **진행 중** (cutover 07-20 05:04 · diagnostic/provisional 누적 + 승격용 evidence 준비) | 준비 게이트 뒤 promotion-grade 누적·Stage 4 |
| **3** | V3 정본을 읽는 전용 Desk | **✅ 완료** | 구 :9102 Dashboard 삭제·Desk :9103 일원화, V3 원장 직독·실브라우저 QA 완료(2026-08-18) |
| **4** | Telegram 알림·조회 관제 | 🟡 알림+조회 desk 구현 · 재시작 후 운용 | V3 알림 + `infra/telegram_desk.py` 명령(`/status`·`/positions`·`/today`·`/market`·`/news`·`/macro`·`/kill`·`/killclear`) · financial kill 원격 해제 없음 |
| **5** | V2 정리 | 🟡 V2 코드 purge 선집행(`5dbc104`) · 잔여 정리는 승인 후 | cutover는 07-20 05:04 완료 · V2 코드 삭제는 대표님 지시로 선집행됨 |
| **6** | **v3 시나리오 우선 커널(Rust)** — 지도·카드·캠페인·섀도우·재생 → M0/M1 게이트 → 라이브·인수 | ⬜ 정본 검수 대기 (2026-09-23) | `PLAN.md` §1 P0~P8 · `plan/scenario_first_v3.md` · 정본 `STRATEGY.md` v3 |

부분 코드나 테스트 존재만으로 Phase를 완료 처리하지 않는다. 완료 게이트와 실제 producer→consumer→runtime
배선을 모두 확인하고 대표님 승인 조건이 있는 단계는 승인 후에만 승격한다.

## 4. Phase 1 — V3 이론적 완성

### 목표

```text
Observe → Strategy → Scenario → Entry → Risk → Execute
                                      ↑          ↓
                                   Manage ← Position
                                      ↓
                                    Learn
```

mainnet 공개 시장데이터와 체결 스트림을 입력으로 사용하되, 모든 체결·보호주문·계좌 상태는 내부
paper-shadow 원장에서만 발생한다. 외부 주문·서명 adapter는 두지 않는다.

### 완료 게이트

- [x] 00~10 모든 계층의 필수 producer와 consumer가 단일 composition root에서 실제 연결됨 (M9-b로 09 원장 배선 완료 — LLM(M7)·O6 feed=Phase 2 이월, lead 판정 2026-07-20)
- [x] 전략별 detector → blueprint → watcher → trigger/invalidation → risk → shadow execution 1:1 추적 (18/18 ACTIVE·boot fail-closed 8불변식)
- [x] 진입·추가진입·축소·청산·보호주문이 승인된 06/07 단일 mutation 경로만 사용 (호출자 전수=app 4파일·service arch test 잠금)
- [x] 관리 soft facts·conviction·ADD·충돌 매트릭스와 learning 귀인이 닫힘 (42i-c/d/f/g·42j·M9-a/b/c)
- [x] restart·stale·gap·partial fill·unknown·kill TOCTOU에서 위험 증가 0 (시나리오별 회귀 테스트 전수 매핑)
- [x] `tests/auto_trade` 전체와 관련 아키텍처·안전 검사가 통과 (**2268 passed EXIT=0**, 2026-07-20)
- [x] 열린 항목이 `01_flow_V3/PLAN.md`와 계층 plan에만 존재하고 임시 task 문서가 누적되지 않음

> **Phase 1 완료 (2026-07-20)** — 감사·최종 판정 = [게이트 감사](pipeline/results/session_20260720_phase1_gate_audit.md) · [M9 완결·게이트 통과](pipeline/results/session_20260720_m9_attribution_phase1_close.md). 당시 이월 목록은 M6·M7·flow 이력·kill_exit·O6·M10이었다. **07-26 현행 정정:** flow 이력/ADVERSE/REVERSAL 배선과 `manual:` kill flatten은 완료됐고, 실제 잔여는 Phase 2 §5와 V3 PLAN의 P2 큐다.

## 5. Phase 2 — paper-shadow 검증·수익 게이트

- [ ] **승격용 데이터 준비 게이트:** candidate/abstain/defer/reject/error 분모, 결정시점 feature·freshness·
  정책버전, 06 deny, 실행결과, counterfactual, capture-completeness를 append-only로 보존하고 semantic replay·
  restart parity를 증명
- [ ] O6 `EventWindowFact`를 snapshot→scenario→risk→manage→journal의 한 revision으로 결속하고,
  M7 proposal journal·기존 06/07 재라우팅과 D1 통합 승격 verifier를 구현
- [x] M6 SAME-side secondary는 완료. 자동 reverse는 2026-07-29 대표님 판정으로 철거했으며 재구축하지 않음
- [x] KX 비용정직 counterfactual/outcome join과 `daily_loss:` 처분은 완료. `drawdown:` 신규 trip은
  영구잠금 구조 때문에 2026-08-04 은퇴했으며 과거 ghost latch 해제·호환 관측만 유지
- [~] **M10 manage-core는 완료**; 상위 P2-M10은 10 I10a의 capture-completeness/cross-WAL/
  disk-full·journal/out-of-order/backup recovery 증명 때문에 계속 열림
- [ ] 전 계층 완성 후 nested walk-forward와 untouched holdout 실행
- [ ] 전략×regime×side×style 셀별 표본·net-R·payoff·비용·MDD 판정
- [ ] funding cost, KST 일일 경계, 02~06시 유동성, CPI/FOMC, stablecoin depeg 반영
- [ ] 배관 통과와 수익성 통과를 별도 판정하고 표본 부족을 실패와 구분
- [ ] 검증 결과로 임계 수치만 조정하며 미완성 구조를 성능값에 맞춰 되돌리지 않음

2026-08-09 P2-D0 보완으로 scan/manage/risk/effect/fill/funding/outcome/exit-review의 capture-completeness,
전 manage producer의 exact versioned 3상태 trace, 저장 입력만 쓰는 classifier→resolver→playbook full semantic
replay와 read-only durable-journal audit, risk→effect→fill→calibration/exit-review content-bound join이 추가됐다.
effect transition clock과 fee·funding·slippage·book economics도 append-only/PIT projection으로 확장됐다. 다만
부분청산 뒤 multi-parent 보호의 사전 기대 topology, capture attempt의 root/content digest 완전 결속,
전 counterfactual 종류(suppressed/reversal)와 disk-full·backup/restore recovery matrix가 완결되지 않아
현재까지 쌓인 원장은 **승격·임계 튜닝의 최종 증거로는 잠정 데이터**다. 위 준비 게이트 통과
이후 기록을 promotion-grade 기준선으로 삼는다. 이 문서 갱신은 실행 중 runtime을 시작·중단하거나 `.env`를
변경하는 승인이 아니다.

**수익 돌파 게이트 구조 편입 (대표님 승인 2026-07-26):** Phase 2의 수익 축 실행 구조 =
[`01_flow_V3/DESIGN_PROFIT_BREAKTHROUGH.md`](01_flow_V3/DESIGN_PROFIT_BREAKTHROUGH.md)의
**G0(P2 큐)→G1(기대값 양전환)→G2(러너 공장·사냥)→G3(사이징 6배)→G4(차별화)→G5(수익 게이트)** —
북극성 = 일 +10% 이상(§0.3 목표 고정). 대표님 4건 일괄 승인(07-26): ①G3 사이징 6배 = **상시 승인**
(적용 점화 = G1 실측 통과 즉시, 재승인 불요 — 다이얼 콤보는 설계 §5-A/G3) ②`daily_loss:`
실처분은 적용 완료. 당시 `drawdown:` 승인은 08-04 영구잠금 제거 지시로 supersede되어 재활성 대상이 아님
③M7 외부 LLM 실호출 제품 결정 승인(credential·env·runtime 활성은 별도) ④본 게이트 구조의 SSOT 편입.

## 6. Phase 3~5 제품 표면과 cutover

- Desk·Telegram의 데이터/LLM 표면은 V3 원장·상태를 read-only로 소비한다. 명시적 운영 제어는 확인 절차를
  거쳐 기존 관리 CLI/runtime seam에 위임하며, 별도 매매 판단이나 주문 경로를 만들지 않는다.
- cutover는 V3 paper-shadow 진입점으로의 전환이며 mainnet 주문 활성화가 아니다(07-20 05:04 완료).
- **V2 코드 정리 선집행(2026-07-20):** cutover 후 대표님 지시("V2 지워버리자")로 `trade/`·`bot_app/`·`bot.py`·
  `main.py`·`backtest.py`·V2 데이터·테스트가 `5dbc104`로 전면 purge됐다. 보존 = `data/auto_trade_runtime`
  (V3 store)·`v2_perf_history.json`(성과곡선 소스)·`docs/research/2026-08-08-flow-v2-archive/flow_V2/`(역사 문서). 이중 실행 0은 봇 중단으로 확보.
- Phase 5 잔여 = purge 후 stale 참조·문서 정리(본 감사 포함).

## 7. 변경 규칙

- **v3(2026-09-23~) 권위 = `STRATEGY.md` → `ARCHITECTURE.md` → `PLAN.md` → `plan/scenario_first_v3.md` → 증거** (STRATEGY D-5·D-22).
- `PHASE.md` = 제품 전체 보드/역사. v3 세부 큐를 독자적으로 소유하지 않는다.
- 대표님 지시별 수행 여부·상세 링크: `01_flow_V3/CHECKLIST.md` (파생 view, 계획 권위 아님).
- **Arm A** 중앙 큐/계층 계획만: `01_flow_V3/PLAN.md` → `01_flow_V3/<NN_layer>/plan.md`; 새 v3 작업을 여기 추가하지 않는다.
- 옛 `Goal.md`·`research.md`는 이관 근거/역사 자료이며 v3 정본과 충돌하면 정본을 우선한다.
- 완료 증거: `pipeline/results/session_*`; 장문 과거 로그는 Git 이력
- 임시 작업 파일은 원칙적으로 만들지 않는다. 불가피한 경우 한 건만 두고 완료 즉시 위 SSOT에 흡수 후 삭제한다.


09-11 S12 측정 등록·통계 원값 보완 검증: **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 운영 재시작 없이 TEMP 회귀·독립 quant/safety 검수를 수행했다. 과거 maker0·경제 미측정은 유지한다. [증거](pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md).
