# Historical daily-equity midnight fix — 2026-09-11

**Completed bounded implementation; source/test frozen.** Exact UTC09-02T15:00→09-09T15:00 now retains all7 full KST days and the first day PnL. End before midnight cannot include that future midnight. This repairs reporting time boundaries; it does not claim a historical policy win.

## Cause and minimal fix

`reconstruct_daily_equity` and `_kst_midnights` consume actual aware instants. The calendar SSOT `universe._kst_midnight_coordinates` consumes advance coordinates (midnight−1ms). Passing instant milliseconds directly omitted the first midnight and could admit a future endpoint.

Only `_kst_midnights` executable AST changed in `00_auto_trade/src/auto_trade/replay/report.py`. Integer timedelta floor maps bounds into a candidate coordinate range without float timestamp rounding; the existing universe calendar enumerates candidates, and exact `start <= instant <= end` filtering excludes fractional-millisecond boundaries outside the actual interval. Calendar arithmetic is not duplicated. UTC/KST equivalent inputs use the same instants. No universe/driver changes.

Only `tests/auto_trade/replay/test_report.py` adds tests:50 UTC/KST×±1us/±1ms/exact endpoint cases (including zero-duration exact boundaries),6 first-day positive/zero/negative PnL plus complete idle days,4 future fee/funding endpoint cases,1 first-partial-day baseline case. Existing82 test function bodies preserved. Float serialization precision and PIT/funding/mark/cash reducers unchanged.

## Executed evidence

- Current original source red: **48 failed,13 passed**,194 deselected. This is61 new boundary cases; raw log/JUnit preserved.
- Minimal fix green: **255 passed in283.54s**, zero skip/failure/error. Entire `test_report.py`, `test_experiment.py`, **`test_driver.py`** (actual universe/event-axis regression location) executed. No stale expected tests required correction. Source/test assertions were not weakened.
- Exact commands, cwd, TEMP basetemp and child-only PYTHONPATH/PYTHONDONTWRITEBYTECODE are in `_red.json` / `_green.json`. Runtime/operational DB/network calls were not used; tests use their TEMP fixtures.
- Tracked6 files remained byte-identical during each test invocation. Before→after change is intentionally present in report.py/test_report.py; universe.py/experiment.py/test_experiment.py/test_driver.py remained unchanged. This is not an engine-wide unchanged claim.
- `_before.zip` / `_after.zip`, SHA maps, `_delta.patch`, JUnit and raw logs preserve implementation evidence. `_scope.json` records original test preimage verification and the corrected discovery of test_driver.py (no standalone test_universe.py exists in this replay test directory).
- Independent Einstein QA (agent01a08ece...) raw evidence was read:9680 independent date-oracle cases,884 old-source mismatches, four economic planes first-day−100 preserved with baseline10000/7days versus old9900/6days; bankruptcy/partial/PIT/future event and knowledge checks passed. It used the frozen report SHA below. Independent QA is additive to author testing; its own evidence remains untouched.
- git diff --check: exit0 (existing LF/CRLF notices only). Prior funding/coverage artifact hashes matched. No frozen arms or prior evidence modified.

## Frozen paths

- `00_auto_trade/src/auto_trade/replay/report.py`: `082f0869ccc569af3351ac985dd8a706937bcef965d42f86832b95cbfb1bfc7d`
- `tests/auto_trade/replay/test_report.py`: `4f04ceed2314d25bdc48ae457f5ff84bec22749adeca7a2320ee4cbd612054a5`

No source writes after freeze notification. Lead owns full-engine/consumer integration and historical comparison. Only these2 files and `s12_ab/historical_midnight_fix_20260911*` were written; no env/install/commit/runtime changes.
