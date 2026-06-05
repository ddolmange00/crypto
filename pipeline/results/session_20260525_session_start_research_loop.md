# Session Result - Session Start Research Loop

## Work goal

Add a standing instruction so new sessions do richer pre-work research, turn that
research into better implementation ideas, apply in-scope ideas immediately, and
place out-of-scope ideas into the right future Phase.

## Changed files

- `AGENTS.md`: added the `Pre-Work Research and Idea Loop` section for every new substantial implementation task.
- `pipeline/improvements/PHASE_STATUS.md`: added the same loop to session bootstrap and made it part of the operational Phase workflow.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: added a `Research / context checked` section so future sessions record what they inspected before implementation.

## Summary

New sessions are now instructed to research the active Phase, related modules,
tests, prior session results, and existing project patterns before editing. They
must use that research to generate more precise implementation ideas, apply
ideas that fit the active Phase, defer useful out-of-scope ideas to the correct
future Phase, verify with tests, and record the result.

## Research / context checked

- `AGENTS.md` session bootstrap and reporting format.
- `pipeline/improvements/PHASE_STATUS.md` session bootstrap and Phase update rules.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md` existing result sections.

## Tests run and result

- Command: `rg -n "Pre-Work Research|Work Start Loop|Research / context checked|research|ideas found|deferred" AGENTS.md pipeline/improvements/PHASE_STATUS.md pipeline/results/SESSION_RESULT_TEMPLATE.md pipeline/results/session_20260525_session_start_research_loop.md`
- Result: passed; new workflow language is present in bootstrap docs and result template.

## Remaining concerns

- This adds the workflow instruction; future implementation sessions still need to actually perform the richer research and update Phase items from verified evidence.

## Checks before next task

- Start with `PHASE_STATUS.md`.
- For substantial work, explicitly identify what was researched before editing.
- Record applied ideas and deferred Phase placement in the session result.

## Phase impact

- Phase affected: all future phases.
- Status change: none.
- Evidence: bootstrap and result-template instructions updated.

## Ideas found

- Add a dedicated research/context field to the session result template so future reports show the pre-work evidence instead of only final changes.

## Applied now

- Added the research/idea/defer loop to `AGENTS.md` and `PHASE_STATUS.md`.
- Added `Research / context checked` to the session result template.

## Deferred to phase

- Deferred idea: none.
- Target Phase: none.
- Reason for deferral: no out-of-scope implementation idea was created in this documentation task.

## Notes for PHASE_STATUS.md update

- New sessions must research before substantial implementation and update future Phase/backlog placement for useful deferred ideas.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
