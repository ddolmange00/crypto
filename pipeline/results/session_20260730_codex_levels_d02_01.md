---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-01 definition and structural price authority design
runtime_started: false
network_used: false
phase_changed: false
---

# D02-01 — 02_levels 정의·권한 설계

## 판정

**APPROVED — 대표님 승인 2026-07-30.** 02의 정의와 권한 경계가 확정됐다. A18/A21은 승인 범위에서 제외되어
D05/D06 cross-layer fold 전까지 OPEN이다. 코드 구현, consumer cutover, D02-02~09, Phase 완료를 뜻하지 않는다.

## 범위와 경계

- working tree 기준 commit: `92ce99da`
- mainnet/public market data 포함 네트워크 호출: 없음
- collector/bot/runtime 시작: 없음
- 코드 변경: 없음
- 기존 dirty worktree의 `00_auto_trade/src/auto_trade/app/bootstrap.py`, `01_flow_V3/CHECKLIST.md`, D01 및 공통
  설계 산출물은 수정·되돌림하지 않았다.

## 현재 구현에서 검증한 사실

- `00_auto_trade/src/auto_trade/levels/`에는 models/config/profile/swing/naked_poc/book/query가 존재한다.
- current builder는 `SymbolSnapshot`으로 VPVR·swing·naked POC를 조립하는 operational seam이다.
- current identity는 D01 target publication/dependency closure까지 닫히지 않았고 positional role과 structural
  identity가 결합돼 있다.
- `levels_between`은 `manage/barrier_facts.py`에서 production 소비된다. `invalidation_candidates` production 소비는
  inspected scope에서 찾지 못했다.
- 04 LevelBook 소비는 존재한다. gap은 전체 미배선이 아니라 typed query migration, actual-used-anchor proof,
  manage latest/rebuild 제거다.

## 설계 결과

- 02를 `Structural Price Coordinate Authority`로 정의했다.
- deterministic `LevelBookContent`, 02의 `AppendPublicationRequest`, 10_infra store-stamped
  `PublicationCommitReceipt`를 분리했다.
- structural identity/revision과 pinned reference-relative relation view를 분리했다.
- D01 CandleCoverage authority를 보존하고 expected/submitted/consumed used-slice equality를 추가했다.
- producer/window/query scope의 typed disposition과 consumer-independent canonical book identity를 정의했다.
- 04의 scenario-specific anchor predicate, 05 평가, 06 claim proof는 요구 계약으로 기록하되 현재 D00 I/O를
  바꾸지 않으며 D05/D06 cross-layer fold 전까지 A18/A21을 OPEN으로 유지했다.

## 독립검수와 disposition

사용 역할: current-tree researcher, architecture/QA reviewer, safety hostile reviewer. 세 역할 모두 read-only였고
파일 편집·runtime·network 실행을 하지 않았다.

### Accepted 후 보완

- content identity와 runtime timestamps 충돌 → content/request/commit receipt 분리.
- `knowledge_cutoff`의 event-time 오기 → evidence availability cutoff로 교정.
- submitted window만 검사하는 false-PASS → D01 coverage + expected/submitted/consumed equality.
- mark·lineage·revision self-report → dependency binding, verifier-owned lineage recipe, monotonic revision/tombstone.
- relation flip universal veto → 제거; scenario-specific predicate만 허용.
- 05/06 proof가 D00 I/O를 몰래 변경 → A18/A21을 D05/D06 cross-layer OPEN으로 분리.
- 모든 geometry가 LevelBook 소유라는 Goal 과장 → major horizontal structural coordinate 범위로 제한.
- stale plan/research 문구 → live `levels_between`, partial 04 wiring, L2 partial, VPVR-only evidence gap, producer
  independence, typed absence, 역사 V2 경로로 교정.
- import-only safety test → callable/dynamic/stdlib egress와 effect-ledger accounting까지 acceptance 확장.

### Rejected

- current implementation이 greenfield라는 주장: models/producers/builder/query/tests가 존재해 기각.
- structural identity와 relation view 분리가 불필요하다는 주장: current role 결합 문제를 해소하므로 기각.
- forming candle lookahead가 현재 accepted defect라는 주장: current closed-candle/confirmed swing 검사와 맞지 않아
  inspected scope에서는 기각. cadence/freshness proof gap은 별도 accepted.
- 02가 direction/risk/order authority를 소유해야 한다는 주장: 상위 경계와 충돌해 기각.

최종 delta gate: safety, traceability, QA 세 reviewer 모두 `remaining accepted S0 0 / S1 0 READY`.
QA의 마지막 content-less append request S1은 content 본문+expected digest와 store 재검산 계약으로 보완한 뒤
재검수에서 닫혔다.

로컬 Qwen 보조 검수도 실행했으나 출력이 결정표를 반복하는 저신호 응답이었고 고유 finding을 회수하지 못해
통과 근거로 사용하지 않았다.

## 실행 검증

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src \
  python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels
```

- 2026-07-30 KST, tree `92ce99da` + 현재 dirty docs
- 결과: progress `100%`, exit code `0`
- 경고: local Python의 LibreSSL 관련 urllib3 경고 1건. levels test failure는 아니며 이 문서 작업에서 환경을
  변경하지 않았다.

## 변경 파일

- `01_flow_V3/02_levels/CODEX_DESIGN.md` — D02-01 proposal 및 결정표
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md` — 02 child map 등록
- `01_flow_V3/02_levels/Goal.md` — current authority 과장·V2 경로 교정
- `01_flow_V3/02_levels/plan.md` — current wiring/status·L6a ownership 교정
- `01_flow_V3/02_levels/research.md` — current/history 경계·producer 의미·문서 구조 교정
- 본 세션 결과

## 다음 승인 지점

대표님이 D02-01을 승인하면 A18/A21 cross-layer OPEN을 제외한 proposed 정의·권한 결정을 확정하고, 승인된
결정을 Goal/plan에 같은 변경으로 fold한 뒤 **D02-02 입력 authority·producer/consumer catalog**로 이동한다.
