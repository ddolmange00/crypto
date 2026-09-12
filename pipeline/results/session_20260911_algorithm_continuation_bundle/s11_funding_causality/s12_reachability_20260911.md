# S12 funding causality reachability ? bounded handoff, 2026-09-11

**Result: the reported future-source S0 path is excluded for the declared frozen S12 historical producer under `eventtime_assumed`. The underlying S11 consumer defect remains real; this is not a fix or a general safety verdict.**

The fixed window is 2026-09-02 15:00 UTC through 2026-09-09 15:00 UTC (seven KST days). All **120,972 planned timestamps ? five symbols = 604,860** pure premium-index selections passed, plus **210** settlement-minus-1ms/exact-settlement checks. The returned rate was asserted equal to the selected underlying funding row at every timestamp. No causal assertion, input integrity check, or forbidden-operation guard failed in the corrected execution.

| Symbol | Planned timestamps | Max wire source minus decision (ms) | Max underlying funding minus decision (ms) |
|---|---:|---:|---:|
| BNBUSDT | 120,972 | -1 | 0 |
| BTCUSDT | 120,972 | -1 | 0 |
| ETHUSDT | 120,972 | -1 | 0 |
| SOLUSDT | 120,972 | -1 | 0 |
| XRPUSDT | 120,972 | -1 | 0 |

The axis contains 120,961 five-second grid instants and 11 additional off-grid instants among 21 actual funding settlements. Its compact-JSON coordinate hash matches the sealed geometry. Each symbol has 186 archive funding rows and 500 captured rows, merged by the frozen loader into 500 rows with overlap agreement. All selected funding/mark input objects, manifests and capture bodies matched their recorded hashes; inspected immutable bytes were rechecked unchanged after execution.

Frozen identity: both full source trees match their source-map entries exactly (**A 329 files; B 329 files**). The sole A/B source difference is `entry/execution_policy.py`. The 18 causality/wiring files inspected per arm are byte-identical between A/B; all five defect-source hashes from `initial_probe.json` remain present. Declaration matches the sealed declaration; runner, source map, validation and geometry hashes match. Recorded child metadata identifies arm A/index 3 with the declared datasets, no strategy bundle, 1m step, 58,499 warmup bars and 120,972 planned ticks. It is an observation, not proof of arm B execution or loaded process memory.

Proof chain (paths below refer to the frozen arm B `00_auto_trade/src/auto_trade`; inspected files are identical in A):

1. `replay/transport.py:1274` selects underlying funding time **F <= R**, the virtual fetch time, with PIT bisect; `:890` wires that row's rate and the latest closed mark closeTime **E < R** (`:1224`, closeTime+1 availability). `:554` uses the actual datetime-to-ms conversion exercised by the probe.
2. `observe/sources/binance_rest.py:691` assigns premium `time` to funding; `observe/sources/binance_streams.py:1437` retains REST funding. `app/bootstrap.py:898`, `:1279`, `:1314` bind the injected clock/source and leave the live stream collector unbuilt.
3. `app/scan.py:1807` preserves the funding event clock and records **K = clock.now**, separate from the coherent watermark. `replay/clock.py:107` prevents time reversal; `replay/driver.py:899`, `:933`, `:1116` share and advance that virtual clock. Thus **R <= K**.
4. `infra/flow_observations.py:319` filters **K <= D (reader as_of)** before 8h grouping. Thus every admitted row satisfies **F <= D** and **E < D**, even when D is an older coherent watermark. Rounding into an older 8h bucket cannot manufacture E>D in this producer. The loose consumer checks still admit the lead's crafted +0.5s source from another producer.

Exception resolved: the prepared script's first run stopped at original line 190 before the timestamp sweep. It hashed newline-delimited integers, whereas the sealed geometry explicitly specifies compact JSON integer-array hashing. Only the allowed evidence script's serialization was corrected; a returned-rate equality assertion was also added. Axis values, frozen source and inputs were unchanged. Original script SHA256: `cd1e344614c424c452dfd13a441863e40175e42588843c64d9461a6a069fc47e`. Corrected run exited **0**. Detailed exception record is in the result JSON.

Verification command: `python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/s12_reachability_20260911.py`. Full arm-map check additionally hashed every frozen `.py` and asserted exact map equality and the sole declared treatment difference; result: [arm map](s12_reachability_20260911_arm_map.json).

**Exact limitation:** this is static wiring plus AST-extracted pure functions over immutable historical inputs and all declared planned-axis timestamps, **not proof from the running database, executed ticks, process memory, actual factor firing or orders**. Runtime stores/classes were never constructed. Dynamic TTL/deadline ticks are not enumerated; the monotonic-clock/PIT inequality is the static argument for them, not executed dynamic-axis coverage. Market receipts were actually captured on 2026-09-11 (~04:50 UTC), after the historical window. `eventtime_assumed` is the run's reconstruction assumption, **not evidence of physical availability at those historical instants**. Tape/depth and other correctness/economic paths were not inspected.

**Handoff:** S12 fixed A/B was reported OS-running by the lead/user (wrapper 41884?17256; arm A 44228?33404); this continuation did not recheck, stop or restart any process. **Economic A/B result remains pending and is not inferred from this proof.** Current funding fix and QA remain the lead's work. No new work is proposed. No MAIN/source, input, credential, environment, bot, service or DB changes were made; writes were confined to `s11_funding_causality/s12_reachability_*`. The probe's forbidden-operation attempts list is empty. Skills used: safe-probe and fp-check; this is a bounded reachability countercheck, not an independent multi-model fix review.

SHA256 evidence:

- Source map: `f4fa0e74d209d7a8d69d0ddb3762bcd21078347c48b06b173074bd85067d3f2f`
- Runner: `89eeb50f8b5e8c08183c53f3091e5d4582c9f7d9255c684db837004b2d90b571`
- Planned axis: `b8d0c154ef6b2ee1abce1a7981f20a5fd68f518a7cba478eadb6f123180c070d`
- Corrected probe: `88a053201baaa8687ef64fff05fa9a3b5dddc0aa0c288ba3f45e1683b447d6e5`
- Pure result JSON: `e4371cdcb7f940865d925c981ff459cb6850bcdb9032cc3de5575bf7900564c8`

[Pure result and per-source/input hashes](s12_reachability_20260911.json) ? [Probe](s12_reachability_20260911.py)
