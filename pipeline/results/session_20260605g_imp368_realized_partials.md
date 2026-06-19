# Session Result — IMP-368 대시보드 누적 수익실현: 미청산 부분익절 반영

- 일자: 2026-06-05
- 영역: 대시보드 PnL 표시 + position_reconstructor(additive) — PnL 회계 정합
- 게이트: Codex review+quant 3라운드 **S0/S1=0 CLEAN**, 학습 SSOT 오염 0, 전체 회귀 0
- 트리거: 주인님 "누적 수익실현이 실시간 반영 안 되는 것 같음"

## 1. 진단 (0-D 실측)
- 데이터 파이프라인은 **정상**: `data/crypto_dashboard.json` 10초 재생성(generated_at 전진), V3(9101 `dashboard.app`) `/api/crypto` passthrough 실시간 반영. V2(9000)도 동일 값.
- **근본원인**: `engine/learn/review/position_reconstructor.reconstruct_positions` 가 미청산(opener.pair_id=None)을 통째로 skip([:156] `continue`) — 학습/net-R 엔 올바름(P&L 미확정). 그러나 **TP1 부분익절로 이미 챙긴 실현분이 누락**.
- 실데이터: ETHUSDT SHORT(entry 1698.12, qty 1.277) 15:23 TP1 부분익절 0.421 @ 1642.53 = **+22.86 USDT 실현**, 그러나 포지션 오픈 → 누적 수익실현 5.8462 에 미반영(cash 5028 이 방증). 완전청산돼야만 반영되던 구조.

## 2. 수정 (주인님 선택 = 헤드라인 포함)
- `position_reconstructor.py` **additive**:
  - `OpenPartialRealized` dataclass + `ReconResult.open_partials`.
  - 미청산+부분익절 leg 별 `net = leg_gross − leg_close_fee − (leg_qty/oqty)×entry_fee`.
    **entry_fee 를 청산비율로 안분** → round-trip net 정합(완전청산 시 부분net 합 == full net,
    누적 total 안 튐. 합성 검산 158.0==158.0).
  - closed cohort(`positions`/`n_closed`/quarantined)·기존 net 계산 **무변경**.
- `crypto_dashboard_state.py`:
  - `_realized_include_partials_enabled`(env `CRYPTO_DASHBOARD_REALIZED_INCLUDE_PARTIALS_ENABLED`, default ON).
  - `_add_open_partials_to_daily`(open_partials net 을 close_ts KST 날짜 daily 버킷 가산, **count 미증가**).
  - `load_crypto_data`: paper-clean `daily`(_raw_tl)+연속곡선 `daily_full`(_raw_all) 양쪽 가산.
- **불변**: win_rate/거래수/per-engine net-R/Kelly/self_evolution = closed cohort(`.positions`)만 소비 → 학습 SSOT 오염 0.

## 3. Codex (review+quant, xhigh, thread 019e9687) — 3라운드
- **S0/S1 = 0** 일관. 학습 SSOT 오염 0, entry_fee 안분 정합, 이중집계 없음, OFF 롤백, count/win 불변 확인.
- accepted 즉시수정(S2×3 + S3×1):
  - S2 open 과청산 가드 엄격화: closed 의 1% over-tol(`_OVERCLOSE_TOL`) 재사용 금지 → `_oq + _QTY_TOL`(open 은 보유량 초과 청산 불가).
  - S2 NaN/Inf 가드: opener(`_e/_oq/_efee`)+leg(`cp/cq/cf`) `math.isfinite`.
  - S2 음수qty leg over-close 우회: 유효 leg(양수·유한) 집합으로 게이트·집계 **통일**.
  - S3 `closed_qty` → leg 별 qty.
- 최종 Codex 재검증: 전부 RESOLVED, 신규 S0/S1/S2/S3 0.

## 4. 검증
- 신규 `tests/test_imp368_realized_partials.py` 13건: net 안분 / 완전청산 정합 불변식 /
  SHORT / 순수오픈 no-op / 완전청산 no open_partials / 과청산(절대·1%이내) skip / NaN·Inf skip /
  음수qty over-close 우회 차단 / 대시보드 버킷 가산 / 플래그 ON·OFF.
- 실데이터: total_usdt 5.8462→**28.7111**(OFF=5.8462 정확 롤백), 차이 22.8649, win/count 4/7 불변.
- 전체 `pytest tests/` 회귀 0.

## 5. 롤백 / 운영
- 롤백: `CRYPTO_DASHBOARD_REALIZED_INCLUDE_PARTIALS_ENABLED=0`(완전청산 only — 기존 동작).
- ⚠️ **봇 재시작 필요**(현 PID 13778/13782 미반영). 재시작 시 대시보드 누적 수익실현이 부분익절 즉시 반영.
- 한계: 부분익절은 거래수(count)에 미포함(미완료 round-trip) → 일별 막대에 'count 0, PnL≠0' 날 가능(정상 — 부분 실현).
