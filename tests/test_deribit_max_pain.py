"""tests/test_deribit_max_pain.py — A1-ext Deribit max-pain(핀 자석) 검증.

공개 Deribit get_book_summary_by_currency(인증 불필요) 파싱 + max-pain 계산.
네트워크 없이 _fetch_json 모킹. 결정적 OI 분포로 max-pain 손계산 대조.

손계산(대칭 분포): call OI {50k:200,60k:50,70k:10}, put OI {50k:10,60k:50,70k:200}
  S=50k: put pain=(60k-50k)·50+(70k-50k)·200=4.5M ; call pain=0  → 4.5M
  S=60k: call pain=(60k-50k)·200=2M ; put pain=(70k-60k)·200=2M  → 4.0M  ← 최소
  S=70k: call pain=(70k-50k)·200+(70k-60k)·50=4.5M ; put pain=0  → 4.5M
→ max_pain = 60000. spot=62000 → dist=+3.23% → pin=down_strong.
"""
from __future__ import annotations

from unittest.mock import patch

from engine.observe.scanner.deribit_skew_client import DeribitSkewClient, MaxPainResult

_EXPIRY = "31DEC30"  # 먼 미래 — 테스트 실행시점 무관하게 days>0


def _chain(underlying: float = 62000.0) -> dict:
    cfg = [(50000, "C", 200), (60000, "C", 50), (70000, "C", 10),
           (50000, "P", 10), (60000, "P", 50), (70000, "P", 200)]
    rows = [{"instrument_name": f"BTC-{_EXPIRY}-{k}-{t}",
             "open_interest": oi, "underlying_price": underlying} for k, t, oi in cfg]
    return {"result": rows}


def _client(monkeypatch) -> DeribitSkewClient:
    monkeypatch.setenv("DERIBIT_MAXPAIN_ENABLED", "1")
    return DeribitSkewClient()


def test_max_pain_strike_computed(monkeypatch):
    c = _client(monkeypatch)
    with patch.object(c, "_fetch_json", return_value=_chain()):
        r = c.get_max_pain("BTC")
    assert isinstance(r, MaxPainResult)
    assert r.max_pain_strike == 60000.0
    assert r.n_strikes == 3
    assert r.total_oi == 520.0  # 200+50+10+10+50+200
    assert round(r.distance_pct, 2) == 3.23  # (62000-60000)/62000*100
    # _EXPIRY 는 먼 미래(>3일) → 핀 효과 없음 = weak (정상: 원월물은 자석 아님).
    assert r.pin_pressure == "weak"


def _mp(distance_pct: float, expiry_days: float) -> MaxPainResult:
    return MaxPainResult(currency="BTC", max_pain_strike=60000.0, spot_price=60000.0,
                         distance_pct=distance_pct, expiry_days=expiry_days,
                         total_oi=100.0, n_strikes=5, timestamp="t")


def test_pin_pressure_classification():
    # 만기 근접(≤3일) + 거리별 강도/방향.
    assert _mp(+3.0, 0.2).pin_pressure == "down_strong"  # spot>maxpain, |d|≥2
    assert _mp(+1.5, 0.2).pin_pressure == "down"         # |d| 1~2
    assert _mp(-3.0, 0.2).pin_pressure == "up_strong"    # spot<maxpain
    assert _mp(-1.5, 0.2).pin_pressure == "up"
    # 약함: 원월물 또는 spot≈maxpain.
    assert _mp(+3.0, 5.0).pin_pressure == "weak"         # 만기 멀음
    assert _mp(+0.5, 0.2).pin_pressure == "weak"         # 거리 <1%


def test_explicit_disable_returns_none(monkeypatch):
    # 정책: default ON(검증 추가데이터). 명시적 rollback(=0) 시에만 비활성 → fetch 안 함.
    monkeypatch.setenv("DERIBIT_MAXPAIN_ENABLED", "0")
    c = DeribitSkewClient()
    assert c.get_max_pain("BTC") is None


def test_enabled_by_default(monkeypatch):
    # flag 미설정 → default ON → fetch 시도(mock 으로 결과 반환).
    monkeypatch.delenv("DERIBIT_MAXPAIN_ENABLED", raising=False)
    c = DeribitSkewClient()
    with patch.object(c, "_fetch_json", return_value=_chain()):
        assert c.get_max_pain("BTC") is not None


def test_none_on_empty_chain(monkeypatch):
    c = _client(monkeypatch)
    with patch.object(c, "_fetch_json", return_value={"result": []}):
        assert c.get_max_pain("BTC") is None
    with patch.object(c, "_fetch_json", return_value=None):
        assert c.get_max_pain("BTC") is None


def test_none_when_fewer_than_three_strikes(monkeypatch):
    c = _client(monkeypatch)
    rows = {"result": [
        {"instrument_name": f"BTC-{_EXPIRY}-60000-C", "open_interest": 100, "underlying_price": 60000.0},
        {"instrument_name": f"BTC-{_EXPIRY}-60000-P", "open_interest": 100, "underlying_price": 60000.0},
    ]}
    with patch.object(c, "_fetch_json", return_value=rows):
        assert c.get_max_pain("BTC") is None


def test_zero_and_nonfinite_oi_filtered(monkeypatch):
    """OI 0/비유한 옵션은 집계 제외 → 유효 strike <3 면 None."""
    c = _client(monkeypatch)
    rows = {"result": [
        {"instrument_name": f"BTC-{_EXPIRY}-50000-C", "open_interest": 0, "underlying_price": 60000.0},
        {"instrument_name": f"BTC-{_EXPIRY}-60000-C", "open_interest": "nan", "underlying_price": 60000.0},
        {"instrument_name": f"BTC-{_EXPIRY}-70000-P", "open_interest": 100, "underlying_price": 60000.0},
    ]}
    with patch.object(c, "_fetch_json", return_value=rows):
        assert c.get_max_pain("BTC") is None  # 유효 strike 1개뿐


def test_max_pain_cache_second_call(monkeypatch):
    c = _client(monkeypatch)
    with patch.object(c, "_fetch_json", return_value=_chain()) as m:
        c.get_max_pain("BTC")
        c.get_max_pain("BTC")
        assert m.call_count == 1  # 두번째는 캐시
