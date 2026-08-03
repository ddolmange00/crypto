"""방향 데이터 신규 축 5종(2026-08-03) — 순수 계산·확정봉·실패 표면화 계약 잠금.

HTTP 는 전부 monkeypatch 다(데스크 테스트는 네트워크 0). 잠그는 것: ①일목 선행 변위(+26 —
오늘 자리의 구름은 26봉 전 계산분, 어긋나면 미래 누설) ②돈치안 직전-20봉(현재 봉이 스스로
상단이 되면 돌파가 영원히 불성립) ③CVD 식 = 봇 SSOT(2·takerBuy − volume)와 동일 + 결측은
0 위장 없이 기권 ④forming 봉 드롭(원장 repaint 방지) ⑤`_cached_or_failure` 가 실패를
사유와 함께 표면화(침묵 폴백 봉합).
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

import pytest

import scripts.ops.desk_data as desk_data


@pytest.fixture(autouse=True)
def _clean_cache():
    saved = dict(desk_data._CACHE)
    desk_data._CACHE.clear()
    yield
    desk_data._CACHE.clear()
    desk_data._CACHE.update(saved)


def _bar(index, price, *, high=None, low=None, taker=None, volume=10.0):
    """1시간/1일 공용 합성 확정봉 — o=c=price, 기본 h=l=price (mid-channel 산술이 단순해진다)."""
    bar = {
        "t": index * 3_600_000,
        "close_ms": index * 3_600_000 + 3_599_999,
        "o": float(price),
        "h": float(price if high is None else high),
        "l": float(price if low is None else low),
        "c": float(price),
        "v": float(volume),
    }
    if taker is not None:
        bar["taker_buy"] = float(taker)
    return bar


# ── ① 일목: 오늘 자리의 구름 = 26봉 전 계산분 ──


def test_ichimoku_cloud_is_the_26_bar_displaced_computation(monkeypatch) -> None:
    # 104 개 평평한 100 봉 + 마지막 26 봉 200: past_idx(= last-26)는 아직 평평한 구간이므로
    # 오늘 자리의 구름은 정확히 100~100 이어야 한다. 오늘 창으로 구름을 만들면(변위 누락)
    # 스팬에 200 이 섞여 raw 가 0.5 미만으로 내려간다 — 등호 비교가 변위를 잠근다.
    bars = [_bar(i, 100.0) for i in range(104)] + [_bar(104 + i, 200.0) for i in range(26)]
    monkeypatch.setattr(desk_data, "_daily_bars", lambda symbol: bars)

    axes = desk_data._ichimoku_axis("BTCUSDT")

    assert len(axes) == 1
    axis = axes[0]
    assert axis["label"] == "일목 구도(1d)"
    assert axis["lean"] == "long"  # 종가 200 > 구름 100~100
    assert axis["raw"] == pytest.approx((200.0 - 100.0) / 200.0)  # 구름중앙 100, 변위 잠금
    assert "구름 위" in axis["value"]


def test_ichimoku_abstains_below_the_displacement_window(monkeypatch) -> None:
    bars = [_bar(i, 100.0) for i in range(desk_data._ICHIMOKU_MIN_BARS - 1)]
    monkeypatch.setattr(desk_data, "_daily_bars", lambda symbol: bars)
    assert desk_data._ichimoku_axis("BTCUSDT") == []  # 축 미발행 — 0/None 위장 금지


# ── ② 돈치안: 채널 = 직전 20봉 (현재 봉 제외) ──


def test_donchian_channel_excludes_the_current_bar(monkeypatch) -> None:
    # 직전 20봉 = 고가 110 / 저가 90. 오늘 봉은 고가 125·종가 120 — 오늘 고가가 창에 들어가면
    # 상단이 125 가 되어 돌파가 사라진다. raw 1.5(상단 밖)와 lean long 이 제외를 증명한다.
    prior = [_bar(i, 100.0, high=110.0, low=90.0) for i in range(30)]
    today = _bar(30, 120.0, high=125.0, low=115.0)
    monkeypatch.setattr(desk_data, "_daily_bars", lambda symbol: prior + [today])

    axes = desk_data._donchian_axis("BTCUSDT")

    assert len(axes) == 1
    axis = axes[0]
    assert axis["lean"] == "long"
    assert "상단 돌파" in axis["value"]
    assert axis["raw"] == pytest.approx((120.0 - 90.0) / (110.0 - 90.0))  # 1.5 — 클램프 없음


def test_donchian_interior_close_is_neutral(monkeypatch) -> None:
    prior = [_bar(i, 100.0, high=110.0, low=90.0) for i in range(25)]
    today = _bar(25, 100.0, high=101.0, low=99.0)
    monkeypatch.setattr(desk_data, "_daily_bars", lambda symbol: prior + [today])
    axis = desk_data._donchian_axis("BTCUSDT")[0]
    assert axis["lean"] == "neutral"
    assert axis["raw"] == pytest.approx(0.5)


# ── ③ CVD: 봇 SSOT 식 + 결측 기권 ──


def test_normalized_delta_matches_the_bot_formula() -> None:
    # 봉1: 2·7.5 − 10 = +5 · 봉2: 2·2.5 − 10 = −5 → Σdelta 0, Σvolume 20 → 0.0 (실제 판독값).
    bars = [_bar(0, 100.0, taker=7.5), _bar(1, 100.0, taker=2.5)]
    assert desk_data._normalized_delta(bars) == pytest.approx(0.0)
    # 전량 매수 taker → +1 (정규화 상한).
    assert desk_data._normalized_delta([_bar(0, 100.0, taker=10.0)]) == pytest.approx(1.0)


def test_normalized_delta_abstains_on_any_missing_taker_bar() -> None:
    bars = [_bar(0, 100.0, taker=7.5), _bar(1, 100.0)]  # 둘째 봉 taker 결측
    assert desk_data._normalized_delta(bars) is None  # 0 으로 메우면 '완전 균형'이라는 거짓말


def test_normalized_delta_abstains_on_zero_volume() -> None:
    assert desk_data._normalized_delta([_bar(0, 100.0, taker=0.0, volume=0.0)]) is None


def test_cvd_gap_uses_only_common_bar_timestamps(monkeypatch) -> None:
    # 현물이 선물보다 1봉 늦게 시작해도 괴리는 공통 시각 24봉에서만 계산돼야 한다.
    spot = [_bar(i, 100.0, taker=7.5) for i in range(1, 26)]   # t=1..25 (25봉)
    perp = [_bar(i, 100.0, taker=2.5) for i in range(0, 26)]   # t=0..25 (26봉)
    monkeypatch.setattr(desk_data, "_spot_hourly_bars", lambda symbol: spot)
    monkeypatch.setattr(desk_data, "_perp_hourly_bars", lambda symbol: perp)

    axes = desk_data._cvd_gap_axis("BTCUSDT")

    assert len(axes) == 1
    # spot +0.5 vs perp −0.5 → 괴리 +1.0 (공통 24봉 창)
    assert axes[0]["raw"] == pytest.approx(1.0)
    assert axes[0]["lean"] == "neutral"  # 검정 0건 — 기록용, 기울기 집계 불참


# ── ④ 확정봉만: forming 봉 드롭 + taker 파싱 ──


def test_closed_klines_drops_the_forming_bar_and_parses_taker(monkeypatch) -> None:
    now_ms = time.time() * 1000.0
    raw = [
        # [openTime, o, h, l, c, v, closeTime, qv, n, takerBuyBase, ...]
        [0, "100", "101", "99", "100", "10", now_ms - 60_000, "0", 1, "7.5"],
        [1, "100", "101", "99", "100", "10", now_ms + 3_000_000, "0", 1, "9.9"],  # forming
    ]
    monkeypatch.setattr(desk_data, "_get_json", lambda url, timeout=6.0: raw)

    bars = desk_data._closed_klines("BTCUSDT", "1h", 2, with_taker=True)

    assert len(bars) == 1  # 미확정 봉은 원장 근처에도 오지 않는다
    assert bars[0]["taker_buy"] == pytest.approx(7.5)


# ── ⑤ 시간대 변동성: GK 식 = 봇 리터럴 · 버킷 표본 하한 ──


def test_desk_gk_variance_matches_the_bot_literal() -> None:
    # 봇 organ 테스트(tests/auto_trade/observe/test_range_vol.py)와 같은 봉·같은 리터럴 —
    # 두 구현(observe/indicators vs desk)이 같은 추정량임을 교차 잠금.
    bar = {"o": 102.0, "h": 103.0, "l": 99.5, "c": 101.5}
    assert desk_data._gk_variance(bar) == pytest.approx(5.882608561253226e-4, rel=1e-12)


def test_tod_profile_percentile_ranks_the_current_hour(monkeypatch) -> None:
    # 30일 × 24시간, 16시(UTC)만 레인지 4배 → 16시 버킷이 최대 → 백분위 100.
    bars = []
    for day in range(30):
        for hour in range(24):
            index = day * 24 + hour
            width = 2.0 if hour == 16 else 0.5
            bars.append(_bar(index, 100.0, high=100.0 + width, low=100.0 - width))
    monkeypatch.setattr(desk_data, "_perp_hourly_bars", lambda symbol: bars)

    class _Sixteen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 8, 3, 16, 30, tzinfo=timezone.utc)

    monkeypatch.setattr(desk_data, "datetime", _Sixteen)
    axes = desk_data._tod_volatility_axis("BTCUSDT")
    assert len(axes) == 1
    # 24버킷 전체(자기 포함) 안의 midrank — 유일 최대 버킷 = (23 + 0.5) / 24 = 97.92.
    assert axes[0]["raw"] == pytest.approx(100.0 * 23.5 / 24.0)
    assert axes[0]["lean"] == "neutral"  # 변동성은 크기지 방향이 아니다


def test_tod_profile_refuses_shallow_buckets() -> None:
    # 버킷당 표본 < 20 → 백분위가 표본잡음의 순위가 되므로 프로파일 전체가 기권한다.
    bars = [
        _bar(day * 24 + hour, 100.0, high=100.5, low=99.5)
        for day in range(10)
        for hour in range(24)
    ]
    assert desk_data._tod_gk_profile(bars) is None


# ── ⑥ 실패 표면화: 침묵 폴백 봉합 ──


def test_cached_or_failure_surfaces_the_reason_and_short_caches_it() -> None:
    calls = {"n": 0}

    def _boom():
        calls["n"] += 1
        raise ValueError("upstream broke")

    first = desk_data._cached_or_failure("test:boom", _boom, ttl=120.0)
    second = desk_data._cached_or_failure("test:boom", _boom, ttl=120.0)

    assert isinstance(first, desk_data._CollectFailure)
    assert first.reason == "ValueError"  # 사유가 남는다 — '조용한 빈 값' 금지
    assert second is first and calls["n"] == 1  # 실패도 캐시된다(느린 재시도 폭주 방지)


def test_cached_or_failure_preserves_the_root_cause_through_nested_caches() -> None:
    def _nested():
        raise desk_data._FeedUnavailable("TimeoutError")  # 하위 klines 캐시가 남긴 실패

    result = desk_data._cached_or_failure("test:nested", _nested, ttl=120.0)
    assert isinstance(result, desk_data._CollectFailure)
    assert result.reason == "TimeoutError"  # _FeedUnavailable 로 재포장돼도 원인 예외명 유지
