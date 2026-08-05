# Passive coverage conflict 운영 종결 (2026-08-05)

> 범위: maker E 후속 S2 — 수동 DB 편집 없는 explicit RECOVER/ABANDON API·CLI.
> 안전 경계: paper-shadow만, 공개 `/fapi/v1/aggTrades` GET만, 주문·서명·private endpoint 0.
> 봇/runtime/.env/운영 DB는 이 세션에서 기동·수정하지 않았다.

## 1. 근본 원인과 완료 상태

기존 경로는 tape gap을 정직하게 `coverage_state=conflict:*`로 동결하고 same-symbol 신규
risk-increase를 차단했지만, collector가 모든 non-ok 행을 영구 skip하고 entry drive도
cancel/settle 전에 RESTING으로 반환했다. 따라서 문서의 “operator resolution required”를
실행할 API/CLI가 없었고, raw SQL 외에는 residual cap·intent·symbol block을 끝낼 방법이 없었다.

이번 후속은 conflict flag clear 도구가 아니라 아래 상태기계를 구현했다.

```text
CONFLICT
  ├─ RECOVER request → raw public aggregates → store reducer 재실행
  │                  → RECOVERING(차단 유지)
  │                  → known fill 반영 + 전량 STOP + terminal 경제 정산
  │                  → APPLIED / coverage ok
  └─ ABANDON request(+durable unknown-fill ack)
                     → zero: CANCELED/DENIED/RELEASED
                     → partial: fill·position·STOP 보존, residual CONSUMED/TERMINAL
                     → APPLIED
```

## 2. 구현 계약

- conflict 행에 kind·expected/observed/target aggregate ID를 durable 저장한다.
- operator request는 command id·snapshot version·coverage state·operator·reason·
  `ack_unknown_fills`를 immutable 저장한다. 동일 payload replay는 no-op, divergent replay는 거부한다.
- collector는 stored cursor 다음 ID부터 target까지 실제 raw aggregate를 모은다. store가 원문을
  다시 `advance_passive_fill`에 넣어 state·terminal·digest·연속성을 독립 검산한다.
- proof 적용 후에도 `recovering:<command_id>`와 same-symbol block을 유지한다. recovered fill이
  execution projection에 반영되고 active protection이 전체 수량을 덮으며 terminal settlement까지
  끝난 뒤에만 `coverage_state=ok`와 APPLIED outcome을 쓴다.
- ABANDON은 기존 `effect-outbox` fence 아래 한 transaction에서 passive row·execution lifecycle·
  reservation·approval·outbox·intent·audit를 수렴한다. tape↔projection 불일치나 protection debt는
  전체 rollback이다.
- proof가 영구 불가능한 pending RECOVER는 감사형 cancel 후 ABANDON으로 전환할 수 있다.
  단, raw proof가 붙은 뒤에는 확인 체결 소거를 막기 위해 cancel을 거부하고 RECOVER 경제 반영을
  먼저 끝낸다.
- unresolved passive 주문의 reservation은 TTL이 지나도 reaper가 방면하지 않는다. coverage
  conflict에서는 expiry가 무체결 증거가 아니므로, explicit resolution이 RELEASED/CONSUMED 전이를
  소유한다.
- status/dry-run은 `mode=ro`이며 DB 미존재·구 schema는 만들거나 고치지 않고 명시 실패한다.

## 3. 운영 CLI

SSOT 사용법은 [`scripts/ops/README.md`](../../scripts/ops/README.md)의
“Passive tape conflict 해소” 절이다.

- `passive-conflict-status`
- `passive-conflict-recover` (dry-run 기본, `--apply`는 STAGED)
- `passive-conflict-abandon` (`--ack-unknown-fills` 필수·durable)
- `passive-resolution-cancel`
- `passive-resolution-status` (`pending/applied/canceled/missing` 구분)

## 4. 적대 검수와 disposition

### Grok 4.5 (모델 독립)

- operator exit 부재·cancel 후 settle 불가·stored evidence만으로 clear 불가: **accepted→fixed**.
- proof 없는 clear/empty-gap 추정: **accepted 금지계약**.
- post-implementation: terminal finalize가 residual settlement보다 앞서는 crash 창:
  **accepted→fixed** — recovering 차단을 settlement 이후까지 유지.
- proof attach API가 fabricated state를 받을 수 있음: **accepted→fixed** — raw aggregate 원문 저장,
  store reducer replay와 canonical digest 일치 필수.
- recovered expiry의 taker fallback을 “invented fill”로 본 finding: **rejected(정책 오독)** — 승인된
  route 자체가 `PASSIVE_THEN_TAKER`; fallback은 intent TTL·reservation·authority·invalidation·fill-time
  gate를 전부 재검증한 paper-shadow aggressive simulation이다. recovery가 route를 ABANDON으로
  바꾸지 않는 계약을 별도 테스트로 잠갔다.
- 최종 재검수에서 kill/epoch 전진 후 recovered tape fill의 경제 귀속 거부가 terminal outcome으로
  수렴하지 못하는 S1과 proof-attached cancel dry-run 사실성 S2를 적발: **accepted→fixed**.
  raw proof/tape는 보존하고 `recovered_fill_rejected:entry_authority_advanced` disposition 아래
  CANCELED/RELEASED/DENIED 또는 PARTIAL/CONSUMED/TERMINAL 행렬만 허용한다. 정상·crash sweep과
  기존 partial 0.4/STOP 0.4 보존 경로를 잠갔다.
- 후속 Grok 재검수의 audit label·settle no-op·FILLED 행렬 비대칭 4건도 전부 봉합 확인.
  일반 cancel/fallback까지 residual settle no-op을 silent success로 취급하지 않도록 계약을 확장했다.

### Safety / QA 렌즈

- direct CLI mutation 기각, request→runtime-fenced apply 채택.
- recovery applied→projection/STOP 사이 crash, terminal recovering 조기 unblock, zero cancel event
  cross-order 결속, abandon wrong-state 정상화, read-only가 schema migration을 일으키는 결함,
  실제 CLI command retry timestamp 충돌: **전부 accepted→fixed**.
- terminal settlement 뒤 finalize crash에서 consumed intent를 먼저 reap해 영구 `recovering`이 되는
  순서 결함, proof가 붙은 RECOVER cancel→ABANDON으로 confirmed fill을 소거하는 결함, conflict 중
  expired reservation을 RELEASE해 recovered fill 회계를 거부하는 결함: **전부 실제 재현 후
  accepted→fixed**. pre-reap finalization discovery + already-reaped 경제수렴 sweep, proof-attached
  cancel 금지, unresolved passive reservation 보존으로 각각 잠갔다.
- CLI cancel dry-run이 applied/canceled command도 pending이라고 예고한 사실성 결함: **accepted→fixed**.
- 최종 구조: S0=0, accepted S1=0.

## 5. 테스트 증거

- 신규 contract: `tests/auto_trade/app/test_passive_conflict_resolution.py`
  - immutable/idempotent request, stale snapshot, proof target·gap·fabrication 거부
  - recovering crash/restart, terminal full crash/restart, already-reaped intent sweep
  - zero/partial ABANDON, unresolved reservation TTL 보존·expiry 후 verified fill 복구,
    protection/tape mismatch rollback
  - durable ack, unproved cancel→supersede, proof-attached cancel 금지, CLI dry-run/read-only/retry
- 표적 회귀 5파일: **91 passed / EXIT=0**.
- `py_compile`: PASS.
- `safety_invariant_check.py`: PASS.
- `git diff --check`: PASS.
- 로컬 `deepseek-r1:7b` 최신 전체 diff 재검수: **미실행(26,670 tokens > 설치 context
  4,096)**. 실패를 통과로 간주하지 않고 Grok+safety/QA 실코드 검수와 실행 테스트로 보완했다.
- 전체 pytest: **5,681 passed / 100% / EXIT=0**.

## 6. 변경 파일

- `00_auto_trade/src/auto_trade/infra/effect_store.py`
- `00_auto_trade/src/auto_trade/app/passive_tape.py`
- `00_auto_trade/src/auto_trade/app/entry_execution.py`
- `00_auto_trade/src/auto_trade/app/__main__.py`
- `tests/auto_trade/app/test_passive_conflict_resolution.py`
- `scripts/ops/README.md`
- `01_flow_V3/07_execute/plan.md`, `01_flow_V3/PLAN.md`
- 기존 maker E 결과의 잔여 항목을 supersede 링크로 갱신

## 7. 남은 별도 작업

- PASSIVE_PREFERRED 무기 승격은 수행하지 않았다. 현 로스터 기본은 계속
  `AGGRESSIVE_REQUIRED`이므로 live passive 발화는 0이다.
- mainnet/runtime start·restart·운영 DB에 resolution request 적재는 수행하지 않았다.
  실제 conflict가 생기면 대표님이 status에서 exact order/version을 확인하고 disposition을 선택한다.
