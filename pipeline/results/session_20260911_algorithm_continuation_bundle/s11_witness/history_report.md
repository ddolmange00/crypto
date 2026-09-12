# S11 history consumer handoff — source frozen

Owned files only: report.py, test_report.py, daily_self_review.py, test_daily_self_review.py.
Previous cash-path and other owner changes are preserved against history_baseline.zip; exact delta is history_delta.patch.
No store source, other source, operating DB, network, bot, collector, dependency, or replay run was changed/executed.
Skills applied: safe-probe (TEMP persisted fixtures), root-cause-trace (reader contract and baseline counterexamples).

## Implemented contract

- Replay _read_observations shares the store _observation_visibility seal predicate. It detects legacy absent clocks versus new nullable clocks, rejects partial schemas, and excludes written/unsealed rows. Unknown legacy physical clocks fall back to captured_at without inventing timestamps.
- Every sealed frame revision remains in the series ordered symbol/observed_at/captured_at/seq. Knowledge stamps are max(captured_at, written_at, visible_at). _value_at skips future knowledge before reverse ranking; no pre-collapse of future revisions.
- NULL, nonpositive, nonfinite and malformed historical marks are None tombstones; empty/NULL regimes likewise supersede older values. Missing current marks do not revive older known marks for market return or KST midnight equity.
- Daily market_view and data_quality share a local history-window reader using the same store seal predicate. Observed window is [start,end); captured/written/visible knowledge must be strictly < end. Rows exactly at end belong outside that completed census. This differs intentionally from replay point valuation, which uses <= cutoff.
- Existing snapshots and all census counts remain actual visible frame-revision row counts. New count_unit=observation_frame_revision_rows, unique_observations=distinct(symbol,observed_at), extra_revisions=rows-unique, knowledge_cutoff=strictly_before_window_end make the denominator explicit. Ratios still use rows, not deduplicated coordinates.
- Historical replay fixture now explicitly injects synthetic DAY as its virtual knowledge clock; the store still clamps the seal to captured/observed times. No production clock changed.

## Verification

Final owned suites: **131 passed in 7.35s**, exit 0; no failures/skips. Actual command:

```text
C:\Users\ddolm\AppData\Local\Programs\Python\Python312\python.exe -m pytest tests/auto_trade/replay/test_report.py tests/test_daily_self_review.py -ra -p no:cacheprovider --basetemp=C:\Users\ddolm\AppData\Local\Temp\crypto-s11-history-nfogoilr\pytest --junitxml=C:\Users\ddolm\orca\crypto\pipeline\results\session_20260911_algorithm_continuation_bundle\s11_witness\history_final_tests.xml
```

history_final_tests.log/XML and history_final_verification.json preserve command, TEMP root, elapsed and hashes.
All four owned files plus the observation store dependency stayed identical before/after the final test.
Earlier history_tests.xml was 129 passed before two additional equity/partial-schema tests; it is superseded, not additive.

Baseline causal check: history_baseline_red.py loads ONLY the original four affected consumer functions from the preserved baseline ZIP IN MEMORY into the current test environment. The 16 new history/census tests all failed, 115 deselected; raw failures and XML retained. This is a baseline counterexample run, not a whole historical source regression.

Tests cover same-watermark/seq and captured ranking, late physical write, unsealed hiding/restart seal, prior/later cutoffs, NULL and invalid supersession, no midnight equity fill, legacy missing/nullable clocks, partial schema rejection, strict end boundaries for observed/captured/written/visible times, and row-vs-coordinate census units. Fixtures are TEMP SQLite, not historical policy efficacy evidence.

## Remaining / integration

Unresolved findings within owned scope: none found. No performance, promotion, full-engine regression, independent-review pass, or operating migration claim. Lead owns the planned frozen-source full regression and independent review absorption. Shared private _observation_visibility is intentionally reused; no parallel storage implementation or new helper API requested.

## Frozen SHA-256

- `00_auto_trade/src/auto_trade/replay/report.py`: `9d313219af1257f9f22d74f8f3a8cd74e0176e99d3683d6d7730cc78c0dc0d68`
- `tests/auto_trade/replay/test_report.py`: `178003b6aaa31fed5cbbfe33fea7356378388b38b34c7081faff81025afd16c9`
- `scripts/analysis/daily_self_review.py`: `6a67961d9f03f0bbbc8ec648f68c7285493b1eae48b3d933c890025932980ff8`
- `tests/test_daily_self_review.py`: `7b5d41781cacc841250d2ff6c6efdfdd470b90368d84a1a5fc953461f6c403b2`

Store dependency at final verification: `5aa270ad58ab88a2fe48b1258f55eba3ca17a4275a7e4c6b545a030778025a37`.
