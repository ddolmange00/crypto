# Algorithm improvements — implementation evidence

Parent result: [session report](../session_20260911_algorithm_improvements.md).

- `consumers.xml`: final daily review / capture audit / Desk reader regression.
- `consumers_initial.xml`: preserved failed run; test fixture retained SQLite writers and deferred its WAL checkpoint until after its byte baseline. Fixed by explicit fixture connection close.
- `engine.xml`: full engine regression, 7435 passed / 1 skipped. The skipped symlink test lacked Windows privileges.
- `tested_sources.json`: 655 source/test SHA256 values taken before the full engine run; this is a dirty-worktree manifest, not a claim that HEAD reproduces the source.
- `source_verification.json`: final verification that all 655 files were unchanged during the run.
- `changed_sources.zip`, `changed_source_files.json`, `scoped_worktree.diff`, `untracked_scope.json`: bytes/hashes and HEAD diff for the 20 changed source/test files in the inspected scope. The Desk reader already had user changes before this task; this archive includes those bytes and does not claim every diff hunk was authored in this session. It is a scoped snapshot, not a complete runtime package.
- `learn_author.xml`: capture author's existing full learn regression evidence.
- `account_reconciliation_current.json`: one current, read-only SQLite transaction. It is neither a historical database snapshot nor a marked-equity/profitability proof.
- `indie_learning_input.diff`, `indie_learning_output.txt`: local DeepSeek attempt rejected by its 4096-token context limit.
- `indie_learning_excerpt.txt`, `indie_learning_excerpt_output.txt`: bounded source excerpt and completed local review; findings were checked against source and rejected as documented in the parent result.

Tests use existing `.venv-win/Scripts/python.exe` and isolated TEMP databases. No dependencies, environment files, credentials, operating database copies or runtime state changes are included.

`SHA256SUMS.json` records every bundle file except itself after final verification.
