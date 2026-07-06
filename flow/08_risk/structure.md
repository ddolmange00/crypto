---
type: design
status: active
updated: 2026-07-04
component: risk
tags: [crypto, risk, gate, sizing, kelly, kill_switch, revalidation, restructure]
---

# 08_risk — 구조도

> 모든 자동 진입·사이즈증가의 **단일 chokepoint 안전 게이트 + 재검증 루프**(불가침 안전층). 10-컴포넌트 재편(마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`)의 08번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거). 상세 감사·SOTA = plan.md·research.md 로 distill.

## 1. 역할 (답하는 유일 질문)
"이 진입/사이즈증가 요청은 통과해도 안전한가, 얼마나 크게 실을 수 있는가?" — **차단(gate) + 사이징(sizing)만.** 방향 판단은 하지 않는다(도리#1 — 방향=setup 주도, 게이트는 품질·안전·집중도만 enforce). `Observe→Scenario→Thesis→[RiskGate]→Execution→Manage` 단일경로에서 주문 발주 *직전* 마지막 관문이자, **관리 루프의 사이즈증가(승격·불타기)가 다시 통과해야 하는 재검증 루프.** 안전은 목표가 아니라 제약(코드가드)이다.

## 2. 입출력 계약
- 입력: `OrderRequest`(entry / reduce_only) + `RiskContext`(equity·open_positions·mark_prices·daily_pnl·consec_losses). 상류 = 07_entry(초기 진입) · 09_manage(관리 루프 사이즈증가/축소).
- 출력: `RiskDecision(allowed, reasons[])` + 동적 `risk_budget`/`qty`(사이징 사슬 결과의 재검증).
- 생산자→소비자:
  - `risk_engine.RiskEngine.evaluate_order()` (engine/risk/risk/risk_engine.py:211-451) = 전 진입의 단일 chokepoint. 호출부 = `executor.py:982` + 관리 루프 `submit_order_with_risk_gate`(engine/execute/execution/risk_submit.py → position_monitor.py:1420/1715/1838).
  - 사이징 사슬: `executor._compute_combined_mult()`(executor.py:821)이 8-factor 곱 → `_position_size()`(executor.py:826) → RiskEngine 이 *재검증*(per-trade 1.5% cap 이 실효 천장).

## 3. 결정 기준
- **차단(evaluate_order 시퀀스)**: kill-switch(carve-out=보호SL만 통과) → 심볼 universe(reduce_only 면제) → leverage cap → equity>0 → 일손실/연속손실(worst-case 병합) → same-direction count → concurrent cap + D8 tighten → tier cap → correlation guard → portfolio heat(default OFF) → one-way mode → per-order/abs notional cap · SL 정합성 · per-trade risk cap(equity×0.015×sym_mult) · liquidation buffer(1/lev≥0.05).
- **사이징(combined_mult 8-factor)**: `ev · seq · kelly · damper · grade · lev · confluence · vol_target`. Kelly=Half(×0.5)+5% cap 의 *ceiling*(target 아님), scout 바닥 eighth-Kelly(0.125). per-trade 1.5% 하드천장이 binding.
- **kill-switch**: ENTRY_ONLY / ALL_BLOCK 2모드 + freq-kill(N회/M분) + disk 영속. 손상→진입 fail-CLOSED·청산 fail-OPEN 비대칭.

## 4. 하위 모듈 (최종 형태 — 5 그룹)
- 게이트 오케스트레이터 — risk_engine · kill_switch
- 사이징 — kelly_sizing · vol_target_sizing · drawdown_damper · leverage_policy · adaptive_grade[dormant] · grade_sizing[걸침 execute 거주]
- 포트폴리오 가드 — correlation_guard · rolling_correlation · duplicate_position_guard · live_drawdown_monitor[default OFF] · regime_limits[D8 tighten-only]
- 진입게이트 — fee_edge_gate · stop_floor · seq_quality · entry_danger_guard · direction_block[safety-only] · tp_policy[dormant]
- 이벤트·뉴스·레짐 게이트 — event_position_reducer · news_sentiment_gate[disaster-only] · regime_engine_gate[observe]

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 25 귀속)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/risk/risk/risk_engine.py` | evaluate_order = 단일 chokepoint | ★ |
| `engine/risk/risk/kill_switch.py` | Policy 3 — disk 영속 kill + freq-kill | ★ |
| `engine/risk/risk/kelly_sizing.py` | Half-Kelly ceiling + 5% cap + scout 바닥 | |
| `engine/risk/risk/vol_target_sizing.py` | target/realized vol 이산버킷 | default observe |
| `engine/risk/risk/drawdown_damper.py` | 연속손실 단계축소 | default ON |
| `engine/risk/risk/leverage_policy.py` | 등급×스타일×심볼 차등 레버리지(단조) | |
| `engine/risk/risk/adaptive_grade.py` | 등급 cutoff | [dormant] |
| `engine/risk/risk/correlation_guard.py` | side-aware ρ≥thr 동방향 차단 | |
| `engine/risk/risk/rolling_correlation.py` | Pearson 상관 추정(window 30) | |
| `engine/risk/risk/duplicate_position_guard.py` | per-symbol any-dir 중복차단 | [carve-out 대상 09_manage] |
| `engine/risk/risk/live_drawdown_monitor.py` | peak-기준 DD kill | [default OFF] |
| `engine/risk/risk/regime_limits.py` | D8 regime cap tighten-only | |
| `engine/risk/risk/fee_edge_gate.py` | breakeven WR p* | LIVE |
| `engine/risk/risk/stop_floor.py` | 최소 SL 거리 floor(widen-only-correct-side) | [걸침 03_levels 계산이나 risk 거주] |
| `engine/risk/risk/seq_quality.py` | SEQ 4-mode 진입품질 | LIVE; 걸침 07_entry SEQ SSOT |
| `engine/risk/risk/entry_danger_guard.py` | 세션 위험 차단 | LIVE(WS-scalp) |
| `engine/risk/risk/direction_block.py` | safety-only 차단(방향 veto 아님) | |
| `engine/risk/risk/tp_policy.py` | TP 정책 | [dormant · 걸침 03_levels] |
| `engine/risk/risk/event_position_reducer.py` | 예정이벤트 前 reduce_only 축소 | LIVE |
| `engine/risk/risk/news_sentiment_gate.py` | disaster-only 안전차단 | LIVE(direction-agnostic) |
| `engine/risk/risk/regime_engine_gate.py` | engine-class 적합성 | OBSERVE default |
| `engine/execute/execution/grade_sizing.py` | 등급→size_mult(A+1.2/A1.0/B0.75/C scout 0.25) | [걸침 08_risk 소속, execute 거주] |

## 6. 개편 방향
- **리스크 재검증 루프 신설(피드백1 = F9, P3-3).** 현재 관리 루프의 불타기(pyramiding evaluate_addon)·승격(promote_to_swing) 사이즈증가는 `submit_order_with_risk_gate`(add-on leg) 를 경유하나, **evaluate_order 가 add 완료 후 청산가 이동(레버리지 basis)을 재검증하지 않는다**(§7 latent). ⚠️**사실 교정(SYSTEM_FLOW_MAP B-5·실코드 `risk_engine.py:399` 실확인)**: heat 는 이미 **projected-total**(`for _sym,_pos in context.open_positions.items()` Σ 전 open position + 신규 합산) — 구 "현 heat=current+new order 만" 서술은 **stale**. 따라서 개편 = ①add-on leg 이 evaluate_order 재통과(현행) 위에 ②**add 완료 후 청산가 이동 재검증**(F9 — projected-total heat 배선은 이미 됨) + "총위험 ≤ 초기 테제 예산" 불변식(leg_risk_budget Σ고정 일반화). **축소(reduce_only)는 게이트 없이 즉시**(동적 축소 포지션 갇힘 방지, universe 면제 패턴).
- **§a Kelly 정밀화(GRADED §a)** — kelly_sizing 에 confidence_frac(유효표본<~300=eighth, <20=fixed scout) + James-Stein shrinkage(등급 edge→글로벌 prior). 현 hard min_sample cutoff → 부드러운 shrinkage(over-Kelly 차단). backlog "Kelly haircut" 구체화. 수치=문헌 prior(0-A), 실데이터 정합=Stage-2.
- **안전강화 backlog(order-path 무관, 우선)**: weekly/max-DD breaker(KlawTrade 7-trigger) · kill cooldown_until.
- **order-path(대표님+독립검수 게이트)**: correlated Kelly haircut 1/√N_eff(BTC+ETH 독립성 위반) · Kelly cap 정렬 · maker fee_edge.
- **통폐합/삭제 없음** — 안전코어는 dormant 도 정당 opt-in(default ON 안전가드). adaptive_grade·tp_policy dormant 는 [dormant] 태그 유지(삭제 아님).

## 7. 연결
- 상류: 07_entry(초기 진입 OrderRequest) · 09_manage(관리 루프 사이즈증가/축소) · 03_levels(stop_floor·tp_policy 계산 좌표는 여기 거주하나 계산 소유는 levels).
- 하류: 07_entry executor(사이징 사슬 결과 + evaluate_order 판정) · Execution 발주.
- 되먹임: 10_learn(kelly history=종료 net-R, damper=실현 연속손실 — lookahead 0).
- **latent_coupling 주의(PRINCIPLES §3-J)**: **불타기/승격이 risk 재통과 안 하는 현 배선 = latent — 레버리지 청산가 이동 미검증(F9).** add-on leg 은 evaluate_order 를 통과하나(개별 order 기준 per-trade 1.5% cap 재검), heat 은 **projected-total(Σ 전 open_positions+신규, `risk_engine.py:399` 실확인)** 이나 add-on leg 이 **개별 order 기준으로만 재통과**할 뿐 여러 add 누적 후 **청산가 이동(레버리지 basis 변경)은 재검증 안 함**(숨은 레버리지). 승격 시 레버리지 basis 변경(promote_risk_basis)도 evaluate_order 재검 없이 관리 루프 내부에서 처리 → 청산가 거리 재검증 공백. 개편 6번(**add 후 청산가 이동 재검증** + Σ위험 불변식)이 이 latent 봉합점(F9, P3-3).
