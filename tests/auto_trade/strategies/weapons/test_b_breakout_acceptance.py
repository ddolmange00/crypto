"""B_breakout_day 의 **수용(acceptance) 진입 경로** 계약.

2026-09-03 20:00~01:00 KST 램프(BTC +4.1%) 실측: 시나리오 5건(BTC/DOGE/SOL/XRP/ETH, 전부
LONG, 방향 5/5 정답)이 전부 ``breakout_retest`` 대기로 죽었다. 생성 시 mark 는 밴드 위
+0.27%~+3.24% 였고 이후 최저가가 밴드에 닿은 사례 0/5 — ``entry/trigger.py`` 의 되돌파
술어(LONG ``candle.low <= band.high``)가 수직 상승에서 영원히 거짓이기 때문이다. 이 파일은
그 클래스를 잠근다: **확정봉 종가 수용이 사실이면 리테스트를 두 번 요구하지 않는다.**
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.strategies.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
    StrategyOpinion,
)
from auto_trade.strategies.breakout.B_breakout_day.blueprint import (
    _ACCEPTANCE_TRIGGER_KEY,
    _RETEST_TRIGGER_KEY,
    BreakoutDayBlueprint,
)
from auto_trade.strategies.breakout.B_breakout_day.manifest import WEAPON


NOW = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
BAR_SECONDS = 900
#: ``warmed_wilder_atr(series, 14)`` 는 ``wilder_lookback(14) = 140`` 봉을 요구한다.
BARS = 141
#: 돌파 레벨 (production 형상: uncertainty = (hi - lo) / 2 → boundary = lo - unc = 108.0).
LEVEL_LO, LEVEL_MID, LEVEL_HI = 109.0, 110.0, 111.0
BOUNDARY = 108.0


def _level(level_id, role, lo, mid, hi, *, touches=3):
    return Level(
        id=level_id,
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.SWING,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=touches / (touches + 1),
        uncertainty=(hi - lo) / 2,
        evidence=LevelEvidence(
            touch_count=touches, age_bars=4, source_families=frozenset({"swing"})
        ),
        provenance=(LevelProvenance("swing_pivot_cluster", "1h", NOW, NOW, "frame-1"),),
    )


def _book():
    """돌파된 레벨은 mark 아래이므로 production book 은 그것을 ``supports`` 에 넣는다."""
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        supports=(_level("broken-resistance", LevelRole.SUPPORT, LEVEL_LO, LEVEL_MID, LEVEL_HI),),
        resistances=(_level("breakout-target", LevelRole.RESISTANCE, 119.0, 120.0, 121.0),),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


def _bar(index, *, close, high=None, low=None, last_close_time=NOW):
    """``last_close_time`` 에서 역산한 15m 정렬 봉 (index 0 = 가장 오래된 봉)."""
    close_time = last_close_time - timedelta(seconds=BAR_SECONDS * (BARS - 1 - index))
    open_time = close_time - timedelta(seconds=BAR_SECONDS)
    high = close + 2.0 if high is None else high
    low = close - 2.0 if low is None else low
    return CandleBar(
        open_time=open_time,
        close_time=close_time,
        open=close,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


def _series(*, final_close, final_high, final_low, last_close_time=NOW):
    """평탄한 110 배경 + 지정된 마지막 확정봉. 배경 TR = 4.0 이라 ATR ≈ 4."""
    bars = [_bar(index, close=110.0, last_close_time=last_close_time) for index in range(BARS - 1)]
    bars.append(
        _bar(
            BARS - 1,
            close=final_close,
            high=final_high,
            low=final_low,
            last_close_time=last_close_time,
        )
    )
    return tuple(bars)


def _snapshot(*, mark_value, candles, watermark=NOW, captured_at=NOW):
    mark = Observed(
        mark_value,
        FieldMeta(
            source="binance_futures_public",
            event_time=captured_at,
            received_time=captured_at,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=captured_at,
        coherent_watermark=watermark,
        fields={"mark": mark},
        candles={Timeframe.M15: candles},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend_structure",), captured_at, 1
        ),
    )


def _opinion(side=Side.LONG, *, observed_at=None):
    observed_at = NOW - timedelta(minutes=1) if observed_at is None else observed_at
    detection = SignalDetection(
        detector_id="breakout_acceptance",
        strategy_id="B_breakout_day",
        symbol="BTCUSDT",
        side=side,
        evidence_group=EvidenceGroup.STRUCTURE,
        strength=0.85,
        reliability=0.8,
        observed_at=observed_at,
        expires_at=observed_at + timedelta(minutes=75),
        frame_id="frame-1",
        facts={"event": "closed_break_retest_acceptance"},
        reason="closed breakout and retest accepted beyond broken-resistance",
        anchor_hints=("broken-resistance",),
        invalidation_hint="closed return through the broken level after retest",
    )
    return StrategyOpinion(
        opinion_id="opinion-1",
        strategy_id="B_breakout_day",
        blueprint_id="B_BREAKOUT_DAY_V1",
        frame_id="frame-1",
        symbol="BTCUSDT",
        side=side,
        style="day",
        situation_hint="breakout_retest",
        detections=(detection,),
        group_scores={EvidenceGroup.STRUCTURE: 0.85},
        anchor_hints=("broken-resistance",),
        invalidation_intent="closed return through the broken level",
        reason="candidate",
        disqualifiers=(),
        disposition=OpinionDisposition.CANDIDATE,
    )


def _materialize(snapshot, side=Side.LONG):
    blueprint = BreakoutDayBlueprint()
    candidate = blueprint.materialize(_opinion(side), _book(), snapshot)
    # 방출 키가 정적 선언 밖이면 04 경계가 거부한다 — 두 경로 모두 선언돼 있음을 잠근다.
    blueprint.assert_declared_emissions(candidate)
    assert candidate.second_entry == "PYRAMID_ADD"
    assert len(candidate.legs) == 1
    return candidate


def _key(candidate):
    leg = candidate.legs[0]
    return (leg.trigger.event, leg.trigger.confirmation)


def _registry():
    return TriggerEvaluatorRegistry(WEAPON.trigger_evaluators)


# ── 픽스처: 램프(리테스트 없음, 수용 종가 있음) vs 되돌림 ───────────────────────────────
#: 마지막 확정봉이 레벨 위(111)에서 통째로 거래되고 112 에 닫혔다 — 저가 111.5 는 밴드에
#: 닿지 않는다. 이것이 라이브 5건이 처했던 모양이다.
RAMP_SERIES = _series(final_close=112.0, final_high=113.0, final_low=111.5)
#: 마지막 확정봉이 아직 레벨을 넘어 닫히지 않았다 — 수용은 사실이 아니다.
PRE_ACCEPTANCE_SERIES = _series(final_close=110.5, final_high=111.4, final_low=109.0)
#: 레벨에서 구조적으로 너무 멀리 달아난 종가(reach 10.0 > 1.5 x ATR 4.0 = 6.0).
EXTENDED_SERIES = _series(final_close=118.0, final_high=119.0, final_low=116.0)


def test_ramp_materializes_the_acceptance_leg_and_the_retest_predicate_stays_false():
    """(a) 램프에서 수용 레그가 서고 발화한다 — 종전 되돌파 술어는 여전히 거짓이다."""
    snapshot = _snapshot(mark_value=112.5, candles=RAMP_SERIES)
    candidate = _materialize(snapshot)
    leg = candidate.legs[0]

    assert _key(candidate) == _ACCEPTANCE_TRIGGER_KEY
    # 밴드의 근단 = 돌파 레벨, 원단 = 수용 종가 + 0.25 x ATR. 스톱은 종전 기하 그대로.
    assert leg.band.low == pytest.approx(LEVEL_HI)
    assert leg.band.reference == pytest.approx(112.0)
    assert leg.band.high > 112.0
    assert candidate.invalidation.boundary == pytest.approx(BOUNDARY)
    assert candidate.invalidation.anchor_id == "broken-resistance"

    assert _registry().evaluate(leg, Side.LONG, snapshot).confirmed

    # 같은 스냅샷에서 종전 리테스트 레그는 접근조차 못 한다 = 라이브 0건의 원인.
    retest = _materialize(
        _snapshot(mark_value=112.5, candles=PRE_ACCEPTANCE_SERIES)
    ).legs[0]
    assert (retest.trigger.event, retest.trigger.confirmation) == _RETEST_TRIGGER_KEY
    stalled = _registry().evaluate(retest, Side.LONG, snapshot)
    assert not stalled.confirmed
    assert not stalled.approached


def test_acceptance_band_still_admits_a_price_that_falls_back_to_the_broken_level():
    """(b-2) 되돌림 경로는 사라지지 않는다 — 수용 밴드의 근단이 곧 돌파 레벨이다."""
    snapshot = _snapshot(mark_value=112.5, candles=RAMP_SERIES)
    leg = _materialize(snapshot).legs[0]

    retested = _snapshot(mark_value=LEVEL_HI, candles=RAMP_SERIES)
    assert _registry().evaluate(leg, Side.LONG, retested).confirmed


def test_without_a_closed_acceptance_the_legacy_retest_leg_is_emitted_and_fires():
    """(b-1) 수용이 사실이 아니면 종전 리테스트 레그가 그대로 서고, 되돌림에서 발화한다."""
    candidate = _materialize(_snapshot(mark_value=112.5, candles=PRE_ACCEPTANCE_SERIES))
    leg = candidate.legs[0]
    assert _key(candidate) == _RETEST_TRIGGER_KEY
    assert leg.band.low == pytest.approx(LEVEL_LO)
    assert leg.band.high == pytest.approx(LEVEL_HI)

    # 새 확정봉이 밴드로 되돌아와 너머로 닫힌다 = 종전 발화 조건.
    pullback = _series(
        final_close=111.6,
        final_high=112.0,
        final_low=110.2,
        last_close_time=NOW + timedelta(seconds=BAR_SECONDS),
    )
    later = _snapshot(
        mark_value=111.6,
        candles=pullback,
        watermark=NOW + timedelta(seconds=BAR_SECONDS),
        captured_at=NOW + timedelta(seconds=BAR_SECONDS),
    )
    assert _registry().evaluate(leg, Side.LONG, later).confirmed


def test_unclosed_bar_can_never_build_the_acceptance_zone():
    """(c) 미마감 봉은 좌표에 들어갈 수 없다 — watermark 하나가 경로를 가른다.

    룩어헤드 방어는 3중이고 이 테스트는 세 겹을 다 밟는다:
    1. ``SymbolSnapshot`` 자체가 watermark 너머 봉을 실은 스냅샷을 거부한다(모델 경계).
    2. 그래서 "아직 안 닫힌 수용봉"의 실제 관측 상태는 *그 봉이 없는 스냅샷*이고, 그때
       blueprint 는 수용이 아니라 종전 리테스트 레그를 세워야 한다.
    3. 그 봉이 닫히는 순간(같은 좌표, watermark 만 전진) 수용 레그로 바뀐다.
    """
    with pytest.raises(ValueError, match="beyond coherent watermark"):
        _snapshot(
            mark_value=112.5,
            candles=RAMP_SERIES,
            watermark=NOW - timedelta(seconds=1),
            captured_at=NOW - timedelta(seconds=1),
        )

    forming = _snapshot(
        mark_value=112.5,
        candles=RAMP_SERIES[:-1],
        watermark=NOW - timedelta(seconds=BAR_SECONDS),
        captured_at=NOW - timedelta(seconds=1),
    )
    assert _key(_materialize(forming)) == _RETEST_TRIGGER_KEY

    closed = _snapshot(mark_value=112.5, candles=RAMP_SERIES)
    assert _key(_materialize(closed)) == _ACCEPTANCE_TRIGGER_KEY


def test_a_close_that_ran_beyond_the_structural_reach_has_no_acceptance_path():
    """(d) 레벨에서 k x ATR 넘게 달아난 종가 → 수용 경로 미성립(추격 금지)."""
    snapshot = _snapshot(mark_value=118.5, candles=EXTENDED_SERIES)
    candidate = _materialize(snapshot)

    assert _key(candidate) == _RETEST_TRIGGER_KEY
    # 미성립의 근거는 점수가 아니라 기하다: 진입→무효화 거리가 ATR 배수 한계를 넘는다.
    assert 118.0 - BOUNDARY > 1.5 * 4.0


def test_short_side_mirrors_the_acceptance_geometry():
    """숏 대칭 — 수용 종가가 레벨 아래에서 닫히면 밴드는 [종가 - 버퍼, level.lo]."""
    book = _book()
    # 숏은 돌파된 레벨이 mark 위에 있으므로 production book 은 그것을 ``resistances`` 에 넣는다.
    flipped = LevelBook(
        symbol=book.symbol,
        frame_id=book.frame_id,
        as_of=book.as_of,
        watermark=book.watermark,
        config_fingerprint=book.config_fingerprint,
        supports=(_level("breakdown-target", LevelRole.SUPPORT, 99.0, 100.0, 101.0),),
        resistances=(
            _level("broken-resistance", LevelRole.RESISTANCE, LEVEL_LO, LEVEL_MID, LEVEL_HI),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )
    series = _series(final_close=107.0, final_high=108.5, final_low=106.0)
    snapshot = _snapshot(mark_value=107.5, candles=series)

    blueprint = BreakoutDayBlueprint()
    candidate = blueprint.materialize(_opinion(Side.SHORT), flipped, snapshot)
    blueprint.assert_declared_emissions(candidate)
    leg = candidate.legs[0]

    assert (leg.trigger.event, leg.trigger.confirmation) == _ACCEPTANCE_TRIGGER_KEY
    assert leg.band.high == pytest.approx(LEVEL_LO)
    assert leg.band.reference == pytest.approx(107.0)
    assert leg.band.low < 107.0
    # 무효화는 레벨 위 — 숏 스톱 방향이 뒤집히지 않았음을 잠근다.
    assert candidate.invalidation.boundary > LEVEL_HI
    assert _registry().evaluate(leg, Side.SHORT, snapshot).confirmed


def test_every_declared_trigger_key_has_an_evaluator():
    """(e) 무기 불변식 — 선언 키와 evaluator 레지스트리가 정확히 일치한다."""
    assert frozenset(WEAPON.trigger_evaluators) == WEAPON.blueprint.declared_trigger_keys
