# 2026-06-04 binance_virtual 런타임 거래소-SSOT 정합 갭 2건 강건화 (IMP-342)

## Scope

`engine/execute/execution/binance_virtual.py` 의 런타임 거래소-SSOT 정합 갭 2건 검토/강건화. 2026-06-03 codex-safety 감사가 지적한 **pre-existing** 항목이며, 같은 날 ghost-SHORT(reduce_only SELL fail-closed, `binance_virtual.py:1773`) 수정에서 분리해 추적. 제약: 실거래(mainnet) 완전 차단 불가침, testnet/binance_virtual·paper 전용.

## 핵심 결론

두 갭 모두 강건화 완료. 전체 `pytest tests/ -q` exit 0(회귀 0), **Codex safety+quant 3라운드 게이트 통과 — 채택 S0/S1 잔존 0건**. Codex 가 검증 중 발견한 추가 S1(WS 경로 orphan 진입차단 누락)도 같은 세션에서 해소.

## 의도 확인 (0-A 선행 — 강건화 판단 근거)

"현재 local-accounting 이 의도된 설계인지"를 코드/주석으로 먼저 확인. **결론: 의도된 drift 허용 아님 — init(전체 SSOT) ↔ runtime(국소) 비대칭의 미고려 엣지.**

- Gap1: init `_reconcile_with_exchange`(binance_virtual.py:665)는 거래소 positionRisk 로 `_positions` **전체 rebuild**(orphan 흡수). runtime `reconcile_runtime`/`_apply_runtime_reconcile` 은 `for symbol in list(self._positions.keys())` 로 **로컬 symbol 만** 순회 → 거래소-only 미편입. 기존 `_reconcile_adopt_exchange_qty`(exch>local 부분 흡수)가 orphan 을 의식했음이 방증 — 전량 거래소-only 케이스만 누락.
- Gap2: init `_reconcile_cash_balance_with_exchange` 은 walletBalance=SSOT 로 1회 동기화. runtime 은 `_cash_balance` 가 local delta(realized−fee)만 누적, **funding fee 미반영**. `bot.py:976` 진단이 `abs(mem−live)>1.0` drift 를 **탐지만** 하고 런타임 교정 안 함 = 드리프트가 의도가 아님을 방증.

→ 강건화 타당(부팅만 SSOT, 런타임 미보강이 갭).

## 변경

### Gap 1 — runtime orphan adopt (`binance_virtual.py`)
- `_apply_runtime_reconcile` 에 거래소-only nonzero·로컬 부재 symbol 을 bare `Position`(stop_loss=None, signal_engine="") 으로 편입하는 패스 추가. SL 직접 생성 X → 기존 **IMP-101**(`adopt_orphan_positions`, scan-loop)이 ATR persona SL/TP 부여(DRY). 편입 즉시 heat/duplicate/correlation/concurrent 회계 포함 + IMP-101 미관리 시 신규진입 차단.
- 빈 장부 no-new-fetch 계약 보존: 빈 장부 때문에 새 REST fetch 트리거 X(`test_runtime_reconcile_noop_when_no_local_positions` 유지), 이미 손에 든 snapshot/cache 로만 편입. in-lock freshness recheck(stale snapshot 재-adopt 방지) + `entryPrice<=0` skip(init 동일).
- bot.py 스캔루프: 빈 장부일 때만 explicit `refresh_reconcile_snapshot()`+`reconcile_runtime(allow_fetch=False)`(monitor/bg 가 빈 장부 polling skip 보강).
- 플래그 `CRYPTO_RECONCILE_ADOPT_ORPHANS`(default ON).

### Gap 2 — runtime cash resync (`binance_virtual.py`)
- 신규 public `resync_cash_balance_with_exchange(min_interval_sec=None)` — 거래소 USDT walletBalance(boot 와 동일 소스)로 `_cash_balance` 덮어 funding/외부청산/fee drift 제거. 스캔루프 once/cycle self-throttle 호출(off SL hot path).
- **double-count race 가드**: `submit_order` 가 `new_order` REST~`_apply` 동안 `_inflight_order_count`+1(try/finally), resync 는 `_position_guard()` 안에서 (in-flight 0건)AND(`_last_position_mutation_mono`<fetch_start)일 때만 write. 체결-적용 창에서 wallet 덮어쓰기→delta 이중가산 차단.
- 플래그 `CRYPTO_CASH_RESYNC_ENABLED`(ON)·`CRYPTO_CASH_RESYNC_INTERVAL_SEC`(300).

### Gap 1 후속 — WS 경로 orphan 진입차단 (`bot.py`·`position_adopter.py`)
- scan path 의 "미관리 orphan→신규진입 차단" 불변식이 WS scalp 경로(`_ws_kline_consumer`)에 없던 pre-existing 갭(init orphan 에도 적용되던 것). WS 진입부(RiskContext 빌드 전)에 `find_orphan_position_symbols(broker.positions)`→block 가드 추가.
- 신규 `is_entry_block_on_orphan_enabled()` · 플래그 `CRYPTO_WS_ORPHAN_ENTRY_BLOCK`(ON).

## Codex 검수 (3단, xhigh — §9)

- **Role/goal**: 독립 2차 모델(gpt-5.5) 적대검증 — 설계 → 구현 safety+quant → S1 수정 검증.
- **Inspected scope**: binance_virtual(reconcile/cash/submit_order/_apply), position_monitor, position_adopter, risk_submit, risk_engine, executor, reverse_exit, bot.py(scan/_ws_kline_consumer), live_drawdown_monitor.
- **Files changed**: `engine/execute/execution/binance_virtual.py`, `engine/execute/execution/position_adopter.py`, `bot.py`, `tests/test_runtime_reconcile_orphan_adopt.py`(신규), `tests/test_cash_resync.py`(신규).
- **Findings**:
  - **S1 accepted→해소**: (a) cash double-count race(stamp 가 `_apply` 내부라 new_order~stamp 창 무방비) → inflight 카운터로 해소. (b) WS 경로 orphan 진입차단 누락 → WS 가드로 해소.
  - **S2 accepted→defer**: ①wallet≤0 런타임 처리(보수적 skip) ②multi-asset(USDT-only) ③lock-OFF 가드 약화. (아래 잔여)
  - **S3 accepted→defer**: 스캔루프 빈장부 refresh 가 일반 네트워크 latency 엔 blocking 가능(SL hot path 무관).
  - **rejected(환각/정상)**: "bare orphan 즉시 monitor 청산"(SL=None skip, position_monitor.py:213), "default lock-ON cash race"(가드 충분), "normal position false-orphan over-block"(scan 과 동일 predicate, 기존 정상).
- **S0/S1 remaining**: **없음**.
- **Recommendation**: apply now (양 갭). S2/S3 defer.

## 검증

- 신규 21테스트: `tests/test_runtime_reconcile_orphan_adopt.py`(11 — 편입/플래그OFF/빈장부 snapshot·no-fetch·stale/ghost+adopt 동시/기존객체보존/invalid-entry/WS차단계약) + `tests/test_cash_resync.py`(10 — write/inflight-skip/mutation-race-skip/throttle/flagOFF/비정상wallet/실패/no-double-count).
- 전체 `python3 -m pytest tests/ -q` **exit 0**(회귀 0). bot import smoke OK. PaperBroker getattr graceful skip 확인.

## 잔여 (S2/S3 defer — 추적)

1. **(S2) `wallet<=0` 런타임 정책** — 현재 덮어쓰지 않고 ERROR 로깅(보수적). 진짜 전액소진 시 fail-closed(equity 0→진입차단)로 전환할지는 **주인님 정책 판단**. 보류 이유: glitchy 0 가 live_dd kill 오발동 위험. status quo(런타임 resync 자체 無) 보다 악화는 아님.
2. **(S2) multi-asset equity 모델** — 현재 USDT-only(USDC 5000/BTC 0.01 담보 미포함). boot reconcile 과 일관. 총계정 equity 기준 sizing 으로 갈지는 정책 결정(별도 소스 필요).
3. **(S2) lock-OFF(`CRYPTO_POSITIONS_LOCK_ENABLED=0`) 롤백모드** — inflight 가드/resync 동기화 약화. default ON 이라 실위험 낮음. 보강 옵션: lock disabled 시 cash resync skip 또는 별도 always-on mutex.
4. **(S3) 스캔루프 빈장부 refresh** — `fast=True`(429 fail-fast)지만 일반 timeout/5xx 엔 non-blocking 아님. 스캔루프 한정(SL hot path 무관).

## 롤백

`CRYPTO_RECONCILE_ADOPT_ORPHANS=0` / `CRYPTO_CASH_RESYNC_ENABLED=0` / `CRYPTO_WS_ORPHAN_ENTRY_BLOCK=0` 각각 기존 동작 복귀. ⚠️ 봇 재시작 시 반영(현 PID 구코드).

## Phase 배정

REGISTRY **IMP-342 ✅ 완료**. 형제: IMP-339/340/341(보호주문 race). 계보: IMP-219/287/292(reconcile drift)·IMP-332/334(S1-4)·IMP-101(adoption). 잔여 4건은 backlog defer(주인님 정책 판단 1·2번).
