# Session 결과 — place_protective_orders / place_disaster_stop_order orphan-cancel (2026-06-04)

## 결론

`engine/execute/execution/binance_virtual.py` 의 `place_protective_orders` / `place_disaster_stop_order` 에 존재하던 **pre-existing S1(orphan reduce-only STOP/TP 미정리)** 을 해소했다. 2026-06-04 codex-safety 에서 place_protective S2 metadata-write race fix(identity-only write-back)와 분리 추적되던 **별건**이다. 전체 `pytest tests/ -q` exit 0(회귀 0), **Codex safety 2라운드 게이트 통과 — 채택 S0/S1 잔존 0건**. Codex 가 1라운드에서 추가로 잡은 S1 2건(symbol-wide cancel 오취소 위험 / disaster snapshot 부분 불일치)도 같은 세션에서 해소·재검증 완료.

---

## 배경 (S1 증상 / 근본 원인)

- `place_protective_orders` 는 `_position_guard()` 하에서 (symbol→Position) identity 스냅샷을 캡처 → guard 밖에서 reduce-only STOP/TP 를 snap_qty/snap_side 로 REST 발주 → 재-guard 하여 `self._positions.get(symbol) is <snapshot>`(identity) 일 때만 stop_loss/take_profit_1 을 write-back 한다.
- 발주(REST)와 재-guard 사이에 동시 `reconcile_runtime`→`_apply_runtime_reconcile` 의 IMP-292 side-mismatch rebuild(새 Position 교체) 또는 ghost-drop(del)이 끼면 write-back 은 올바르게 skip 되지만, **이미 거래소에 발주된 STOP/TP 가 old-qty/wrong-side reduce-only orphan 으로 잔존**했다. 로컬 새 Position 은 stop_loss=None → `position_monitor` 가 "no stop_loss → management skipped" 로 관리에서 제외 가능.
- `place_disaster_stop_order` 는 아예 snapshot/재-guard 패턴 없이 position 을 직접 읽고 발주 → 동일 orphan 클래스(단 stop_loss mutate 안 함 → metadata-write race 는 없고 orphan-STOP 만 대상).
- 기존 완화책 IMP-327 은 다음 entry/추매 직전(submit_order) 및 full close 후 orphan 을 정리하나, rebuild/drop 직후~다음 close/entry 사이 공백이 남았다.

---

## 변경 (engine/execute/execution/binance_virtual.py)

### 1. orphan-cancel (write-back skip / disaster identity 깨짐)
- `place_protective_orders`: write-back skip(identity 깨짐) 분기에서 `orphan_cancel_needed=True` → `_position_guard()` **밖**에서 정밀 취소.
- `place_disaster_stop_order`: place_protective_orders 와 동일하게 (a) guard 하 identity 스냅샷 캡처 (b) compute/normalize/validate/REST 는 guard 밖 스냅샷 기준 (c) REST 후 재-guard 하여 `get(symbol) is not position` 이면 guard 밖 정밀 취소.

### 2. surgical cancel (Codex S1 — symbol-wide 오취소 방지)
- 새 helper `_cancel_orphan_protective_orders(symbol, client_order_ids)` 도입: 발주 시 보존한 `sl-`/`tp-`/`dsl-` client_order_id 로 `cancel_order(orig_client_order_id=...)` 만 호출(coid 단위). `symbol-wide cancel_all_orders` 미사용 — rebuild/재진입으로 같은 symbol 에 생긴 *정상* 보호주문 오취소(무방비 윈도우) 차단. 개별 실패는 per-order 경고 후 계속(silent 금지), coid=None(미발주/실패)은 skip.
- cancel REST 는 `_position_guard()` 밖(monitor SL/TP 집행 무차단 §_position_guard 범위한정). helper 는 guard 미보유.

### 3. disaster snapshot consistency (Codex S1 — frozen qty vs live entry 불일치)
- `place_disaster_stop_order` 스냅샷에 `snap_entry_price` 추가. 모듈 헬퍼를 스칼라 시그니처로 변경:
  - `_compute_disaster_stop_price(*, side, base_stop, buffer_bps)`
  - `_validate_disaster_stop_price(side, entry_price, stop_price)`
- 호출부는 snap_side/snap_entry_price 전달 → 발주 중 `entry_price` 의 *같은 객체 in-place* 변이(add-on 평균 ~2097/2150, same-side reconcile drift ~1240, identity 유지라 재-guard 미탐지)와 무관하게 frozen snapshot 기준 일관 검증. `_normalize_protective_price` 는 live position 유지(`.side` 만 읽음 — side 는 in-place 변이 없음, rebuild=새 객체. `rg '.side ='` 로 재확인).

> IMP-PWBG(side-aware SL no-retreat + TP1 no-clobber)는 같은 2026-06-04 codex-safety 형제 수정으로 identity 유지 분기 로직 → 본 orphan-cancel(identity 깨짐 분기)과 직교, 미변경.

---

## 검증

- **전체 회귀**: `python3 -m pytest tests/ -q` → exit 0(회귀 0건). `test_imp_a2_limit_and_native_protection.py`(IMP-327 포함) PASS, `test_positions_lock_race.py` PASS.
- **신규 10테스트** (`tests/test_positions_lock_race.py` 섹션 G):
  - protective: rebuild/ghost-drop → 발주 coid 만 surgical 취소, happy/qty-reduce(identity 유지) → cancel 0, cancel 실패 → 경고(silent X).
  - disaster: rebuild/ghost-drop → dsl coid surgical 취소, happy → cancel 0 + stop_loss 미변경, cancel 실패 → 경고.
  - F2 회귀가드: `test_disaster_validate_uses_snapshot_entry_not_live` — validate 직전 entry in-place 변이 시 snap_entry 기준이라 정상 발주(미수정 코드에선 live entry 로 부당 skip → 실패).
  - 테스트 client `_ProtectiveReconcileClient` 에 `cancel_order` 추적 + placed coid echo 추가.

## Codex safety 게이트 (broker_adapter = codex_required)

- **1라운드** (`/codex-safety`, xhigh): S1 2건 발견.
  - **accepted**: (a) [S1] orphan 정리에 symbol-wide `cancel_all_orders` 사용 → rebuild/재진입 시 정상 보호주문 오취소 가능. (b) [S1] disaster 가 snap_qty/snap_side 만 캡처하고 `_validate_disaster_stop_price` 에 live `position.entry_price` 전달 → frozen qty 와 기준 불일치(entry in-place 변이 시 부당 skip/불일치).
  - 둘 다 실코드 대조 후 채택(`cancel_order` 미사용 확인 / `entry_price =` in-place 사이트 1240·2097·2150 확인 / `.side =` in-place 부재 확인).
- **2라운드** (codex-reply 재검증): 두 S1 모두 **해소됨** 확인 + 신규 S0/S1 **0건**. 헬퍼 시그니처 변경 호출부 누락 0(place_disaster_stop_order 1곳), helper except=BinanceVirtualError 한정, cancel REST 가 guard 밖 유지 확인.
- **잔존 채택 S0/S1: 0건** → 완료 게이트 통과.

## 정책 준수

- 실거래(mainnet) 차단 불가침 — testnet/binance_virtual·paper 전용. mainnet 발주 코드 추가 0건. cancel/place 모두 기존 testnet REST 경로(`cancel_order`/`place_stop_market_order`).

## Files changed

- `engine/execute/execution/binance_virtual.py` (place_protective_orders, place_disaster_stop_order, 신규 `_cancel_orphan_protective_orders`, `_compute_disaster_stop_price`/`_validate_disaster_stop_price` 시그니처).
- `tests/test_positions_lock_race.py` (섹션 G 신규 10테스트 + `_ProtectiveReconcileClient` cancel_order 추적 + `BinanceVirtualError` import).

## 롤백

- orphan-cancel 은 별도 플래그 없이 기존 identity-write-back 게이트의 skip 분기에만 부착(정합성/버그 수정 → testnet 검증 환경 default ON). 거동 비교가 필요하면 `_position_guard()` 토글(`CRYPTO_POSITIONS_LOCK_ENABLED=0`)로 lock-OFF 경로(no-op guard)에서 identity 항상 유지 → orphan-cancel 미발화(레거시 동등).
