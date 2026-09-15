# Material Intake - qiaomu goal meta skill

## Source

- Date: 2026-06-16
- Source type: `link`
- Source path or reference: `https://github.com/joeseesun/qiaomu-goal-meta-skill`
- User request: Inspect this and upgrade the current Claude/Codex goal command.
- Sensitivity: `public`

## Source Summary

- Key point: `qiaomu-goal-meta-skill` turns vague work into a copy-ready `/goal` command with outcome, verification, constraints, boundaries, iteration policy, stop conditions, and pause conditions.
- Evidence:
  - Repo inspected at commit `f29e0189f2ea03392c50b4f1c7230886bd838a13`.
  - License is MIT.
  - Package contains `SKILL.md`, `references/goal-command-playbook.md`, `references/default-goal-strategy.md`, `references/interview-checklist.md`, `agents/interface.yaml`, `manifest.json`, and `scripts/lint_goal_command.py`.
  - Risk scan found no hook installer, MCP registration, credential capture, destructive commands, or external daemon. README contains `npx skills add` install guidance, but that was not used.
- Limits or uncertainty:
  - Upstream is a generic goal drafting skill. CRYPTO_PROJECT already has `docs/research/2026-08-08-frozen-surfaces/project_brain/`, `PHASE_STATUS.md`, and `/goal` execution history, so the source must be adapted rather than blindly replacing local behavior.
  - Upstream says the skill creates goal instructions and does not start work by default. In this project, `/goal` can mean execution intent, so local guardrails preserve execution after Goal Contract preflight.

## Project Relevance

- Active Phase fit: R7 workflow/tooling hygiene; supports all future broad tasks by preventing vague or unsafe execution.
- Affected modules or docs: `.claude/commands/goal.md`, `AGENTS.md`, `CLAUDE.md`, `pipeline/prompts/_SHARED_DOCTRINE.md`, `pipeline/SESSION_EXECUTION_FLOW.md`, `.claude/agents/README.md`.
- Existing local pattern to reuse: `scripts/research/task_packet.py`, `PHASE.md`, V3 PLAN, session-result evidence, representative-example doctrine.
- Conflicts with current code or policy:
  - Must not turn 대표님's direct `/goal` execution requests into draft-only responses.
  - Must not bypass no-mainnet/no-live-order, dependency install, credential, `.env`, or external-service approval gates.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Install as guarded Codex skill | Standalone `SKILL.md` with references and linter | Codex can draft stronger bounded goals | Generic defaults may conflict with CRYPTO execution semantics | Local guardrail and prompt audit | `apply now` |
| MI-002 | Add project `/goal` bridge for Claude | Source contract fields map cleanly to current `/goal` failures | Forces outcome/verification/boundaries before broad execution | Could over-ask questions if not adapted | `.claude/commands/goal.md`, prompt drift audit | `apply now` |
| MI-003 | Use linter for generated goal files | `scripts/lint_goal_command.py` checks fields/placeholders | Catches weak goal drafts | Linter fails on upstream docs with examples/placeholders; use only on real goal files | Test with a sample real goal | `apply now` |

## Apply Now

- Idea: Install `qiaomu-goal-meta-skill` and wire it into Claude/Codex goal behavior.
- Files to inspect first:
  - `/tmp/codex-skill-vet-qiaomu-goal-meta-skill/SKILL.md`
  - `/tmp/codex-skill-vet-qiaomu-goal-meta-skill/references/goal-command-playbook.md`
  - `/tmp/codex-skill-vet-qiaomu-goal-meta-skill/references/default-goal-strategy.md`
  - `/tmp/codex-skill-vet-qiaomu-goal-meta-skill/references/interview-checklist.md`
  - `/tmp/codex-skill-vet-qiaomu-goal-meta-skill/scripts/lint_goal_command.py`
- Files to change:
  - `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill/SKILL.md`
  - `.claude/commands/goal.md`
  - `AGENTS.md`
  - `CLAUDE.md`
  - `pipeline/prompts/_SHARED_DOCTRINE.md`
  - `pipeline/SESSION_EXECUTION_FLOW.md`
  - `.claude/agents/README.md`
  - `pipeline/results/session_20260616_qiaomu_goal_meta_skill.md`
- Tests / checks:
  - install path exists
  - linter passes on a real CRYPTO goal sample
  - `python3 scripts/diagnostics/prompt_drift_audit.py`

## Registry Candidates

- Candidate title: none
- Suggested impact: `Low`
- Suggested target Phase: R7 workflow/tooling hygiene
- Why it belongs there: This changes agent goal preflight and docs, not trading runtime behavior.

## Deferred To Phase

- Deferred idea: Persist generated `/goal` contracts as first-class aibrain records.
- Target Phase: R7 or future aibrain workflow improvement.
- Prerequisite: Decide whether contracts belong under `project_brain/state/backlog/`, `pipeline/results/`, or a new goal archive.
- Reason for deferral: Not needed for the current upgrade; session results already hold evidence.

## Rejected / Not Useful

- Rejected idea: Replace `docs/research/2026-08-08-frozen-surfaces/project_brain/` or `PHASE_STATUS.md` with qiaomu's generic goal strategy.
- Reason: Local repo already has stronger project-specific authority and safety rules.
- Rejected idea: Install via `npx skills add`.
- Reason: Codex skill-installer with a fixed commit is more controlled and matches existing local install practice.

## Follow-Up Questions

- Question: none for guarded install.
- Why it matters: no additional credentials, dependencies, MCP, or external services were needed.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE_STATUS updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260616_qiaomu_goal_meta_skill.md`
