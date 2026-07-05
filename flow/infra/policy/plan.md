# infra/policy — 거래 권한·정책 실험 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #18 leaf 완료(2026-06-22). engine 미러 = `engine/infra/policy/` (1038 LOC, 4 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0/S1=0. 보완=shadow_policy_lab tier 이중구현→SSOT 위임.**

---

## 1. 목적

**신호 수학과 거래 *권한*(authority)을 분리하는 정책 층.** 핵심:
1. **tier_policy_resolver** — symbol tier(BTC/major/small) → 진입 score cutoff·AI 액션 허용·addon/pyramid cap·shadow 정책. **LIVE/enforce**(진입·관리 권한 결정).
2. **shadow_policy_lab** — 차단된 기회(blocked-opportunity) 사후 분석 → 승격 후보 식별(review-only, human gate).
3. **gate_opportunity_cost·paired_challenger** — 게이트 기회비용·champion-challenger A/B(review-only).

**불변**: tier 권한 = fail-safe(unknown→보수 small_alt, resolve 실패→fail-CLOSED). shadow/challenger = lookahead 0·auto-apply 0(human gate).

---

## 2. 구조도 (4 파일)

```
engine/infra/policy/
├── tier_policy_resolver.py (237)  ★ LIVE/enforce — resolve_tier_policy(symbol,style,regime)
│     → TierPolicy(entry_score_min·allowed_actions·max_addon·max_pyramid·confidence_floors)
│     소비: executor(진입 cutoff)·alt_gate(score<min→block)·action_executor(액션 권한)·pyramiding
├── shadow_policy_lab.py (527)     review-only — blocked-opp 분석→승격후보(live_policy_change=False)
│     tier 라벨 = classify_symbol_tier SSOT 위임(#18 이중구현 제거)
├── gate_opportunity_cost.py (137) review-only — 게이트 over-block 진단(horizon_counterfactual)
├── paired_challenger.py (135)     review-only — champion-challenger 페어 로깅(미설정 시 no-op)
└── __init__.py (2)
```

---

## 3. 핵심 알고리즘

### 3.1 tier_policy_resolver (거래 권한 fail-safe)
`resolve_tier_policy(symbol)` → classify_symbol_tier(unknown→small_alt) → tier별 default(BTC=ALL 액션·addon 0.50·pyramid 2 / major=ALL−HEDGE·0.35·1 / small=EXIT+DEFENSIVE·0·0) → env override(clamp). entry_score_min=grade_min(threshold_resolver)+tier env. **resolve 실패→fail-CLOSED**(alt_gate/executor 차단).

### 3.2 shadow_policy_lab (review-only 승격 파이프라인)
shadow_trades(closed) → "차단했는데 됐을" 신호 식별(win_rate≥55·avg_pnl≥0.15·n≥20) → backtest_queue enqueue + 승격 ledger. **전 경로 live_policy_change=False**(실 정책 mutation 0, human 승인까지만).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa champion-challenger/shadow governance SOTA(ML for Trading Ch26) → research.md.
- [x] ② 구조매핑 — 4파일 LIVE/review(본 §2).
- [x] ③ 정밀감사 — 리드 read(tier_policy_resolver) + researcher 1렌즈(전 4파일 + 소비처).
- [x] ④⑥ 검수 — 자급검증(label-preserving 8심볼 + pytest). review-only=order-path 무관(Codex 불요).
- [x] ⑤ 보완 — shadow_policy_lab tier 이중구현 → classify_symbol_tier SSOT 위임. pytest 108 PASS.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #18.

---

## 5. 감사보고서 (S0~S3)

**결론: S0=0 · S1=0.** shadow/challenger=lookahead 0·auto-apply 0(human gate). tier_policy=fail-safe(보수 default·fail-CLOSED).

### ⭐ 보완 — tier 이중구현 제거
shadow_policy_lab 의 로컬 _BTC/_MAJOR/_symbol_tier(tier.py SSOT 중복) → classify_symbol_tier 위임(alt_gate IMP-055 선례). label-preserving 검증·review-only. 이중구현 함정 제거.

### backlog (review-only, defer)
- outcome basis net 통일(shadow_policy_lab gross→net) · addon hi=2.0 env 천장 명문화(ENV_FLAGS) · dependence-aware bootstrap Sharpe(challenger, SOTA) · PSI drift 진단.

> **인프라 3/7** — 다음 ops·notify·ws·backtest(4 leaf).

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §d 스타일 차등 (2026-06-28)
> 방향=**기존 tier_policy_resolver 업그레이드**(분리 신설 아님). deep-spec §d(설계 차등표 = `flow/09_manage/research.md` 흡수 완료 2026-07-05 P0-1b, 아카이브 git `e67614a^:flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md`). 위 backlog "addon hi=2.0 천장 명문화"와 동일 방향.
- `tier_policy_resolver.py`(style 인자 이미 받음) — §d trade_style별 차등 셀: **RR 플로어**(scalp≥1.0/day≥1.5/swing≥2.0)·**scale-in add 캡**(scalp≤1/swing≤2~3, 대표님 prior)·**time-stop**(scalp 초~분/swing 일~주). 기존 entry_score_min 셀 패턴 재사용.
- §d grade→size 곡선·헷지 활용도 style별(scalp 헷지X/swing 헷지O) — grade_sizing/hedge 파라미터화의 정책 SSOT.
- **dormant 체크:** policy pkg 떠돌이 없음. addon hi 천장(backlog)=§b 총qty≤2× 와 정합 명문화.
- **안전:** style 캡=order-path 영향 → /codex-safety. 도리#1(regime=방향veto 아닌 size/선별만) 유지. **상태:** ⬜ P4(style 차등, STYLE_SEPARATION_DESIGN 연속 — 아카이브 git `e67614a^:flow/decide/signal/STYLE_SEPARATION_DESIGN.md`).
