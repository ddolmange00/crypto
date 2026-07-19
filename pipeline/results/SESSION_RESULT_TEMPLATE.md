# Session Result Template

Save completed session reports as:

`pipeline/results/session_YYYYMMDD_HHMM_<agent-or-topic>.md`

Use this template for Markdown reports. JSON reports may use the same field names.

---

## Work goal

What this session attempted to complete.

## Files inspected

- `path/to/file`: why it was inspected.

## Changed files

- `path/to/file`: reason for change

## Summary

Concise implementation summary.

## Research / context checked

- Active Phase, files, tests, prior session results, or external primary sources reviewed before implementation.
- Material intake records used or created:
- Agents / specialist roles used:
- Task packet or bootstrap used:
- Role output contract used:

## Absence / missing-implementation claims checked

- Claim:
- Search scope:
- Evidence:
- Result: `verified missing` / `partial only` / `implemented elsewhere` / `not claimed`

## Tests run and result

- Command:
- Result:
- Exact output or summary:

## Risk / safety checks

- Mainnet endpoint inspection:
- Risk gate / reduce-only / duplicate guard impact:
- Secrets or `.env` value changes:
- Dependency changes:

## Checks before next task

- Concrete checks the next session should perform before continuing.

## Blocked items requiring 대표님 decision

- Only include items that cannot be resolved inside the current task without
  explicit approval, external credentials/data, or a scope decision.
- Do not use this section for fixable errors, risks, or safety issues; resolve
  those before reporting.

## Phase impact

- Phase affected:
- Status change: `none` / `PARTIAL` / `DONE` / `BLOCKED` / `DEFERRED`
- Evidence:

## Ideas found

- Net-new unresolved idea discovered while working. Do not list same-session
  completed work here.

## Applied now

- Idea or fix applied during this session. Do not duplicate it under
  `Ideas found`.

## Deferred to phase

- Deferred idea:
- Target Phase:
- Reason for deferral:

## Notes for planning SSOT update

- Exact product-level change for `PHASE.md` or V3 detail change for `01_flow_V3/PLAN.md` / layer plan.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
