# Session Result - Repo File Audit Cleanup

## Work goal

Audit the project folder for files or documents that can confuse new sessions,
especially stale Phase labels and stale CLI/runtime examples, then clean safe
noise and classify remaining cleanup candidates.

## Files inspected

- `AGENTS.md`: active safety, scope, verification, and reporting instructions.
- `pipeline/improvements/PHASE_STATUS.md`: active v2 Phase board and current next task.
- `pipeline/improvements/PHASE_FILE_INDEX.md`: existing legacy Phase label mapping.
- `pipeline/improvements/README.md`: improvements folder entrypoint and next-task text.
- `pipeline/improvements/REGISTRY.md`: IMP backlog top status and historical entries.
- `pipeline/results/session_20260525_phase_2c_major_alt_quality_logger.md`: evidence that Phase 2-C is done and Phase 2-D is next.
- `README.md`: project entrypoint and architecture-doc path.
- `CLAUDE.md`: historical Claude context that still claimed SSOT and contained stale CLI examples.
- `docs/architecture/SYSTEM_ARCHITECTURE.md`: long-lived architecture map with stale `main.py` CLI examples.
- `docs/architecture/system_overview.html`: visual architecture page with stale `--paper-execute`.
- `docs/architecture/README.md`: architecture folder file list.
- `main.py`, `config/settings.py`: actual CLI/parser and runtime mode behavior.
- Project file inventory from `find . -maxdepth 3 -type f`: used to classify active source, historical docs, runtime data, generated assets, and cleanup candidates.

## Changed files

- `pipeline/improvements/PROJECT_FILE_INDEX.md`: new file/folder role map and cleanup triage.
- `pipeline/improvements/PHASE_FILE_INDEX.md`: added the project file index to the authority/reference order.
- `pipeline/improvements/README.md`: added the project file index and corrected the next task to Phase 2-D.
- `pipeline/improvements/PHASE_STATUS.md`: corrected legacy Phase 2C mapping text and stale IMP-112 note.
- `pipeline/improvements/REGISTRY.md`: corrected top status to Phase 2C-C complete / Phase 2-D next and added the Phase 2C-C completion history line.
- `README.md`: corrected architecture-doc path and added pointers to Phase/file indexes.
- `CLAUDE.md`: marked it reference-only and replaced stale `--mode` / `--paper-execute` examples.
- `docs/architecture/SYSTEM_ARCHITECTURE.md`: replaced stale CLI examples with actual `main.py --help` behavior.
- `docs/architecture/README.md`: listed `system_overview.html` as visual reference only.
- `docs/architecture/system_overview.html`: removed stale `--paper-execute` from the CLI card.
- Deleted generated metadata: `pets/.DS_Store`, `pets/limit-sentry/.DS_Store`.

## Summary

New sessions now have a dedicated file-role index that separates active
authorities, runtime source, current docs, historical/reference docs,
generated data, and sensitive files. Active guidance now consistently says
Phase 2-D is next after the completed Phase 2-C major-alt quality logger.

Stale `main.py` examples were corrected to match the real parser:
`--health`, `--once`, `--no-execute`, `--live-data`, and `--daily-bias`.
No Python runtime code, `.env` values, credentials, dependencies, or trading
logic were changed.

## Research / context checked

- Confirmed active board from `pipeline/improvements/PHASE_STATUS.md`.
- Confirmed Phase 2-C completion evidence from `pipeline/results/session_20260525_phase_2c_major_alt_quality_logger.md`.
- Confirmed actual CLI from `python3 main.py --help`.
- Confirmed runtime health and mode from `python3 main.py --health`.
- Scanned current docs for stale `--mode`, `--paper-execute`, and `--binance-virtual-execute` examples.
- Inventoried empty files, `.DS_Store`, `.env.bak.*`, generated data, and backup folders.

## Tests run and result

- Command: `python3 main.py --help`
- Result: passed.
- Exact output or summary: parser exposes `--health`, `--once`, `--no-execute`, `--live-data`, and `--daily-bias`; no `--mode` flags.

- Command: `python3 main.py --health`
- Result: passed.
- Exact output or summary: returned JSON with `ok: true`, `mode: binance_virtual`, and `binance_virtual_base_url: https://demo-fapi.binance.com`. It also printed a non-fatal `MATICUSDT` volume fetch skip warning from universe building.

- Command: `rg -n -e "paper-execute|binance-virtual-execute|python3 main.py --mode|--mode paper|--mode binance_virtual|docs/SYSTEM_ARCHITECTURE.md" README.md CLAUDE.md docs/architecture pipeline/improvements/README.md pipeline/improvements/PHASE_STATUS.md pipeline/improvements/PHASE_FILE_INDEX.md pipeline/improvements/PROJECT_FILE_INDEX.md`
- Result: passed for cleanup target.
- Exact output or summary: no stale active command examples remain; only `PROJECT_FILE_INDEX.md` documents those strings as fixed cleanup findings.

- Command: `find . -name '.DS_Store' -print`
- Result: passed.
- Exact output or summary: no `.DS_Store` files remain.

## Risk / safety checks

- Mainnet endpoint inspection: no execution code changed; docs still identify `https://demo-fapi.binance.com` as the only allowed Binance Futures virtual/testnet endpoint.
- Risk gate / reduce-only / duplicate guard impact: none; no Python trading code changed.
- Secrets or `.env` value changes: none. `.env.bak.*` files were preserved.
- Dependency changes: none.

## Remaining concerns

- `.env.bak.*` and `data/backup_2026-05-18` remain intentionally preserved because they may contain sensitive or historical state.
- `reports/**`, `data/backtest_cache/**`, and generated pet assets remain large/generated directories; deletion should be handled only by an explicit retention cleanup task.
- Some historical files still contain old Phase labels by design; `PHASE_FILE_INDEX.md` and `PROJECT_FILE_INDEX.md` now classify them as reference/history instead of active authority.

## Checks before next task

- Start from `pipeline/improvements/PHASE_STATUS.md`.
- Use `pipeline/improvements/PROJECT_FILE_INDEX.md` before deleting or merging old files.
- For Phase 2-D, inspect `engine/decide/signal/alt_gate.py`, `engine/decide/signal/tiered_micro_scorer.py`, `engine/decide/signal/tier_classifier.py`, related tests, and the saved Phase 2-C logger result before implementing a small-alt event hard gate.

## Phase impact

- Phase affected: Phase 7 cleanup/infrastructure documentation hygiene; active Phase 2 status unchanged.
- Status change: none.
- Evidence: docs/indexes now point to Phase 2-D as next, while Phase 2-C remains DONE in `PHASE_STATUS.md`.

## Ideas found

- Add a future Phase 7 retention policy for `reports/**`, `data/backtest_cache/**`, pet generation work dirs, and old sensitive `.env.bak.*` backups so cleanup can be repeatable instead of ad hoc.
- Consider adding a small docs check script that fails if current docs reintroduce unsupported `main.py --mode`, `--paper-execute`, or `--binance-virtual-execute` examples.

## Applied now

- Added a repository file-role index.
- Corrected stale active-doc CLI examples.
- Corrected Phase 2-C / Phase 2-D next-task drift.
- Deleted generated `.DS_Store` files.

## Deferred to phase

- Deferred idea: data/report/cache/pet asset retention policy.
- Target Phase: Phase 7.
- Reason for deferral: cleanup/infrastructure work and potential deletion policy need explicit retention rules.

- Deferred idea: automated docs drift check for unsupported CLI examples.
- Target Phase: Phase 7.
- Reason for deferral: documentation tooling is outside the active Phase 2-D implementation path.

## Notes for PHASE_STATUS.md update

- No Phase status update required. Active Phase remains Phase 2, immediate next task remains Phase 2-D.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
