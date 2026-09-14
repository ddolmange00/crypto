"""뉴스 severity 결정론적 분류기 — 헤드라인이 사이징에 닿는 판정 평면 (2026-07-22).

대표님 요구: 뉴스가 "그냥 참고"가 아니라 **실제 영향**을 줘야 한다. 그 영향이 결정론적·재현가능하려면
텍스트→severity 매핑이 LLM 이 아니라 감사가능한 규칙이어야 한다(LLM 해석은 표시 전용, 주문에 안 닿음).

여기서 잠그는 것: 오탐 방지(부분문자열 금지)·신선도·미래 타임스탬프 배제·피드 부재는 위험 아님(fail-quiet).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.news_severity import (
    NewsAssessment,
    NewsSeverity,
    NewsSeverityConfig,
    classify_headline,
    classify_news,
)

NOW = datetime(2026, 7, 22, 12, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class _Row:
    published_at: float
    headline: str
    summary: str = ""
    source: str = "CoinDesk"


def _row(headline: str, *, minutes_ago: float = 5.0, summary: str = "") -> _Row:
    return _Row(
        published_at=(NOW - timedelta(minutes=minutes_ago)).timestamp(),
        headline=headline,
        summary=summary,
    )


# -- 단건 분류 -----------------------------------------------------------------


@pytest.mark.parametrize(
    "headline",
    [
        "Major exchange hacked, $200M drained",
        "Protocol exploit drains vault",
        "Stablecoin depeg accelerates",
        "Exchange halts withdrawals amid insolvency fears",
        "Cascading liquidations hit perp markets",
    ],
)
def test_critical_headlines_score_critical(headline: str) -> None:
    severity, terms = classify_headline(headline)
    assert severity is NewsSeverity.CRITICAL
    assert terms  # 판정을 정당화하는 매칭어가 반드시 남는다


@pytest.mark.parametrize(
    "headline",
    [
        "Spot ETF decision expected this week",
        "Regulator opens investigation into staking products",
        "Exchange reports API outage",
    ],
)
def test_structural_headlines_score_elevated(headline: str) -> None:
    assert classify_headline(headline)[0] is NewsSeverity.ELEVATED


@pytest.mark.parametrize(
    "headline",
    [
        "Bitcoin trades sideways as volume thins",
        "Analyst sees range-bound action into the weekend",
        "New wallet update ships with faster sync",
    ],
)
def test_routine_headlines_score_none(headline: str) -> None:
    assert classify_headline(headline)[0] is NewsSeverity.NONE


def test_summary_is_searched_not_just_the_headline() -> None:
    """벤더는 핵심 사실을 요약에만 두는 경우가 많다 — 헤드라인만 보면 놓친다."""
    severity, _ = classify_headline(
        "Update on yesterday's incident", summary="The team confirmed a $40M exploit."
    )
    assert severity is NewsSeverity.CRITICAL


# -- 오탐 방지 (이게 이 분류기의 생사) ------------------------------------------


@pytest.mark.parametrize(
    "headline",
    [
        "Global hackathon draws 3,000 builders",  # 'hack' 부분문자열
        "Banking partner expands crypto custody",  # 'ban' 부분문자열
        "Probes of the new sensor array shipped",  # 'probe' 는 ELEVATED 지만 단어경계 확인용
    ],
)
def test_substring_lookalikes_do_not_false_positive(headline: str) -> None:
    """THE FALSE-POSITIVE LOCK: 부분문자열 매칭이면 'hackathon'→CRITICAL 로 전 주문이 반토막 난다."""
    severity, _ = classify_headline(headline)
    assert severity is not NewsSeverity.CRITICAL
    # 'hackathon'/'banking' 은 아예 무해로 떨어져야 한다.
    if "hackathon" in headline or "Banking" in headline:
        assert severity is NewsSeverity.NONE


def test_bare_regulator_mention_is_not_hazardous() -> None:
    """'SEC' 단독 언급은 일상 보도 — hazard 동사가 같이 있어야 ELEVATED."""
    assert classify_headline("SEC publishes routine staff guidance")[0] is NewsSeverity.NONE
    assert classify_headline("SEC sues major exchange")[0] is NewsSeverity.ELEVATED


def test_classification_is_case_and_punctuation_insensitive() -> None:
    assert classify_headline("EXCHANGE *HACKED*!!")[0] is NewsSeverity.CRITICAL


# -- 집계 ----------------------------------------------------------------------


def test_critical_wins_outright_over_elevated() -> None:
    assessment = classify_news(
        [_row("ETF decision nears"), _row("Bridge exploit drains funds")], as_of=NOW
    )
    assert assessment.severity is NewsSeverity.CRITICAL
    assert "exploit" in assessment.driver_headline.lower()


def test_stacked_elevated_headlines_escalate_to_critical() -> None:
    """규제 헤드라인 하나는 주의, 여러 개가 동시에 떨어지면 그것은 국면이다."""
    rows = [_row("Regulator opens investigation"), _row("Exchange delisting wave"), _row("ETF ruling delayed")]
    assert classify_news(rows, as_of=NOW).severity is NewsSeverity.CRITICAL
    # 임계 미만이면 ELEVATED 로 남는다.
    assert classify_news(rows[:2], as_of=NOW).severity is NewsSeverity.ELEVATED


def test_the_driver_headline_explains_the_verdict() -> None:
    """사이징이 줄면 대표님께 '이 문장 때문'이라고 정확히 댈 수 있어야 한다."""
    assessment = classify_news([_row("Major exchange hacked", summary="")], as_of=NOW)
    assert assessment.driver_headline == "Major exchange hacked"
    assert assessment.driver_source == "CoinDesk"
    assert assessment.matched_terms


# -- 신선도 / 시계 위생 ---------------------------------------------------------


def test_stale_headlines_are_not_live_hazard() -> None:
    """3일 지난 익스플로잇 기사는 역사이지 지금의 위험이 아니다."""
    stale = _row("Exchange hacked", minutes_ago=60 * 24 * 3)
    assert classify_news([stale], as_of=NOW).severity is NewsSeverity.NONE
    assert classify_news([stale], as_of=NOW).considered_count == 0


def test_future_timestamps_are_dropped() -> None:
    """벤더 시계 오차로 미래에 찍힌 기사가 살아있는 위험 신호가 되면 안 된다(lookahead 계열)."""
    future = _Row(
        published_at=(NOW + timedelta(hours=2)).timestamp(), headline="Exchange hacked"
    )
    assert classify_news([future], as_of=NOW).severity is NewsSeverity.NONE


def test_empty_or_quiet_tape_is_not_hazardous() -> None:
    """FAIL-QUIET LOCK: 뉴스 피드가 죽었다고 전 주문이 조용히 반토막 나면 안 된다."""
    assert classify_news([], as_of=NOW).severity is NewsSeverity.NONE
    assert classify_news([_row("Market drifts sideways")], as_of=NOW).severity is NewsSeverity.NONE


def test_as_of_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        classify_news([], as_of=datetime(2026, 7, 22, 12, 0))


def test_max_age_is_configurable() -> None:
    row = _row("Exchange hacked", minutes_ago=90)
    assert classify_news([row], as_of=NOW).severity is NewsSeverity.CRITICAL
    tight = NewsSeverityConfig(max_age=timedelta(minutes=30))
    assert classify_news([row], as_of=NOW, config=tight).severity is NewsSeverity.NONE


@pytest.mark.parametrize("bad", [timedelta(0), timedelta(seconds=-1), "6h", None])
def test_config_rejects_a_malformed_max_age(bad) -> None:
    with pytest.raises(ValueError):
        NewsSeverityConfig(max_age=bad)


@pytest.mark.parametrize("bad", [0, -1, True, 1.5])
def test_config_rejects_a_malformed_escalation_count(bad) -> None:
    with pytest.raises(ValueError):
        NewsSeverityConfig(elevated_escalation_count=bad)


def test_assessment_exposes_a_boolean_for_consumers() -> None:
    assert classify_news([_row("Exchange hacked")], as_of=NOW).is_hazardous is True
    assert classify_news([], as_of=NOW).is_hazardous is False


# ── 관련성 게이트 (2026-07-22 라이브 오탐 교정) ─────────────────────────────────

from auto_trade.market_data.news_severity import headline_is_relevant  # noqa: E402


def test_the_live_false_positive_can_no_longer_size_us_down() -> None:
    """실사고 잠금: 라이브에서 이 헤드라인 하나가 전 진입을 반토막 냈다.

    Movement Labs 는 우리가 거래하지 않는 소형 프로젝트다. 그 파산은 BTC/ETH 에 대해 아무것도
    말해주지 않는데, 'bankruptcy' 키워드만으로 CRITICAL 이 되어 명목가가 x0.5 로 잘렸다.
    사이징 축소는 손실은 아니지만 근거 없이 포기한 포지션이라 실질 비용이다.
    """
    headline = "Movement Labs files for Chapter 11 bankruptcy months after token scandal"

    # 위험어 자체는 여전히 인식한다(표시용) — 다만 우리 책과 무관하다.
    assert classify_headline(headline)[0] is NewsSeverity.CRITICAL
    assert headline_is_relevant(headline) is False

    # 집계에서는 사이징에 닿지 않는다.
    assert classify_news([_row(headline)], as_of=NOW).severity is NewsSeverity.NONE


@pytest.mark.parametrize(
    "headline",
    [
        "Bitcoin plunges as exchange halts withdrawals",   # 우리가 거래하는 자산
        "Major exchange hacked, $200M drained",            # 베뉴 = 시스템적
        "Tether depegs amid redemption surge",             # 결제 레일
        "Crypto market hit by cascading liquidations",     # 자산군 전체
    ],
)
def test_headlines_that_touch_our_book_still_size_us_down(headline: str) -> None:
    """진짜 시장 위험은 그대로 통과해야 한다 — 게이트가 보호를 무력화하면 안 된다."""
    assert headline_is_relevant(headline) is True
    assert classify_news([_row(headline)], as_of=NOW).severity is NewsSeverity.CRITICAL


def test_an_unrelated_project_hazard_is_still_recorded_as_considered() -> None:
    """무관 헤드라인도 '읽었다'는 사실은 남는다 — 표시는 하되 매매에 안 닿을 뿐이다."""
    assessment = classify_news(
        [_row("SomeRandomChain suffers exploit, $5M stolen")], as_of=NOW
    )
    assert assessment.considered_count == 1
    assert assessment.severity is NewsSeverity.NONE
    assert assessment.driver_headline == ""


def test_relevance_does_not_rescue_a_routine_headline() -> None:
    """관련 있다고 무조건 위험은 아니다 — 위험어가 없으면 여전히 NONE."""
    assert headline_is_relevant("Bitcoin trades sideways as volume thins") is True
    assert classify_headline("Bitcoin trades sideways as volume thins")[0] is NewsSeverity.NONE


def test_relevance_matches_on_word_boundaries_too() -> None:
    """관련성 판정도 부분문자열로 새면 안 된다."""
    # 'ethereum' 없이 'ether' 를 포함하는 무관 단어가 통과하면 안 된다.
    assert headline_is_relevant("Aether Labs announces a funding round") is False
