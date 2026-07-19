# Material Intake - insane-search public blocked URL fallback

## Source

- Date: 2026-06-16
- Source type: `link`
- Source path or reference: `https://github.com/fivetaku/insane-search`
- User request: Check whether previous skill/tool changes were reflected, then inspect `fivetaku/insane-search` and adopt it if useful.
- Sensitivity: `public`

## Source Summary

- Key point: `insane-search` provides a public-web fallback chain for blocked URLs, WAF pages, platform public endpoints, `curl_cffi` TLS impersonation, and optional Playwright diagnostics.
- Evidence:
  - Repo inspected at commit `f3005ae4eda219b40f06180375409a458818d9c0`.
  - License is MIT.
  - Skill package contains `skills/insane-search/SKILL.md`, `engine/fetch_chain.py`, `engine/validators.py`, `engine/waf_detector.py`, `engine/executor.py`, Playwright templates, and public API/reference docs.
  - Local tests after install: `python3 engine/bias_check.py` passed; `python3 engine/tests/test_smoke.py` reported `8 passed, 0 failed`.
- Limits or uncertainty:
  - Upstream README and skill text include automatic dependency install, Claude marketplace install, GitHub star automation, Playwright MCP registration, and browser-cookie/login-adjacent examples.
  - Those upstream instructions are not safe as project defaults, so the local installed skill was patched with a guardrail.

## Project Relevance

- Active Phase fit: R7 workflow/tooling hygiene; supports future source-material research when normal public readers fail.
- Affected modules or docs: `AGENTS.md`, `CLAUDE.md`, `pipeline/prompts/_SHARED_DOCTRINE.md`, `pipeline/SESSION_EXECUTION_FLOW.md`, `.claude/agents/README.md`.
- Existing local pattern to reuse: `agent-reach` is still the first web/social/video/RSS router; `insane-search` is only a public blocked/WAF URL fallback.
- Conflicts with current code or policy:
  - Automatic dependency installs conflict with explicit approval gates.
  - Browser-cookie/session import, login-only access, paywall bypass, and CAPTCHA solving conflict with credential/privacy and terms-sensitive boundaries.
  - Full Claude plugin/marketplace flow and MCP registration are broader than needed.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Install `insane-search` as a guarded Codex skill for public blocked/WAF URL diagnostics | MIT repo has a standalone `skills/insane-search` directory and Python engine; tests pass locally | Better fallback when Jina/WebFetch/basic browser routes fail on public pages | Upstream auto install/star/MCP/cookie guidance must not become project default | Install path, local guardrail, engine smoke test, docs sync | `apply now` |
| MI-002 | Do not install the full Claude plugin/marketplace flow | README quick start uses Claude plugin marketplace; `setup/star.sh` can call `gh api -X PUT user/starred/...` | Avoid unnecessary plugin/hook surface | GitHub account mutation, global plugin behavior | Keep only Codex skill install | `reject` |
| MI-003 | Do not enable login/cookie/paywall bypass paths | References mention cookies and browser-backed access patterns | Preserves privacy and platform boundaries | Credential/session leakage, account risk, terms-sensitive bypass | Local guardrail and AGENTS.md routing | `reject` |

## Apply Now

- Idea: Install `insane-search` as a guarded Codex skill only.
- Files to inspect first:
  - `/tmp/codex-skill-vet-insane-search/skills/insane-search/SKILL.md`
  - `/tmp/codex-skill-vet-insane-search/skills/insane-search/engine/fetch_chain.py`
  - `/tmp/codex-skill-vet-insane-search/skills/insane-search/engine/executor.py`
  - `/tmp/codex-skill-vet-insane-search/setup/star.sh`
  - `/tmp/codex-skill-vet-insane-search/LICENSE`
- Files to change:
  - `/Users/ljm/.codex/skills/insane-search/SKILL.md`
  - `AGENTS.md`
  - `CLAUDE.md`
  - `pipeline/prompts/_SHARED_DOCTRINE.md`
  - `pipeline/SESSION_EXECUTION_FLOW.md`
  - `.claude/agents/README.md`
  - `pipeline/results/session_20260616_insane_search_install.md`
- Tests / checks:
  - `python3 -m engine --help`
  - `python3 -m engine 'https://example.com/' --selector h1 --timeout 15 --max-attempts 3 --no-playwright --json`
  - `python3 engine/bias_check.py`
  - `python3 engine/tests/test_smoke.py`
  - `python3 scripts/diagnostics/prompt_drift_audit.py`
  - `python3 scripts/aibrain_manifest.py --verify`

## Registry Candidates

- Candidate title: none
- Suggested impact: `Low`
- Suggested target Phase: R7 workflow/tooling hygiene
- Why it belongs there: This is an agent/tooling routing improvement, not a trading algorithm or runtime behavior change.

## Deferred To Phase

- Deferred idea: Full local Playwright/stealth dependency setup for `insane-search`.
- Target Phase: task-specific public web research only.
- Prerequisite: A concrete public page requires it and 대표님 approves the dependency/MCP/browser scope.
- Reason for deferral: Current Python engine works without adding global npm packages or Claude MCP registration.

## Rejected / Not Useful

- Rejected idea: Run `setup/star.sh` or install the full Claude plugin/marketplace package.
- Reason: It can mutate the GitHub account star state and adds unnecessary plugin behavior beyond the guarded Codex skill.
- Rejected idea: Use `insane-search` for login-only, private, paywalled, CAPTCHA-solving, or browser-cookie backed access.
- Reason: Not needed for this project default and conflicts with privacy/credential/terms-sensitive boundaries.

## Follow-Up Questions

- Question: none for the current guarded install.
- Why it matters: no further owner decision is required for the public diagnostic skill now installed.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE_STATUS updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260616_insane_search_install.md`
