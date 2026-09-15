# Material Intake - agent skill upgrade sources

## Source

- Date: 2026-06-16
- Source type: `paste` / `link`
- Source path or reference: 대표님 pasted six external skill/tool candidates: `obra/superpowers`, OpenAI Codex role plugins article, `thedotmack/claude-mem`, `Panniantong/Agent-Reach`, `abhigyanpatwari/GitNexus`, `op7418/Humanizer-zh`-style humanizer skill.
- User request: 지침과 작업 프로세스, 서브에이전트가 skill을 제대로 활용하도록 업그레이드. Do not blindly install.
- Sensitivity: `public`

## Source Summary

- Key point: 대표님 wants agent work to become skill-aware: use strong installed skills, route tasks to the right plugin/connector/subagent, and learn from popular external skill systems.
- Evidence:
  - Superpowers: methodology and composable skills for coding agents.
  - OpenAI role plugins: role-specific plugins/apps/skills for non-code workflows.
  - claude-mem: persistent memory across sessions.
  - Agent-Reach: capability layer for web/social/video/RSS routing and `doctor` checks.
  - GitNexus: code graph / MCP-style repo intelligence.
  - Humanizer-zh: public prose cleanup.
- Limits or uncertainty: star counts and community reputation are source claims and may drift. External installs require AGENTS.md external skill/plugin/MCP vetting. On 2026-06-16, low-risk individual `SKILL.md` installs were performed first; then Agent-Reach was re-vetted and installed core-only with Exa MCP. claude-mem and GitNexus were rejected for this project after file-level review.

## Project Relevance

- Active Phase fit: R7 hygiene / agent workflow governance; also supports all future phase work by improving routing.
- Affected modules or docs: `AGENTS.md`, `pipeline/prompts/_SHARED_DOCTRINE.md`, `pipeline/SESSION_EXECUTION_FLOW.md`, `.claude/agents/README.md`.
- Existing local pattern to reuse: installed skill routing, role-based subagents, `docs/research/2026-08-08-frozen-surfaces/project_brain/` memory, Codex review, Browser/playwright, Documents/Presentations/Spreadsheets/pdf, security skills.
- Conflicts with current code or policy: external installs are explicit-approval actions; cookie/token tools and MCP/daemon/hook installers need security and supply-chain review first.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Add skill-first routing map to AGENTS.md | Source lists multiple skill families; local AGENTS had only a short installed-skill list | Agents stop inventing custom workflows when a skill exists | Overclaiming uninstalled external tools | `rg` confirmation + prompt drift audit | `apply now` |
| MI-002 | Add external skill candidates as reference-only until vetted | Source names five third-party repos/tools | Lets future agents learn from them without unsafe install | Prompt injection, deps, hooks, cookies, daemons, MCP registration | 8-category vetting before install | `apply now` |
| MI-003 | Update shared subagent doctrine with skill-aware routing | Subagents currently share doctrine but not skill/tool routing | Researcher/coder/QA choose installed skills consistently | Subagents may claim unavailable tools | prompt drift audit | `apply now` |
| MI-004 | Install Agent-Reach core for social/video/web research | Agent-Reach README and `agent-reach doctor --json` route channels and show active backend | Better GitHub/YouTube/Bilibili/V2EX/RSS/Exa/Web research | Cookie/token storage and account bans if optional login channels are enabled | Install core only; no cookie auto-import; verify doctor | `apply now` |
| MI-005 | Consider GitNexus for code graph work | GitNexus README describes repo indexing and multi-repo MCP registry | Impact analysis on large legacy codebases | PolyForm Noncommercial license, dependency install, `.gitnexus` index, global registry, AGENTS/CLAUDE injection, MCP config | License/scope review | `reject for this project` |
| MI-006 | Keep built-in memory/aibrain as primary memory | claude-mem overlaps with existing Codex memory + aibrain; plugin hooks run across SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Stop | Avoid duplicate memory systems and privacy risks | Capturing sensitive logs/secrets, background worker, local DB, upstream model summarization, OAuth/keychain reads | Privacy/storage review | `reject` |
| MI-007 | Install low-risk individual methodology skills | Superpowers skills are standalone `SKILL.md` files when installed individually | Adds repeatable TDD/debug/verify/review workflow without hooks/MCP | Some Superpowers skills conflict with direct-execution preference | Install only selected skills, keep AGENTS.md superior | `apply now` |
| MI-008 | Install Humanizer-zh only for public prose cleanup | Humanizer root has a single `SKILL.md` and README | Better public prose cleanup | Could soften technical truth if misused | Route only for prose, not evidence/safety docs | `apply now` |

## Apply Now

- Idea: Update existing instructions so agents use installed skills/plugins/connectors first and treat external candidates as vetting-gated references.
- Files to inspect first: `AGENTS.md`, `pipeline/prompts/_SHARED_DOCTRINE.md`, `pipeline/SESSION_EXECUTION_FLOW.md`, `.claude/agents/README.md`.
- Files to change: same files plus this intake record.
- Tests / checks: `python3 scripts/diagnostics/prompt_drift_audit.py`; `python3 scripts/aibrain_manifest.py --verify` if engine files touched.
- Installed 2026-06-16:
  - `obra/superpowers` individual skills only from inspected commit `8cf39006140a743dce31ba4046fceab90cc214e6`: `writing-plans`, `executing-plans`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`, `requesting-code-review`, `receiving-code-review`.
  - `op7418/Humanizer-zh` as `humanizer-zh` from inspected commit `91f3d394db8419c20d67ebe22a96cf8fee0a404b`.
  - `Panniantong/Agent-Reach` core from inspected commit `71b85f8b978d8a8c5febd7152c602d2d4a5d2eea`: Python venv `/Users/ljm/.agent-reach-venv`, wrappers `/Users/ljm/.local/bin/agent-reach` and `/Users/ljm/.local/bin/yt-dlp`, Codex skill `/Users/ljm/.codex/skills/agent-reach`, Exa MCP config `config/mcporter.json`.

## Registry Candidates

- Candidate title: External skill candidate vetting and optional install plan
- Suggested impact: `Moderate`
- Suggested target Phase: R7 workflow/tooling hygiene
- Why it belongs there: It changes agent tooling and workflow, not trading behavior.

## Deferred To Phase

- Deferred idea: Agent-Reach optional login channels: Twitter, Reddit, Xiaohongshu, Xueqiu, LinkedIn.
- Target Phase: explicit platform-research task only.
- Prerequisite: 대표님 explicitly requests that platform, then review account/cookie/proxy risk and use a secondary account when possible.
- Reason for deferral: Optional channels can require cookies, browser session reuse, platform account risk, or extra MCP/services.
- Update 2026-06-16: 대표님 explicitly requested Twitter connection. Twitter is no longer deferred:
  `twitter-cli==0.8.5` is installed in `/Users/ljm/.agent-reach-venv`, `/Users/ljm/.local/bin/twitter`
  points to it, and `agent-reach doctor --json` reports `twitter.active_backend=twitter-cli`.
  Use Twitter read-only commands by default; write actions remain explicit-request only.
- Deferred idea: claude-mem installation.
- Target Phase: explicit memory/privacy tooling session only.
- Prerequisite: storage/privacy review, token/keychain review, hook/daemon review, overlap check against Codex memory + `docs/research/2026-08-08-frozen-surfaces/project_brain/`.
- Reason for deferral: It registers memory hooks/MCP/worker-style behavior and overlaps with existing project memory.

## Rejected / Not Useful

- Rejected idea: Blindly install all six tools now.
- Reason: Violates `AGENTS.md` external skill/plugin/MCP vetting gate and could duplicate existing local capabilities.
- Rejected idea: Install Superpowers full plugin/hooks immediately.
- Reason: Individual skills provide the useful workflow guidance without adding plugin hooks or overriding project-specific execution rules.
- Rejected idea: Install claude-mem in CRYPTO_PROJECT now.
- Reason: File-level review showed Codex hooks on SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Stop, worker startup, local observation DB, upstream model summarization path, and Claude OAuth/keychain read surface. The repo already has Codex memory + `aibrain`.
- Rejected idea: Install GitNexus in CRYPTO_PROJECT now.
- Reason: File-level review showed PolyForm Noncommercial license plus setup/analyze surfaces that can write `.gitnexus/`, `~/.gitnexus/registry.json`, AGENTS/CLAUDE/skills, and MCP config. This trading project cannot treat noncommercial license scope as safe by default.

## Follow-Up Questions

- Question: 대표님 wants any Agent-Reach login-channel tooling enabled for a specific platform?
- Why it matters: Installation changes local environment and may store credentials or register MCP/hooks.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE_STATUS updated: `no`
- Session result referencing this intake: pending
- Local Codex skills installed: `yes`
- Agent-Reach core installed: `yes`
- GitNexus installed: `no`
- claude-mem installed: `no`
