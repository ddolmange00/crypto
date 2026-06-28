# risk/risk — 리스크 게이트 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #9 leaf 완료(2026-06-22). engine 미러 = `engine/risk/risk/` (23 파일, 4,716 LOC).
> 자료조사·아이디어·감사 findings 누적 = [research.md](research.md). 진행/규칙 = [../../MIRROR_SWEEP.md](../../MIRROR_SWEEP.md).
> **상태: ✅ 감사완료 — S0/S1 = 0, 코드변경 0(audit-only). 안전코어 invariant 코드증명.**

---

## 1. 목적

**모든 자동 진입의 단일 chokepoint 안전 게이트.** `Observe→Scenario→Thesis→[RiskGate]→Execution→Manage` 단일경로에서, 시나리오/논거가 생산한 주문이 *실제 발주되기 전* 마지막 안전·사이징 관문. 두 책임:

1. **차단(gate)** — 위반 주문을 거부(`RiskDecision.allowed=False`): kill-switch·심볼제한·레버리지·일손실/연속손실·동시포지션·상관·집중도·heat·SL 정합성·청산버퍼.
2. **사이징(sizing)** — 진입 risk_budget을 동적 결정: Half-Kelly·vol-target·drawdown-damper·등급·심볼 multiplier(executor 사슬, RiskEngine은 그 결과를 *재검증*).

**철학**: 안전은 *제약(코드가드)*이지 목표 아님. 방향은 절대 막지 않는다(도리#1 — 방향=setup 주도). 게이트는 *품질·안전·집중도*만 enforce하고, *방향성*은 enforce하지 않는다(regime/news/direction = observe 또는 tighten-only 또는 safety-only).

---

## 2. 구조도 (23 파일, 5 그룹)

```
engine/risk/risk/
├── [게이트 오케스트레이터]
│   ├── risk_engine.py (659)      ★ evaluate_order = 전 진입의 단일 chokepoint
│   └── kill_switch.py (434)      ★ Policy 3 — disk 영속 kill(entry_only/all_block)+freq-kill
├── [사이징 — executor _compute_combined_mult 사슬에 곱]
│   ├── kelly_sizing.py (301)     Half-Kelly(×0.5)+5% cap, 종료포지션 net-R
│   ├── vol_target_sizing.py (116) target_vol/realized_vol 이산버킷(default observe)
│   ├── drawdown_damper.py (86)   연속손실 단계축소[1,1,.75,.5,.25](default ON)
│   ├── leverage_policy.py (98)   등급×스타일×심볼 차등 레버리지(단조)
│   ├── adaptive_grade.py (71)    등급 cutoff(dormant — live 미배선)
│   └── bayesian_threshold.py (292) Beta posterior 임계(dormant — default OFF)
├── [포트폴리오 가드 — risk_engine이 호출]
│   ├── correlation_guard.py (213)   side-aware ρ≥thr 동방향 차단
│   ├── rolling_correlation.py (182) Pearson 상관 추정(window 30)
│   ├── duplicate_position_guard.py (109) per-symbol any-dir 중복차단
│   ├── live_drawdown_monitor.py (210)   peak-기준 DD kill(default OFF)
│   └── regime_limits.py (143)    D8 regime risk-OFF cap 타이트닝(tighten-only)
├── [진입게이트 — executor가 호출]
│   ├── fee_edge_gate.py (152)    breakeven WR p*=(risk+cost)/(reward+risk) (LIVE)
│   ├── stop_floor.py (159)       최소 SL 거리 floor widen-only-correct-side (LIVE)
│   ├── seq_quality.py (478)      SEQ 4-mode 진입품질(LIVE; momentum/drift 축 dormant)
│   ├── entry_danger_guard.py (63) 세션 위험 차단(LIVE, WS-scalp)
│   ├── direction_block.py (53)   safety-only 차단(방향 veto 아님)
│   └── tp_policy.py (161)        TP 정책(dormant — backtest simulator만)
└── [이벤트·뉴스·레짐 게이트]
    ├── event_position_reducer.py (258) 예정이벤트 前 reduce_only 축소(LIVE)
    ├── news_sentiment_gate.py (339)    disaster-only 안전차단(LIVE, direction-agnostic)
    └── regime_engine_gate.py (138)     engine-class 적합성(OBSERVE default)
```

---

## 3. 핵심 알고리즘 상세

### 3.1 `RiskEngine.evaluate_order` — 게이트 시퀀스 (risk_engine.py:211-451)
순서대로 `reasons[]`에 위반 누적, 최종 `allowed = not reasons`:
1. **kill-switch**(`:214-229`): 메모리 `tripped` + disk `should_block_entry()`(진입)·`should_block_exit()`(ALL_BLOCK 청산). **carve-out**(`:223-228`): ALL_BLOCK이어도 *보호 SL*(reduce_only ∧ protective_sl_exit ∧ carveout_enabled)만 통과 = 파산선 사수.
2. **심볼 universe**(`:230-238`): reduce_only 청산은 면제(동적 축소 포지션 갇힘 방지).
3. **leverage cap**(`:242-243`): 진입만(청산은 기존 레버리지 유지).
4. **equity>0**(`:244-251`): 진입만(전액소진 시 청산 면제).
5. **일손실/연속손실**(`:254-274`): ⭐**worst-case 병합** — `min(context.daily_pnl, internal)`·`max(context.consec, internal)`을 `_state_lock` 원자 snapshot으로 → caller가 stale/누락해도 우회 불가. + 손상영속 fail-CLOSED(`:257`).
6. **same-direction count**(`:276-290`): 동방향 동시포지션 ≥ max_same_direction.
7. **concurrent cap + D8**(`:292-306`): max_concurrent_positions, D8 regime tighten.
8. **tier cap**(`:308-333`): tier별 동시보유(BTC 2 / small_alt 1).
9. **correlation guard**(`:335-363`): tier-aware ρ 임계로 고상관 동방향 차단.
10. **portfolio heat**(`:365-421`): Σ(mark−SL)·qty/equity ≤ max_heat. ⭐fail-closed 가격(long=max(mark,recent_high)·short=min(mark,recent_low), 둘 다 없으면 진입차단). default OFF.
11. **one-way mode**(`:423-449`): 반대방향 포지션 보유 시 진입차단.
12. **_evaluate_entry/short_entry**(`:496-627`): per-order notional cap(0.25×lev)·abs notional cap·single-symbol margin cap·**SL 정합성**(long SL<mark, short SL>mark, 부호검증)·per-trade risk cap(equity×0.015×sym_mult)·liquidation buffer(1/lev≥0.05).
13. **_evaluate_exit**(`:629-659`): 청산은 포지션 존재·방향·수량(≤position) 검증.

### 3.2 `kill_switch` — 상태기계 (kill_switch.py)
- **2모드**: `ENTRY_ONLY`(신규차단·청산허용) / `ALL_BLOCK`(긴급정지). disk 영속(`data/kill_switch.json`) → 재시작 생존.
- **fail-direction 비대칭**(`:185-244`): 파일손상 → `should_block_entry` fail-CLOSED(진입 보수차단, default ON) / `should_block_exit`·`is_kill_active` fail-OPEN(청산 계속 = 포지션 갇힘 방지).
- **freq-kill**(`:355-408`): 같은 심볼 N회(5)/M분(10) → entry_only 자동발동. deque disk 영속(`:86-133`), KEEP 30분(트리거 10분보다 긴 보수 쿨다운), `prune_freq_kill` 스케줄러가 빈 deque 시 auto-disarm.
- **TOCTOU 안전**(`:303-318`): `reset_kill_if_reason` — reason 일치 시에만 락 안에서 원자해제(fresh kill 보호). atomic_write_json(os.replace).
- **auto-recover 범위**: health monitor는 `binance_outage/unstable/latency` prefix만 자동해제. freq/live_dd/daily-loss/manual kill은 **수동 해제만**(no auto-resume).

### 3.3 사이징 사슬 (executor.py:1858-1968 → _position_size:1985-2046)
`combined_mult = ev · seq · kelly · damper · grade · lves · confluence · vol_target`(8 factor) → IMP-378 clamp(default OFF). `risk_budget = equity × max_risk_per_trade_pct(0.015) × combined_mult × sym_mult`. `qty = min(risk예산/risk_per_unit, notional cap, abs notional cap)` → floor 1e-8.
- **Kelly**(`kelly_sizing.py`): n≥20 종료포지션 net-R → `f=(bp−q)/b` → Half(×0.5) → `min(scaled, 0.05)` → 음수edge/무표본 → fallback 또는 0(no-entry). ⭐**ceiling 패턴**(target 아님).
- **sm≤0 = 의도된 no-size**(executor:2022): kelly no-entry(risk_pct=0)→factor 0→combined 0→qty 0 skip(edge 없는 신호 full-size 진입 버그 봉합).
- **RiskEngine 재검증**: 사이징 결과가 per-trade 1.5% cap 초과면 RiskEngine이 거부 → **1.5%가 실효 하드천장**(Kelly 5% cap은 내부상한, 1.5% 미만에서만 작동 = de-risk 전용).

### 3.4 도리 준수 — 방향 비차단
- **direction_block.py**: `block_long=block_short=hard_block`(safety-only) — 방향대칭. 방향성 veto 아님(reversal 엔진 bypass 자격만 판정).
- **news_sentiment_gate**: disaster-only({hack,delist,halt}), `side` 입력 없음 → direction-agnostic. min_impact 0으로 못 낮춤(disaster severity ≥70 항상 통과).
- **regime_engine_gate**: OBSERVE default, enforce여도 engine-*class*(trend/MR) suppression이지 side 차단 아님.
- **D8 regime_limits**: cap 타이트닝(tighten-only)만, 방향 무관.

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa×6+gh+twitter+curl 검색스택 직접 구동(Kelly·vol-target·kill-switch·correlation·liquidation SOTA) → [research.md](research.md). 10 생성아이디어 ranked+hype 판정.
- [x] ② 구현계획/구조매핑 — 23 파일 5그룹 분류·알고리즘 매핑(본 문서 §2·§3).
- [x] ③ 코드 정밀감사 — 5-렌즈 자급 적대 하니스(2 safety-reviewer + 2 researcher + 1 completeness-critic) 전 23파일 + 리드 직접 read(risk_engine·kill_switch·executor 사이징·carve-out 생산자).
- [x] ④ 검수 — `/deep-review` 패턴(≥2 적대렌즈 REFUTE + completeness-critic) 자급스택 + **Codex MCP 독립 2차모델 confirmatory**(`mcp__codex__codex` xhigh, 대표님 교정: Codex 살아있음·`codex exec` CLI만 사망). Codex 가 5 invariant REFUTE → D8/loss-gate/Kelly-oversize HOLDS, carve-out 은 event_reduce None-branch S2(leaf #11) 1건 적발(self-stack 맹점 보완).
- [x] ⑤⑥ 보완·재검수 — **코드변경 0**(real S0/S1 부재, accepted는 전부 S2/S3 conservative-safe/dormant/wrong-leaf). pytest 480 PASS(risk suite).
- [x] ⑦ 완료보고서(본 문서) + research.md findings 누적 + MIRROR_SWEEP §3 #9 갱신.

---

## 5. 감사보고서 (S0~S3 · 5렌즈 자급검증)

**결론: S0 = 0 · S1 = 0** (모든 후보 실코드 file:line으로 기각). completeness-critic: 코드변경 0 **DEFENSIBLE**.

### 코드증명된 안전 invariant
| invariant | 증명 |
|---|---|
| kill-switch 우위(Policy 3) | should_block_entry/exit + carve-out triple-gate. 손상→진입 fail-CLOSED·청산 fail-OPEN 비대칭 정확 |
| ⭐carve-out SL-배타성 | protective_sl_exit 유일 생산지 position_monitor:1345(SL 2경로만). 리드 grep + critic 독립확인 |
| D8 tighten-only | 모든 resolver `min(static,tighter)`, allow_loosen default False — static보다 느슨불가 |
| 방향 hard-veto ZERO | direction/news/regime 전부 safety-only/disaster-only/observe(도리#1) |
| lookahead 없음 | Kelly=종료net-R·damper=실현·event=decision-time ts·SEQ=forming-drop |
| 사이징 부호/div0 | Kelly ceiling·vol 역스케일·damper 단조·leverage 단조·stop_floor widen-correct-side |

### accepted findings (전부 S2/S3 → 백로그, 즉시수정 불요)
- **S2 Kelly cap 비대칭**(kelly 5% > per-trade 1.5%, 강신호 기각·과대사이징 아님) — previously-adjudicated(memory "재flag 금지"), RiskEngine 1.5% = 의도된 천장. order-path → Codex/대표님 게이트.
- **S2** shared tmp atomic_io(다른 leaf #16) · live_dd peak 미영속(default OFF) · SEQ momentum/drift live dormant · fee_edge taker-cost 과대계상(보수).
- **S3** tp_policy backtest-only · SEQ side exact-match(latent) · portfolio-heat default OFF(by-design).

### Codex MCP 독립검수 (thread 019eeb93)
대표님 교정(2026-06-22)대로 `mcp__codex__codex`(xhigh, read-only)로 5 invariant REFUTE 의뢰. 결과: D8 tighten-only·loss-gate worst-case·Kelly oversize-불가 = **HOLDS 독립확인**(pyramiding/add-on/ladder 전부 risk gate 경유). carve-out: production wiring 안전하나 **event_reduce_executor.py:62-68 `risk_engine is None`→broker 직접 = ALL_BLOCK 우회(S2, leaf #11)** 적발 — reduce_only·production 주입(`bot_app/loops.py:1304`)·testnet 이라 S0 아님이나 self-stack(맹점 공유)이 놓친 nuance. kill fail-direction: missing≠corrupt 정밀화(missing 파일 fail-open=평시 정상). **독립 2차모델이 self-stack 맹점 1건 보완 = 대표님 "독립성이 가치" 실증.**

### 백로그 핵심 (leaf #11 우선): event_reduce None-branch should_block_exit 일관화/risk_engine 필수화(order-path→Codex+대표님).

### 백로그 (전 컴포넌트 완성+봇ON 후 데이터검증 — feedback_design_first_data_last)
안전강화(order-path 무관, 우선): weekly/max-DD breaker · kill cooldown_until.
order-path(Codex/대표님): Kelly haircut(√N_eff) · Kelly cap 정렬 · maker fee_edge.
observe→enforce(Codex/quant): corr-adjusted heat · SEQ 축 배선 · funding de-risk · regime size-taper.

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §a 사이징 + §b 물타기 안전판 (2026-06-28)
> 방향=**기존 kelly_sizing/risk_engine 업그레이드**(분리 신설 아님). deep-spec §a·§b. 위 backlog(Kelly haircut·corr-heat·regime taper)와 동일 방향 — 그 항목들을 lifecycle 로 구체화.
- `kelly_sizing.py` — §a **confidence_frac**(소표본 eighth/quarter, 유효표본<~300=eighth) + **shrinkage**(등급 edge→글로벌 prior 축소). 현 hard min_sample(20) cutoff→부드러운 shrinkage(over-Kelly 차단). = backlog "Kelly haircut" 구체화.
- `risk_engine.py:366 portfolio_heat` — §b **projected-total heat**(add 완료 기준 산정; 현 current+new order 만→물타기 숨은레버리지 차단) + "총위험 ≤ 초기 테제 예산" 불변식(leg_risk_budget Σ고정 일반화).
- **dormant 체크:** risk pkg 떠돌이 없음(default ON 안전가드). regime size-taper(backlog)=§d observe→enforce 후보.
- **안전:** ★최고 안전영역 → 대표님+/codex-quant 게이트. lookahead(Kelly history 미래누설) 주의. **상태:** ⬜ P1(confidence/shrinkage)·P3(projected heat).

### ✅ P1 §a 구현 — Kelly scout 바닥 (2026-06-29, 死의 나선 차단)
**진단(0-A 라이브 확정):** `[Kelly] ZoneScenario n=22 factor=0.00 risk_pct=0.0000 non-positive edge` — 시스템 음수 history(−18.5R) → ZoneScenario(통합 fire 엔진) full_k<0 → `compute_kelly_size` 가 risk_pct=0(no-entry) 반환 → kelly_factor=0 → combined_mult=0 → qty=0 → `executor.py:734` "Invalid position size" → **0-fill 死의 나선**(음수→0진입→데이터없음→영구동결). P1a(grade scout)·P1b(veto 제거)가 못 뚫은 진짜 binding 차단.

**구현(대표님 결정 "항상 scout 바닥"):** `compute_kelly_size` 의 edge-사유 risk_pct=0 3자리 → **eighth-Kelly scout 바닥**(`scout = min(fb × CRYPTO_KELLY_SCOUT_FRACTION[0.125], cap)`):
- 음의 edge(full_k≤0): 0 → scout. zero-win 충분표본: 0(IMP-347) → scout. positive 경로: `max(min(full_k×frac, cap), scout)`.
- Kelly ≠ -EV 하드플로어 → 진입 차단은 RR<1(thesis D2 eqs_poor)·coord·min_sl·risk_engine·kill_switch 에만 위임(2-lens 확인: RR<1 hard-veto scenario fire 경로 잔존).

**검증:** pytest 5695+신규3 PASS(음의edge/zero-win/positive-sub-floor scout 계약). 2-lens 적대검수(safety + quant/learning REFUTE) **S0=0**: 불변[0,cap] 보존·lookahead 0(scout=상수변환)·death-spiral 해소(kelly_factor 0.125 floor, 다른 default factor 중 0 없음=ev≥1·grade-C 0.25·vol≥0.40·confl≥0.70·damper≥0.25·SEQ blocks-or-overwrites)·min_notional 재차단 현 config refuted(BTC min 5.0, eq 5000 → scout notional ~66).
**잔여(§a 후속):** confidence_frac(n→eighth/quarter)·James-Stein shrinkage(등급 edge→글로벌 prior)는 *magnitude* 정밀화(이번=flat floor=대표님 항상-scout). Stage-2 모니터: scout 포지션 net bleed 누적 감시.
