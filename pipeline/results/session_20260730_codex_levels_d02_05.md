---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-04 approval fold and D02-05 producer family contract design
---

# D02-05 — producer family 계약

## Status

- D02-04 A1~A38 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 동기화했다.
- D02-05 A1~A44는 독립검수 READY 후 **대표님 승인으로 DECIDED**됐다.
- 이 승인은 current implementation, planned producer activation, D02-06~09, Phase 완료를 의미하지 않는다.

## Current-tree evidence

- operational: per-timeframe VPVR HVN/LVN/POC, H1+ confirmed swing clusters, UTC-daily naked POC special facts.
- partial: profile layer publication, producer-specific readiness, exact recipe/member provenance, lifecycle correction.
- schema/enum-only: SESSION, ROUND, AVWAP, PROJECTED_LIQUIDATION, liquidation density.
- current mark gate deletes candle-only output; empty payload types collapse multiple readiness meanings.
- swing output loses member polarity/provenance; naked POC can confuse observed-after-gap touch with provable first touch.

## Proposed design

- producer output을 profile/candidate/special/dynamic/context 5개 class로 분리했다.
- producer+timeframe+window/session exact scope와 output-class child scope, assessed frontier, confirmation tail, typed disposition,
  expected==materialized==result child-set closure를 정의했다.
- VPVR/SWING/naked POC의 kind/origin/capability, provenance, correction/lifecycle를 고정했다.
- session/round/AVWAP은 planned target으로 계약만 정의하고 runtime ACTIVE 주장을 금지했다.
- own-position projected liquidation은 06/08에 유지하고 02 target kind/density를 제거하도록 제안했다.
- D02-09 acceptance 25개와 D02-05 decisions A1~A44를 제안했다.

## Research

- local source/tests/consumer mapping을 우선했다.
- `agent-reach doctor`에서 Exa/Jina available 표시를 확인했으나 실제 Exa/Jina shell 요청은 DNS 실패했다.
- native search로 TradingView volume profile/periodic profile/AVWAP와 official Binance GitHub kline schema를 보조 확인했다.
- 외부 정의는 scope/anchor/time semantics 보조 근거이며 local execution authority로 사용하지 않았다.

## Independent review

- current-tree auditor: producer inventory, wiring, readiness, inert/schema-only surfaces.
- QA: producer→query→03/04/05/08 capability/readiness/special-fact boundary.
- safety: swing confirmation tail, AVWAP anchor availability, naked POC correction, projected liquidation authority.
- accepted pre-draft findings은 §44~57 target requirements로 반영했다.

### Post-draft accepted and closed

- **S0 AVWAP hindsight:** selector self-reported subset 우회를 확인했다. verifier가 exact boundary input으로 eligible universe를
  재계산하고 required==considered∪excluded, unique/no-extra/no-omission, deterministic winner 또는 AMBIGUOUS, acyclic
  selection→compute→later-consumer stage를 강제하도록 수정했다. safety 재검수 `CLOSED/READY`.
- **S1 output readiness:** VPVR profile과 structural candidate가 단일 disposition을 공유하던 문제를 output-class child result와
  child-set exact closure로 분리했다. QA 재검수 `CLOSED/READY`.
- **S1 naked identity:** immutable epoch identity와 correction-sensitive profile revision, lifecycle revision을 3분리했다.
  safety 재검수 `CLOSED/READY`.
- **S1 temporal/catalog drift:** A34의 cross-time ref 문구를 수정하고 D02-02 §17.1/§17.3 schema supersession, session/round/AVWAP
  mapping, `ACTIVE|PLANNED|RETIRED` status와 `NOT REGISTERED` disposition을 단일 최신 catalog 권위로 정리했다. worker/QA
  재검수 `CLOSED/READY`.
- **S2 assessed-domain wording:** disposition을 assessed-domain 전용이라고 한 절대 문구를 child-scope assessment outcome으로
  고쳐 no-domain failure/abstain과 모순을 제거했다.

### Local model-independent review disposition

- local `deepseek-r1:7b`, `signal-side`, D02-05 구간을 7개 bounded chunk로 실행했다.
- **rejected:** “VPVR가 mainnet 주문경로”, “exact ref가 민감정보/체크 우회를 만든다”, “VWAP 자체가 미래 데이터”,
  “completed session high/low가 실시간 누수” — 파일·line·producer→order 경로 증거가 없고 설계의 cutoff/availability/무주문
  경계와 반대인 일반론이다.
- **rejected:** 보완된 AVWAP eligible-set closure·naked POC state·swing confirmation을 다시 S0라 한 주장 — 역할 검수와
  본문 exact contract 대조에서 해당 우회가 닫혔다.
- **accepted/uncertain:** 0. 로컬 모델 출력은 구체 근거가 없어 설계를 추가 변경하지 않았다.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/02_levels/research.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_04.md`
- `pipeline/results/session_20260730_codex_levels_d02_05.md`

## Verification

- independent role review: worker `READY`, QA `READY`, safety `READY`; unresolved S0/S1 0.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels`
  → exit 0, collected 102 tests.
- `python3 -m py_compile ...scan.py ...snapshot_registry.py` → exit 0.
- `safety_invariant_check.py --paths <02 design docs + levels code> --skip-env-keys` → `PASS`.
- `prompt_drift_audit.py` → `PASS`.
- markdown local-link checker → `PASS (7 files)`.
- approval-fold decision audit → D02-04 `DECIDED=38`; D02-05 `DECIDED=44`, non-DECIDED=0.
- `session_bootstrap.py` → Phase 2, `paper-shadow @ mainnet public data`, 주문·서명 코드 0 재확인.
- `git diff --check` → exit 0.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-01 A18/A21 and D02-02 A26 cross-layer fold.
- D02-06 merge/match numeric recipe, D02-07 query geometry, all implementation/cutover/evidence.
