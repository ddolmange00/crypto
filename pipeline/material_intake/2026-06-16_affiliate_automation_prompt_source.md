# Material Intake - affiliate automation prompt article

## Source

- Date: 2026-06-16
- Source type: `paste`
- Source path or reference: `/Users/ljm/.codex/attachments/99b4b05b-c350-4fa5-b14e-4871bc93e59a/pasted-text.txt`
- User request: "이거도 읽어봐"
- Sensitivity: `public`

## Source Summary

- Key point: The article describes a Claude Skills + MCP + cron workflow for high-ticket affiliate marketing. It is not a direct trading-system design, but it contains reusable workflow patterns: reverse-calculating targets, scoring candidates, persona/offer fit, batch content production, MCP-backed data collection, scheduled reporting, failure detection, compliance checks, and human final review.
- Evidence:
  - The source is organized into 10 chapters and about 40 prompt patterns.
  - It emphasizes "not magic, but design": target decomposition, repeated production, metrics, automation, and final human gate.
  - It explicitly warns that automating bad design only scales bad output.
- Limits or uncertainty:
  - Revenue claims and affiliate-specific tactics are source claims, not verified local evidence.
  - Japanese legal/compliance examples are affiliate-domain specific and should not be imported as trading compliance guidance.
  - Prompts are broad examples; per project doctrine, they are inspiration for a common workflow, not direct implementation targets.

## Project Relevance

- Active Phase fit: R7 workflow/tooling hygiene and future reporting/review automation; some ideas may support Phase 6-S shadow review discipline.
- Affected modules or docs: none changed by this intake alone.
- Existing local pattern to reuse: `docs/research/2026-08-08-frozen-surfaces/project_brain/`, `pipeline/results/session_*`, `pipeline/board/`, `agent-reach`, `insane-search`, `jupyter-notebook`, scheduled/review scripts, and human approval gates.
- Conflicts with current code or policy:
  - Cron/autonomous execution must not start live/runtime collectors, mutate `.env`, publish externally, or trade.
  - Any Notion/Sheets/Slack publishing or connector write action still requires explicit 대표님 approval.
  - Content/marketing automation patterns must not weaken trading safety, verification, or no-mainnet rules.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Goal reverse calculator for trading-system progress | Source uses LTV reverse calculation to turn monthly target into required unit metrics | Convert broad goals into concrete evidence targets, e.g. trades, net-R samples, readiness gates | Bad targets can distort trading behavior if treated as performance optimization | Map to existing Phase board and risk metrics, not live PnL promises | `Phase defer` |
| MI-002 | Candidate scoring matrix before implementation | Source scores niches by value/risk/demand/saturation | Improve strategy/candidate intake by scoring expected edge, evidence availability, risk, and testability | Could become subjective if not tied to local data | Use current candidate/backtest/shadow evidence only | `REGISTRY candidate` |
| MI-003 | Scheduled report/failure-detection pattern | Source proposes weekly SERP watcher, monthly P&L reporter, failure detection loop | Useful for weekly trade review, shadow metrics drift, stale data, low-activity causes | Must remain read-only and not auto-change policy | Check existing scripts and dashboard/report pipeline first | `Phase defer` |
| MI-004 | Compliance guard before publishing/acting | Source has compliance checks before public content | Analogous to trading safety gate before execution/policy changes | Affiliate laws do not map directly to trading risk | Reuse as "risk/safety invariant review", not legal compliance | `already partially implemented` |
| MI-005 | Human final gate is mandatory | Source warns not to remove human final check | Reinforces no auto policy changes, no mainnet, no unreviewed learning-loop activation | None if kept as safety rule | Already covered by AGENTS no-mainnet and approval gates | `already implemented` |
| MI-006 | Affiliate content prompts and LINE funnel automation | Source gives SNS/note/LINE/LP prompts | Not relevant to CRYPTO_PROJECT trading engine | Could distract from accepted v3 path | No project implementation | `reject` |

## Apply Now

- Idea: none.
- Files to inspect first: none beyond source file for this read-only intake.
- Files to change: this intake record only.
- Tests / checks: no runtime/code validation needed; source was read and classified.

## Registry Candidates

- Candidate title: Strategy/candidate intake scoring matrix
- Suggested impact: `Moderate`
- Suggested target Phase: Phase 4-C / R7 tooling, only after current accepted v3 critical path remains intact
- Why it belongs there: It could reduce narrow example-driven work by forcing each candidate to declare goal, evidence, risk, producer/consumer path, tests, and promotion criteria before implementation.

## Deferred To Phase

- Deferred idea: Read-only scheduled review/failure-detection loop for weekly trade review and shadow metrics drift.
- Target Phase: R7 cleanup/observability or Phase 6-S shadow review.
- Prerequisite: inspect existing weekly review, dashboard, ledger, and shadow readiness scripts.
- Reason for deferral: Useful, but should not interrupt the current architecture-first correction and accepted v3 path.

## Rejected / Not Useful

- Rejected idea: Directly implement affiliate marketing prompts, LINE funnel automation, LP AB variants, or revenue claims.
- Reason: Different domain; not part of trading bot architecture or safety-critical roadmap.
- Rejected idea: Use cron to autonomously run trading/policy changes.
- Reason: Project rules require no mainnet/live execution and no unreviewed policy changes.

## Follow-Up Questions

- Question: none for this read-only intake.
- Why it matters: this source can be mined later if 대표님 asks for workflow automation or reporting redesign.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE_STATUS updated: `no`
- Session result referencing this intake: none
