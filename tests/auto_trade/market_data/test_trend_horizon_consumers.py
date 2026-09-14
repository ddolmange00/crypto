"""빗각 소비자가 **정책 지평**을 쓰고, 못 채우면 그 사실을 말하는지 잠근다 (U9-b2).

대표님 지적: *"어떤 개병신이 1분봉을 14개 봉가지고 빗각을 쳐그릴까?"* — 이 파일은 그 질문에
숫자로 답하고(§1), 오늘의 짧은 창에서 소비자가 **조용히 짧은 지평으로 갈아타지 않는지**
(§2) 확인한다. 셋째 축은 정체성이다: 사실이 실제로 쓴 창만 해시해야 fetch 깊이 변경이 새
사건으로 읽히지 않는다(§3).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.horizons import TREND_ANGLE, bars_for
from auto_trade.market_data.indicators import (
    TREND_ATR_PERIOD,
    build_trend_facts,
    normalized_slope,
    warmed_wilder_atr,
)
from auto_trade.market_data.market_view import build_market_evidence_state
from auto_trade.market_data.models import CandleBar, Timeframe, timeframe_seconds
from auto_trade.market_data.regression import trend_angle, window_bars

from tests.auto_trade.market_data.test_market_evidence import NOW, snapshot

BASE = datetime(2026, 9, 1, tzinfo=timezone.utc)


def _series(closes, tf: Timeframe):
    step = timedelta(seconds=timeframe_seconds(tf))
    bars = []
    for index, close in enumerate(closes):
        open_time = BASE + step * index
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + step,
                open=close,
                high=close * 1.002,
                low=close * 0.998,
                close=close,
                volume=10.0,
            )
        )
    return tuple(bars)


# ── §1. 1m 14봉 vs 정책 지평 — 왜 14가 틀렸나를 숫자로 ────────────────────────────


def test_fourteen_one_minute_bars_carry_no_inference_while_the_policy_horizon_does():
    """추세 + 잡음 위에서 14봉과 정책 S/M 을 나란히 재고, 셋의 결론을 비교한다.

    ①14봉(=14분) 창은 표본 하한(30) 미만이라 **회귀 자체가 없다** — t·R² 를 만들 수 없다.
    ②구 빗각(``normalized_slope`` lookback=14)은 그 창에서 값을 *내놓지만*, 그것은 추세가
      아니라 마지막 14분의 잡음 조각이다(정책 지평의 값과 부호가 갈릴 수 있다).
    ③정책 S(2h=120봉)·M(12h=720봉)은 유의한 t 를 갖는다 — 같은 데이터, 다른 창.
    """
    # 하루치 1m: 완만한 상승 추세 + 60봉 주기의 파동 + 결정론적 잡음.
    closes = [
        100.0
        * math.exp(
            2.0e-5 * index
            + 0.004 * math.sin(2 * math.pi * index / 60.0)
            + 0.0006 * math.sin(index * 1.7)
        )
        for index in range(1440)
    ]
    series = _series(closes, Timeframe.M1)
    atr = warmed_wilder_atr(series, TREND_ATR_PERIOD)
    assert atr is not None

    short, medium, _long = TREND_ANGLE[Timeframe.M1]
    assert bars_for(short, Timeframe.M1) == 120 and bars_for(medium, Timeframe.M1) == 720

    fourteen = trend_angle(
        series, horizon_seconds=14 * 60, tf=Timeframe.M1, atr=atr
    )
    assert fourteen is None, "14봉은 표본 하한 미만 — 값을 만들지 않는다"

    legacy = normalized_slope(
        tuple(bar.close for bar in series), atr, TREND_ATR_PERIOD
    )
    assert legacy is not None, "구 구현은 같은 창에서 숫자를 내놓았다(그것이 결함이다)"

    s_angle = trend_angle(series, horizon_seconds=short.seconds, tf=Timeframe.M1, atr=atr)
    m_angle = trend_angle(series, horizon_seconds=medium.seconds, tf=Timeframe.M1, atr=atr)
    assert s_angle is not None and m_angle is not None
    assert s_angle.n == 120 and m_angle.n == 720
    # 정책 지평은 t 를 만들 수 있고, 긴 지평이 실제 드리프트를 더 또렷하게 잡는다.
    assert s_angle.t_stat is not None and m_angle.t_stat is not None
    assert abs(m_angle.t_stat) > abs(s_angle.t_stat)
    assert m_angle.beta_log_per_second > 0.0, "실제 추세는 양(+)이다"
    # 14봉 숫자는 그 추세의 크기와 아무 관계가 없다 — 자릿수로 확인한다.
    assert abs(legacy) > 5.0 * abs(m_angle.slope_atr_per_bar)


# ── §2. 오늘의 짧은 창 — 부족은 기록되지, 짧은 지평으로 대체되지 않는다 ─────────────


def test_todays_fifteen_minute_window_resolves_S_and_records_M_and_L_as_insufficient():
    """라이브 15m 창(146봉)에서 S 만 서고 M·L 은 ``insufficient_history`` 로 남는다.

    146봉 = 2026-09-13 실측 fetch 맵. 정책 요구는 S 64 · M 288 · L 2016 봉이므로 M·L 은
    채울 수 없다 — 그때 값을 "있는 봉으로" 만들어 내면 그것이 대표님이 지적한 바로 그
    조용한 단축이다. 대신 값은 없고 **요구/보유 봉 수와 사유**가 남는다.
    """
    closes = [100.0 * math.exp(0.0004 * index) for index in range(146)]
    facts = build_trend_facts(_series(closes, Timeframe.M15), tf=Timeframe.M15)

    statuses = {reading.role: reading.status for reading in facts.angles}
    assert statuses == {
        "S": "ok",
        "M": "insufficient_history",
        "L": "insufficient_history",
    }
    short = facts.angle("S")
    assert short.angle is not None and short.angle.bars_used == 64
    medium = facts.angle("M")
    assert medium.angle is None, "부족한 지평은 값을 싣지 않는다"
    assert (medium.window.bars, medium.window.bars_available) == (288, 146)
    long_ = facts.angle("L")
    assert (long_.window.bars, long_.window.bars_available) == (2016, 146)

    # 소비자 호환 필드는 M 의 거울이다: 값은 기권, **요구 봉 수는 줄지 않는다**.
    assert facts.slope_atr_per_bar is None
    assert facts.slope_lookback == 288


def test_the_market_view_names_insufficient_history_instead_of_calling_it_missing():
    """빈칸을 "missing" 으로 뭉개지 않는다 — 부족은 "더 긴 이력"이라는 처방을 가진 사건이다."""
    base = snapshot()
    step = timedelta(seconds=timeframe_seconds(Timeframe.M15))
    # 창의 마지막 봉이 픽스처의 관측 시각(NOW)에 닫히도록 뒤에서부터 쌓는다.
    closes = [100.0 * math.exp(0.0004 * index) for index in range(146)]
    bars = tuple(
        CandleBar(
            open_time=NOW - step * (len(closes) - index),
            close_time=NOW - step * (len(closes) - index - 1),
            open=close,
            high=close * 1.002,
            low=close * 0.998,
            close=close,
            volume=10.0,
        )
        for index, close in enumerate(closes)
    )
    facts = build_trend_facts(bars, tf=Timeframe.M15)
    frame = replace(
        base,
        candles={**base.candles, Timeframe.M15: bars},
        trend_facts={**base.trend_facts, Timeframe.M15: facts},
        klines_received_times={
            **base.klines_received_times,
            Timeframe.M15: NOW,
        },
    )
    state = build_market_evidence_state(frame, None, decision_at=NOW)
    assert "trend:15m:insufficient_history" in state.unavailable_refs
    assert "trend:15m:missing" not in state.unavailable_refs


def test_the_strength_reason_names_the_horizon_it_measured():
    """tanh 한 값이 **어느 지평**의 기울기인지 사유 문자열이 말한다(TF 간 비교의 전제)."""
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    reasons = {
        item.timeframe: item.reason
        for item in state.items
        if item.strength is not None and item.group == "price_structure"
    }
    assert reasons["4h"] == (
        f"closed_bar_atr_slope:M:{TREND_ANGLE[Timeframe.H4][1].seconds}"
    )
    assert reasons["15m"] == (
        f"closed_bar_atr_slope:M:{TREND_ANGLE[Timeframe.M15][1].seconds}"
    )


# ── §3. 정체성 — 사실이 **쓴 창**만 해시한다 ────────────────────────────────────


def _digest_of(bars, facts) -> str:
    raw = json.dumps(
        {"bars": [asdict(bar) for bar in bars], "facts": asdict(facts)},
        sort_keys=True,
        separators=(",", ":"),
        default=lambda value: value.astimezone(timezone.utc).isoformat()
        if isinstance(value, datetime)
        else str(value),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def test_history_older_than_the_longest_horizon_does_not_change_evidence_identity():
    """L 지평 **밖**의 봉을 앞에 붙여도 ref_id 가 그대로다 — fetch 깊이 ≠ 새 사건(A1-9).

    안쪽 봉은 여전히 정체성에 들어간다(값을 실제로 움직이므로). 바깥 봉만 빠진다.
    """
    tf = Timeframe.M5
    step = timedelta(seconds=timeframe_seconds(tf))
    recent = _series([100.0 + index * 0.01 for index in range(50)], tf)
    long_spec = TREND_ANGLE[tf][2]
    # L 지평(7일)보다 확실히 오래된 봉 하나.
    ancient_open = recent[0].open_time - timedelta(seconds=long_spec.seconds) - step
    ancient = CandleBar(
        open_time=ancient_open,
        close_time=ancient_open + step,
        open=90.0,
        high=91.0,
        low=89.0,
        close=90.0,
        volume=10.0,
    )
    widened = (ancient,) + recent

    used_narrow = window_bars(recent, long_spec.seconds)
    used_wide = window_bars(widened, long_spec.seconds)
    assert len(used_narrow) == len(recent)
    assert len(used_wide) == len(recent), "지평 밖 봉은 쓰인 창에 들어오지 않는다"

    facts_narrow = build_trend_facts(recent, tf=tf)
    facts_wide = build_trend_facts(widened, tf=tf)
    assert _digest_of(used_narrow, facts_narrow) == _digest_of(used_wide, facts_wide)

    # 대조군: 지평 **안쪽**에 봉을 더하면 정체성은 바뀐다(그 봉은 값을 움직인다).
    inside_open = recent[0].open_time - step
    inside = CandleBar(
        open_time=inside_open,
        close_time=inside_open + step,
        open=99.0,
        high=99.5,
        low=98.5,
        close=99.0,
        volume=10.0,
    )
    nearer = (inside,) + recent
    used_nearer = window_bars(nearer, long_spec.seconds)
    assert len(used_nearer) == len(recent) + 1
    assert _digest_of(used_nearer, build_trend_facts(nearer, tf=tf)) != _digest_of(
        used_narrow, facts_narrow
    )


def test_trend_facts_carry_the_policy_version_and_their_timeframe():
    """지평은 TF 없이 뜻이 없고, 정책이 움직이면 사실도 그렇게 말해야 한다."""
    facts = build_trend_facts(_series([100.0] * 40, Timeframe.H1), tf=Timeframe.H1)
    assert facts.timeframe == "1h"
    assert facts.horizon_policy_version
    assert facts.formula_version == "trend_policy_horizon_v3"


@pytest.mark.parametrize("tf", (Timeframe.M1, Timeframe.M3, Timeframe.M5, Timeframe.M15))
def test_no_timeframe_uses_the_retired_fourteen_bar_trend_window(tf) -> None:
    facts = build_trend_facts((), tf=tf)
    assert facts.slope_lookback != TREND_ATR_PERIOD
    assert facts.slope_lookback == bars_for(TREND_ANGLE[tf][1], tf)
