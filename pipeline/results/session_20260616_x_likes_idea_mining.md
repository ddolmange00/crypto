## Work goal

대표님 X 좋아요 목록을 `agent-reach`/`twitter-cli`로 읽고, CRYPTO_PROJECT에 반영할 수 있는 아이디어를 근거 기반으로 분류한다. 런타임 코드는 변경하지 않는다.

## Files inspected

- `/Users/ljm/.codex/skills/agent-reach/SKILL.md`: X/Twitter 접근은 agent-reach를 우선 사용해야 하므로 라우팅 규칙 확인.
- `/Users/ljm/.codex/skills/agent-reach/references/social.md`: `twitter-cli` likes 제한과 안정 명령 확인.
- `project_brain/CHARTER.md`: 대표님 예시를 큰 틀로 해석하고 전략을 Thesis 참고 의견으로만 쓰는 원칙 확인.
- `project_brain/MISSION.md`: 아이디어 파이프라인과 자가발전 뇌 목적 확인.
- `project_brain/AUTHORITY.md`: backlog/material/Phase 권위 확인.
- `project_brain/state/STATUS.md`: 현재 backlog와 R7/아이디어 파이프라인 위치 확인.
- `project_brain/state/JOURNAL/2026-06-07_dashboard_overhaul.md`: 최신 JOURNAL 확인.
- `pipeline/SESSION_EXECUTION_FLOW.md`: skill/MCP/workflow 라우팅 현황 확인.
- `pipeline/improvements/PHASE_STATUS.md`: R3/R4/R5/R7 현재 상태와 defer 위치 확인.
- `pipeline/material_intake/TEMPLATE.md`: intake 형식 확인.
- `pipeline/material_intake/2026-06-16_agent_skill_upgrade_sources.md`: Agent-Reach/Twitter 설치 상태와 외부 skill gate 확인.
- `pipeline/material_intake/2026-06-16_qiaomu_goal_meta_skill_source.md`: goal/workflow material 기록 패턴 확인.
- `project_brain/knowledge/_material_template.md`: aibrain material 기록 형식 확인.
- `project_brain/knowledge/materials/MAT-0001_github_crypto_repos_2026-06-14.md`: TradingAgents/conviction 관련 기존 자료와 중복 확인.
- `project_brain/research/github_2026-06-14/09_rl_ml_trading.md`: Bull/Bear debate와 local gap 근거 확인.
- `engine/decide/signal/thesis_builder.py`: 현재 ThesisBuilder 계약과 disqualifier 구조 확인.
- `engine/decide/signal/thesis_type.py`: thesis_type 축과 breakout/range/reversal 분류 확인.

## Changed files

- `pipeline/material_intake/2026-06-16_x_likes_idea_mining.md`: X 좋아요 기반 아이디어 인테이크 기록 생성.
- `project_brain/knowledge/materials/MAT-0003_x_likes_project_ideas_2026-06-16.md`: aibrain material 계층에 프로젝트 적용 매핑 생성.
- `pipeline/results/session_20260616_x_likes_idea_mining.md`: 세션 결과 기록.

## Summary

`twitter likes ddolmange00 -n 200 --json`로 좋아요 165건을 읽었다. 프로필의 likes 카운트는 167이지만 현재 X endpoint/session이 반환한 것은 165건이므로, 누락 2건은 추정하지 않았다.

후보는 크게 네 갈래였다: 트레이딩 구조/전략 아이디어, 에이전트 워크플로, 외부 도구/스킬, 과장 성과/좋아요 유도. 채택 후보는 런타임 기능이 아니라 `market_memory_state`, regime transition matrix, Bull/Bear debate, strategy correlation/smoothness, breakout thesis evidence, workflow routing hygiene 같은 상위 구조로만 남겼다.

## Research / context checked

- Active Phase, files, tests, prior session results, or external primary sources reviewed before implementation.
- Material intake records used or created:
  - Created `pipeline/material_intake/2026-06-16_x_likes_idea_mining.md`
  - Created `project_brain/knowledge/materials/MAT-0003_x_likes_project_ideas_2026-06-16.md`
- Agents / specialist roles used: none. The available multi-agent tool requires explicit user request for subagents in this environment; this task was handled locally.
- Task packet or bootstrap used: manual bootstrap from `project_brain/` + Phase board + material template.
- Role output contract used: material intake / Material Idea Analyst style, executed by lead session.

## Absence / missing-implementation claims checked

- Claim: Ljung-Box/autocorrelation market-memory feature is not implemented in the inspected runtime paths.
- Search scope: `engine`, `scripts`, `tests`, `aibrain`, `pipeline`.
- Evidence: `rg -n "autocorr|autocorrelation|Ljung|Box|serial correlation|memory" engine scripts tests aibrain pipeline` found no Ljung/autocorrelation implementation under runtime code; only unrelated memory/session references and one research mention of signed-trade autocorrelation.
- Result: `not found in inspected scope`.

- Claim: regime state/transition infrastructure exists, but a next-state Markov probability matrix is not currently a runtime decision feature.
- Search scope: `engine`, `scripts`, `tests`, `aibrain`, `pipeline`.
- Evidence: `RegimeStateStore`, `macro_regime_provider`, transition logging, and `scripts/analyze_macro_regime_transitions.py` exist; no Markov transition matrix consumer was found.
- Result: `partial only`.

- Claim: TradingAgents/Bull-Bear debate idea is already captured as a source-material candidate.
- Search scope: `project_brain/knowledge/materials/MAT-0001_github_crypto_repos_2026-06-14.md`, `project_brain/research/github_2026-06-14/09_rl_ml_trading.md`.
- Evidence: MAT-0001 and the research file explicitly map TradingAgents debate to `ThesisBuilder`/conviction repair.
- Result: `implemented elsewhere` as material, not runtime.

## Tests run and result

- Command: `PATH=/Users/ljm/.local/bin:$PATH agent-reach doctor --json`
- Result: PASS
- Exact output or summary: Twitter status `ok`, active backend `twitter-cli`.

- Command: `PATH=/Users/ljm/.local/bin:$PATH twitter likes ddolmange00 -n 200 --json -o /tmp/ddolmange00_x_likes_20260616.json`
- Result: PASS
- Exact output or summary: returned 165 liked posts and saved them to `/tmp/ddolmange00_x_likes_20260616.json`; raw private preference dump not committed.

- Command: Python classifier over `/tmp/ddolmange00_x_likes_20260616.json`
- Result: PASS
- Exact output or summary: count 165; languages `en=92`, `ko=25`, `zh=18`, `es=14`, `ja=8`, `zxx=6`, `tr=2`; preliminary hits were 62 trading/strategy, 103 agent workflow, 64 tool/repo, 6 hype/promo-risk.

- Command: `python3 scripts/prompt_drift_audit.py`
- Result: PASS
- Exact output or summary: `prompt drift audit: PASS`

- Command: `python3 scripts/aibrain_manifest.py --verify`
- Result: PASS
- Exact output or summary: `엔진 무결성 OK (9 파일 MANIFEST 일치)`

## Risk / safety checks

- Mainnet endpoint inspection: no runtime code or endpoint changed.
- Risk gate / reduce-only / duplicate guard impact: none; no order, broker, risk, or execution file changed.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Checks before next task

- If implementing MI-001, inspect available statistical dependencies first; do not add dependencies without approval.
- If implementing MI-002, use existing regime journals and require sample floors before any behavior change.
- If implementing MI-008, update workflow docs only after deciding exact triggers; avoid always-loaded bloat.

## Blocked items requiring 대표님 decision

- None for source intake.

## Phase impact

- Phase affected: R7 workflow/tooling hygiene, R4 regime behavior, R5 learning/conviction loop.
- Status change: `none`
- Evidence: material records created only; no implementation or phase completion claim.

## Ideas found

- Observe-only `market_memory_state` using Ljung-Box/autocorrelation before trend/reversion opinions.
- Next-state regime transition matrix from existing transition logs.
- Bull/Bear structured debate as reinforcement for existing MAT-0001 conviction repair.
- Engine/strategy correlation and roughness diagnostics as learning inputs.
- Breakout thesis evidence generalized by `ThesisType.BREAKOUT`, not copied from one strategy.
- BTC/macro beta collapse guard as alt-entry and winner-management review context.
- Dynamic workflow routing triggers for long-running/adversarial tasks.
- Periodic skill/hook/token hygiene audit.

## Applied now

- Created a source intake record.
- Created an aibrain material mapping.
- Created this session result.

## Deferred to phase

- Deferred idea: market-memory state.
- Target Phase: R4/R5.
- Reason for deferral: needs quant validation and forward evidence.

- Deferred idea: dynamic workflow routing docs.
- Target Phase: R7 / AB-0014.
- Reason for deferral: instruction rewrite is separate from source intake and should avoid bloat.

## Notes for PHASE_STATUS.md update

- No status change. If desired later, R7 can mention `MAT-0003` as a new material source for future R4/R5/R7 candidates.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
