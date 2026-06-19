"""IMP-321 (검수 #5) cost_model SSOT — 값 보존 + 공식 정확성."""
from engine.execute.execution import cost_model as cm


def test_round_trip_cost_formula_matches_legacy_inline():
    """cost_model 이 옛 인라인 공식(2·fee + 2·slip)과 비트단위 일치(값 보존)."""
    for fr, slip_pct in [(0.0004, 0.0001), (0.0004, 0.0005), (0.0, 0.0), (0.001, 0.001)]:
        legacy = 2.0 * fr + 2.0 * slip_pct
        assert cm.round_trip_cost_pct(fee_rate=fr, slippage_pct=slip_pct) == legacy


def test_round_trip_cost_clamps_negative():
    assert cm.round_trip_cost_pct(fee_rate=-1.0, slippage_pct=-1.0) == 0.0


def test_taker_fee_rate_settings_priority_and_default():
    class _S:
        fee_rate = 0.0006
    assert cm.taker_fee_rate(_S()) == 0.0006        # settings 우선
    assert cm.taker_fee_rate(None) == 0.0004        # 기본 = settings.py 미러
    assert cm.round_trip_fee_pct(_S()) == 0.0012    # 2 × 편도


def test_taker_fee_rate_invalid_settings_falls_back():
    class _Bad:
        fee_rate = "x"
    assert cm.taker_fee_rate(_Bad()) == 0.0004
    class _Neg:
        fee_rate = -0.1
    assert cm.taker_fee_rate(_Neg()) == 0.0004
