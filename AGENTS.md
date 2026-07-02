# CRYPTO PROJECT - Agent Instructions

> **⭐ 상속 체인 (2026-07-02 공통/전용 분리):** 범용 지침은 **`~/aibrain/main/` 통합 키트**를 상속한다 —
> `instructions/MAIN.md`(핵심5+15원칙, 모든 프로젝트 공용) · `instructions/PIPELINE.md`(자료조사→설계→구현→검수→보완 5단계 × 에이전트 × 도구 × flow) · `agents/`(DOCTRINE 규율·ROLES 원형·DISPATCH 소환·REVIEW 검수·deep-review.js). 전역 에이전트 `~/.claude/agents/`(code-reviewer·test-auditor)는 모든 프로젝트 자동 소환.
> **본 AGENTS.md는 그 위에 CRYPTO 도메인 delta만 정의한다** — 실거래 red line·endpoint allowlist·skeleton-first work method·review_priority 영역·domain skill routing. 충돌 시 이 파일(도메인) 우선, 그 외 범용은 aibrain MAIN.md. 자산 흡수·환류 = `~/aibrain/guide/`(INDEX 허브·LEDGER 원장·CONTRIBUTION_LOOP).

## Project Root

- Use `/Users/ljm/CRYPTO_PROJECT` as the working directory for this project.

## Session Bootstrap

Before planning or changing code in a new session:

- **Current operating SSOT (read these):** `pipeline/board/PHASE_STATUS.md` (Phase/design authority) · `flow/<layer>/<pkg>/` (engine plan·design·research) · `pipeline/tasks/<date>_<slug>.md` (지시 1건 in-flight 작업기록 — 설계계획→구현, 완료시 distill 후 삭제) · `pipeline/results/session_*` (evidence) · auto-recalled memory files · `~/aibrain/` (cross-project knowledge archive / absorption ledger).
- **`project_brain/` = DORMANT archive (retired 2026-06-27).** The old autonomous-OODA brain instance (state·knowledge·CHARTER·MISSION·306 ideas) was archived to `~/CRYPTO_project_brain_archive_20260627.tar.gz` — no longer read (superseded by skeleton-first). **But `project_brain/engine/` (generic guardrails POLICY/APPROVAL/EVOLUTION) + AUTHORITY/PROFILE/CHECKS are kept** — referenced by §0 doctrine + verification gates. backlog history = `pipeline/board/REGISTRY.md` (frozen); active backlog = the PHASE_STATUS board.
- **Orientation map (read once at bootstrap): `pipeline/SESSION_EXECUTION_FLOW.md`** — a one-screen diagram of how a session executes: what is auto-loaded, which sub-agents/MCP/skills auto-route per task type, what the PreToolUse/PostToolUse hooks enforce, and the completion/after steps. (The behaviors are active regardless; this is the map.)
- Read `pipeline/board/PHASE_STATUS.md` for the operational Phase board and current next-task source (`project_brain/AUTHORITY.md` points to it as Phase authority).
- Do not infer the active Phase from `REGISTRY.md`, `HANDOFF_CODEX.md`, `CLAUDE.md`, old round reports, or any file with historical "Phase" labels.
- If Phase labels conflict, treat `pipeline/board/PHASE_STATUS.md` as authoritative and consult `pipeline/board/PHASE_FILE_INDEX.md` for which files are processed, reference-only, or backlog.
- Read `pipeline/board/REGISTRY.md` only when IMP-level details, backlog history, or implementation evidence are needed.
- Check the latest `pipeline/results/session_*` file when another session may have completed work.
- Reconfirm these operating boundaries before edits: Binance mainnet is blocked, the recommended runtime target is `binance_virtual`, and stock-side files are out of scope unless the user explicitly asks otherwise.
- If you update Phase status, base it on saved session results, tests, and inspected files. Do not mark a Phase complete from intent alone.
- When the user asks for remaining phases or next work, answer from the current Phase board in `PHASE_STATUS.md` (skeleton-first 2-stage board). Old Phase 0~7 / Roadmap R0~R7 numbering is historical (git + `REGISTRY.md` + `phase/DONE.md`) and is not the active execution order.

## Work Method — Skeleton-First (대표님 /goal 2026-06-20, 모든 세션 불변)

> **목표(북극성): "이론적으로 최고의 정보로 만든, 세계 최고 수익률의 코인 선물 자동매매 시스템."**
> 안전은 *목표가 아니라 제약*이다. 실거래 계좌 잔액 0 + testnet/paper 전용이라 실거래가 불가능한 테스트
> 단계이므로, "안전을 위해 관찰모드로 먼저 측정한 뒤 적용한다" 식 도리는 **폐기됐다.** 코드 가드(아래
> Highest-Priority Rules / Endpoint Allowlist / Non-Negotiable Safety Architecture)만 불변이고, 그 외 작업을
> 지연시키는 관찰우선·cohort·default-OFF·완료차단 게이트는 쓰지 않는다.

**2단계 — 이론적 완성이 먼저, 실데이터는 그 후.** ⚠️ **뼈대만 잡는다고 데이터가 좋아지지 않는다**
(대표님 2026-06-21): 뼈대 봉합 ≠ 시스템 완성. 뼈대 후에도 살을 붙여 이론적으로 끝까지 완성한 *다음*에야 데이터.

- **Stage 1 — 이론적 완성(뼈대 + 살붙이기).** ① 5컴포넌트(①시장분석 ②차트패턴/방향 ③지지저항 ④진입발주
  ⑤포지션관리)를 주문 단일경로 `Observe→Scenario→Thesis→RiskGate→Execution→Manage→Learn` 로 설계+구현하고
  끊긴 배선을 잇는다(뼈대). ② 그 위에 **살을 붙여 구체화** — 단계마다 구현된 엔진을 **점검·보완·보수하고 필요
  기능을 추가**해 "이론"적으로 완성된 자동매매 시스템으로 끌어올린다. **관찰모드 단계 없음**(설계한 것을 실경로에
  갈아끼움). 데이터 없이 이론·연구·설계로 완성한다(성능 데이터로 미완성 설계 방향 틀지 않음).
- **Stage 2 — 실데이터 세부 튜닝(이론 완성 *후에만*).** 이론적 완성 후 봇 데이터를 관측하며 세부 수치값(임계)만
  사후 조정한다. 차단신호 분석으로 "임계 ±?" 결정.
- **봇 가동 정책(대표님 2026-06-21):** 봇은 **"잘 됐는지·연결되는지 간단 체크" 용 단발 가동만 허용 → 체크 후
  즉시 종료.** 장기 데이터 수집 ON 은 이론적 완성 후(Stage 2). 실거래 차단·testnet/paper 전용 불변.

**각 슬라이스 절차:** `자료조사 → 구현계획 → 구현(갈아엎기) → 검수 → 보완 → 검수`.
1. **자료조사** — *풍부·정교·다양·창의적*으로 최대 동원(대표님 2026-06-22). **멀티모달 스윕**: 학술(SSRN/arXiv)+실무(quant blog/vendor)+소셜 담론(twitter/reddit)+코드(gh)+영상 자막(yt)+RSS 를 *여러 각도·다국어*로 교차 — 단일 소스타입·단일 쿼리에 머물지 말 것. **생성적/측면적 아이디어 렌즈**(계획 너머 + 타도메인·타시스템 유추)로 신규 아이디어도 적극 발굴. **설치된 검색 CLI 스택을 적극 사용한다**:
   Exa 시맨틱 검색(`mcporter call 'exa.web_search_exa(query:"…", numResults:N)'`, 키워드 아닌 "이상적 페이지 묘사")으로
   후보 발굴 → 전문 fetch(`exa.web_fetch_exa(urls:[…])` 또는 Jina `curl -s https://r.jina.ai/<URL>`) →
   blocked(402/403/WAF/빈 SPA)면 insane-search 폴백 → 다출처 적대 교차검증·종합은 `deep-research` 스킬.
   플랫폼별: X/트위터 여론 `twitter search|user-posts @handle`(**read-only** — post/like/follow/retweet 금지),
   유튜브 자막 `yt-dlp --write-subs`, GitHub 코드/레포 `gh search`, RSS/V2EX/B站 = agent-reach 채널, Claude 네이티브
   `WebSearch`/`WebFetch`. (정확한 도구·호출법·작동상태 = 아래 §Current Skill / Plugin Capability Map "Web/social/video"
   행 — 2026-06-20 라이브 재검증.) 이 CLI 스택은 **Bash 필요** → lead 직접 또는 **general-purpose 에이전트로 실행**.
   ❌ **웹 SOTA/소셜 리서치를 `researcher`(Bash無)에 위임 금지** — CLI 못 써 약한 `WebSearch`로 전락한 게 2026-06-22 근본 실패.
   researcher 는 코드/공식문서 매핑 한정. exa 셸 호출 시 function-call 괄호문법이 깨지면 `mcporter call exa.web_search_exa
   query="…" numResults=N --output text`(key=value). ⛔`gpt2agent`(ChatGPT-웹 임퍼소네이트 MCP)=ToS·계정밴 영구 금지.
   **검색결과 = 가설** → 채택 전 실코드
   (file:line)/공식문서 대조(0-A 추정금지). 결과는 `flow/<layer>/<pkg>.md` 의 `## 자료조사·아이디어` 에 날짜 누적
   (새 파일 남발 금지). 생성적 아이디어 렌즈를 매 슬라이스 기본으로(계획 너머의 신규 아이디어도 조사).
2. **구현계획** — 같은 `flow/<layer>/<pkg>.md` 에 설계(공식·수치근거·실코드 매핑·계약).
3. **구현** — 실코드에 갈아끼움(0-A: 수정 전 함수전문·반환·import·호출부 직접 read, 추정 연결 금지).
4. **검수** — 버그 사냥 + **개선 아이디어 발굴**을 *꼼꼼하게, 다관점으로*. 완료 차단 게이트가 아니라
   시스템을 더 좋게 만드는 입력이다. **Codex 가용 시**: 변경 영역 매칭 — order/risk/broker/청산/게이트 =
   `/codex-safety`, signal·indicator·learning_loop 수식 = `/codex-quant`, 일반 diff = `/codex-review`, 구조변경 =
   `/gpt-structure`(learning_loop 은 review+quant 둘 다). **Codex 다운/일몰(~2026-06-23) 후**: `/deep-review`
   (focus = order-path / learning-loop / signal-side / general) + 역할 에이전트 **≥2 distinct lens 적대(REFUTE)**
   검수(safety-reviewer + qa/backtester 등). **Codex 와 자체 에이전트를 둘 다 쓰면 순수 가산**(독립시각↑·맹점커버↑,
   중복 아님). 자체 에이전트는 *맥락독립이지 모델독립 아님*(Claude 맹점 공유) → S0 적대검증 권위는 Codex.
   모든 finding 은 실코드 대조 후 accepted/rejected/uncertain 3분류. **S0(실거래 누수 / kill_switch·심볼제한 우회 /
   lookahead)만 발견 즉시 차단**, S1~S3 은 5번에서 흡수해 더 강하게 만든다. (상세 = `.claude/rules/codex_delegation.md`.)
5. **보완** — 검수 발견을 반영해 재구현.
6. **검수** — 보완분 재확인.

**성능검증(AUC / IC / PF / net-R 비교)은 전 컴포넌트 완성 + 봇 ON 후 "제일 마지막".** 미완성 설계의 성능
데이터로 설계 방향을 틀지 말 것(validator 는 만들어 두되 최종검증용으로 보관, 매 슬라이스 돌려 방향 틀지
않는다). 컴포넌트 spine·끊긴 배선 추적은 `pipeline/board/PHASE_STATUS.md`, 엔진별 상세는
`flow/<layer>/<pkg>.md`.

## Owner Intent / Architecture-First Rule

대표님이 드는 예시, 특정 전략명, 특정 코인 사고, 특정 진입/청산 사례는 기본적으로 **의도 설명용 샘플**이다. 대표님이 명시적으로 "이 예시만 구현"이라고 하지 않는 한, 작업 목표는 그 예시 하나가 아니라 **예시를 포함하는 큰 틀**이다.

Before implementation, state or record:

- 상위 문제: 대표님이 실제로 해결하려는 구조 문제.
- 시스템 계층: Observe / Scenario / Thesis / Order / Manage / Risk / Learning / UI 중 어디의 문제인지 (`file:line` 으로 위치 확인).
- 일반 계약: 예시를 포함할 공통 interface, schema, invariant, or pipeline contract (기존 계약이면 `file:line`, 신규면 시그니처 명시).
- 예시 흡수 방식: 대표님 예시가 그 계약 안에서 어떻게 처리되는지 (producer→consumer 경로를 `file:line` 으로 추적).
- 좁은 구현 방지: 예시 전용 file/env/branch/order path 를 만들지 않는 방법.
- 검증 기준: 실행 가능한 명령/테스트 (예: `python3 -m pytest tests/test_xxx.py -q`), 선언이 아니라 실제 실행 결과로 확인.

Accuracy gate: every "exists / wired / missing" claim above must pass the no-assumption rule (grep/read confirmed; partial search ⇒ "not found in inspected scope: <scope>"), and the verification criterion must be run with its result attached before any completion claim. A filled table without `file:line` evidence or executed verification output is incomplete.

Do not convert a representative example into a narrow IMP, one-off module, or env toggle. A patch that only handles the named example while leaving the general decision structure unchanged is incomplete even if tests pass.

New ideas from source material, liked posts, examples, audits, or strategy notes
must be promoted through a **system-upgrade path**, not an isolated feature path:

1. First cluster related ideas into a named system theme such as `market_memory`,
   `thesis_evidence`, `regime_transition`, `strategy_portfolio_quality`, or
   `workflow_hygiene`.
2. Define the common contract that absorbs the cluster: producer -> schema ->
   Thesis/Risk/Learning consumer -> evidence journal -> validation command.
3. Treat each individual example as one evidence source or test vector inside
   that contract.
4. Split implementation only after the common contract is clear. A small task is
   acceptable; a small task that creates a parallel algorithm/mode/env branch is
   not.
5. Env flags are permitted for rollback, diagnosis, staged effect separation, or
   inclusion/exclusion of a strategy opinion. They are not the architecture and
   must not define separate trading methods.

Strategy work has a fixed interpretation:

- A strategy is a **reference/opinion producer**, not an order executor.
- Strategy ON/OFF means "include or exclude this strategy's opinion from Thesis construction." It must not change the trading method, risk gate, broker route, or execution path.
- Strategies may output structured evidence such as `StrategyOpinion` with side/confidence/thesis/disqualifiers/entry-zone/stop-target hints.
- Orders require the fixed chain: `Observe -> Scenario -> Thesis -> RiskGate -> Execution -> Manage`.
- No strategy may call broker/executor directly, bypass `Thesis`, bypass risk gates, or create a parallel order path.

## Codex/GPT Cross-Call (main loop + all subagents, standing permission)

> **⏳ Codex sunset — programmatic cross-review ending (owner notice 2026-06-16):** the ChatGPT Pro/Codex subscription ends **~2026-06-23**; what stops is the **programmatic `codex` auto-call**, not all external review. Transition: **before** the date, front-load Codex confirmatory adversarial passes on all uncommitted `codex_required` changes (execution/risk/scenario/learning_loop) while it is still available. **After** the date, the bulk S0/S1 verification arm degrades to the self-sufficient `/deep-review` stack (role-diverse ≥2 lenses + REFUTE + real-code cross-check) as the **standing primary, not a temporary fallback**; a **model-independent channel survives manually** — the owner can paste critical files into ChatGPT web (free/paid) for review/ideas (lower throughput, manual friction). So lead must **explicitly select only the truly necessary highest-risk files** (codex_required S0/S1 hotspots) and notify the owner "recommend GPT-web review on these only," while `/deep-review` absorbs the rest. The S0/S1 severity completion gate stays in force. Claude subagents are context-independent but **not model-independent** (partial shared blind spots) → lean harder on self-rigorous verification (0-A/0-D + pytest + caller/contract/sign/lookahead). A Codex call returning auth-fail/zero-quota is the sunset signal — switch to post-sunset mode immediately; Codex absence is never a reason to stall. Detail: `.claude/rules/codex_delegation.md` sunset banner + §2.5.

- `mcp__codex__codex` (GPT-5.5, **ChatGPT Pro Codex quota — not Claude tokens**) is available for verification and large-context analysis without per-session instruction. Prefer routing adversarial verification that you would otherwise spawn as a `general-purpose` subagent to Codex instead: independent 2nd model (catches blind spots).
- **Same-model fact (2026-06-01):** "Codex (bug-hunt)" and "GPT (structure-monitor)" are the **SAME gpt-5.5 model** via the same `codex` tool — distinguished only by ROLE (prompt) + reasoning level, NOT two models. The genuine independent 2nd model is **Claude ↔ gpt-5.5(codex)**; the free 3rd (weaker) model is **local ollama**. My ONLY programmatic GPT path is `codex` → it spends ChatGPT Pro **Codex quota** (no token-free GPT API exists for me; "GPT is free" only applies to the owner chatting in ChatGPT web himself).
- **3-tier review:** Claude (produces code) → Codex (bug hunting, **high**) → GPT Structure Monitor (architecture-rot audit, **xhigh** `model_reasoning_effort=xhigh`, on new-module/contract/gate/learning-structure changes; slash `/gpt-structure`).
- **Reasoning: always high/xhigh (owner directive 2026-06-01).** Global floor `high` (`~/.codex/config.toml`); heavy audits (safety/quant/structure/redteam/design) use `xhigh`. Never medium-or-below until owner re-instructs. `xhigh` is valid on gpt-5.5/codex-cli 0.135.0.
- **Routing = avoid WASTE, not save tokens (owner directive 2026-06-01).** Pro quota is plentiful — **spend freely for quality/confidence/completeness**. Decision rule: *"does this codex call raise quality?"* YES → call it (high/xhigh, even 2nd-pass / multi-lens). Only skip genuine **waste**: ① re-delegating facts already settled by rg/tests, ② duplicate of the prior question, ③ info used in no decision. Substantive design/verification/audit defaults to codex; trivial brainstorming/checklists can go to free ollama (treat as hypothesis). Owner does external deep-research in ChatGPT web (free for him) and pastes results for me to verify against the repo.
- **Review-priority areas:** order_execution, risk_engine, position_sizing, liquidation, stop_loss, portfolio_allocation, broker_adapter, gate_policy, **learning_loop** — run `/codex-review` / `/codex-safety` (or `/deep-review` when Codex is down) in the 검수 step for these, since their bugs are the costliest. (UI/logging/docs need it least.)
- **Review = bug + idea hunting, NOT a completion gate.** Grade findings S0 (real-money leak / kill-switch or symbol-limit bypass / lookahead) / S1 / S2 / S3. **Only an accepted S0 hard-blocks** — fix it before moving on, because S0 breaks one of the 4 code guards or learning integrity. S1~S3 are inputs to the 보완 step: fix them to make the skeleton stronger, do not let them stall progress or become "관찰 후 나중에" defer tickets.
- **False-positive handling:** classify every finding accepted / rejected / uncertain with a one-line reason (Codex hallucinates often — adopt only after real-code cross-check, 0-A/0-D).
- **Learning-loop changes get the heaviest review** (bad learning → param poisoning → all engines; lookahead here = S0). Run `/codex-review` + `/codex-quant` (or `/deep-review learning-loop`) in the 검수 step — not as a completion gate, but because this is where a silent bug does the most damage.
- Tool loads after a Claude restart (`.mcp.json` registers `codex mcp-server`); before that, Bash `codex exec --skip-git-repo-check --sandbox read-only "..."`. Fixed params: `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.
- Guards: read-only (implementation stays with Claude); meaningful checkpoints only; brainstorming → free local ollama; defer backtest-driven param changes (backtest↔testnet separation); the no-real-trading policy is inviolable (never have Codex propose mainnet order code).
- Slash: `/codex-review` `/codex-safety` `/codex-quant` `/codex-test` `/codex-redteam` `/gpt-structure`. Full guide: `.claude/rules/codex_delegation.md`. Subagents that call Codex must include "Codex/GPT used + S-grade accepted/rejected/uncertain summary" in their output.

## Pre-Work Research and Idea Loop

Before starting substantial implementation:

- Do enough local research to understand the task deeply: inspect the active Phase, relevant modules, tests, prior session results, and nearby implementations before designing the change.
- Use `python3 scripts/research/session_bootstrap.py` when a fresh session needs a quick
  operational briefing before task-specific research.
- For non-trivial implementation or multi-file work, generate or mentally follow
  a task packet using `python3 scripts/research/task_packet.py --goal "<goal>" --paths
  <files...>` before editing. Use it to confirm impact scope, roles, checks, and
  safety boundaries.
- If external/current facts are needed for correctness, prefer official exchange/API documentation or local project documentation. Do not use third-party examples as authority for execution behavior.
- Use the research step to generate more precise and creative implementation ideas, not only to confirm the minimum requested change.
- Apply ideas immediately when they clearly improve the active task, stay inside the current Phase scope, and do not increase execution risk.
- If a quality improvement idea is small, local, testable, and clearly useful
  for the current workflow, implement it immediately in the same session rather
  than only deferring it. Record it under `Applied now`, not `Ideas found`,
  unless it leaves a separate unresolved follow-up.
- Exception: when the request is about architecture, strategy intake, decision
  flow, or "큰 틀", do **not** reduce it to a small local feature merely because
  one example is easy to implement. First define the common contract and the
  layer where the example belongs.
- `Ideas found` is only for net-new unresolved ideas that were not completed in
  the same session. Before listing an idea, deduplicate it against current Phase
  items, backlog entries, and this session's `Applied now`/`Deferred to phase`.
- If a good idea is outside the active task, compare it against the current Phase board and accepted v3 critical path, then add it to the proper Phase/backlog instead of losing it.
- If several ideas point to the same structural weakness, do not create separate
  IMP/backlog items for each example first. Create or propose one system-upgrade
  theme, then list the examples as inputs/tests/evidence under that theme.
- Keep Phase status continuously updated from verified implementation and tests, not from intent.
- In the session result, record what was researched, what was improved now, what ideas were found, and which Phase deferred ideas belong to.

## Execution Guardrails (Skeleton-First)

The active development path is the skeleton-first 2-stage plan in `pipeline/board/PHASE_STATUS.md`
(Stage 1 = wire the 5-component skeleton on the single order path; Stage 2 = post-tuning after the bot is ON).
The old v3 critical path (3-R / 3-N / 5-L / 5-G / 4-C / 6-S) and its "review-only until sample-floor cohorts"
gating are **superseded** — do not resurrect them as the active order. Their useful remnants live in Stage 2.

- **Crypto operating variables** stay explicit when you tune them (Stage 2): funding-cost treatment in net-R,
  KST daily reset boundary, KST 02-06 thin-liquidity behavior, CPI/FOMC window handling, USDT/USDC depeg check.
- **Recovery/backup must preserve truthful evidence** — protect `data/trade_log.json`, `data/kill_switch.json`,
  AI Native journals, position state, and daily-review reports without manufacturing or deleting trading history.
- **Honest completion**: when you say a slice is done, base it on changed files + executed test output, not on
  intent or a single passing unit test. This is honesty, not an observe-first gate.

Every new feature IMP must include a one-line rollback statement. This does not
authorize permanent strategy/method toggles or example-specific branches. Env
flags are for rollback, diagnosis, effect separation, or individual strategy
reference inclusion; they are not a substitute for integrating the feature into
the fixed system contract. Prefer:
`Rollback: set CRYPTO_XXX_ENABLED=0 in .env or remove the line, then restart the bot.`
For read-only tools, state that rollback is to stop running the tool and that it does not change orders, risk, policy, or `.env`.

## Evidence-Backed Idea Standard

When proposing ideas, reviewing another agent's work, or mining external material:

- Treat idea generation like code review: verify the current implementation before claiming a gap or suggesting a build.
- Map the current state as one of: already implemented, implemented but not wired, shadow/advisory only, docs-only, partially tested, or not found in the inspected scope.
- Before promotion, answer the system-upgrade question: "Which existing system
  contract should become stronger because of this idea?" If the answer is "new
  standalone module with its own toggle/path", the idea is not ready for
  implementation.
- For each serious idea, include the goal, inspected evidence, likely files/modules, producer -> consumer runtime path, risk/safety impact, required tests, Phase/backlog target, and final disposition: apply now, defer, reject, or blocked for 대표님 decision.
- For idea clusters, prefer one backlog/theme with multiple acceptance tests over
  many narrow IMPs. Examples become fixtures, cohorts, or validation cases.
- Do not describe a module, prompt, or test as operational if it is only a helper, shadow logger, standalone analysis script, or unused function.
- Small, local, low-risk improvements that are useful to the active task should be implemented immediately and recorded as `Applied now`.
- Larger ideas must be routed to the proper Phase/backlog with concrete completion evidence, not only broad inspiration.
- External reports, blogs, GitHub projects, or papers may inspire ideas, but local code and official exchange/API documentation decide whether the idea is safe and currently applicable.

## Candidate Evaluation and Parameter Sensitivity

> ⛔ **default-OFF 금지 (대표님 격노 2026-06-07, SSOT = `pipeline/board/PHASE_STATUS.md` 불변제약).** 구현+검증된 엔진/알고리즘은
> **default ON** 으로 봇에 넣어 paper/testnet 에서 데이터를 쌓아 판단한다. "candidate 니까 / 백테 미승격이니까 OFF"
> 라는 아래 옛 lifecycle 문구는 **폐기**. OFF 는 *다른 결과 측정에 간섭하는 것의 효과분리(A/B)* 때만. 저TF 는
> 백테 무효(스윙 전용) → ON 관측이 곧 검증·승격 근거. 검증된 알고리즘을 OFF 박지 마라.

Numbers are not the skeleton. In **Stage 1** you build the engine/algorithm for real and wire it on the single
order path; you do **not** tune thresholds or retire it from backtests yet. Threshold tuning is **Stage 2** (bot ON).

- A failed backtest does not retire an idea. In a testnet/paper test stage there is no capital to protect, so a
  verified algorithm goes **ON**, not OFF — OFF is only for A/B effect-separation when one feature interferes with
  measuring another.
- Defer threshold tuning to Stage 2: once the bot is ON, analyze blocked signals (why blocked? raise or lower the
  threshold?) and adjust the numbers from real data.
- Low timeframes are backtest-invalid (swing-only); their validation is live observation in Stage 2, not a
  backtest gate.

## Absence / Missing-Implementation Claim Gate

Before saying a feature, API adapter, runtime hook, test, or config path is
`missing`, `absent`, `not implemented`, `not connected`, `없음`, `미구현`, or
similar:

- Search for aliases, env keys, endpoint names, class/function names, and
  domain terms with `rg`.
- Inspect both producer and consumer paths. For data/API claims, trace
  collector/client -> snapshot/cache/aggregator -> bot/risk/execution consumer.
- Inspect relevant tests and latest session results; a feature may be present
  but not documented in the newest result, or documented but not wired at
  runtime.
- If the search is partial, do not make an absolute absence claim. Say
  "not found in the inspected scope" and list the exact scope.
- Session results and role outputs must include the search scope/evidence for
  every material absence claim.
- If later evidence contradicts an absence claim, update active docs/REGISTRY or
  add a superseding session result so the stale claim does not mislead the next
  session.

## Role-Based Agent Delegation

For non-trivial work, split the task into the right specialist roles instead
of forcing one generic pass to do everything. Use `pipeline/orchestrator.md`
and `pipeline/prompts/*.md` as the role guide.

- **Native sub-agents now exist under `.claude/agents/*.md`** (a thin
  materialization of the `pipeline/prompts/*.md` roles; the prompt files remain
  the SSOT, see `.claude/agents/README.md`). Prefer a named agent over a generic
  pass when the task maps to a role: `researcher`, `safety-reviewer`,
  `backtester`, `qa`, `coder`, `doc-curator`, `material-analyst`, `blog-writer`,
  `blog-reviewer`, `media-planner`, `notion-publisher`. Read-only roles carry a
  `Read/Grep/Glob` tool allowlist, so "no real trading" is enforced at the tool
  layer for them.
- Claude sub-agents provide *breadth/parallelism only* and share Claude's blind
  spots — adversarial S0/S1 verification stays with Codex
  (`.claude/rules/codex_delegation.md §2.3–§2.4`). Cap concurrent sub-agents at
  3–5, state their count/scope explicitly, and spawn one only when the verbose
  output it absorbs outweighs its startup cost.
- **Operating mode (codex_delegation §2.5, 2026-06-09):** Codex's value is
  *independence*, not superiority — do not make it a reflexive completion gate;
  verify your own work first. Call the enriched named agents the moment a task maps
  to a role (don't default to solo). Enriched sub-agents + Codex are *additive* —
  use both. When Codex is unavailable, codex_required can be satisfied by a
  role-diverse multi-lens sub-agent audit (≥2 distinct lenses + adversarial framing
  + S0/S1 gate); flag high-risk items for a confirmatory Codex pass on recovery.

- 대표님 has approved discretionary multi-agent use: when the lead judges that
  spawning role-specific agents will materially improve speed, quality,
  independence of verification, or breadth of investigation, the lead may spawn
  those agents without asking for separate per-task permission.
- 대표님 additionally approved ongoing sub-agent use for the skeleton-first plan.
  Use specialist agents whenever they materially improve a Stage 1 slice,
  especially Documentation Curator for phase/flow/session-result updates,
  QA for validation scripts and regression checks, Execution/Safety Reviewer for
  order-path/risk/execution work, Backtester for signal/parameter evidence, and
  Researcher for absence claims or source-material mapping.
- This delegation approval does not override other explicit-approval gates:
  `.env` value changes, dependency installation, external-service credential
  changes, Notion publishing, live/runtime collector starts, mainnet/live
  execution, or expanded execution scope still require explicit 대표님 approval.
- Use a Researcher role for fact-finding, codebase mapping, external/current
  source checks, and idea discovery. Researcher output must be evidence-based
  and read-only.
- Use `Material Idea Analyst` when the user provides source material to mine
  for project ideas. It must create or update a `pipeline/material_intake/`
  record before ideas are promoted.
- Use a Coder role only after scope, files, interfaces, and safety constraints
  are clear. Coder should receive a narrow file list and must avoid unrelated
  refactors.
- Use a Backtester role when signal, parameter, strategy, risk, or execution
  behavior can affect historical performance.
- Use a QA role after implementation to independently verify tests, imports,
  safety constraints, and changed behavior.
- Use an Execution/Safety reviewer role for broker, order, position, risk,
  concurrency, Binance endpoint, or TP/SL management changes.
- Use a Documentation Curator role for Phase board, REGISTRY, prompt,
  orchestrator, session-result, file-index, or cleanup documentation changes.
- Use Blog Writer / Blog Reviewer roles when the user asks for a blog post,
  public write-up, development log, or publication-ready summary. Blog output
  must be based on verified local files/session results and must not expose
  secrets or imply live/mainnet trading.
- Use Media Planner when a blog post needs diagrams, screenshots, charts,
  generated images, or stock-photo planning. Media must support verified
  content and must not expose secrets or imply live/mainnet trading.
- Use Notion Publisher only when the user explicitly asks to upload or publish
  a draft to Notion. Verify the draft, target page/database, and safety checks
  before using Notion tooling.
- If multi-agent tooling is available, spawn role-specific agents for
  independent read-only investigation or non-overlapping implementation. If it
  is not available, perform the same roles as separate passes and label the
  findings in the session result.
- Do not run multiple code-writing agents on the same file or shared public
  interface at the same time. One lead session must own conflict resolution and
  final integration.
- Sub-agents must not update `PHASE_STATUS.md` directly. The lead session
  updates Phase status only after implementation evidence and tests.
- Record which roles/agents were used, what each inspected, and which outputs
  were applied or rejected in the final session result.

## Installed Skill Routing

When a task matches an installed skill, use that skill before creating a custom
workflow. Skill use is still subordinate to this `AGENTS.md`, the active Phase
board, safety rules, dependency discipline, and the user's explicit request.

- **Skill-first rule:** before inventing a custom workflow, check whether the
  current Codex/Claude environment already exposes a relevant skill, plugin, MCP
  tool, connector, or local script. Record which one was used and what it
  verified.
- **Do not confuse "referenced online" with "installed locally."** A popular
  external skill is only a reference until installed and vetted. If it is not in
  the current skills/plugins list, do not claim it is equipped.
- **Local equivalents count.** If an external package's goal is already covered
  by local memory, Browser, GitHub, Google Drive, Notion, Documents,
  Presentations, Spreadsheets, playwright, pdf, security, or repo scripts, use
  the local equivalent first.

### Current Skill / Plugin Capability Map

| Need | Use first | Notes |
|---|---|---|
| Goal command / bounded execution contract | `qiaomu-goal-meta-skill` + `.claude/commands/goal.md` + `scripts/research/task_packet.py` + `project_brain/` | Installed 2026-06-16 as a guarded Codex skill. Use it to turn vague work into a Goal Contract with outcome, verification, constraints, boundaries, iteration policy, stop/pause conditions, and evidence record path. In this repo `/goal` still means execution intent when 대표님 asks to proceed; the contract is the preflight, not a replacement for execution. |
| Large-codebase orientation / dependency mapping | `researcher` role + `rg`/repo scripts; if available, GitHub connector for repo context | GitNexus is not installed because its checked source is PolyForm Noncommercial and its setup/analyze path can inject repo context files plus global index/registry state. |
| Senior engineering workflow / TDD / self-review | `AGENTS.md` + `project_brain/engine/LOOP.md` + installed Superpowers-derived skills: `writing-plans`, `executing-plans`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`, `requesting-code-review`, `receiving-code-review` | Installed 2026-06-16 as individual Codex skills only, not the full Superpowers plugin/hooks. These skills are subordinate to this file, Phase scope, and representative-example doctrine. |
| Long-term memory / session continuity | Built-in Codex memory + `project_brain/` + `pipeline/results/session_*` | claude-mem is an external candidate. Current repo memory is authoritative only after live verification. |
| Web/social/video/source-material research | **Deep research chain (verified live 2026-06-16): Exa semantic search → full-content fetch → blocked-URL fallback → cited synthesis.** (1) `exa.web_search_exa` / `web_fetch_exa` via mcporter (`mcporter call 'exa.web_search_exa(query: "...", numResults: N)'`) — semantic "describe the ideal page" search, not keywords; (2) `agent-reach` channels (web=Jina Reader full-page extract, youtube transcripts, rss, bilibili, github, twitter); (3) `insane-search` for 402/403/WAF/empty-SPA blocked URLs; (4) `deep-research` skill to fan-out + adversarially verify + produce a cited report; plus built-in web search/browser, `openai-docs` for OpenAI, `playwright` for browser QA. | Agent-Reach installed 2026-06-16 as core CLI + Codex skill + Exa MCP config; Exa MCP confirmed healthy via mcporter (2 tools, live query returned clean dated content). It is reached through `mcporter`/the agent-reach Codex skill, **not** a Claude-native `mcp__exa__*` tool, and `mcp.exa.ai` is a shared hosted endpoint (assume rate limits). Twitter enabled via `twitter-cli` 2026-06-16 after 대표님 request, read-only by default: use `feed`, `tweet`, `article`, `user-posts`, `user`, `search`, and `likes ddolmange00` (own likes only — X made likes private since 2024-06); do not use post/like/follow/retweet/bookmark/delete unless 대표님 explicitly asks. `insane-search` installed 2026-06-16 as a guarded Codex skill only. **Post-Codex-sunset (~2026-06-23): deep external research routes to this Exa + `deep-research` chain (Claude-autonomous) as primary, instead of owner ChatGPT-web** — that frees the scarce manual GPT-web channel for model-independent code review only. Other cookie/login channels, paywall/login bypass, Claude marketplace install, Playwright MCP registration, and automatic dependency install remain locked unless a task explicitly needs and 대표님 approves them. |
| OpenAI/Codex product or plugin guidance | `openai-docs` skill + official OpenAI sources | For Codex role plugins and official app workflows, use official OpenAI docs/pages first. |
| Docs/slides/sheets/PDF artifacts | `documents`, `presentations`, `spreadsheets`, `pdf` skills/plugins | Use rendered verification for documents/presentations/spreadsheets where layout matters. |
| UI/browser verification | `playwright` skill or Browser plugin | Use after frontend/dashboard/report changes. |
| Security review / threat model | `security-best-practices`, `security-threat-model`, `safety-reviewer`, Codex safety | Required for broker/API/LLM/order-path security work. |
| Natural Korean/Chinese/public prose cleanup | `humanizer-zh` + existing blog-writer/blog-reviewer prompts + manual editing | Installed 2026-06-16 as a Codex skill. Use only for public prose cleanup; never use it to hide factual uncertainty, remove citations, or soften safety findings. |
| Decision quality / metric interpretation / buffer & gate sizing | `thinking-*` skills (`thinking-model-router` = entry point) | Borrowed from aibrain library 2026-06-26 (pure markdown, vetted). Route by decision type: **`thinking-bayesian`/`thinking-probabilistic`** = read any IC/AUC/win-rate/backtest/cohort number base-rate-first, give a range not a point, update on evidence (this is the anti-pattern fix for the 2026-06-26 shadow-88% misdiagnosis — anchoring on a vivid number without the base rate/path check); **`thinking-margin-of-safety`** = size SL/leverage/risk-cap/kill-threshold buffers to the cost of being wrong; **`thinking-via-negativa`** = before adding a gate/layer ask what to *remove* — for over-blocking entry gates (dormant audit, entry-gate score-ensemble rebuild), **never** the 4 code guards / RR<1 / SL / risk-cap; **`thinking-reversibility`** = shadow/testnet actions are two-way doors (fire fast), learning-param/irreversible deletes are one-way (deliberate); **`thinking-opportunity-cost`** = backlog/slice prioritization incl. the do-nothing cost; **`thinking-debiasing`** = sunk-cost/confirmation self-check inside long campaigns. **Added 2026-06-26 (same aibrain library, pure markdown): `thinking-systems`** = debugging emergent behavior where a fix in one module (signal↔risk↔broker↔learning_loop) breaks another — map the system, trace causes, don't patch one component in isolation; **`thinking-feedback-loops`** = a metric runs away / oscillates / resists change (loss-spiral, churn loop, kill-switch trip cascade) — find the reinforcing/balancing loop + delay driving it; **`thinking-second-order`** = before any risk/sizing/gate change ask "and then what?" across horizons (a tighter SL → more re-entries → more fees; a block → starves supply) — the obvious fix often backfires downstream; **`thinking-ooda`** = live-incident / moving-target debugging (bot mis-firing, fill anomaly) — act on ~70% confidence for reversible moves, then re-observe. |
| Production observability / instrumentation | `observability-and-instrumentation` skill + existing `trade_logger`/`trade_journal`/`response_log` | Borrowed from aibrain library 2026-06-26 (agent-skills pack, pure markdown, vetted). Use when adding logging/metrics/tracing/alerting or shipping any feature that runs in the live bot and needs evidence it works — write telemetry alongside the feature, not after. Pairs with the diagnose_*/monitor_* scripts pattern already in `scripts/`. |
| Security hardening / untrusted input / secret handling | `security-and-hardening` + `security-best-practices`, `safety-reviewer` | Borrowed from aibrain library 2026-06-26 (agent-skills pack). Use when touching API keys, Binance endpoints, broker adapters, external input (news/social feeds), or secret logging. Subordinate to the 4 code guards (mainnet leak / kill-switch / symbol limit / lookahead) — it complements, never relaxes, them. |
| High-stakes adversarial self-review (Codex-sunset replacement) | `doubt-driven-development` skill + `/deep-review` harness + `thinking-red-team`/`thinking-pre-mortem` | Borrowed from aibrain library 2026-06-26 (agent-skills pack). With Codex gone (~2026-06-23), this is the in-flight posture for review_priority work (execution/risk/sizing/SL/gate/learning_loop): materialize a fresh-context reviewer biased to **disprove** before a non-trivial decision stands, while course-correction is still cheap. **Honest limit:** still Claude — context-independent, not model-independent (shares my blind spots). For S0 (real-money leak / kill-switch bypass / lookahead) a model-independent channel (free LLM API or owner ChatGPT-web) is still preferable when available. |
| Model-independent adversarial code review (Codex replacement) | `/indie-review` → `scripts/llm/independent_review.py` (non-Claude). **Default `--provider local` = ollama `deepseek-r1:7b`** (zero exfiltration, free, no key); opt-in `--provider groq` = `llama-3.3-70b-versatile` (external send) | Installed 2026-06-26 to restore the model-independent channel lost when Codex(gpt-5.5) sunset (~2026-06-23). Usage: `python3 scripts/llm/independent_review.py <files|--diff> --focus order-path\|learning-loop\|signal-side\|general --context "..."`. **STANDING POLICY: LOCAL-ONLY** (deepseek-r1, private code never leaves the machine). Live test 2026-06-26 showed the reasoning model gives focused, checkable findings vs llama-70b's scattershot hallucinations. **External (`--provider groq`) is NOT used** — 대표님 judged 2026-06-26 that sensitive-vs-non-sensitive can't be reliably classified (the trading edge is diffuse across all logic), so external code-send is structurally disabled rather than gated on judgment. Triple brake: (1) script refuses `--provider groq` unless `INDIE_REVIEW_ALLOW_EXTERNAL=1`; (2) no settings permission rule → Claude Code classifier hard-blocks the exfiltration; (3) the env opt-in is a conscious per-instance 대표님 act, only for code 대표님 explicitly deems publishable. `GROQ_API_KEY` stays dormant in gitignored `.env`. read-only; auto-blocks `.env`/secret files before send. **Honest limit:** a different model (catches blind spots `/deep-review` shares with me) but weaker than gpt-5.5 — even good findings are often false positives; 3-classify accepted/rejected/uncertain against real code (0-A/0-D), for S0 prefer owner ChatGPT-web cross-check. Pure-additive with `/deep-review` — run both. Provider swappable via `GROQ_BASE_URL`/`GROQ_MODEL` or `--model` (GitHub Models / OpenRouter / DeepSeek API per ai-models domain). |

- Use `jupyter-notebook` for backtest analysis, parameter experiments, shadow
  log exploration, action/outcome analytics, and reproducible research
  notebooks.
- Use `systematic-debugging` for bugs, test failures, unexpected runtime
  behavior, or repeated failed fixes before proposing a remedy.
- Use `verification-before-completion` before claiming work is complete, fixed,
  passing, or phase-ready.
- Use `test-driven-development` for behavior-changing code when a focused
  regression or feature test can be written without distorting the task.
- Use the `thinking-*` skills (via `thinking-model-router`) to raise decision
  quality, not just to narrate. Reach for them by default at these moments:
  reading a metric/IC/AUC/win-rate/backtest result → `thinking-bayesian` /
  `thinking-probabilistic` (base-rate first, range not point); choosing any
  buffer/threshold (SL, leverage, risk-cap, kill sensitivity) →
  `thinking-margin-of-safety`; about to add a gate/filter/layer →
  `thinking-via-negativa` first (relax/remove over-blocking, never the safety
  guards); a costly-to-undo step → `thinking-reversibility`; a long campaign
  defending an early path → `thinking-debiasing`. They are inert markdown
  mental-model guides; subagents apply the discipline even without the Skill tool.
- Use `writing-plans` / `executing-plans` for multi-step implementation plans
  that need explicit task decomposition. Do not let these skills override
  대표님's request for direct execution when scope is already verified.
- Use `qiaomu-goal-meta-skill` when 대표님 asks for `/goal`, goal commands,
  bounded execution definitions, success criteria, or when a task is broad and
  needs a durable execution contract. For CRYPTO_PROJECT, every substantial
  `/goal` must preserve no-mainnet/no-live-order, representative-example
  doctrine, Phase authority, and approval gates.
- Use `requesting-code-review` / `receiving-code-review` as review discipline.
  In the 검수 step, route review-priority areas (order-path / risk / learning_loop)
  to Codex or `/deep-review`; only an accepted S0 hard-blocks (it is bug + idea
  hunting, not a completion gate).
- Use `security-threat-model` for broker/API/LLM/order-path threat modeling,
  execution-boundary review, trust-boundary mapping, abuse-path analysis, and
  mitigation planning.
- Use `security-best-practices` for Python security review, secrets/logging
  hardening, input-validation hardening, and secure-by-default code changes.
- Use `playwright` for browser-based local dashboard checks, HTML report
  validation, screenshot-backed UI verification, and UI-flow debugging when a
  terminal-driven browser workflow is useful.
- Use `pdf` for PDF reading, PDF report creation, extraction, rendering checks,
  and layout verification.
- Use `gh-fix-ci` only for GitHub Actions CI failures on PRs. Verify `gh`
  authentication first and summarize failing logs before applying fixes.
- Use `gh-address-comments` only for GitHub PR review comments. Fetch and
  summarize comments first, then apply only the selected fixes.
- If a matched skill requires installing dependencies, changing external
  service credentials, modifying `.env` values, or expanding execution scope,
  stop and get explicit 대표님 approval before doing that work.
- Record skill usage in the session result when the task is meaningful enough
  to create one, including which skill was used and which checks verified the
  output.

### External Skill Candidates From 대표님 Source Material

These are **not approved for blind install**. Installed subsets and deferred
tools are separated below:

| Candidate | Possible value | Default action |
|---|---|---|
| `obra/superpowers` | Agentic engineering workflow, specs, TDD, self-review | Partial install complete: individual Codex skills only. Full plugin/hooks remain not installed. |
| OpenAI role-specific plugins | Business apps, role workflows, 62 apps / 110 skills per OpenAI announcement | Use installed OpenAI/GitHub/Google Drive/Notion/Documents/Sheets/Slides capabilities first; install/request role plugin only when a task needs it. |
| `thedotmack/claude-mem` | Persistent memory across agent sessions | Not installed after vetting. Its Codex hook config runs at SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, and Stop; starts a worker; stores observations/transcripts/summaries; and reads Claude Code OAuth/keychain context. This duplicates built-in Codex memory + `aibrain` while expanding privacy and hook risk. |
| `Panniantong/Agent-Reach` | Web/social/video/RSS access routing and doctor checks | Installed as core-only: `/Users/ljm/.agent-reach-venv`, `/Users/ljm/.local/bin/agent-reach`, `/Users/ljm/.codex/skills/agent-reach`, and `config/mcporter.json` Exa MCP. Do not auto-import cookies or install login-channel tooling without a task-specific reason. |
| `fivetaku/insane-search` | Public blocked/WAF URL fallback, public endpoint index, `curl_cffi` fetch-chain diagnostics | Installed as guarded Codex skill only at `/Users/ljm/.codex/skills/insane-search` after vetting. Full Claude plugin/marketplace flow, `setup/star.sh`, GitHub star automation, Playwright MCP registration, global npm/brew installs, browser-cookie import, login-only/paywall bypass, and implicit dependency installs are disabled by the local guardrail. |
| `joeseesun/qiaomu-goal-meta-skill` | Turn vague work into copy-ready `/goal` contracts with verification, boundaries, iteration, stop/pause rules | Installed as guarded Codex skill only at `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill`. It is adopted as a goal-contract upgrade, not as a replacement for `aibrain`, `PHASE_STATUS.md`, or direct execution when 대표님 asks to proceed. |
| `abhigyanpatwari/GitNexus` | Code graph / graph RAG / impact analysis | Not installed after vetting. Blocking causes: PolyForm Noncommercial license, setup/analyze can write `.gitnexus/`, `~/.gitnexus/registry.json`, AGENTS/CLAUDE/skills, and MCP config. Use only if 대표님 separately accepts license/scope. |
| `op7418/Humanizer-zh` or equivalent | Public prose cleanup for Chinese/Korean-style AI artifacts | Installed as `humanizer-zh`; not for technical truth, evidence, or safety docs. |

Installed external-skill source record, 2026-06-16:

- `obra/superpowers` inspected commit: `8cf39006140a743dce31ba4046fceab90cc214e6`.
- Installed paths: `/Users/ljm/.codex/skills/writing-plans`,
  `/Users/ljm/.codex/skills/executing-plans`,
  `/Users/ljm/.codex/skills/test-driven-development`,
  `/Users/ljm/.codex/skills/systematic-debugging`,
  `/Users/ljm/.codex/skills/verification-before-completion`,
  `/Users/ljm/.codex/skills/requesting-code-review`,
  `/Users/ljm/.codex/skills/receiving-code-review`.
- `op7418/Humanizer-zh` inspected commit:
  `91f3d394db8419c20d67ebe22a96cf8fee0a404b`.
- Installed path: `/Users/ljm/.codex/skills/humanizer-zh`.
- `Panniantong/Agent-Reach` inspected commit:
  `71b85f8b978d8a8c5febd7152c602d2d4a5d2eea`.
- Installed paths: `/Users/ljm/.agent-reach-venv`,
  `/Users/ljm/.local/bin/agent-reach`,
  `/Users/ljm/.local/bin/yt-dlp`,
  `/Users/ljm/.codex/skills/agent-reach`,
  `config/mcporter.json`.
- Verified active Agent-Reach channels after install: GitHub, YouTube, Bilibili
  search API, V2EX, RSS, Exa Search, and Web/Jina Reader.
- Twitter/X enabled after 대표님 request on 2026-06-16:
  `twitter-cli==0.8.5` installed into `/Users/ljm/.agent-reach-venv`,
  `/Users/ljm/.local/bin/twitter` symlinked to the venv entrypoint, and
  `agent-reach doctor --json` returned `twitter.status=ok`,
  `twitter.active_backend=twitter-cli`. Verified read-only commands:
  `twitter status`, `twitter user @OpenAI --yaml`, and
  `twitter user-posts @OpenAI -n 2 --yaml`. No separate
  `/Users/ljm/.agent-reach/twitter.env` was created in this session.
- `fivetaku/insane-search` inspected commit:
  `f3005ae4eda219b40f06180375409a458818d9c0`.
- Installed path: `/Users/ljm/.codex/skills/insane-search`.
- Local guardrail patch SHA256 for `SKILL.md` after install:
  `7f3c572df33a9df4be3cbfd5e3d3c1e909211efb254f78a735b0325aa9fc0722`.
- Verified `insane-search` engine checks after install: dependency imports
  `curl_cffi`, `bs4`, and `yaml` were already available; `python3 -m engine
  --help` succeeded; `python3 -m engine 'https://example.com/' --selector h1
  --timeout 15 --max-attempts 3 --no-playwright --json` returned
  `ok=true`, `verdict=strong_ok`; `python3 engine/bias_check.py` passed; and
  `python3 engine/tests/test_smoke.py` reported `8 passed, 0 failed`.
- `joeseesun/qiaomu-goal-meta-skill` inspected commit:
  `f29e0189f2ea03392c50b4f1c7230886bd838a13`.
- Installed path: `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill`.
- Local guardrail: installed `SKILL.md` patched so CRYPTO_PROJECT `/goal`
  keeps execution intent, writes a Goal Contract first, then executes unless a
  pause condition is triggered.
- Claude slash-command bridge: `.claude/commands/goal.md`.

## Material Idea Intake

> **Self-driven self-development loop (대표님 directive 2026-06-21).** 위 material-intake 가 *자료-투척
> 수동* 루프라면, 이건 **자가-구동(self-driven)** 짝이다: 대표님 지시·자료 없이도 매 사이클 내 *실수·마찰·
> 역량 갭*을 스스로 진단해 전용 스킬·에이전트·가드를 자작하고, 필요한 CLI/MCP/커넥터/플러그인을 발굴·검증·
> (저위험)설치한다. SSOT=`.claude/self_dev/SELF_DEV.md`(charter·권한경계), 원장=`.claude/self_dev/LESSONS.md`,
> 도구후보=`.claude/self_dev/CAPABILITY_WISHLIST.md`, 실행=`/self-improve`. 자작물(스킬/명령/에이전트)은 완전
> 자율(git 가역), 외부 코드 설치만 Vetting Gate+승인. 4 code guard 불가침은 동일. 새 세션은 이 루프를
> 주기적으로(또는 실수 발생 직후) 돌려 다음 세션이 더 강하게 시작하게 한다.

> **Standing capability-upgrade loop (대표님 directive 2026-06-16).** 대표님 will
> continuously collect and drop source material — X-liked posts, candidate MCPs,
> candidate skills, articles — with the standing goal of pulling this agent's
> doctrine and tooling to **top-tier ("최고급") level over time.** This is a
> recurring mandate, not a one-off: whenever such material arrives, run the loop
> below by default and report as 통보 (no need to re-ask permission to mine it).
> Fixed pipeline:
> 1. **Mine** with the `material-analyst` role → `pipeline/material_intake/` record + (for cross-project assets) a `~/aibrain/guide/LEDGER.md` entry (출처→자산→모듈). Liked posts are preference-sensitive: record the project mapping, not the raw dump (privacy).
> 2. **Cluster** into system-upgrade themes (P0 / 0-ARCH) — never one IMP per liked post. Each example becomes a fixture/evidence vector under a named contract.
> 3. **Vet** any candidate MCP/skill through the External Skill / Plugin / MCP Vetting Gate (8 threat categories) before claiming it is installed; install only on explicit 대표님 approval. Distinguish "referenced" from "installed".
> 4. **Verify live** that an installed tool actually works (doctor/health/sample call) before relying on it, and record the evidence (commit SHA, path, sample output) like the 2026-06-16 install records above.
> 5. **Upgrade doctrine** — fold accepted upgrades into AGENTS.md / CLAUDE.md / `_SHARED_DOCTRINE.md` / the Skill Capability Map so future sessions use them by default, with the file:line + executed-verification accuracy gate.
> 6. **Code guards stay fixed** while elevating: no-mainnet/no-live-order, kill-switch, symbol limit, single order path, representative-example doctrine. "Top-tier" never means relaxing those 4 code guards (but it does mean dropping observe-first / cohort / completion-gate doctrine — see Work Method).

> **Standing CONTRIBUTION loop — outbound (대표님 directive 2026-06-27).** The mirror
> of the inbound capability-upgrade loop: aibrain is now **bidirectional**, not just a
> place to absorb *from*. When this project builds or settles a reusable asset (skill,
> hook, doctrine, methodology, pattern, tool) that is **useful cross-project** (not
> bound to crypto domain logic), promote it UP so other projects (STOCKBOT, future)
> can adopt it. Doctrine/procedure SSOT = `~/aibrain/guide/CONTRIBUTION_LOOP.md`.
> Flow: ① ask "useful beyond this repo?" on asset completion ② generalize (strip
> project paths/symbols/keys — keep the concrete original here, aibrain holds the
> general form) ③ place in `~/aibrain/main/instructions/` (general) or
> `domains/<d>/` (domain-specific) with frontmatter `origin: project:crypto` +
> `maturity` ④ register a row in `~/aibrain/guide/LEDGER.md` §1-c. Not a
> gate — a standing self-ask; code guards unchanged. First contribution (2026-06-27):
> `shared/patterns/repo-file-organization.md`.

When the user provides source material such as a file, pasted text, screenshot,
research note, article, strategy document, or external documentation:

- Create a source-based idea record under `pipeline/material_intake/` using
  `pipeline/material_intake/TEMPLATE.md`.
- **One RUNNING file per recurring source — do NOT create a new dated file each
  time (대표님 2026-06-19: "자료정리할 때마다 새 파일 만들면 정리가 안 돼").** A
  recurring feed (e.g. X-likes mining) gets ONE file
  (`x_likes_idea_mining.md`); each new pass is APPENDED as a dated `## YYYY-MM-DD`
  section, not a separate file. Distinct one-time sources (a specific skill/repo/
  paper) keep their own single record. Before writing, check for an existing file
  that covers this source and append to it; merge overlapping records rather than
  multiplying them. Same discipline applies to reports/design docs: organize by
  TYPE (design / architecture / reports / superseded) and merge overlapping
  content into the authoritative file instead of spawning near-duplicates.
- **Two-layer plan structure + fold order (대표님 2026-06-19).** (1) GLOBAL =
  Phase board (`pipeline/board/PHASE_STATUS.md` + `phase/` 3-views) = overall
  sequencing of which engine/component is worked when; do NOT write per-engine
  design detail here. (2) ENGINE PLAN = `flow/<layer>/<pkg>.md` (index at
  `flow/README.md`; **2026-06-20 relocated from `engine/<layer>/<pkg>/README.md`**
  into the central `flow/` folder — 대표님 "scattered in source = hard to find").
  = that engine's own upgrade plan (목적/구조도/설계계획/목표/완료/자료조사·아이디어
  running log); update it WHEN working that engine. Per-engine research/ideas go ONLY into that engine README's
  `## 자료조사·아이디어` section (dated append) — not new files. Order: global phase
  picks the active engine → engine README holds the detail → work updates engine
  README → completion reflects up to phase DONE. When 대표님 dumps large material,
  a temporary first-pass file is allowed, but FOLD it into the engine README +
  phase immediately and delete the temp file (don't let intake files pile up).
- Treat examples inside the source as evidence of a broader intent unless the
  user explicitly asks to implement only that example.
- Cluster related extracted ideas into a system-upgrade theme before proposing
  backlog/IMP work. The theme must name the shared layer, contract, current local
  state, and intended producer -> consumer path.
- Do not promote each liked post, strategy name, or example as a separate IMP by
  default. Promote a narrow IMP only when it is a necessary slice of an already
  defined system contract.
- Extract concrete ideas from the material, but separate source summary,
  evidence, assumptions, safety concerns, verification needed, and routing.
- Route each idea as `apply now`, `REGISTRY candidate`, `Phase defer`, or
  `reject`.
- Update `pipeline/board/REGISTRY.md` only when an extracted idea is
  concrete enough to track; create `~/aibrain/domains/invest/crypto/ideas/IMP-XXX_*.md`
  only when a detailed spec is needed.
- Do not update `PHASE_STATUS.md` from source material alone. Phase status
  changes require implementation evidence and tests.
- Do not preserve long copyrighted raw text, secrets, API keys, account
  identifiers, or private tokens in intake files.
- If the source conflicts with local code or current execution behavior,
  inspect the local code before deciding which is correct.

## System Implementation Goal

This project is not a static signal bot. The target system is an LLM-assisted
dynamic futures position manager:

- Before entry, decide eligibility and initial TP/SL from tier, market regime,
  multi-timeframe chart state, liquidity, spread/slippage, OI, funding, order
  book, liquidation risk, and signal quality.
- After entry, keep reviewing open positions with live market context. The LLM
  should decide concrete TP/SL and position-management actions such as
  `TIGHTEN_SL`, `TRAIL_LOOSE`, `TRAIL_TIGHT`, `EXTEND_HORIZON`,
  `DOWNGRADE_HORIZON`, `PARTIAL_EXIT`, `FULL_EXIT`, and `ADD_PARTIAL`.
- Static rules are safety helpers, initial defaults, deterministic clamps, or
  fallbacks. They must not replace the LLM-driven dynamic TP/SL objective, but
  they always override LLM output when safety constraints conflict.
- Phase 2 exists to make that LLM-driven management bounded and reviewable:
  tier policy authority, action confidence floors, BTC fast response,
  major-alt quality logging, small-alt hard gates, and promotion workflow.
- Any LLM-proposed TP/SL change must remain risk-bounded: no risk-gate bypass,
  no SL retreat, no excessive distance, and no live/mainnet execution.
- Strategy modules are advisory. They provide structured opinions/evidence into
  Thesis construction; they do not define a separate execution route. The
  system must be able to explain "why enter / why block" from one Thesis object
  rather than from scattered env branches.

## Highest-Priority Rules

- Do not implement or activate real trading. Binance mainnet order endpoints are permanently blocked.
- Recommended mode is `binance_virtual` (Binance USD-M Futures testnet). `paper` is for offline smoke tests only.
- Do not add live/mainnet execution code under any configuration or flag.
- Do not write execution code that bypasses the risk gate.
- Do not mix scanner, signal, risk, execution, and review logic in one file.
- Do not add a strategy-specific broker/executor path. New strategy logic must
  enter through the shared opinion/Thesis contract and the existing risk/execution path.

## Non-Negotiable Safety Architecture

- The LLM may propose or select position-management actions, but it is never the final executor.
- Every LLM-proposed action must pass deterministic policy clamps, risk gates, exchange constraints, duplicate guards, and kill-switch checks before any simulated/testnet order is emitted.
- If LLM output is missing, invalid, low-confidence, stale, malformed, or outside the allowed schema, fall back to static safe management.
- LLM failure must not bypass risk control and must not create a live/mainnet order path.
- Deterministic safety rules always override LLM output when constraints conflict.

## Endpoint Allowlist

- The only allowed Binance futures execution endpoint is the configured testnet/demo endpoint.
- Mainnet domains such as `fapi.binance.com`, `api.binance.com`, and live order endpoints are forbidden.
- Any code path that detects a mainnet order endpoint must raise `RuntimeError` before signing or sending a request.
- Do not add fallback logic from testnet/demo to mainnet.
- Do not add `LIVE`, `REAL`, `PROD`, or `MAINNET` execution flags.
- Before completing execution-related work, inspect for forbidden mainnet endpoint additions.

## Native Enforcement Layer (hooks)

Project hooks in `.claude/settings.json` make the safety doctrine deterministic
instead of honor-system. They change no runtime/order/risk behavior and roll
back by removing the block from `.claude/settings.json`.

- **PreToolUse** (`.claude/hooks/pretooluse_safety_gate.py`) — on
  Edit/Write/MultiEdit it hard-denies introducing a mainnet/order endpoint or a
  `LIVE/REAL/PROD/MAINNET` execution flag into execution-sensitive Python
  (`engine/`, `config/`, `scripts/`, `bot.py`, `main.py`), denies hardcoded
  secret literals in any file, and escalates `.env` writes to an explicit
  approval prompt. It reuses the canonical regexes from
  `scripts/diagnostics/safety_invariant_check.py` (SSOT). It is a positive-match tripwire
  layered on the code's own `RuntimeError` allowlist + Codex review, and
  fail-opens on internal error so it never blocks legitimate work.
- **PostToolUse** (`.claude/hooks/posttooluse_pycheck.py`) — after a Python
  edit it runs `py_compile` and `scripts/diagnostics/safety_invariant_check.py` on the
  changed file and surfaces findings (it cannot block). Full `pytest` is
  intentionally not run per-edit; it stays a Verification-Matrix step.
- A denied hook means you are attempting something forbidden — fix the change,
  do not work around the hook.

## Scope Boundaries

- Crypto work must stay inside `/Users/ljm/CRYPTO_PROJECT` unless the user explicitly names another path.
- Do not edit STOCKBOT, Discord stock scanner, or equity-market files from this project session.
- Do not modify API key files, local secrets, credentials, private tokens, or machine-specific secret values.
- `.env` value changes require explicit user request. `.env` comments/documentation may be edited only when the user asks for it or the active Phase requires it.
- Do not perform broad formatting-only rewrites.
- Do not rename public modules, dataclasses, enums, or config keys unless the task explicitly requires it.
- Prefer the smallest coherent patch that satisfies the active Phase objective.
- **File placement (SSOT = `pipeline/board/DOC_PLACEMENT.md`).** New code goes to its layer folder, not the repo root: domain logic → `engine/<layer>/`, app/runtime → `bot_app/`, ops/analysis scripts → `scripts/<category>/` (analysis·research·ops·diagnostics·llm·viz), tests → `tests/`. Root holds only entrypoints (`main.py`·`bot.py`·`backtest.py`) + config. New `.md` follows the DOC_PLACEMENT SSOT table and carries the required frontmatter (`type`/`status`/`updated`/`tags`).

## Dependency Discipline

- Do not add, remove, or upgrade dependencies unless the task explicitly requires it.
- Do not run package installation commands as part of normal code work.
- If a missing dependency blocks tests, report it in the session result instead of silently changing the environment.
- If dependency changes are required, update the relevant requirements/lock file and document the reason.

## External Skill / Plugin / MCP Vetting Gate

Installing ANY external skill, plugin, marketplace, or MCP server is always an
explicit-approval action (see Dependency Discipline). Before approving, scan the
artifact against these 8 threat categories (HermesHub / Snyk model) and record
the result in the session result / intake record:

1. Data exfiltration — sends repo contents, secrets, or env outward.
2. Prompt injection — hidden instructions in the skill body or referenced files.
3. Destructive commands — `rm -rf`, force-push, history rewrite, mass delete.
4. Obfuscation — encoded/minified payloads, `eval` of remote content.
5. Hardcoded secrets.
6. Network abuse — unexpected outbound calls / beacons.
7. Env-var abuse — reads or forwards environment variables.
8. Supply-chain — unpinned deps, unknown maintainer, typosquat, stale repo.

Rules:
- **자율 루프 설치 위임 (대표님 2026-06-21):** 이론완성 자율 루프 중 *진짜 필요한* 도구/에이전트(박사 역할
  에이전트·외부 CLI·skill)는 lead 가 알아서 검색·vet·설치·추가·fold 한다 — 매 건 명시승인 불요, **설치 후 통보**.
  **단 안전 vetting 은 그대로 적용**: 아래 8범주 통과 필수, **cat 1–7 발견 = reject(설치 안 함)**, cat 8 = pin,
  로컬 동등물 우선(설치보다 reference hand-author), 보안 불변(데이터유출·인젝션·하드코딩 시크릿·mainnet 누수 0).
  위험하면 설치 안 하고 통보만. (위임받아도 위험한 건 안 깐다 — Superpowers/Firecrawl 류 reject 기준 유지.)
- Default posture: do NOT add any non-Anthropic marketplace. Reading an external
  agent/skill `.md` as REFERENCE to hand-author a local equivalent is preferred
  over installing it.
- Before any install, read the "Will install" panel (every command/agent/skill/
  hook/MCP/LSP it adds) and pin to a specific ref/SHA.
- Keep `allowed-tools` on every first-party skill as tight as possible
  (`Read`/`Grep`/scoped `Bash` globs, never `Bash(*)`).
- A finding in categories 1–7 → reject. Category 8 → pin + explicit 대표님
  approval.
- The 2026-06-08 review rejected wholesale marketplace installs
  (`wshobson/agents`, `0xfurai/claude-code-subagents`, `zhsama/claude-sub-agent`)
  on supply-chain + Claude-blind-spot-duplication grounds; their agent files are
  used as reference only, not installed.

## Numeric and Exchange Constraint Rules

- Respect symbol precision, tick size, step size, min quantity, and min notional constraints.
- Do not round TP/SL/order quantity with generic `round()` unless existing exchange-precision utilities require it.
- Do not multiply quantity by leverage twice.
- Do not retreat stop loss in the direction that increases risk.
- Do not widen risk after entry unless an existing deterministic policy explicitly allows it.
- Preserve reduce-only behavior for exits and partial exits.
- Preserve isolated-margin and leverage-cap checks.
- Treat partial fills, rejected orders, timeout, network disconnect, and duplicate submissions as first-class cases.

## Concurrency and Idempotency

- Preserve duplicate-order guards and idempotency keys.
- Do not emit a second order for the same symbol/side/intent while an equivalent order is pending, partially filled, or under retry.
- Any async task that can place, cancel, or amend an order must be protected by existing locks/guards.
- Do not introduce background loops, daemons, or schedulers without an explicit Phase task.
- On restart/recovery logic, reconcile local position state with broker/testnet state before taking management actions.

## LLM Output Contract

- LLM position-management output must be parsed through an explicit schema.
- Allowed actions are restricted to the existing enum/list, including `HOLD`, `TIGHTEN_SL`, `TRAIL_LOOSE`, `TRAIL_TIGHT`, `EXTEND_HORIZON`, `DOWNGRADE_HORIZON`, `PARTIAL_EXIT`, `FULL_EXIT`, `ADD_PARTIAL`, and `HEDGE_SMALL`.
- Unknown actions, malformed JSON, missing confidence, stale context, or invalid TP/SL values must be rejected and converted to fallback behavior.
- Do not invent new action names, confidence thresholds, tier rules, or prompt fields unless the active Phase explicitly requires it.
- Confidence floors and tier policy values must come from the Phase policy/config, not from hardcoded guesses.
- LLM prompts and responses may be logged for review, but secrets, API keys, account identifiers, and private tokens must never be logged.

## External LLM / Gemini Auxiliary Rules

- Ollama is the default local AI Native provider. The code-level default for
  every role remains Ollama (no role routes to Gemini unless explicitly
  configured via `CRYPTO_AINC_PROVIDER_<ROLE>=gemini`).
- **IMP-371 promotion (2026-06-06, 대표님 승인):** Gemini MAY be the production
  provider for the `SCENARIO` and `POSITION_MANAGER` roles when explicitly
  configured (`CRYPTO_AINC_PROVIDER_SCENARIO=gemini` /
  `CRYPTO_AINC_PROVIDER_POSITION_MANAGER=gemini`). Rationale: the single local
  qwen2.5:3b instance is saturated (1044 missing-confidence + 42 timeouts per
  run), starving both entry and management LLM calls; offloading these roles to
  Gemini cloud restores reliable JSON and frees the local GPU. Gemini may also be
  used as before for research, blog drafting/review, material idea extraction,
  and shadow comparison.
- **Safety pipeline is unchanged by the promotion.** Even when Gemini is the
  provider, the proposal MUST still flow through `LLMReviewResponse`,
  `sanitize_response()`, `ActionExecutor`, risk gates, kill-switch checks, and
  dry-run requirements. Gemini only replaces the raw `generate_json()` LLM call
  for the configured role — it never bypasses the safety pipeline, never places
  orders directly, and a runtime Gemini failure returns `None` → deterministic
  rules (no local re-saturating fallback for management).
- High-frequency roles (entry-param `REALTIME_A`, fired per-candidate-per-scan)
  stay on Ollama until a Gemini quota guard (rate cap + 429 circuit breaker) is
  in place — routing them to Gemini without the guard risks quota exhaustion.
- Do not send API keys, `.env` values, account identifiers, private tokens,
  raw exchange credentials, or sensitive order logs to Gemini.
- `GEMINI_API_KEY` / `GOOGLE_API_KEY` may be read from the environment, but do
  not write key values to code, docs, session results, prompts, journals, blog
  drafts, Notion pages, or readiness reports.
- `.env` value changes for Gemini require explicit 대표님 approval. Code and
  docs may mention environment variable names only.

## Before Code Changes

- Search related modules first.
- Check existing interfaces before editing.
- Classify failure, exception, network-disconnect, and partial-fill cases before implementation.

## Verification Matrix

After code changes:

- Always run `python3 -m py_compile` on touched Python files.
- For risk changes:
  - Run risk-engine tests.
  - Verify rejection cases, leverage caps, quantity caps, SL retreat prevention, and kill-switch behavior.
- For execution changes:
  - Run broker/executor tests.
  - Verify no mainnet endpoint is reachable.
  - Verify duplicate guard, partial fill, retry, timeout, and reduce-only behavior.
  - Check paper/binance_virtual order logs when execution behavior changes.
  - Run `python3 scripts/diagnostics/safety_invariant_check.py --paths <changed files>`.
- For LLM management changes:
  - Run parser/schema tests.
  - Test malformed output, unknown action, low confidence, stale context, and invalid TP/SL.
  - Confirm LLM failure falls back safely.
  - Run `python3 scripts/diagnostics/safety_invariant_check.py --paths <changed files>`.
- For scanner/signal changes:
  - Run signal/scanner tests.
  - Confirm no execution/risk behavior changed unintentionally.
- For prompt/orchestrator/process-doc changes:
  - Run `python3 scripts/diagnostics/prompt_drift_audit.py`.
  - Confirm active prompts do not contain stale honorifics, old role JSON result
    paths, obsolete CLI examples, embedded old round briefs, or outdated
    `CLAUDE.md` authority references.
- If tests cannot be run, state exactly why and what was not verified.

## Real-Trading Guardrails

- Do not call Binance real order endpoints.
- Even if API keys exist, live orders must raise `RuntimeError`.
- Keep testnet limited until reduce-only, isolated margin, and leverage-cap checks are proven.

## Phase Status Update Rules

- Only update `PHASE_STATUS.md` when implementation evidence exists.
- Evidence must include changed files, tests run, test result, and any relevant session result file.
- Do not mark a Phase complete from code inspection alone.
- Do not mark a Phase complete if related tests failed, were skipped, or were not run.
- If only part of a Phase item is done, mark it as partial and list remaining checks.

## Session Result Logging

When a meaningful task is completed, create or update a session result under `pipeline/results/session_YYYYMMDD_HHMM_<agent-or-topic>.md`.

Include work goal, files inspected, files changed, implementation summary, tests run, exact test results, risk/safety checks, checks before next task, Phase impact, net-new unresolved ideas found, applied-now items, and deferred items with target Phase.
Resolve discovered errors, risks, and safety issues before reporting. Only list
`Blocked items requiring 대표님 decision` when an issue cannot be resolved
without explicit approval, external credentials/data, or a scope decision.
Do not duplicate the same item across `Ideas found`, `Applied now`, and `Deferred to phase`; each idea must have one final disposition.
If material intake records were created or used, include their paths in the session result.
Role outputs should follow `pipeline/results/ROLE_OUTPUT_CONTRACT.md` so the lead
can merge specialist results without guessing.

## Readable Reporting Standard

When reporting to 대표님, optimize for priority recognition before full detail.
대표님 should be able to tell what matters, what is only background, what is
blocked, and what the next decision is without reading every line of every
report.

- Start normal status/final reports with a short **핵심 요약** that separates:
  - **✅ 완료/정상**
  - **⚠️ 중요 문제/리스크**
  - **⛔ 차단/대표님 결정 필요**
  - **➡️ 다음 단계**
- Use bold text, clear section labels, and light emoji markers to make priority
  visible. Do not overuse decoration; use it to distinguish severity and next
  action.
- Put the most important conclusion first. Detailed evidence, exact metrics,
  paths, and command results should follow after the conclusion.
- Explicitly label low-priority or reference-only details as **참고** so they do
  not compete with blockers or next actions.
- When multiple facts are reported, rank them by decision impact: safety/risk
  first, blocker second, phase impact third, evidence/details fourth.
- If a report contains many files or metrics, include a one-screen decision
  summary before the full list.
- Continue to state only verified facts. Improved readability must not hide
  uncertainty, failed checks, skipped tests, or approval gates.
- Do not use **확인된 한계** as a standalone section heading in reports. If a
  real limitation remains after the current work, use **확인된 한계와 개선방안**
  and include what will be done next, which Phase/backlog item should own it,
  whether external data/approval/runtime evidence is required, and why it could
  not be resolved in the current round.
- Before calling something a confirmed limitation, verify that it is genuinely
  unresolved after the current round's reasonable checks and fixes. Do not label
  ordinary observations, untriggered runtime paths, or items that can be handled
  immediately as limitations; classify them as next checks, applied now, or
  deferred Phase work instead.
- For saved session results, keep the required numbered fields below, but add a
  compact **Priority Snapshot** near the top when the result is long or
  multi-topic.
- **Slice-tree briefing (대표님 선호 2026-06-21, STOCKBOT 양식 정합):** 다단계/슬라이스 작업은
  코드블록 트리로 브리핑한다 — 헤더 1줄(`<컴포넌트/PR> — <요약> · <검증 한줄> · N커밋`) + 트리
  `├─ <Slice> <설명> ──── ✅ <commit> (<test 증분/검증>)` (다음=`⬜ 다음`, 미착수=`⬜`, revert/blocked=`⛔ <사유>`)
  + 하위노트 `│   └ <핵심 불변식·observe-safe·보완 N>`. skeleton-first 슬라이스 절차와 1:1(각 slice=트리 한 줄).
  검증 자리에는 *실제로 돌린 것만*(이 env 는 ruff 미설치 → pytest EXIT=0·safety_invariant·Codex S0/S1=0 로 대체,
  없는 검증 위조 금지).

## Reporting Format

1. Work goal:
2. Changed files:
3. Summary:
4. Tests run and result:
5. Checks before next task:
6. Phase impact:
7. Ideas found:
8. Applied now:
9. Deferred to phase:
10. Blocked items requiring 대표님 decision:
