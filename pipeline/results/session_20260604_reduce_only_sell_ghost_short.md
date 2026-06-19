# Session Result — reduce_only SELL ghost-short fail-closed (IMP-343)

- 일자: 2026-06-04
- 영역: `engine/execute/execution/binance_virtual.py` (broker_adapter, codex_required)
- 분류: directed task — 2026-06-03 codex-safety accepted S1 수정
- 상태: ✅ 완료 (도달가능 S0/S1=0, gate 통과)

## 1. Research 확인 (편집 전)
- `_apply_local_position_update_locked` 전문·`_build_fill`·`_preflight_rejection` reduce_only 경로·BUY 분기·`submit_order`·`reconcile_runtime`/`_apply_runtime_reconcile`·`_position_guard`(RLock)·`OrderRequest/OrderFill`(frozen) 직접 읽고 진단 대조.
- 호출부: production `submit_order` 1곳 + 테스트 2곳(test_positions_lock_race). 모든 reduce_only 청산 = `OrderType.MARKET`(position_monitor `_close_full`/`_close_partial`, bot.py reversal) 확인.

## 2. 진단 (코드 일치)
- **증상**: SELL 분기가 `current is None` 시 `request.reduce_only` 미확인 → `PositionSide.SHORT` 거짓 생성(ghost short) + `_build_fill` position=None → realized_pnl=0 청산 PnL 유실.
- **근본**: BUY 분기는 reduce_only+None→`return`(fail-closed)인데 SELL 분기만 비대칭 누락.
- **전파**: preflight(로컬 LONG→reduce_only SELL 허용) 통과 → `new_order` REST 중 monitor `reconcile_runtime` stale-flat ghost-drop → 체결 후 `_apply` current=None (preflight→new_order→_apply 메서드간 TOCTOU, lock 범위 밖).

## 3. 적용 (now)
1. **(필수)** SELL 분기 `if current is None and request.reduce_only: return` (BUY 대칭 fail-closed) — `binance_virtual.py:1784`.
2. **(권장)** `submit_order` 가 `_build_fill`(realized_pnl 읽기)+`_apply_local_position_update_locked` 를 단일 `_position_guard()` 로 묶어 동일 스냅샷 평가. REST/디스크는 lock 밖 유지(SL 집행 무차단) — `:1182`.
3. **(S3)** `adverse_slippage_bps` import 모듈스코프 이동(item 2 로 생긴 lock 내 import 제거) — `:52`.
- 신규 테스트 `tests/test_reduce_only_sell_ghost_short_guard.py` 5건 (no-op·대조 SHORT 진입·REST race·정상 청산·부분 청산).

## 4. 검증
- `python3 -m pytest tests/` → **3236 passed, 0 failed** (무관 urllib3 warning 1).
- **Mutation**: 가드를 `if False and …` 로 비활성화 시 test1/test3 가 `side=<PositionSide.SHORT>` 로 정확히 실패 → 진단한 S1 을 실제로 잡는 회귀 가드임을 실증.
- `/codex-safety` (gpt-5.5 xhigh, read-only): 이 변경 도입 **도달가능 S0/S1=0**. 도달가능 청산경로(전량 MARKET reduce_only)에서 거래소 flat↔로컬 empty 정합, 구 ghost-SHORT(wrong-side) 대비 엄격히 안전.

## 5. Findings 분류 (실코드 대조 후 — 0-A/0-D)
- S0 실거래 누수 → **rejected**(HOLD): demo URL 강제, mode/URL 가드. 변경은 로컬 회계만.
- S3 lock 내 import → **accepted → 수정**(모듈스코프 이동).
- S1-graded(orphan-cancel/reconcile 미흡수/cash drift) → 도달가능 경로 benign 또는 pre-existing 한계. 유해 조건(reduce_only **부분체결** 잔량)은 청산 전부 MARKET·리테일사이즈라 **이 봇 도달불가**.

## 6. Deferred → 병렬 세션이 이미 처리 (본 세션 spawn_task 칩 발행분)
- **Finding 1+3** (reconcile orphan 흡수 + cash wallet resync) → **IMP-342 ✅ 완료**(별 세션, `session_20260604_binance_virtual_ssot_gaps.md`).
- **Finding 4** (place_protective_orders stale-mutate) → **IMP-339 ✅ 완료** + 잔여 **IMP-340/341 ⏳**(spawn_task 칩).
- ∴ 본 세션 spawn_task 칩 2개(place_protective / orphan+cash)는 위와 중복 → **dismiss 가능**.

## 7. Phase 영향
- 없음(directed bugfix, REGISTRY 백로그 IMP-343 등록). PHASE_STATUS 활성 Phase 무변경.

## 8. 롤백
- 수정 ①: 순수 버그수정(무플래그). ②: `CRYPTO_POSITIONS_LOCK_ENABLED=0`(no-op guard).
