# Material Intake — X likes idea mining (RUNNING LOG)

> **이것이 X 좋아요 마이닝의 단일 running 파일이다. 새 좋아요 마이닝은 여기에 날짜 섹션으로
> append 한다 — 매번 새 파일 만들지 않는다(대표님 2026-06-19).** 최신 세션이 아래에 누적된다.

## Source

- Date: 2026-06-16
- Source type: `private account feed` / `link collection`
- Source path or reference: `twitter likes ddolmange00 -n 200 --json`
- User request: 좋아요 누른 X 게시글에서 CRYPTO_PROJECT에 반영할 아이디어를 긁어오고 분류.
- Sensitivity: `private-preference / public-posts`

## Source Summary

- Key point: 대표님이 좋아요한 X 글 165건을 읽어, 트레이딩 봇 구조·전략 참고 방식·에이전트 워크플로·리스크/학습 루프에 쓸 만한 아이디어를 추출했다.
- Evidence:
  - `agent-reach doctor --json` reported `twitter.status=ok` and `twitter.active_backend=twitter-cli`.
  - `twitter likes ddolmange00 -n 200 --json` returned 165 liked posts. Profile count was 167, so two likes were not returned by the current X endpoint/session and were not assumed.
  - Preliminary classifier found 62 trading/strategy hits, 103 agent-workflow hits, 64 tool/repo hits, and 6 obvious hype/promo-risk hits.
  - Candidate post references are recorded by X status ID and public URL only; the full private liked-feed dump is not committed.
- Limits or uncertainty:
  - X posts are source material, not verified trading evidence. Profit factors, win rates, star counts, and "free" claims are treated as unverified unless independently vetted.
  - Some posts are threads, videos, images, or shortened links; this intake used the text/quote metadata returned by `twitter-cli` and previously read X article context where available.
  - This intake does not approve installs, external credentials, `.env` changes, or runtime trading behavior.

## Project Relevance

- Active Phase fit: R7 workflow/tooling hygiene, R3 entry timing, R4 regime behavior, R5 learning/conviction loop. No direct runtime apply.
- Affected modules or docs: `engine/decide/signal/thesis_builder.py`, `engine/decide/signal/thesis_type.py`, `engine/observe/regime/`, `engine/learning/`, `engine/learn/ai_native/`, `.claude/workflows/deep-review.js`, `pipeline/SESSION_EXECUTION_FLOW.md`, `project_brain/knowledge/materials/`.
- Existing local pattern to reuse:
  - Fixed architecture: `Observe -> Scenario -> Thesis -> RiskGate -> Execution -> Manage`.
  - Strategy as reference/opinion producer only.
  - `ThesisBuilder` already aggregates deterministic evidence before order.
  - `ThesisType` already models setup logic across breakout, pullback, support bounce, liquidity sweep, and range reversal.
  - `deep-review.js`, `/goal`, installed skills, `agent-reach`, and `aibrain` already cover much of the workflow tooling pattern.
- Conflicts with current code or policy:
  - Do not add "strategy mode" env toggles or separate order paths from liked examples.
  - Do not trust social-media performance claims as evidence.
  - Do not install memory/hook/daemon/cookie tools from posts without separate vetting.
  - Do not touch Binance mainnet/live order code.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Add a market-memory precondition before trend/reversion opinions | X `2064050386085028011` describes Ljung-Box/autocorrelation as a pre-entry regime question: whether the market currently has serial memory. Local `rg` found no `Ljung`/autocorrelation implementation under `engine/`, `scripts/`, or `tests/`. | Trend-following and mean-reversion opinions can be weighted by whether the current return series supports memory or random walk. | A p-value gate can overfit window/TF; hard-blocking entries would violate evidence-first policy. | Build observe-only feature first, test zero/NaN/window handling, compare forward net-R by `thesis_type` and TF; `/codex-quant` before enforce. | `Phase defer` to R4/R5 |
| MI-002 | Model regime transitions as probabilities, not only labels | X `2061475741078839655` discusses Markov state transitions. Local code has `RegimeStateStore`, macro transition logging, and `analyze_macro_regime_transitions.py`, but no next-state transition matrix for trading decisions. | Helps Scenario/Thesis ask "what state likely comes next" instead of only "what state are we in." | Social post performance claims are ignored; state definitions and stationarity are hard. | Reuse existing regime journals; produce observe-only transition matrix with confidence floors and sample counts. | `Phase defer` to R4 |
| MI-003 | Reinforce Bull/Bear structured debate for conviction repair | X `2061870611115188297`, `2066227592265355469`, `2066443112780849216` repeat TradingAgents-style analyst debate. Existing `MAT-0001` already maps this to `ThesisBuilder`/conviction because current combination is mostly weighted aggregation and conviction AUC has been weak. | Converts one-sided confidence into thesis/prosecution vs invalidation, improving evidence honesty. | Full multi-agent trading framework import is too large and may bypass deterministic risk controls. | Extend existing MAT-0001 idea only; design semantics inside Thesis, not new executor. Codex/structure audit required. | `already captured / reinforce` |
| MI-004 | Treat strategy portfolio smoothness and correlation as a first-class learning metric | X `2066140418585014707` and `2062178392443613401` emphasize many uncorrelated strategies and rejecting profitable but rough strategies. Local repo has `scripts/build_engine_corr_map.py`, `engine_eligibility`, portfolio heat, and engine profile machinery, but no liked-source-specific change was applied. | Avoid over-weighting multiple engines that express the same market bet; improve stability of the opinion ensemble. | Default-OFF rule means this cannot become a hidden strategy deactivation scheme. Use weights/diagnostics, not silent exclusion. | Verify current correlation map consumers, engine net-R by cohort, and whether contribution is already consumed. | `Phase defer` to R5 |
| MI-005 | OI reversal/breakout material should become test vectors, not a new standalone strategy | X `2065751288529522754` discusses OI reversal/breakout. Local code already has funding/OI/LSR/liquidation/orderbook surfaces and related signal tests. | Useful for producer->consumer sanity cases and docs, not a new parallel engine. | Duplicating OI logic creates drift; external thresholds are unverified. | Trace current OI field freshness and closed-candle alignment before adding tests. | `defer / likely test-only` |
| MI-006 | Breakout filters should attach to `thesis_type`, not one example strategy | X `2060926789220798610` and `2062316844636143896` discuss breakout/opening-range filters. Local `ThesisType.BREAKOUT` exists; `SessionRangeBreakout` is already mapped. | Generalizes "is momentum actually present when breakout fires" across breakout engines. | Copying the post's exact daily-open/5-minute rule into crypto futures would be example-specific and venue-biased. | Check `SessionRangeBreakout`, SEQ, approach_character, and maker/queue observe data before any new filter. | `Phase defer` to R3 |
| MI-007 | Market beta crash guard maps to BTC/macro risk, not stock-index rules | X `2055632893528121775` says alpha fails when beta collapses and proposes blocking new buys plus early review of winners. Local code has macro regime, BTC thesis alignment, regime limits, and risk gates. | Strengthens existing "BTC as market beta" reasoning for alt entries and winner management review. | Stock-side index triggers must not be copied into crypto; early exits can destroy convex winners. | Inspect current BTC alignment consumers and position-management action scoring before proposing changes. | `Phase defer` to R4/Risk |
| MI-008 | Dynamic workflow patterns should be documented as routing triggers | X `2061907337154367865`, `2062361247434293592`, `2060413985925820525`, `2060677155055427844`, and `2062464183409545224` support fan-out, adversarial verification, generate/filter, loop-until-done, and harness-driven work. Local `deep-review.js` exists, but generic workflow routing is mostly doctrine. | Better future task execution: use workflows only for long, parallel, adversarial, or drift-prone tasks. | Overusing workflows wastes tokens and can fragment responsibility. | Update workflow docs only after deciding exact command surface; no runtime trading impact. | `Phase defer` to R7 |
| MI-009 | Token/skill hygiene should become a periodic audit, not another always-loaded tool | X `2050966098875703679`, `2059197148877423075`, and `2064183213745176943` discuss CLAUDE.md bloat, unused skills, hooks, and context compression. Local AB-0014 already tracks token routing; installed skill routing was updated on 2026-06-16. | Prevent instruction bloat and accidental skill/tool overloading after the recent install wave. | Blindly disabling skills can remove needed guardrails; hook claims are tool-specific and may be stale. | Audit actual hooks/skills used in this repo, then trim only duplicate or unused always-load paths. | `Phase defer` to R7 / AB-0014 |
| MI-010 | Convert high-quality technical books/articles into skills only after use-case proof | X `2065562294374043972` suggests turning technical books into Claude skills. | Could turn recurring verified procedures into callable skills. | Skill bloat and unvetted instructions can worsen the problem representative-example doctrine is trying to fix. | Require repeated use and a narrow trigger before creating any new skill. | `defer` |
| MI-011 | Keep Agent-Reach as the preferred social/web intake path | X `2065868713895829991`, `2065984237996810623`, and prior installs support Agent-Reach for social research. It is already installed and Twitter works. | Removes manual link copying for future liked-post/source mining. | Account/session risk; write actions remain off-limits unless explicitly requested. | Use read-only commands; do not store tokens in project docs. | `applied by existing setup` |
| MI-012 | Reject hype posts and performance claims without source-code/evidence | X `2064660624873832490`, `2050596973938671766`, `2050539197031666047`, and similar posts use "Claude trading bot" or like/repost hooks with unsupported returns. | Keeps idea mining useful without polluting the project with scams or narrow examples. | None if rejected; risk is high if copied. | Only mine architecture patterns, never performance claims. | `reject performance claims` |

## Apply Now

- Idea: Record liked-post idea mining as source material and route useful ideas without changing runtime behavior.
- Files inspected first:
  - `project_brain/CHARTER.md`
  - `docs/research/2026-08-08-frozen-surfaces/project_brain/AUTHORITY.md`
  - `project_brain/state/STATUS.md`
  - latest `project_brain/state/JOURNAL/*`
  - `pipeline/SESSION_EXECUTION_FLOW.md`
  - `PHASE.md` (현재 권위; 당시 파일은 Git 이력)
  - `pipeline/material_intake/TEMPLATE.md`
  - `project_brain/knowledge/materials/MAT-0001_github_crypto_repos_2026-06-14.md`
  - `project_brain/research/github_2026-06-14/09_rl_ml_trading.md`
  - `engine/decide/signal/thesis_builder.py`
  - `engine/decide/signal/thesis_type.py`
- Files to change:
  - `pipeline/material_intake/2026-06-16_x_likes_idea_mining.md`
  - `project_brain/knowledge/materials/MAT-0003_x_likes_project_ideas_2026-06-16.md`
  - `pipeline/results/session_20260616_x_likes_idea_mining.md`
- Tests / checks:
  - `python3 scripts/diagnostics/prompt_drift_audit.py`
  - `python3 scripts/aibrain_manifest.py --verify`

## Registry Candidates

- Candidate title: Market memory state as observe-only Thesis context
- Suggested impact: `Moderate`
- Suggested target Phase: R4/R5
- Why it belongs there: It changes regime/evidence weighting before Thesis; it must be measured before any entry gating.
- Candidate title: Dynamic workflow routing triggers for long/adversarial tasks
- Suggested impact: `Low`
- Suggested target Phase: R7 workflow/tooling hygiene
- Why it belongs there: It improves agent execution process, not trading runtime.

## Deferred To Phase

- Deferred idea: Ljung-Box/autocorrelation observe feature.
- Target Phase: R4/R5.
- Prerequisite: decide return window/TF per thesis type, sample floor, and whether dependency is already available.
- Reason for deferral: Needs quant validation and forward evidence; social post is not enough.
- Deferred idea: Regime transition probability matrix.
- Target Phase: R4.
- Prerequisite: enough regime transition journal events and stable state labels.
- Reason for deferral: Current system already has regime labels/hysteresis; next-state probabilities need measurement.
- Deferred idea: workflow routing docs.
- Target Phase: R7 / AB-0014.
- Prerequisite: choose exact trigger list and avoid always-loaded bloat.
- Reason for deferral: This session is source intake, not instruction rewrite.

## Rejected / Not Useful

- Rejected idea: Copy any trading-bot post as a live strategy or env-toggle mode.
- Reason: Violates representative-example doctrine and strategy-as-opinion rule.
- Rejected idea: Trust posted PF/win-rate/returns as project evidence.
- Reason: X metrics and screenshots are not reproducible evidence.
- Rejected idea: Install memory/hook/daemon tools such as Memanto/claude-mem-like tools from liked posts without vetting.
- Reason: Existing vetting already rejected similar hook/memory surfaces unless a separate privacy/storage review approves them.
- Rejected idea: Prediction-market/Polymarket bot execution path.
- Reason: Out of current Binance futures project scope and would require new external-service credentials/API/order policy.

## Follow-Up Questions

- Question: none required for source intake.
- Why it matters: no credentials, `.env`, dependency install, or trading behavior changes were made.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE_STATUS updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260616_x_likes_idea_mining.md`

---

# 2026-06-19 추가 마이닝 (net-new — Observe 캠페인 매핑)

- Source: `twitter likes ddolmange00 -n 40 --json` (40건). 위 06-16 165건(MI-001~012)과 대조 — 동일테마
  재포착 금지. net-new + 현재 ①시장분석 A' 캠페인 직접 매핑만 기록. 원문덤프 미커밋.
- **자기검증**: 오늘 구현(effective_breadth √N_eff)이 선행 MI-004(uncorrelated strategies)의 실현 —
  좋아요 테마가 캠페인 방향과 수렴 = 방향 타당성 외부 교차확인.

| ID | Idea | 캠페인 매핑 | Routing |
|---|---|---|---|
| MI-013 | **GEX(딜러 감마 노출)** — MM 강제 매수/매도 레벨=자석/변동성 구조 | Observe **G5 옵션** 업그레이드(max-pain→GEX, 크립토=Deribit OI). 자석↔방향 혼동 금지 | **Phase defer → Observe 슬라이스 E(G5)** |
| MI-014 | **overfit 검증법**(PBO/walk-forward/deflated-Sharpe) "1000전략 중 999는 계좌 비움" | 우리 forward-IC/OOS 도리 *형식화*(설계 §7) | **Phase defer → ⑦ 학습** (reinforce) |
| MI-015 | TimesFM 시계열 foundation model | setup-주도 철학 상충(블랙박스 방향예측) | **reject** |
| MI-016 | DevSpace "2x Codex 한도"(ChatGPT웹↔로컬 MCP 터널) | Codex 종료(~06-23) 매력적이나 ngrok+로컬fs 공개노출 | **defer-vet → 기본 reject**(보안). 대안=Exa+deep-research 자급 |
| MI-017 | 워크플로 위생(thinking-skills/12 CLAUDE.md 규칙/headroom) | 도리 이미 성숙 | `already captured`(MI-008/009) |
| MI-018 | 무료/로컬 LLM | ollama 보유 | **reject**(중복) |
| MI-019 | 스윙셋업 차트(Qullamaggie/Denis Hamel) | ②차트패턴 참고(주식→크립토 일반화 주의) | **Phase defer → ②** |

- 외부 Claude-사용법 6종 정독 vet(2026-06-19, [[project_claude_efficiency_setup]]): 대부분 hype("41/11/3%"·
  "Karpathy 90%"=조작), 신규채택 0(도리 커버), 외부설치 0(Superpowers/headroom/Firecrawl 보안 reject).
- 안전: install/credential/.env/MCP 변경 0. 실거래차단·killswitch·예시일반화 불변.
