"""B3 entry_quality.compute_expected_net_r (engine/analysis/entry_quality.py).

핀: room_fav_r(short→support·long→resistance) · fee_r · driftless exp≡−fee_r(null) ·
   room_sufficient · 반대 zone 없거나 bad input → None.
"""
import types

from engine.analysis.entry_quality import compute_expected_net_r


def _zm(support_hi=None, support_density=2, resist_lo=None, resist_density=2):
    sup = types.SimpleNamespace(hi=support_hi, density=support_density) if support_hi else None
    res = types.SimpleNamespace(lo=resist_lo, density=resist_density) if resist_lo else None
    return types.SimpleNamespace(nearest_support=sup, nearest_resistance=res)


def test_short_room_to_support():
    # entry 100, SL 102 (R_unit=2), 지지 band hi=94 → fav_dist=6, room_fav_r=3.0
    r = compute_expected_net_r(100.0, 102.0, "short", _zm(support_hi=94.0), fee_rate=0.0004)
    assert r is not None and r["room_fav_r"] == 3.0
    assert r["zone_density"] == 2
    # fee_r = 2*0.0004*100/2 = 0.04
    assert r["fee_r"] == 0.04


def test_driftless_exp_is_negative_fee(monkeypatch):
    # ⭐ 핵심: driftless exp_net_r 는 항상 −fee_r (zero-edge null), room 무관.
    for support_hi, sl in [(94.0, 102.0), (80.0, 101.0), (99.0, 105.0)]:
        r = compute_expected_net_r(100.0, sl, "short", _zm(support_hi=support_hi), fee_rate=0.0004)
        assert r is not None
        assert abs(r["exp_net_r_driftless"] - (-r["fee_r"])) < 1e-6   # exp ≡ −fee_r


def test_long_room_to_resistance():
    # entry 100, SL 98 (R_unit=2), 저항 lo=110 → fav_dist=10, room_fav_r=5.0
    r = compute_expected_net_r(100.0, 98.0, "long", _zm(resist_lo=110.0))
    assert r is not None and r["room_fav_r"] == 5.0


def test_room_sufficient_flag():
    # room 큰 경우 sufficient, room < 2*fee_r 면 insufficient
    big = compute_expected_net_r(100.0, 98.0, "long", _zm(resist_lo=110.0))   # room 5R ≫ 2*fee
    assert big["room_sufficient"] is True
    # room 매우 작게: 저항 lo=100.05, SL 98 → fav 0.05, room_fav_r=0.025, fee_r=0.04 → 0.025<0.08
    tiny = compute_expected_net_r(100.0, 98.0, "long", _zm(resist_lo=100.05))
    assert tiny["room_sufficient"] is False


def test_none_when_no_opposing_zone():
    assert compute_expected_net_r(100.0, 102.0, "short", _zm(support_hi=None)) is None  # 지지 없음
    assert compute_expected_net_r(100.0, 102.0, "long", _zm(resist_lo=None)) is None    # 저항 없음


def test_none_on_bad_input():
    assert compute_expected_net_r(0.0, 102.0, "short", _zm(support_hi=94.0)) is None     # entry 0
    assert compute_expected_net_r(100.0, 100.0, "short", _zm(support_hi=94.0)) is None   # R_unit 0
    assert compute_expected_net_r(100.0, 102.0, "neutral", _zm(support_hi=94.0)) is None # side 불명
    assert compute_expected_net_r(100.0, 102.0, "short", None) is None                   # zone_map None
