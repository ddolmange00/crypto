# Session Result — IMP-213 0-R Critical Data Backup / Dry-Run Restore

**Priority Snapshot**

- **✅ 완료/정상**: Critical backup/dry-run restore tooling implemented and verified against real project data.
- **⚠️ 중요 문제/리스크**: Initial smoke validation exposed a real backup race: a JSONL file changed between manifest hashing and tar insertion. Fixed by snapshotting file bytes once and using the same bytes for both manifest hash and archive payload.
- **⛔ 차단/대표님 결정 필요**: None for code/tooling. Scheduling cadence and emergency restore drill SOP remain follow-up operations.
- **➡️ 다음 단계**: Wire scheduled backup/review cadence later under 0-R/7-Q, then run a documented emergency stop/restore drill without mutating production project files.

1. Work goal:
   - Implement Phase 0-R critical-data backup and dry-run restore SSOT for CRYPTO_PROJECT.
   - Preserve evidence files and avoid `.env`, runtime, broker, risk, endpoint, or order-path changes.

2. Changed files:
   - `engine/learn/review/critical_data_backup.py`
   - `scripts/backup_critical_data.py`
   - `scripts/restore_from_backup.py`
   - `tests/test_critical_data_backup.py`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/REGISTRY.md`
   - Generated backup artifact: `data/backups/critical/critical_backup_20260527_223754_KST.tar.gz`

3. Summary:
   - Added gzip tar critical-data backups with embedded `manifest.json`.
   - Manifest includes SHA-256, size, mtime, targets, missing targets, entry count, and total bytes.
   - Default targets:
     - `data/trade_log.json`
     - `data/kill_switch.json`
     - `data/cache/freq_kill_deque.json`
     - `data/positions_binance_virtual.json`
     - `data/state/position_state.json`
     - `data/ai_native_actions.jsonl`
     - `data/ai_native_entry_params.jsonl`
     - `data/ai_native_entry_params_links.jsonl`
     - `reports/trade_journal.jsonl`
     - `reports/binance_virtual_orders.jsonl`
     - `reports/daily_review/`
   - Added 30-day retention pruning for matching `critical_backup_*.tar.gz` archives only.
   - Added path traversal rejection for targets/archive members.
   - Restore script defaults to dry-run validation and never overwrites the project root.
   - Optional extraction writes only to a separate directory for inspection or audit.
   - Fixed detected live-file race by collecting file byte snapshots once and using the same bytes for both hash and archive content.

4. Tests run and result:
   - `python3 -m py_compile engine/learn/review/critical_data_backup.py scripts/backup_critical_data.py scripts/restore_from_backup.py tests/test_critical_data_backup.py`
     - PASS
   - `python3 -m pytest tests/test_critical_data_backup.py -q`
     - PASS, 5 passed
   - `python3 scripts/backup_critical_data.py --dry-run --json`
     - PASS, 12 entries, missing 0
   - `python3 scripts/backup_critical_data.py --json`
     - PASS, created `data/backups/critical/critical_backup_20260527_223754_KST.tar.gz`
     - Archive SHA-256: `d3149642d608c1840175c80e397c9cc6dd22ba903208e8cdd8577eb2e906c01a`
     - Archive size: 581189 bytes
     - Manifest entries: 12
     - Missing targets: 0
   - `python3 scripts/restore_from_backup.py --archive data/backups/critical/critical_backup_20260527_223754_KST.tar.gz --json`
     - PASS, problems 0, same_as_destination 12
   - Extracted-copy ledger audit:
     - `python3 scripts/crypto_ledger_audit.py --json --log "$RESTORE_DIR/data/trade_log.json" --state "$RESTORE_DIR/data/state/position_state.json" --broker-positions "$RESTORE_DIR/data/positions_binance_virtual.json"`
     - PASS, total_trades 155, open_positions 0, all issue counts 0
   - `python3 scripts/safety_invariant_check.py --paths engine/learn/review/critical_data_backup.py scripts/backup_critical_data.py scripts/restore_from_backup.py tests/test_critical_data_backup.py`
     - PASS
   - `python3 scripts/prompt_drift_audit.py`
     - PASS

5. Checks before next task:
   - Do not treat 0-R as fully DONE until scheduled cadence and emergency stop/restore drill SOP are defined and verified.
   - Keep restore dry-run or extract-to-separate-directory by default; do not overwrite operational files without a separately approved drill.
   - If backup cadence is automated, ensure it does not create unbounded disk growth beyond 30-day retention.

6. Phase impact:
   - Phase 0-R moved from NEW to PARTIAL.
   - IMP-213 moved to code complete / PARTIAL ops in REGISTRY.
   - No Phase 3-R promotion impact; current runtime evidence still depends on real post-start entry/link/secured-BE/TRAIL events and evidence count.

7. Ideas found:
   - Emergency stop drill SOP should include: kill switch active confirmation, backup verification, separate-dir extraction, ledger audit against restored copy, and explicit no-overwrite default.

8. Applied now:
   - Added `freq_kill_deque` to critical backup targets after read-only sub-agent inspection confirmed kill switch state is split across two files.
   - Fixed manifest/archive race by snapshotting file bytes once during backup creation.

9. Deferred to phase:
   - 0-R / 7-Q: daily/weekly backup scheduling and retention observability.
   - 0-R: monthly emergency stop/restore drill SOP.

10. Blocked items requiring 대표님 decision:
   - None.

