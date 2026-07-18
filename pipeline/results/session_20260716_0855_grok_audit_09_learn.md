---
type: session_result
status: complete
updated: 2026-07-16
role: independent_grok_audit
mode: read-only
component: 09_learn
scope: 01_flow_V3/09_learn/Goal.md · V3 Goals 03–08 · trade/learn/** · focused tests
tags: [audit, learn, lookahead, trials, wfa, dsr, pbo, promotion]
authority: findings only — no edits, no runtime, no network
---

# Independent Grok Audit — 09_learn (V3 Goal × legacy learn)

**Inspected scope**
- `01_flow_V3/09_learn/Goal.md` (full)
- V3 contracts: `03_strategy/Goal.md`, `04_scenario/Goal.md` (+ research snippets), `05_entry/Goal.md`, `06_risk/Goal.md`, `07_execute/Goal.md`, `08_manage/Goal.md` (targeted)
- Legacy: `trade/learn/{attribution,trials_ledger,suppression_report,position_reconstructor,trade_journal,trade_logger,ledger_venue,data_rollup,feature_ic,feedback/self_evolution,threshold_auto_apply,engine_params_store,shadow_runner}.py` (+ `bot_app/scan.py` weapon-weight consumer, `scripts/analysis/manage_replay.py` existence)
- Tests: `tests/test_attribution.py`, `test_suppression_report.py`, `test_self_evolution_wfa_gate.py`, `test_imp354_ledger_venue.py`, listing of learn-related suite
- V3 code target: `00_auto_trade/09_learn/` = README only (**not implemented**)

**Not inspected:** `.env`, credentials, raw ledgers under `data/`, network, pytest execution

**Status vocabulary (per finding):**  
`existing/wired` · `existing/not-wired` · `docs-only` · `not-found-in-inspected-scope` · `contract-drift`

---

## Priority Snapshot

| Sev | Theme | One-line |
|---|---|---|
| **S0** | Goal vs live mutation | Goal claims “실시간 진입 불변” but `weapon_weights` → `scan.py` is **live-wired** (currently fail-closed no-op by N) |
| **S0** | Docs claim PBO as 승격 gate | Goal §7.2 writes **DSR/PBO** — **PBO not implemented** in `trade/learn` |
| **S0-adj** | “소액 라이브 확정” wording | Goal §7.4 absolute-EV language risks mainnet implication; 07 forbids mainnet promotion |
| **S1** | Nested purged WF + untouched holdout | Only **single** purged train/OOS split; **no sealed holdout** |
| **S1** | strategy×situation×grade SSOT | Goal core output; rollup has `by_strategy` only — **grade/situation cells missing** |
| **S1** | HLZ t≥3.0 hurdle | Stated in Goal; **not in suppression_report** |
| **S1** | Immutable raw journal | JSONL journal append-only; **trade_log is RMW mutable** |
| **S1** | Contract drift 03/06 vs 09 | 09 still “등급→티어 보정”; 03/06 say grade ≠ size key |
| **S2** | Trials ledger honesty | Roster seed + implicit mult; **not actual research trial log** |
| **S2** | Cost/capacity stress | Shadow fee/slip; **no 09 AcceptanceSpec G2 ladder** |
| **S3** | V3 skeleton empty | `00_auto_trade/09_learn` README only |

**No accepted S0 code path inventing mainnet order endpoints** was found in inspected learn modules. Residual S0 risks are **learning→live selection contamination** and **docs overclaiming statistical gates**.

---

## Axis status matrix

| Axis | Goal claim | Legacy status | V3 00_auto_trade |
|---|---|---|---|
| Lookahead 6 defenses | §7.3 list | Partial **existing/wired** (attr causal, WFA embargo, rollup KST close-day, reconstructor init_entry/sl, venue paper) | docs-only Goal |
| Immutable raw journal | §4.2 조작 금지 | Journal **append-only**; trade_log **mutable RMW** | not implemented |
| Causal attribution | §7.3 ① | **wired** `attribution.py` + tests | not implemented |
| Trial ledger | §7.2 N 집계 | **wired** read-only report seed | not implemented |
| Nested purged WF | harvest “WFA purge” | **single-split** purged WF only | not implemented |
| Untouched holdout | implied OOS | rolling latest frac — **not sealed** | not-found |
| DSR / PBO / FDR | §7.2 | DSR+FDR **wired** report-only; **PBO not-found** | docs-only |
| n_eff / LCB | §7.2 / self_evol | n_eff in suppression; LCB in self_evolution | partial legacy |
| Cost/capacity/fill stress | harvest + 04/07 | shadow cost + maker bps; **not full stress suite in 09** | not-found as 09 gate |
| Regime-side-liquidity cells | implied cohort | engine/strategy cells; **liquidity×side×regime not SSOT** | not-found |
| Parameter promotion boundary | auto OFF/사이즈업 금지 | suppression no-apply; **weapon_weights live**; auto_apply DEAD | contract-drift |
| Mainnet/live contradiction | paper venue | learning venue default paper **wired**; Goal “라이브 확정” wording bad | docs risk |

---

## Findings (S0–S3 × accepted/rejected/uncertain)

### S0

#### S0-1 — Goal “실시간 진입 불변” vs live weapon_weights (**accepted**)
| | |
|---|---|
| **Status** | `contract-drift` + `existing/wired` (consumer) |
| **Evidence** | Goal `09_learn/Goal.md:21` “실시간 진입을 바꾸지 않는다”; live `bot_app/scan.py:794–822` applies `apply_learned_weights_to_candidates`; scheduler calls `run_evolution_from_trades(dry_run=False)` (whitepaper/07_learn.md:229); WFA gate `self_evolution.py:593–687` |
| **Why S0-class** | Learning contamination of **order selection** (not just report) if N≥ thresholds; kill/risk not bypassed but edge distribution can flip |
| **Exact Goal amendment** | Replace one-liner: *“Stage Now 원장·리포트는 진입 경로를 바꾸지 않는다. Stage Later·Loop A(weapon_weights)는 **AcceptanceSpec 통과 후에만** 선택 가중을 영속하며, 기본은 report-only. 자동 사이즈/레버 승격 금지.”* Add invariant: *“09 → 05/06 주문 파라미터 직접 write 금지; 선택 가중은 명시 PromotionRecord + WFA+DSR 게이트.”* |
| **Test** | `test_09_promotion_boundary_no_direct_size`: mock 09 output cannot set qty/leverage. `test_weapon_weight_requires_acceptance_spec`: without sealed gate, `apply_learned_weights` no-op. Existing WFA tests stay. |

#### S0-2 — Goal claims **PBO** as 승격 1차 (**accepted** overclaim)
| | |
|---|---|
| **Status** | `docs-only` (PBO) / DSR+FDR `existing/not-wired` to live OFF |
| **Evidence** | Goal `09_learn/Goal.md:111` “suppression/승격 = DSR/**PBO** 1차 + FDR”; `suppression_report.py:1–32,283–368` implements DSR+BH only; `rg PBO` in `trade/learn/**/*.py` → **not-found-in-inspected-scope** (only informal comment in `engine_eligibility.py`) |
| **Exact Goal amendment** | Change to: *“억제 증거 = DSR(1차) + FDR-BH(2차). **PBO/CPCV = Stage Later / AcceptanceSpec 필수 항목으로 구현 후** 승격 게이트에 포함. 미구현 시 승격 금지.”* Remove “승격 = DSR/PBO” until PBO code exists. |
| **Test** | `test_pbo_gate_absent_blocks_promotion`: if `pbo_score is None`, classification cannot be `promote`. Future: combinatorial purged CV vs null. |

#### S0-3 — “절대 EV는 소액 **라이브** 확정” (**accepted** wording risk)
| | |
|---|---|
| **Status** | `docs-only` contradiction vs 07 |
| **Evidence** | Goal `09_learn/Goal.md:118` “절대 EV는 소액 라이브 확정”; `07_execute/Goal.md:51,177` mainnet/live forbidden, “shadow 결과만으로 mainnet 승격” ban |
| **Exact Goal amendment** | *“절대 EV는 paper/public-mainnet-data **shadow** + cost-stress 후 확정. mainnet 주문/실계좌 검증 경로 없음. kill=S0/크래시만.”* |
| **Test** | Doc grep gate in plan: no `mainnet 승격` / `소액 라이브` for EV proof. |

#### S0-4 — Lookahead causal window (**accepted good — not a defect**)
| | |
|---|---|
| **Status** | `existing/wired` |
| **Evidence** | `attribution.py:111–115,132–149` (−grace…lookback]; grace=2.0s, lookback=900s); `tests/test_attribution.py:121–136` |
| **Disposition** | Keep; Goal §7.3 ① accurate. |

---

### S1

#### S1-1 — Nested purged walk-forward **missing** (**accepted**)
| | |
|---|---|
| **Status** | single-split `existing/wired`; nested `not-found` |
| **Evidence** | `_walk_forward_gate` one cut `self_evolution.py:627–687` (oos_frac default 0.30, embargo hours); tests `test_self_evolution_wfa_gate.py` (purge/embargo/fail-closed). No CPCV/nested folds in `trade/learn`. |
| **Exact Goal amendment** | §7.3 ②: *“현 구현 = **single** purged train/OOS + event-interval embargo. **Nested** purged WF / CPCV = AcceptanceSpec Stage Later (parameter promotion 전 필수). 단일 분할만으로 티어·로스터 영구 승격 금지.”* |
| **Test** | `test_nested_wfa_required_for_tier_promote`; keep `test_embargo_band_open_is_purged`. |

#### S1-2 — Untouched holdout **missing** (**accepted**)
| | |
|---|---|
| **Status** | `not-found-in-inspected-scope` as sealed set |
| **Evidence** | OOS = latest quantile each evolution cycle (`wfa_oos_frac`, lines 195–205, 635–644). No permanent `holdout_until` / frozen file. |
| **Exact Goal amendment** | *“**Sealed holdout**: 시계열 최신 H% 또는 fixed end-date 구간은 연구·WFA 튜닝에 **영구 미사용**. Promotion 직전에 1회만 열어 AcceptanceSpec 통과 여부 판정.”* |
| **Test** | `test_sealed_holdout_excluded_from_train_and_oos_tuning`; `test_promotion_opens_holdout_once`. |

#### S1-3 — (전략×상황×등급) payoff SSOT incomplete (**accepted**)
| | |
|---|---|
| **Status** | Goal **docs**; partial `by_strategy` **wired**; grade×situation **not-found** |
| **Evidence** | Goal `:22,36,87,109–110`; `data_rollup.py:262–330` `by_strategy`; attribution engine/conviction; no `by_grade` / situation_archetype cohort aggregator in inspected learn modules |
| **Exact Goal amendment** | Stage Now completion must list: *`cohort_key = (strategy_id, situation_archetype, grade)` → net-R, payoff, n, LCB; untagged buckets isolated.* Wire from 03 Opinion + 04 scenario ids on trade_log. |
| **Test** | `test_cohort_strategy_situation_grade_payoff`; untagged isolation; gross R forbidden. |

#### S1-4 — HLZ t≥3.0 **not implemented** (**accepted**)
| | |
|---|---|
| **Status** | Goal docs-only; code not-found |
| **Evidence** | Goal `:111` “허들 t≥3.0(HLZ)”; `suppression_report.py` uses DSR + one-sided t p + BH — no t-stat ≥ 3.0 gate |
| **Exact Goal amendment** | Either implement *“promote/keep requires \|t\|≥3.0 **or** DSR>0 with n≥N* (document which)”* or drop HLZ t from Goal until coded. |
| **Test** | `test_hlz_t_hurdle_blocks_promote_when_t_lt_3`. |

#### S1-5 — Immutable raw journal incomplete (**accepted**)
| | |
|---|---|
| **Status** | journal `existing/wired` append-only; trade_log **mutable** |
| **Evidence** | `trade_journal.py:18–27` open `"a"` only; `trade_logger.py` pair_id merge / RMW (`:169,644–683,804+`); Goal `:74–77` no history 조작 |
| **Exact Goal amendment** | Split SSOT: *`raw_events.jsonl` append-only immutable; `trade_log` = derived matching view (rebuildable). Ban silent rewrite of closed fills; quarantine flags only addendum events.* |
| **Test** | `test_journal_append_only_no_truncate`; `test_closed_fill_fields_immutable_after_write`; audit hash chain optional Stage Later. |

#### S1-6 — 09↔03/06 **grade→tier** contract drift (**accepted**)
| | |
|---|---|
| **Status** | `contract-drift` |
| **Evidence** | Goal 09 `:14,46` 등급→티어 보정; 03 `:40,83–85` grade ≠ size; 06 `:53,109` grade not direct sizing; 04 research net_R_lcb |
| **Exact Goal amendment** | *“09 산출 = (cohort → **realized net-R / payoff / LCB / cost-stress**) for **AcceptanceSpec** & prior tables (04 breakout prior, 06 risk caps). **Not** ‘grade multiplier table auto-fit’. Grade remains attribution key only.”* Align PLAN O2 language if still “공격 티어 표”. |
| **Test** | Contract test: 09 export schema has no `leverage_by_grade` write path without human ApprovalRecord. |

#### S1-7 — Parameter promotion boundary porous (**accepted**)
| | |
|---|---|
| **Status** | mixed |
| **Evidence** | Goal `:46,111` auto size-up OFF, auto OFF 미배선; `suppression_report.py:2–6,278` read-only OK; `threshold_auto_apply.py:1–14` DEAD but `.env` write capability exists; `engine_params_store.py:3` accept path; weapon_weights live (S0-1) |
| **Exact Goal amendment** | Explicit PromotionBoundary enum: `REPORT_ONLY | WEIGHT_SELECT | PARAM_STORE | RISK_TIER` each with gates (WFA nested, DSR, sealed holdout, human). Delete or quarantine `threshold_auto_apply` from V3 harvest. |
| **Test** | `test_no_auto_env_apply_import_in_bot_path`; `test_suppression_never_calls_lifecycle_off`. |

#### S1-8 — Learning venue paper default (**accepted good**)
| | |
|---|---|
| **Status** | `existing/wired` |
| **Evidence** | `ledger_venue.py:85–116` default paper; tests `test_imp354_ledger_venue.py:44–69,109+` |
| **Disposition** | Goal `:59` accurate; keep dual-blast separation. |

---

### S2

#### S2-1 — Trial ledger ≠ honest research N (**accepted**)
| | |
|---|---|
| **Status** | `existing/not-wired` to research process |
| **Evidence** | `trials_ledger.py:68–95` roster seed engines+strategies only; param trials “암묵 배수”; docstring admits undercount HLZ (`:8–15`); consumer DSR only (`suppression_report.py:208–250`) |
| **Exact Goal amendment** | *“Every grid/search/shadow arm registers `TrialRecord(kind, name, parent_id, registered_at)` at start — not only live roster. Implicit mult is temporary until registration completeness ≥ audit.”* |
| **Test** | `test_param_search_must_register_trial`; ledger grows on mock optimizer. |

#### S2-2 — n_eff / LCB partial (**accepted**)
| | |
|---|---|
| **Status** | n_eff `wired` in suppression; LCB `wired` in self_evolution; **not unified** in Goal Stage Now outputs |
| **Evidence** | `_effective_trial_count` `:208–250`; `evolve_lcb_z` + LCB upweight guard `self_evolution.py:118–127,525–586` |
| **Exact Goal amendment** | Stage Now cohort table columns: `n, n_eff_cell, mean_net_r, lcb_net_r, payoff, cost_stress_fragility`. |
| **Test** | Export schema test; LCB>0 required for any positive promotion flag. |

#### S2-3 — Cost / capacity / fill stress under-owned by 09 (**accepted**)
| | |
|---|---|
| **Status** | partial legacy; V3 gate in 04/07 docs |
| **Evidence** | `shadow_runner.py:59–60` round-trip cost; `trade_logger.compute_fill_vs_trigger_bps`; Goal harvest live-parity 4정합 `:119` without 09 module owning G2 1/5/10/20 bps ladder (`PLAN` Phase 6 G2 elsewhere) |
| **Exact Goal amendment** | *“09 AcceptanceSpec must recompute cohort net-R under fee+slippage stress {1,5,10,20} bps and capacity haircut; fragile=paper-only / no promote.”* Point to 07 fill model as input, 09 as scorer. |
| **Test** | `test_cost_stress_monotonic_net_r`; capacity zero → promote false. |

#### S2-4 — Regime × side × liquidity cells (**accepted** gap)
| | |
|---|---|
| **Status** | `not-found` as SSOT learn cell |
| **Evidence** | self_evolution `clean_stats_by_cell(..., by_regime=False)` default (`:653–654`); no liquidity bucket in cohort API inspected |
| **Exact Goal amendment** | Optional Stage Later cell dims: `regime × side × liq_bucket` with min_n and hierarchical shrink (Goal §7.2 hybrid already). |
| **Test** | Sparse cell → insufficient, no promote. |

#### S2-5 — manage_replay path (**accepted** path note)
| | |
|---|---|
| **Status** | `existing` script, not under `trade/learn` |
| **Evidence** | Goal `:118` `manage_replay.py`; actual `scripts/analysis/manage_replay.py:1+` |
| **Exact Goal amendment** | Cite full path `scripts/analysis/manage_replay.py`; relative-rank only (already). |

#### S2-6 — Lookahead items ③–⑥ partial honesty (**accepted**)
| | |
|---|---|
| **Status** | mixed |
| **Evidence** | ③ shadow running-mark: shadow_runner (inspect limited) — treat **partial**; ④ p_win TTL 300s lives outside learn (entry prior) — **not 09-owned**; ⑤ rollup close-day KST `data_rollup.py:370–392` **wired**; ⑥ init_entry/init_sl `position_reconstructor.py:538–548` **wired** |
| **Exact Goal amendment** | Tag each defense with **owner module**; 09 only owns ①②⑤⑥ + IC embargo for factor tables. |

---

### S3

#### S3-1 — V3 code empty (**accepted**)
`00_auto_trade/09_learn/` README only — all completion checks Goal `:82–89` open.

#### S3-2 — threshold_auto_apply dead code hygiene (**accepted**)
`threshold_auto_apply.py:1–14` DEAD — do not harvest into V3.

#### S3-3 — Gross R trap documented (**accepted good**)
Goal `:104` + reconstructor net SSOT — keep; test already in reconstructor suite listing.

---

### Rejected / uncertain

| Claim | Class | Why |
|---|---|---|
| “suppression auto-OFF is live” | **rejected** | docstring + no apply path `suppression_report.py:2–6` |
| “learning venue defaults to binance_virtual” | **rejected** | `resolve_learning_venue` default paper `:116` |
| “causal attribution missing entirely” | **rejected** | wired + tests |
| “nested WFA already complete” | **rejected** | single split only |
| Whether weapon_weights currently change live scores in production | **uncertain** | wired but whitepaper says N-fail → no-op file; **capability** still S0-relevant |
| Exact PBO algorithm choice (CPCV vs Bailey) | **uncertain** | not-found; choose in research.md |

---

## Cross-contract notes (03–08)

| Layer | Relevant 09 interface | Gap |
|---|---|---|
| **03** | strategy_id, grade, detections for cohort keys; archetype-keyed p_win | 09 must not re-key by engine native prior only (`03 Goal harvest`); grade is attribution not size |
| **04** | scenario_id, situation_archetype, EdgeEstimate priors | 09 replaces breakout prior with measured rates (`04 Goal` ~317); no auto blueprint rewrite |
| **05** | decision_id, fire outcomes | join key for attribution; no 09→fire |
| **06** | hard caps, net_r_lcb gate | 09 feeds **manual/offline** cap revisions only; not runtime evaluate_order |
| **07** | fills, fees, paper shadow public data | cost model inputs; mainnet order 0 |
| **08** | actions → journal; IC→conviction | factor IC record-only until IC>0 (`Goal 7.4`); manage_replay relative rank |

---

## Exact Goal.md amendment block (copy-ready)

Suggest replacing/expanding **§4 불변** and **§7.2–7.4** with:

```markdown
### 4.x Learning safety (V3)
1. Lookahead S0 — attribution causal window; purged WF; no future bars in IC labels.
2. Raw event log append-only; derived trade_log rebuildable; no silent history rewrite.
3. Learning venue default paper; never mix testnet fake-SL into EV/Kelly/cohort without explicit opt-in.
4. No mainnet order path; no “live account” EV proof language.
5. PromotionBoundary: REPORT_ONLY default. WEIGHT_SELECT / PARAM / TIER require:
   nested-or-CPCV OOS + sealed holdout + DSR/FDR (+ PBO when implemented) + cost stress + human ApprovalRecord.
6. Grade is cohort key, not automatic leverage multiplier.
7. Self-evolution / weapon_weights must not silently become order-path until AcceptanceSpec green.

### 7.2 statistics (honest)
- Implemented today (legacy reference): DSR approx + FDR-BH + trials_ledger N_eff (roster+implicit+ρ̂).
- Not implemented: PBO, HLZ t≥3.0 hard hurdle, nested WF, sealed holdout, strategy×situation×grade SSOT table.
- Do not claim unimplemented methods as 승격 1차.
```

---

## Required tests checklist (for V3 09 plan)

| ID | Test | Guards |
|---|---|---|
| T1 | `test_link_fuzzy_lookahead_blocked` (port) | S0 lookahead |
| T2 | `test_learning_venue_default_paper` (port) | venue |
| T3 | `test_cohort_strategy_situation_grade` | S1-3 |
| T4 | `test_journal_append_only` | S1-5 |
| T5 | `test_closed_fill_immutable` | S1-5 |
| T6 | `test_pbo_missing_blocks_promote` | S0-2 |
| T7 | `test_sealed_holdout` | S1-2 |
| T8 | `test_nested_or_documented_single_split_not_enough_for_tier` | S1-1 |
| T9 | `test_cost_stress_ladder` | S2-3 |
| T10 | `test_promotion_boundary_no_qty_write` | S0-1 / S1-7 |
| T11 | `test_dsr_fdr_report_readonly` | auto-OFF |
| T12 | `test_hlz_t_or_remove_from_goal` | S1-4 |
| T13 | `test_trial_registration_on_search` | S2-1 |
| T14 | `test_no_mainnet_ev_proof_language` (doc/plan lint) | S0-3 |

---

## Recommendation

1. **Rewrite 09 Goal §7.2–7.4 honesty layer** before any V3 code (PBO/nested/holdout/grade-tier).  
2. **Reconcile 09 with 03/06**: grade ≠ size; 09 produces AcceptanceSpec evidence.  
3. **Classify weapon_weights** as promotion-gated, not Stage Now “entry unchanged”.  
4. Port legacy strengths: attribution causal, reconstructor net-R, venue paper, DSR report-only, single purged WFA, rollup KST.  
5. Do **not** harvest `threshold_auto_apply` or claim PBO until implemented.

**S0 residual:** docs overclaim (PBO) + live selection weight path capability. No mainnet order endpoint found in learn tree.

---

## Channels / method

- Read-only adversarial audit (Grok independent)  
- No pytest run, no network, no `.env`  
- Live residual via file:line only  

**Files changed:** this report only.  
**Recommendation to coordinator:** `apply_goal_honesty_amendments` then draft `09_learn/research.md` + `plan.md` AcceptanceSpec; defer code.
