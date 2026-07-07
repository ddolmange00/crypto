"""P1 청산버퍼-SL-MMR 하드 게이트 단위 테스트.

수치 기대값 = Binance USDT-M 격리 one-way 닫힌형 1차출처 재현 검증값.
"""

import math

import pytest

from engine.risk.risk.liquidation_gate import (
    check_blended_addon_liquidation_buffer,
    check_sl_liquidation_buffer,
    estimate_isolated_liquidation_price,
)


# ── estimate_isolated_liquidation_price ──────────────────────────────────

def test_liq_long_lev10_mmr004():
    liq = estimate_isolated_liquidation_price(100.0, 10, "long", 0.004)
    assert liq == pytest.approx(90.3614, abs=1e-3)


def test_liq_short_lev10_mmr004():
    liq = estimate_isolated_liquidation_price(100.0, 10, "short", 0.004)
    assert liq == pytest.approx(109.5618, abs=1e-3)


def test_liq_long_lev10_mmr0065():
    # 100 × 0.9 / 0.9935 ≈ 90.5888
    liq = estimate_isolated_liquidation_price(100.0, 10, "long", 0.0065)
    assert liq == pytest.approx(90.5888, abs=1e-3)


def test_liq_lev1_long_returns_none():
    # long 1x: liq = entry×0/(1−mmr) = 0 — 부채 없음, 청산가 무의미 → None.
    assert estimate_isolated_liquidation_price(100.0, 1, "long", 0.0065) is None


def test_liq_lev1_short_computes():
    # deep-review 2차 E: 1x short 청산가는 실존 — entry×2/(1+mmr) ≈ +98.7%.
    liq = estimate_isolated_liquidation_price(100.0, 1, "short", 0.0065)
    assert liq == pytest.approx(198.7084, abs=1e-3)


def test_liq_lev0_and_negative_returns_none():
    for side in ("long", "short"):
        assert estimate_isolated_liquidation_price(100.0, 0, side, 0.0065) is None
        assert estimate_isolated_liquidation_price(100.0, -5, side, 0.0065) is None


def test_liq_nonfinite_inputs_return_none():
    assert estimate_isolated_liquidation_price(math.nan, 10, "long", 0.0065) is None
    assert estimate_isolated_liquidation_price(math.inf, 10, "long", 0.0065) is None
    assert estimate_isolated_liquidation_price(0.0, 10, "long", 0.0065) is None
    assert estimate_isolated_liquidation_price(-100.0, 10, "long", 0.0065) is None
    assert estimate_isolated_liquidation_price(100.0, 10, "long", math.nan) is None
    assert estimate_isolated_liquidation_price(100.0, 10, "long", math.inf) is None


def test_liq_bad_side_returns_none():
    assert estimate_isolated_liquidation_price(100.0, 10, "sideways", 0.0065) is None


# ── check_sl_liquidation_buffer: 차단/통과 (long) ─────────────────────────

def test_gate_blocks_long_sl_beyond_buffer():
    # mark=100 lev=10 mmr=0.0065 buffer=1.5 → 문턱 sl_dist 6.27%. SL=92 → sl_dist 8% > 문턱 → 차단.
    reason = check_sl_liquidation_buffer(
        100.0, 92.0, 10, "long", mmr=0.0065, buffer_mult=1.5
    )
    assert reason is not None
    assert "stop_loss_beyond_liquidation_buffer" in reason


def test_gate_passes_long_sl_within_buffer():
    # SL=95 → sl_dist 5% < 문턱 6.27% → 통과.
    reason = check_sl_liquidation_buffer(
        100.0, 95.0, 10, "long", mmr=0.0065, buffer_mult=1.5
    )
    assert reason is None


def test_gate_boundary_long():
    # 문턱 = liq_dist / buffer_mult. sl_dist 를 그 지점 ±ε 양측으로 잡아 경계 검증.
    mark, lev, mmr, bm = 100.0, 10, 0.0065, 1.5
    liq = estimate_isolated_liquidation_price(mark, lev, "long", mmr)
    liq_dist = mark - liq
    threshold_sl_dist = liq_dist / bm  # 이 값에서 liq_dist == bm*sl_dist (경계)
    eps = 1e-6

    # 경계보다 살짝 크면(SL 더 멀리) 차단.
    sl_block = mark - (threshold_sl_dist + eps)
    assert check_sl_liquidation_buffer(mark, sl_block, lev, "long", mmr=mmr, buffer_mult=bm) is not None

    # 경계보다 살짝 작으면(SL 더 가까이) 통과. (엄격부등호 < 라 정확 경계는 통과)
    sl_pass = mark - (threshold_sl_dist - eps)
    assert check_sl_liquidation_buffer(mark, sl_pass, lev, "long", mmr=mmr, buffer_mult=bm) is None


# ── check_sl_liquidation_buffer: 미적용 ───────────────────────────────────

def test_gate_inactive_sl_none():
    assert check_sl_liquidation_buffer(100.0, None, 10, "long", mmr=0.0065, buffer_mult=1.5) is None


def test_gate_inactive_sl_dist_nonpositive():
    # long SL >= mark → sl_dist<=0 (상류 부호검증 담당). 게이트 미적용.
    assert check_sl_liquidation_buffer(100.0, 101.0, 10, "long", mmr=0.0065, buffer_mult=1.5) is None
    assert check_sl_liquidation_buffer(100.0, 100.0, 10, "long", mmr=0.0065, buffer_mult=1.5) is None


def test_gate_inactive_lev1_long():
    # long 1x: estimate 가 None(청산가 무의미) → 게이트 미적용.
    assert check_sl_liquidation_buffer(100.0, 92.0, 1, "long", mmr=0.0065, buffer_mult=1.5) is None


def test_gate_short_lev1_passes_normal_sl():
    # deep-review 2차 E: short 1x 는 게이트가 평가하되, 통상 SL(5%)은 liq_dist ≈ 98.7% 대비
    # 여유가 커서 통과. (차단은 sl_dist > liq_dist/1.5 ≈ 65.8% 수준에서만 — 실질 무발동.)
    assert check_sl_liquidation_buffer(100.0, 105.0, 1, "short", mmr=0.0065, buffer_mult=1.5) is None


def test_gate_inactive_mark_nonpositive():
    assert check_sl_liquidation_buffer(0.0, 92.0, 10, "long", mmr=0.0065, buffer_mult=1.5) is None
    assert check_sl_liquidation_buffer(None, 92.0, 10, "long", mmr=0.0065, buffer_mult=1.5) is None


# ── check_sl_liquidation_buffer: short 대칭 ──────────────────────────────

def test_gate_blocks_short_sl_beyond_buffer():
    # mark=100 lev=10 mmr=0.0065 → short 문턱 6.19%. SL=108 → sl_dist 8% > 문턱 → 차단.
    reason = check_sl_liquidation_buffer(
        100.0, 108.0, 10, "short", mmr=0.0065, buffer_mult=1.5
    )
    assert reason is not None
    assert "stop_loss_beyond_liquidation_buffer" in reason


def test_gate_passes_short_sl_within_buffer():
    # SL=105 → sl_dist 5% < 문턱 → 통과.
    reason = check_sl_liquidation_buffer(
        100.0, 105.0, 10, "short", mmr=0.0065, buffer_mult=1.5
    )
    assert reason is None


def test_gate_inactive_short_sl_dist_nonpositive():
    # short SL <= mark → sl_dist<=0 → 미적용.
    assert check_sl_liquidation_buffer(100.0, 99.0, 10, "short", mmr=0.0065, buffer_mult=1.5) is None


# ── check_sl_liquidation_buffer: 비유한 SL = fail-closed (REFUTE S2 방어겹) ──

def test_gate_fail_closed_nan_sl():
    # 숫자인데 비유한(NaN) → skip 이 아니라 fail-closed 사유 반환(상류 finite 검증과 이중).
    for side in ("long", "short"):
        reason = check_sl_liquidation_buffer(
            100.0, math.nan, 10, side, mmr=0.0065, buffer_mult=1.5
        )
        assert reason is not None
        assert "non_finite_stop_loss" in reason


def test_gate_fail_closed_inf_sl():
    for side in ("long", "short"):
        for bad in (math.inf, -math.inf):
            reason = check_sl_liquidation_buffer(
                100.0, bad, 10, side, mmr=0.0065, buffer_mult=1.5
            )
            assert reason is not None
            assert "non_finite_stop_loss" in reason


def test_gate_fail_closed_non_finite_params():
    # deep-review 2차 D: validate 비경유 주입(mmr/buffer_mult NaN·inf) → skip 아닌 fail-closed.
    for kwargs in (
        {"mmr": math.nan, "buffer_mult": 1.5},
        {"mmr": math.inf, "buffer_mult": 1.5},
        {"mmr": 0.0065, "buffer_mult": math.nan},
        {"mmr": 0.0065, "buffer_mult": math.inf},
    ):
        reason = check_sl_liquidation_buffer(100.0, 92.0, 10, "long", **kwargs)
        assert reason is not None
        assert "non_finite_params" in reason


# ── F9-a/F9-b: check_blended_addon_liquidation_buffer (blended 평단 청산버퍼) ──

def test_blended_addon_blocks_when_avg_shifts_liq_inside_sl():
    # blended entry=100(=(1×100+1×100)/2), lev=10 mmr=0.004 → liq_dist=9.64%.
    # 보수 SL long=min(96,92)=92 → sl_dist=8% → 1.5×8=12 > 9.64 → 차단.
    reason = check_blended_addon_liquidation_buffer(
        1.0, 100.0, 96.0,   # existing (qty, entry, sl)
        1.0, 100.0, 92.0,   # new (qty, entry, sl)
        10, "long", mmr=0.004, buffer_mult=1.5,
    )
    assert reason is not None
    assert reason.startswith("blended_addon_")


def test_blended_addon_passes_when_buffer_ample():
    # 동일 blended=100 이나 두 SL 모두 95(sl_dist 5%) → 1.5×5=7.5 < 9.64 → 통과(None).
    reason = check_blended_addon_liquidation_buffer(
        1.0, 100.0, 95.0,
        1.0, 100.0, 95.0,
        10, "long", mmr=0.004, buffer_mult=1.5,
    )
    assert reason is None


def test_blended_addon_conservative_sl_long_uses_min():
    # existing_sl=95(안전) new_sl=92(위험). long 보수=min→92 → 차단(min 선택 증명).
    reason = check_blended_addon_liquidation_buffer(
        1.0, 100.0, 95.0,
        1.0, 100.0, 92.0,
        10, "long", mmr=0.004, buffer_mult=1.5,
    )
    assert reason is not None


def test_blended_addon_conservative_sl_short_uses_max():
    # short: liq 위쪽. blended=100, lev10 mmr0.004 → liq=100×1.1/1.004≈109.5618, liq_dist≈9.5618%.
    # 보수 SL short=max(105,108)=108 → sl_dist=8% → 1.5×8=12 > 9.5618 → 차단. (Fable REFUTE 수치교정 2026-07-07)
    reason = check_blended_addon_liquidation_buffer(
        1.0, 100.0, 105.0,
        1.0, 100.0, 108.0,
        10, "short", mmr=0.004, buffer_mult=1.5,
    )
    assert reason is not None
    assert reason.startswith("blended_addon_")


def test_blended_addon_fail_open_on_missing_data():
    # existing_entry None → 평단 None → fail-open(None, 오차단 방지).
    assert check_blended_addon_liquidation_buffer(
        1.0, None, 92.0, 1.0, 100.0, 92.0, 10, "long", mmr=0.004, buffer_mult=1.5) is None
    # SL 둘 다 None → 판정 불가 → None.
    assert check_blended_addon_liquidation_buffer(
        1.0, 100.0, None, 1.0, 100.0, None, 10, "long", mmr=0.004, buffer_mult=1.5) is None
    # side 부정 → None.
    assert check_blended_addon_liquidation_buffer(
        1.0, 100.0, 92.0, 1.0, 100.0, 92.0, 10, "sideways", mmr=0.004, buffer_mult=1.5) is None
