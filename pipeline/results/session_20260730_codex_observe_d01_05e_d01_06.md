# Session Result — Codex 01_observe D01-05E·D01-06 설계 연속

- 날짜: 2026-07-30 KST
- 작업 유형: 설계 토론 문서 연속 작성
- 최종 상태: **D01-05·D01-06 DECIDED — 대표님 승인 2026-07-30**
- 제품 Phase: Phase 2 유지 — 본 설계 토론으로 Phase/구현 완료 상태를 변경하지 않음
- 런타임: 시작하지 않음

## 대표님 지시

`지금 하던 작업 이어서 계속 설계문서 하자`

검증된 실제 마지막 커서는 `01_flow_V3/01_observe/CODEX_DESIGN.md`의
`D01-05E — recovery single-flight·retry budget·backpressure·소유권`이었다. 공식 제품 큐
`P2-D0→O6→M10→M6→KX→M7→D1`과 미커밋 설계 토론 커서를 분리해 판정했다.

## 사용 역할·스킬

| 역할/스킬 | 조사 범위 | 채택 결과 |
|---|---|---|
| lead | planning SSOT, 00/01 설계, observe/app/infra 코드·테스트 | 실제 커서 확정, D01-05E·D01-06 작성 |
| researcher sub-agent (read-only) | PHASE→CHECKLIST→PLAN→layer docs→latest session result | D01-05E 커서와 공식/비공식 상태 drift 교차확인; 채택 |
| `writing-plans` | 설계 경계·파일 책임·검증 가능한 작업 단위 | 새 sibling plan을 만들지 않고 기존 Codex 토론 문서에만 반영 |
| documentation-curator/adversarial reviewer (read-only) | D01-05E·D01-06와 실코드·부모 상태·session result | S1 2건·S2 5건 accepted, identity 1건 uncertain→명시 결정으로 해소; 전건 반영 |

## 실코드 대조 범위

- `00_auto_trade/src/auto_trade/app/scan.py`
  - 심볼별 semaphore, per-symbol cooldown/network retry, executor publication 경계
- `00_auto_trade/src/auto_trade/app/loops.py`
  - tick timeout/cancel과 loop health
- `00_auto_trade/src/auto_trade/app/supervisor.py`
  - worker restart budget/backoff/GIVEN_UP
- `00_auto_trade/src/auto_trade/app/worker_group.py`
  - critical worker 분류와 shutdown 경계
- `00_auto_trade/src/auto_trade/observe/sources/base.py`
  - `CooldownRequired`, `Retry-After`, 현재 local cap policy
- `00_auto_trade/src/auto_trade/observe/sources/urllib_transport.py`
  - public GET transport와 typed HTTP/network 결과
- `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`
  - force-order reconnect loop와 coverage epoch
- `00_auto_trade/src/auto_trade/observe/orderbook.py`
  - buffer/snapshot/sequence gap state machine
- `00_auto_trade/src/auto_trade/app/snapshot_registry.py`
  - latest-only in-memory projection
- `00_auto_trade/src/auto_trade/infra/observation_snapshots.py`
- `00_auto_trade/src/auto_trade/infra/flow_observations.py`
- `00_auto_trade/src/auto_trade/infra/{macro_observations,gex_observations,news_observations}.py`
  - 목적별 WAL projection, `INSERT OR IGNORE`, retention/prune 구조
- 관련 `tests/auto_trade`의 cooldown/scan/store/replay 계약 검색

## 변경 파일

### `01_flow_V3/01_observe/CODEX_DESIGN.md`

1. `D01-05E` 비교 설계안 작성
   - quota/acquisition/stream-sync/capture-generation/worker identity 분리
   - durable recovery lease·fencing·single-flight
   - `Retry-After`를 재호출 금지 하한으로 정의
   - host quota-domain shared cooldown으로 심볼별 retry storm 방지
   - bounded queue/coalescing/load shedding/stream buffer overflow 계약
   - 01 intent/proof, 00 admission/priority, 10 transport/quota/lease ownership
   - restored coordinate+verification 기반 health proof
2. 작성 당시 `D01-05`는 `PROPOSED`였고, 독립검수 뒤 대표님이 2026-07-30 승인
3. `D01-06` 비교 설계안 작성
   - canonical source/frame/recovery journal과 operational/analytical projection 분리
   - logical-coordinate divergent digest quarantine
   - canonical append+outbox transaction, cross-DB projector checkpoint
   - schema/codec/fact/recipe/storage version 분리
   - evidence closure 기반 retention·archive·restore proof
   - PIT read boundary와 4종 replay 완료 조건
4. 작성 당시 `D01-06`은 `PROPOSED`였고, 독립검수 뒤 대표님이 2026-07-30 승인
5. 다음 커서를 `D01-07 — worker failure fact·capability dependency`로 고정

### `01_flow_V3/CODEX_SYSTEM_DESIGN.md`

- 01_observe 문서 지도는 최종적으로 `D01-01~08 DECIDED; D01-09 OPEN`으로 동기화했다.

## 독립 검수 findings와 disposition

| 등급 | Finding | 판정 | 반영 |
|---|---|---|---|
| S1 | `DECIDED`는 대표님 합의 의미인데 개별 승인 증거 없이 완료 표기 | accepted | D01-05/06와 부모 행을 `PROPOSED — REVIEW REQUIRED`로 정정 |
| S1 | D01-05E recovery-worker와 다음 D01-07 범위 중복 | accepted | D01-07을 전체 worker taxonomy·dependency/capability로 한정, 05E 재사용 명시 |
| S2 | `RecoveryCoordinator` state/lease/terminal/journal owner 누락 | accepted | 00 coordinator·01 schema/verifier·10 primitive/journal 저장으로 소유권 확정안 추가 |
| S2 | retention obligation producer/index/release/cross-DB boundary 누락 | accepted | owner transaction outbox→00 reduction→10 index/prune, high-watermark·direct recheck·unknown hold 추가 |
| S2 | 충돌 판정 digest 불명확 | uncertain→resolved | payload digest와 delivery/publication digest 분리, authority-coordinate payload conflict만 격리 |
| S2 | 사후 conflict와 sealed Frame/PIT validity 관계 누락 | accepted | available-time `PublicationValidityEvent`, 과거 Frame 불변·당시-known view 재현 추가 |
| S2 | checkpoint만으로 exactly-once projection 주장 | accepted | at-least-once outbox + projection mutation/unique apply-ledger 원자 transaction으로 교정 |
| S2 | documentation-curator 역할·finding 기록 누락 | accepted | 본 역할표와 disposition 표 추가 |

검수자가 재확인한 현행 사실(per-symbol retry, `Retry-After` local cap, WS 독립 reconnect,
latest-only registry, WAL projection+wall-clock prune)은 accepted다. 구조 제안은 대표님 review 전 최종 계약이 아니다.

## 검증

- `python3 scripts/research/session_bootstrap.py` — Phase 2와 immediate next 확인
- `python3 scripts/research/task_packet.py --goal "01_observe D01-05E recovery single-flight retry budget backpressure ownership 설계" ...` — docs scope, Researcher/Documentation Curator 요구 확인
- `rg`/`nl -ba`/`sed`로 위 실코드·공식 layer 문서·테스트 직접 대조
- Markdown 구조·결정표·다음 커서 정합성 점검
- documentation-curator/adversarial read-only 검수 후 accepted/uncertain 전건 문서 보완
- 코드·설정 변경 없음. pytest 미실행(문서 전용 변경이며 구현 완료를 주장하지 않음)

## 공식 권위·Phase 영향

- 이 Codex 문서는 `active-discussion` 비교 설계안이다.
- `Goal.md`·`plan.md`·`research.md`와 `01_flow_V3/PLAN.md`의 공식 상태를 자동 대체하지 않았다.
- D01-05/D01-06 설계는 대표님 승인으로 `DECIDED`다. 이는 설계 승인이지 구현·배선·테스트 완료가 아니다.
- `01_observe/plan.md`의 O6 상태 drift는 후속 공식 흡수 단계에서 실코드와 다시 대조해 교정해야 한다.

## Applied now

- D01-05E와 D01-06 저장/replay 비교 설계안을 기존 토론 문서에 직접 흡수했다.
- 부모 설계 문서의 계층 지도 상태를 동기화했다.

## Deferred

- D01-07 worker failure fact·capability dependency — 승인 완료
- D01-08 완료 시 end-to-end 작동 방식 — 승인 완료
- D01-09 acceptance proof·fault injection·최종 결정표
- D01-09 종료 후에만 검증된 결정을 공식 `Goal.md`·`plan.md`·`research.md`·중앙 PLAN에 흡수

## Safety

- mainnet 공개 market data read-only·paper-shadow 전용 경계 유지
- 주문·서명·credential·`.env`·runtime collector 변경 없음
- live/runtime 시작 없음
