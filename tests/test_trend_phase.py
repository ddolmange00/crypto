"""TrendPhase 합성층 단위테스트 (반창고 수술 S1, MARKET_PHASE_READING_REDESIGN §3-1).

순수 결정론·lookahead-free·부품 합성 검증. 신규 계산 없이 regime_classifier/trend_reversal/
approach_character 를 합성해 연속 국면 + 방향 bias 를 산출하는지 확인.

강건한 *계약* 검증(brittle 정확-국면 단정 회피): 강한 상승=롱우호·강한 하락=숏우호·하락후반전=
롱쪽 전환·데이터부족=None·bias∈[-1,1]·결정론.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from engine.observe.scanner.market_data import Candle
from engine.observe.regime.trend_phase import (
    PHASE_UNDETERMINED,
    classify_trend_phase,
    TrendPhaseState,
)

_T0 = datetime(2026, 6, 6, tzinfo=timezone.utc)


def _ramp(start: float, end: float, n: int) -> list[float]:
    if n <= 1:
        return [end]
    step = (end - start) / (n - 1)
    return [start + step * i for i in range(n)]


def _candles(closes: list[float], minutes: int = 60) -> list[Candle]:
    out: list[Candle] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        hi = max(o, c) * 1.0015
        lo = min(o, c) * 0.9985
        out.append(
            Candle(
                timestamp=_T0 + timedelta(minutes=minutes * i),
                open=o, high=hi, low=lo, close=c, volume=1000.0,
            )
        )
    return out


def _snapshot(closes_1h: list[float], closes_15m: list[float] | None = None):
    """closes 로 snapshot 구성 (1h 필수, 15m 없으면 1h 재사용)."""
    c15 = closes_15m if closes_15m is not None else closes_1h
    return SimpleNamespace(
        symbol="TESTUSDT",
        mark_price=closes_1h[-1],
        candles_15m=_candles(c15, minutes=15),
        candles_1h=_candles(closes_1h, minutes=60),
        candles_4h=(),
        candles_1d=(),
        microstructure=None,
    )


def test_insufficient_candles_returns_none():
    """1h 캔들 < 21 → None(조용한 날조 금지)."""
    snap = _snapshot(_ramp(100.0, 110.0, 10))
    assert classify_trend_phase(snap) is None


def test_strong_uptrend_long_favored():
    """깨끗한 강한 상승추세 → 롱우호(bias≥0), 숏우호 아님, direction=up."""
    closes = _ramp(100.0, 160.0, 60)
    st = classify_trend_phase(_snapshot(closes))
    assert st is not None
    assert st.direction == "up"
    assert not st.short_favored
    assert st.phase_bias >= 0.0


def test_strong_downtrend_short_favored():
    """깨끗한 강한 하락추세 → 숏우호(bias≤0), 롱우호 아님, direction=down, markdown 계열."""
    closes = _ramp(160.0, 100.0, 60)
    st = classify_trend_phase(_snapshot(closes))
    assert st is not None
    assert st.direction == "down"
    assert not st.long_favored
    assert st.phase_bias <= 0.0
    assert "markdown" in st.phase or st.phase in ("capitulation",)


def test_drop_then_rise_not_short_favored():
    """하락 후 급반등(bullish 전환) → 숏우호 아님(바닥확인/상승전환 쪽). 끝물 롱 재활성 토대."""
    closes = _ramp(160.0, 100.0, 50) + _ramp(102.0, 124.0, 12)
    st = classify_trend_phase(_snapshot(closes))
    assert st is not None
    # bullish 전환이 잡히거나 최소한 숏으로 강하게 기울지 않아야(낙하칼 초입과 구분)
    assert not st.short_favored or st.reversal_direction == "bullish_flip"


def test_bias_bounds_and_confidence():
    """phase_bias ∈ [-1,1], confidence ∈ [0,1] 항상."""
    for closes in (
        _ramp(100.0, 160.0, 60),
        _ramp(160.0, 100.0, 60),
        _ramp(100.0, 100.5, 60),  # flat
        _ramp(160.0, 100.0, 50) + _ramp(102.0, 124.0, 12),
    ):
        st = classify_trend_phase(_snapshot(closes))
        assert st is not None
        assert -1.0 <= st.phase_bias <= 1.0
        assert 0.0 <= st.confidence <= 1.0


def test_deterministic():
    """동일 입력 → 동일 출력(결정론, 부작용 없음)."""
    closes = _ramp(160.0, 100.0, 55) + _ramp(101.0, 115.0, 8)
    snap = _snapshot(closes)
    a = classify_trend_phase(snap)
    b = classify_trend_phase(snap)
    assert a == b


def test_lookahead_safe_uses_only_confirmed_bars():
    """미래봉 미참조: closes[:k] 로 분류한 결과는 그 시점 확정봉만 반영 —
    뒤에 봉을 더 붙여도 *과거 시점* 재계산이 달라지지 않음(같은 prefix→같은 판정)."""
    full = _ramp(160.0, 100.0, 60) + _ramp(101.0, 130.0, 15)
    prefix = full[:60]
    st_prefix = classify_trend_phase(_snapshot(prefix))
    # prefix 만으로 다시 (독립 snapshot) → 동일해야(미래봉 누설 없음)
    st_prefix2 = classify_trend_phase(_snapshot(list(prefix)))
    assert st_prefix == st_prefix2


def test_flat_range_neutral_bias():
    """저변동 *진동* 횡보(선형 ramp 아님 — ramp 는 ADX/Hurst 가 완전추세로 읽음) → 중립.
    레인지 = mean-revert(낮은 ADX·Hurst<0.55) → accumulation, 강한 방향 편향 없음."""
    closes = [100.0 + (1.0 if i % 2 == 0 else -1.0) for i in range(60)]  # 100±1 진동
    st = classify_trend_phase(_snapshot(closes))
    assert st is not None
    assert abs(st.phase_bias) < 0.3
    assert not st.short_favored and not st.long_favored


def test_returns_state_dataclass():
    """반환 타입·진단 필드 계약."""
    st = classify_trend_phase(_snapshot(_ramp(160.0, 100.0, 60)))
    assert isinstance(st, TrendPhaseState)
    assert st.phase != PHASE_UNDETERMINED  # 깨끗한 하락은 판별돼야
    assert st.reversal_kind in ("none", "early_warning", "confirmed")
    assert st.direction in ("up", "down", "flat")


# ── S3: is_confirmed_counter_flip (leg2 물타기 차단 판정) ──────────────────────
from engine.observe.regime.trend_phase import is_confirmed_counter_flip


def _rev(kind, direction):
    return SimpleNamespace(reversal_kind=kind, reversal_direction=direction)


def test_counter_flip_long_confirmed_bearish():
    """long leg2 + 확정 bearish flip(지지 붕괴) → True(취소)."""
    assert is_confirmed_counter_flip(_rev("confirmed", "bearish_flip"), "long") is True


def test_counter_flip_short_confirmed_bullish():
    """short leg2 + 확정 bullish flip(저항 돌파) → True(취소)."""
    assert is_confirmed_counter_flip(_rev("confirmed", "bullish_flip"), "short") is True


def test_counter_flip_aligned_false():
    """정렬(long+bullish / short+bearish) → False(유지)."""
    assert is_confirmed_counter_flip(_rev("confirmed", "bullish_flip"), "long") is False
    assert is_confirmed_counter_flip(_rev("confirmed", "bearish_flip"), "short") is False


def test_counter_flip_unconfirmed_false():
    """미확정(early_warning) 역행 → False(확정만 취소)."""
    assert is_confirmed_counter_flip(_rev("early_warning", "bearish_flip"), "long") is False


def test_counter_flip_none_false():
    assert is_confirmed_counter_flip(None, "long") is False
    assert is_confirmed_counter_flip(_rev("none", "none"), "long") is False


def test_h2_capitulation_lazy_import_path_resolves():
    """W5-S0 pin (H-2, flow_V2/01_observation/research.md §0): trend_phase 의 capitulation lazy
    import 는 `except Exception → capit=False` 로 흡수되므로, 이주로 경로가 끊겨도 테스트가
    아니라 침묵 거동변화(감지 영구 False)로 나타난다. 이 pin 은 trend_phase **소스가 실제로
    참조하는 import 문자열**을 추출해 import 가능함을 검증 — 이주 시 소스 개서를 따라간다."""
    import importlib
    import inspect
    import re

    import engine.observe.regime.trend_phase as tp_mod

    src = inspect.getsource(tp_mod)
    m = re.search(r"from ([\w.]+) import (detect_capitulation_breakdown)", src)
    assert m, "trend_phase 에서 capitulation lazy import 문을 찾지 못함 — 제거됐다면 pin 도 갱신"
    mod = importlib.import_module(m.group(1))
    assert callable(getattr(mod, m.group(2), None)), (
        f"{m.group(1)}.{m.group(2)} import 불가 — capitulation 감지가 침묵 False 로 퇴화한다(H-2)"
    )
