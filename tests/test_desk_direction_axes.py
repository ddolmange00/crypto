"""방향 데이터 신규 축 5종(2026-08-03) — 순수 계산·확정봉·실패 표면화 계약 잠금.

HTTP 는 전부 monkeypatch 다(데스크 테스트는 네트워크 0). 잠그는 것: ①일목 선행 변위(+26 —
오늘 자리의 구름은 26봉 전 계산분, 어긋나면 미래 누설) ②돈치안 직전-20봉(현재 봉이 스스로
상단이 되면 돌파가 영원히 불성립) ③CVD 식 = 봇 SSOT(2·takerBuy − volume)와 동일 + 결측은
0 위장 없이 기권 ④forming 봉 드롭(원장 repaint 방지) ⑤`_cached_or_failure` 가 실패를
사유와 함께 표면화(침묵 폴백 봉합).
"""
from __future__ import annotations

import math
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import scripts.ops.desk_data as desk_data


@pytest.fixture(autouse=True)
def _clean_cache():
    saved = dict(desk_data._CACHE)
    desk_data._CACHE.clear()
    yield
    desk_data._CACHE.clear()
    desk_data._CACHE.update(saved)


@pytest.fixture(autouse=True)
def _isolated_direction_ai_store(monkeypatch, tmp_path):
    # direction_ai 산출이 durable 승격(L축 2026-08-17)된 뒤, 미격리 테스트가 라이브
    # store(ollama_direction_ai.sqlite3)에 model='local-test' 가짜 행을 쓰고 재실행에서
    # 캐시히트로 실패하는 실사고가 있었다 — 모듈 전 테스트를 임시 경로로 격리한다.
    monkeypatch.setattr(desk_data, "_DIRECTION_AI_DB", tmp_path / "direction_ai.sqlite3")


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
    now_ms = int(time.time() * 1000.0)
    closed_close = now_ms - 60_000
    closed_open = closed_close - 3_600_000 + 1
    forming_open = closed_open + 3_600_000
    raw = [
        # [openTime, o, h, l, c, v, closeTime, qv, n, takerBuyBase, ...]
        [closed_open, "100", "101", "99", "100", "10", closed_close, "0", 1, "7.5"],
        [forming_open, "100", "101", "99", "100", "10", forming_open + 3_599_999,
         "0", 1, "9.9"],  # forming
    ]
    monkeypatch.setattr(desk_data, "_get_json", lambda url, timeout=6.0: raw)

    bars = desk_data._closed_klines("BTCUSDT", "1h", 2, with_taker=True)

    assert len(bars) == 1  # 미확정 봉은 원장 근처에도 오지 않는다
    assert bars[0]["taker_buy"] == pytest.approx(7.5)


# ── ⑤ 시간대 변동성: GK 식 = 봇 리터럴 · 버킷 표본 하한 ──


def test_desk_gk_variance_matches_the_bot_literal() -> None:
    # 봇 organ 테스트(tests/auto_trade/market_data/test_range_vol.py)와 같은 봉·같은 리터럴 —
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


def test_cached_or_failure_coalesces_concurrent_failure_even_with_zero_failure_ttl() -> None:
    calls = {"n": 0}
    calls_lock = threading.Lock()

    def _slow_boom():
        with calls_lock:
            calls["n"] += 1
        time.sleep(0.05)
        raise RuntimeError("offline")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda _i: desk_data._cached_or_failure(
                "test:single-flight", _slow_boom, ttl=300.0, failure_ttl=0.0
            ),
            range(2),
        ))

    assert calls["n"] == 1
    assert all(isinstance(result, desk_data._CollectFailure) for result in results)


def test_cached_or_failure_slow_key_does_not_block_unrelated_key() -> None:
    slow_started = threading.Event()
    release_slow = threading.Event()
    slow_key = "test:slow-direction-ai"
    fast_key = next(
        f"test:fast-axis:{i}" for i in range(100)
        if desk_data._cache_key_lock(f"test:fast-axis:{i}") is not desk_data._cache_key_lock(slow_key)
    )

    def slow():
        slow_started.set()
        assert release_slow.wait(timeout=2.0)
        return "slow"

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(desk_data._cached_or_failure, slow_key, slow, ttl=300.0)
        assert slow_started.wait(timeout=1.0)
        started = time.monotonic()
        fast = desk_data._cached_or_failure(fast_key, lambda: "fast", ttl=300.0)
        elapsed = time.monotonic() - started
        release_slow.set()
        assert future.result(timeout=2.0) == "slow"

    assert fast == "fast"
    assert elapsed < 0.2


# ── ⑦ 방향 증거 계약: 중복표·stale·LLM 재판정 금지 ──


def _structural_levels(*, up_room=2.0, down_room=0.5):
    return {
        "resistances": [{"structural": True, "distance_pct": up_room, "price": 102.0}],
        "supports": [{"structural": True, "distance_pct": -down_room, "price": 99.5}],
    }


def test_direction_evidence_collapses_nested_flow_windows_into_one_group() -> None:
    result = desk_data._direction_read(
        {"15m": 50.0, "1h": 55.0, "4h": 60.0},
        [{"tf": "1h", "delta_ratio": 0.08}, {"tf": "4h", "delta_ratio": 0.09}],
        _structural_levels(),
        {"side": "숏", "strategy": "contrary-plan"},
        "추세",
        0.001,
        observation_age_min=5.0,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
    )

    assert result["decision"] == "LONG_BIAS"
    assert result["evidence_balance"] == 1.5
    assert result["decisive_group_count"] == 2
    assert [g["id"] for g in result["groups"]].count("flow") == 1
    assert result["plan_context"].startswith("봇 유력 도면 숏")
    assert result["short_score"] == 0.0  # 봇 의견과 funding sign은 독립 방향표가 아니다
    assert result["calibration"]["reliability"] is None


def test_direction_evidence_abstains_and_excludes_stale_snapshot() -> None:
    result = desk_data._direction_read(
        {"15m": 20.0, "1h": 20.0, "4h": 20.0},
        [{"tf": "1h", "delta_ratio": 0.08}, {"tf": "4h", "delta_ratio": 0.09}],
        _structural_levels(),
        None,
        "전환 구간",
        0.000056,
        observation_age_min=583.0,
        funding_age_min=583.0,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
    )

    assert result["decision"] == "ABSTAIN"
    assert result["verdict"] == "판독 보류"
    assert result["evidence_balance"] == 0.0
    assert result["decisive_group_count"] == 0
    assert result["missing_or_stale"]
    flow = next(g for g in result["groups"] if g["id"] == "flow")
    funding = next(g for g in result["groups"] if g["id"] == "crowding")
    assert flow["quality"] == "unusable"
    assert "현재 공개 관측을 확인하지 못함" in flow["text"]
    assert any("과거 봇 스냅샷 583.0분 전" in row for row in result["missing_or_stale"])
    assert funding["quality"] == "unusable"
    assert "583.0분 전 과거 관측" in funding["text"]
    assert any("현재 확정봉 레짐" in reason for reason in result["abstain_reasons"])


def test_direction_evidence_abstains_when_regime_or_quality_is_unproven() -> None:
    kwargs = dict(
        momentum={"1h": 50.0},
        bar_flow=[{"tf": "1h", "delta_ratio": 0.08}, {"tf": "4h", "delta_ratio": 0.09}],
        levels=_structural_levels(),
        plan=None,
        funding_rate=0.0,
        observation_age_min=5.0,
    )
    unknown_regime = desk_data._direction_read(
        regime=None,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
        **kwargs,
    )
    degraded = desk_data._direction_read(
        regime="추세",
        observation_quality={"data_health": "partial", "level_book_quality": "degraded"},
        **kwargs,
    )

    assert unknown_regime["decision"] == "ABSTAIN"
    assert unknown_regime["evidence_balance"] == 1.5  # 관측 균형과 최종 판정은 별개
    assert degraded["decision"] == "ABSTAIN"
    assert degraded["evidence_balance"] == 1.0  # degraded 구조만 제외, flow까지 오염시키지 않음


def test_direction_observation_age_rejects_future_nan_and_infinity() -> None:
    assert desk_data._direction_observation_age_min(1_000.0, now=1_060.0) == 1.0
    assert desk_data._direction_observation_age_min(1_061.0, now=1_060.0) is None
    assert desk_data._direction_observation_age_min(float("nan"), now=1_060.0) is None
    assert desk_data._direction_observation_age_min(float("inf"), now=1_060.0) is None


def test_live_kline_keeps_taker_clock_and_forming_progress(monkeypatch) -> None:
    monkeypatch.setattr(desk_data.time, "time", lambda: 1_800.0)
    monkeypatch.setattr(
        desk_data,
        "_get_json",
        lambda _url: [[0, "100", "102", "99", "101", "10", 3_599_999,
                       "1000", 20, "6", "600", "0"]],
    )

    row = desk_data._klines("BTCUSDT", "1h")[0]

    assert row["taker_buy"] == 6.0
    assert row["quote_volume"] == 1000.0
    assert row["trade_count"] == 20
    assert row["taker_buy_quote"] == 600.0
    assert row["is_closed"] is False
    assert row["progress"] == pytest.approx(0.5)
    assert row["fetched_at"] == 1_800.0

    monkeypatch.setattr(
        desk_data,
        "_get_json",
        lambda _url: [[0, "100", "102", "99", "101", "10", 3_599_999,
                       "1000", 20, "11", "1100", "0"]],
    )
    assert desk_data._klines("BTCUSDT", "1h")[0]["taker_buy"] is None


def test_live_and_closed_klines_reject_duplicate_or_bad_cadence(monkeypatch) -> None:
    row = [0, "100", "102", "99", "101", "10", 179_999,
           "1000", 20, "6", "600", "0"]
    monkeypatch.setattr(desk_data, "_get_json", lambda *_args, **_kwargs: [row, row])
    with pytest.raises(ValueError, match="kline OHLCV/time invariant"):
        desk_data._klines("BTCUSDT", "3m")

    gap_row = [360_000, "100", "102", "99", "101", "10", 539_999,
               "1000", 20, "6", "600", "0"]
    monkeypatch.setattr(desk_data, "_get_json", lambda *_args, **_kwargs: [row, gap_row])
    with pytest.raises(ValueError, match="kline OHLCV/time invariant"):
        desk_data._klines("BTCUSDT", "3m")

    bad_duration = [0, "100", "102", "99", "101", "10", 3_000,
                    "1000", 20, "6", "600", "0"]
    monkeypatch.setattr(desk_data, "_get_json", lambda *_args, **_kwargs: [bad_duration])
    with pytest.raises(ValueError, match="closed 1h kline"):
        desk_data._closed_klines("BTCUSDT", "1h", 1, with_taker=True)


def test_live_direction_windows_show_progress_and_closed_reference() -> None:
    def rows(tf_minutes: int):
        duration = tf_minutes * 60_000
        out = []
        for i in range(20):
            forming = i == 19
            out.append({
                "t": i * duration,
                "close_ms": (i + 1) * duration - 1,
                "o": 100.0 + i,
                "h": 102.0 + i,
                "l": 99.0 + i,
                "c": 101.0 + i,
                "v": 100.0,
                "taker_buy": 60.0,
                "is_closed": not forming,
                "progress": 0.5 if forming else 1.0,
                "fetched_at": 10_000.0,
            })
        return out

    momentum, meta, flow = desk_data._direction_inputs_from_klines(
        {"15m": rows(15), "1h": rows(60), "4h": rows(240)},
        now=10_001.0,
    )

    assert set(momentum) == {"15m", "1h", "4h"}
    assert meta["1h"]["state"] == "forming"
    assert meta["1h"]["elapsed_min"] == 30.0
    one_hour = next(row for row in flow if row["tf"] == "1h")
    assert one_hour["delta_ratio"] == pytest.approx(0.2)
    assert one_hour["last_closed"]["delta_ratio"] == pytest.approx(0.2)
    assert one_hour["last_closed"]["window_end_ms"] < one_hour["window_start_ms"]


def test_latest_closed_bar_uses_previous_closed_reference() -> None:
    rows = [
        {"t": i * 3_600_000, "close_ms": (i + 1) * 3_600_000 - 1,
         "o": 100.0, "h": 102.0, "l": 99.0, "c": 101.0, "v": 100.0,
         "taker_buy": 50.0 + i, "is_closed": True, "progress": 1.0,
         "fetched_at": 20_000.0}
        for i in range(3)
    ]
    _momentum, _meta, flow = desk_data._direction_inputs_from_klines(
        {"1h": rows}, now=20_001.0
    )
    one_hour = flow[0]
    assert one_hour["window_start_ms"] == rows[-1]["t"]
    assert one_hour["last_closed"]["window_start_ms"] == rows[-2]["t"]


def test_empty_or_future_live_flow_is_unusable_not_measured_neutral() -> None:
    empty = desk_data._direction_read(
        {}, [], _structural_levels(), None, "추세", None,
        observation_age_min=1.0,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
        regime_meta={"quality": "current", "text": "현재 확정봉"},
    )
    assert next(group for group in empty["groups"] if group["id"] == "flow")["quality"] == "unusable"

    row = {"t": 0, "close_ms": 3_599_999, "o": 100.0, "h": 102.0, "l": 99.0,
           "c": 101.0, "v": 100.0, "taker_buy": 60.0, "is_closed": False,
           "progress": 0.5, "fetched_at": 2_000.0}
    _momentum, meta, flow = desk_data._direction_inputs_from_klines({"1h": [row]}, now=1_000.0)
    assert meta["1h"]["age_s"] is None
    future = desk_data._direction_read(
        {}, flow, {}, None, "추세", None,
        momentum_meta=meta,
        regime_meta={"quality": "current", "text": "현재 확정봉"},
    )
    assert next(group for group in future["groups"] if group["id"] == "flow")["quality"] == "unusable"

    old_closed = {**row, "is_closed": True, "progress": 1.0, "fetched_at": 199_999.0}
    _momentum, old_meta, old_flow = desk_data._direction_inputs_from_klines(
        {"1h": [old_closed]}, now=200_000.0
    )
    assert old_meta["1h"]["age_s"] == 1.0
    assert old_meta["1h"]["event_clock_valid"] is False
    stale_event = desk_data._direction_read(
        {}, old_flow, {}, None, "추세", None,
        momentum_meta=old_meta,
        regime_meta={"quality": "current", "text": "현재 확정봉"},
    )
    assert next(group for group in stale_event["groups"] if group["id"] == "flow")["quality"] == "unusable"

    old_15m = [
        {"t": i * 900_000, "close_ms": (i + 1) * 900_000 - 1,
         "o": 100.0 + i, "h": 102.0 + i, "l": 99.0 + i, "c": 101.0 + i,
         "v": 100.0, "taker_buy": 50.0, "is_closed": True, "progress": 1.0,
         "fetched_at": 199_999.0}
        for i in range(20)
    ]
    old_momentum, old_rsi_meta, _flow = desk_data._direction_inputs_from_klines(
        {"15m": old_15m}, now=200_000.0
    )
    stale_rsi = desk_data._direction_read(
        old_momentum, [], {}, None, "추세", None,
        momentum_meta=old_rsi_meta,
        regime_meta={"quality": "current", "text": "현재 확정봉"},
    )
    rsi_group = next(group for group in stale_rsi["groups"] if group["id"] == "momentum")
    assert rsi_group["quality"] == "unusable"
    assert "15m 확정봉 시각/수집상태 불일치" in rsi_group["text"]
    assert "충족/차단을 판정하지 않음" in rsi_group["text"]


def test_live_regime_bad_ohlc_and_future_clock_fail_soft() -> None:
    bad = {"t": 0, "close_ms": 999, "o": 100.0, "h": 99.0, "l": 98.0,
           "c": 101.0, "v": 1.0, "taker_buy": 0.5, "is_closed": True,
           "fetched_at": 1.0}
    assert desk_data._direction_live_regime([bad], now=2.0)["quality"] == "error"

    future = {**bad, "h": 102.0, "close_ms": 5_000}
    assert desk_data._direction_live_regime([future], now=2.0)["quality"] == "error"


def test_early_forming_flow_is_preview_not_decisive() -> None:
    meta = {
        tf: {"state": "forming", "progress_pct": 1.0, "elapsed_min": mins * 0.01,
             "target_min": mins, "age_s": 1.0, "event_clock_valid": True, "previous": 55.0,
             "closed_value": 55.0, "previous_closed": 54.0}
        for tf, mins in (("15m", 15), ("1h", 60), ("4h", 240))
    }
    flow = [
        {"tf": tf, "delta_ratio": 0.08, "price_return": 0.000001,
         **meta[tf], "last_closed": {}}
        for tf in ("1h", "4h")
    ]
    result = desk_data._direction_read(
        {"15m": 55.0, "1h": 55.0, "4h": 55.0}, flow, _structural_levels(),
        None, "추세", 0.0,
        observation_age_min=1.0, funding_age_min=0.0,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
        momentum_meta=meta, regime_meta={"quality": "current", "text": "현재 확정봉"},
    )
    flow_group = next(group for group in result["groups"] if group["id"] == "flow")
    assert flow_group["side"] == "롱"
    assert flow_group["quality"] == "provisional"
    assert flow_group["contribution"] == 0.0
    assert "판독 합산 안 함" in flow_group["text"]
    assert result["decision"] == "ABSTAIN"


def test_stale_bot_snapshot_does_not_poison_fresh_public_flow_and_rsi() -> None:
    meta = {
        tf: {"state": "forming", "progress_pct": 50.0, "elapsed_min": mins / 2,
             "target_min": mins, "age_s": 1.0, "event_clock_valid": True, "previous": 54.0,
             "closed_value": 58.0, "previous_closed": 48.0}
        for tf, mins in (("15m", 15), ("1h", 60), ("4h", 240))
    }
    flow = [
        {"tf": "1h", "delta_ratio": 0.08, "price_return": 0.003,
         **meta["1h"], "last_closed": {}},
        {"tf": "4h", "delta_ratio": 0.09, "price_return": 0.007,
         **meta["4h"], "last_closed": {}},
    ]
    result = desk_data._direction_read(
        {"15m": 54.0, "1h": 58.0, "4h": 61.0},
        flow,
        _structural_levels(),
        None,
        "추세",
        0.00004,
        observation_age_min=700.0,
        funding_age_min=0.1,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
        momentum_meta=meta,
        regime_meta={"quality": "current", "text": "확정 1h봉 ADX+Hurst"},
    )

    flow_group = next(group for group in result["groups"] if group["id"] == "flow")
    rsi_group = next(group for group in result["groups"] if group["id"] == "momentum")
    structure = next(group for group in result["groups"] if group["id"] == "structure")
    assert flow_group["quality"] == "provisional"
    assert "측정 진행 30/60분 (50%)" in flow_group["text"]
    assert rsi_group["side"] == "중립"
    assert rsi_group["role"] == "modifier"
    assert rsi_group["contribution"] == 0.0
    assert "RF1=Keltner 재진입+RSI 50 교차" in rsi_group["text"]
    assert "L4: 3m 확정봉 시각/수집상태 불일치" in rsi_group["text"]
    assert "충족/차단을 판정하지 않음" in rsi_group["text"]
    assert structure["quality"] == "unusable"
    assert result["evidence_balance"] == 0.0  # forming preview는 확정 근거처럼 합산하지 않음
    assert any("과거 봇 스냅샷 700.0분 전" in row for row in result["missing_or_stale"])


def test_observe_extras_wires_public_live_inputs_not_old_reader_funding(monkeypatch) -> None:
    desk_data._CACHE.clear()
    meta = {
        tf: {"state": "forming", "progress_pct": 50.0, "elapsed_min": mins / 2,
             "target_min": mins, "age_s": 1.0, "event_clock_valid": True, "previous": 50.0,
             "closed_value": 50.0, "previous_closed": 50.0}
        for tf, mins in (("15m", 15), ("1h", 60), ("4h", 240))
    }
    flow = [
        {"tf": "1h", "delta_ratio": 0.08, "price_return": 0.002,
         **meta["1h"], "last_closed": {}},
        {"tf": "4h", "delta_ratio": 0.09, "price_return": 0.004,
         **meta["4h"], "last_closed": {}},
    ]
    monkeypatch.setattr(desk_data, "_klines", lambda _symbol, _tf: [{"c": 100.0}])
    monkeypatch.setattr(
        desk_data, "_direction_inputs_from_klines",
        lambda _rows: ({"15m": 50.0, "1h": 55.0, "4h": 60.0}, meta, flow),
    )
    monkeypatch.setattr(
        desk_data, "_direction_live_regime",
        lambda _rows: {"label": "추세", "quality": "current", "text": "현재 확정봉"},
    )
    monkeypatch.setattr(
        desk_data, "_live_market_snapshot",
        lambda _symbol: {"last": 100.0, "funding_rate": 0.001, "observed_at": time.time()},
    )
    monkeypatch.setattr(desk_data, "_fill_markers", lambda _symbol: [])
    monkeypatch.setattr(desk_data, "_historical_daily_window", lambda _symbol: ())
    monkeypatch.setattr(desk_data, "_active_plans_from_store", lambda: {})
    monkeypatch.setattr(desk_data, "direction_panel", lambda _symbol: {"available": False})
    monkeypatch.setattr(
        desk_data, "_latest_snapshot",
        lambda _symbol: {"observed_at": time.time() - 3600, "levels_json": "{}",
                         "regime": "range", "data_health": "healthy",
                         "level_book_quality": "valid", "mark_price": 99.0},
    )

    class Reader:
        def v3_status(self):
            return {"observations": {"symbols": [{"symbol": "BTCUSDT", "age_min": 1.0,
                                                    "funding_rate": -0.123}]}}

    result = desk_data.observe_extras("BTCUSDT", Reader())
    crowding = next(group for group in result["direction"]["groups"] if group["id"] == "crowding")
    assert "+0.1000%" in crowding["text"]
    assert "-12.3000%" not in crowding["text"]
    assert result["direction"]["regime"] == "추세"
    assert result["direction"]["bot_regime_context"] == "횡보"
    # 차트 평면도 같은 payload 로 도달한다 — 빗각·표시 시각 기준이 조용히 빠지지 않게 잠근다.
    assert isinstance(result["drawings"], list) and result["drawings_reason"] is None
    # U9-b1: the cutoff also carries the candle-store provenance (source / stored_bars / revision digest /
    # store_received_at / forming_bar / reason). The three display coordinates must never disappear.
    assert {"tf", "fetched_at", "last_closed_close_ms"} <= set(result["chart_cutoff"])
    assert result["chart_cutoff"]["tf"] == result["chart_tf"]
    assert all(set(row) <= {"t", "o", "h", "l", "c", "v"} for row in result["candles"])


def test_live_structure_reuses_closed_level_book_and_current_mark() -> None:
    """Desk live plane uses public closed candles; stale bot rows are not an input."""
    now_s = time.time()
    rows_by_tf = {}
    intervals = {"3m": 180_000, "5m": 300_000, "15m": 900_000,
                 "1h": 3_600_000, "4h": 14_400_000}
    for tf, interval_ms in intervals.items():
        end_open = int(now_s * 1000 // interval_ms) * interval_ms - interval_ms
        rows = []
        for index in range(120):
            open_ms = end_open - (119 - index) * interval_ms
            wave = ((index % 20) - 10) / 5.0
            close = 100.0 + wave
            rows.append({
                "t": open_ms, "close_ms": open_ms + interval_ms - 1,
                "o": close - 0.2, "h": close + 1.0, "l": close - 1.0,
                "c": close, "v": 1000.0 if index % 20 in (2, 17) else 100.0,
                "quote_volume": None, "trade_count": 10, "taker_buy": 50.0,
                "taker_buy_quote": None, "is_closed": True, "progress": 1.0,
                "fetched_at": now_s,
            })
        rows_by_tf[tf] = rows

    result = desk_data._build_live_structure(
        "BTCUSDT", rows_by_tf,
        {"mark": 100.0, "last": 100.0, "high": 108.0, "low": 92.0,
         "source_time_ms": int(now_s * 1000)},
    )

    assert result["schema"] == "desk_live_structure.v1"
    assert result["available"] is True and result["observational_only"] is True
    assert result["quality"] == "current"
    assert all(row["price"] < 100.0 for row in result["levels"]["supports"])
    assert all(row["price"] > 100.0 for row in result["levels"]["resistances"])
    assert all(row["low"] <= row["price"] <= row["high"]
               for key in ("supports", "resistances", "nodes")
               for row in result["levels"][key])
    assert {row["kind"] for row in result["references"]} >= {"24h_low", "24h_high"}


def _daily_candles_with_repeated_overhead(*, days: int = 48, start=None):
    """Two confirmed daily pivot touches at 110 above a 105 mark."""
    from auto_trade.market_data.models import CandleBar

    start = start or datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(days):
        high = 110.0 if index in (10, 30) else 101.0
        rows.append(CandleBar(
            open_time=start + timedelta(days=index),
            close_time=start + timedelta(days=index + 1),
            open=100.0, high=high, low=99.0, close=100.0, volume=1000.0,
        ))
    return tuple(rows)


def test_historical_daily_structure_recovers_overhead_resistance_from_listing_history() -> None:
    candles = _daily_candles_with_repeated_overhead()

    history = desk_data._historical_daily_structure(
        candles, 105.0, now=candles[-1].close_time + timedelta(hours=12)
    )

    assert history["schema"] == "desk_historical_structure.v1"
    assert history["available"] is True
    assert history["coverage"] == "binance_usdm_listing_history"
    assert history["bar_count"] == len(candles)
    assert history["price_discovery"] is False
    assert any(row["timeframe"] == "1d" and row["touch_count"] == 2
               and row["price"] == pytest.approx(110.0)
               for row in history["resistances"])


def test_live_structure_merges_daily_history_without_widening_bot_levelbook_window() -> None:
    now_s = time.time()
    rows_by_tf = {}
    for tf, interval_ms in {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}.items():
        end_open = int(now_s * 1000 // interval_ms) * interval_ms - interval_ms
        rows_by_tf[tf] = [{
            "t": end_open - (47 - index) * interval_ms,
            "close_ms": end_open - (47 - index) * interval_ms + interval_ms - 1,
            "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0, "v": 1000.0,
            "quote_volume": None, "trade_count": 10, "taker_buy": 500.0,
            "taker_buy_quote": None, "is_closed": True, "progress": 1.0,
            "fetched_at": now_s,
        } for index in range(48)]

    result = desk_data._build_live_structure(
        "BTCUSDT", rows_by_tf,
        {"mark": 105.0, "last": 105.0, "high": 106.0, "low": 98.0,
         "source_time_ms": int(now_s * 1000)},
        historical_candles=_daily_candles_with_repeated_overhead(
            start=datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            - timedelta(days=48)
        ),
    )

    assert result["history"]["available"] is True
    assert any("1d" in zone["timeframes"] for zone in result["zones"]["resistances"])
    assert any(row["timeframe"] == "1d" for row in result["levels"]["resistances"])


def test_history_above_all_traded_bars_is_price_discovery_not_fabricated_resistance() -> None:
    candles = _daily_candles_with_repeated_overhead()

    history = desk_data._historical_daily_structure(
        candles, 120.0, now=candles[-1].close_time + timedelta(hours=12)
    )

    assert history["price_discovery"] is True
    assert history["venue_listing_high"] == pytest.approx(110.0)
    assert history["resistances"] == []
    assert history["price_discovery_note"]


def test_incomplete_history_cannot_authorize_venue_price_discovery() -> None:
    candles = _daily_candles_with_repeated_overhead()

    history = desk_data._historical_daily_structure(
        candles, 120.0, now=candles[-1].close_time + timedelta(days=3)
    )

    assert history["available"] is False
    assert history["coverage"] == "incomplete"
    assert history.get("price_discovery") is not True
    assert history["resistances"] == []


def test_history_fetch_reuses_allowlisted_range_source_for_the_full_daily_contract() -> None:
    candles = _daily_candles_with_repeated_overhead()

    class Source:
        def __init__(self):
            self.call = None

        def klines_range(self, symbol, timeframe, start, end):
            self.call = (symbol, timeframe, start, end)
            return candles

    source = Source()
    end = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
    fetched = desk_data._fetch_historical_daily_candles(
        "BTCUSDT", now=end, source=source
    )

    symbol, timeframe, start, requested_end = source.call
    assert fetched == candles
    assert symbol == "BTCUSDT"
    assert timeframe.value == "1d"
    assert start == datetime(2019, 1, 1, tzinfo=timezone.utc)
    assert requested_end == end - timedelta(minutes=15)


def test_history_window_is_single_flight_cached_between_watch_polls(monkeypatch) -> None:
    candles = _daily_candles_with_repeated_overhead()
    calls = []
    monkeypatch.setattr(
        desk_data,
        "_fetch_historical_daily_candles",
        lambda symbol: calls.append(symbol) or candles,
    )

    first = desk_data._historical_daily_window("BTCUSDT")
    second = desk_data._historical_daily_window("BTCUSDT")

    assert first == second == candles
    assert calls == ["BTCUSDT"]


def test_live_structure_reaction_requires_closed_15m_confirmation() -> None:
    zones = {
        "micro_supports": [{"role": "support", "low": 99.4, "mid": 99.5, "high": 99.6,
                            "distance_pct": -1.0}],
        "micro_resistances": [],
        "supports": [{"role": "support", "low": 98.0, "mid": 98.5, "high": 99.0,
                      "distance_pct": -1.5}],
        "resistances": [{"role": "resistance", "low": 104.0, "mid": 104.5, "high": 105.0,
                         "distance_pct": 4.5}],
    }
    held = desk_data._live_structure_read(
        zones,
        {"15m": [
            {"is_closed": True, "c": 100.0, "l": 99.5, "h": 101.0},
            {"is_closed": True, "c": 100.5, "l": 98.5, "h": 101.0},
            {"is_closed": False, "c": 97.0, "l": 96.0, "h": 101.0},
        ]},
        100.5,
    )
    reclaim = desk_data._live_structure_read(
        zones,
        {"15m": [
            {"is_closed": True, "c": 97.5, "l": 97.0, "h": 98.0},
            {"is_closed": True, "c": 100.0, "l": 97.5, "h": 100.5},
        ]},
        100.0,
    )
    fake_bounce = desk_data._live_structure_read(
        zones,
        {"15m": [
            {"is_closed": True, "c": 99.0, "l": 98.8, "h": 99.2},
            {"is_closed": True, "c": 99.2, "l": 98.9, "h": 99.55},
            {"is_closed": False, "c": 100.2, "l": 99.0, "h": 100.4},
        ]},
        99.2,
    )

    assert held["code"] == "SUPPORT_REACTION"
    assert held["active_zone"]["low"] == 99.4
    assert held["confirmation_tf"] == "15m closed"
    assert reclaim["code"] == "RECLAIM_WAIT_RETEST"
    assert "리테스트" in reclaim["label"]
    assert reclaim["next_check"] and reclaim["invalidation"]
    assert fake_bounce["code"] == "FAKE_BOUNCE_RISK"
    assert "확정봉" in fake_bounce["next_check"]


def test_direction_ai_is_digest_keyed_and_forbidden_to_override_engine(monkeypatch) -> None:
    prompts = []
    monkeypatch.setattr(desk_data, "_ollama_generate_json",
                        lambda prompt, **_kwargs: prompts.append(prompt) or {"evidence_ids": []})
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    panel = {"axes": [{"label": "CVD", "value": "-1%", "read": "기록용", "lean": "neutral"}],
             "tally": {"long": 0, "short": 0, "neutral": 1}, "failures": []}
    base_direction = {"decision": "ABSTAIN", "verdict": "판독 보류",
                      "groups": [], "calibration": {"reliability": None}}

    first = desk_data.direction_ai("BTCUSDT", panel, {"direction": base_direction})
    second = desk_data.direction_ai("BTCUSDT", panel, {"direction": base_direction})
    changed = desk_data.direction_ai(
        "BTCUSDT", panel,
        {"direction": {**base_direction, "missing_or_stale": ["관측 낡음"]}},
    )

    assert first["input_digest"] == second["input_digest"]
    assert changed["input_digest"] != first["input_digest"]
    assert len(prompts) == 2  # 같은 증거는 캐시, 달라진 증거는 새 설명
    assert "관찰 근거의 중요도 선택기" in prompts[0]
    assert "direction/verdict/confidence/probability/주문 문장은 만들지 마라" in prompts[0]


def test_direction_ai_rejects_direction_override_and_does_not_cache_failures(monkeypatch) -> None:
    calls = {"n": 0}

    def adversarial(_prompt, **_kwargs):
        calls["n"] += 1
        return {"decision": "SHORT_BIAS", "confidence": 0.99,
                "text": "숏 근거 우세", "evidence_ids": ["not-an-evidence-id"]}

    monkeypatch.setattr(desk_data, "_ollama_generate_json", adversarial)
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    direction = {
        "decision": "ABSTAIN", "verdict": "판독 보류",
        "groups": [{"id": "flow", "label": "체결 수급", "quality": "unusable",
                    "contribution": 0.0, "text": "관측 낡음"}],
        "missing_or_stale": ["관측 낡음"], "invalidation": ["가격 반응 불일치"],
        "calibration": {"note": "검증 신뢰도 미산출"},
    }
    result = desk_data.direction_ai("BTCUSDT", {"axes": []}, {"direction": direction})

    assert result["text"].startswith("판독 보류 (ABSTAIN). 검증 신뢰도 미산출.")
    assert "숏 근거 우세" not in result["text"]
    assert result["grounding"] == "deterministic_fallback"
    assert calls["n"] == 1

    def failing(_prompt, **_kwargs):
        calls["n"] += 1
        raise RuntimeError("offline")

    desk_data._CACHE.clear()
    monkeypatch.setattr(desk_data, "_ollama_generate_json", failing)
    first = desk_data.direction_ai("ETHUSDT", {"axes": []}, {"direction": direction})
    second = desk_data.direction_ai("ETHUSDT", {"axes": []}, {"direction": direction})
    assert first["available"] is False and second["available"] is False
    assert calls["n"] == 3  # failure_ttl=0: retry가 이전 실패 캐시에 막히지 않는다


def test_direction_ai_digest_ignores_wall_clock_age_but_not_evidence_state(monkeypatch) -> None:
    calls = {"n": 0}

    def select(_prompt, **_kwargs):
        calls["n"] += 1
        return {"evidence_ids": ["flow"]}

    monkeypatch.setattr(desk_data, "_ollama_generate_json", select)
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    base = {
        "decision": "ABSTAIN", "verdict": "판독 보류",
        "groups": [{"id": "flow", "label": "체결 수급", "quality": "unusable",
                    "contribution": 0.0, "text": "500.0분 전 과거 관측: +8.3%"}],
        "abstain_reasons": ["핵심 관측이 낡음"], "invalidation": [],
        "calibration": {"note": "검증 신뢰도 미산출"},
    }
    first = desk_data.direction_ai(
        "BTCUSDT", {"axes": []},
        {"direction": {**base, "observation_age_min": 500.0,
                       "missing_or_stale": ["봇 관측 500.0분 전 — 허용 30분 초과"]}},
    )
    second = desk_data.direction_ai(
        "BTCUSDT", {"axes": []},
        {"direction": {**base,
                       "groups": [{**base["groups"][0],
                                   "text": "500.2분 전 과거 관측: +8.3%"}],
                       "observation_age_min": 500.2,
                       "missing_or_stale": ["봇 관측 500.2분 전 — 허용 30분 초과"]}},
    )

    assert first["input_digest"] == second["input_digest"]
    assert calls["n"] == 1


def test_direction_ai_v2_digest_ignores_live_age_only(monkeypatch) -> None:
    calls = {"n": 0}

    def select(_prompt, **_kwargs):
        calls["n"] += 1
        return {"evidence_ids": ["flow"]}

    monkeypatch.setattr(desk_data, "_ollama_generate_json", select)
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    base = {
        "schema": "direction_evidence.v2",
        "decision": "ABSTAIN", "verdict": "판독 보류",
        "groups": [{"id": "flow", "label": "체결 수급", "quality": "provisional",
                    "contribution": 1.0, "text": "1h 측정 진행 30/60분 · 관측 1.0초 전"}],
        "windows": [{"tf": "1h", "window_start_ms": 1, "window_end_ms": 2,
                     "progress_pct": 50.0, "age_s": 1.0, "event_age_s": 1_800.0,
                     "event_clock_valid": True, "observed_at": 100.0}],
        "regime_meta": {"quality": "current", "source_closed_at_ms": 2,
                        "basis_age_min": 10.0, "feed_age_s": 1.0,
                        "text": "확정 1h봉 ADX+Hurst · 봉 마감 10.0분 경과"},
        "calibration": {"note": "검증 신뢰도 미산출"},
    }
    first = desk_data.direction_ai("BNBUSDT", {"axes": []}, {"direction": {**base, "as_of": 100.0}})
    changed_age = {
        **base,
        "as_of": 101.0,
        "groups": [{**base["groups"][0], "text": "1h 측정 진행 30/60분 · 관측 2.0초 전"}],
        "windows": [{**base["windows"][0], "age_s": 2.0, "event_age_s": 1_801.0,
                     "observed_at": 160.0}],
        "regime_meta": {**base["regime_meta"], "basis_age_min": 10.1, "feed_age_s": 2.0,
                        "text": "확정 1h봉 ADX+Hurst · 봉 마감 10.1분 경과"},
    }
    second = desk_data.direction_ai("BNBUSDT", {"axes": []}, {"direction": changed_age})

    assert first["input_digest"] == second["input_digest"]
    assert calls["n"] == 1


def test_direction_ai_digest_ignores_axis_receive_clock_only(monkeypatch) -> None:
    calls = {"n": 0}

    def select(_prompt, **_kwargs):
        calls["n"] += 1
        return {"evidence_ids": []}

    monkeypatch.setattr(desk_data, "_ollama_generate_json", select)
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    direction = {
        "decision": "ABSTAIN", "verdict": "판독 보류", "groups": [],
        "calibration": {"note": "검증 신뢰도 미산출"},
    }
    axis = {
        "axis_id": "dvol:0", "label": "DVOL", "value": "50", "read": "변동성",
        "lean": "neutral", "source": "Deribit", "endpoint": "/public/index",
        "event_time": None, "received_at": 100.0, "window_start": None,
        "window_end": None, "status": "point", "quality": "received_only",
        "quality_reason": "원천 event timestamp 미제공", "role": "volatility",
    }

    first = desk_data.direction_ai("XRPUSDT", {"axes": [axis]}, {"direction": direction})
    second = desk_data.direction_ai(
        "XRPUSDT", {"axes": [{**axis, "received_at": 101.0}]}, {"direction": direction}
    )

    assert first["input_digest"] == second["input_digest"]
    assert calls["n"] == 1


def test_direction_ai_cannot_select_context_only_group_as_direction_evidence(monkeypatch) -> None:
    monkeypatch.setattr(
        desk_data,
        "_ollama_generate_json",
        lambda *_args, **_kwargs: {"evidence_ids": ["momentum", "flow"]},
    )
    monkeypatch.setattr(desk_data, "ollama_model", lambda: "local-test")
    direction = {
        "decision": "ABSTAIN",
        "verdict": "판독 보류",
        "groups": [
            {"id": "momentum", "label": "RSI 맥락", "quality": "context",
             "contribution": 0.0, "text": "방향표 아님"},
            {"id": "flow", "label": "체결 수급", "quality": "unusable",
             "contribution": 0.0, "text": "과거 관측"},
        ],
        "calibration": {"note": "검증 신뢰도 미산출"},
    }

    result = desk_data.direction_ai("BTCUSDT", {"axes": []}, {"direction": direction})

    assert result["selected_evidence_ids"] == ["flow"]
    assert "RSI 맥락" not in result["text"]


def test_watch_ai_payload_cache_rehydrates_rebuilt_dom() -> None:
    import scripts.ops.crypto_desk as crypto_desk
    html = crypto_desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    assert "const watchAiState = new Map()" in html
    assert "renderWatchAi(cached.payload)" in html
    assert "WATCH_AI_RECHECK_MS = 10000" in html
    assert "cached.lastChecked = Date.now()" in html
    assert ">다시 확인</button>" in html
    assert "if (aiFetchedFor === curSym) return" not in html
    assert "esc(j.text || '').replace" in html  # LLM 문장을 HTML로 직접 주입하지 않는다
    assert "진행봉 preview · 확정봉 병기" in html
    assert "진행봉은 preview이며 방향 점수에 확정 근거처럼 합산하지 않습니다." in html
    assert "isNum(m.elapsed_min) && isNum(m.target_min) && isNum(m.progress_pct)" in html
    assert "` · 측정 진행 ${MISSING_DISPLAY}`" in html
    assert "봇 마지막 저장본" in html
    assert "현재 레벨로 사용하지 않음" in html
    assert "axisQ = { current: '현재', received_only: '수신시각만'" in html
    assert "미래 ${Math.abs(n).toFixed(0)}초" in html
    assert "창 ${at(x.window_start)}~${at(x.window_end)}" in html
    assert "Number.isFinite(livePrice) && livePrice > 0" in html
    assert "live.funding_rate != null && Number.isFinite" in html
    assert "live.open_interest != null" in html
    assert "planReferencePrice != null" in html
    assert "/ live.last" not in html


def test_active_low_timeframes_are_exposed_and_m3_rsi_is_not_strategy_verdict() -> None:
    duration = 180_000
    rows = [
        {"t": i * duration, "close_ms": (i + 1) * duration - 1,
         "o": 100.0 + i, "h": 102.0 + i, "l": 99.0 + i, "c": 101.0 + i,
         "v": 100.0, "taker_buy": 55.0, "is_closed": i < 29,
         "progress": 0.5 if i == 29 else 1.0, "fetched_at": 5_310.0}
        for i in range(30)
    ]
    momentum, meta, flow = desk_data._direction_inputs_from_klines(
        {"3m": rows}, now=5_310.0
    )

    assert "3m" in momentum
    assert meta["3m"]["state"] == "forming"
    assert meta["3m"]["target_min"] == 3
    assert meta["3m"]["closed_value"] is not None
    assert flow == []  # M3은 L4 원자료이며 1h/4h 방향 flow 표로 승격하지 않는다.

    result = desk_data._direction_read(
        momentum, [], {}, None, "횡보", None,
        momentum_meta=meta,
        regime_meta={"quality": "current", "text": "확정 1h봉"},
    )
    text = next(g for g in result["groups"] if g["id"] == "momentum")["text"]
    assert "L4: 3m 확정 RSI+동결 Bollinger envelope" in text
    assert "충족/차단을 판정하지 않음" in text

    import scripts.ops.crypto_desk as crypto_desk
    html = crypto_desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    for token in ("'1m': '1분'", "'3m': '3분'", "'5m': '5분'", "'3m': '3'"):
        assert token in html


def test_observation_catalog_keeps_missing_rows_and_source_clocks() -> None:
    rows = {"3m": [{"fetched_at": 1000.0}]}
    meta = {"3m": {"state": "forming", "progress_pct": 50.0, "age_s": 1.0,
                    "event_clock_valid": True, "window_start_ms": 900_000,
                    "window_end_ms": 1_079_999}}
    live = {"sources": [{"id": "open_interest", "label": "현재 미결제약정",
                          "source": "Binance USD-M", "endpoint": "/fapi/v1/openInterest",
                          "event_time": 999.0, "received_at": 1000.0, "status": "point",
                          "quality": "current", "role": "leverage"}]}
    panel = {"axes": [{"axis_id": "dvol:0", "label": "DVOL", "source": "Deribit",
                       "endpoint": "public/get_index_price", "event_time": None,
                       "received_at": 1000.0, "status": "point", "quality": "received_only",
                       "quality_reason": "원천 event timestamp 미제공", "role": "volatility"}],
             "collectors": [{"id": "iv_spread", "label": "IV", "source": "Deribit",
                              "endpoint": "book", "quality": "missing",
                              "reason": "usable row 없음", "role": "options"}]}

    catalog = desk_data._observation_catalog(rows, meta, live, panel, None, now=1001.0)

    by_id = {item["id"]: item for item in catalog["items"]}
    assert by_id["kline:3m"]["quality"] == "provisional"
    assert by_id["kline:1m"]["quality"] == "unusable"
    assert by_id["open_interest"]["event_age_s"] == 2.0
    assert by_id["axis:dvol:0"]["quality"] == "received_only"
    assert by_id["collector:iv_spread"]["quality_reason"] == "usable row 없음"
    assert by_id["ticker_24h"]["quality"] == "missing"
    assert by_id["bot:coherent_snapshot"]["quality"] == "missing"

    degraded = desk_data._observation_catalog(
        rows, meta, live, panel,
        {"observed_at": 1000.0, "captured_at": 1000.0,
         "data_health": "partial", "level_book_quality": "degraded"},
        now=1001.0,
    )
    degraded_bot = next(x for x in degraded["items"] if x["id"] == "bot:coherent_snapshot")
    assert degraded_bot["quality"] == "unusable"


def test_saved_flow_range_vol_and_trend_keep_coverage_and_null_semantics() -> None:
    flow = desk_data._bar_flow_kr(
        '{"3m":{"lookback":14,"delta_z_baseline_bars":20,"window_bars":31,'
        '"delta_ratio":0.1,"delta_z":null,"cvd_slope":0.2,"divergence":null}}'
    )[0]
    vol = desk_data._range_vol_kr(
        '{"3m":{"gk_vol":0.01,"rs_vol":0.02,"gk_pct":null,"samples":14,'
        '"baseline_bars":16,"window_bars":31}}'
    )[0]
    trend = desk_data._trend_kr(
        '{"3m":{"ema":{"20":100.0},"slope_lookback":20,'
        '"slope_atr_per_bar":null,"window_bars":31}}'
    )[0]

    assert (flow["baseline_bars"], flow["window_bars"], flow["delta_z"]) == (20, 31, None)
    assert (vol["samples"], vol["baseline_bars"], vol["gk_pct"]) == (14, 16, None)
    assert trend["ema"] == {"20": 100.0}
    assert trend["slope_atr_per_bar"] is None
    assert desk_data._range_vol_kr("not-json") == []

    import scripts.ops.crypto_desk as crypto_desk
    html = crypto_desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    assert 'id="side-facts"' in html
    assert "저장 파생 팩트" in html
    assert "표본/기준/창" in html


def test_oi_quadrant_uses_public_event_window_not_bot_database(monkeypatch) -> None:
    base = 1_000_000.0
    points = [
        {"timestamp": int((base + i * 300.0) * 1000),
         "sumOpenInterest": str(100.0 + i)}
        for i in range(13)
    ]
    prices = [
        {"t": int((base + (i - 1) * 300.0) * 1000),
         "close_ms": int((base + i * 300.0) * 1000 - 1),
         "o": 100.0 + i, "h": 102.0 + i, "l": 99.0 + i,
         "c": 101.0 + i, "v": 1.0}
        for i in range(13)
    ]
    monkeypatch.setattr(desk_data, "_get_json", lambda _url: points)
    monkeypatch.setattr(desk_data, "_closed_klines", lambda *_args, **_kwargs: prices)
    monkeypatch.setattr(desk_data.time, "time", lambda: base + 12 * 300.0 + 60.0)

    axis = desk_data._oi_quadrant_axis("BTCUSDT")[0]

    assert axis["status"] == "closed"
    assert axis["window_end"] - axis["window_start"] == 3600.0
    assert axis["event_time"] == base + 3600.0
    assert "(60분)" in axis["value"]

    points[5]["sumOpenInterest"] = "nan"
    with pytest.raises(ValueError, match="non-finite"):
        desk_data._oi_quadrant_axis("BTCUSDT")
    points[5]["sumOpenInterest"] = "105"
    points[5]["timestamp"] = points[4]["timestamp"]
    with pytest.raises(ValueError, match="contiguous 5m"):
        desk_data._oi_quadrant_axis("BTCUSDT")


@pytest.mark.parametrize("lag_buckets", [1, 2])
def test_oi_joint_window_matches_fresh_delayed_release_not_newer_price(monkeypatch, lag_buckets):
    base = 1_000_000.0
    points = [{"timestamp": int((base + i * 300) * 1000), "sumOpenInterest": str(100 + i)}
              for i in range(13)]
    # The newest prices reverse, but belong AFTER the OI observation window.
    prices = [{"close_ms": int((base + i * 300) * 1000 - 1),
               "c": 100 + i if i <= 12 else 50} for i in range(13 + lag_buckets)]
    calls = []
    monkeypatch.setattr(desk_data, "_get_json", lambda _url: points)
    monkeypatch.setattr(desk_data, "_closed_klines",
        lambda symbol, interval, limit: calls.append((symbol, interval, limit)) or prices)
    monkeypatch.setattr(desk_data.time, "time", lambda: base + (12 + lag_buckets) * 300)
    axis = desk_data._oi_quadrant_axis("ETHUSDT")[0]
    assert axis["lean"] == "long"
    assert "가격 +12.00%" in axis["value"]
    assert axis["event_time"] == base + 3600
    assert calls == [("ETHUSDT", "5m", 16)]
    prices.pop(5)
    with pytest.raises(ValueError, match="window unavailable|missing or ambiguous"):
        desk_data._oi_quadrant_axis("ETHUSDT")


def test_iv_spread_enforces_documented_7_to_45_day_expiry(monkeypatch) -> None:
    now = datetime(2026, 8, 9, tzinfo=timezone.utc).timestamp()
    rows = [
        {"instrument_name": "BTC-30AUG26-90-P", "mark_iv": 60.0, "underlying_price": 100.0},
        {"instrument_name": "BTC-30AUG26-110-C", "mark_iv": 50.0, "underlying_price": 100.0},
        # 1일물은 moneyness가 맞아도 계약 범위 밖이라 평균에 섞이면 안 된다.
        {"instrument_name": "BTC-10AUG26-90-P", "mark_iv": 200.0, "underlying_price": 100.0},
        {"instrument_name": "BTC-10AUG26-110-C", "mark_iv": 1.0, "underlying_price": 100.0},
    ]
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(desk_data, "_get_json", lambda _url, **_kwargs: {"result": rows})

    axis = desk_data._iv_spread_axis("BTCUSDT")[0]

    assert axis["raw"] == pytest.approx(10.0)
    assert axis["value"] == "+10.0%p"

    rows[0]["mark_iv"] = "nan"
    assert desk_data._iv_spread_axis("BTCUSDT") == []


def test_live_market_unusable_source_does_not_feed_values_or_level_rebase(monkeypatch) -> None:
    now = 2_000.0
    monkeypatch.setattr(desk_data.time, "time", lambda: now)

    def payload(url):
        if "ticker/24hr" in url:
            return {"lastPrice": "200", "priceChangePercent": "1", "highPrice": "210",
                    "lowPrice": "190", "quoteVolume": "1000", "closeTime": 1_000_000}
        if "premiumIndex" in url:
            return {"markPrice": "201", "indexPrice": "200", "lastFundingRate": "0.001",
                    "nextFundingTime": 3_000_000, "time": 1_000_000}
        return {"openInterest": "500", "time": 1_000_000}

    monkeypatch.setattr(desk_data, "_get_json", payload)
    live = desk_data._live_market_snapshot("BTCUSDT")

    assert live["last"] is None
    assert live["mark"] is None
    assert live["funding_rate"] is None
    assert live["open_interest"] is None
    assert {x["quality"] for x in live["sources"]} == {"unusable"}


def test_direction_feed_migrates_and_persists_provenance(tmp_path, monkeypatch) -> None:
    db = tmp_path / "direction.sqlite3"
    monkeypatch.setattr(desk_data, "_DIRECTION_FEED_DB", db)
    axis = desk_data._axis(
        "test", "1", "fact", raw=1.0, event_time=100.0,
        window_start=40.0, window_end=100.0, status="closed",
    )
    axis.update({"axis_id": "test:0", "schema_version": 1, "source": "unit",
                 "endpoint": "/public", "role": "context"})

    assert desk_data.record_direction_feed("BTCUSDT", {"axes": [axis]}) == 1
    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(direction_axes)")}
        row = conn.execute(
            "SELECT event_time, window_start, window_end, axis_id, source, quality FROM direction_axes"
        ).fetchone()
    assert {"event_time", "received_at", "axis_id", "schema_version", "quality", "role"} <= columns
    assert row == (100.0, 40.0, 100.0, "test:0", "unit", "current")
