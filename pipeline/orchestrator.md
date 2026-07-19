# CRYPTO_PROJECT - Agent Orchestrator Guide

> Role: routing guide for creating specialist agents or specialist passes.
> Authority: `AGENTS.md` and `PHASE.md` remain higher priority.
> If multi-agent tooling is unavailable, use this as a checklist for separate Researcher/Coder/QA/Backtester passes.

---

## 1. Routing Table

| 작업 유형 | 투입 에이전트 | 결과 파일 |
|---|---|---|
| Phase/코드베이스 현황 파악 | Researcher | session result section or `pipeline/results/session_*` |
| 자료 기반 아이디어 추출 | Material Idea Analyst | `pipeline/material_intake/YYYYMMDD_HHMM_<slug>.md` |
| 코드 버그 수정 / 기능 구현 | Coder | session result section or `pipeline/results/session_*` |
| 구현 후 단위·회귀 테스트 | QA | session result section or `pipeline/results/session_*` |
| 시그널/파라미터 성능 검증 | Backtester | session result section or `pipeline/results/session_*` |
| 실행/주문/리스크 안전성 검토 | Execution/Safety Auditor | session result section or `pipeline/results/session_*` |
| 문서/Phase/REGISTRY 정리 | Documentation Curator | session result section or `pipeline/results/session_*` |
| 블로그 글 생성 / 개발일지 작성 | Blog Writer | `pipeline/blog/drafts/YYYY-MM-DD_<slug>.md` |
| 블로그 초안 검수 | Blog Reviewer | session result section or `pipeline/results/session_*` |
| 블로그 미디어/다이어그램 기획 | Media Planner | draft media plan or `pipeline/blog/drafts/assets/**` |
| 노션 업로드 / 발행 | Notion Publisher | Notion page link/id in session result |

Specialist prompts:

| Role | Prompt |
|---|---|
| Researcher | `pipeline/prompts/researcher.md` |
| Material Idea Analyst | `pipeline/prompts/material_idea_analyst.md` |
| Coder | `pipeline/prompts/coder.md` |
| Backtester | `pipeline/prompts/backtester.md` |
| QA | `pipeline/prompts/qa.md` |
| Execution/Safety Auditor | `pipeline/prompts/execution_safety_auditor.md` |
| Documentation Curator | `pipeline/prompts/documentation_curator.md` |
| Blog Writer | `pipeline/prompts/blog_writer.md` |
| Blog Reviewer | `pipeline/prompts/blog_reviewer.md` |
| Media Planner | `pipeline/prompts/media_planner.md` |
| Notion Publisher | `pipeline/prompts/notion_publisher.md` |

---

## 1-A. Delegation Rules

1. Lead reads `PHASE.md` first and owns final decisions.
2. For a fresh session, run `python3 scripts/research/session_bootstrap.py` when current
   Phase/latest-result context is not already loaded.
3. For non-trivial implementation or multi-file work, generate a task packet:
   `python3 scripts/research/task_packet.py --goal "<goal>" --paths <files...>`.
4. 대표님 has pre-approved discretionary multi-agent use. Spawn role-specific
   agents without separate per-task permission when doing so materially improves
   speed, quality, independent verification, or investigation breadth. This does
   not override explicit-approval gates for `.env` values, dependencies,
   credentials, Notion publishing, runtime collectors, execution-scope expansion,
   or live/mainnet execution.
5. Spawn or run Researcher before Coder when the task touches unfamiliar code,
   trading policy, external/current facts, or multiple modules.
   Researcher must use the absence-claim gate before reporting that something
   is missing or not connected.
6. Spawn or run Coder only after the target files, interfaces, expected tests,
   and safety constraints are known.
7. Spawn or run QA after Coder for any behavior change.
8. Spawn or run Backtester when signal/risk/strategy/execution changes could
   alter performance or selection behavior.
9. Spawn or run Execution/Safety Auditor for broker, order type, TP/SL,
   reduce-only, duplicate guard, reconnect, partial fill, Binance endpoint, or
   LLM action execution changes.
10. Do not run two code-writing agents on the same file, dataclass, enum, public
   config key, or shared interface at the same time.
11. Researcher, Material Idea Analyst, QA, Backtester, and Execution/Safety Auditor are
   read-only unless the lead explicitly assigns a documentation/report update.
12. Sub-agents do not decide Phase completion. Lead updates `PHASE.md`
   only after evidence and tests.
13. Every role output should follow `pipeline/results/ROLE_OUTPUT_CONTRACT.md`.
14. Before marking Phase work done, verify the relevant completion gate in `PHASE.md` and the owning V3 layer plan.
15. The final session result must list which roles were used, what they found,
    what was applied, and what was rejected or deferred.

---

## 1-B. Recommended Agent Mix By Task

| Task | Required Roles | Optional Roles |
|---|---|---|
| Small doc/process update | Lead only | Documentation Curator |
| Material analysis / idea mining | Material Idea Analyst + Researcher | Backtester for data claims |
| Narrow bug fix | Researcher + Coder + QA | Execution/Safety Auditor if execution/risk touched |
| Signal or indicator feature | Researcher + Coder + QA + Backtester | Material Idea Analyst if source-driven |
| Risk policy change | Researcher + Coder + QA + Execution/Safety Auditor | Backtester if performance changes |
| Broker/order/execution change | Researcher + Coder + QA + Execution/Safety Auditor | Backtester for PnL/slippage effects |
| LLM TP/SL manager change | Researcher + Coder + QA + Execution/Safety Auditor | Backtester/shadow reviewer |
| Phase board or REGISTRY update | Researcher + Documentation Curator | Material Idea Analyst if source-driven |
| Blog post / development log | Blog Writer + Blog Reviewer | Researcher for fact-heavy posts |
| Media-heavy blog post | Blog Writer + Media Planner + Blog Reviewer | Notion Publisher after approval |
| Notion publishing | Notion Publisher + Blog Reviewer | Media Planner if image-heavy |
| Prompt/orchestrator/process-doc update | Documentation Curator + QA | Researcher for authority conflicts |

---

## 1-C. External LLM / Gemini Routing

Gemini is an auxiliary provider, not an Ollama replacement.

Allowed use:

- Researcher or Material Idea Analyst may use sanitized source material for
  idea extraction and evidence summaries.
- Blog Writer / Blog Reviewer may use sanitized project/session results for
  draft or review assistance.
- Phase 3 comparison may record Gemini output as shadow-only data, separate from
  `ActionExecutor` and broker paths.

Forbidden use:

- Do not route Gemini output directly into order, broker, risk, TP/SL, or
  `ActionExecutor` execution authority.
- Do not change `generate_json()` default provider from Ollama.
- Do not send `.env` values, API keys, account identifiers, private tokens, raw
  exchange credentials, or sensitive order logs to Gemini.
- Do not use Gemini output to mark a Phase complete without implementation
  evidence and local tests.

Helper:

```bash
python3 scripts/gemini_auxiliary.py --role research --prompt-file <sanitized.md> --allow-external
python3 scripts/gemini_auxiliary.py --role blog --prompt-file <sanitized.md> --allow-external
```

The helper requires explicit `--allow-external` and reads the key only from
`GEMINI_API_KEY` or `GOOGLE_API_KEY`.

---

## 2. IMPACT_SCOPE 분류 (review-priority 판단 — 경로 = `00_auto_trade/src/auto_trade/`)

> ⚠️ **BACKTEST_REQUIRED 는 현재 dormant.** V2 `backtest.py`(시뮬레이터·preset)는 2026-07-20 purge —
> V3 backtest/replay CLI 는 아직 없다(`backtester` 역할 dormant 참조). 따라서 아래 scope 분류는 지금
> **review-priority(deep-review/quant-reviewer/safety-auditor) + `pytest tests/auto_trade` 회귀**를 언제
> 강하게 걸지 판단하는 데 쓴다. V3 backtest 도구가 배선되면 "BACKTEST" 열을 되살린다.

### review-priority 핵심 모듈 (변경 시 독립검수 + 회귀 강제)

```
strategy/**  weapons/**  scenario/**   — 시그널/엣지/기하 (signal-side)
observe/indicators.py  observe/conditions.py  observe/robust_stats.py
risk/engine.py            — 진입 리스크 게이트 (evaluate_entry_intent)
risk/sizing.py  risk/edge_policy.py     — 사이징·엣지 게이트
manage/stops.py  manage/service.py  manage/payoff.py  manage/lifecycle.py  — 청산/관리/RR
app/entry_execution.py  app/exit_execution.py  execute/**  — 주문 경로·paper 섀도우 브로커
infra/config.py           — RuntimeConfig(symbols·leverage·risk SSOT)
```

### IMPACT_SCOPE 분류표

| scope | 조건 (base = `auto_trade/`) | 처리 |
|---|---|---|
| `signal` | `strategy/**`, `weapons/**`, `scenario/**`, `observe/indicators.py` 변경 | 독립검수(signal-side) + `pytest tests/auto_trade` |
| `risk` | `risk/engine.py`, `risk/sizing.py`, `risk/edge_policy.py` 변경 | 독립검수(order-path) + 회귀 |
| `execution` | `app/entry_execution.py`, `app/exit_execution.py`, `execute/**` 변경 | 독립검수(order-path, PnL 관련) + 회귀 |
| `manage` | `manage/**` (stops·service·payoff·lifecycle) 변경 | 독립검수(order-path) + 회귀 |
| `infra` | `infra/kill.py`, `infra/notify.py`, `learn/ledger.py` 변경 | 회귀(REVIEW: kill=order-path, learn=learning-loop) |
| `docs` | docstring, 주석, `.md` 파일 | SKIP |
| `logging` | 순수 로깅/저널 추가만 | SKIP |

### Prompt/process-doc verification

When `AGENTS.md`, `pipeline/orchestrator.md`, or `pipeline/prompts/*.md` changes:

```bash
python3 scripts/diagnostics/prompt_drift_audit.py
```

When execution, risk, config, runtime, or LLM action files change:

```bash
python3 scripts/safety_invariant_check.py --paths <changed files>
```

When validating AI Native action history or Phase 3 LLM position management
quality:

```bash
python3 scripts/llm_action_ledger.py --strict
```

---

## 3. Coder Spawn 템플릿

```
당신은 CRYPTO_PROJECT 전담 Python 코더입니다.
`pipeline/prompts/coder.md` 를 전문 숙지 후 작업합니다.

## 작업 목표
[작업 내용 구체적으로]

## 수정 대상 파일
- [파일 경로 1]: [수정 내용]
- [파일 경로 2]: [수정 내용]

## 금지 사항
- 실거래 코드 추가 금지
- 지정된 파일 외 수정 금지
- kill_switch 우회 금지

## 완료 조건
1. python3 -m pytest tests/ -q 전체 PASS
2. python3 -c "import [수정 모듈]" 오류 없음
3. session result의 Coder section 또는 `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`에 보고

## 보고 양식
{
  "작업목표": "",
  "변경파일": [],
  "핵심변경요약": "",
  "테스트결과": "",
  "D항목": [],
  "운영전확인사항": []
}
```

---

## 4. QA Spawn 템플릿

```
당신은 CRYPTO_PROJECT QA 테스터입니다.
`pipeline/prompts/qa.md` 를 전문 숙지 후 작업합니다.

## 검증 대상 (코더 변경 파일)
- [파일 경로 1]
- [파일 경로 2]

## IMPACT_SCOPE
[signal / risk / execution / infra / docs / logging]

## 검증 항목
[총괄이 지정한 특이 검증 사항]

## 결과 저장
session result의 QA section 또는 `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`
```

---

## 5. Backtester Spawn 템플릿

> ⚠️ **DORMANT (2026-07-20):** V2 `backtest.py`·preset 은 purge — V3 backtest CLI 부재. 아래 preset
> 기반 템플릿은 V3 backtest 도구 배선 후에만 유효하다. 현재는 `pytest tests/auto_trade` 회귀 또는
> `learn/attribution.py` 실현경제(paper-shadow 사후) 인용으로 대체(backtester.md dormant 블록 참조).

```
당신은 CRYPTO_PROJECT 백테스터입니다.
`pipeline/prompts/backtester.md` 를 전문 숙지 후 작업합니다.

## 백테스트 목적
[회귀 검증 / 파라미터 최적값 탐색 / 기준선 재확보]

## 실행 preset
[ALL / CORE / TREND_HUNTER / ...]

## 기준 비교 대상
[변경 전 수치: ...]

## 결과 저장
session result의 Backtester section 또는 `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`
```

---

## 6. 다도메인 작업 분담 패턴

```
1. Lead: 대표님 요청 해석 → active Phase 확인 → 역할 분리 계획 작성
2. Researcher: 관련 파일/테스트/세션 결과/공식 문서 read-only 조사
3. Lead: 조사 결과로 적용 범위, 안전 제약, 테스트 매트릭스 확정
4. Coder: 비중복 파일 범위만 구현
5. Execution/Safety Auditor: execution/risk/LLM action 변경이면 안전 검토
6. Backtester: BACKTEST_REQUIRED이면 성능/회귀 검증
7. QA: 독립 테스트와 import/smoke 검증
8. Lead: 결과 취합 → `PHASE.md`/`01_flow_V3/PLAN.md`/session result 업데이트 → 대표님 최종 보고
```

---

## 7. Historical Brief Rule

Do not embed old round briefs or stale task bundles in this active orchestrator.
Historical implementation briefs belong under `pipeline/briefs/**`,
`pipeline/rounds/**`, or saved `pipeline/results/session_*` records, and must be
revalidated against `PHASE.md` and current code before reuse.

---

## 8. 영역 분리 기준 (병렬 코더 투입 시)

> 경로 = `00_auto_trade/src/auto_trade/`.

| 영역 A | 영역 B | 충돌 위험 |
|---|---|---|
| `strategy/**`·`weapons/**` | `risk/**` | 없음 — 분리 OK |
| `strategy/**`·`weapons/**` | `observe/**` | 없음 — 분리 OK |
| `app/entry_execution.py`·`execute/**` | `risk/**` | 없음 — 분리 OK |
| `dashboard/**` | `auto_trade/**` | 없음 — 분리 OK (대시보드는 store 직독, ee86f96 결합해제) |
| `infra/config.py` (RuntimeConfig) | 다른 파일 | 충돌 위험 — 단일 코더만 |
| `weapons/A_pullback_swing/**` | `weapons/A6_breakdown_short_swing/**` | 없음 — 분리 OK (weapon 폴더별 독립) |
