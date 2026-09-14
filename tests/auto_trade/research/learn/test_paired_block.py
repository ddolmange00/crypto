"""paired_block — 결정론·pair 규칙·파산 분리·알려진 분포에서의 검정력 sanity."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import pytest

from auto_trade.research.learn.paired_block import (
    BLOCK_LENGTH_RULE,
    DEFAULT_ALPHA,
    PairedBlockRefused,
    minimum_sign_resolution_days,
    paired_block_bootstrap,
)

_DAY0 = date(2026, 6, 1)


def _days(count: int):
    return [_DAY0 + timedelta(days=index) for index in range(count)]


def _series(values):
    return {_DAY0 + timedelta(days=index): value for index, value in enumerate(values)}


def test_same_seed_gives_byte_identical_result_and_a_different_seed_does_not() -> None:
    """결정론 계약: 같은 (a, b, days, seed) = 같은 숫자. 전역 난수는 쓰지 않는다."""
    days = _days(40)
    a = _series([0.001 * (index % 5) for index in range(40)])
    b = _series([0.002 * (index % 7) for index in range(40)])

    first = paired_block_bootstrap(a, b, days=days, seed=7)
    second = paired_block_bootstrap(a, b, days=days, seed=7)
    assert first.as_document() == second.as_document()

    # 전역 random 상태를 흔들어도 결과가 같다(모듈이 random.Random(seed) 만 쓴다는 증거).
    random.seed(999)
    random.random()
    third = paired_block_bootstrap(a, b, days=days, seed=7)
    assert third.as_document() == first.as_document()

    other = paired_block_bootstrap(a, b, days=days, seed=8)
    assert other.mean_diff == pytest.approx(first.mean_diff)  # 점추정은 재표본과 무관
    assert other.lcb_one_sided != first.lcb_one_sided  # 구간은 난수 스트림의 함수


def test_block_length_follows_the_declared_rule_and_an_explicit_value_is_quoted() -> None:
    """b = max(1, round(n^(1/3))) 는 **선언**이다 — 결과가 규칙과 값을 함께 싣는다."""
    days = _days(27)
    a = _series([0.0] * 27)
    b = _series([0.01] * 27)

    auto = paired_block_bootstrap(a, b, days=days, seed=1)
    assert auto.n_days == 27
    assert auto.block_length == 3  # round(27 ** (1/3)) == 3
    assert auto.block_length_rule == BLOCK_LENGTH_RULE

    explicit = paired_block_bootstrap(a, b, days=days, seed=1, block_length=5)
    assert explicit.block_length == 5
    assert explicit.block_length_rule == "explicit"


def test_only_days_present_on_both_sides_are_paired_and_missing_is_not_zero_filled() -> None:
    """한쪽에만 있는 날·결측은 0 으로 채우지 않고 unpaired 로 **센다**."""
    days = _days(6)
    a = _series([0.01, 0.01, None, 0.01, 0.01, 0.01])
    b = {_DAY0: 0.02, _DAY0 + timedelta(days=1): 0.02, _DAY0 + timedelta(days=3): 0.02}

    result = paired_block_bootstrap(a, b, days=days, seed=3)

    assert result.n_days == 3  # day0, day1, day3
    assert result.unpaired_days == 3  # day2 (a 결측), day4·day5 (b 부재)
    assert result.bankrupt_days == 0
    assert result.mean_diff == pytest.approx(0.01)


def test_bankrupt_terminal_days_are_separated_not_averaged() -> None:
    """−∞ 는 유한 평균에 섞지 않고 따로 센다 (R4 §4 — 파산은 terminal 결과)."""
    days = _days(4)
    a = _series([0.01, float("-inf"), 0.01, 0.01])
    b = _series([0.02, 0.02, 0.02, float("-inf")])

    result = paired_block_bootstrap(a, b, days=days, seed=5)

    assert result.bankrupt_days == 2
    assert result.n_days == 2
    assert result.mean_diff == pytest.approx(0.01)
    assert math.isfinite(result.lcb_one_sided)


def test_no_pair_is_inconclusive_not_a_fabricated_zero() -> None:
    days = _days(3)
    result = paired_block_bootstrap({}, {}, days=days, seed=1)
    assert result.verdict == "INCONCLUSIVE"
    assert result.mean_diff is None
    assert result.lcb_one_sided is None
    assert result.ucb_one_sided is None
    assert result.n_days == 0
    assert result.unpaired_days == 3


def test_a_true_positive_edge_passes_and_a_true_negative_edge_is_rejected() -> None:
    """알려진 분포의 검정력 sanity — 신호/잡음이 큰 두 표본에서 판정이 갈린다.

    표본은 결정론적으로 만든다(테스트가 난수로 흔들리면 안 된다): 평균 +0.02, 진폭 0.004 의
    톱니 60일. 효과 크기가 잡음보다 훨씬 크므로 α=0.0125 단측 하한이 0 위에 선다. 부호를
    뒤집은 표본은 같은 예산에서 REJECT 가 되어야 한다(둘 다 INCONCLUSIVE 로 무너지면 산출기가
    아무것도 판정하지 못한다는 뜻이다). 열등 판정은 그것을 묻는 가설(``alternative="less"``)
    에서 나온다 — 한 산출이 양쪽을 동시에 판정하면 예산이 2α 가 된다(검수 S3 #12).
    """
    days = _days(60)
    base = [0.001 * ((index % 9) - 4) for index in range(60)]
    a = _series(base)

    better = _series([value + 0.02 for value in base])
    positive = paired_block_bootstrap(a, better, days=days, seed=11)
    assert positive.mean_diff == pytest.approx(0.02)
    assert positive.lcb_one_sided > 0.0
    assert positive.verdict == "PASS"

    worse = _series([value - 0.02 for value in base])
    negative = paired_block_bootstrap(
        a, worse, days=days, seed=11, alternative="less"
    )
    assert negative.ucb_one_sided < 0.0
    assert negative.verdict == "REJECT"


def test_pure_noise_stays_inconclusive_at_the_stage_error_budget() -> None:
    """차이가 0 인 두 정책은 PASS 가 되지 않는다 (거짓 승격 방지의 최소 증거)."""
    days = _days(60)
    values = [0.001 * ((index % 11) - 5) for index in range(60)]
    identical = _series(values)

    result = paired_block_bootstrap(identical, identical, days=days, seed=13)

    assert result.alpha == DEFAULT_ALPHA
    assert result.mean_diff == pytest.approx(0.0)
    assert result.verdict == "INCONCLUSIVE"


def test_contract_violations_are_refused_loudly() -> None:
    days = _days(3)
    a = _series([0.0, 0.0, 0.0])
    with pytest.raises(PairedBlockRefused, match="alpha"):
        paired_block_bootstrap(a, a, days=days, alpha=0.5, seed=1)
    with pytest.raises(PairedBlockRefused, match="resamples"):
        paired_block_bootstrap(a, a, days=days, resamples=0, seed=1)
    with pytest.raises(PairedBlockRefused, match="block_length"):
        paired_block_bootstrap(a, a, days=days, block_length=0, seed=1)
    with pytest.raises(PairedBlockRefused, match="seed"):
        paired_block_bootstrap(a, a, days=days, seed=True)  # type: ignore[arg-type]
    with pytest.raises(PairedBlockRefused, match="repeat"):
        paired_block_bootstrap(a, a, days=[_DAY0, _DAY0], seed=1)


def test_a_single_paired_day_cannot_produce_a_verdict() -> None:
    """퇴화 표본(pair 1 일)은 판정하지 않는다 — 2026-09-08 A/B 1회 실행이 잡은 실패.

    순환 재표본이 그 하루를 반복해 뽑으므로 재표본 평균 분포가 점 하나가 되고, ``lcb == ucb ==
    mean_diff`` 가 된다. 구판은 그 점이 음수라는 이유로 **REJECT** 를 냈다 — 하루짜리 표본으로
    "B 가 A 보다 못하다"를 선언한 것이다. 구간이 점이면 어떤 부호도 근거가 아니다.

    2026-09-08 검수 반영 뒤로는 **더 앞선 관문**이 먼저 잡는다: n=1 은 부호검정 해상도(7일)
    미만이라 구간을 보기도 전에 INCONCLUSIVE 다(사유가 그 사실을 말한다). 퇴화 구간 가드는
    그 하한을 넘긴 표본에서 여전히 필요하다(아래 상수-차이 테스트).
    """
    day = [_DAY0]
    result = paired_block_bootstrap({_DAY0: 0.0}, {_DAY0: -0.02}, days=day, seed=20260908)

    assert result.n_days == 1
    assert result.mean_diff == pytest.approx(-0.02)
    assert result.lcb_one_sided == pytest.approx(result.ucb_one_sided)
    assert result.verdict == "INCONCLUSIVE"
    assert result.verdict_reason == "n_days_below_sign_resolution:1/7"

    # 부호를 뒤집어도 마찬가지다 — 하루로는 PASS 도 살 수 없다.
    positive = paired_block_bootstrap(
        {_DAY0: 0.0}, {_DAY0: 0.02}, days=day, seed=20260908
    )
    assert positive.verdict == "INCONCLUSIVE"


def test_a_constant_difference_series_is_degenerate_too() -> None:
    """모든 날의 Δ 가 정확히 같으면 산포를 잴 재료가 없다 — 표본이 길어도 판정 불가."""
    days = _days(60)
    a = _series([0.0] * 60)
    b = _series([0.02] * 60)

    result = paired_block_bootstrap(a, b, days=days, seed=17)

    assert result.n_days == 60
    assert result.mean_diff == pytest.approx(0.02)
    assert result.lcb_one_sided == pytest.approx(result.ucb_one_sided)
    assert result.verdict == "INCONCLUSIVE"
    assert result.verdict_reason == "degenerate_resample_interval"


# ── 2026-09-08 검수 반영: 파산 팔 · 최소 pair 일수 · 단측 가설 ───────────────────
#: 파산 팔 픽스처의 바탕 — **통계적으로는 PASS 가 나오는** 30 일 표본이라야 "파산이 PASS 를
#: 덮는다"를 잠글 수 있다(퇴화 표본이면 다른 이유로 INCONCLUSIVE 가 되어 테스트가 거짓 통과).
_BANKRUPT_N = 30
_BANKRUPT_BASE = [0.001 * ((index % 9) - 4) for index in range(_BANKRUPT_N)]


def test_a_bankrupt_b_arm_cannot_buy_a_pass_from_the_surviving_days() -> None:
    """B 가 파산했으면 그 사실이 결과다 — 살아남은 날의 평균이 그것을 덮지 못한다.

    구판은 파산일을 ``continue`` 로 빼고 세기만 했으므로, 마지막 날 −∞ 인 B 가 앞선 날의
    +Δ 로 ``verdict=PASS`` 를 살 수 있었다(실측 재현: 30 일 · lcb=0.02 · ``PASS`` ·
    ``bankrupt_days=1``). 2026-09-08 검수 S1 #2 · DESIGN §15.4 "전체 달력일·파산 포함".
    """
    days = _days(_BANKRUPT_N)
    a = _series(_BANKRUPT_BASE)
    b = _series([value + 0.02 for value in _BANKRUPT_BASE[:-1]] + [float("-inf")])

    result = paired_block_bootstrap(a, b, days=days, seed=1)

    assert result.lcb_one_sided > 0.0  # 통계만 보면 PASS 가 나오는 표본이다
    assert result.bankrupt_days_b == 1
    assert result.bankrupt_days_a == 0
    assert result.verdict == "REJECT"
    assert result.verdict_reason == "bankrupt_arm:b"


def test_a_bankrupt_a_arm_is_survival_not_a_statistical_pass() -> None:
    """A 파산 · B 생존 = 통계적 PASS 와 **다른 사실**이다 — 별도 verdict 로 구분한다."""
    days = _days(_BANKRUPT_N)
    a = _series(_BANKRUPT_BASE[:-1] + [float("-inf")])
    b = _series([value + 0.02 for value in _BANKRUPT_BASE])

    result = paired_block_bootstrap(a, b, days=days, seed=1)

    assert result.bankrupt_days_a == 1
    assert result.verdict == "PASS_BY_SURVIVAL"
    assert result.verdict_reason == "bankrupt_arm:a"


def test_both_arms_bankrupt_is_inconclusive_not_a_winner() -> None:
    """둘 다 파산하면 비교가 성립하지 않는다 — 어느 쪽도 이긴 것이 아니다."""
    days = _days(_BANKRUPT_N)
    a = _series(_BANKRUPT_BASE[:-1] + [float("-inf")])
    b = _series(
        [value + 0.02 for value in _BANKRUPT_BASE[:-2]] + [float("-inf"), 0.02]
    )

    result = paired_block_bootstrap(a, b, days=days, seed=1)

    assert result.bankrupt_days_a == 1
    assert result.bankrupt_days_b == 1
    assert result.verdict == "INCONCLUSIVE"
    assert result.verdict_reason == "bankrupt_arm:both"


def test_the_minimum_pair_days_come_from_the_sign_test_resolution() -> None:
    """최소 pair 일수는 하드코딩이 아니라 **부호검정 해상도**에서 유도된다.

    귀무 하에서 n 일이 전부 같은 부호일 확률은 0.5^n 이다. 그 확률이 α 보다 크면 "전부 양수"는
    α 예산 안에서 아무것도 증명하지 못한다 → ``min_days = ceil(log2(1/α))``.
    α=0.0125 → 0.5^6 = 0.0156 > α, 0.5^7 = 0.0078 ≤ α 이므로 **7**.
    """
    assert minimum_sign_resolution_days(0.0125) == 7
    assert minimum_sign_resolution_days(0.05) == 5
    assert minimum_sign_resolution_days(0.01) == 7
    assert minimum_sign_resolution_days(0.001) == 10
    assert 0.5 ** minimum_sign_resolution_days(DEFAULT_ALPHA) <= DEFAULT_ALPHA
    assert 0.5 ** (minimum_sign_resolution_days(DEFAULT_ALPHA) - 1) > DEFAULT_ALPHA


def test_two_all_positive_days_cannot_buy_a_pass() -> None:
    """n=2 · Δ 전부 양수는 구판에서 lcb>0 → PASS 였다 (2026-09-08 검수 S1 #1).

    부호검정 해상도로는 두 날이 전부 같은 부호일 확률이 0.25 = α 의 20 배라 아무 증거도 아니다.
    """
    days = _days(2)
    a = _series([0.0, 0.0])
    b = _series([0.01, 0.03])

    result = paired_block_bootstrap(a, b, days=days, seed=20260908)

    assert result.n_days == 2
    assert result.mean_diff == pytest.approx(0.02)
    assert result.verdict == "INCONCLUSIVE"
    assert result.verdict_reason == "n_days_below_sign_resolution:2/7"
    assert result.minimum_days == 7


def test_the_judgement_uses_one_side_only_and_the_other_is_information() -> None:
    """단측 가설을 명시한다 — 총 오류예산 = α (2026-09-08 검수 S3 #12).

    한 산출에서 PASS(하한>0)와 REJECT(상한<0)를 동시에 판정하면 예산이 2α 가 된다. 어느 쪽을
    묻는지는 호출자가 ``alternative`` 로 선언하고, 반대쪽 경계는 정보 필드로 남는다.
    """
    days = _days(60)
    base = [0.001 * ((index % 9) - 4) for index in range(60)]
    a = _series(base)
    worse = _series([value - 0.02 for value in base])

    greater = paired_block_bootstrap(a, worse, days=days, seed=11)
    assert greater.alternative == "greater"
    assert greater.ucb_one_sided < 0.0  # 반대쪽 경계는 여전히 실린다(정보)
    assert greater.verdict == "INCONCLUSIVE"  # 이 가설에서는 REJECT 를 사지 않는다

    less = paired_block_bootstrap(a, worse, days=days, seed=11, alternative="less")
    assert less.verdict == "REJECT"
    assert less.alternative == "less"

    with pytest.raises(PairedBlockRefused, match="alternative"):
        paired_block_bootstrap(a, worse, days=days, seed=11, alternative="two-sided")


def test_a_survival_pass_needs_the_surviving_arm_to_have_been_observed() -> None:
    """A 파산 · B 는 **본 적이 없다** → PASS_BY_SURVIVAL 이 아니다 (2026-09-08 R2 검수 S1).

    구판은 파산 팔만 보고 판정했으므로 B 가 전부 결측(``n_days=0``)이어도 "생존승"이 나왔다 —
    아무것도 관측되지 않은 정책이 상대의 파산만으로 승격 재료를 사는 경로다. 생존은 **관측된
    사실**이어야 하므로, B 의 유한 관측일이 부호검정 해상도(``min_days``) 미만이면
    ``INCONCLUSIVE(survival_without_sample:<n>/<min>)`` 다.
    """
    days = _days(_BANKRUPT_N)
    a = _series([float("-inf")] + [None] * (_BANKRUPT_N - 1))

    absent = paired_block_bootstrap(a, {}, days=days, seed=1)
    assert absent.bankrupt_days_a == 1
    assert absent.n_days == 0
    assert absent.verdict == "INCONCLUSIVE"
    assert absent.verdict_reason == "survival_without_sample:0/7"

    # 몇 날은 봤지만 부호검정 해상도 미만 — 여전히 생존을 주장할 표본이 아니다.
    thin = paired_block_bootstrap(
        a, _series([None, 0.01, 0.02, 0.03]), days=days, seed=1
    )
    assert thin.verdict == "INCONCLUSIVE"
    assert thin.verdict_reason == "survival_without_sample:3/7"

    # 관측이 해상도를 넘으면 그 사실이 생존승을 만든다(위 대조군과 같은 파산 팔).
    survived = paired_block_bootstrap(
        a, _series([None] + [0.01] * 7), days=days, seed=1
    )
    assert survived.verdict == "PASS_BY_SURVIVAL"
    assert survived.verdict_reason == "bankrupt_arm:a"
