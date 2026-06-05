# Session Result - Agents Safety Hardening

## Work goal

Review the GPT-suggested `AGENTS.md` hardening ideas, keep the parts that match
the actual crypto futures project goal, and apply them after user approval.

## Files inspected

- `AGENTS.md`: current project instructions and existing safety rules.
- `pipeline/improvements/PHASE_STATUS.md`: current v2 Phase board and session bootstrap.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: current session result fields.
- `pipeline/results/session_*`: latest results list to avoid overwriting newer Phase status.

## Changed files

- `AGENTS.md`: added safety architecture, endpoint allowlist, scope, dependency, numeric/exchange, concurrency, LLM output, verification, Phase update, and session-result logging rules.
- `pipeline/improvements/PHASE_STATUS.md`: clarified that deterministic clamps and safety layers override LLM output and tied verification to the `AGENTS.md` matrix.
- `pipeline/results/SESSION_RESULT_TEMPLATE.md`: added files-inspected, exact-test-output, and risk/safety-check fields.

## Summary

Hardened the instructions so future Codex sessions treat the LLM as a proposer,
not an executor. All LLM actions must pass deterministic policy clamps, risk
gates, exchange constraints, duplicate guards, and kill-switch checks before any
paper/testnet order can be emitted. Mainnet endpoint fallback/flags are
explicitly forbidden, dependency changes are controlled, exchange precision and
idempotency rules are documented, and verification is now split by change type.

## Research / context checked

- Existing `AGENTS.md` already had Phase bootstrap, LLM system goal, and high-priority mainnet/risk-gate rules.
- Existing `PHASE_STATUS.md` already had the v2 Phase board and now shows Phase 2-D as the immediate next task after Phase 2-C completion.
- Existing result template had research/ideas fields but lacked explicit files-inspected, exact-test-output, and risk/safety-check fields.

## Tests run and result

- Command: `rg -n "Non-Negotiable Safety Architecture|Endpoint Allowlist|Scope Boundaries|Dependency Discipline|Numeric and Exchange Constraint Rules|Concurrency and Idempotency|LLM Output Contract|Verification Matrix|Phase Status Update Rules|Session Result Logging|paper/binance_virtual|Research / context checked|Files inspected|Risk / safety checks" AGENTS.md pipeline/improvements/PHASE_STATUS.md pipeline/results/SESSION_RESULT_TEMPLATE.md pipeline/results/session_20260525_agents_safety_hardening.md`
- Result: passed.
- Exact output or summary: all added instruction sections and template fields were found in the intended files.

## Risk / safety checks

- Mainnet endpoint inspection: documentation rules added; no execution code changed.
- Risk gate / reduce-only / duplicate guard impact: documentation rules added; no execution code changed.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Remaining concerns

- Future implementation sessions must still enforce these rules in code and tests; this session only updated instructions.

## Checks before next task

- Start from `PHASE_STATUS.md`.
- Use `AGENTS.md` Verification Matrix for test selection.
- For execution-related changes, inspect for forbidden mainnet endpoint additions before completion.

## Phase impact

- Phase affected: all future implementation phases.
- Status change: none.
- Evidence: user-approved instruction hardening applied to bootstrap docs and result template.

## Ideas found

- `.env` should not be absolutely uneditable because prior work required env comments; instead, secret/value changes require explicit user request while comments are allowed only when requested or Phase-required.

## Applied now

- Added non-negotiable LLM/risk separation.
- Added endpoint allowlist and mainnet flag/fallback bans.
- Added scope/dependency/numeric/concurrency/LLM-output rules.
- Added change-type-specific verification matrix.
- Added richer session result fields.

## Deferred to phase

- Deferred idea: none.
- Target Phase: none.
- Reason for deferral: all approved instruction changes were documentation-level and in scope.

## Notes for PHASE_STATUS.md update

- No Phase state change. The active board remains Phase 2 with immediate next task Phase 2-D.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
