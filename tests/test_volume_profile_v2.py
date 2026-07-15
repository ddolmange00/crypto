"""TRADING_STRATEGY_SYSTEM_DESIGN §6 — VPVR v2 (range-overlap + HVN/LVN first-class).

시나리오 SL/TP 좌표(§5: SL 참조=HVN 너머/LVN 뒤, TP 참조=POC/HVN) 전용 생산자. v1(mid-price·30bin)과 분리.
핀: range-overlap 분배(mid-lump 왜곡 제거) · HVN=병합 prominent shelf(2차 지지/저항 포착) · LVN=gap 골 ·
POC/VA · env 파라미터(하드코딩 0) · 순수 함수 · 무효 → None.
"""
import types

from trade.observe.analysis.volume_profile import (
    compute_volume_profile_v2, VolumeProfileV2, VolumeNode,
)


def _c(h, l, v):
    return types.SimpleNamespace(high=float(h), low=float(l), close=(h + l) / 2,
                                 volume=float(v), timestamp=0)


def _bimodal(n_a=40, n_b=30, va=500, vb=400):
    """~100 (A) · ~110 (B) 두 고물량 shelf + ~105 저물량 gap."""
    out = []
    out += [_c(100.4, 99.6, va) for _ in range(n_a)]
    out += [_c(105.3, 104.7, 30) for _ in range(10)]
    out += [_c(110.4, 109.6, vb) for _ in range(n_b)]
    return out


# ── HVN/LVN: 양 shelf + gap ─────────────────────────────────────────────────────
def test_v2_bimodal_hvn_lvn():
    vp = compute_volume_profile_v2(_bimodal(), buckets=240)
    assert isinstance(vp, VolumeProfileV2)
    assert len(vp.hvn) == 2                         # 두 shelf 만(파편화 없음)
    lows = [n.price for n in vp.hvn]
    assert 99.0 < lows[0] < 101.0                   # shelf A ~100
    assert 109.0 < lows[1] < 111.0                  # shelf B ~110
    assert vp.hvn[0].strength == 1.0                # POC shelf = strength 1.0
    assert vp.hvn[1].strength < 1.0                 # 2차 shelf < POC (하지만 포착됨 — 핵심)
    assert len(vp.lvn) >= 1                          # gap 골 최소 1
    lvn_p = vp.lvn[0].price
    assert 100.0 < lvn_p < 110.0                     # 두 shelf 사이


# ── POC = 최고물량 shelf ────────────────────────────────────────────────────────
def test_v2_poc_at_heaviest():
    vp = compute_volume_profile_v2(_bimodal(va=500, vb=400), buckets=240)
    assert 99.0 < vp.poc < 101.0                     # A 가 더 무거움 → POC≈100
    # B 를 더 무겁게 하면 POC 이동
    vp2 = compute_volume_profile_v2(_bimodal(va=200, vb=900), buckets=240)
    assert 109.0 < vp2.poc < 111.0


# ── range-overlap: 넓은 캔들이 mid 에 뭉치지 않고 분산 ────────────────────────────
def test_v2_range_overlap_spreads():
    # 100~110 전체를 덮는 넓은 캔들만 → mid-lump 이면 POC=105, range-overlap 이면 분산(POC≠105 뾰족)
    wide = [_c(110, 100, 1000) for _ in range(30)]
    vp = compute_volume_profile_v2(wide, buckets=100)
    # 균일 분배 → histogram 평평 → VA 가 넓게 퍼짐(mid-lump 이면 105 한 bin 에 集中)
    assert vp.vah - vp.val > 5.0                      # value area 가 넓음(분배 증거)


# ── 무효 입력 → None ────────────────────────────────────────────────────────────
def test_v2_invalid_returns_none():
    assert compute_volume_profile_v2([], buckets=240) is None
    assert compute_volume_profile_v2([_c(100, 99, 100)] * 5, buckets=240) is None   # <10봉
    assert compute_volume_profile_v2([_c(100, 100, 0)] * 20, buckets=240) is None   # range 0 / vol 0


# ── env 파라미터 override ────────────────────────────────────────────────────────
def test_v2_env_buckets_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_VPVR_V2_BUCKETS", "120")
    vp = compute_volume_profile_v2(_bimodal())     # buckets=None → env
    assert len(vp.histogram) == 120


def test_v2_hvn_factor_override(monkeypatch):
    # factor 를 크게 → 오직 POC shelf 만 HVN(2차 shelf 탈락 — 임계 상향)
    monkeypatch.setenv("CRYPTO_VPVR_V2_HVN_FACTOR", "2.0")
    vp = compute_volume_profile_v2(_bimodal(va=500, vb=200), buckets=240)
    assert len(vp.hvn) == 1
    assert 99.0 < vp.hvn[0].price < 101.0


# ── 노드 strength 정규화 [0,1] ──────────────────────────────────────────────────
def test_v2_node_strength_bounds():
    vp = compute_volume_profile_v2(_bimodal(), buckets=240)
    for node in vp.hvn:
        assert 0.0 <= node.strength <= 1.0
        assert node.kind == "hvn"
    for node in vp.lvn:
        assert 0.0 <= node.strength <= 1.0
        assert node.kind == "lvn"
