"""tests/test_binance_positioning_data.py — A5 top-trader LSR + taker buy/sell 비율.

공개 Binance futures-data 엔드포인트(인증 불필요) 파싱 검증. 실제 스키마(2026-06-07 실측):
  topLongShortPositionRatio → [{symbol, longAccount, longShortRatio, shortAccount, timestamp}]
  takerlongshortRatio       → [{buySellRatio, sellVol, buyVol, timestamp}]
네트워크 없이 _get 을 모킹. 군집(global LSR) vs 상위트레이더(top LSR) 괴리 = crowded-positioning 신호.
"""
from __future__ import annotations

from unittest.mock import patch

from engine.observe.scanner.binance_live_client import BinanceLiveClient

_TOP_LSR_ROW = [{"symbol": "BTCUSDT", "longAccount": "0.5323",
                 "longShortRatio": "1.1383", "shortAccount": "0.4677",
                 "timestamp": 1780773600000}]
_TAKER_ROW = [{"buySellRatio": "0.6887", "sellVol": "136.7180",
               "buyVol": "94.1540", "timestamp": 1780773300000}]


def test_top_trader_lsr_parses_ratio():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TOP_LSR_ROW):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") == 1.1383


def test_taker_buy_sell_parses_ratio():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TAKER_ROW):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") == 0.6887


def test_taker_fallback_to_volumes_when_ratio_missing():
    """buySellRatio 누락/0 시 buyVol/sellVol 로 폴백 산출."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    row = [{"sellVol": "200.0", "buyVol": "100.0", "timestamp": 1}]  # ratio 부재
    with patch.object(client, "_get", return_value=row):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") == 0.5  # 100/200


def test_top_lsr_none_on_empty():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=None):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None
    with patch.object(client, "_get", return_value=[]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None


def test_top_lsr_none_on_nonfinite_or_zero():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=[{"longShortRatio": "0"}]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None
    with patch.object(client, "_get", return_value=[{"longShortRatio": "nan"}]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None


def test_taker_none_on_zero_sell_volume():
    """폴백 분모(sellVol)=0 → None (division-by-zero 방어)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=[{"buyVol": "100.0", "sellVol": "0"}]):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") is None


def test_positioning_methods_cache_second_call():
    """두 번째 호출은 캐시 사용 — _get 1회만 호출."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TOP_LSR_ROW) as m:
        client.get_top_trader_long_short_ratio("BTCUSDT")
        client.get_top_trader_long_short_ratio("BTCUSDT")
        assert m.call_count == 1


# --- LSR self-relative percentile (2026-06-11: 절대 2.5 baseline-blind 교정 observe 입력) ---

def _lsr_hist_rows(values):
    return [{"longShortRatio": str(v)} for v in values]


def test_lsr_percentile_rank_within_own_distribution():
    """current 가 자기 분포에서 차지하는 percentile(이하 표본 비율 ×100)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    hist = list(range(1, 41))  # 1..40, 균등
    with patch.object(client, "_get", return_value=_lsr_hist_rows(hist)):
        # current=40(최대) → 40/40 = 100.0; current=20 → 20/40 = 50.0
        assert client.get_long_short_ratio_percentile("ETHUSDT", 40.0) == 100.0
        assert client.get_long_short_ratio_percentile("ETHUSDT", 20.0) == 50.0


def test_lsr_percentile_baseline_vs_extreme_semantics():
    """절대값은 같아도(2.6) 심볼 분포에 따라 baseline(낮은 pct) vs 극단(높은 pct) 으로 갈림."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    # SOL류: 분포가 통째로 높음(3.0~3.8) → 2.6 은 분포 아래 = 낮은 percentile(거의 0)
    sol_hist = [3.0 + (i % 9) * 0.1 for i in range(40)]
    with patch.object(client, "_get", return_value=_lsr_hist_rows(sol_hist)):
        assert client.get_long_short_ratio_percentile("SOLUSDT", 2.6) == 0.0
    # BTC류: 분포가 낮음(1.0~2.0) → 2.6 은 분포 위 = 100 percentile(진짜 극단)
    btc_hist = [1.0 + (i % 11) * 0.1 for i in range(40)]
    with patch.object(client, "_get", return_value=_lsr_hist_rows(btc_hist)):
        assert client.get_long_short_ratio_percentile("BTCUSDT", 2.6) == 100.0


def test_lsr_percentile_none_when_insufficient_sample():
    """표본<30 → None(분포 추정 불가)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_lsr_hist_rows(list(range(1, 20)))):
        assert client.get_long_short_ratio_percentile("ETHUSDT", 5.0) is None


def test_lsr_percentile_none_on_nonfinite_current_or_empty():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    assert client.get_long_short_ratio_percentile("ETHUSDT", None) is None
    assert client.get_long_short_ratio_percentile("ETHUSDT", float("nan")) is None
    with patch.object(client, "_get", return_value=None):
        assert client.get_long_short_ratio_percentile("ETHUSDT", 2.5) is None


def test_lsr_percentile_caches_history():
    """history 두 번째 호출은 캐시 — _get 1회만(핫패스 fetch 최소화)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_lsr_hist_rows(list(range(1, 41)))) as m:
        client.get_long_short_ratio_percentile("ETHUSDT", 20.0)
        client.get_long_short_ratio_percentile("ETHUSDT", 30.0)
        assert m.call_count == 1


def test_lsr_percentile_failsoft_on_malformed(monkeypatch):
    """Codex S2: 에러 dict(truthy non-list)·malformed row 가 scan path 로 예외 전파 안 함."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    # non-list 200 body(에러 dict) → None (예외 X)
    with patch.object(client, "_get", return_value={"code": -1130, "msg": "bad"}):
        assert client.get_long_short_ratio_percentile("ETHUSDT", 2.5) is None
    # malformed row(문자열/None 혼입) → 해당 row skip, 정상 row 만으로 percentile (예외 X)
    good = _lsr_hist_rows(list(range(1, 41)))
    bad = ["oops", None, {"longShortRatio": "nan"}] + good
    client2 = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client2, "_get", return_value=bad):
        assert client2.get_long_short_ratio_percentile("ETHUSDT", 40.0) == 100.0


# --- funding self-relative percentile (슬라이스 E-3, LSR %ile 동형) ---

def _funding_hist_rows(values):
    return [{"fundingRate": str(v)} for v in values]


def test_funding_percentile_rank_within_own_distribution():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    hist = [(-20 + i) / 10000.0 for i in range(40)]   # -0.002..0.0019, 음수 포함
    with patch.object(client, "_get", return_value=_funding_hist_rows(hist)):
        assert client.get_funding_rate_percentile("ETHUSDT", hist[-1]) == 100.0   # 최대
        assert client.get_funding_rate_percentile("ETHUSDT", hist[19]) == 50.0    # 중앙


def test_funding_percentile_insufficient_or_invalid():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_funding_hist_rows([0.001] * 10)):
        assert client.get_funding_rate_percentile("X", 0.001) is None    # 표본<30
    with patch.object(client, "_get", return_value={"code": -1}):
        assert client.get_funding_rate_percentile("X", 0.001) is None    # non-list
    assert client.get_funding_rate_percentile("X", float("nan")) is None  # 비유한
    assert client.get_funding_rate_percentile("X", None) is None


def test_funding_percentile_skips_missing_fundingrate():
    """Codex S3: fundingRate 누락 row 는 0 으로 안 넣고 skip(funding 음수가능 → 0 오염 차단)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    rows = _funding_hist_rows([0.001] * 35) + [{"foo": "bar"}, {"fundingRate": ""}]  # 2 malformed
    with patch.object(client, "_get", return_value=rows):
        # 35 valid 만 분포에 → current 0.001(=전부와 동일) → 100.0 (0 들이 섞였으면 <100)
        assert client.get_funding_rate_percentile("X", 0.001) == 100.0
