# Session Result — 엔진×조건 net-R eligibility 층 (P1, observe)

> 2026-06-12. SYSTEM_DIAGNOSIS_REPORT §Part 2 / §5 P1 구현. codex_required(learning_loop + position_sizing 인접).

## Priority Snapshot
- **✅ 완료/정상:** net-R eligibility observe 층 구축(분류기·맵빌더·observe 배선·cohort 분석기·tests). flag default OFF=byte-identical. 회귀 4799 PASS. Codex xhigh 2패스 S0/S1=0.
- **⚠️ 중요:** 현 데이터(98 closes)는 **in-sample directional** — enforce 정당성 미입증. forward(OOS) cohort n≥30 누적 + /codex-quant 후에만 enforce.
- **⛔ 차단/결정 필요:** 없음(observe-only, 행동 무변경).
- **➡️ 다음 단계:** flag ON 으로 paper 관측 시작 → forward cohort 누적 → analyze_eligibility_cohort.py 로 enforce 게이트 채점.

---

## 1. Work goal
fade 2엔진(FearGreedExtreme+LongShortRatioExtreme, n40)이 paper 손실의 64%(§2-1 leave-one-out PF 0.41→0.51).
Kelly(글로벌 sizing)가 음수엔진을 차단하나 (a) 조건-blind → +EV 포켓(LSR×funding_flat) 동반사살 (b) n≥20 후에야 (c) sizing 이지 eligibility 아님.
→ **−EV 조건만 억제하고 +EV 포켓은 보존하는 조건-aware eligibility 층**(observe-first, net-R SSOT, gate_policy 인접).

## 2. Changed files
- **NEW** `engine/observe/analysis/engine_eligibility.py` — 순수: `build_eligibility_map` / `classify_eligibility` / `load_eligibility_map`(cached·fail-soft) / `feature_buckets_from_context`(regime_classifier 버킷 helper 재사용). net-R SSOT-adjacent analysis 층.
- **NEW** `scripts/build_eligibility_map.py` — net-R SSOT join(analyze_conditional_ev `_load_netr` 재사용) → `data/eligibility_map.json` 생성. read-only(봇 무영향).
- **NEW** `scripts/analyze_eligibility_cohort.py` — verdict별 forward(OOS) net-R cohort 검증. 게이트=forward-only(in-sample 자명우위 배제).
- **NEW** `tests/test_engine_eligibility.py` — 58 tests(맵빌드·분류·포켓보존·risk-monotonic·_features 일치 pin·fail-soft·observe byte-identical·timezone-aware forward·cohort 게이트).
- **MOD** `engine/decide/signal/engine_profile.py` — `_build_decision_context`에 `engine`/`ts` kwarg + flag-gated eligibility observe 블록(regime_verdict 패턴 모방, default OFF byte-identical). `_eligibility_observe_enabled()` helper. `build_entry_decision` decision_ts SSOT 단일화.
- **MOD** `CLAUDE.md` — env SSOT 에 `CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED` 문서화 + rollback.
- **DATA** `data/eligibility_map.json` — 생성 산출물(read-only, 재빌드 가능).

## 3. Summary

### 2-1 Kelly audit (P1 이 Kelly 와 뭐가 다른가 — 중복 아님)
- Kelly: `executor.py:1197` per-engine(`get_pnl_r_history_by_signal` → net-R hygiene, venue-isolated, position-merged). full_kelly≤0 & n≥20 → risk_pct=0 → no-entry.
- **3 갭 P1 충당:** (a) **글로벌·조건-blind** → LSR 글로벌 −0.264R 이면 LSR *통째* 차단 = +EV `LSR×funding_flat`(+0.010R/n11/win55%) 동반사살. P1 보존. (b) **n≥20 후에야** → 그 전 fallback 2% 진입. (c) **sizing 이지 eligibility 아님** → P1=candidate-selection 상위 레버.

### 2-2 엔진별 net-R + +EV 포켓 (build_eligibility_map.py, 98 paper close, min_n=8)
| engine | verdict | global net-R(n) | +EV 포켓 | sink |
|---|---|---|---|---|
| FearGreedExtreme | **suppress** | −0.332R(20) | 없음 | XRP −0.394·mixed −0.337 |
| Breakdown | **suppress** | −0.160R(20) | 없음 | oi_flat −0.323·us −0.243 |
| **LongShortRatioExtreme** | **conditional** | −0.264R(20) | **funding_flat +0.010R(11)** | funding_neg −0.599(9)·SOL −0.275 |
| (thin n<10) | insufficient | — | — | (관측 유지·누적 대기) |

→ §2-2 진단 정확 재현. **LSR funding_flat 포켓 보존**(classify_eligibility 가 그 조건만 eligible, funding_neg sink suppress).

### eligibility 층 위치 (gate_policy 인접·net-R SSOT)
- 분류 로직 = `engine/observe/analysis/engine_eligibility.py`(analysis 순수층). ❌ risk_engine/engine_profile 에 게이팅 미삽입(observe 기록만 engine_profile, regime_verdict 와 동일 패턴).
- net-R SSOT = `build_learning_positions(apply_fill_guard=True)` `r_multiple_net`(gross PnL 아님). 기존 `engine/suppression.py`(gross·미배선)와 분리.

### observe byte-identical 근거
- flag default OFF → eligibility 블록 skip(test). flag ON + 맵부재 → 미기록(fail-soft, test). 어떤 소비자도 elig_* 키 미참조(context.items() 소비자 0 검증; compute_mistake_id 특정키만; Codex rg 확인).

## 4. Tests run and result
- `python3 -m pytest tests/test_engine_eligibility.py -q` → **58 passed**.
- `python3 -m pytest tests/ ` → **4799 passed, 0 failed**.
- `python3 scripts/safety_invariant_check.py --paths <4 files>` → **PASS**.
- `py_compile` 4 파일 OK.
- 실데이터: build_eligibility_map(suppress/conditional/eligible 분류 검증), analyze_eligibility_cohort(in-sample suppress −0.31R/n49 vs permit −0.067R/n49 = −15.23R 격리 *측정*; forward_joined=0 → **gate_ready=False**(enforce 미입증, PBO 정직)).

## 5. Codex (codex_required, learning_loop + position_sizing)
- **Codex gpt-5.5 xhigh 2패스**(quant 축: net-R 통계·PBO/lookahead·포켓 식별·버킷 일치·NaN; review 축: 버그·byte-identical·fail-soft).
- **S0 accepted×2 → 둘 다 수정:** ① `eligibility_gate_ready` in-sample 우위로 true(→ forward-only 게이트로 교정) ② `is_forward` 문자열 비교(KST vs UTC) false-forward(→ `_parse_iso` aware datetime UTC 비교로 교정).
- **S2 accepted×5 → 전부 수정:** regime fallback(ctx.regime or dec.regime 정합, 184139건 mismatch 0 확인)·session ts 단일화(decision_ts SSOT)·classify None-buckets guard·load UnicodeDecodeError(ValueError catch)·non-finite net_r 필터.
- **S2 design caveat(rejected as bug):** 포켓∩sink 동시적중 시 포켓 precedence(설계의도=+EV 보존, observe-only, matched_sink 도 기록 → enforce 전 재검토). "mislabel 불가" 주장만 과했음 — 문서화.
- **잔존 S0/S1 = 0.** Codex 확인: "S0 resolved, 새 S0/S1 없음, elig_*/gate_ready 주문·리스크 소비자 미연결, mainnet/live 플래그 미추가."

## 6. 레짐 게이트(bf2a3fa)와 중복 분석 (98 joined 교차)
| | ELIG_suppress | elig_permit |
|---|---|---|
| REGIME_block | n=40 (−0.345R) | n=37 (−0.070R) |
| regime_ok | n=9 (−0.159R) | n=12 (−0.058R) |
- eligibility suppress 49건 중 **40 은 레짐도 block(중복)**, **9 는 P1 단독**(레짐 통과한 엔진별 −EV, 순증 가치). 레짐 단독 block 37(시장 chop, P1 범위 밖).
- **enforce 함의:** P1+레짐 heavy overlap(40/49) → 둘 다 enforce 시 같은 진입 중복차단(해는 없으나 redundant). layering 순서·marginal 효과는 **forward 측정 후 결정**(즉흥 이중차단 금지). +EV 포켓 LSR×funding_flat 은 레짐 block reason(up_chop/mid_rvol/TF_mixed/funding_neg) 아님 → 양 게이트 모두 통과(포켓 안전).

## 7. Phase impact
PHASE_STATUS §Roadmap v4 P1(진입 selectivity eligibility) **observe 층 완료**. enforce 는 별도(forward cohort 후). PHASE_STATUS 직접 갱신 보류(lead 판단 — 구현 evidence 충분하나 enforce 미착수).

## 8. Ideas found / Applied now / Deferred
- **Applied now:** 분류기·맵빌더·observe 배선·cohort 분석기·tests·CLAUDE.md 문서·맵 산출물·Codex 7 findings 수정.
- **Deferred to phase(enforce — forward cohort + /codex-quant 후):** verdict→진입 억제/축소 enforce. P1+레짐 layering 순서 결정. pocket∩sink 교차 enforce 정책.
- **Ideas found:** cross-condition prior(funding_neg 전 엔진 −0.357R/n31)를 신규/dormant 엔진 pre-n eligibility 에 활용(현 맵은 per-engine — 조건-level 글로벌 prior 추가 시 Kelly pre-20 갭 추가 충당). → enforce 설계 시 재검토.

## 9. Blocked items requiring 대표님 decision
없음. observe-only(행동 무변경). flag ON 관측 시작은 default-ON 금지 도리상 byte-identical 신규층이라 **검증 후 ON 판단**(현 default OFF) — go-live 시 `CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=1`(observe 기록만, 주문 무영향).

## Rollback
`CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=0`(.env 미설정=기본 OFF) → 봇 재시작. 맵 재빌드는 read-only: `python3 scripts/build_eligibility_map.py --venue paper`(봇 로직·.env·주문·리스크 무변경).
