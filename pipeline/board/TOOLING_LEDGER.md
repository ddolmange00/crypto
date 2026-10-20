# TOOLING LEDGER — 도구·스킬 도입 이력 원장 (AGENTS.md 이동분)

> 2026-07-02 AGENTS.md 다이어트로 이동한 **이력 서사**(도입일·커밋 SHA·검증출력·rationale·사고사례) 원장.
> **현행 라우팅 1줄은 AGENTS.md §Current Skill / Plugin Capability Map** — 이 파일은 근거·이력 조회용.
> (구 Codex/GPT-5.5 운영론은 원장 이동이 아니라 삭제 — git 이력 `.claude/rules/codex_delegation.md` 참조.)

---

## 1. 설치 기록 (Installed external-skill source record, 2026-06-16)

- `obra/superpowers` inspected commit: `8cf39006140a743dce31ba4046fceab90cc214e6`.
- Installed paths: `/Users/ljm/.codex/skills/writing-plans`,
  `/Users/ljm/.codex/skills/executing-plans`,
  `/Users/ljm/.codex/skills/test-driven-development`,
  `/Users/ljm/.codex/skills/systematic-debugging`,
  `/Users/ljm/.codex/skills/verification-before-completion`,
  `/Users/ljm/.codex/skills/requesting-code-review`,
  `/Users/ljm/.codex/skills/receiving-code-review`.
- `op7418/Humanizer-zh` inspected commit: `91f3d394db8419c20d67ebe22a96cf8fee0a404b`.
- Installed path: `/Users/ljm/.codex/skills/humanizer-zh`.
- `Panniantong/Agent-Reach` inspected commit: `71b85f8b978d8a8c5febd7152c602d2d4a5d2eea`.
- Installed paths: `/Users/ljm/.agent-reach-venv`, `/Users/ljm/.local/bin/agent-reach`,
  `/Users/ljm/.local/bin/yt-dlp`, `/Users/ljm/.codex/skills/agent-reach`, `config/mcporter.json`.
- Verified active Agent-Reach channels after install: GitHub, YouTube, Bilibili search API, V2EX,
  RSS, Exa Search, and Web/Jina Reader.
- Twitter/X enabled after 대표님 request on 2026-06-16: `twitter-cli==0.8.5` installed into
  `/Users/ljm/.agent-reach-venv`, `/Users/ljm/.local/bin/twitter` symlinked to the venv entrypoint,
  and `agent-reach doctor --json` returned `twitter.status=ok`, `twitter.active_backend=twitter-cli`.
  Verified read-only commands: `twitter status`, `twitter user @OpenAI --yaml`, and
  `twitter user-posts @OpenAI -n 2 --yaml`. No separate `/Users/ljm/.agent-reach/twitter.env`
  was created in that session.
- `fivetaku/insane-search` inspected commit: `f3005ae4eda219b40f06180375409a458818d9c0`.
- Installed path: `/Users/ljm/.codex/skills/insane-search`.
- Local guardrail patch SHA256 for `SKILL.md` after install:
  `7f3c572df33a9df4be3cbfd5e3d3c1e909211efb254f78a735b0325aa9fc0722`.
- Verified `insane-search` engine checks after install: dependency imports `curl_cffi`, `bs4`,
  and `yaml` were already available; `python3 -m engine --help` succeeded; `python3 -m engine
  'https://example.com/' --selector h1 --timeout 15 --max-attempts 3 --no-playwright --json`
  returned `ok=true`, `verdict=strong_ok`; `python3 engine/bias_check.py` passed; and
  `python3 engine/tests/test_smoke.py` reported `8 passed, 0 failed`.
- `joeseesun/qiaomu-goal-meta-skill` inspected commit: `f29e0189f2ea03392c50b4f1c7230886bd838a13`.
- Installed path: `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill`.
- Local guardrail: installed `SKILL.md` patched so CRYPTO_PROJECT `/goal` keeps execution intent,
  writes a Goal Contract first, then executes unless a pause condition is triggered.
- Claude slash-command bridge: `.claude/commands/goal.md`.

## 2. 미설치 후보표 (External Skill Candidates — not approved for blind install)

| Candidate | Possible value | Default action |
|---|---|---|
| `obra/superpowers` | Agentic engineering workflow, specs, TDD, self-review | Partial install complete: individual skills only. Full plugin/hooks remain not installed. |
| OpenAI role-specific plugins | Business apps, role workflows, 62 apps / 110 skills per OpenAI announcement | Use installed OpenAI/GitHub/Google Drive/Notion/Documents/Sheets/Slides capabilities first; install/request role plugin only when a task needs it. |
| `thedotmack/claude-mem` | Persistent memory across agent sessions | Not installed after vetting. Its hook config runs at SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, and Stop; starts a worker; stores observations/transcripts/summaries; and reads Claude Code OAuth/keychain context. This duplicates built-in memory + `aibrain` while expanding privacy and hook risk. |
| `Panniantong/Agent-Reach` | Web/social/video/RSS access routing and doctor checks | Installed as core-only: `/Users/ljm/.agent-reach-venv`, `/Users/ljm/.local/bin/agent-reach`, `/Users/ljm/.codex/skills/agent-reach`, and `config/mcporter.json` Exa MCP. Do not auto-import cookies or install login-channel tooling without a task-specific reason. |
| `fivetaku/insane-search` | Public blocked/WAF URL fallback, public endpoint index, `curl_cffi` fetch-chain diagnostics | Installed as guarded skill only at `/Users/ljm/.codex/skills/insane-search` after vetting. Full Claude plugin/marketplace flow, `setup/star.sh`, GitHub star automation, Playwright MCP registration, global npm/brew installs, browser-cookie import, login-only/paywall bypass, and implicit dependency installs are disabled by the local guardrail. |
| `joeseesun/qiaomu-goal-meta-skill` | Turn vague work into copy-ready `/goal` contracts with verification, boundaries, iteration, stop/pause rules | Installed as guarded skill only at `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill`. Adopted as a goal-contract upgrade, not as a replacement for `PHASE.md`, `01_flow_V3/PLAN.md`, or direct execution when 대표님 asks to proceed. |
| `abhigyanpatwari/GitNexus` | Code graph / graph RAG / impact analysis | Not installed after vetting. Blocking causes: PolyForm Noncommercial license, setup/analyze can write `.gitnexus/`, `~/.gitnexus/registry.json`, AGENTS/CLAUDE/skills, and MCP config. Use only if 대표님 separately accepts license/scope. |
| `op7418/Humanizer-zh` or equivalent | Public prose cleanup for Chinese/Korean-style AI artifacts | Installed as `humanizer-zh`; not for technical truth, evidence, or safety docs. |

## 3. Skill Capability Map — 이력 셀 원문 (도입근거·검증출력·rationale)

### goal / bounded execution contract
Installed 2026-06-16 as a guarded skill (`qiaomu-goal-meta-skill`). Use it to turn vague work into a Goal Contract with outcome, verification, constraints, boundaries, iteration policy, stop/pause conditions, and evidence record path. In this repo `/goal` still means execution intent when 대표님 asks to proceed; the contract is the preflight, not a replacement for execution.

### Large-codebase orientation / dependency mapping
GitNexus is not installed because its checked source is PolyForm Noncommercial and its setup/analyze path can inject repo context files plus global index/registry state.

### Senior engineering workflow / TDD / self-review
Superpowers-derived skills installed 2026-06-16 as individual skills only, not the full Superpowers plugin/hooks. These skills are subordinate to AGENTS.md, Phase scope, and representative-example doctrine.

### Long-term memory / session continuity
claude-mem is an external candidate. Current repo memory is authoritative only after live verification.

### Web/social/video/source-material research (verified live 2026-06-16 / 재검증 2026-06-20)
Deep research chain: Exa semantic search → full-content fetch → blocked-URL fallback → cited synthesis. (1) `exa.web_search_exa` / `web_fetch_exa` via mcporter (`mcporter call 'exa.web_search_exa(query: "...", numResults: N)'`) — semantic "describe the ideal page" search, not keywords; (2) `agent-reach` channels (web=Jina Reader full-page extract, youtube transcripts, rss, bilibili, github, twitter); (3) `insane-search` for 402/403/WAF/empty-SPA blocked URLs; (4) `deep-research` skill to fan-out + adversarially verify + produce a cited report; plus built-in web search/browser, `openai-docs` for OpenAI, `playwright` for browser QA. Agent-Reach installed 2026-06-16 as core CLI + skill + Exa MCP config; Exa MCP confirmed healthy via mcporter (2 tools, live query returned clean dated content). It is reached through `mcporter`/the agent-reach skill, **not** a Claude-native `mcp__exa__*` tool, and `mcp.exa.ai` is a shared hosted endpoint (assume rate limits). Twitter enabled via `twitter-cli` 2026-06-16 after 대표님 request, read-only by default: use `feed`, `tweet`, `article`, `user-posts`, `user`, `search`, and `likes ddolmange00` (own likes only — X made likes private since 2024-06); do not use post/like/follow/retweet/bookmark/delete unless 대표님 explicitly asks. `insane-search` installed 2026-06-16 as a guarded skill only. Post-Codex-sunset (~2026-06-23): deep external research routes to this Exa + `deep-research` chain (Claude-autonomous) as primary, instead of owner ChatGPT-web — that frees the scarce manual GPT-web channel for model-independent code review only. Other cookie/login channels, paywall/login bypass, Claude marketplace install, Playwright MCP registration, and automatic dependency install remain locked unless a task explicitly needs and 대표님 approves them.

### Natural Korean/Chinese/public prose cleanup
`humanizer-zh` installed 2026-06-16. Use only for public prose cleanup; never use it to hide factual uncertainty, remove citations, or soften safety findings.

### Decision quality / thinking-* skills
Borrowed from aibrain library 2026-06-26 (pure markdown, vetted). Route by decision type: **`thinking-bayesian`/`thinking-probabilistic`** = read any IC/AUC/win-rate/backtest/cohort number base-rate-first, give a range not a point, update on evidence (anti-pattern fix for the 2026-06-26 shadow-88% misdiagnosis — anchoring on a vivid number without the base rate/path check); **`thinking-margin-of-safety`** = size SL/leverage/risk-cap/kill-threshold buffers to the cost of being wrong; **`thinking-via-negativa`** = before adding a gate/layer ask what to *remove* — for over-blocking entry gates (dormant audit, entry-gate score-ensemble rebuild), **never** the 4 code guards / RR<1 / SL / risk-cap; **`thinking-reversibility`** = shadow/testnet actions are two-way doors (fire fast), learning-param/irreversible deletes are one-way (deliberate); **`thinking-opportunity-cost`** = backlog/slice prioritization incl. the do-nothing cost; **`thinking-debiasing`** = sunk-cost/confirmation self-check inside long campaigns. Added 2026-06-26 (same aibrain library): **`thinking-systems`** = debugging emergent behavior where a fix in one module (signal↔risk↔broker↔learning_loop) breaks another — map the system, trace causes, don't patch one component in isolation; **`thinking-feedback-loops`** = a metric runs away / oscillates / resists change (loss-spiral, churn loop, kill-switch trip cascade) — find the reinforcing/balancing loop + delay driving it; **`thinking-second-order`** = before any risk/sizing/gate change ask "and then what?" across horizons (a tighter SL → more re-entries → more fees; a block → starves supply); **`thinking-ooda`** = live-incident / moving-target debugging (bot mis-firing, fill anomaly) — act on ~70% confidence for reversible moves, then re-observe.
> 2026-10-21: 프로젝트 사본 `.claude/skills/thinking-*` 11개는 제거했다(정민님 지시). 같은 모델은 전역 `thinking-models` 스킬로 연다 — 라우터가 `references/thinking-<이름>.md`로 보낸다. 사본에만 있던 via-negativa 안전 경계(실주문 차단·kill switch·심볼 제한·주문 단일 경로·RR<1·SL·risk-cap 제거 금지)는 전역판 머리에 흡수했다.

### Production observability / instrumentation
`observability-and-instrumentation` borrowed from aibrain library 2026-06-26 (agent-skills pack, pure markdown, vetted). Use when adding logging/metrics/tracing/alerting or shipping any feature that runs in the live bot and needs evidence it works — write telemetry alongside the feature, not after. Pairs with the diagnose_*/monitor_* scripts pattern already in `scripts/`.

### Security hardening / untrusted input / secret handling
`security-and-hardening` borrowed from aibrain library 2026-06-26 (agent-skills pack). Use when touching API keys, Binance endpoints, broker adapters, external input (news/social feeds), or secret logging. Subordinate to the 4 code guards (mainnet leak / kill-switch / symbol limit / lookahead) — it complements, never relaxes, them.

### High-stakes adversarial self-review
`doubt-driven-development` borrowed from aibrain library 2026-06-26 (agent-skills pack). With Codex gone (~2026-06-23), this is the in-flight posture for review_priority work (execution/risk/sizing/SL/gate/learning_loop): materialize a fresh-context reviewer biased to **disprove** before a non-trivial decision stands, while course-correction is still cheap. Honest limit: still Claude — context-independent, not model-independent (shares lead blind spots). For S0 (real-money leak / kill-switch bypass / lookahead) a model-independent channel (`/indie-review` or owner ChatGPT-web) is still preferable when available.

### Model-independent adversarial code review (`/indie-review`)
Installed 2026-06-26 to restore the model-independent channel lost when Codex(gpt-5.5) sunset (~2026-06-23). `scripts/llm/independent_review.py` (non-Claude). **Default `--provider local` = ollama `deepseek-r1:7b`** (zero exfiltration, free, no key); opt-in `--provider groq` = `llama-3.3-70b-versatile` (external send). Usage: `python3 scripts/llm/independent_review.py <files|--diff> --focus order-path|learning-loop|signal-side|general --context "..."`. **STANDING POLICY: LOCAL-ONLY** (deepseek-r1, private code never leaves the machine). Live test 2026-06-26 showed the reasoning model gives focused, checkable findings vs llama-70b's scattershot hallucinations. **External (`--provider groq`) is NOT used** — 대표님 judged 2026-06-26 that sensitive-vs-non-sensitive can't be reliably classified (the trading edge is diffuse across all logic), so external code-send is structurally disabled rather than gated on judgment. Triple brake: (1) script refuses `--provider groq` unless `INDIE_REVIEW_ALLOW_EXTERNAL=1`; (2) no settings permission rule → Claude Code classifier hard-blocks the exfiltration; (3) the env opt-in is a conscious per-instance 대표님 act, only for code 대표님 explicitly deems publishable. `GROQ_API_KEY` stays dormant in gitignored `.env`. read-only; auto-blocks `.env`/secret files before send. Honest limit: a different model (catches blind spots `/deep-review` shares with the lead) but weaker than a frontier model — even good findings are often false positives; 3-classify accepted/rejected/uncertain against real code (0-A/0-D), for S0 prefer owner ChatGPT-web cross-check. Pure-additive with `/deep-review` — run both. Provider swappable via `GROQ_BASE_URL`/`GROQ_MODEL` or `--model` (GitHub Models / OpenRouter / DeepSeek API per ai-models domain).

## 4. Gemini IMP-371 promotion rationale (2026-06-06, 대표님 승인)

Gemini MAY be the production provider for the `SCENARIO` and `POSITION_MANAGER` roles when explicitly configured (`CRYPTO_AINC_PROVIDER_SCENARIO=gemini` / `CRYPTO_AINC_PROVIDER_POSITION_MANAGER=gemini`). Rationale: the single local qwen2.5:3b instance is saturated (1044 missing-confidence + 42 timeouts per run), starving both entry and management LLM calls; offloading these roles to Gemini cloud restores reliable JSON and frees the local GPU. Gemini may also be used as before for research, blog drafting/review, material idea extraction, and shadow comparison. Safety pipeline is unchanged by the promotion: even when Gemini is the provider, the proposal MUST still flow through `LLMReviewResponse`, `sanitize_response()`, `ActionExecutor`, risk gates, kill-switch checks, and dry-run requirements. Gemini only replaces the raw `generate_json()` LLM call for the configured role — it never bypasses the safety pipeline, never places orders directly, and a runtime Gemini failure returns `None` → deterministic rules (no local re-saturating fallback for management). High-frequency roles (entry-param `REALTIME_A`, fired per-candidate-per-scan) stay on Ollama until a Gemini quota guard (rate cap + 429 circuit breaker) is in place.

## 5. 폐기 lifecycle 배너 원문 (Candidate Evaluation — default-OFF 금지)

> ⛔ **default-OFF 금지 (현행 SSOT = `01_flow_V3/PLAN.md` env 정책).** 구현+검증된 엔진/알고리즘은
> **default ON** 으로 봇에 넣어 paper/testnet 에서 데이터를 쌓아 판단한다. "candidate 니까 / 백테 미승격이니까 OFF"
> 라는 옛 lifecycle 문구는 **폐기**. OFF 는 *다른 결과 측정에 간섭하는 것의 효과분리(A/B)* 때만. 저TF 는
> 백테 무효(스윙 전용) → ON 관측이 곧 검증·승격 근거. 검증된 알고리즘을 OFF 박지 마라.

## 6. v3 critical path superseded 서사

The old v3 critical path (3-R / 3-N / 5-L / 5-G / 4-C / 6-S) is historical. Current order comes only from
`PHASE.md` and `01_flow_V3/PLAN.md`.

## 7. 외부 마켓플레이스 wholesale reject 기록 (2026-06-08)

The 2026-06-08 review rejected wholesale marketplace installs (`wshobson/agents`, `0xfurai/claude-code-subagents`, `zhsama/claude-sub-agent`) on supply-chain + Claude-blind-spot-duplication grounds; their agent files are used as reference only, not installed.
