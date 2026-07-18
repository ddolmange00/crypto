---
type: session_result
status: complete
updated: 2026-07-16
role: independent_grok_adversarial_reviewer
mode: read-only PLAN
scope: 01_flow_V3/PLAN.md + all Goal.md (focus 00_app orchestration contracts)
tags: [review, flow_v3, 00_app, adversarial, plan_mode]
authority: review finding only — no code edits
---

# Independent Grok Adversarial Review — V3 PLAN / Goals (00-first lens)

**Role:** independent adversarial reviewer, read-only PLAN mode  
**Inspected:** `01_flow_V3/PLAN.md`, `01_flow_V3/README.md`, all `01_flow_V3/*/Goal.md` (00–10); live cross-check only for harvest claims: `bot_app/loops.py`, `trade/strategy/scenario/queue.py`, `whitepaper/08_infra_ops.md`  
**Not inspected:** `.env`, credentials, raw ledgers  
**Files changed:** none  

---

## Priority Snapshot

| Severity | Verdict | One line |
|---|---|---|
| **✅** | Full **code** start at 00 = REFUTED as placeholder-free path | 00 is defined as **last assembly**; early code forces stubs for 01–10 |
| **✅** | Early **00 research.md + plan.md contracts** = ACCEPTED | Contract-first docs avoid code placeholders if they freeze loop/store APIs without calling missing layers |
| **⚠️ S1** | Loop ownership + shared-store races underspecified | 00 “owns no data” but drives concurrent readers/writers of 04/07/10 state |
| **⚠️ S1** | Supervisor self-death backstop is weaker than live known gap | 1h heartbeat ≠ process watchdog; live already labels this residual |
| **⚠️ S1** | Cutover dual-runtime order-path race | Singleton only if **same lock path**; two trees can co-order |
| **S2** | Failure matrix / backpressure / tick idempotency missing from 00 Goal | Must land in 00 `research.md`/`plan.md` before Phase 5-B code |
| **S3** | Phase checklist vs Goal harvest depth imbalance | 00 has harvest bullets but no Phase-0 contract checklist item |

---

## Executive answer to the central question

### “Can starting at 00 avoid placeholders while 00 is final assembly?”

**REFUTE (implementation-first):**  
If “start at 00” means writing `00_auto_trade/00_app` loops that call real `01→…→10` before those layers exist, **placeholders are unavoidable**. PLAN and Goal both fix 00 as **last**:

- `PLAN.md:123` — `00_app 루프 조립만 (마지막)`
- `PLAN.md:163–164` — Phase 5 = infra + app assembly; Phase 6 = cutover  
- `PLAN.md:301–304` — `5-B · 00_app ★ 마지막` / `01~10 시그니처 존재 후`  
- `00_app/Goal.md:15` — **본 층은 마지막에 조립한다**  
- `00_app/Goal.md:105–108` — 완성조건: 루프 표 1:1, 하위 층 함수만 호출, 비즈니스 로직 0  

A skeleton that `import`s missing modules or stubs `run_scan()` is exactly the dual-path / placeholder pathology PLAN’s env policy and anti-idea ledger reject (`PLAN.md:74–77`, `PLAN.md:388` event-bus vs thin loop).

**ACCEPT (contract-first docs only):**  
Starting **00 research + plan documents** *before* layer code can *reduce* later placeholders **if and only if** they freeze:

1. Loop names, periods, call graph, and **who may mutate which store**  
2. Failure taxonomy (fail-soft vs fail-closed by loop × error class)  
3. Boot order (singleton → reconcile → loops) with ownership split vs 10  
4. Tick / order idempotency boundaries (00 vs 05 vs 07)  
5. Shadow data vs order-host boundary tests  

Those contracts become **consumer-facing requirements** for Phases 1–4; 00 **code** still lands Phase 5-B. This is compatible with “00 = final assembly” and with PLAN methodology (`PLAN.md:89–98`: Goal → plan → slice impl).

**Recommendation to coordinator:** Do **not** start Phase 5-B code early. **Do** author `00_app/research.md` + `00_app/plan.md` now as **runtime contracts** (clauses below), then implement layers 01→10 against them, then assemble 00 last without stubs.

---

## Findings (S0–S3 × accepted / rejected / uncertain)

### S0 — hard safety (mainnet / kill / lookahead)

| ID | Finding | Class | Evidence | Disposition |
|---|---|---|---|---|
| S0-1 | PLAN/Goals preserve mainnet **order** ban + paper/testnet only | **accepted (good)** | `PLAN.md:67`, `06_risk/Goal.md:69–70`, `07_execute/Goal.md:19,47,59–61,87`, `00_app/Goal.md:100`, `10_infra/Goal.md:56,75` | Keep; no S0 leak found in inspected design text |
| S0-2 | Public mainnet **market data** for paper marks is intentional, not order leak | **accepted (boundary OK if enforced)** | `01_observe/Goal.md:153`, `07_execute/Goal.md:45`, project policy (public GET allow) | Must become **constructor fail-CLOSED host tests** in 07 + WS (`10_infra/Goal.md:117`) so “public price host” never becomes “signed order host” |
| S0-3 | Dual live `bot.py` + V3 app during cutover could double-fire if lock paths differ | **accepted (cutover S0-adjacent)** | `PLAN.md:316` “이중 발주 0”; singleton only if shared path (`00_app/Goal.md:123`, `10_infra/Goal.md:121`); no cutover runbook for lock SSOT / kill both | **Mandatory Phase 6 clause** — single flock path, mutual exclusion, drain live before V3 entry flip |
| S0-4 | Claim that 1h heartbeat closes supervisor self-death as safety | **rejected as S0 closure** | `00_app/Goal.md:124` “1h heartbeat 백스톱 명문화”; live `bot_app/loops.py:824,913` still “최후 백스톱 없음”; whitepaper recommends external process watchdog | Residual availability risk under high leverage — treat as **S1 design debt**, not closed S0 |

No accepted S0 *design defect* that invents mainnet order path or kill bypass in the Goal set. Residual cutover dual-process is the highest S0-*adjacent* risk.

---

### S1 — material design defects / incomplete contracts

| ID | Finding | Class | Evidence | Why it matters |
|---|---|---|---|---|
| S1-1 | **Loop ownership vs store mutation** unresolved | **accepted** | `00_app/Goal.md:53–59` all loops “소유 데이터: 없음”; yet scan enqueues 04, watch fires 05→06→07, position mutates via 08, reconcile mutates 10↔07. Live queue uses flock (`trade/strategy/scenario/queue.py:88–102`). V3 00/10 Goals mention stores (`10_infra/Goal.md:31–40`) but **no matrix: which loop may write which key under which lock** | Race: scan enqueue vs watch fire vs manage cancel vs reconcile can lose updates / double fire |
| S1-2 | **Failure semantics not composed** | **accepted** | 00: loop fail-soft (`00_app/Goal.md:31`); 01: quality partial/stale (`01_observe/Goal.md:131–133`); 10: kill entry fail-CLOSED / reduce_only fail-OPEN (`10_infra/Goal.md:107`); 04: scan fail ≠ wipe active plan (`04_scenario/Goal.md:147–148`) | Without a matrix, implementers will soft-catch kill load errors or hard-crash on stale snapshot — both violate Goal spirit |
| S1-3 | **Timing / backpressure absent** | **accepted** | Periods are “감각” only (`00_app/Goal.md:55–59`); no max queue depth, no “scan lag → watch must not fire on stale mark”, no skip/coalesce rules. Observe has TF freshness (`01_observe/Goal.md:133`, `7.5`) but **00 does not bind watch/manage periods to that budget** | Aggressive bot + high lev: stale fire or watch storm under slow scan is structural edge loss / risk |
| S1-4 | **Tick / path idempotency gap at 00** | **accepted** | Idempotency in 05 OrderRequest (`05_entry/Goal.md:80`), 07 (`07_execute/Goal.md:52`), store (`10_infra/Goal.md:39`). 00 has **no** “same loop tick / same scenario_id+leg re-entry after crash” contract | Restart mid-fire: double submit risk if only broker-key works after partial local state |
| S1-5 | **Singleton ownership dual claim** | **accepted** | Boot: 00 harvest (`00_app/Goal.md:123`) **and** 10 (`10_infra/Goal.md:100,121`) both claim `acquire_or_exit` | Two modules calling acquire, or none, or different lock paths under tests |
| S1-6 | **Supervisor self-death under-specified vs known live gap** | **accepted** | Goal: register scan/monitor/reconcile/safety + 1h heartbeat (`00_app/Goal.md:124`). Live supervisor crash-loop guard exists (`bot_app/loops.py:815+`) but doc admits no ultimate backstop; whitepaper `08_infra_ops.md` ~line 213,308: need dual supervisor / **external** process watchdog | 1h silent death under aggressive leverage is unacceptable as sole backstop; design must pick external liveness (launchd/systemd/cron probe) **or** dual in-process watchers with independent thread |
| S1-7 | **Shadow-only / public-mainnet-data boundary incomplete in 00** | **accepted (partial)** | Phase 6: `CRYPTO_BOT_PROCESS≠1` disk write block (`PLAN.md:315`); paper = public mainnet prices (`07_execute/Goal.md:45`); 01 allows public GET (`01_observe/Goal.md:153`); 07 mainnet order raise | Missing from 00 Goal: boot must set process flag, refuse non-paper modes, refuse dual mode, export-only paths cannot call submit |
| S1-8 | **Cutover / migration assumptions optimistic** | **accepted** | Keep live until cutover (`PLAN.md:12,97,368`); 00 “bot 연결 = cutover 후” (`PLAN.md:304`); dual-order 0 (`PLAN.md:316`); no phased feature-flag dual-path (good: env policy) | Missing: freeze of entrypoint swap, shared data dir isolation (V3 `data/` vs live), learning venue lock, rollback = git + process stop only |

### S2 — logic / latent coupling

| ID | Finding | Class | Evidence |
|---|---|---|---|
| S2-1 | Phase order places full 01_observe in Phase 4 while Phase 1-A needs SignalDetection schema | **accepted (latent schedule coupling)** | `PLAN.md:207–211` vs `PLAN.md:273–276` — schema can land early, but “탐지 피드 구현” split is fuzzy → teams will either stub 01 or delay 03 |
| S2-2 | 08 “position_loop (00)” implies 00 owns manage cadence; 08 owns 21-table | **accepted OK if plan freezes** | `08_manage/Goal.md:50–55` — need explicit “00 schedules; 08 pure function” |
| S2-3 | WS enqueue-only in 00 harvest vs 10 WS plumbing | **accepted OK with test** | `00_app/Goal.md:125` + `10_infra/Goal.md:115–117` — need joint test “WS event never reaches submit” |
| S2-4 | “NO PLAN” not invented by app | **accepted good** | `00_app/Goal.md:78`, `04_scenario/Goal.md:147–148` — must test UI path |
| S2-5 | Grade C semantics: 03 says no scenario; 06 says deny entry | **accepted consistent** | `03_strategy/Goal.md:150`, `06_risk/Goal.md:56` — double belt OK; document which layer is authoritative for “0” |

### S3 — process / doc hygiene

| ID | Finding | Class | Evidence |
|---|---|---|---|
| S3-1 | 00 has no `research.md` / `plan.md` yet; only Goal | **accepted** | `00_app/` listing = Goal only |
| S3-2 | Phase 0 checklist omits runtime/loop contracts | **accepted** | `PLAN.md:191–201` — add 00 contract artifact as Phase 0 item without moving code earlier |
| S3-3 | README still says 01 “순수 심볼 관측” without detection feed | **accepted minor drift** | `README.md:20` vs `PLAN.md:124` / `01_observe/Goal.md` |

### Explicitly rejected claims (would-be false findings)

| Claim | Class | Why rejected |
|---|---|---|
| “Goals invent LIVE/MAINNET execution flags” | **rejected** | Explicit bans throughout |
| “Paper using mainnet public prices is mainnet leak” | **rejected** | Matches project policy; order host separate |
| “Must implement 00 first to avoid placeholders” | **rejected** | Contradicts PLAN last-assembly; early 00 **creates** placeholders |
| “1h heartbeat fully solves supervisor death” | **rejected** | Live code/docs disagree; Goal overclaims |

### Uncertain (needs later code or 대표님 decision)

| ID | Item | Why uncertain |
|---|---|---|
| U1 | Exact periods (scan 60s? watch 5s?) | Goal only “감각”; Stage-2 numbers OK if contracts bind **relative** freshness |
| U2 | Threads vs asyncio | `00_app/Goal.md:43` “threads / asyncio 감독” — pick one in plan |
| U3 | External process watchdog host (launchd vs manual) | Not specified; 대표님 env |
| U4 | Shared vs isolated `data/` between live and V3 during paper shadow | Affects learning contamination |

---

## Focus refutations (short)

### 1) Loop ownership
**Claim in docs:** 00 orchestrates; owns no business data.  
**Refute partial:** Ownership of **schedule** is clear; ownership of **mutations** is not. Concurrent loops without a write-authority matrix + lock protocol re-creates lost-update bugs live already fixed in `queue.py` flock.  
**Required:** RACI table loop × store × lock (clause set L below).

### 2) Failure semantics
**Claim:** fail-soft loops + fail-closed risk/kill.  
**Refute:** No composition rules (e.g. kill-file unreadable → entry fail-CLOSED even if loop “soft”; observe partial → watch may hold but not invent fire).  
**Required:** Failure matrix F.

### 3) Timing / backpressure
**Claim:** independent loop periods.  
**Refute:** Independent open-loop periods without queue bounds / lag budget are not a control system under load.  
**Required:** Backpressure B (max queue, drop/coalesce policy, stale-mark abort for fire).

### 4) Idempotency
**Claim:** 07 handles duplicate submit.  
**Refute:** Insufficient alone for crash between local state transition and broker ack; 00/05 must define decision_id lifecycle.  
**Required:** Idempotency I.

### 5) Singleton
**Claim:** flock singleton.  
**Refute dual-owner:** 00 vs 10 both claim boot acquire.  
**Required:** single owner (recommend **10 provides primitive; 00 calls exactly once at process entry**).

### 6) Supervisor self-death
**Claim:** ThreadSupervisor + 1h heartbeat closes gap.  
**Refute:** Heartbeat is liveness *ping*, not *control-plane* recovery; 1h gap is large for high-leverage manage loop. Live still documents residual.  
**Required:** external or dual watchdog with ≤ manage-period multiple (e.g. 2–5 min probe), not 1h alone.

### 7) Shadow-only + public-mainnet-data
**Claim:** paper marks from public mainnet; orders testnet/paper only.  
**Mostly holds** if 07 host allowlist + process flag + no signed mainnet.  
**Gap:** 00 boot must enforce mode + `CRYPTO_BOT_PROCESS` + no second order process.

### 8) Cutover / migration
**Claim:** keep live until explicit cutover; dual order 0.  
**Refute incomplete:** no runbook for lock path SSOT, data dir isolation, entrypoint flip atomicity, drain open scenarios/positions.  
**Required:** Cutover C checklist.

---

## Concrete clauses for `00_app/research.md`

> Research = evidence + decisions; not implementation.

### R0 Scope decision (must open with)
- **D0:** 00 **code** is Phase 5-B last assembly. This research does **not** authorize early loop implementation with stubs.
- **D1:** This research **does** freeze runtime contracts that 01–10 must satisfy so assembly needs **zero** placeholders.

### R1 Loop inventory (evidence from Goal)
Document as fact table from `00_app/Goal.md:40–59`:
| Loop | Downstream | Period class | Mutates |
| scan | 01→02→03→04 | minutes | scenario_queue (via 04 API) |
| scenario_watch | 04+05 | seconds | scenario state, OrderRequest path |
| position | 08 | ~5s | via 06/07 only |
| reconcile | 07↔10 | minutes | position_state, orders |
| admin/export | display | minutes–hours | **display JSON only** |

### R2 Harvest vs live residual
- Compare Goal harvest (`00_app/Goal.md:121–127`) to live `ThreadSupervisor` residual (`bot_app/loops.py:824+`) and whitepaper external-watchdog recommendation.
- **Decision:** keep thin loops (anti event-bus, `PLAN.md:388`); upgrade **liveness** design beyond 1h heartbeat.

### R3 Cross-layer contracts to import (not re-own)
- 01 freshness budgets → bind to watch/manage skip rules  
- 04 “scan fail ≠ NO PLAN”  
- 05/07 idempotency keys  
- 10 store damage fail directions (`10_infra/Goal.md:102–109`)  
- 06 kill asymmetry  

### R4 Explicit non-goals
- No strategy/risk math in 00  
- No broker.submit from 00  
- No WS→order fast path  

### R5 Open questions for 대표님
- External watchdog host  
- Paper shadow data dir isolation vs live  
- Period numbers vs relative freshness only  

---

## Concrete clauses + tests for `00_app/plan.md`

> Plan = checklist that Phase 5-B implements; tests may be written earlier as **contract tests** with fakes (not production stubs inside 00 that ship dual paths).

### L — Loop ownership matrix (must-have table)

| Store / resource | scan | scenario_watch | position | reconcile | admin |
|---|---|---|---|---|---|
| scenario_queue | W (enqueue API) | W (state transition API) | R | R | R |
| position_state | R | R | W via 08→06→07 | W sync | R |
| kill_switch | R | R (entry path) | R | R | R |
| orders/idempotency | — | W create key | W reduce-only keys | W reconcile | — |
| dashboard JSON | — | — | — | — | **W only** |

**Locks:** all multi-process/thread writers use 10’s flock/atomic replace; 00 never raw-writes JSON.

**Tests (contract):**
- `test_loop_write_authority`: fake stores assert illegal writer raises / no-ops  
- `test_queue_lost_update`: concurrent enqueue+fire under lock preserves both intents (mirror live queue flock)

### F — Failure matrix

| Error | scan | watch | position | reconcile |
|---|---|---|---|---|
| observe partial/stale | continue, no fake detections | **no new fire** if mark stale > budget | manage with stale flag / hold aggressive adds | REST backstop |
| 04 build throws | log+alert; **do not clear** active queue | n/a | n/a | n/a |
| kill file corrupt | entry path fail-CLOSED | deny new entry | reduce_only fail-OPEN | n/a |
| broker timeout | n/a | no retry storm; idempotent retry policy from 07 | same | backoff |
| unhandled exception in loop body | catch, alert, continue loop (fail-soft) | same | same | same |
| unhandled in supervisor | external watchdog alert | — | — | — |

**Tests:**
- `test_scan_exception_does_not_wipe_queue`  
- `test_stale_mark_blocks_fire`  
- `test_kill_corrupt_blocks_entry_allows_reduce_only`  

### B — Timing / backpressure

Clauses:
1. Each loop has `interval` + `max_jitter` + `max_run_time` (overrun → skip next or alert).  
2. `scenario_queue` max depth N (core6-sized; reject/log enqueue over cap).  
3. Fire requires `mark_as_of` age ≤ style budget (import 01).  
4. If scan lag > k×interval, watch enters **degraded**: no new entries, manage+reconcile only.  

**Tests:**
- `test_queue_cap`  
- `test_degraded_mode_on_scan_lag`  
- `test_fire_aborts_on_stale_mark`  

### I — Idempotency

Clauses:
1. 00 never generates broker orders; it ensures 05 attaches `idempotency_key` / `decision_id` once per (scenario_id, leg_role, attempt).  
2. Loop tick ids: re-entrant watch after crash must not create second decision_id for same leg in terminal states.  
3. Reconcile is source of truth for broker; local optimistic flags cleared only on ack.  

**Tests:**
- `test_duplicate_watch_tick_single_decision`  
- `test_restart_mid_submit_no_double_fill` (07 mock)  

### S — Singleton

Clauses:
1. **Primitive** in `10_infra` (`acquire_or_exit`, flock, exit 2).  
2. **Call site** only in `00_app` process entry (and tests with temp lock path).  
3. Same default lock path as live **or** explicitly isolated path when V3 paper-shadow coexists — documented; never two writers on one ledger.  

**Tests:**
- `test_second_process_exits_2`  
- `test_lock_released_on_clean_shutdown`  

### W — Supervisor / self-death

Clauses:
1. ThreadSupervisor registers: scan, scenario_watch, position, reconcile, safety (align names with Goal).  
2. Crash-loop guard (rolling window, max restarts) — harvest from live, re-home in plan.  
3. **Backstop A:** independent heartbeat thread **not** started by supervisor’s same factory failure domain where practical.  
4. **Backstop B (required for cutover):** external process check (file mtime / HTTP health / pid) interval ≤ 5 min (not 1h-only).  
5. Death → telegram/alert; no auto mainnet anything.  

**Tests:**
- `test_supervisor_restarts_dead_worker`  
- `test_supervisor_gives_up_after_N`  
- `test_health_endpoint_or_heartbeat_file_updates`  
- Document external watchdog as ops test (manual/script), not optional forever  

### M — Shadow / mainnet data boundary

Clauses:
1. Boot: mode ∈ {paper, binance_virtual} only.  
2. Order adapters: host allowlist; mainnet order host → raise before sign (`07`).  
3. Market data may use public mainnet GET (`01`).  
4. `CRYPTO_BOT_PROCESS=1` only in real bot process; offline scripts cannot write trade ledgers (`PLAN.md:315`).  
5. Export/admin: read-only trading state; atomic write own JSON only (`00_app/Goal.md:126`).  
6. WS user-data: testnet/read-only; enqueue-only into 04/05 path (`00_app/Goal.md:125`).  

**Tests:**
- `test_boot_rejects_unknown_mode`  
- `test_submit_mainnet_url_raises` (07; 00 integration smoke)  
- `test_ws_event_does_not_call_submit`  
- `test_non_bot_process_cannot_write_trade_log`  
- `test_dashboard_export_no_order_side_effects`  

### C — Cutover / migration (Phase 6; plan section now)

Clauses:
1. V3 paper path may run **only** with exclusive singleton **or** isolated data root.  
2. Cutover day: stop live → verify no lock holder → start V3 → health → single order path smoke.  
3. Rollback: stop V3 process + git revert entrypoint; **no** dual ENABLED flags (`PLAN.md:74–77`).  
4. Open scenarios/positions drain policy documented.  
5. Learning venue remains paper until Stage-2 decision (`09_learn/Goal.md:59`).  

**Tests / ops checks:**
- Checklist dry-run document  
- `test_entrypoint_imports_only_auto_trade_stack` after cutover  
- Grep gate: no second `submit` seam  

### A — Assembly-last implementation slices (Phase 5-B only)

1. Process entry + singleton call  
2. Wire real 01–10 public APIs (no stubs if Phase gate unmet → **blocked**, not placeholder)  
3. Loops + supervisor  
4. health()  
5. admin/export  
6. Paper boot smoke  

**Exit criterion:** `00_app/Goal.md:105–111` all checked with pytest evidence; zero `NotImplemented` in order path.

---

## Phase 0 addition (suggested PLAN checkbox — coordinator may apply)

- [ ] **00 runtime contract** — `00_app/research.md` + `00_app/plan.md` with L/F/B/I/S/W/M/C clauses above (docs only; no early assembly code)

Does **not** move 00 implementation before Phase 5-B.

---

## Recommendation

| Action | Priority |
|---|---|
| Author `00_app/research.md` + `plan.md` from clauses L–C | **Now** (Phase 0) |
| Implement 01 SignalDetection ↔ 03 combo contracts | Phase 1 (existing) |
| **Do not** implement full 00 loops with stubs | **Hard no** |
| Upgrade supervisor backstop beyond 1h-only in plan | Before Phase 5-B code |
| Write cutover runbook (lock, data dir, drain) | Before Phase 6 |
| Fix README 01 line drift | S3 |

**S0 residual for cutover dual-process:** accepted risk until runbook + exclusive lock proven — treat as hard gate on Phase 6, not a reason to start 00 code early.

---

## Review channels used

- Self adversarial read of all Goals + PLAN  
- Live residual cross-check: `bot_app/loops.py`, queue flock, whitepaper infra  
- No `/deep-review` harness, no code mutation, no pytest (plan-only)  

## S0 unresolved?

- **No design-text S0** inventing mainnet orders / kill bypass / lookahead.  
- **Cutover dual-order** remains **open S0-adjacent** until Phase 6 runbook + exclusive process proof.

## Recommendation to coordinator

`apply_docs_now` for 00 research/plan clauses; `defer_code` for 00 implementation until Phase 5-B; `block_start_00_code_early`.
