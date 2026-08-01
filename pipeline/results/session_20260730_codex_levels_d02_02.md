---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-01 approval fold and D02-02 input producer consumer catalog design
runtime_started: false
network_used: false
phase_changed: false
---

# D02-02 — input authority·Fact/Producer/Consumer catalog

## 판정

**D02-01~02 APPROVED/FOLDED — 대표님 승인 2026-07-30.**

- 대표님이 승인한 D02-01 A1~A17, A19~A20, A22~A27을 `DECIDED`로 동기화했다.
- D02-01 A18/A21은 승인 범위 밖이며 D05/D06 cross-layer fold 전까지 OPEN이다.
- D02-02 A1~A25, A27~A33, A35~A38이 승인됐다. A26/A34는 승인 범위에서 제외되어 OPEN이다.
- 구현, consumer cutover, Phase 완료를 뜻하지 않는다.

## 범위와 경계

- working tree base commit: `92ce99da`
- runtime/bot/collector/network: 시작·사용 없음
- mainnet 주문·서명·account code: 변경 없음
- code 변경: 없음
- 기존 dirty working tree의 bootstrap/CHECKLIST/D01·공통 설계 산출물은 되돌리지 않았다.

## current-tree evidence

- current input은 whole `SymbolSnapshot + LevelConfig`; 02는 mark, health, all candle windows, frame/capture/watermark를
  직접 읽는다.
- operational producer는 VPVR, confirmed swing, UTC daily naked POC다.
- profile shape/VAH/VAL/histogram은 계산되지만 typed LevelBook publication에 보존되지 않는 partial surface다.
- SESSION/ROUND/AVWAP/PROJECTED_LIQUIDATION은 inspected levels scope에서 enum/docs-only다.
- `LevelEvidence.liquidation_density`는 schema-only이며 producer를 찾지 못했다.
- direct consumers는 03/04/08과 scan/UI projection이다. 05/06은 resolved geometry의 indirect consumer이고 09는
  lossy lineage의 indirect attribution consumer다.
- manage는 latest snapshot을 읽어 book을 재조립하며 immutable LevelBook publication ref가 없다.
- current producer test는 kind subset을 허용해 required producer 미실행을 완전히 검출하지 못한다.

## D02-02 design result

- mark-independent `StructuralAssemblyInput`과 mark-bound `RelationProjectionInput`을 분리했다.
- recursive canonical value allowlist와 verifier rehash로 capability-bearing object/value substitution을 거부한다.
- static `LevelProducerSpec`, versioned `LevelAssemblyManifest`, `ProducerExecutionScope`, runner-stamped
  `ProducerResult`를 정의했다.
- producer closure를 ID가 아니라 timeframe/window/session execution-scope equality로 고정했다.
- dependency readiness와 candle payload-derived `StructuralWindowDisposition`을 분리했다.
- producer는 value-only payload/candidate만 내고 assembler만 StructuralLevel/LevelBook을 발행한다.
- positional role은 producer candidate에서 제거하고 relation projector만 BELOW/OVERLAPS/ABOVE를 산출한다.
- consumer authority를 callsite+purpose+query 단위로 나누고 raw producer result/candidate 접근을 금지했다.
- query dependency-set 기반 quality totality matrix와 runner-precommitted `ConsumerQueryExecutionTrace`를 정의했다.
- UI projection을 source identity·truncation·omission manifest가 있는 display-only type으로 제한했다.

## 독립검수

사용 역할과 범위:

- researcher/traceability: current producer/input/config/assembly fact와 absence claim 대조
- architecture/QA: 03~09/UI consumer와 identity/query closure 대조
- safety hostile: capability, producer omission, self-attestation, candidate injection, optional-failure false-PASS 반증

### Accepted 후 보완

- producer kind subset false-PASS → selected/classified/registered/executed/result execution-scope exact equality.
- required/optional downgrade → verifier-owned disjoint/unique manifest + unknown default-deny.
- arbitrary `Observed[object]`/metadata capability → recursive value allowlist + deep canonicalization.
- raw Level append/candidate injection → value-only payload + runner stamp + sole assembler publication authority.
- producer self-attested identity/digest → runner/verifier recompute.
- whole snapshot hidden reads → minimal slice + verifier-derived staged access manifest.
- fake actual-read 증명 → enforceable expected/materialized/accessible equality로 교정.
- coverage readiness와 value-dependent structural abstain 혼합 → two-stage disposition 분리.
- global consumer family privilege → generated callsite/purpose/query binding.
- global ACTIVE boot fiction → accepted book-scope selected producer surface로 제한.
- global DEGRADED blocking → query assessed dependency set에 project.
- conditional/no-output query evidence 유실 → persistent `ConsumerQueryExecutionTrace`.
- LevelBook 비유래 micro geometry에 가짜 ref 강제 → LevelBook-derived geometry만 equality, micro source ref 별도.
- current mark-derived VPVR lower clamp → target mark-invariance fixture와 제거 의무 등록.

### Rejected/closed

- enum 존재를 구현 완료로 보는 주장: runtime producer evidence가 없어 기각.
- 05/06/09가 current direct LevelBook consumer라는 주장: inspected production scope에서 direct import/query는 찾지
  못했으나 indirect geometry/attribution consumer로 분류했다.
- current levels package가 network/order authority를 가진다는 주장: inspected scope와 설계 경계에서 근거 없어 기각.
- producer candidate가 support/resistance role을 소유해야 한다는 주장: mark-bound relation authority와 충돌해 기각.

최종 delta gate는 safety, traceability, architecture/QA 세 reviewer 모두 `remaining accepted S0 0 / S1 0`으로
종결됐다. 구현·cutover·D02-09 evidence는 검수 범위 밖이며 계속 미완이다.

## OPEN cross-layer decisions

- `D02-02A26`: 03→04→05→06→08/09 identity inheritance — 각 layer fold 필요
- `D02-02A34`: schema-only liquidation density와 projected-liquidation producer disposition — D02-05 필요

## 실행 검증

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src \
  python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels
```

- 결과: progress `100%`, exit code `0`
- local LibreSSL/urllib3 warning 1건; levels test failure는 아니며 환경 변경 없음

```bash
python3 scripts/diagnostics/safety_invariant_check.py --paths <changed D02 docs/results>
git diff --check
```

- safety invariant check: `PASS`, exit `0`
- `git diff --check`: output 없음, exit `0`
- governance: D02-01 rows `27 = 25 DECIDED + 2 OPEN`; D02-02 rows `38 = 36 PROPOSED + 2 OPEN`
- parent map: `D02-01 DECIDED; D02-02 PROPOSED`

## 변경 파일

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_01.md`
- 본 세션 결과

## 다음 승인 지점

대표님 승인 시 D02-02의 proposed rows를 `DECIDED`로 fold하되 A26/A34는 OPEN 유지한다. 이후
**D02-03 시간·PIT·provenance·publication identity** 설계로 이동한다.
