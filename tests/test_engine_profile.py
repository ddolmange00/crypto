"""tests/test_engine_profile.py — 매매 두뇌 키스톤 (L1 프로필 + L3 EntryDecision).

조건 추출기(0..1) · 프로필 lookup · 조건강도 가중 · conviction(여러 근거) · EntryDecision 로깅.
"""
from __future__ import annotations

from dataclasses import dataclass

from engine.signal.engine_profile import (
    EngineProfile,
    build_entry_decision,
    compute_conviction,
    cond_trend_align,
    cond_volume_surge,
    entry_decision_log_enabled,
    extract_condition_evidence,
    get_profile,
    log_entry_decision,
    register_profile,
    weighted_condition_strength,
)


@dataclass
class _C:
    high: float
    low: float
    close: float
    volume: float = 1.0
    open: float = 0.0


@dataclass
class _Sig:
    symbol: str
    side: str
    engine_name: str
    analysis_score: int = 60
    entry_price: float = 100.0
    stop_loss: float = 99.0
    take_profit_1: float = 102.0
    grade: str = "B"
    trade_style: str = "day"


class _Snap:
    def __init__(self, c1h=None, c15m=None):
        self.candles_1h = c1h or []
        self.candles_15m = c15m or []


def _uptrend_1h(n=60, start=100.0, step=1.0):
    out, p = [], start
    for _ in range(n):
        c = p + step
        out.append(_C(c + 0.2, p - 0.2, c, 1.0))
        p = c
    return out


def _flat_15m(n=40, base=100.0, vols=None):
    out = []
    for i in range(n):
        v = vols[i] if vols else 1.0
        out.append(_C(base + 0.1, base - 0.1, base, v))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 조건 추출기
# ─────────────────────────────────────────────────────────────────────────────
def test_trend_align_bullish_long_is_1():
    snap = _Snap(c1h=_uptrend_1h())
    assert cond_trend_align(snap, _Sig("BTC", "long", "X")) == 1.0


def test_trend_align_bullish_short_is_0():
    snap = _Snap(c1h=_uptrend_1h())
    assert cond_trend_align(snap, _Sig("BTC", "short", "X")) == 0.0


def test_trend_align_insufficient_is_neutral():
    assert cond_trend_align(_Snap(c1h=_uptrend_1h(n=10)), _Sig("BTC", "long", "X")) == 0.5


def test_volume_surge_2x_is_high():
    vols = [1.0] * 39 + [2.0]   # last = 2× avg(1.0)
    snap = _Snap(c15m=_flat_15m(vols=vols))
    assert cond_volume_surge(snap, _Sig("BTC", "long", "X")) == 1.0


def test_volume_surge_flat_is_low():
    snap = _Snap(c15m=_flat_15m(vols=[1.0] * 40))
    assert cond_volume_surge(snap, _Sig("BTC", "long", "X")) == 0.0


def test_extractors_clamp_0_1():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 39 + [9.0]))
    for fn in (cond_trend_align, cond_volume_surge):
        v = fn(snap, _Sig("BTC", "long", "X"))
        assert 0.0 <= v <= 1.0


# ─────────────────────────────────────────────────────────────────────────────
# 프로필
# ─────────────────────────────────────────────────────────────────────────────
def test_get_profile_known_vs_default():
    assert get_profile("Breakdown").name == "Breakdown"
    assert get_profile("NoSuchEngine").name == "DEFAULT"


def test_register_profile():
    register_profile(EngineProfile("MyNewType", "swing", "long", {"trend_align": 1.0}))
    assert get_profile("MyNewType").tf == "swing"


def test_extract_evidence_matches_profile_conditions():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    ev = extract_condition_evidence("Breakdown", snap, _Sig("BTC", "short", "Breakdown"))
    assert set(ev.keys()) == set(get_profile("Breakdown").key_conditions.keys())
    assert all(0.0 <= v <= 1.0 for v in ev.values())


def test_weighted_condition_strength():
    # 균등 가중 DEFAULT: 모든 조건 0.5 → 0.5
    s = weighted_condition_strength("DEFAULT", {"trend_align": 0.5, "volume_surge": 0.5,
                                                "rsi_room": 0.5, "adx_strength": 0.5})
    assert s == 0.5


# ─────────────────────────────────────────────────────────────────────────────
# conviction (여러 근거 → 확신)
# ─────────────────────────────────────────────────────────────────────────────
def test_conviction_more_agreeing_bases_higher():
    one = [{"side": "long", "strength": 0.6}]
    three = [{"side": "long", "strength": 0.6}, {"side": "long", "strength": 0.5},
             {"side": "long", "strength": 0.7}]
    assert compute_conviction(three, "long") > compute_conviction(one, "long")


def test_conviction_excludes_opposite_side():
    bases = [{"side": "long", "strength": 0.6}, {"side": "short", "strength": 0.9}]
    assert compute_conviction(bases, "long") == 0.6  # short 근거 제외


def test_conviction_independence_weighting():
    """독립 근거(다른 TF)가 중복 근거(같은 TF)보다 확신↑."""
    same_tf = [{"side": "long", "strength": 0.6, "tf": "scalp"},
               {"side": "long", "strength": 0.5, "tf": "scalp"}]   # 0.6 + 0.5×0.5 = 0.85
    diff_tf = [{"side": "long", "strength": 0.6, "tf": "scalp"},
               {"side": "long", "strength": 0.5, "tf": "swing"}]   # 0.6 + 0.5 = 1.10
    assert compute_conviction(same_tf, "long") == 0.85
    assert compute_conviction(diff_tf, "long") == 1.10
    assert compute_conviction(diff_tf, "long") > compute_conviction(same_tf, "long")


# ─────────────────────────────────────────────────────────────────────────────
# EntryDecision build + log
# ─────────────────────────────────────────────────────────────────────────────
def test_build_entry_decision_counts_and_conviction():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 39 + [2.0]))
    chosen = _Sig("BTCUSDT", "long", "TrendPullback")
    cands = [chosen, _Sig("BTCUSDT", "long", "MomentumBurst"), _Sig("BTCUSDT", "short", "Breakdown")]
    dec = build_entry_decision(chosen, cands, snap, regime="up_trend")
    assert dec.chosen_engine == "TrendPullback"
    assert dec.n_bases == 2          # long 근거 2개 (TrendPullback, MomentumBurst)
    assert dec.conviction > 0
    assert len(dec.bases) == 3
    assert dec.regime == "up_trend"


def test_log_entry_decision_roundtrip(tmp_path):
    import json
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    dec = build_entry_decision(_Sig("BTCUSDT", "long", "TrendPullback"),
                               [_Sig("BTCUSDT", "long", "TrendPullback")], snap, regime="up_trend")
    p = tmp_path / "ed.jsonl"
    log_entry_decision(dec, path=p)
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert len(rows) == 1
    assert rows[0]["chosen_engine"] == "TrendPullback"
    assert rows[0]["n_bases"] == 1


def test_log_enabled_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DECISION_LOG_ENABLED", raising=False)
    assert entry_decision_log_enabled() is True


# ── IMP-280 (3a): decision_id 체인 + context 블록 ─────────────────────────────

def test_build_entry_decision_generates_decision_id_and_context():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    sig = _Sig("BTCUSDT", "long", "Day15m")
    ed = build_entry_decision(sig, [sig], snap, regime="up_trend")
    assert ed.decision_id and len(ed.decision_id) == 12       # uuid12 신규 생성
    assert ed.context is not None
    assert ed.context["regime"] == "up_trend"
    assert ed.context["tier"] == "btc"                         # classify_symbol_tier
    # snapshot 에 없는 RS/섹터는 키 자체가 없음 (날조 금지 — None 도 아님)
    assert "rs_percentile" not in ed.context
    assert "sector" not in ed.context


def test_build_entry_decision_reuses_existing_decision_id():
    snap = _Snap()
    sig = type("S", (), {
        "symbol": "ETHUSDT", "side": "short", "engine_name": "Breakdown",
        "analysis_score": 60, "entry_price": 2000.0, "stop_loss": 2020.0,
        "take_profit_1": 1960.0, "grade": "B", "trade_style": "scalp",
        "decision_id": "feedfacecafe",
    })()
    ed = build_entry_decision(sig, [sig], snap, regime=None)
    assert ed.decision_id == "feedfacecafe"                    # signal 에 실린 값 재사용


def test_imp318_build_entry_decision_records_profile_verified():
    """IMP-318(#6): 각 base 에 profile_verified(= 검증 프로필 보유) 사실 기록."""
    from engine.signal.engine_profile import build_entry_decision, _PROFILES

    class _Sig:
        def __init__(self, eng, side="long"):
            self.engine_name = eng; self.side = side; self.symbol = "BTCUSDT"
            self.analysis_score = 70; self.entry_price = 100.0; self.stop_loss = 98.0
            self.take_profit_1 = 103.0; self.trade_style = "scalp"

    class _Snap:
        symbol = "BTCUSDT"; mark_price = 100.0
        candles_15m = (); candles_1h = (); candles_4h = (); candles_1d = ()

    chosen = _Sig("TrendPullback")            # 프로필 有
    cand2 = _Sig("MTFConfluenceSwing")        # 프로필 無(면제)
    dec = build_entry_decision(chosen, [chosen, cand2], _Snap(), regime="up_trend")
    pv = {b["engine"]: b["profile_verified"] for b in dec.bases}
    assert pv["TrendPullback"] is True
    assert pv["MTFConfluenceSwing"] is False
    # 사실 라벨이 실제 _PROFILES 멤버십과 일치
    assert pv["TrendPullback"] == ("TrendPullback" in _PROFILES)
    assert pv["MTFConfluenceSwing"] == ("MTFConfluenceSwing" in _PROFILES)
