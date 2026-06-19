"""Phase 3 (재설계) — BtcMultiTFState 단위 테스트.

trend_confidence 집계·htf_align·fail-soft 를 결정론적 합성 캔들로 검증(네트워크 무관).
방향은 가중치(연속 float)지 게이트 아님 — 그 계약을 고정.
"""
from types import SimpleNamespace

from engine.observe.analysis.btc_multitf_state import build_btc_multitf_state, BtcMultiTFState


def _candles(direction: str, n: int = 60):
    """단조 상승/하락/평탄 캔들 — EMA 정배열이 명확히 bull/bear 나오게."""
    out = []
    base = 100.0
    for i in range(n):
        if direction == "up":
            c = base + i * 1.0
        elif direction == "down":
            c = base - i * 1.0
        else:
            c = base
        out.append(SimpleNamespace(open=c, high=c + 0.5, low=c - 0.5, close=c, volume=1000.0))
    return out


def _snapshot(direction_by_tf: dict, mark: float = 150.0):
    attrs = {
        "15m": "candles_15m", "30m": "candles_30m", "1h": "candles_1h",
        "4h": "candles_4h", "1d": "candles_1d", "1w": "candles_1w", "1mo": "candles_1mo",
    }
    kw = {"mark_price": mark, "symbol": "BTCUSDT"}
    for tf, attr in attrs.items():
        d = direction_by_tf.get(tf)
        kw[attr] = _candles(d) if d else ()
    return SimpleNamespace(**kw)


def test_all_bullish_confidence_near_plus_one():
    snap = _snapshot({tf: "up" for tf in ("15m", "30m", "1h", "4h", "1d", "1w", "1mo")})
    st = build_btc_multitf_state(snap)
    assert isinstance(st, BtcMultiTFState)
    assert st.trend_confidence == 1.0          # 전 TF 강세 → +1
    assert st.htf_align_score == 4
    assert all(v == "bullish" for v in st.per_tf_trend.values())
    assert st.is_uptrend_biased() is True


def test_all_bearish_confidence_near_minus_one():
    snap = _snapshot({tf: "down" for tf in ("15m", "30m", "1h", "4h", "1d", "1w", "1mo")})
    st = build_btc_multitf_state(snap)
    assert st.trend_confidence == -1.0
    assert st.htf_align_score == -4
    assert st.is_uptrend_biased() is False


def test_mixed_higher_tf_dominates():
    # 단기 강세 / 상위TF 약세 → 상위TF 가중↑ 라 confidence < 0
    snap = _snapshot({
        "15m": "up", "30m": "up", "1h": "up",
        "4h": "down", "1d": "down", "1w": "down", "1mo": "down",
    })
    st = build_btc_multitf_state(snap)
    assert -1.0 < st.trend_confidence < 0.0   # 순 약세(상위TF 우세)
    assert st.htf_align_score == -2           # 1h+ / 4h,1d,1w-


def test_missing_candles_yields_none_labels_not_zero_bias():
    # 1d/1w/1mo 없음 → 해당 TF None(분모 미포함), confidence 는 가용 TF 만으로
    snap = _snapshot({"15m": "up", "30m": "up", "1h": "up", "4h": "up"})
    st = build_btc_multitf_state(snap)
    assert st.per_tf_trend["1d"] is None
    assert st.per_tf_trend["1w"] is None
    assert st.trend_confidence == 1.0  # 가용 TF 전부 강세 → +1 (None 을 0 으로 오염 안 함)


def test_empty_snapshot_failsoft():
    snap = SimpleNamespace(mark_price=0.0, symbol="BTCUSDT")
    st = build_btc_multitf_state(snap)
    # 캔들 전무 → 전 TF None, confidence 0, 예외 없이 state 반환
    assert isinstance(st, BtcMultiTFState)
    assert st.trend_confidence == 0.0
    assert st.htf_align_score == 0
    assert all(v is None for v in st.per_tf_trend.values())


def test_confidence_scale_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_TREND_CONFIDENCE_SCALE", "0.5")
    snap = _snapshot({tf: "up" for tf in ("15m", "30m", "1h", "4h", "1d", "1w", "1mo")})
    st = build_btc_multitf_state(snap)
    assert st.trend_confidence == 0.5  # +1 × 0.5 스케일


def test_pct_change_over_basic():
    from engine.observe.analysis.btc_multitf_state import pct_change_over
    from types import SimpleNamespace
    cs = [SimpleNamespace(close=100.0 + i) for i in range(25)]  # 100..124
    # lookback 20: (124 - 104)/104
    assert pct_change_over(cs, 20) == (124.0 - 104.0) / 104.0
    assert pct_change_over(cs, 100) is None      # 부족 → None
    assert pct_change_over([], 5) is None         # 빈 → None


def test_per_tf_return_populated(monkeypatch):
    monkeypatch.setenv("CRYPTO_RS_LOOKBACK_BARS", "20")
    snap = _snapshot({tf: "up" for tf in ("15m", "30m", "1h", "4h", "1d", "1w", "1mo")})
    st = build_btc_multitf_state(snap)
    assert st.per_tf_return is not None
    # 상승 캔들(단조 +1) → 양수 수익률
    assert st.per_tf_return["1h"] is not None and st.per_tf_return["1h"] > 0
    # to_dict 직렬화 가능
    assert "per_tf_return" in st.to_dict()
