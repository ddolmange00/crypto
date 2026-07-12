---
type: design
status: active
updated: 2026-07-04
component: entry
tags: [crypto, entry, gate, order, ev, sizing, grade, broker, restructure]
---

# 07_entry — 구조도

> ⚠️ **경로 stale — trade/ 승계 (2026-07-12)**: 이 문서가 가리키는 `engine/execute/execution/executor.py`·`engine/decide/signal/{grade,seq_quality}.py`·`engine/risk/risk/{kelly_sizing,leverage_policy,seq_quality}.py` 등은 Wave 3(04_entry)에서 `trade/entry/`로 이주 완료됐다. 현재 SSOT = `whitepaper/04_entry.md`(+말미 정오표) · `flow_V2/04_entry/{research,plan}.md` · `trade/entry/DESIGN.md`. 아래 본문은 engine/ 시대 설계 기록으로만 참조.

> 시나리오/반응 신호를 받아 **진입 결정·게이트·발주**한다(EV·순노출 조정 → grade·사이징 → OrderRequest). 10-컴포넌트 재편(마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`)의 07번 — engine 75파일, 최대 컴포넌트. 이 파일 = 최종 형태 권위(plan=계획, research=근거).
> ★★review_priority: order_execution·position_sizing·gate_policy·broker_adapter — 실거래누수 1순위. 불변(코드가드): mainnet 실주문 절대차단(3중 게이트)·전 발주 kill_switch 상류 경유·방향 hard-veto 0(도리#1).

## 1. 역할 (답하는 유일 질문)
"이 진입 후보(계획형 시나리오 or 반응형 신호)를 실제로 발주하는가 — 발주한다면 얼마의 사이즈·레버리지로, 어떤 등급으로?" — **진입 최종 결정 + 게이트 통과 판정 + broker 발주.** 방향·좌표는 상류(04/05/06)가 정하고, 여기는 EV·순노출·등급·사이징을 확정해 `OrderRequest`로 broker(testnet/paper)에 넘긴다. 리스크 게이트 자체(청산거리·heat·킬스위치)는 08_risk 소유 — 여기는 그 게이트를 *경유*한다.

## 2. 입출력 계약
- 입력:
  - 계획형: 05_scenario fire → `build_scenario_signal`(좌표 재산출) → `TradeSignal`.
  - 반응형: 06_reactive `tier1_dispatcher` → `Executor.execute_signal`.
  - 등급 입력: analysis_score(confluence 방향점수 + setup 품질 `cond_sat`).
- 출력: `OrderRequest`(base.py 계약) → broker.submit_order(risk gate 경유). 체결 시 Position.
- 생산자→소비자 (⭐ OrderRequest seam):
  - `executor.py:933` `request = OrderRequest(...)` = **진입 발주 seam**. 이 2줄이 max_concurrent·S5 by_strategy·leg2·재시작 동시 해결 급소(메모리 급소#1).
  - 단일 발주 chokepoint = `risk_submit.py:60-67 submit_order_with_risk_gate` = `evaluate_order(req)` → `allowed`면만 `broker.submit_order`. 전 발주가 이 게이트 또는 `executor.py:949` 직전 evaluate_order 경유(유일 예외=event_reduce None-branch, ALL_BLOCK fix 적용).

## 3. 결정 기준
- **EV 판단(RR 하드컷 폐지)** — 진입 판정 = EV = 승률 × RR. 현행 RR≥1.0 3중 강제(SEQ_LIVE_RR_MIN·RR_ABS_MIN·blended)를 EV 판단으로 대체. -EV 하드플로어(coord·min_sl·risk·kill)만 하드 차단.
- **심볼당 순노출 조정** — 같은 심볼에 방향 충돌(롱 후보 + 숏 후보) 시 순노출로 해소(신설). 현재는 duplicate_position_guard가 이진 차단.
- **분위수 등급 + scout-tier**(§a, GRADED_ENTRY) — 절대 cutoff 64 폐기(score 분포 6~34에서 무의미). 분위수 등급(A+~10%/A~30%/B~60%/scout 그외)으로 분류, C도 0 아닌 scout 배율(0.25×)로 진입. 단조 불변식(score↑→size↑) 유지.
- **side-neutral 셋업품질 게이트** — `_apply_setup_quality_gate`의 `cond_sat`(IMP-255 방향중립)을 진입 score 권위로, confluence 방향점수는 soft tilt(±)로 강등(방향 채점 매립=도리#1 위반 방지).
- **broker 발주 = dumb execution** — broker는 게이트 로직 0. mainnet 3중 게이트(allowlist `demo-fapi.binance.com` → settings.validate·broker init·client init 전부 raise).

## 4. 하위 모듈 (최종 형태)
- 후보 정규화 facade — execute/entry (candidate-normalizer, non-order-path)
- 진입 파이프라인·오케스트레이션 — entry_pipeline · executor(execute_signal·사이징 체인·게이트·ladder)
- EV·게이트 — gate_policy · blended_avg_rr_gate · seq_quality · alt_gate · fee_edge(→08_risk)
- 등급·사이징 — grade · threshold_resolver · grade_sizing(→08_risk 걸침)
- 진입품질 — entry_quality_score · setup_quality_gate · entry_distance_floor
- 발주·브로커 — base(OrderRequest 계약) · binance_virtual(testnet) · paper_broker(회계+resting sim) · risk_submit(chokepoint)

## 5. 현재 구현 파일 매핑 (중추, 실코드 read 근거)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/execute/execution/executor.py` (2045) | `execute_signal`·사이징 체인·진입 게이트·ladder. OrderRequest seam :933 | [걸침 08_risk·09_manage·04_strategy — seam :933] |
| `engine/execute/execution/entry_pipeline.py` | 진입 파이프라인 오케스트레이션 | |
| `engine/execute/execution/gate_policy.py` | fee_edge/seq/alt 게이트 정책(legacy 일부 DORMANT) | [gate_policy review_priority] |
| `engine/execute/execution/blended_avg_rr_gate.py` | 2-leg 블렌딩 평단 기대 RR 게이트(fill≈0 치료) | |
| `engine/risk/risk/seq_quality.py` | SEQ 4-mode 진입품질 SSOT(ENTER_NOW/LIMIT/QUEUE_PULLBACK/SKIP) | [latent_coupling 08_risk 폴더 거주 — §7] |
| `engine/decide/grade/grade.py` | `classify_grade(score)` → 등급(→분위수 개편) | [걸침 08_risk] |
| `engine/decide/grade/threshold_resolver.py` (20KB) | regime/tier/vol_state/funding 별 cutoff·ATR 해소 | [걸침 08_risk] |
| `engine/decide/signal/alt_gate.py` | 알트 진입 게이트 | |
| `engine/observe/analysis/entry_quality_score.py` | 진입품질 점수(EQS) | |
| `engine/execute/execution/base.py` (370) | OrderRequest/Position/protective_sl_exit 계약 | |
| `engine/execute/execution/binance_virtual.py` (2749) | testnet 실발주(allowlist 3중게이트·STOP·partial·precision) | ★★실거래누수 1순위 |
| `engine/execute/execution/paper_broker.py` (620) | 페이퍼 롱/숏 회계 + resting LIMIT 시뮬(섀도우) | [걸침 09_manage] |
| `engine/execute/execution/risk_submit.py` (67) | `submit_order_with_risk_gate` 단일 chokepoint | [걸침 08_risk] |
| `engine/execute/execution/grade_sizing.py` | 등급→사이즈 배율(3-tier→연속+scout 개편) | [걸침 08_risk 사이징] |

> facade(`engine/execute/entry/` 11파일)는 candidate-normalizer만(broker/risk/submit 미접촉). EntryEngine 게이트 DORMANT(`for_executor_handoff`)·facade entry_plan dead-data — 진짜 결정은 downstream. [shim] execute/execution의 11-LOC re-export ×18(→manage) = legacy, 재편 시 삭제 후보.

## 6. 개편 방향
- **RR 하드컷 폐지 → EV(승률×RR).** 현재 RR≥1.0 3중 강제(SEQ_LIVE_RR_MIN 1.3·RR_ABS_MIN 1.0·blended) → EV 판단으로 대체. -EV 하드플로어만 컷.
- **분위수 등급 + scout-tier**(§a) — binary cutoff 폐기, C≠0 scout 진입, 단조 유지(0-fill 즉효).
- **심볼당 방향 충돌 순노출 조정 신설** — duplicate_position_guard 이진 차단 → 순노출 조정.
- **반응형 데이터 경로 명시** — 06_reactive `tier1_dispatcher`→`execute_signal` 진입을 게이트/사이징 경로에 정식 배선(scenario 경로와 동일 게이트 통과).
- **coid 멱등**(구현완료·sign-off 대기) — deterministic coid(`scenario_fire._scenario_entry_coid`) + lost-response reconcile → 중복체결 차단. seam :933에서 `client_order_id` pass-through.
- **paper resting LIMIT 시뮬**(PAPER_RESTING_LIMIT_DESIGN) — testnet 없이 섀도우에서 ladder leg2·maker 진입 검증(binance_virtual 전환 아님).
- 걸침 실코드 분할(executor→risk/manage/strategy)은 개편 구현 슬라이스에서 결정(문서 재편 단계 아님).

## 7. 연결
- 상류: 05_scenario(계획형 fire) · 06_reactive(반응형 dispatcher) · 03_levels(SL/TP 좌표) · 04_strategy(gate_overrides·kelly override)
- 하류: 08_risk(evaluate_order·kill·kelly·leverage 게이트 — 발주 직전 경유) · 09_manage(체결 포지션 관리) · broker(발주)
- 되먹임: 10_learn(진입 성적표 — 등급 코호트·EV 정합·blended actual vs planned)
- **latent_coupling 주의(PRINCIPLES §3-J):** `seq_quality.py`는 물리적으로 `engine/risk/risk/`에 거주하나 본질은 **진입 품질**(SEQ 4-mode: 발화 후 시간·드리프트·RVOL·실시간 RR로 진입 모드 분기)이지 리스크 게이트가 아니다 → 소유(진입품질 = 07_entry)와 거주(risk 폴더)를 문서로 분리. 마찬가지로 grade/threshold_resolver/grade_sizing은 `decide/grade`·`execute/execution` 거주하나 08_risk 사이징과 걸침 — 계산·분류(등급)=07, 리스크 바운드(kelly cap·leverage cap)=08 경계.

## 8. 동시성 · 락 계층 (F8 재판정 SSOT, 2026-07-07)
> **코드 SSOT = `executor.py` `_ENTRY_LOCKS` 정의부 주석 블록**(본 절은 그 미러). 브로커 L2 정의부는 그 SSOT 로 크로스레퍼런스.

| 락 | 정의 위치 | 보호 대상 |
|---|---|---|
| **L1** | `executor.py` `_ENTRY_LOCKS`(`_entry_lock_for`) | 심볼당 진입 직렬화(동일 심볼 중복 발주 차단) |
| **L2** | `paper_broker`/`binance_virtual` `_position_guard` | `_positions` dict 구조 + Position 필드 RMW write-write |
| **L3** | 브로커 `_save_lock` | 디스크 snapshot+tmp.replace 직렬화(stale save 방지) |
| **L4** | `base.py` Position `_sl_lock` | per-position SL mutation 직렬화 |
| **L5** | `maker_order_registry` `_lock` | maker working-order registry RMW |

- **순서 불변식(중첩 acquire):** L1 → L2 → L4 → L5, 그리고 L3 → L2.
- **monitor 는 L1 을 절대 잡지 않는다** — SL/TP 집행이 진입 락에 블로킹되면 안 됨(SL 무차단 설계, IMP-353/367). monitor 는 L2/L4 만.
- **F8 재판정 요지(락 통합 기각):** L1·L2 **통합 금지**. 통합 시 monitor 의 SL 집행이 진입 직렬화(L1)에 묶여 집행 지연 S1 재도입. 두 락은 목적·보유자·보유시간이 달라 분리 유지가 정답. F8 은 락 통합 대신 **(b) 문서화 + (c) leg2-orphan 방어 원자 단일화**로 집행.
- **leg2-orphan 방어 체인(6개소, SSOT = `base.py snapshot_parent_position`):** ①executor `_submit_ladder_leg2` parent 스냅샷 ②loops `_blended_liq_reject` re-arm 재조회 ③loops `_flat_after_check` eager cancel ④loops `simulate_resting_fills` 순서(same-tick SL 우선) ⑤loops cancel→finalize 순서 ⑥`pending_maker_lifecycle` exactly-once 종결. 그중 'L2 락 하 parent 원자 재조회' 원자만 helper 로 단일화(①②), 나머지는 태그 주석으로 체인 추적.
