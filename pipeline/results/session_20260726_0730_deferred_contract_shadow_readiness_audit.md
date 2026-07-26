---
type: session-result
status: verified-planning
date: 2026-07-26
scope: [phase2, evidence-capture, m6, m7, kill-exit, event-window, m10]
---

# 이월 계약·승격용 shadow 데이터 준비도 감사

> **권위 경계:** 이 문서는 2026-07-26 시점의 비권위 감사 snapshot이다. 실행 순서·상태의 권위는
> `PHASE.md` → `01_flow_V3/PLAN.md` → 각 layer `plan.md`이며, `CHECKLIST.md`는 대표님 지시의 파생 view다.

## 1. 대표님 지시와 결론

대표님 지시: M6 secondary/reverse, M7 LLM proposal journal·06 risk routing,
REVERSAL/ADVERSE flow 이력, kill_exit, O6 EVENT_WINDOW, M10 stress/property를 다시 대조하고,
**섀도우 데이터가 정교한 학습·튜닝 증거가 되도록 필요한 구조를 데이터 전에 구현하는 계획으로 남긴다.**

결론은 다음과 같다.

1. 기존 이월 목록은 일부 stale하다. flow 이력 producer→PIT reader→manage와 ADVERSE/REVERSAL 소비는 이미
   실배선됐고, `manual:` kill flatten도 실제 활성이다.
2. 실제 미완성은 M6 secondary/reverse 종단 계약, M7 production proposal path, O6 단일 provenance,
   M10 live lifecycle/restart/concurrency, drawdown kill counterfactual consumer다.
3. 더 근본적인 선행 결함은 **promotion-grade Evidence Capture Contract 부재**다. 현 원장은 결정론적 manager
   진단에는 쓸 수 있지만 미발화 분모·결측원인·정책/feature provenance·거절·반사실을 완전히 복원하지 못한다.
4. 따라서 구조·producer·journal·semantic replay·fault/property 검증을 먼저 완성하고, 이후 기록을
   promotion-grade 기준선으로 삼는다. 실제 threshold 튜닝·drawdown 처분 승격·LLM 신뢰 가중은 데이터 뒤다.

## 2. 감사 범위와 방법

- 검토 순서: `PHASE.md` → `01_flow_V3/CHECKLIST.md`(파생 view) → `01_flow_V3/PLAN.md` →
  `01_observe/06_risk/08_manage/09_learn/10_infra plan.md`. 계획 권위는 CHECKLIST를 제외한 이 순서다.
- 실코드 경로: `00_auto_trade/src/auto_trade/{app,observe,manage,risk,infra,learn}`
- 테스트 경로: `tests/auto_trade/{app,observe,manage,risk,infra,learn}`
- 역할 분리:
  - lead: 권위·producer→consumer→journal 통합 판정
  - M6/reversal/kill 감사: flow·reverse·terminal safety 렌즈
  - M7/data 감사: LLM proposal·PIT journal·학습데이터 렌즈
  - O6/M10 감사: event provenance·restart/concurrency 렌즈
- 코드·runtime·DB·`.env` 변경 없음. 이 문서화는 runtime 시작·중단이나 외부 provider 활성 승인이 아니다.

## 3. 현행 사실 판정

| 항목 | 판정 | 실코드 근거 | 실제 잔여 |
|---|---|---|---|
| flow history + ADVERSE/REVERSAL | **구현·실배선** | `app/scan.py:517-561` → `infra/flow_observations.py` → `app/flow_reader.py:279-337` → `app/manage_execution.py:1120-1131` | 장기 derived factor/non-fire journal, composed E2E |
| M6 secondary | **policy-only** | `manage/models.py:48`, `manage/priority.py:171-179`; live producer 없음 | SAME/OPPOSITE/CORRELATED producer, secondary ADD geometry |
| M6 reverse | **EXIT_ONLY까지만** | `manage/service.py:1567-1576`; open position 중 반대진입은 `risk/engine.py:112-150`에서 차단 | terminal-proof lifecycle, fresh 03→06→07 handoff |
| M7 | **typed clamp helper-only** | `manage/llm.py:39-85,113-185`; production caller/bootstrap provider 없음 | provider-neutral outbox, full trace, final-plan reroute |
| kill_exit | **부분 활성** | `app/manage_execution.py:330-367,449-536` | manual=실제 flatten; drawdown=would-flatten; daily_loss=dormant |
| O6 EVENT_WINDOW | **부분·분절** | `observe/macro_calendar.py`, `app/entry_execution.py:660-713`; `observe/conditions.py:194-207`는 no_feed | keyless publisher, one fact/revision, journal/approval provenance |
| M10 | **상당 부분 검증** | 231 pair conflict, 주요 crash-resume/ADD revalidation 존재 | live lifecycle producer, 실제 CAS 경합, pending restart matrix |

검사 범위에서 확정 S0는 발견하지 못했다. 다만 reverse를 terminal proof 없이 구현하거나 drawdown 처분을
비용정직 counterfactual 없이 승격하면 S1이 된다. O6·evidence journal 미완성 상태로 성능을 해석하는 것도
데이터 진실성 S1이다.

## 4. 핵심 선행 계약 — promotion-grade Evidence Capture

### 4.1 Scan denominator

각 `frame×strategy×side`마다 다음 중 하나를 반드시 남긴다.

- `candidate`
- `abstain`
- `defer`
- `reject`
- `error`

typed reason, detector input, threshold와 signed margin, missing/stale/future, confidence/disqualifier,
evidence refs, input/config/code digest, event/available clocks를 보존한다. materialized scenario만 저장하는
선택편향을 제거한다.

### 4.2 Decision context

- raw/derived flow 값, sample count·baseline, factor fire/non-fire
- HTF pattern·volume·momentum, conviction group contribution
- macro event kind/window/revision/source/fallback/multiplier
- lifecycle before/after, pending effect/action/version
- 모든 candidate와 elected/suppressed 이유·evidence
- policy/config/schema/code/model/prompt version

동일 source frame에서 반복되는 5초 manage tick은 idempotency key로 중복을 제거하되 conflict는 숨기지 않는다.

### 4.3 Risk→execution→outcome closure

- 06 `allowed/deny/no_inputs`를 반환 전에 durable 기록
- proposal/decision/intent/approval/effect/client-order/fill/position id 완전 조인
- baseline/applied sizing, approved/actual qty, fee·funding·slippage·impact, book snapshot identity
- suppressed candidate, reversal expiry, would-flatten, deterministic-vs-LLM plan의 사후 markout·MAE/MFE·net-R
- expected/written/conflict/error와 gap interval을 `CaptureCompletenessManifest`로 기록

운영 rolling flow store와 3일 dashboard snapshot은 runtime projection이다. 결정 시점 compact derived evidence와
multi-horizon learning series는 실험 전체 기간 append-only로 보존한다.

## 5. 구현 큐

### P2-D0 — evidence/data foundation

소유: `09_learn/plan.md`, `10_infra/plan.md`.

1. ScanDispositionRecord와 DecisionContextSnapshot을 TDD로 추가한다.
2. 06 logger-only early deny/no-input을 durable trace로 바꾼다.
3. execution/outcome/counterfactual id closure와 completeness manifest를 추가한다.
4. 저장 context 기반 semantic replay와 data-quality gate를 추가한다.

### P2-O6 — EVENT_WINDOW 단일축

소유: `01_observe/plan.md`.

1. local calendar publisher를 external credential과 분리한다.
2. versioned `EventWindowFact`를 snapshot→scenario→risk→manage→journal에 같은 revision으로 전달한다.
3. `NONE/missing/stale/future/error/schedule_exhausted`를 구분한다.
4. strategy hard-block과 risk size-only 정책을 분리한다.

### P2-M10 — lifecycle/restart/concurrency

소유: `08_manage/plan.md`, `10_infra/plan.md`.

1. service 상수 `prior=None/exit_pending=False/within_grace=False`를 durable live state로 교체한다.
2. lifecycle before/after와 pending provenance를 journal에 저장한다.
3. 합법 pending-state restart generator와 실제 action CAS matrix를 추가한다.
4. NaN/inf/missing/stale/future·long/short metamorphic·statement crash property를 추가한다.

### P2-M6 — secondary/reverse

소유: `08_manage/plan.md`.

1. current position과 fresh scenario를 SAME/OPPOSITE/CORRELATED로 분류한다.
2. SAME용 secondary add geometry·leg ownership을 정의한다.
3. `ReverseProposal`을 `CANDIDATE→EXIT_REQUESTED→EXIT_TERMINAL→REVALIDATED→CONSUMED/EXPIRED`로 영속화한다.
4. full-close terminal 전 opposite intent=0, terminal 뒤 새 frame의 03→06→07만 허용한다.
5. partial/UNKNOWN/cancel-fill/crash/stale version/kill retrip을 검증한다.

### P2-KX — drawdown kill counterfactual

소유: `08_manage/plan.md`, outcome consumer는 `09_learn`.

1. mark-only seed를 executable bid/ask/depth+fee+impact+slippage 기반 가상 청산으로 확장한다.
2. 실제 hold 결과와 multi-horizon markout·MAE/MFE·net-R을 kill epoch로 조인한다.
3. `manual:`은 현행 실제 flatten 유지. `drawdown:`/`daily_loss:` 실제 처분 변경은 **🔒대표님 승인** 뒤다.

### P2-M7 — proposal path

소유: `08_manage/plan.md`, 06 consumer 경계는 `06_risk/plan.md`.

1. schema에 TP/review/evidence/disqualifier와 model/prompt/schema/policy version을 완성한다.
2. append-only proposal outbox와 prompt/input digest→raw→parsed→clamp→baseline→final→route/outcome trace를 만든다.
3. tick은 LLM을 기다리지 않고 exact fresh proposal만 소비한다. 실패 시 deterministic byte parity를 보장한다.
4. P0/P1·hard SL 완화, qty/leverage/broker 직접 제안, 새 add geometry 생성은 금지한다.
5. ADD는 기존 06→07, reduce/protect는 기존 protective lane으로만 재주입한다.
6. 외부 provider credential·실호출 활성은 별도 대표님 승인 대상이다.

### P2-D1 — data-ready E2E

`scan observation/disposition → flow/event context → manage facts/proposal → 06 → 07 effect → decision/evidence
journal → outcome/counterfactual → restart semantic replay`를 한 번에 검증한다.

승격용 데이터 기준선 조건:

- PIT/lookahead violation = 0
- silent sink gap = 0
- 필수 decision→risk→effect→outcome join closure
- 동일 input/version replay 결정 일치
- restart/concurrency에서 duplicate fill/reduce=0, protection parity 유지

## 6. 데이터 전·후 경계

### 데이터 전에 구현

- 모든 producer/schema/consumer/journal/replay/fault-property harness
- O6/M6/M7/kill counterfactual/lifecycle의 standard single path
- 데이터 완결성·PIT·join·restart gate

### 데이터 뒤에 판정·튜닝

- OI/taker/funding·secondary/reversal numeric threshold
- drawdown kill 실제 flatten 승격과 daily-loss 처분
- LLM confidence/model/prompt 가중
- trade style별 horizon과 AcceptanceSpec 최종 수치
- nested purged WFA, DSR/PBO/FDR, untouched holdout, net-R/PF 승격

## 7. 검증 증거와 문서 반영

- M6/flow/kill 집중 감사: 관련 **94 tests PASS**. 감사 시작 전 code tree가 clean이었고, 이후 본 턴은
  문서만 변경했다.
- M7/journal/attribution 집중 감사: 관련 **71 tests PASS**.
- 이는 기존 기반 모듈의 회귀 증거이며 M6/M7/O6/M10 잔여 runtime 배선 완료 증거가 아니다.
- 전체 `tests/auto_trade`는 이 문서화 턴에 재실행하지 않았다. 현 HEAD의 최신 전체 증거는
  `PHASE.md`에 기록된 **3515 passed (2026-07-26)**다.
- 변경 문서: `PHASE.md`, `01_flow_V3/CHECKLIST.md`, `01_flow_V3/PLAN.md`,
  `01_observe/06_risk/08_manage/09_learn/10_infra plan.md`, 본 session result.
- Phase 영향: Phase 2 유지. 기존 누적분은 삭제·변조하지 않고 diagnostic/provisional로 구분하며,
  P2-D1 통과 뒤 promotion-grade baseline 시각을 별도 기록한다.
