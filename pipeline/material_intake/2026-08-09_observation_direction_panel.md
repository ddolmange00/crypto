# Material Intake - 관찰탭 AI·방향판독 스크린샷

## Source

- Date: 2026-08-09
- Source type: `screenshot` + `manual note`
- Source path or reference: 대화 첨부 이미지(관찰탭 BTC 화면)
- User request: 사라진 로컬 LLM 해석 박스 복구와 방향판독의 근거·정확도 연구 및 보완
- Sensitivity: `private`

## Source Summary

- Key point: AI 카드가 사라지고 `롱 3 · 숏 0` 판독이 실제로 믿을 수 있는지 알 수 없다.
- Evidence: 화면에 `봇 관측 583.3분 전`, `레짐 전환 구간`, 1h/4h 순매수와 구조 여유가 동시에 표시됨.
- Limits or uncertainty: 한 장의 화면만으로 미래 방향 정확도는 평가할 수 없음.

## Project Relevance

- Active Phase fit: Phase 2-R Replay Lab의 제품표면 및 01 Observe→09 Learn 검증 계약
- Affected modules or docs: `scripts/ops/desk_ui.html`, `scripts/ops/desk_data.py`, 01 Observe research
- Existing local pattern to reuse: desk 30분 stale 경고, V3 freshness/provenance, ABSTAIN, calibration SSOT
- Conflicts with current code or policy: 구 패널이 stale·중첩 evidence를 표 수로 합산하고 confidence 근거가 없음

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | AI payload 캐시로 DOM 재생성 뒤 복원 | TF 변경 뒤 AI 카드 소실 재현 | 관찰탭 안정성 | 늦은 응답의 타 심볼 덮어쓰기 | 브라우저 TF/탭/심볼 회귀 | `apply now` |
| MI-002 | 독립 증거·stale·모순·ABSTAIN 계약 | 583분 관측을 현재 롱표로 사용 | 거짓 확신 제거 | 검증 전 점수를 확률로 오독 | unit + 현 DB read-only probe | `apply now` |
| MI-003 | horizon별 OOS calibration | 현재 accuracy 표본/label 없음 | 향후 empirical reliability | lookahead·중첩 label 누수 | purged walk-forward/holdout | `Phase defer` |

## Apply Now

- Idea: MI-001, MI-002 및 LLM을 evidence-id selector인 explanation consumer로 제한
- Files to inspect first: 관련 UI/API/producer/테스트와 direction feed schema
- Files to change: `scripts/ops/desk_ui.html`, `scripts/ops/desk_data.py`, 테스트·01 research·session result
- Tests / checks: py_compile, targeted pytest, live 브라우저 TF 재렌더, read-only stale probe, safety invariant

## Deferred To Phase

- Deferred idea: forward-return label·horizon/regime calibration과 reliability UI
- Target Phase: 09 Learn + 11 Replay, Stage 2
- Prerequisite: event-time/source provenance와 충분한 point-in-time 표본
- Reason for deferral: 현재 10시간 feed는 정확도 추정에 부적합

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE.md updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260809_observation_direction_evidence.md`

## 2026-08-09 stale explanation follow-up

- User-provided text showed flow `1h +8.3% / 4h +9.1%`, funding `+0.0041%`, and
  `transition` next to a 702.8-minute stale warning.
- Read-only durable-store comparison confirmed all three are from the same old BTC observation
  generation (latest stored timestamp 2026-08-08 15:57:50 KST), not current directional facts.
- `ABSTAIN` is therefore correct. The wording was incomplete because funding and transition
  still read like current context even though the final data-state sentence disclosed staleness.
- Applied: flow/funding now say `N분 전 과거 관측` and `현재 근거 아님`; stale transition says
  it cannot represent the current regime. Context-only groups such as RSI cannot be selected by
  the LLM as direction evidence. Age text is normalized only for cache identity so the displayed
  age remains truthful without causing an Ollama regeneration loop.

## 2026-08-09 live-window / RSI follow-up

- User clarification: stale age만 표시하고 끝내지 말고 봇이 꺼져도 현재 1h/4h 측정 진행 상태를 보여야 하며,
  RSI가 실제 전략 도구인 이유와 역할도 설명해야 한다.
- Root correction: 저장 1h/4h 값은 latest closed bar one-point fact였고 snapshot age는 bar close age가
  아니었다. public kline의 forming bar clock+taker field를 보존해 live preview와 직전 확정값을 분리했다.
- RSI disposition: generic vote는 reject. 실제 무기 역할(L4 mean reversion, RF1 reentry,
  BM2/A6 anti-chase)을 `modifier/strategy_context`로 설명하되 deterministic contribution은 0으로 유지했다.
- Verification target: forming boundary/progress, impossible taker rejection, stale bot+fresh public isolation,
  UI clock rendering, digest wall-clock normalization.

## 2026-08-09 active-TF / fact-verification follow-up

- User intent: 3분봉 한 개를 추가하는 것이 아니라 전략 구현 전에 모든 관측 데이터의 원천·시간창·품질을
  검증하고 정직하게 노출하는 공통 베이스를 완성한다.
- Code evidence: bot M3 collection was already implemented and wired through active L4 requirement;
  the desk alone omitted M1/M3/M5. All 19 code-active weapons require the set
  `1m/3m/5m/15m/1h/4h`.
- Applied: six-TF desk surface plus `observation_provenance.v1`, public event-time OI quadrant,
  direction-feed provenance migration, IV expiry contract, and live-mark level rebase.
- Correction to the prior RSI note: desk 120-bar RSI is not detector RSI because weapon windows/seeds and
  companion conditions differ. The UI now describes roles only and does not claim any strategy leg is
  satisfied or blocking. Exact state remains deferred until detector-owned typed condition trace exists.
