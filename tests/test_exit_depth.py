"""§16-3 exit_depth.compute_tp_structure_fit (trade/levels/targets.py).

핀: beyond/at/short_of_structure 분류(long/short) · tp1_r/room_fav_r/ratio · 반대 zone 없거나 bad
   input → None · 배선 byte-identical(env OFF).
"""
import types

from trade.levels.targets import compute_tp_structure_fit


def _zm(res_lo=None, sup_hi=None):
    res = types.SimpleNamespace(lo=res_lo) if res_lo else None
    sup = types.SimpleNamespace(hi=sup_hi) if sup_hi else None
    return types.SimpleNamespace(nearest_resistance=res, nearest_support=sup)


def test_long_short_of_structure():
    # entry100 sl98(r=2) 저항lo=110→room5R, tp1=106→tp1_r3 < room → short_of_structure
    r = compute_tp_structure_fit(100, 98, 106, "long", _zm(res_lo=110))
    assert r["tp_vs_structure"] == "short_of_structure"
    assert r["tp1_r"] == 3.0 and r["room_fav_r"] == 5.0 and r["tp_room_ratio"] == 0.6


def test_long_beyond_structure():
    # tp1=125→tp1_r12.5 ≫ room5 → beyond_structure (MR 도달난망)
    r = compute_tp_structure_fit(100, 98, 125, "long", _zm(res_lo=110))
    assert r["tp_vs_structure"] == "beyond_structure"


def test_long_at_structure():
    # tp1=110→tp1_r5 == room5 → at_structure
    r = compute_tp_structure_fit(100, 98, 110, "long", _zm(res_lo=110))
    assert r["tp_vs_structure"] == "at_structure"


def test_short_side():
    # short entry100 sl102(r=2) 지지hi=94→room3R, tp1=97→tp1_r1.5 < room → short_of_structure
    r = compute_tp_structure_fit(100, 102, 97, "short", _zm(sup_hi=94))
    assert r["tp_vs_structure"] == "short_of_structure" and r["room_fav_r"] == 3.0


def test_tol_boundary_at():
    # room5, tol0.2 → band1.0. tp1_r=5.8(<6) → at_structure; 6.2(>6) → beyond.
    assert compute_tp_structure_fit(100, 98, 100 + 5.8 * 2, "long", _zm(res_lo=110))["tp_vs_structure"] == "at_structure"
    assert compute_tp_structure_fit(100, 98, 100 + 6.2 * 2, "long", _zm(res_lo=110))["tp_vs_structure"] == "beyond_structure"


def test_none_no_opposing_zone():
    assert compute_tp_structure_fit(100, 98, 106, "long", _zm()) is None
    assert compute_tp_structure_fit(100, 102, 97, "short", _zm()) is None


def test_none_bad_input():
    assert compute_tp_structure_fit(0, 98, 106, "long", _zm(res_lo=110)) is None      # entry 0
    assert compute_tp_structure_fit(100, 100, 106, "long", _zm(res_lo=110)) is None    # r_unit 0
    assert compute_tp_structure_fit(100, 98, 95, "long", _zm(res_lo=110)) is None      # tp 진입 아래(논리오류)
    assert compute_tp_structure_fit(100, 98, 106, "neutral", _zm(res_lo=110)) is None  # side 불명
    assert compute_tp_structure_fit(100, 98, 106, "long", None) is None                # zone_map None


# ── 배선 byte-identical (engine_profile) ────────────────────────────────────
def _full_snap(closes):
    candles = [types.SimpleNamespace(open=x, high=x, low=x, close=x, volume=100.0, timestamp=0) for x in closes]
    return types.SimpleNamespace(
        candles_15m=candles, candles_1h=(), candles_4h=(), candles_1d=(), mark_price=closes[-1],
        funding_rate=None, open_interest_change_pct=None, long_short_ratio=None, long_short_ratio_pct=None,
        fear_greed_index=None, relative_strength=None, sector_strength=None, news=())


def test_wiring_disabled_byte_identical(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED", "0")
    from engine.decide.signal.engine_profile import _build_decision_context
    closes = [100.0 + i for i in range(19)] + [118.5, 118.3, 118.1, 117.9, 117.7, 117.5]
    ctx = _build_decision_context(_full_snap(closes), regime="bear", symbol="BTCUSDT",
                                  entry_price=117.5, stop_loss=116.0, side="long", take_profit_1=125.0)
    assert not any(k.startswith("tp1_r") or k == "tp_vs_structure" for k in ctx)


# ── F15: exit_depth enabled 경로 pin (test_wiring_disabled_byte_identical 의 짝) ──
def test_exit_depth_enabled_path_computes_and_emits(monkeypatch):
    """① 계산 SSOT: 정상 입력 → compute_tp_structure_fit 이 tp1_r/room_fav_r/tp_vs_structure 산출값 반환.
    ② 배선 enabled: env ON → _build_decision_context 가 tp1_r/tp_vs_structure 를 ctx 에 emit(OFF=byte-identical 의 짝)."""
    # ① 계산 SSOT (3필드 값 계약)
    r = compute_tp_structure_fit(100.0, 98.0, 106.0, "long", _zm(res_lo=110.0))
    assert r is not None
    assert r["tp1_r"] == 3.0 and r["room_fav_r"] == 5.0 and r["tp_vs_structure"] == "short_of_structure"
    # ② 배선 enabled 경로 (env ON → emit)
    monkeypatch.setenv("CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED", "1")
    from engine.decide.signal.engine_profile import _build_decision_context
    closes = [100.0 + i for i in range(19)] + [118.5, 118.3, 118.1, 117.9, 117.7, 117.5]
    ctx = _build_decision_context(_full_snap(closes), regime="bear", symbol="BTCUSDT",
                                  entry_price=117.5, stop_loss=116.0, side="long", take_profit_1=125.0)
    assert "tp1_r" in ctx and "tp_vs_structure" in ctx
