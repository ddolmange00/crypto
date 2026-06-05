# Session Result - Role-Based Agent Delegation

## Work goal

Add project instructions so future work uses the right specialist agents or
specialist passes, such as Researcher, Coder, QA, Backtester, Material Idea
Analyst, and Execution/Safety Reviewer.

## Files inspected

- `AGENTS.md`: active agent instructions to extend with delegation rules.
- `pipeline/orchestrator.md`: existing but stale routing guide.
- `pipeline/prompts/coder.md`: existing coding specialist prompt.
- `pipeline/prompts/backtester.md`: existing backtest specialist prompt.
- `pipeline/prompts/qa.md`: existing QA specialist prompt.
- `pipeline/prompts/material_idea_analyst.md`: existing source-material analysis prompt.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: file-role index to link role prompts.
- `pipeline/improvements/README.md`: improvements workflow overview.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: reporting template.

## Changed files

- `AGENTS.md`: added Role-Based Agent Delegation instructions.
- `pipeline/orchestrator.md`: refreshed routing table, delegation rules, recommended agent mixes, and workflow pattern.
- `pipeline/prompts/researcher.md`: new read-only Researcher prompt.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: linked researcher prompt and orchestrator guide.
- `pipeline/improvements/README.md`: linked orchestrator and researcher prompt.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: added a field for agents/specialist roles used.

## Summary

Future sessions are now instructed to split non-trivial work by role:

- Researcher for read-only fact/codebase mapping.
- Material Idea Analyst for user-provided source material.
- Coder for narrow scoped implementation.
- QA for independent verification.
- Backtester for performance-sensitive changes.
- Execution/Safety Reviewer for broker/order/risk/TP-SL/concurrency changes.

The lead session remains responsible for final integration, conflict
resolution, Phase updates, and final reporting.

## Research / context checked

- Active instructions in `AGENTS.md`.
- Existing specialist prompts under `pipeline/prompts/`.
- Existing orchestration guide.
- Material intake and project file indexes.
- Material intake records used or created: none.
- Agents / specialist roles used: Lead documentation/process pass only.

## Tests run and result

- Command: `rg -n "Role-Based Agent Delegation|Researcher|Execution/Safety|Material Idea Analyst|pipeline/prompts/researcher.md|pipeline/orchestrator.md|Agents / specialist roles" AGENTS.md pipeline/orchestrator.md pipeline/prompts/researcher.md pipeline/improvements/PROJECT_FILE_INDEX.md pipeline/improvements/README.md pipeline/results/SESSION_RESULT_TEMPLATE.md`
- Result: passed.
- Exact output or summary: confirmed all intended delegation references and role prompt links are present.

- Command: `find pipeline/prompts -maxdepth 1 -type f -print | sort`
- Result: passed.
- Exact output or summary: confirmed `backtester.md`, `coder.md`, `material_idea_analyst.md`, `qa.md`, and `researcher.md` exist.

## Risk / safety checks

- Mainnet endpoint inspection: no execution code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Remaining concerns

- Execution/Safety Reviewer and Documentation Curator are defined as roles in the orchestrator, but do not yet have dedicated standalone prompt files. They can be run from `AGENTS.md` and `pipeline/orchestrator.md` until Phase 7 process tooling adds those prompts.

## Checks before next task

- For non-trivial work, read `pipeline/orchestrator.md` after `PHASE_STATUS.md`.
- Choose roles based on the task type and record roles used in the session result.
- Do not let multiple code-writing agents touch the same file/interface concurrently.

## Phase impact

- Phase affected: Phase 7 cleanup/process infrastructure.
- Status change: none.
- Evidence: role delegation rules, refreshed orchestrator, and researcher prompt added.

## Ideas found

- Add dedicated `execution_safety_reviewer.md` and `documentation_curator.md` prompts in Phase 7.

## Applied now

- Added role-based delegation rules to `AGENTS.md`.
- Refreshed `pipeline/orchestrator.md`.
- Added `pipeline/prompts/researcher.md`.
- Linked role usage into file indexes and session result template.

## Deferred to phase

- Deferred idea: dedicated Execution/Safety Reviewer prompt.
- Target Phase: Phase 7.
- Reason for deferral: the role is defined and usable now; a standalone prompt is optional process tooling.

- Deferred idea: dedicated Documentation Curator prompt.
- Target Phase: Phase 7.
- Reason for deferral: optional process/tooling cleanup.

## Notes for PHASE_STATUS.md update

- No active Phase state change required.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
