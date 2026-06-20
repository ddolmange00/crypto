"""B5 approach_character.classify_approach_character (engine/observe/analysis/approach_character.py).

핀: orderly/panic 분류(양측 대칭) · hold/break predicts · thesis_aligned 진실표 · vol 게이트 ·
   side 불명 → thesis None · 캔들 부족/더러운 데이터 → None.
임계값은 support_bounce_study/resistance_reject_study 실증치(직관 아님).
"""
import types

from engine.observe.analysis.approach_character import classify_approach_character


def _c(close, volume=100.0):
    return types.SimpleNamespace(close=close, volume=volume, high=close, low=close, open=close)


def _snap(closes, vols=None):
    vols = vols if vols is not None else [100.0] * len(closes)
    candles = tuple(_c(cl, v) for cl, v in zip(closes, vols))
    return types.SimpleNamespace(candles_15m=candles)


def test_panic_support_break_short_aligned():
    # 급락 monotonic(−1%/봉, 6봉 −5.9%=sharp) + RSI=0(<30) + 마지막봉 vol spike(×3) → panic/break/support.
    closes = [110.0 * (0.99 ** i) for i in range(25)]
    vols = [100.0] * 24 + [300.0]
    r = classify_approach_character(_snap(closes, vols), "short")
    assert r is not None
    assert r["approaching"] == "support"
    assert r["character"] == "panic"
    assert r["predicts"] == "break"
    assert r["vol_ratio"] >= 2.0
    # support break = 붕괴 DOWN → short 정렬, long 비정렬
    assert r["thesis_aligned"] is True
    assert classify_approach_character(_snap(closes, vols), "long")["thesis_aligned"] is False


def test_panic_resistance_break_long_aligned():
    # 급등 monotonic(+1%/봉=sharp) + RSI=100(>70) + vol spike → panic/break/resistance.
    closes = [100.0 * (1.01 ** i) for i in range(25)]
    vols = [100.0] * 24 + [300.0]
    r = classify_approach_character(_snap(closes, vols), "long")
    assert r["approaching"] == "resistance"
    assert r["character"] == "panic"
    assert r["predicts"] == "break"
    # resistance break = 돌파 UP → long 정렬
    assert r["thesis_aligned"] is True
    assert classify_approach_character(_snap(closes, vols), "short")["thesis_aligned"] is False


def test_orderly_support_hold_long_aligned():
    # 강한 상승(RSI 높음) 뒤 마지막 6봉 완만한 눌림(<3%) + 저vol → orderly/hold/support.
    closes = [100.0 + i for i in range(19)] + [118.5, 118.3, 118.1, 117.9, 117.7, 117.5]
    r = classify_approach_character(_snap(closes), "long")
    assert r["approaching"] == "support"
    assert abs(r["approach_speed_pct"]) < 3.0      # not sharp
    assert r["rsi_14"] >= 45.0
    assert r["character"] == "orderly"
    assert r["predicts"] == "hold"
    # support hold = 반등 UP → long 정렬, short 비정렬
    assert r["thesis_aligned"] is True
    assert classify_approach_character(_snap(closes), "short")["thesis_aligned"] is False


def test_orderly_resistance_hold_short_aligned():
    # 강한 하락(RSI 낮음) 뒤 마지막 6봉 완만한 상승(<3%) + 저vol → orderly/hold/resistance.
    closes = [120.0 - i for i in range(19)] + [102.2, 102.4, 102.6, 102.8, 103.0, 103.2]
    r = classify_approach_character(_snap(closes), "short")
    assert r["approaching"] == "resistance"
    assert abs(r["approach_speed_pct"]) < 3.0
    assert r["rsi_14"] <= 55.0
    assert r["character"] == "orderly"
    assert r["predicts"] == "hold"
    # resistance hold = 거부 DOWN → short 정렬
    assert r["thesis_aligned"] is True
    assert classify_approach_character(_snap(closes), "long")["thesis_aligned"] is False


def test_vol_gate_blocks_panic():
    # 급락 sharp + RSI<30 이지만 vol spike 없음(ratio≈1.0) → panic 아님 → neutral/ambiguous.
    closes = [110.0 * (0.99 ** i) for i in range(25)]
    r = classify_approach_character(_snap(closes), "short")  # vols 전부 100 → ratio 1.0
    assert r["character"] == "neutral"
    assert r["predicts"] == "ambiguous"
    assert r["thesis_aligned"] is None      # ambiguous → 정렬 미정


def test_side_unknown_thesis_none():
    closes = [110.0 * (0.99 ** i) for i in range(25)]
    vols = [100.0] * 24 + [300.0]
    r = classify_approach_character(_snap(closes, vols), "")   # side 불명
    assert r["character"] == "panic"        # 분류는 그대로
    assert r["thesis_aligned"] is None      # 정렬만 미정


def test_none_on_insufficient_candles():
    closes = [100.0 - i * 0.1 for i in range(20)]   # 20 < 21
    assert classify_approach_character(_snap(closes), "short") is None


def test_none_on_dirty_data():
    closes = [100.0] * 24 + [0.0]            # 현재가 0
    assert classify_approach_character(_snap(closes), "short") is None
    assert classify_approach_character(types.SimpleNamespace(candles_15m=()), "long") is None


def test_vol_ratio_value():
    # vol_ratio = 마지막봉 / 직전 20봉 평균(마지막 제외). 전부 100 + 마지막 250 → 2.5.
    closes = [100.0 + (i % 2) for i in range(25)]   # 약한 oscillation
    vols = [100.0] * 24 + [250.0]
    r = classify_approach_character(_snap(closes, vols), "long")
    assert r["vol_ratio"] == 2.5


# ── 배선(engine_profile) observe byte-identical 핀 ───────────────────────────
def _full_snap(closes, vols=None):
    vols = vols if vols is not None else [100.0] * len(closes)
    candles = [types.SimpleNamespace(open=x, high=x, low=x, close=x, volume=v, timestamp=0)
               for x, v in zip(closes, vols)]
    return types.SimpleNamespace(
        candles_15m=candles, candles_1h=(), candles_4h=(), candles_1d=(),
        mark_price=closes[-1], funding_rate=None, open_interest_change_pct=None,
        long_short_ratio=None, long_short_ratio_pct=None, fear_greed_index=None,
        relative_strength=None, sector_strength=None, news=())


def test_wiring_disabled_byte_identical(monkeypatch):
    # CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=0 → appr_* 키 미기록(byte-identical 롤백).
    monkeypatch.setenv("CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED", "0")
    from engine.decide.signal.engine_profile import _build_decision_context
    closes = [100.0 + i for i in range(19)] + [118.5, 118.3, 118.1, 117.9, 117.7, 117.5]
    ctx = _build_decision_context(_full_snap(closes), regime="bear", symbol="BTCUSDT",
                                  entry_price=117.5, stop_loss=119.0, side="long")
    assert not any(k.startswith("appr_") for k in ctx)


def test_wiring_enabled_records_keys(monkeypatch):
    monkeypatch.setenv("CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED", "1")
    from engine.decide.signal.engine_profile import _build_decision_context
    closes = [100.0 + i for i in range(19)] + [118.5, 118.3, 118.1, 117.9, 117.7, 117.5]
    ctx = _build_decision_context(_full_snap(closes), regime="bear", symbol="BTCUSDT",
                                  entry_price=117.5, stop_loss=119.0, side="long")
    assert ctx["appr_character"] == "orderly"
    assert ctx["appr_predicts"] == "hold"
    assert ctx["appr_thesis_aligned"] is True


# ── R-2: approach_strength_mod (ZoneStrength approach_mod 입력) ──
def test_approach_strength_mod():
    from engine.observe.analysis.approach_character import (
        approach_strength_mod, _APPROACH_MOD_ORDERLY, _APPROACH_MOD_PANIC,
    )
    # study 비율: orderly 0.74/0.60-1>0, panic 0.31/0.60-1<0
    assert _APPROACH_MOD_ORDERLY > 0 and _APPROACH_MOD_PANIC < 0
    # approaching 일치 zone 에만 적용
    assert approach_strength_mod({"approaching": "support", "character": "orderly"}, "support") == _APPROACH_MOD_ORDERLY
    assert approach_strength_mod({"approaching": "support", "character": "orderly"}, "resistance") == 0.0
    assert approach_strength_mod({"approaching": "resistance", "character": "panic"}, "resistance") == _APPROACH_MOD_PANIC
    assert approach_strength_mod({"approaching": "resistance", "character": "panic"}, "support") == 0.0
    # neutral / None / 빈 → 0
    assert approach_strength_mod({"approaching": "support", "character": "neutral"}, "support") == 0.0
    assert approach_strength_mod(None, "support") == 0.0
    assert approach_strength_mod({}, "support") == 0.0
