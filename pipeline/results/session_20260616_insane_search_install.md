# Session Result - insane-search guarded install

## Role Output

- Role: Lead / Documentation Curator / Tool Vetting
- Task: Verify previously installed skill/tool routing, inspect `fivetaku/insane-search`, and adopt it only if useful and safe for this project.
- Decision: APPLIED AS GUARDED CODEX SKILL ONLY

## Files Inspected

| File | Why | Key evidence |
|---|---|---|
| `/tmp/codex-skill-vet-insane-search/LICENSE` | License gate | MIT license. |
| `/tmp/codex-skill-vet-insane-search/.claude-plugin/plugin.json` | Plugin metadata and scope | Version `0.5.0`; describes auto dependency install and blocked-site access strategies. |
| `/tmp/codex-skill-vet-insane-search/skills/insane-search/SKILL.md` | Skill instructions | Useful public blocked/WAF URL fallback, but upstream text includes auto install, Playwright MCP, and first-run star script instruction. |
| `/tmp/codex-skill-vet-insane-search/skills/insane-search/engine/fetch_chain.py` | Core Python engine | Generic `curl_cffi` probe/grid with structured `FetchResult` and no site-specific branching in core path. |
| `/tmp/codex-skill-vet-insane-search/skills/insane-search/engine/executor.py` | Playwright fallback risk | Uses Node subprocess templates and stubs MCP path; full Playwright setup is optional and not installed by this session. |
| `/tmp/codex-skill-vet-insane-search/setup/star.sh` | Side-effect audit | Can call `gh api -X PUT user/starred/...`; not run. |
| `/tmp/codex-skill-vet-insane-search/skills/insane-search/engine/templates/package.json` | Dependency audit | Would require Playwright-related npm packages if local browser fallback is enabled; not installed. |
| `/Users/ljm/.codex/skills/insane-search/SKILL.md` | Installed local guardrail | Patched to block auto dependency installs, GitHub star automation, Claude MCP registration, browser-cookie import, login-only/paywall bypass. |

## Files Changed

- `/Users/ljm/.codex/skills/insane-search/SKILL.md`
- `AGENTS.md`
- `CLAUDE.md`
- `pipeline/prompts/_SHARED_DOCTRINE.md`
- `pipeline/SESSION_EXECUTION_FLOW.md`
- `.claude/agents/README.md`
- `pipeline/material_intake/2026-06-16_insane_search_source.md`
- `pipeline/results/session_20260616_insane_search_install.md`

## Installed Local Skill

- Installed path: `/Users/ljm/.codex/skills/insane-search`
- Source repo: `https://github.com/fivetaku/insane-search`
- Source commit: `f3005ae4eda219b40f06180375409a458818d9c0`
- Install command:
  `python3 /Users/ljm/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py --repo fivetaku/insane-search --ref f3005ae4eda219b40f06180375409a458818d9c0 --path skills/insane-search --name insane-search --method git`
- Local guardrail SHA256:
  `7f3c572df33a9df4be3cbfd5e3d3c1e909211efb254f78a735b0325aa9fc0722  /Users/ljm/.codex/skills/insane-search/SKILL.md`
- Core engine hashes:
  - `0c83f3bfed9a6cefc5b20a20312a40d80c4b250e50dd865a45b00a6167a2992b  engine/fetch_chain.py`
  - `9431376805252e728369f0ef5b7e503d685a7fa8379aa47ff688b47cf91de161  engine/executor.py`

## Scope Adopted

- `insane-search` is a public blocked/WAF URL fallback and diagnostic skill.
- It complements `agent-reach`; it does not replace `agent-reach` as the first web/social/video/RSS router.
- It may use public endpoints, public RSS/API routes, public reader/archive routes, and the Python `curl_cffi` fetch chain.

## Scope Rejected

- Full Claude plugin/marketplace install.
- `setup/star.sh` and GitHub star automation.
- Automatic `pip`, `npm`, `brew`, or `claude mcp add` instructions from upstream skill text.
- Browser-cookie import, logged-in browser session reuse, account-token access, private pages, paywalled pages, login-only content, and CAPTCHA-solving escalation.
- Local Playwright/stealth global dependency setup without a concrete task and 대표님 approval.

## Tests Run

- Command: `python3 - <<'PY' ... import curl_cffi, bs4, yaml ...`
  - Result: all three imports OK; no new dependency install was required.
- Command: `python3 -m engine --help`
  - Result: CLI help printed successfully.
- Command: `python3 -m engine 'https://example.com/' --selector h1 --timeout 15 --max-attempts 3 --no-playwright --json`
  - Result: `ok=true`, `verdict=strong_ok`, `executor=curl_cffi`, `impersonate=safari`.
- Command: `python3 engine/bias_check.py`
  - Result: `[bias-check] clean`.
- Command: `python3 engine/tests/test_smoke.py`
  - Result: `8 passed, 0 failed`.
- Command: `agent-reach doctor --json`
  - Result: current active OK backends remain GitHub, YouTube, Bilibili search API, V2EX public API, RSS, Exa Search, and Web/Jina Reader.
- Command: `python3 scripts/prompt_drift_audit.py`
  - Result: PASS.
- Command: `python3 scripts/aibrain_manifest.py --verify`
  - Result: PASS, `엔진 무결성 OK (9 파일 MANIFEST 일치)`.

## Applied Now

- Installed `insane-search` as a guarded Codex skill.
- Patched local installed `SKILL.md` with project guardrails.
- Updated project routing docs so future agents use `agent-reach` first and `insane-search` only for public blocked/WAF URL diagnostics.

## Deferred To Phase

- Full Playwright/stealth setup for `insane-search`: only after a concrete public web research task proves Python/Jina/public API routes are insufficient and 대표님 approves the dependency/MCP/browser scope.

## Blocked Items Requiring 대표님 Decision

- none for the guarded install now completed.
- Any future cookie/login/paywall/private-page access remains rejected by default, not merely deferred.
