# S12 statistical precision fix — 2026-09-11

Implemented accepted S3 from economic_contract_refute_20260911.md §2. No economic significance or historical verdict correction claim. The rejected claim that the default runner generally disagrees with its saved verdict remains rejected.

## Exact change

- 00_auto_trade/src/auto_trade/replay/report.py: DailyEquityPoint.as_document passes original log_return float/None unchanged. Equity/cash/funding/unrealized and other financial display rounding unchanged.
- 00_auto_trade/src/auto_trade/replay/experiment.py: ArmResult.as_document preserves finite float values; existing string "-inf" sentinel unchanged.
- tests/auto_trade/replay/test_report.py: positive/negative tiny and zero daily funding producer → DailyEquityCurve JSON exact float hex equality.
- tests/auto_trade/replay/test_experiment.py: actual reconstruct_daily_equity → curve JSON → _arm_result → paired_block_bootstrap → ExperimentResult.to_json → decoded returns → paired exact result equality. Normal and bankruptcy paths; direct ArmResult tiny/negative/ordinary precision and terminal sentinel regression.

New tests use pure daily reconstruction, not a mocked daily-return list, for producer coverage. Whole replay subprocess/network/data loading is not claimed. Synthetic funding is a numerical boundary fixture, not a historical trading sample. Paired seed/resamples fixed; no tiny PASS asserted as economic value.

## Executed verification

- First red: 6 failed. Three report cases initially hit fixture IndexError because midnight coordinates require the pre-midnight millisecond; this was a TEST fixture defect, not a product finding. Original output retained.
- Corrected red2 on unchanged original sources: 5 failed / 96 passed; all five failures are precision assertions, zero control passes.
- Green after two serialization changes: **101 passed in 5.79s**, TEMP basetemp. Both complete requested test modules executed.
- git diff --check for four owned files: exit0. AST comparison proves all pre-existing top-level test function bodies preserved.
- _before.json/zip preserve actual pre-edit owner bytes; _red*.json and _green.json preserve exact command argv, cwd, TEMP root, child-only PYTHONPATH/PYTHONDONTWRITEBYTECODE, exit code, execution-before/after SHA256 for four owned files. Logs and JUnit XML retained. _after.zip and _delta.patch preserve exact final owner bytes/delta.
- Four owned files stable during green execution, but changed relative to pre-edit baseline. NO 653-file unchanged claim; other lead-owned source work is concurrent and outside this evidence scope.

## Boundaries

Read root-cause-trace and safe-probe. No runtime/collector/operational DB/network/install/config env/commit actions. Child test environment only. Only four authorized source/test files plus precision_fix_20260911* evidence written. Lead enrollment/effect/entry/measurement changes untouched.
