# infra/policy — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #18 leaf. engine 미러 = `engine/infra/policy/` (1038 LOC, 4 파일). 정책·실험 층(tier 권한·shadow lab·기회비용·challenger).
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/policy/plan.md`.
> 검수 = 리드 직접 read(tier_policy_resolver) + researcher 1렌즈(전 4파일) + 자급검증(보완).

---

## 2026-06-22 — ① 자료조사 (champion-challenger / shadow mode governance SOTA, exa)
- ⭐**ML for Trading Ch26**(Stefan Jansen): 트레이딩 시스템 MLOps governance — **shadow mode → champion-challenger → explicit promotion criteria** 안전 업데이트 워크플로. **multi-level circuit breaker**(trade/strategy/portfolio/system). drift 진단(PSI·K-S·SHAP). Sharpe 비교는 **dependence-aware bootstrap**(Ledoit-Wolf 2008).
- **CRYPTO 대조**: shadow_policy_lab(shadow)+paired_challenger(champion-challenger)+small_alt_promotion(explicit+human gate) = SOTA 정렬. 갭=dependence-aware bootstrap·PSI drift 미구현(아이디어).

---

## 2026-06-22 — ③④⑤ 정밀 감사 + 보완

### 결론: **S0 = 0 · S1 = 0**. ⭐**보완 1건**(shadow_policy_lab tier 이중구현 → SSOT 위임, label-preserving 검증).

### 안전 invariant
- **shadow_policy_lab lookahead 0 · auto-apply 0**: status=="closed" 확정 outcome 만 사후집계(미래-inclusive 윈도우 없음). 전 경로 `live_policy_change/policy_relaxation_applied: False` 봉인 → backtest_queue.jsonl(offline) + small_alt_promotion(human gate)까지만. 실 env/파라미터 mutation 0. **review-only.**
- ⭐**tier_policy_resolver fail-safe**: unknown 심볼 → `small_alt`(가장 보수: addon 0·pyramid 0·EXIT+DEFENSIVE만). BTC/major=하드코딩 allow-list(고유동 4종)만 → unknown 이 looser tier 로 안 샘. resolve 실패 시 alt_gate/executor 둘 다 **fail-CLOSED**. tier cap 단조(BTC 0.50>major 0.35>small 0.0). env clamp(addon hi=2.0·pyramid hi=10·score hi=100).
- **gate_opportunity_cost·paired_challenger**: review-only(`directional_review_signal_not_relax_mandate`·challenger 미설정 시 no-op). 게이트 우회/완화 코드 0.

### ⭐ 보완 적용 — shadow_policy_lab tier 이중구현 제거 (S3)
구 로컬 `_BTC`/`_MAJOR` frozenset + `_symbol_tier` + TIER_* 상수가 `engine.observe.market_context.tier`(SSOT, 자매 tier_policy_resolver 가 쓰는 것)를 **중복 하드코딩** → drift 시 review 버킷 오라벨. alt_gate(IMP-055)가 이미 `classify_symbol_tier` 위임한 선례. → `from ...tier import classify_symbol_tier, TIER_BTC/MAJOR_ALT/SMALL_ALT` 위임, `_symbol_tier` 제거(line 111 call→classify_symbol_tier). **label-preserving 검증**(8심볼 incl. DOGE/ADA/빈문자열 동일 라벨, 상수값 btc/major_alt/small_alt 동일). review-only=order-path 무관. pytest 108 PASS·import OK·_symbol_tier removed·재export 상수 정합.

### 기타 (S2/S3 — review-only, defer)
| sev | finding | 처리 |
|---|---|---|
| S2 | gate_opportunity_cost = horizon_counterfactual(net-R SSOT 미경유, 자체 docstring 한계명시). review-only 매매무영향 | defer |
| S3 | outcome basis 불일치: shadow_policy_lab=would_pnl_pct(gross) vs gate/challenger=would_net_pnl_pct(net). 리포트 비교 혼동 | backlog(net 통일 = 실험 queue 거동변경=신중) |
| S1-uncert | `CRYPTO_POLICY_MAX_ADDON_RATIO_*` env override hi=2.0(200% addon 가능). 현재 미설정(default 0.50)·risk_engine heat/cap 하류 bound. ENV_FLAGS 미등재 | defer(운영 천장 확인, order-path codex 인접) |

### 생성 아이디어
1. ⭐**tier 라벨 SSOT 통합**(=보완 적용) — 이중구현 제거.
2. **review 모듈 outcome basis net 통일**(shadow_policy_lab→would_net_pnl_pct): gate/challenger 와 net 일관, feedback_cohort_stats(net-R) 정합. 단 실험 queue 거동변경=신중.
3. **dependence-aware bootstrap Sharpe**(SOTA Ledoit-Wolf): paired_challenger 의 champion-challenger 비교에 bootstrap CI — 소표본 false 우월 차단(Stage 2 데이터).

### 백로그
- outcome basis net 통일 · addon hi=2.0 천장 확인(ENV_FLAGS 명문화) · dependence-aware bootstrap(challenger) · PSI drift 진단(SOTA).
