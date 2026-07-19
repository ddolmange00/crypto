---
type: board
status: active
updated: 2026-06-27
tags: [crypto, governance, subagent]
---

# CRYPTO_PROJECT - Role Output Contract

Every specialist role should return evidence in a shape the lead can merge into
one session result without guessing.

## Required Fields

| Field | Required | Meaning |
|---|---|---|
| `role` | yes | Researcher, Material Idea Analyst, Coder, QA, Backtester, Execution/Safety Reviewer, Quant Reviewer, Documentation Curator, Blog Writer, Blog Reviewer, Media Planner, Notion Publisher |
| `task` | yes | Assigned task in one sentence |
| `files_inspected` | yes | Files read and why |
| `files_changed` | yes | Files edited, or `none` |
| `evidence` | yes | Concrete file/line, command output summary, or local artifact |
| `absence_claim_verification` | if applicable | Search scope and evidence before saying something is missing, absent, unimplemented, or unconnected |
| `tests_run` | yes | Commands run, or `none` with reason |
| `decision` | yes | `PASS`, `NEEDS_FIX`, `BLOCKED`, `APPLIED`, or `INFO_ONLY` |
| `applied_now` | yes | Work completed in the same session |
| `deferred_to_phase` | yes | Future work with target Phase, or `none` |
| `blocked_items_requiring_representative_decision` | yes | Only items needing 대표님 approval, external credentials/data, or scope decision |

## Rules

- Do not use a routine open-concern section.
- Resolve fixable errors, risks, and safety issues before reporting.
- Do not claim something is missing, absent, unimplemented, or unconnected
  unless the absence search scope and evidence are included.
- Do not duplicate one idea across `ideas_found`, `applied_now`, and
  `deferred_to_phase`.
- Read-only roles must not edit code or Phase status.
- Sub-agents must not mark Phase items complete.
- **Output placement (Phase D 2026-06-27): never create free-floating `.md` at the
  repo root or in an ad-hoc location.** A sub-agent's written artifact goes only to
  `pipeline/results/` (evidence) or the lead-assigned `flow/<layer>/<pkg>/` or
  owning `01_flow_V3/<NN_layer>/plan.md`. New `.md` carries the `DOC_PLACEMENT.md` frontmatter
  (`type`/`status`/`updated`/`tags`). Anything else: return it inline to the lead,
  do not write a file. (`DOC_PLACEMENT.md` = placement SSOT.)

## Markdown Skeleton

```markdown
## Role Output

- Role:
- Task:
- Decision:

## Files Inspected

| File | Why | Key evidence |
|---|---|---|
|  |  |  |

## Files Changed

- none

## Tests Run

- Command:
- Result:

## Absence Claim Verification

- none

## Applied Now

- 

## Deferred To Phase

- none

## Blocked Items Requiring 대표님 Decision

- none
```
