# Session Result - Material Intake Setup

## Work goal

Create a dedicated folder and template so user-provided material can be
converted into evidence-based project ideas before promotion to REGISTRY or a
Phase backlog.

## Files inspected

- `AGENTS.md`: active session rules and idea loop.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: current file/folder role map.
- `pipeline/improvements/README.md`: improvements workflow and REGISTRY usage.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: session result reporting format.
- `pipeline/`: existing folder hierarchy.
- Memory notes for this repo: confirmed the user previously asked to mine useful ideas from adjacent material and avoid direct copy/paste of stock-specific assumptions.

## Changed files

- `pipeline/material_intake/README.md`: new workflow for source-based idea extraction.
- `pipeline/material_intake/TEMPLATE.md`: new per-source intake template.
- `AGENTS.md`: added Material Idea Intake rules.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: added material intake folder to read order and active references.
- `pipeline/improvements/README.md`: connected material intake to the REGISTRY/ideas workflow.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: added a line for material intake records used or created.

## Summary

Added `pipeline/material_intake/` as the intake layer for user-provided
materials. The workflow now records source summary, evidence, project
relevance, extracted ideas, routing, apply-now items, registry candidates,
deferred Phase items, rejected ideas, follow-up questions, and promotion logs.

This keeps raw material-derived ideas separate from `REGISTRY.md` until they
are concrete enough to track.

## Research / context checked

- Active repo instruction flow in `AGENTS.md`.
- Existing improvement workflow in `pipeline/improvements/README.md`.
- Current file role map in `pipeline/improvements/PROJECT_FILE_INDEX.md`.
- Existing session result template.
- Material intake records used or created: `pipeline/material_intake/README.md`, `pipeline/material_intake/TEMPLATE.md`.

## Tests run and result

- Command: `find pipeline/material_intake -maxdepth 1 -type f -print | sort`
- Result: passed.
- Exact output or summary: confirmed `README.md` and `TEMPLATE.md` exist.

- Command: `rg -n "material_intake|Material Idea Intake|source-based idea|자료 기반|TEMPLATE.md" AGENTS.md pipeline/improvements/PROJECT_FILE_INDEX.md pipeline/improvements/README.md pipeline/results/SESSION_RESULT_TEMPLATE.md pipeline/material_intake`
- Result: passed.
- Exact output or summary: confirmed all intended references are linked.

## Risk / safety checks

- Mainnet endpoint inspection: no execution code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Remaining concerns

- First real material intake record should be created only when the user provides actual source material.
- If provided material contains current exchange/API claims, use official docs or local code before promoting any idea.

## Checks before next task

- When the user provides material, copy `pipeline/material_intake/TEMPLATE.md` into `pipeline/material_intake/YYYYMMDD_HHMM_<slug>.md`.
- Extract ideas into `apply now`, `REGISTRY candidate`, `Phase defer`, or `reject`.
- Promote only concrete ideas to `pipeline/improvements/REGISTRY.md` or `pipeline/improvements/ideas/IMP-XXX_*.md`.

## Phase impact

- Phase affected: Phase 7 cleanup/process infrastructure.
- Status change: none.
- Evidence: intake folder, template, and linked operating instructions added.

## Ideas found

- Later Phase 7 could add a script to create timestamped material intake files automatically from the template.

## Applied now

- Created material intake folder and template.
- Connected the workflow to AGENTS, PROJECT_FILE_INDEX, improvements README, and session result template.

## Deferred to phase

- Deferred idea: helper script for creating intake records from template.
- Target Phase: Phase 7.
- Reason for deferral: optional process tooling, not needed for manual intake now.

## Notes for PHASE_STATUS.md update

- No active Phase state change required.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
