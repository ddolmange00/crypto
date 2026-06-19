## Work Goal

AB-0017: make `response_log.jsonl` and `ai_native_entry_params.jsonl` safe to bound through `data_rollup` by first preserving full-history review consumers through gzip archive reads.

## Scope

- System layer: Learning / Review / Data lifecycle.
- Common contract: active JSONL plus `data/archive/<stem>.pruned_YYYYMMDD.jsonl.gz` is one logical historical stream for full-history review tools.
- No broker, order, risk gate, position sizing, `.env`, dependency, or runtime process change.

## Files Changed

- `engine/learn/review/archive_jsonl.py`: new archive-aware JSONL reader with malformed/read issue reporting and active/archive duplicate suppression.
- `engine/learn/review/data_rollup.py`: archive before active rewrite; prune `response_log.jsonl` and `ai_native_entry_params.jsonl`.
- `scripts/p4_counterfactual_analytics.py`: archive-aware `response_log`/action-log read and `read_issues` output.
- `scripts/llm_entry_param_analytics.py`: archive-aware entry-param journal read.
- `engine/learn/review/daily_self_review.py`: archive-aware JSONL loader for entry params/actions.
- `scripts/daily_retro_pack.py`: archive-aware scan for response log and other JSONL inputs.
- `engine/learn/review/critical_data_backup.py`: include `data/archive`.
- `engine/learn/review/response_log.py`: updated stale prune comment.
- Tests: `tests/test_data_rollup.py`, `tests/test_p4_counterfactual.py`, `tests/test_llm_entry_param_analytics.py`, `tests/test_daily_self_review.py`, `tests/test_daily_retro_pack.py`, `tests/test_critical_data_backup.py`.

## RED / GREEN Evidence

- RED before implementation:
  - `test_response_log_archive_is_read_for_counterfactual`: failed with `KeyError: 'BE_R'`.
  - `test_build_report_reads_pruned_entry_param_archive`: failed with `assert 0 == 1`.
  - `test_run_daily_rollup_prunes_archive_aware_learning_logs`: failed with `KeyError: 'response_log'`.
  - Additional Codex follow-up regression tests for archive write failure, daily self-review archive read, critical backup archive target, P4 read issues, and daily retro archive scan all failed before the second patch.
- GREEN after implementation:
  - `python3 -m pytest tests/test_data_rollup.py tests/test_p4_counterfactual.py tests/test_llm_entry_param_analytics.py tests/test_daily_self_review.py tests/test_daily_retro_pack.py tests/test_critical_data_backup.py -q`
  - Result: 66 passed.

## Codex Review

- Review 1: S0=0. Accepted S1: old prune wrote active file before archive and could lose removed rows if archive write failed. Accepted S2: daily self-review/daily retro/critical backup/P4 issue reporting gaps. Fixed.
- Review 2: S0/S1=0. Accepted S2/S3 follow-ups:
  - New helper/test untracked risk: addressed by keeping them in the AB-0017 changed-file set for staging/recording.
  - Archive success then active rewrite failure could duplicate rows: fixed with active/archive duplicate suppression and regression test.
  - Stale `response_log.py` prune comment: fixed.

## Verification

- `python3 -m pytest tests/test_data_rollup.py::test_archive_reader_skips_rows_still_present_in_active_file tests/test_data_rollup.py::test_prune_keeps_active_file_when_archive_write_fails tests/test_daily_self_review.py::test_analyze_entry_params_reads_pruned_archive tests/test_critical_data_backup.py::test_default_targets_include_data_archive_history tests/test_p4_counterfactual.py::test_response_log_archive_read_issues_are_reported tests/test_daily_retro_pack.py::test_scan_jsonl_reads_pruned_response_log_archive -q`
  - PASS: 6 tests.
- `python3 -m pytest tests/test_data_rollup.py tests/test_p4_counterfactual.py tests/test_llm_entry_param_analytics.py tests/test_daily_self_review.py tests/test_daily_retro_pack.py tests/test_critical_data_backup.py -q`
  - PASS: 66 tests.
- `python3 -m py_compile engine/learn/review/archive_jsonl.py engine/learn/review/data_rollup.py engine/learn/review/daily_self_review.py engine/learn/review/critical_data_backup.py engine/learn/review/response_log.py scripts/p4_counterfactual_analytics.py scripts/llm_entry_param_analytics.py scripts/daily_retro_pack.py`
  - PASS.

## Rollback

Remove the `response_log` and `ai_native_entry_params` prune calls from `run_daily_rollup()`. Existing gzip archives are preserved and can still be read by the archive-aware consumers.
