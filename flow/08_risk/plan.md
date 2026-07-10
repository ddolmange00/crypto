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
- 전면 교체(quant — 교체 전 오프라인 검증): corr-adjusted heat · SEQ momentum/drift 축 배선 · funding de-risk · regime size-taper.
- 타 컴포넌트: atomic_io pid-tmp(infra) · live_dd peak 영속(enable 시).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `flow/risk/risk/plan.md`·`research.md` — 미러 스윕 #9 완료보고서 + SOTA 자료조사(Kelly·vol-target·kill-switch·correlation·liquidation) + 5렌즈 감사 findings.
- `flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md` §a(confidence_frac/shrinkage)·§b(projected-heat 파산방지 바운드) — kelly_sizing/risk_engine 업그레이드 부분(아카이브 git `e67614a^:flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md`).
- `flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md` §5 파산방지 불변식(총위험≤초기예산·projected-total heat·add 캡·상관/dup/청산버퍼) — 아카이브 git `e67614a^:flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md`.

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **⭐ P1 최우선 (이번 감사 유일 S1 = F1)**: 청산버퍼가 `1/leverage` 뿐 — **SL 위치·MMR 무참조**(`risk_engine.py:577,643` 실확인). 고레버리지+wide-SL 조합이면 SL 발화 전에 청산 → 계획 손실(per-trade cap) 초과. **"SL 이 청산가+MMR 안쪽" 하드 게이트 신설 = 등급차등 레버리지(레버리지 상향) 착수 전 선결.** 설계 = Fable, 구현 = Opus+2-lens. (관련: `liquidation_map.py` observe-only 미배선 — 재사용 후보.)
  - **✅ 구현 완료 (2026-07-05, Opus)**: `engine/risk/risk/liquidation_gate.py` 신설(순수함수·math만) + `risk_engine.py` `_evaluate_entry`/`_evaluate_short_entry` 2지점 배선(기존 `1/leverage` 검사 병존 — 레버리지 상한 불변식 유지). 공식 = Binance USDT-M 격리 one-way 닫힌형(1차출처 재현 검증): `long liq = entry×(1−1/lev)/(1−mmr)` · `short liq = entry×(1+1/lev)/(1+mmr)`. 차단 조건 = `liq_dist < buffer_mult × sl_dist`.
    - **env 2키**: `CRYPTO_LIQ_GATE_MMR=0.0065`(tier-1 MMR 상충 0.004↔0.0065 중 보수값 — SIGNED leverageBracket 실측 확정 전 이론 prior) · `CRYPTO_LIQ_GATE_BUFFER_MULT=1.5`(margin-of-safety: funding drift·mark-last 스프레드·청산 슬리피지). validate: `0≤mmr<0.5` · `buffer_mult` finite & `≥1.0`.
    - **과차단 0 검증**: 무발동은 **신규진입 실측**(실거래 776건 스캔 최악 ratio 0.232, 레버리지 전셀 문턱 재계산) — add-on 경로(LLM ADD_PARTIAL·pyramid)도 게이트 적용되며 **단독-at-mark 보수 근사**(차단 방향, blended 평단 재추정은 P3-3 재검증 루프에서). 통합테스트로 C행 대표값(scalp 10x SL 1%·swing 2x SL 3%, BTC mark 65000) 무발동 재확인(문턱 sl_dist 6.27%). 차단은 lev=10 + SL 8%에서 발동(long/short 대칭), 기존 사유와 공존(early-return 아님).
    - **2-lens REFUTE(Fable) 보완 4건 (2026-07-05)**: ①[S2 근본치] NaN SL 관통 차단 — NaN 이 상류 부호검증·risk cap 비교를 전부 False 로 관통(probe 실증 allowed=True)→ `risk_engine.py` 양쪽 진입에 `math.isfinite` 분기 신설("Stop loss must be a finite number") ②[S2 방어겹] 게이트 fail-closed — 비유한 SL 은 skip 아닌 `non_finite_stop_loss` 사유 반환(상류와 이중) ③[S3] validate `buffer_mult` finite 명시(inf≥1.0 True 구멍) ④테스트 5종 추가. probe 재실행 = 양방향 allowed=False 확인.
    - **deep-review 2차 (2026-07-05, 36 에이전트)**: S0=0, **NaN class 봉합** — ①mark(캡·부호검증·게이트 비교 전관통, probe 실증 allowed=True→차단) ②equity·quantity(캡 전관통→차단) finite 명시 — **3차 교정: equity finite 는 진입 한정(IMP-362 equity≤0 면제와 동일 `_equity_exit_exempt` 패턴 — 보호 SL 청산 차단 방지), quantity finite 는 무조건**(주문 자체 무결성) ③`record_trade_result` 비유한 pnl 무시+경고(daily_pnl 영구 NaN 화 = 일손실·연속손실 브레이크 침묵 무력화 차단) ④게이트 mmr/buffer_mult 비유한 fail-closed(`non_finite_params`, validate 비경유 주입 방어겹) ⑤lev=1 short 수학 교정(1x short liq = entry×2/(1+mmr) ≈ +98.7% 실존 → lev≥1 평가, long 1x 만 미적용) — 전부 fail-closed 방향, 완화 경로 신설 0.
    - **`/indie-review` (2026-07-05, deepseek-r1:7b 모델-독립)**: 핵심 로직 전 항목 무결 판정(공식·거리계산·buffer 조건·finite 검증·lev 처리). 지적 2건 실코드 대조 **rejected**: "작은 mark % 왜곡"(%는 reason 표시용, 판정=절대거리 비율 스케일 불변) · "예외 raise 전환"(reasons 누적 계약에 의도된 설계). ⚠️ 운영 교훈: --diff 전체는 ollama 4,096 ctx 초과 — 대형 diff 는 핵심 모듈 단위 분할 호출.
    - **최종 검증(lead 직접 재실행)**: 전건 pytest **5,961 PASS**(exit=0·failed 0). 신규 테스트 = 게이트 단위 22 + risk_engine 통합 11 + settings 3 (초기분 21 + REFUTE 1차 5 + deep-review 2차 11 + 3차 교정 1). NaN mark/equity/quantity probe 3종 before(allowed=True 관통)/after(전부 차단) 실측 인용.
    - **✅ P2 probe 완료 (2026-07-05)**: SIGNED leverageBracket 실측@demo-fapi → `liq_gate_mmr_by_symbol` 신설(env `CRYPTO_LIQ_GATE_MMR_BY_SYMBOL` JSON — 기존 dict-env 파서 재사용) + `liq_gate_mmr` 은 미지 심볼 보수 폴백으로 강등·**0.0065→0.01 상향**(SOL 실측 0.010 이 구 prior 초과 실증). **실측표(tier-1)**: BTCUSDT 0.004(0~50k) · ETHUSDT 0.005(0~100k) · SOLUSDT 0.010(0~50k) · XRPUSDT 0.006(tier-2 값 — abs cap 5k 가 tier-1 상한 경계라 보수). ⚠️ **testnet 한계**: demo-fapi 값이며 mainnet 동일성 미확인 — 분기별 재실측 권장. 10x 문턱 0.004→6.43%/0.01→6.06%, 실 SL 1~3% 라 무발동 불변(통합테스트 재확인).
    - **backlog — deep-review 2차 pre-existing 4건 이관(이번 diff 아님)**: ①risk_state 다중프로세스 lost-update ②venue 공유파일 clobber(write 측 venue 미검사) ③in-memory kill tripped 의 reduce_only/protective-SL 차단 잠재결합(carve-out 모순, dormant) ④record→save crash 창.
- **슬라이스 1(재검증 루프) = F9 재확인, 우선순위 P3-3.** 단 **사실 교정**: heat 는 이미 projected-total(`risk_engine.py:405-421` — 기존 포지션 Σ(mark−SL)×qty + 신규 합산 게이트, 실확인). 본 plan §⭐ 의 "현 current+new order 만" 서술과 structure.md 동일 취지 서술은 재검증 대상 — 잔여 진짜 갭 = ①사이즈증가 시 **청산가 이동 검증** ②SL=None 포지션 heat 기여 0(:402-404) 정직화 ③fail-closed OFF 시 타 심볼 mark 누락 언더카운트(`risk_submit.py:25` 단일심볼 mark) ④**blended 버퍼 1.204x 주장(deep-review 미검증 인용) 실측 재확인**. ✅ **structure.md heat stale 서술(§6·§7)은 정정 완료(2026-07-06 — 실코드 `risk_engine.py:399` 재확인, projected-total 명시·F9 청산가 재검증 latent 보존)**. P3-3 잔여 = 실배선(add 후 청산가 이동 재검증 + Σ위험 불변식, 승인 게이트).
- **F4 (P3-4 인접)**: 상관조정 heat — correlation_guard binary BLOCK 유지 위에 **연속 risk-contribution 감쇠 가산**(외부 합의: binary veto 보다 연속 감쇠, research.md). 다심볼 확장 전. + 전략-레벨 risk budget 층(04 공동).
- **모델 티어**: F1 게이트·risk budget 설계 = Fable · 구현 = Opus · REFUTE = Opus 하한 + **Fable 상향**(리스크 게이트 = §7-0 고위험 적대검수) · 백로그 정리 = Sonnet.
