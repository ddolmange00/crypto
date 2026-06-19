# Session Result — IMP-367 TP1 부분익절 crash-window double-partial 멱등 영속

- 일자: 2026-06-05
- 영역: liquidation_logic / execution / broker_adapter (codex_required)
- 게이트: Codex safety 2라운드 **S0/S1=0 CLOSED**, 전체 **3500 passed / 0 fail (회귀 0)**
- 선행관계: **IMP-366 enforce 활성화 선결조건 ② 해소** (enforce 시 스캘핑 TP1=가까움 → TP1 빈도↑ → crash window 노출↑)

## 1. 문제 (Codex safety 2026-06-05, S1 — 실코드 확인)
- monitor `_close_partial`(`position_monitor.py:629`) 의 TP1 부분청산이 체결되면:
  - broker 가 reduce 를 lock 안에서 처리해 qty 를 줄이고,
  - **lock 밖 · flag 세팅 前**에 디스크 save (paper `submit_order:169`, binance `_submit_order_impl:1567`).
  - monitor 는 그 직후(`:630-631`) `tp1_hit/partial_tp1_done` 세팅.
- broker 선저장과 monitor 후세팅 사이 crash → '줄어든 qty + tp1_hit=False' 영속 → 재시작 시
  같은 TP1 조건 재충족 → `_close_partial` 재실행 = **double partial**.
- 복원측 `initial_quantity` 비교로 복구 불가: PARTIAL_EXIT(LLM)·runtime reconcile 로
  'qty<initial & tp1_hit=False' 가 **정상 상태** → false-positive 시 실제 TP1 skip 역버그.

## 2. 수정 (원자 영속 — Codex 권고 "broker 저장 前 flag 세팅"의 가장 tight 버전)
- `engine/execute/execution/base.py` — OrderRequest(frozen) 에 `partial_tp1: bool=False`(lifecycle 마커) +
  `be_stop_loss: Optional[float]=None`(BE 타깃) 추가. default 로 전 호출부 무영향.
- `config/settings.py` — `tp1_atomic_persist_enabled: bool=True` + env `CRYPTO_TP1_ATOMIC_PERSIST_ENABLED`.
- `engine/execute/execution/position_monitor.py` — `_close_partial(..., mark_partial_tp1, be_stop_loss)`.
  TP1 호출부만 `mark_partial_tp1=True`. BE 를 partial **前** `ratchet_breakeven_stop`(qty-독립)로
  계산(**값만·미적용** = 체결실패 시 SL 조기 타이트닝 차단)해 동봉. 체결 성공 후 monitor 가
  set_stop_loss 로 재적용(idempotent; OFF 경로 primary).
- `engine/execute/execution/paper_broker.py` — `_fill_locked` reduce 후(lock 안·save 前) 마커 True+flag ON 시
  `tp1_hit/partial_tp1_done` + `set_stop_loss(be_stop_loss)`(no-retreat) 세팅.
- `engine/execute/execution/binance_virtual.py` — `_apply_local_position_update_locked` 양 reduce_only 분기
  (숏청산 BUY / 롱청산 SELL)에 동일 적용. **+ `_save_lock`(Lock) 추가**, `_save_positions_to_disk`
  전체(snapshot+write+replace) 직렬화(S1-B).

## 3. Codex findings (3분류)
- **accepted S1-A** (BE SL 원자성): tp1_hit=True 만 원자 영속하면 'tp1_hit=True+old SL' 복원 시
  TP1 블록 skip → BE 영구 미적용. → broker 가 qty/flag 와 함께 `set_stop_loss` 적용. **해소·재검증 RESOLVED**.
- **accepted S1-B** (binance save 미직렬화): paper `_save_lock` 부재 → stale snapshot late-replace 로
  tp1_hit=False 덮어쓰기 가능 → IMP-367 binance 원자성 무력화. → `_save_lock` 추가. **해소·재검증 RESOLVED**.
- **defer S2** (PARTIALLY_FILLED): executed<request 에서 fill 존재만으로 tp1_hit=True.
  legacy 동일 semantics(내 변경의 회귀 아님). paper 무 partial-fill·binance 희소. → REGISTRY defer.
- Codex 재검증(xhigh, thread 019e962c): S1-A·S1-B RESOLVED, **신규 S0/S1/S2/S3 0**, 데드락 없음
  (`_save_lock`→`_position_guard` 단일 락순서, 어떤 caller 도 `_position_guard` 보유 중 save 호출 X).

## 4. 검증
- 신규 `tests/test_imp367_tp1_atomic_persist.py` 9건: ON 원자영속 / OFF 롤백 / 비-TP1 no-op /
  완전청산 no-op / 재시작 멱등(double-partial 차단) / 숏측 / BE 원자영속 / BE no-retreat / BE OFF.
- 전체 `python3 -m pytest tests/ -q` → **3500 passed / 0 fail**. import 검증 OK.

## 5. 롤백 / 운영
- 롤백: `CRYPTO_TP1_ATOMIC_PERSIST_ENABLED=0` (legacy monitor 후세팅 — crash window 취약).
- ⚠️ **봇 재시작 필요** (현 PID 미반영). default ON(버그수정) — 재시작 시 발효.
- IMP-366 enforce 는 본 선결조건 해소 후, 잔여 ①(per-engine mfe_path 표본 n≥10~30 으로 partial 비율·임계
  데이터 결정) 충족 시 활성 검토.
