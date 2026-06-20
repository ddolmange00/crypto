"""P3.5 — ThesisType 3축 직교 모델 (engine/decide/signal/thesis_type.py).

핀: 5+UNKNOWN enum / 엔진→thesis 매핑(evaluate() 근거) / 미상→UNKNOWN(추측 금지) /
default_style 은 prior(신호 declared 우선) / coverage(라이브 엔진 전건 분류).
P3.5 unwired = byte-identical(어떤 실행경로도 미사용) — 분류 로직만 격리 검증.
"""
import pytest

from engine.decide.signal.thesis_type import (
    ENGINE_THESIS,
    THESIS_DEFAULT_STYLE,
    ThesisType,
    resolve_thesis_type,
    thesis_default_style,
)


# ── enum ──
def test_five_thesis_types_plus_unknown():
    assert {t.value for t in ThesisType} == {
        "breakout", "support_bounce", "liquidity_sweep",
        "trend_pullback", "range_reversal", "unknown",
    }


# ── resolve: 카테고리별 대표 엔진(Explore 감사 근거) ──
@pytest.mark.parametrize("engine,expected", [
    ("TrendPullback", ThesisType.TREND_PULLBACK),
    ("Breakdown", ThesisType.TREND_PULLBACK),
    ("MTFConfluenceSwing", ThesisType.TREND_PULLBACK),
    ("MomentumBurst", ThesisType.BREAKOUT),
    ("DonchianVolumeBreakout", ThesisType.BREAKOUT),
    ("BullFlag", ThesisType.BREAKOUT),
    ("HeadAndShoulders", ThesisType.BREAKOUT),
    ("VWAPReclaim", ThesisType.SUPPORT_BOUNCE),
    ("SupportDipLong", ThesisType.SUPPORT_BOUNCE),
    ("WyckoffSpring", ThesisType.LIQUIDITY_SWEEP),
    ("AlBrooks2ndEntry", ThesisType.LIQUIDITY_SWEEP),
    ("LiquidationRecover", ThesisType.LIQUIDITY_SWEEP),
    ("FundingContrarian", ThesisType.RANGE_REVERSAL),
    ("LongShortRatioExtreme", ThesisType.RANGE_REVERSAL),
    ("FearGreedExtreme", ThesisType.RANGE_REVERSAL),
])
def test_resolve_known_engines(engine, expected):
    assert resolve_thesis_type(engine) == expected


# ── 미상/미등록 → UNKNOWN(조용한 오분류 차단) ──
def test_unknown_engines():
    assert resolve_thesis_type(None) == ThesisType.UNKNOWN
    assert resolve_thesis_type("") == ThesisType.UNKNOWN
    assert resolve_thesis_type("NonexistentEngine") == ThesisType.UNKNOWN


# ── 모든 등록 엔진은 실제 thesis(UNKNOWN 아님)로 분류돼야 ──
def test_no_registered_engine_is_unknown():
    for engine, thesis in ENGINE_THESIS.items():
        assert isinstance(thesis, ThesisType)
        assert thesis != ThesisType.UNKNOWN, f"{engine} 가 UNKNOWN 으로 등록됨"


# ── coverage: 라이브 엔진 roster 전건 매핑(typo/누락 lock) ──
def test_live_engine_roster_covered():
    # C-6: hand-maintained roster → engine_roster SSOT(두 풀 union) derive. 신규 엔진 추가 시
    # taxonomy/fast_path 만 갱신하면 roster 자동 반영 → ENGINE_THESIS 누락을 test_engine_roster 가 강제.
    from engine.decide.signal.engine_roster import live_engine_logical_names
    missing = live_engine_logical_names() - set(ENGINE_THESIS)
    assert not missing, f"미분류 엔진: {missing}"


# ── default_style = prior (신호 declared 우선이지만 prior 는 정의돼야) ──
def test_thesis_default_style_priors():
    assert thesis_default_style(ThesisType.TREND_PULLBACK) == "swing"
    assert thesis_default_style(ThesisType.RANGE_REVERSAL) == "scalp"
    assert thesis_default_style(ThesisType.BREAKOUT) == "day"
    # UNKNOWN 은 prior 없음
    assert thesis_default_style(ThesisType.UNKNOWN) is None


def test_default_style_values_are_valid_styles():
    for thesis, style in THESIS_DEFAULT_STYLE.items():
        assert style in ("scalp", "day", "swing")
        assert thesis != ThesisType.UNKNOWN
