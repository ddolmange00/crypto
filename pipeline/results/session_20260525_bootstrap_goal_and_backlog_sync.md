# Session Result — Bootstrap Goal And Backlog Sync

## Work goal

Make new sessions understand the system implementation goal and remaining phase/backlog without opening `HANDOFF_CODEX.md`.

## Changed files

- `AGENTS.md`: added the LLM-assisted dynamic futures position manager goal.
- `pipeline/improvements/PHASE_STATUS.md`: imported remaining handoff P0/P1/P2 backlog and Phase 8 hook inventory.

## Summary

New sessions now get the high-level system goal from `AGENTS.md`: this project is not a static signal bot, but an LLM-assisted dynamic position manager that sets initial TP/SL before entry and then uses live context to adjust TP/SL, trailing, partial exits, holding horizon, and add-ons.

`PHASE_STATUS.md` remains the active Phase authority and now includes the remaining backlog shape previously buried in `HANDOFF_CODEX.md`: P0 safety/correctness items, P1 hook/observability items, P2 data/self-evolution items, and Phase 8 hook inventory.

## Tests run and result

- No Python tests required.
- Reason: documentation-only bootstrap/phase-governance update.

## Remaining concerns

- `HANDOFF_CODEX.md` still contains historical backlog sections, but new sessions no longer need it for immediate phase selection.
- Future updates should keep `PHASE_STATUS.md` current when handoff or registry backlog changes.

## Checks before next task

- Start from `PHASE_STATUS.md`.
- Current next task remains Phase 2C-C — major-alt per-symbol quality logger.
- Keep Binance mainnet blocked and runtime target `binance_virtual`.

## Phase impact

- Phase affected: Phase governance / Phase 2C.
- Status change: no active Phase change.
- Active Phase remains Phase 2C; next candidate remains Phase 2C-C.

## Ideas found

- Keep system goal in `AGENTS.md` because it is always loaded at session start.
- Keep phase/backlog execution state in `PHASE_STATUS.md` because it is the first required read.

## Applied now

- Added system implementation goal to `AGENTS.md`.
- Imported remaining handoff P0/P1/P2 backlog into `PHASE_STATUS.md`.
- Imported Phase 8 hook inventory into `PHASE_STATUS.md`.

## Deferred to phase

- None.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
