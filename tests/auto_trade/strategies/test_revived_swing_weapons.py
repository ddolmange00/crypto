"""부활한 SWING 무기 3종의 건전화 계약 (DC-3 소비 경로, 2026-07-26).

DC-3 이 ``LevelKind.SWING`` 생산자를 만들자, ``anchor_contract=AnchorContract(all_of={"swing"})`` 를
선언한 무기 3종(A_pullback_swing · B_breakout_day · S_sweep_reversal_swing)이 **영구 DEFER
(``required_anchor_missing``)에서 라이브로 돌아왔다.** 생산자만 건전해도 부활한 소비 경로가 병들어
있으면 슬라이스는 미완이므로, 두 독립 렌즈(grok · quant)가 지목한 결함을 여기서 계약으로 잠근다.

  ① [S1/F2] ``reliability = clamp01(1 - level.uncertainty)`` — **절대 가격**을 [0,1] 확률로 읽었다.
     BTC 급 가격에서 unc 는 10 단위라 결과가 **상시 0.0** → confluence STRUCTURE 그룹 무력화.
  ② [S1/F3] kind-blind 계약 — "책에 SWING 이 있다"만 검사하므로 detector 가 VPVR 노드 기하로
     시나리오를 만들 수 있었다.
  ③ [S1] S 순위키 ``base_strength - 0.10 * uncertainty`` — 같은 단위 오류. 두께 패널티가 강도를
     압도해 터치 증거가 순위에 영향을 못 줬다.
  ④ [S2/F6] outside bar 하나가 고·저 피벗을 동시 만족 → 한 봉으로 "터치 2회" 선 발행.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.structure.query import level_precision
from auto_trade.structure.swing import build_swing_levels
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.horizons import PIVOT_K
from auto_trade.market_data.indicators import build_trend_facts
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.trend_resume.A_pullback_swing.detectors import (
    PullbackStructureDetector,
    TrendContinuationQualityDetector,
)
from auto_trade.strategies.breakout.B_breakout_day.detectors import BreakoutAcceptanceDetector
from auto_trade.strategies.failed_auction.S_sweep_reversal_swing.detectors import RangeEdgeSweepDetector

from auto_trade.strategies.primitives import ema_lookback
from tests.auto_trade.weapon_fixtures import activated_spec, all_detectors

NOW = datetime(2026, 7, 26, 12, tzinfo=timezone.utc)
#: A 의 추세 검출기는 EMA50 을 정확히 ``ema_lookback(50)`` 봉으로 워밍한다(strategy/primitives.py:94 — 50 봉짜리 창은 EMA 가 아니라 SMA 였다).
#: H1 픽스처는 그 워밍 창을 실어야 한다 — 기울기는 그대로라 EMA 정렬·분리는 이전과 같다.
_H1_WARMUP_BARS = ema_lookback(50)


# ── 픽스처 ────────────────────────────────────────────────────────────────────────


def _level(level_id, role, lo, mid, hi, *, kind=LevelKind.SWING, touches=3):
    """생산 관계식을 지키는 레벨: ``uncertainty=(hi-lo)/2`` · ``base_strength=n/(n+1)``."""
    return Level(
        id=level_id,
        symbol="BTCUSDT",
        role=role,
        kind=kind,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=touches / (touches + 1),
        uncertainty=(hi - lo) / 2,
        evidence=LevelEvidence(
            touch_count=touches,
            age_bars=4,
            source_families=frozenset({"swing"}),
        ),
        provenance=(LevelProvenance("swing_pivot_cluster", "1h", NOW, NOW, "frame-1"),),
    )


def _book(*, supports=(), resistances=(), nodes=()):
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        supports=supports,
        resistances=resistances,
        nodes=nodes,
        quality=LevelBookQuality.VALID,
    )


def _bars(closes, *, minutes, lows=None, highs=None, volumes=None):
    result = []
    previous = closes[0]
    for index, close in enumerate(closes):
        open_time = NOW - timedelta(minutes=minutes * (len(closes) - index))
        low = lows[index] if lows else min(previous, close)
        high = highs[index] if highs else max(previous, close)
        result.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(minutes=minutes),
                open=previous,
                high=max(high, previous, close),
                low=min(low, previous, close),
                close=close,
                volume=volumes[index] if volumes else 100.0,
            )
        )
        previous = close
    return tuple(result)


def _snapshot(*, regime, m15, h1=None, mark=None):
    """마크의 기본값은 **이 프레임의 마지막 종가**다 — 임의 상수가 아니다.

    구 기본값 100.0 은 봉이 102.0 에 닫힌 프레임에도 그대로 붙어, 마크가 자기 봉과 모순되는 상태를
    만들었다. role 은 마크의 함수이므로(levels/book.py) 그 모순은 곧 파티션의 모순이다: mid 100.0
    짜리 레벨이 마크 100.0 에서는 RESISTANCE 인데 픽스처는 SUPPORT 로 두었고, A 검출기가 발화한
    것은 오직 그 불가능한 배치 덕이었다(2026-08-10 실측 — 마크를 규칙대로 되돌리면 두 테스트가
    빨강이 된다). 마크를 종가로 묶으면 그 모순이 원천 제거된다. 명시 마크를 넘기던 기존 호출들은
    이미 전부 마지막 종가와 같은 값이라 거동이 바뀌지 않는다.
    """
    if mark is None:
        mark = m15[-1].close
    candles = {Timeframe.M15: m15}
    if h1 is not None:
        candles[Timeframe.H1] = h1
    observed = Observed(
        value=mark,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": observed},
        candles=candles,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=regime,
            overlays=frozenset(),
            evidence=(),
            entered_at=NOW,
            revision=0,
        ),
    )


# ── ① 무차원 reliability (F2) ─────────────────────────────────────────────────────


def test_absolute_uncertainty_would_have_zeroed_every_high_price_level() -> None:
    """버그의 크기를 수치로 못박는다: 구식 산식은 BTC 급 가격에서 **상시 0.0** 이었다.

    (이 테스트는 구식 산식을 재현해 대조한다 — 회귀하면 여기서 잡힌다.)
    """
    btc_vpvr = _level(
        "vpvr-btc", LevelRole.SUPPORT, 64_390.5, 64_400.0, 64_409.5, kind=LevelKind.VPVR_HVN
    )
    btc_swing = _level("swing-btc", LevelRole.SUPPORT, 64_380.0, 64_400.0, 64_420.0)

    for level in (btc_vpvr, btc_swing):
        legacy = max(0.0, min(1.0, 1.0 - level.uncertainty))
        assert legacy == 0.0, "구식 산식이 0 이 아니면 이 테스트의 전제가 틀렸다"

    # 수정판: 같은 레벨이 실제 정밀도를 반영한다(밴드가 판정 스케일 대비 얼마나 두꺼운가).
    tolerance = 0.003  # = A/B 검출기의 retest/pullback tolerance 기본값
    assert level_precision(btc_vpvr, scale_fraction=tolerance) == pytest.approx(
        1.0 - (9.5 / 64_400.0) / 0.003, rel=1e-9
    )
    assert level_precision(btc_vpvr, scale_fraction=tolerance) > 0.94
    assert level_precision(btc_swing, scale_fraction=tolerance) > 0.89
    # 두꺼운 밴드가 얇은 밴드보다 낮게 나온다(순서 보존).
    assert level_precision(btc_swing, scale_fraction=tolerance) < level_precision(
        btc_vpvr, scale_fraction=tolerance
    )


def test_level_precision_is_scale_free_across_symbols() -> None:
    """무차원의 뜻: 같은 *분수* 두께면 심볼 가격과 무관하게 같은 값."""
    cheap = _level("cheap", LevelRole.SUPPORT, 0.99, 1.00, 1.01)
    dear = _level("dear", LevelRole.SUPPORT, 64_350.0, 65_000.0, 65_650.0)

    assert level_precision(cheap, scale_fraction=0.02) == pytest.approx(
        level_precision(dear, scale_fraction=0.02), rel=1e-9
    )


def test_level_precision_fails_closed_on_a_degenerate_scale() -> None:
    level = _level("x", LevelRole.SUPPORT, 99.0, 100.0, 101.0)
    assert level_precision(level, scale_fraction=0.0) == 0.0
    assert level_precision(level, scale_fraction=-0.01) == 0.0
    assert level_precision(level, scale_fraction=float("nan")) == 0.0
    # 밴드가 스케일보다 두꺼우면 0 으로 포화(음수 신뢰도 없음).
    assert level_precision(level, scale_fraction=0.001) == 0.0


def test_pullback_detector_reliability_is_dimensionless_and_nonzero() -> None:
    """A 검출기가 실제로 0 이 아닌 reliability 를 낸다(STRUCTURE 그룹이 살아난다).

    밴드 폭은 **생산 가능한 범위**로 잡는다(0.1 = 가격 100 의 0.1% = 왕복 수수료 = 생산자 스팬 캡).
    2.0 폭짜리 레거시 픽스처는 tolerance(0.3%) 보다 6.7배 두꺼워 정밀도가 정당하게 0 이 되므로,
    "0 이 아니다"를 그 픽스처로 시험하면 산식이 아니라 픽스처를 시험하는 셈이 된다.
    """
    level = _level("swing-support", LevelRole.SUPPORT, 99.95, 100.0, 100.05)
    m15 = _bars(
        [100.5, 100.2, 102.0],
        minutes=15,
        lows=[100.0, 99.5, 101.0],
        highs=[101.0, 101.0, 102.5],
    )
    h1 = _bars([90.0 + index * 0.4 for index in range(_H1_WARMUP_BARS)], minutes=60)
    context = DetectionContext(
        _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1),
        _book(supports=(level,)),
        activated_spec("A_pullback_swing"),
        NOW,
    )

    result = PullbackStructureDetector().evaluate(context)

    assert result is not None
    assert result.reliability > 0.0
    assert result.reliability == pytest.approx(
        level_precision(level, scale_fraction=0.003)
    )
    # 산술: 반폭 0.05 / (100 × 0.003 = 0.30) = 1/6 -> 1 - 0.1667 = 0.8333.
    assert result.reliability == pytest.approx(1.0 - (0.05 / 100.0) / 0.003)


# ── ② kind-blind 계약 (F3) ────────────────────────────────────────────────────────


def _vpvr(level_id, role, lo, mid, hi):
    return _level(level_id, role, lo, mid, hi, kind=LevelKind.VPVR_HVN)


def test_pullback_detector_ignores_vpvr_geometry() -> None:
    """같은 좌표라도 kind 가 VPVR 이면 A 는 의견을 내지 않는다(계약 = SWING 기하로 매매)."""
    m15 = _bars(
        [100.5, 100.2, 102.0],
        minutes=15,
        lows=[100.0, 99.5, 101.0],
        highs=[101.0, 101.0, 102.5],
    )
    h1 = _bars([90.0 + index * 0.4 for index in range(_H1_WARMUP_BARS)], minutes=60)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)
    spec = activated_spec("A_pullback_swing")

    swing_book = _book(supports=(_level("s", LevelRole.SUPPORT, 99.0, 100.0, 101.0),))
    vpvr_book = _book(supports=(_vpvr("v", LevelRole.SUPPORT, 99.0, 100.0, 101.0),))

    assert PullbackStructureDetector().evaluate(
        DetectionContext(snapshot, swing_book, spec, NOW)
    ) is not None
    assert PullbackStructureDetector().evaluate(
        DetectionContext(snapshot, vpvr_book, spec, NOW)
    ) is None


def test_breakout_detector_ignores_vpvr_geometry() -> None:
    """B 는 같은 좌표라도 kind 가 VPVR 이면 발화하지 않는다 — 이 테스트의 뜻은 **kind 격리**다.

    파티션은 뜻이 아니라 전제다: 이 봉들은 100.6 짜리 레벨을 이미 위로 돌파해 마크가 101.5 이므로
    프로덕션 ``LevelBook`` 은 그 레벨을 **supports** 에 넣는다(role = mid < mark, levels/book.py).
    구 픽스처는 같은 레벨을 ``resistances`` 에 고정해 두었는데, 그건 실제 book 이 만들 수 없는 상태
    였고 바로 그 상태에서만 구 detector(=resistances 순회)가 통과했다 — 라이브 발화 0 을 가려온
    자리가 여기다(2026-08-10). 좌표·봉·kind 대비는 그대로 두고 파티션만 규칙에 맞춘다.
    """
    # 배경 20 -> 26 (2026-09-05): B 의 detector 최소창이 리테스트 스캔 폭만큼 늘어
    # ``_MINIMUM_BARS = 29`` 가 됐다. 판정 대상인 마지막 3봉 패턴은 그대로다.
    m15 = _bars(
        [100.0] * 26 + [100.5, 102.0, 101.5],
        minutes=15,
        lows=[99.5] * 26 + [100.0, 101.0, 100.8],
        highs=[100.5] * 26 + [101.0, 102.5, 102.0],
        volumes=[100.0] * 26 + [100.0, 400.0, 150.0],
    )
    snapshot = _snapshot(regime=MarketRegime.TRANSITION, m15=m15, mark=101.5)
    spec = activated_spec("B_breakout_day")
    coords = ("r", LevelRole.SUPPORT, 100.2, 100.6, 101.0)

    swing_book = _book(supports=(_level(*coords),))
    vpvr_book = _book(supports=(_vpvr(*coords),))

    assert BreakoutAcceptanceDetector().evaluate(
        DetectionContext(snapshot, swing_book, spec, NOW)
    ) is not None
    assert BreakoutAcceptanceDetector().evaluate(
        DetectionContext(snapshot, vpvr_book, spec, NOW)
    ) is None


def test_breakdown_detector_ignores_vpvr_geometry() -> None:
    """SHORT 거울도 같은 kind 격리를 갖는가 (2026-08-10 적대검수 F5).

    LONG 쪽만 계약으로 잠겨 있어서, ``resistances`` 순회의 kind 필터를 지워도 스위트가 초록이었다.
    거울을 명시적으로 시험해 두 순회가 같은 계보 규율을 지게 한다. 좌표는 마크(98.5) 위 =
    프로덕션이 실제로 RESISTANCE 파티션에 넣는 자리다(무너진 지지선).
    """
    # 배경 20 -> 26: 위 LONG 테스트와 같은 이유(``_MINIMUM_BARS = 29``).
    m15 = _bars(
        [100.0] * 26 + [99.5, 98.0, 98.5],
        minutes=15,
        lows=[99.5] * 26 + [99.0, 97.5, 98.0],
        highs=[100.5] * 26 + [100.0, 99.5, 99.2],
        volumes=[100.0] * 26 + [100.0, 400.0, 150.0],
    )
    snapshot = _snapshot(regime=MarketRegime.TRANSITION, m15=m15, mark=98.5)
    spec = activated_spec("B_breakout_day")
    coords = ("s", LevelRole.RESISTANCE, 99.0, 99.4, 99.8)

    assert BreakoutAcceptanceDetector().evaluate(
        DetectionContext(snapshot, _book(resistances=(_level(*coords),)), spec, NOW)
    ) is not None
    assert BreakoutAcceptanceDetector().evaluate(
        DetectionContext(snapshot, _book(resistances=(_vpvr(*coords),)), spec, NOW)
    ) is None


def test_sweep_detector_ignores_vpvr_geometry() -> None:
    m15 = _bars(
        [104.0] * 20 + [103.0, 101.5],
        minutes=15,
        lows=[103.5] * 20 + [97.5, 100.0],
        highs=[104.5] * 20 + [103.5, 102.0],
        volumes=[100.0] * 20 + [240.0, 90.0],
    )
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=m15, mark=101.5)
    spec = activated_spec("S_sweep_reversal_swing")
    coords = ("edge", LevelRole.SUPPORT, 99.0, 100.0, 101.0)

    assert RangeEdgeSweepDetector().evaluate(
        DetectionContext(snapshot, _book(supports=(_level(*coords),)), spec, NOW)
    ) is not None
    assert RangeEdgeSweepDetector().evaluate(
        DetectionContext(snapshot, _book(supports=(_vpvr(*coords),)), spec, NOW)
    ) is None


def test_a_book_of_only_vpvr_levels_materializes_no_swing_weapon_scenario() -> None:
    """계약의 최종 형태: VPVR 만 담긴 책에서는 세 무기 중 어느 것도 앵커를 잡지 못한다.

    **양성 대조가 이 테스트의 핵심이다**(2026-08-10 적대검수 F4). 구 버전은 세 무기가 한 m15
    픽스처를 공유했는데 그 봉으로는 A·B 가 애초에 발화할 수 없었다 — B 는 22봉짜리 창이 detector
    요구치(23봉)에 미달해 kind 필터에 닿기도 전에 중단됐고, A 는 마지막 봉이 음봉이라 reclaim 이
    성립하지 않았다. 즉 두 arm 은 "VPVR 을 거부했다"가 아니라 "아무것도 안 했다"를 통과로 셌다.

    그래서 arm 마다 **자기 봉**을 갖고, 같은 좌표의 SWING 책에서는 반드시 앵커가 잡히는 것을 먼저
    증명한 뒤 VPVR 책에서 사라지는 것을 본다. 픽스처가 무기를 못 몰면 양성 대조가 먼저 빨강이 되므로
    이 테스트는 다시는 조용히 공허해질 수 없다.
    """
    h1 = _bars([90.0 + index * 0.4 for index in range(_H1_WARMUP_BARS)], minutes=60)
    arms = (
        (
            "A_pullback_swing",
            MarketRegime.TREND,
            "trend_pullback",
            _bars(
                [100.5, 100.2, 102.0],
                minutes=15,
                lows=[100.0, 99.5, 101.0],
                highs=[101.0, 101.0, 102.5],
            ),
            h1,
            ("a-edge", LevelRole.SUPPORT, 99.95, 100.0, 100.05),
        ),
        (
            "B_breakout_day",
            MarketRegime.TRANSITION,
            "breakout_retest",
            _bars(
                # 20 -> 138 (2026-09-04): B 의 M15 요구 봉수가 warmed ATR(14) warm-up 창
                # (wilder_lookback(14)+1 = 141)으로 올라갔다 — spec 을 통과하는 이 arm 만
                # 배경을 연장하고 판정 3봉·좌표는 그대로 둔다.
                [100.0] * 138 + [100.5, 102.0, 101.5],
                minutes=15,
                lows=[99.5] * 138 + [100.0, 101.0, 100.8],
                highs=[100.5] * 138 + [101.0, 102.5, 102.0],
                volumes=[100.0] * 138 + [100.0, 400.0, 150.0],
            ),
            None,
            ("b-edge", LevelRole.SUPPORT, 100.2, 100.6, 101.0),
        ),
        (
            "S_sweep_reversal_swing",
            MarketRegime.RANGE,
            "liquidity_sweep_reclaim",
            _bars(
                [104.0] * 20 + [103.0, 101.5],
                minutes=15,
                lows=[103.5] * 20 + [97.5, 100.0],
                highs=[104.5] * 20 + [103.5, 102.0],
                volumes=[100.0] * 20 + [240.0, 90.0],
            ),
            None,
            ("s-edge", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
        ),
    )

    def _anchored(strategy_id, regime, hint, m15, warmup, book):
        opinions = StrategyEvaluator(all_detectors()).evaluate(
            DetectionContext(
                _snapshot(regime=regime, m15=m15, h1=warmup),
                book,
                activated_spec(strategy_id),
                NOW,
            ),
            situation_hint=hint,
        )
        return [
            opinion
            for opinion in opinions
            if opinion.strategy_id == strategy_id and opinion.anchor_hints
        ]

    for strategy_id, regime, hint, m15, warmup, coords in arms:
        swing_only = _book(supports=(_level(*coords),))
        vpvr_only = _book(supports=(_vpvr(*coords),))

        assert _anchored(strategy_id, regime, hint, m15, warmup, swing_only), (
            f"{strategy_id} 양성 대조 실패 — 이 픽스처는 SWING 기하로도 앵커를 못 잡으므로 "
            "아래 음성 판정이 공허하다"
        )
        assert _anchored(strategy_id, regime, hint, m15, warmup, vpvr_only) == [], (
            f"{strategy_id} 가 VPVR 기하로 앵커를 잡았다"
        )


# ── ③ S 순위키 무차원화 ───────────────────────────────────────────────────────────


def test_sweep_ranking_lets_touch_evidence_outweigh_band_thickness() -> None:
    """두꺼워도 터치가 많은 레벨이 이긴다 — 절대 unc 패널티였다면 항상 얇은 쪽이 이겼다.

    BTC 급 가격에서 구식 키(``base_strength - 0.10*unc``)는 두께 항이 10 단위여서 강도(<=1)를
    완전히 압도했다 = 사실상 "가장 얇은 레벨" 정렬. 무차원화 후에는 두께 패널티 상한이 0.10 이므로
    6-터치(0.857) 가 2-터치(0.667) 를 정상적으로 이긴다.
    """
    # 두 레벨 모두 생산 가능한 폭(<= 왕복 수수료 118)이고, 하나는 캡에 붙어 두껍다.
    thick_strong = _level(
        "thick-6touch", LevelRole.SUPPORT, 117_941.0, 118_000.0, 118_059.0, touches=6
    )
    thin_weak = _level(
        "thin-2touch", LevelRole.SUPPORT, 117_999.95, 118_000.0, 118_000.05, touches=2
    )
    m15 = _bars(
        [118_300.0] * 20 + [118_200.0, 118_100.0],
        minutes=15,
        lows=[118_250.0] * 20 + [117_800.0, 118_050.0],
        highs=[118_350.0] * 20 + [118_300.0, 118_150.0],
        volumes=[100.0] * 20 + [240.0, 90.0],
    )
    context = DetectionContext(
        _snapshot(regime=MarketRegime.RANGE, m15=m15, mark=118_100.0),
        _book(supports=(thin_weak, thick_strong)),
        activated_spec("S_sweep_reversal_swing"),
        NOW,
    )

    result = RangeEdgeSweepDetector().evaluate(context)

    assert result is not None
    legacy_key = {
        level.id: level.base_strength - 0.10 * level.uncertainty
        for level in (thick_strong, thin_weak)
    }
    assert legacy_key["thin-2touch"] > legacy_key["thick-6touch"], (
        "구식 키가 얇은 쪽을 이기게 하지 않으면 이 테스트의 전제가 틀렸다"
    )
    assert result.facts["level_id"] == "thick-6touch"


# ── ④ F6: outside bar 한 봉은 두 점이 아니다 ──────────────────────────────────────


def _outside_bar_window(*, extra_high_at=None):
    """한 봉이 고점 피벗 **과** 저점 피벗을 동시에 만족하는 H1 윈도.

    앞 6봉은 **단조 하강**이라 확정 피벗을 하나도 만들지 않으면서 윈도 range 를 905 로 벌려 준다
    (range <= 왕복 수수료면 abstain 이 먼저 발동해 F6 를 시험하지 못한다). 뒤 11봉은 평탄하고,
    그 중 한 봉만 위아래로 삐죽 나온 outside bar 다 — 그 한 봉이 고점 피벗 118,015 와 저점 피벗
    117,995 를 **동시에** 만들고, 둘의 간격 20 은 분리 거리 118.4 안쪽이라 같은 클러스터가 된다.

    ``extra_high_at`` 을 주면 **다른 봉**에 고점 피벗을 하나 더 만든다(서로 다른 봉 2개 = 선).
    """
    base = 118_000.0
    bars = []

    def bar(index, low, high):
        open_time = datetime(2026, 7, 15, tzinfo=timezone.utc) + timedelta(hours=index)
        return CandleBar(
            open_time=open_time,
            close_time=open_time + timedelta(hours=1),
            open=(low + high) / 2,
            high=high,
            low=low,
            close=(low + high) / 2,
            volume=100.0,
        )

    for index in range(6):
        top = base + 900.0 - index * 150.0
        bars.append(bar(index, top - 40.0, top))
    for index in range(6, 17):
        if index == 11:
            bars.append(bar(index, base - 5.0, base + 15.0))
        elif extra_high_at is not None and index == extra_high_at:
            bars.append(bar(index, base, base + 18.0))
        else:
            bars.append(bar(index, base, base + 10.0))
    return tuple(bars)


def test_one_outside_bar_cannot_become_a_two_touch_line() -> None:
    """F6: 한 봉의 고·저 피벗은 두 점이 아니다 — 그 봉만으로는 선이 발행되지 않는다."""
    config = LevelConfig()
    bars = _outside_bar_window()

    facts = build_swing_levels(
        bars, timeframe="1h", watermark=bars[-1].close_time, config=config
    )

    assert facts == (), (
        "한 봉이 고점·저점 피벗을 동시에 만족해 '터치 2회' 선이 발행됐다 — 같은 순간의 같은 사건이다"
    )


def test_touch_count_counts_bars_not_pivots() -> None:
    """같은 봉의 두 피벗이 한 클러스터에 들어가도 ``touch_count`` 는 봉 수로 센다."""
    config = LevelConfig()
    series = _outside_bar_window(extra_high_at=14)

    facts = build_swing_levels(
        series, timeframe="1h", watermark=series[-1].close_time, config=config
    )

    assert len(facts) == 1
    # outside bar(고+저) + 추가 봉(고) = 피벗 3개이지만 봉은 2개.
    assert facts[0].touch_count == 2
    assert facts[0].base_strength == pytest.approx(2 / 3)


# ── 손검증: 부활 3무기가 SWING 기하로 SL/TP 를 산출한다 ────────────────────────────


def _h1_swing_window(touch_prices, *, filler_high, base_low_offset=40.0):
    bars = []
    def bar(index, high):
        open_time = datetime(2026, 7, 15, tzinfo=timezone.utc) + timedelta(hours=index)
        low = high - base_low_offset
        return CandleBar(
            open_time=open_time,
            close_time=open_time + timedelta(hours=1),
            open=(low + high) / 2,
            high=high,
            low=low,
            close=(low + high) / 2,
            volume=100.0,
        )

    # filler 수 = 그 TF 의 **정책** 확정 반폭(``horizons.PIVOT_K[H1]``). 리터럴 3 을 두면 정책이
    # 움직였을 때 책은 "피벗 없음", 이 픽스처는 "피벗 있음"이라 말하는 분기가 생긴다.
    pivot_k = PIVOT_K[Timeframe.H1]
    bars.append(bar(0, filler_high))
    for price in touch_prices:
        for _ in range(pivot_k):
            bars.append(bar(len(bars), filler_high))
        bars.append(bar(len(bars), price))
    while len(bars) < 17 or len(bars) - 1 - _last_touch_index(bars, touch_prices) < pivot_k:
        bars.append(bar(len(bars), filler_high))
    return tuple(bars)


def _last_touch_index(bars, touch_prices) -> int:
    """마지막 터치 봉의 인덱스 — 확정에 필요한 오른쪽 filler 수를 세기 위한 것."""
    return max(
        index for index, candle in enumerate(bars) if candle.high in set(touch_prices)
    )


def test_producer_grown_swing_level_feeds_real_stop_geometry() -> None:
    """생산자에서 나온 SWING 레벨 하나로 무효화 경계 산술을 손검증한다.

    무기 blueprint 들이 쓰는 식은 ``boundary = anchor.lo - max(anchor.uncertainty, 1e-12)``
    (LONG) 이고, 그 ``uncertainty`` 는 이제 생산자 관계식 ``(hi - lo) / 2`` 다. 수치를 못박아
    "책이 낸 값"과 "도면이 쓰는 값"이 갈리지 않게 한다.
    """
    config = LevelConfig()
    bars = _h1_swing_window((118_000.0, 118_020.0, 118_010.0), filler_high=117_600.0)
    facts = build_swing_levels(
        bars, timeframe="1h", watermark=bars[-1].close_time, config=config
    )

    assert len(facts) == 1
    level = facts[0]
    assert level.touch_count == 3
    assert (level.low, level.high) == (118_000.0, 118_020.0)
    assert level.price == pytest.approx(118_010.0)

    snapshot_mark = 118_500.0  # 마크 위 -> RESISTANCE 역할
    book = build_level_book(
        SymbolSnapshot(
            frame_id="frame-hand",
            symbol="BTCUSDT",
            captured_at=bars[-1].close_time,
            coherent_watermark=bars[-1].close_time,
            fields={
                "mark": Observed(
                    value=snapshot_mark,
                    meta=FieldMeta(
                        source="binance_futures_public",
                        event_time=bars[-1].close_time,
                        received_time=bars[-1].close_time,
                        received_monotonic=1.0,
                        sequence=None,
                        quality=FieldQuality.VALID,
                    ),
                )
            },
            candles={Timeframe.H1: bars},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=MarketConditionSet(
                primary_regime=MarketRegime.TREND,
                overlays=frozenset(),
                evidence=(),
                entered_at=bars[-1].close_time,
                revision=0,
            ),
        ),
        config,
    )
    published = [lv for lv in book.supports if lv.kind is LevelKind.SWING]
    assert len(published) == 1
    swing = published[0]

    # 책이 낸 좌표 = 생산자 사실 그대로, uncertainty = 밴드 반폭.
    assert (swing.lo, swing.mid, swing.hi) == (118_000.0, pytest.approx(118_010.0), 118_020.0)
    assert swing.uncertainty == pytest.approx(10.0)
    assert swing.base_strength == pytest.approx(0.75)

    # 무기 blueprint 의 무효화 경계 산술(LONG): 118,000 - 10 = 117,990.
    assert swing.lo - max(swing.uncertainty, 1e-12) == pytest.approx(117_990.0)
    # S 는 2배 여유를 쓴다: 118,000 - 20 = 117,980.
    assert swing.lo - max(2 * swing.uncertainty, 1e-12) == pytest.approx(117_980.0)
    # 정밀도 점수: 밴드 반폭 10 / (118,010 × 0.003 = 354.03) = 2.82% -> 0.972.
    assert level_precision(swing, scale_fraction=0.003) == pytest.approx(
        1.0 - (10.0 / 118_010.0) / 0.003, rel=1e-9
    )
    assert level_precision(swing, scale_fraction=0.003) > 0.97


# ── 근접-실패 census (2026-09-06): A 의 기권은 자기 가드를 이름으로 남긴다 ─────────────


def _guard_trace(detector, context):
    from dataclasses import replace

    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_a_names_the_guard_that_stopped_it() -> None:
    """센서스가 ``uninstrumented`` 대신 **멈춘 가드**를 세도록 — 실제 프레임으로 도달시킨다.

    ①되돌림-되찾기 자체의 부재(라이브 최빈 예상) ②되찾았으나 품질 문턱 미달 ③H1 정렬 부재
    ④레짐이 먼저 걸리면 첫 사유가 이긴다(뒤 가드는 기록되지 않는다).
    """
    m15 = _bars([100.5, 100.2, 100.3], minutes=15)
    h1 = _bars([90.0 + index * 0.4 for index in range(_H1_WARMUP_BARS)], minutes=60)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)
    spec = activated_spec("A_pullback_swing")
    vpvr_book = _book(supports=(_vpvr("v", LevelRole.SUPPORT, 99.0, 100.0, 101.0),))
    # 되찾기는 성립하나(종가 100.3 > hi 100.28 > 직전 종가) 되찾은 깊이가 얕아 품질 0.44 < 0.60.
    thin_book = _book(
        supports=(_level("swing-thin", LevelRole.SUPPORT, 100.12, 100.2, 100.28),)
    )

    # 공급(책에 SWING 이 아예 없음) 과 시장(SWING 은 있으나 터치·되찾기 없음) 은 다른 사유다
    assert (
        _guard(PullbackStructureDetector(), DetectionContext(snapshot, vpvr_book, spec, NOW))
        == "no_swing_level"
    )
    far_book = _book(supports=(_level("swing-far", LevelRole.SUPPORT, 95.0, 95.5, 96.0),))
    assert (
        _guard(PullbackStructureDetector(), DetectionContext(snapshot, far_book, spec, NOW))
        == "no_pullback_reclaim"
    )
    assert (
        _guard(PullbackStructureDetector(), DetectionContext(snapshot, thin_book, spec, NOW))
        == "structure_quality_below_min"
    )

    flat = _snapshot(
        regime=MarketRegime.TREND,
        m15=m15,
        h1=_bars([100.0] * _H1_WARMUP_BARS, minutes=60),
    )
    assert (
        _guard(
            TrendContinuationQualityDetector(),
            DetectionContext(flat, vpvr_book, spec, NOW),
        )
        == "no_trend_alignment"
    )

    # 같은 책·같은 봉인데 레짐만 바뀌면 사유는 첫 가드로 바뀐다(no_pullback_reclaim 이 아니다).
    ranging = DetectionContext(
        _snapshot(regime=MarketRegime.RANGE, m15=m15, h1=h1), vpvr_book, spec, NOW
    )
    # U12b: range 는 더 이상 이 검출기를 막지 않는다(근거리 경로가 그 레짐에서 성립한다).
    # 그 프레임에서 멈추는 가드는 **책에 SWING 이 없다**는 공급 사유로 바뀐다 — 이 테스트의
    # 요지("uninstrumented 가 아니라 멈춘 가드를 센다")는 그대로다.
    assert _guard(PullbackStructureDetector(), ranging) == "no_swing_level"


# ── 근접-실패 margin (PLAN #24): S 의 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_s_threshold_guards_state_how_far_the_frame_was_from_the_dial() -> None:
    """가드 이름만으로는 ``sweep_volume_ratio`` 를 얼마나 낮추면 몇 프레임이 들어오는지 셀 수 없다.

    margin = 측정/임계(하한 가드) = 1.4/1.5 = 0.933 -> ``0.95-1.00`` 바로 아래 빈. 다이얼이 없는
    가드(셋업 전제 자체의 부재)는 비율을 지어내지 않는다.
    """
    from auto_trade.strategies.failed_auction.S_sweep_reversal_swing.detectors import (
        SweepReclaimQualityDetector,
    )

    # `test_sweep_detector_ignores_vpvr_geometry` 와 같은 배열 — 스윕봉 볼륨만 240 -> 140.
    m15 = _bars(
        [104.0] * 20 + [103.0, 101.5],
        minutes=15,
        lows=[103.5] * 20 + [97.5, 100.0],
        highs=[104.5] * 20 + [103.5, 102.0],
        volumes=[100.0] * 20 + [140.0, 90.0],
    )
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=m15, mark=101.5)
    spec = activated_spec("S_sweep_reversal_swing")
    coords = ("edge", LevelRole.SUPPORT, 99.0, 100.0, 101.0)
    quality = SweepReclaimQualityDetector()

    weak_volume = _guard_trace(
        quality,
        DetectionContext(snapshot, _book(supports=(_level(*coords),)), spec, NOW),
    )
    assert weak_volume.reason_for(quality.detector_id) == "sweep_volume_below_min"
    assert weak_volume.margin_for(quality.detector_id) == pytest.approx(1.4 / 1.5)

    absent = _guard_trace(
        quality,
        DetectionContext(snapshot, _book(supports=(_vpvr(*coords),)), spec, NOW),
    )
    assert absent.reason_for(quality.detector_id) == "no_sweep_reclaim"
    assert absent.margin_for(quality.detector_id) is None


# ── 근접-실패 margin (PLAN #24): A 의 품질 문턱도 **다이얼까지의 거리**를 남긴다 ─────────────


def test_a_threshold_guard_states_how_far_the_quality_was_from_the_dial() -> None:
    """되찾기는 성립했는데 품질이 모자란 프레임을 세기만 하면 ``minimum_structure_quality`` 를 얼마나
    낮춰야 하는지 알 수 없다. 하한 가드는 ``측정/임계`` 로 남는다 — 이 fixture 의 품질 0.4424(얕은
    되찾기)를 0.60 다이얼로 나눈 0.7374 이며 ``0.50-0.80`` 빈이다: 20% 완화로는 안 들어오고 50%
    완화면 들어온다. 문턱이 아닌 부재(되찾기 자체가 없음)는 비율을 지어내지 않는다.
    """
    m15 = _bars([100.5, 100.2, 100.3], minutes=15)
    h1 = _bars([90.0 + index * 0.4 for index in range(_H1_WARMUP_BARS)], minutes=60)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)
    spec = activated_spec("A_pullback_swing")
    detector = PullbackStructureDetector()

    thin_book = _book(
        supports=(_level("swing-thin", LevelRole.SUPPORT, 100.12, 100.2, 100.28),)
    )
    thin = _guard_trace(detector, DetectionContext(snapshot, thin_book, spec, NOW))
    assert thin.reason_for(detector.detector_id) == "structure_quality_below_min"
    assert thin.margin_for(detector.detector_id) == pytest.approx(0.4424 / 0.60, abs=1e-4)
    assert 0.50 <= thin.margin_for(detector.detector_id) < 0.80

    far_book = _book(supports=(_level("swing-far", LevelRole.SUPPORT, 95.0, 95.5, 96.0),))
    absent = _guard_trace(detector, DetectionContext(snapshot, far_book, spec, NOW))
    assert absent.reason_for(detector.detector_id) == "no_pullback_reclaim"
    assert absent.margin_for(detector.detector_id) is None
