---
type: session_result
status: complete
updated: 2026-07-16
role: independent_grok_adversarial_audit
mode: read-only
slice: L2_naked_poc_magnet_scalp
tags: [audit, naked_poc, lifecycle, levels, strategy, scenario, migration]
---

# Adversarial audit — Flow V3 L2 naked POC magnet (lifecycle)

**Task / dispatch:** `task_bce7303f3935` / `ctx_584608acf1d8`  
**Mode:** read-only (no code edits)

## Inspected scope

| Layer | Path |
|---|---|
| Levels lifecycle SSOT | `00_auto_trade/src/auto_trade/levels/naked_poc.py` |
| Book wiring | `levels/book.py:162–183`, `levels/models.py` naked_pocs, `levels/config.py` |
| Strategy detector | `strategy/families/naked_poc.py` |
| Scenario blueprint | `scenario/blueprints/naked_poc.py` |
| Defaults / registry | `strategy/defaults.py:148–169` |
| Migration | `strategy/migration_manifest.py` L2 + `NakedPOCRevisit` REWRITTEN |
| Tests | `tests/auto_trade/levels/test_naked_poc.py`, `tests/auto_trade/strategy/test_naked_poc.py` |

**Focused tests:** levels + strategy naked POC + migration → **17 passed**.  
**Probes:** form→UNTOUCHED; gap→UNKNOWN; age≥max→EXPIRED; detector skips TOUCHED/UNKNOWN/EXPIRED.

---

## Lifecycle map (as implemented)

```text
closed H1 candles (watermark-bounded)
        │
        ▼
_complete_utc_sessions  ── only full 24×1h UTC days ──► no profile if partial
        │
        ▼
build_volume_profile @ session_close  ── POC mid + bin half-width band
        │
        ▼
observe future H1 after session_close ── wick overlap band?
        │
        ├─ first_touch found ──────────────► TOUCHED (+ first_touch_at)
        ├─ future H1 non-contiguous ───────► UNKNOWN (cannot claim naked)
        ├─ age_sessions >= max_age ────────► EXPIRED
        └─ else ───────────────────────────► UNTOUCHED
        │
        ▼ (LevelBook.naked_pocs)
detector: only UNTOUCHED + config fingerprint match
        │  closed M15 reversal + ATR distance band
        ▼
MicroAnchors: NAKED_POC (target) + BAND (entry body) + PRIOR_STOP (extreme)
        │
        ▼
blueprint: entry/target/invalidation geometry + magnet path to exact POC
```

---

## Priority snapshot

| Sev | Topic | Verdict |
|---|---|---|
| **✅** | Complete-session-only formation | Partial day never forms (`:100–117`, test) |
| **✅** | Closed-bar watermark discipline | `validate_closed_candles`; reject candle beyond watermark |
| **✅** | Profile identity stable across touch | `profile_id` + band stable (`test_completed_utc_profile_identity...`) |
| **✅** | Naked claim fail-closed on data gaps | `UNKNOWN` when future H1 not contiguous |
| **✅** | Detector only UNTOUCHED | TOUCHED/UNKNOWN/EXPIRED → no evidence (probe + test) |
| **✅** | Long/short magnet geometry | Entry/target/invalidation non-overlap tests |
| **✅** | MIGRATED / REWRITTEN for L2 | Justified for slice stack |
| **S1** | Target micro-anchor TTL ~15m | POC may still be naked; scenario expires early |
| **S2** | Touch = any wick overlap, not close | Intentional? Document |
| **S2** | `age_sessions` is wall-day //86400 | Not count of complete sessions |
| **S2** | No strategy test for UNKNOWN/EXPIRED | Levels cover gap; strategy only TOUCHED |
| **S3** | Target role RESISTANCE when long | Magnet-above semantics, naming friction |

**No accepted S0 lookahead** in session profile formation (complete UTC day only; touch after `session_close`).  
**No order/mainnet path** in this slice.

---

## Axis findings

### 1) Formation epoch (lifecycle start) — **OK**

| Rule | Code | Test |
|---|---|---|
| 24 hourly bars, UTC day aligned | `_complete_utc_sessions` `naked_poc.py:100–117` | partial day → `()` |
| Session close = formation | `formed_at == session_close` (`:79`, `:206`) | identity test |
| Profile only if `session_close ≤ watermark` | `:160–161` | watermark reject test |
| POC band = mid ± half_bin | `:170–171` | identity stability |

**Reject:** “Forming/incomplete UTC day can create naked POC.”

### 2) Touch lifecycle — **OK with S2 semantic note**

```178:185:00_auto_trade/src/auto_trade/levels/naked_poc.py
        first_touch = next(
            (
                bar.close_time.astimezone(timezone.utc)
                for bar in future
                if bar.low <= band.high and bar.high >= band.low
            ),
            None,
        )
```

- First **H1** bar after formation whose range overlaps POC band.  
- State machine: TOUCHED requires `first_touch_at`; non-TOUCHED forbids it (`:87–90`).  
- Identity of `profile_id` / `poc_band` unchanged after touch (test).

**Accepted S2:** Touch is **wick/range** overlap, not close-in-band. Scalp magnet may want close-based “acceptance”; document or parameterize.

### 3) UNKNOWN / EXPIRED (fail-closed naked claim) — **OK**

| State | Condition | Detector |
|---|---|---|
| UNKNOWN | future H1 gap/misalign vs watermark (`:186–193`) | skipped (`:77–78`) |
| EXPIRED | `age_sessions >= max_age_sessions` (`:194–195`) | skipped |
| UNTOUCHED | contiguous + young + no touch | eligible |

Probe: `max_age_sessions=10` with age 10 → EXPIRED; max 11 → UNTOUCHED.  
Gap test: `test_gap_after_profile_makes_naked_state_unknown`.

**Reject:** “Missing post-session data still advertised as UNTOUCHED.”

**Accepted S2:** `age_sessions = (watermark - session_close) // 86400` (`:189`) is **calendar-day span**, not number of complete UTC sessions observed. Gaps inflate age into EXPIRED faster (conservative) or mis-count vs “N sessions naked.” Prefer session-index age if product wants session count.

### 4) Book / config coupling — **OK**

- `build_level_book` feeds H1 series + watermark + `naked_poc_max_age_sessions` (`book.py:162–169`).  
- Detector requires `fact.profile_config_fingerprint == level_book.config_fingerprint` (`naked_poc.py:79–80`) — fail-closed on profile config drift.  
- LevelBook uniqueness / watermark checks on facts (`levels/models.py:185–194`).

### 5) Strategy evidence lifecycle — **OK with S1 TTL**

| Step | Behavior |
|---|---|
| Regime | RANGE / TRANSITION only (`:57–58`) |
| Trigger | Last closed M15 + wick reversal (`:34–42`, `:73`) |
| Distance | ATR band min/max fail-closed if min≥max (`:68–71`) |
| Side | Below band → LONG to magnet above; above → SHORT |
| Anchors | Target = `profile_id`; entry/inval include trigger close_time |

**Accepted S1:** Target/entry/inval `expires_at = evaluated_at + 15 minutes` (`:99`, `:114`, `:141`).  
Naked POC fact can remain UNTOUCHED for **days**, but scenario expires in 15m. That may be intentional for scalp window, but then **lifecycle of “naked” and lifecycle of “tradeable magnet setup” diverge** without re-arm path in this slice.

**Exact amendment:** Either (a) set target expires_at from `min(evaluated_at+window, fact-related horizon)` with explicit re-detect each bar (document re-arm), or (b) store `poc_valid_until` from levels and cap scenario by both reversal window and naked remaining life. Add test: after 16 minutes opinion/scenario expiry while fact still UNTOUCHED.

### 6) Scenario geometry lifecycle — **OK**

- Requires all three micro kinds (`AnchorContract` all_of NAKED_POC+BAND+PRIOR_STOP).  
- Long: entry high &lt; target low; stop &lt; entry low.  
- Short mirror.  
- Target anchor_id = exact `profile_id`.  
- Tests materialize long/short non-overlap.

**Reject:** “Blueprint invents POC coordinates.”

### 7) Lookahead / closed-bar — **OK**

- Session profile at `session_close` only after full day.  
- Touch only on bars with `open_time >= session_close`.  
- M15 trigger is snapshot last closed bar (observe closed-candle contract).  
- Strategy defaults require H1≥264, M15≥15 (`defaults.py:158–159`) for multi-session history.

### 8) MIGRATED / REWRITTEN — **justified**

| Label | Manifest | Why OK |
|---|---|---|
| `L2_naked_poc_magnet_scalp` MIGRATED | migration_manifest L2 entry | levels SSOT + detector + blueprint + defaults + tests |
| `NakedPOCRevisit` REWRITTEN | same set as FVG/Trendline | not live TradeSignal revisit path; fact lifecycle + multi-micro-anchor |

**Not** global cutover-ready.

---

## Ranked findings (S0–S3)

### Accepted

| ID | Sev | Finding | file:line | Exact amendment | Test |
|---|---|---|---|---|---|
| A1 | **S1** | Setup/scenario TTL (15m) ≪ naked-POC lifetime; no explicit re-arm contract | `strategy/families/naked_poc.py:99,114,141` | Document re-detect-each-bar OR dual expiry (reversal window + naked horizon); facts field `naked_remaining` | expiry while UNTOUCHED still true |
| A2 | **S2** | Touch = range overlap not close-accept | `levels/naked_poc.py:178–184` | Doc “wick-touch invalidates naked”; optional `touch_mode=wick\|close` | close-only stays UNTOUCHED when only wick tags band |
| A3 | **S2** | `age_sessions` wall-day quotient | `levels/naked_poc.py:189` | Rename `age_calendar_days` or count completed UTC sessions | age under gapped hours |
| A4 | **S2** | Strategy tests omit UNKNOWN/EXPIRED skip | `test_naked_poc.py` strategy | Extend `test_touched_or...` to UNKNOWN/EXPIRED | detector None |
| A5 | **S3** | Long target role=RESISTANCE | `strategy/families/naked_poc.py:84` | Comment: magnet-above role, not short bias | — |
| A6 | **info OK** | Full lifecycle form→naked→touch/unknown/expired + magnet geometry + REWRITTEN | see map | keep | 17 passed + probes |

### Rejected

| Claim | Why |
|---|---|
| Incomplete UTC day creates POC | `_complete_utc_sessions` drops partials |
| Naked claimed across H1 gaps | UNKNOWN + detector skip |
| Touched POC still magnets | state filter + test |
| Profile id changes on first touch | stable identity test |
| Lookahead into forming session | formed_at=session_close only after 24 bars |
| Blueprint freehands POC price | uses MicroAnchor from fact.profile_id band |
| L2 MIGRATED unjustified | stack complete for slice |

### Uncertain

| ID | Item |
|---|---|
| U1 | Whether magnet-toward-POC (not bounce-at-POC) matches product “revisit” naming vs legacy `NakedPOCRevisit` |
| U2 | Economic edge / distance ATR priors | Stage-2 / 09 |
| U3 | Multi-POC nearest-only selection fairness when two UNTOUCHED nearby |

---

## Disposition

| Question | Answer |
|---|---|
| Lifecycle complete & causal? | **Yes** for levels state machine |
| Fail-closed naked claim? | **Yes** (UNKNOWN/EXPIRED/TOUCHED) |
| Strategy respects lifecycle? | **Yes** (UNTOUCHED only) |
| Scenario exact POC target? | **Yes** |
| Main residual | **S1** short scenario TTL vs long naked life |
| MIGRATED/REWRITTEN | **Justified for L2 slice** |

---

## Suggested follow-ups (not implemented)

1. Dual-horizon expiry / re-arm docs + test (A1).  
2. Touch semantics doc or close-mode (A2).  
3. Age definition rename or session-count (A3).  
4. Strategy tests for UNKNOWN/EXPIRED (A4).

**Files changed:** this report only.  
**Code edits:** none.
