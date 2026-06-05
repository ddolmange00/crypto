# Session Result - Material Idea Analyst Prompt

## Work goal

Create a reusable prompt so future sessions can analyze user-provided material
against the current CRYPTO_PROJECT codebase, extract ideas, route them to the
right Phase/backlog, and record the analysis through material intake.

## Files inspected

- `pipeline/prompts/coder.md`: existing prompt style and level of specificity.
- `pipeline/material_intake/README.md`: current material intake workflow.
- `pipeline/material_intake/TEMPLATE.md`: intake record structure.
- `AGENTS.md`: active project rules, safety constraints, and reporting format.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: file-role index to connect the new prompt.
- `pipeline/improvements/README.md`: improvements workflow to link prompt use.

## Changed files

- `pipeline/prompts/material_idea_analyst.md`: new reusable prompt for source-material analysis and idea extraction.
- `pipeline/material_intake/README.md`: added the new prompt to related files.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: classified `pipeline/prompts/**` and linked the new prompt.
- `pipeline/improvements/README.md`: added the prompt to the improvements folder structure.

## Summary

Added a copy-paste prompt that enforces:

- `대표님` 호칭.
- No assumption-based claims.
- Mandatory checks of `AGENTS.md`, `PHASE_STATUS.md`, file indexes, material intake docs, and recent session results.
- Local code/test verification before accepting source-material claims.
- Mapping of source claims to code status: `DONE`, `PARTIAL`, `MISSING`, `UNSAFE`, `DUPLICATE`, or `DEFERRED`.
- Gap analysis, new idea candidates, priority roadmap, and Phase routing.
- Material intake record creation.
- REGISTRY/IMP/PHASE_STATUS promotion rules.

## Research / context checked

- Existing prompt style under `pipeline/prompts/`.
- Current material intake workflow and template.
- Active project safety and Phase rules.
- Material intake records used or created: none; this created the prompt only.

## Tests run and result

- Command: `sed -n '1,260p' pipeline/prompts/material_idea_analyst.md`
- Result: passed.
- Exact output or summary: prompt content read back successfully.

- Command: `rg -n "material_idea_analyst|Material Idea Analyst|자료 분석|아이디어 도출" pipeline/prompts pipeline/material_intake/README.md pipeline/improvements/PROJECT_FILE_INDEX.md pipeline/improvements/README.md`
- Result: passed.
- Exact output or summary: prompt references are linked from prompt folder, material intake README, project file index, and improvements README.

## Risk / safety checks

- Mainnet endpoint inspection: no execution code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Remaining concerns

- The prompt is ready for future source-material analysis, but no actual material intake record was created in this task because the user asked for the reusable prompt itself.

## Checks before next task

- When the user provides source material, use `pipeline/prompts/material_idea_analyst.md`.
- Create an intake record under `pipeline/material_intake/YYYYMMDD_HHMM_<slug>.md`.
- Promote only concrete, verified ideas to `REGISTRY.md` or `ideas/IMP-XXX_*.md`.

## Phase impact

- Phase affected: Phase 7 cleanup/process infrastructure.
- Status change: none.
- Evidence: reusable prompt and references added.

## Ideas found

- Future Phase 7 tooling could combine `material_idea_analyst.md` and `TEMPLATE.md` into a script that creates a timestamped intake file and pre-fills source metadata.

## Applied now

- Created the Material Idea Analyst prompt.
- Linked it from material intake and project indexes.

## Deferred to phase

- Deferred idea: helper script for prompt-backed material intake creation.
- Target Phase: Phase 7.
- Reason for deferral: optional workflow automation, not needed for manual use.

## Notes for PHASE_STATUS.md update

- No active Phase state change required.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
