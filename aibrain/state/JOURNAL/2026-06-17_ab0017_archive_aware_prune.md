# 2026-06-17 — AB-0017 archive-aware prune

- observed: R2 enforce/readiness remained data-gated (`activation_readiness`, `analyze_mfe_path`, `enforce_readiness_monitor`), so the next safe STATUS seed was AB-0017.
- acted: added `engine.learn.review.archive_jsonl` and made P4 counterfactual, LLM entry-param analytics, daily self-review, and daily retro pack read `data/archive/*.jsonl.gz` before bounded active JSONL pruning.
- acted: added `response_log.jsonl` and `ai_native_entry_params.jsonl` to `run_daily_rollup()` prune targets; added `data/archive` to critical backup targets.
- safety: archive write now happens before active rewrite for data-loss prevention; archive-aware reader drops archive records that still exist in active to avoid duplicate counts after archive-success/active-rewrite-fail windows.
- codex: xhigh review 1 found S1 data-loss unsafe ordering and S2 consumer/backup/issue gaps; xhigh review 2 found S0/S1=0 and S2/S3 follow-ups, which were handled for duplicate-read and stale-comment risk.
- verified: RED failures reproduced for active-only reader/backup/P4 issue/archive failure cases; GREEN targeted tests passed.
- verified: `python3 -m pytest tests/test_data_rollup.py tests/test_p4_counterfactual.py tests/test_llm_entry_param_analytics.py tests/test_daily_self_review.py tests/test_daily_retro_pack.py tests/test_critical_data_backup.py -q` passed with 66 tests.
- verified: `python3 -m py_compile engine/learn/review/archive_jsonl.py engine/learn/review/data_rollup.py engine/learn/review/daily_self_review.py engine/learn/review/critical_data_backup.py engine/learn/review/response_log.py scripts/p4_counterfactual_analytics.py scripts/llm_entry_param_analytics.py scripts/daily_retro_pack.py` passed.
- rollback: remove the two AB-0017 prune calls from `run_daily_rollup()`, keep archives intact, and revert the archive-aware reader wiring if needed.
