# Algorithm research audit bundle — 2026-09-11

This bundle preserves existing evidence and reruns two pure synthetic probes. It does not validate profitability, reproduce live trading, or freeze the historical operating database. The parent research report is not modified by this bundle.

## Contents

- `originals/manage`, `originals/entry`: byte-identical TEMP probe and output copies. Original entry probe contains its historical absolute path; use the portable `probes/` copies to rerun.
- `originals/performance`: exact previously saved overview, perf_series, capture metadata and aggregate counts. Captured 2026-09-11 01:53–01:54 KST. No new API requests or database reads were made.
- `probes/`: repo-root argv replaces the entry probe's machine-specific path. Python audit hooks reject network connections/bind/address lookup, SQLite connections, subprocesses and os.system inside the probes. Bytecode writes disabled. Synthetic fixtures only; arithmetic ADD example is not proof that the live engine approved that ADD.
- `rerun/`: stdout, stderr, commands, timestamps, exits and structural JSON equality against originals.
- `source_snapshot.zip`, `source_files.json`: current source bytes and per-file hashes, including relevant untracked Python files. Scope is recorded in manifest. This is current dirty worktree evidence, not proof of historical source equivalence. Git HEAD alone cannot reproduce dirty files; use the zip and hashes.
- `git_scoped.diff`: tracked HEAD-to-worktree changes; `git_untracked_scope.txt` separately records untracked paths. Non-Python paths may appear in scoped status/diff but are not necessarily included in the Python snapshot.
- `environment.json`: installed Python/package names and versions only. No secret environment variables, credentials or package origin URLs.
- `SHA256SUMS.json`: all bundle files except the hash manifest itself. Recreate after parent adds JUnit or other evidence.

## Portable replay

From an existing checkout with compatible dependencies, substitute your Python executable and repo path:

```powershell
python -B -X utf8 pipeline/results/session_20260911_algorithm_research_bundle/rerun.py <REPO_ROOT> <TEMP_OUTPUT_DIR>
```

To use frozen source, extract source_snapshot.zip to a separate temporary directory and pass that directory as REPO_ROOT. Dependencies are not vendored and no dependency installation is authorized or performed. The source archive includes imported test fixtures for the entry probe. This snapshot is not a complete runtime/deployment package.

## Limits and statistic scopes

The historical SQLite database snapshot and original SQL execution text/log were **not acquired**. `scope_counts.json` preserves only results: close_fill_scope = [close-fill rows, distinct position IDs with a close fill, earliest close timestamp, latest close timestamp, rows with net_r, positive net_pnl rows]. Values are [166, 86, first, last, 166, 94]. These are not 166 fully closed positions; partial closes count separately. entry_rows_total=86 and exit_review_rows_total=80. Without the historical database, these aggregates cannot be independently rerun at the same instant. No SQL is reconstructed and presented as an original execution artifact.

`today_realized` is the snapshot KST day's close-fill net P&L; total_realized_net is cumulative close-fill net P&L. Separate funding is excluded. Daily September 10 and September 11 values have different windows. Pure probe equality validates the preserved synthetic outputs against current captured code only, not production frequency or the proposed improvement's performance. Source collection is sequential, not atomic; any post-capture file edits require a new source snapshot. Test JUnit evidence is supplied independently by the parent agent.

## Final hashes

```powershell
python -B pipeline/results/session_20260911_algorithm_research_bundle/finalize_hashes.py
```
