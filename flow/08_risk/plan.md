---
type: design
status: active
updated: 2026-07-05
component: risk
tags: [crypto, risk, plan]
---

# 08_risk — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적). 구 flow/risk/risk/plan.md(미러 스윕 #9 완료보고서) distill.

## 개편 슬라이스
1. **리스크 재검증 루프 신설(최시급, 피드백1).** 관리 루프 불타기·승격 사이즈증가가 게이트 재통과 — 현 add-on leg evaluate_order 재통과 위에 projected-total heat(add 완료 기준) + "총위험 ≤ 초기 테제 예산" 불변식(leg_risk_budget Σ고정 일반화)을 risk_engine.py:365-421 에 배선. 축소(reduce_only)는 게이트 없이 즉시.
2. **§a Kelly 정밀화** — kelly_sizing 에 confidence_frac(유효표본<~300=eighth, <20=fixed scout) + James-Stein shrinkage(등급 edge→글로벌 prior). 현 hard min_sample cutoff 대체. = backlog "Kelly haircut" 구체화.
3. **안전강화(order-path 무관, 우선)** — weekly/max-DD(peak) breaker + kill cooldown_until.

## ⭐ 리스크 재검증 루프 상세 (GRADED §b projected-heat + §5 파산방지 불변식 distill)
- **불변식(마틴게일/숨은레버리지 차단)**: ①추가 후 총위험 ≤ 초기 테제 리스크 예산(leg_risk_budget Σ고정 일반화) ②heat/RoR = **projected-total**(전 add 완료 기준 — 현 current+new order 만 → 숨은 레버리지 차단) ③테제 무효화 → 추가 영구중단 + 컷(09_manage S4) ④add 캡·총qty≤2×.
- **실코드 매핑**: `risk_engine.py:366 portfolio_heat` — projected-total heat(add 완료 기준 산정). 승격·불타기 사이즈증가는 `submit_order_with_risk_gate`(risk_submit.py) 경유 유지 + heat 산정을 add-완료 기준으로.
- **축소 즉시**: reduce_only 청산은 심볼 universe 면제(risk_engine.py:230-238) 패턴대로 게이트 없이 즉시(동적 축소 포지션 갇힘 방지).
- **안전등급**: ★최고 안전영역 → order-path/risk/사이징 = 슬라이스마다 `safety-reviewer`+`quant-reviewer`(REFUTE) + `/deep-review`+`/indie-review`. lookahead(Kelly history 미래누설) 주의. S0(실거래/kill/lookahead) 즉시차단, 마틴게일-안전캡 누락=S1 즉시보완.

## ✅ 완료 이력 (구 flow 미러 스윕 #9 distill — 2026-06-22)
- **감사완료 S0/S1=0**(코드변경 0, audit-only). 5렌즈 자급 적대 하니스(2 safety-reviewer + 2 researcher + 1 completeness-critic) 전 23파일 + 리드 직접 read + Codex MCP 독립 2차모델 confirmatory. pytest 480 PASS(risk suite).
- 코드증명된 안전 invariant: kill-switch 우위(Policy 3, carve-out triple-gate) · carve-out SL-배타성(protective_sl_exit 유일 생산지 position_monitor:1345) · D8 tighten-only(min(static,tighter), allow_loosen default False) · 방향 hard-veto ZERO(direction/news/regime 전부 safety-only/disaster-only/observe) · lookahead 없음 · 사이징 부호/div0.
- Codex 독립검수 1건 보완: **event_reduce None-branch 게이트우회(S2, event_reduce_executor.py:62-68 risk_engine=None→broker 직접 = ALL_BLOCK 우회)** — reduce_only·production 주입·testnet 이라 S0 아님. 백로그(should_block_exit 일관화 / risk_engine 필수화, order-path).

## ✅ P1 §a 완료 — Kelly scout 바닥 (2026-06-29, 死의 나선 차단)
- 진단(0-A 라이브): 시스템 음수 history(−18.5R) → `compute_kelly_size` risk_pct=0(no-entry) → kelly_factor=0 → combined_mult=0 → qty=0 → 0-fill 死의 나선.
- 구현(대표님 "항상 scout 바닥"): edge-사유 risk_pct=0 3자리 → eighth-Kelly scout 바닥(`scout = min(fb × CRYPTO_KELLY_SCOUT_FRACTION[0.125], cap)`). Kelly ≠ -EV 하드플로어 → 진입 차단은 RR<1(thesis D2)·coord·min_sl·risk_engine·kill_switch 에만 위임.
- 검증: pytest 5695+신규3 PASS. 2-lens 적대검수(safety+quant/learning REFUTE) S0=0(불변[0,cap] 보존·lookahead 0·death-spiral 해소).
- 잔여(§a 후속·개편 슬라이스 2로 이어짐): confidence_frac(n→eighth/quarter)·James-Stein shrinkage 는 magnitude 정밀화(이번=flat floor). Stage-2 모니터: scout 포지션 net bleed 누적 감시.

## 백로그 (전 컴포넌트 완성+봇ON 후 데이터검증 — design-first-data-last)
- 안전강화(order-path 무관, 우선): weekly/max-DD breaker · kill cooldown_until.
- order-path(대표님+독립검수): Kelly haircut(√N_eff) · Kelly cap 정렬 · maker fee_edge.
- observe→enforce(quant): corr-adjusted heat · SEQ momentum/drift 축 배선 · funding de-risk · regime size-taper.
- 타 컴포넌트: atomic_io pid-tmp(infra) · live_dd peak 영속(enable 시).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `flow/risk/risk/plan.md`·`research.md` — 미러 스윕 #9 완료보고서 + SOTA 자료조사(Kelly·vol-target·kill-switch·correlation·liquidation) + 5렌즈 감사 findings.
- `flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md` §a(confidence_frac/shrinkage)·§b(projected-heat 파산방지 바운드) — kelly_sizing/risk_engine 업그레이드 부분(아카이브 git `e67614a^:flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md`).
- `flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md` §5 파산방지 불변식(총위험≤초기예산·projected-total heat·add 캡·상관/dup/청산버퍼) — 아카이브 git `e67614a^:flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md`.

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **⭐ P1 최우선 (이번 감사 유일 S1 = F1)**: 청산버퍼가 `1/leverage` 뿐 — **SL 위치·MMR 무참조**(`risk_engine.py:577,643` 실확인). 고레버리지+wide-SL 조합이면 SL 발화 전에 청산 → 계획 손실(per-trade cap) 초과. **"SL 이 청산가+MMR 안쪽" 하드 게이트 신설 = 등급차등 레버리지(레버리지 상향) 착수 전 선결.** 설계 = Fable, 구현 = Opus+2-lens. (관련: `liquidation_map.py` observe-only 미배선 — 재사용 후보.)
- **슬라이스 1(재검증 루프) = F9 재확인, 우선순위 P3-3.** 단 **사실 교정**: heat 는 이미 projected-total(`risk_engine.py:405-421` — 기존 포지션 Σ(mark−SL)×qty + 신규 합산 게이트, 실확인). 본 plan §⭐ 의 "현 current+new order 만" 서술과 structure.md 동일 취지 서술은 재검증 대상 — 잔여 진짜 갭 = ①사이즈증가 시 **청산가 이동 검증** ②SL=None 포지션 heat 기여 0(:402-404) 정직화 ③fail-closed OFF 시 타 심볼 mark 누락 언더카운트(`risk_submit.py:25` 단일심볼 mark). **structure.md heat 서술 재검증·정정 = P3-3(재검증 루프) 슬라이스에 포함해 해소**(위험요소 귀속 — 착수 시 실코드 재대조 후 정정, 승인 게이트 유지).
- **F4 (P3-4 인접)**: 상관조정 heat — correlation_guard binary BLOCK 유지 위에 **연속 risk-contribution 감쇠 가산**(외부 합의: binary veto 보다 연속 감쇠, research.md). 다심볼 확장 전. + 전략-레벨 risk budget 층(04 공동).
- **모델 티어**: F1 게이트·risk budget 설계 = Fable · 구현 = Opus · REFUTE = Opus 하한 + **Fable 상향**(리스크 게이트 = §7-0 고위험 적대검수) · 백로그 정리 = Sonnet.
