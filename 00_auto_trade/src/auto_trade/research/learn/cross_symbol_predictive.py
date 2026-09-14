"""교차심볼 예측력 채점기 — 패밀리 ③ 의 **두 가설을 따로** 재는 순수 함수들 (S10).

DESIGN_V2_REBUILD §6 패밀리 ③ 행(F4 "RS 순위와 lead-lag 는 다른 가설")이 요구하는 것은
"교차심볼에 엣지가 있나" 하나짜리 답이 아니라 **서로 다른 두 주장**의 개별 채점이다:

* **H_RS (횡단면 상대강도)** — t 시점의 RS 순위가 이후 h 구간의 **앵커 대비 초과수익**을
  예측한다. 신호는 순위(서수)이고 소비처는 배분의 μ tilt 이므로, 여기서 재는 것은
  ``risk.joint_allocation.conditional_mu_adjustment`` 가 실제로 곱하는 **방향 점수 ∈ [-1,+1]**
  와 그 이후 수익의 관계다.
* **H_LL (BTC 선행·알트 지연)** — **공통 beta 를 제거한 뒤**의 알트 잔차를 ``r_anchor(t-k)``
  가 예측한다. beta 제거가 없으면 "알트가 BTC 를 따라 움직인다"는 동시성 사실이 앵커의
  자기상관을 타고 지연 상관으로 새어 들어와, lead-lag 가 **없는 패널에서도** 유의한 지연
  상관이 나온다(합성 검정 (a) 가 정확히 이 경로를 잠근다).

이 모듈은 **채점기만** 소유한다 — 데이터 적재·격자 선택·판정 문장은 호출자
(``scripts/analysis/rs_leadlag_study.py``) 소관이고, 여기에는 시계·I/O·전역 난수가 없다.

**격자에서 최대치를 고르지 않는다.** ``observe/macro_relation._estimate`` 는 lag 격자에서
``max|corr|`` 하나를 골라 그것을 추정치로 싣는다(그 모듈의 용도에서는 진단 표시값이다). 같은
식을 여기서 복제하면 K 개의 시험 중 최대를 고른 값에 K 를 모르는 신뢰구간이 붙는다 —
§15.4 다중시험 그대로다. 그래서 :func:`lagged_correlation_grid` 는 **격자 전량**을 각자의
구간과 함께 돌려주고, 어느 k 가 "그" k 인지는 호출자가 **보정된 α**(:func:`family_alpha`)로
판정한다.

**구간은 순환 블록 부트스트랩**이다(``learn/paired_block`` 과 같은 규칙·같은 난수 규약):
표본은 하나의 테이프이고 이웃한 관측은 독립이 아니다. i.i.d. 재표본은 그 의존을 지워
구간을 좁히고 = 없는 유의성을 만든다. 블록 길이는 ``paired_block.BLOCK_LENGTH_RULE``
(``b = max(1, round(n**(1/3)))``) 를 **그 모듈의 함수 그대로** 쓴다 — 규칙이 두 벌이 되면
같은 데이터에서 두 개의 다른 하한이 나온다.

**α 규약**: 이 모듈의 ``alpha`` 는 **꼬리당** 예산이다. 구간은 ``[alpha, 1-alpha]`` 분위수라
그 **하한은 단측 1−α 하한과 같은 수**이고, "하한 > 0" 판정은 정확히 §15.4 의 단측 예산
(기본 ``paired_block.DEFAULT_ALPHA`` = 0.0125)만 쓴다. 양측 판정에는 호출자가
``family_alpha(..., tails=2)`` 로 양쪽 꼬리에 예산을 나누어야 한다.

**n_eff** 는 ``risk.joint_allocation.effective_sample_size`` (AR(1) 할인)를 그대로 부른다.
완전한 블록 수로도 할인하고, S05의 ``ceil(log2(1/alpha))`` 해상도 미만이면 판정하지 않는다.
이 하한은 필요조건이며 부트스트랩의 유한표본 오류율을 보장하는 충분조건은 아니다.

알려진 이웃(§3-J, 침묵 금지): ``observe/macro_relation._pearson`` 은 같은 상관식의 private
쌍둥이다. 그것을 import 하지 않는 이유는 방향이다 — 01 관측층의 private 헬퍼를 09 학습층이
끌어오면 관측층의 내부 변경이 학습 통계를 조용히 바꾼다. 여기서는 :func:`pearson` 이
공개 계약이고, 두 구현이 같은 값을 낸다는 것은 우연이 아니라 **정의**(표준 표본상관)다.
"""

from __future__ import annotations

import math
import random
from array import array
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from auto_trade.research.learn.excursion_stats import quantile
from auto_trade.research.learn.paired_block import (
    BLOCK_LENGTH_RULE,
    DEFAULT_ALPHA,
    DEFAULT_RESAMPLES,
    default_block_length,
    minimum_sign_resolution_days,
)
from auto_trade.risk.joint_allocation import (
    ReturnObservation,
    effective_sample_size,
    synchronized_samples,
)

#: 명시 블록 길이를 준 결과가 인용하는 규칙 문자열 (``paired_block`` 과 같은 어휘).
EXPLICIT_BLOCK_RULE = "explicit"


class CrossSymbolRefused(ValueError):
    """입력이 계약을 어긴다 — 조용한 기본값 대신 큰 실패."""


def _finite(value: object) -> Optional[float]:
    """유한 실수면 그 값, 아니면 ``None`` (bool 은 수치가 아니다)."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def family_alpha(alpha: float, tests: int, *, tails: int = 1) -> float:
    """꼬리당 α = ``alpha / (tests * tails)``; 양측 판정에는 ``tails=2``.

    DSR/PBO 산출기는 이 저장소에 없다(``learn/acceptance`` 가 그 부재를 명시한다). 그러나
    "격자에서 하나를 골라 유의하다고 말한다"는 시험 수를 **아는** 상황이라 가장 단순한
    보정은 직접 계산된다. 보수적(가장 넓은 구간)이고 가정이 없다는 것이 이 선택의 근거다 —
    Bonferroni 는 시험들이 어떻게 상관돼 있든 family-wise 오류를 α 이하로 묶는다. 격자 크기는
    결과와 계보(trial 원장)에 **분모로** 실린다.
    """
    if not 0.0 < alpha < 0.5:
        raise CrossSymbolRefused("alpha must be in (0, 0.5)")
    if isinstance(tests, bool) or not isinstance(tests, int) or tests < 1:
        raise CrossSymbolRefused("tests must be an integer of at least 1")
    if isinstance(tails, bool) or not isinstance(tails, int) or tails not in (1, 2):
        raise CrossSymbolRefused("tails must be 1 or 2")
    return alpha / float(tests * tails)


# ── 부트스트랩 ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BootstrapInterval:
    """한 통계량의 점추정 + 순환 블록 부트스트랩 구간 + **그 구간을 만든 좌표 전량**."""

    #: 원표본의 통계량. 계산 불가(퇴화·표본부족)면 ``None``.
    point: Optional[float]
    #: 꼬리당 α 의 하한 = 단측 1−α 하한.
    lower: Optional[float]
    #: 1−α 분위수 상한 (정보 필드).
    upper: Optional[float]
    #: 관측 단위 수 (재표본의 n).
    n: int
    #: min(AR(1) 할인 유효표본수, 완전한 블록 수).
    n_eff: float
    block_length: int
    block_length_rule: str
    #: 요청한 재표본 수.
    resamples: int
    #: 통계량이 실제로 계산된 재표본 수 (퇴화 재표본은 빠진다).
    resamples_used: int
    seed: int
    #: 꼬리당 오류예산.
    alpha: float
    #: 재표본 분포가 한 점이거나 표본이 없어 **구간이 아니다** — 어떤 부호도 판정 근거가 아니다.
    degenerate: bool

    @property
    def block_count(self) -> int:
        """완전한 블록 수; 잘린 마지막 추첨은 독립 블록 하나로 올림하지 않는다."""
        return self.n // self.block_length

    @property
    def minimum_independent_observations(self) -> int:
        return minimum_sign_resolution_days(self.alpha)

    @property
    def resolution_sufficient(self) -> bool:
        return min(self.n_eff, self.block_count) >= self.minimum_independent_observations

    @property
    def positive_lower_bound(self) -> bool:
        """하한이 0 을 넘는가 — 계수 등재의 유일한 관문(퇴화 표본은 언제나 False)."""
        return self.resolution_sufficient and not self.degenerate and self.lower is not None and self.lower > 0.0

    @property
    def excludes_zero(self) -> bool:
        """구간이 0 을 품지 않는가 (양·음 어느 쪽이든)."""
        if not self.resolution_sufficient or self.degenerate or self.lower is None or self.upper is None:
            return False
        return self.lower > 0.0 or self.upper < 0.0

    def as_document(self) -> Dict[str, object]:
        return {
            "point": self.point,
            "lower": self.lower,
            "upper": self.upper,
            "n": self.n,
            "n_eff": self.n_eff,
            "block_count": self.block_count,
            "minimum_independent_observations": self.minimum_independent_observations,
            "resolution_sufficient": self.resolution_sufficient,
            "block_length": self.block_length,
            "block_length_rule": self.block_length_rule,
            "resamples": self.resamples,
            "resamples_used": self.resamples_used,
            "seed": self.seed,
            "alpha": self.alpha,
            "degenerate": self.degenerate,
        }


def _absent_interval(
    *, n: int, alpha: float, seed: int, resamples: int, block_length: int, rule: str
) -> BootstrapInterval:
    return BootstrapInterval(
        point=None,
        lower=None,
        upper=None,
        n=n,
        n_eff=0.0,
        block_length=block_length,
        block_length_rule=rule,
        resamples=resamples,
        resamples_used=0,
        seed=seed,
        alpha=alpha,
        degenerate=True,
    )


def circular_block_ci(
    units: Sequence[object],
    statistic: Callable[[Sequence[object]], Optional[float]],
    *,
    scalars: Sequence[float],
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    block_length: Optional[int] = None,
) -> BootstrapInterval:
    """``units`` 의 시간 순서를 보존하는 순환 블록 재표본으로 ``statistic`` 의 구간을 낸다.

    ``units`` = 시간 오름차순 관측 단위. 단위가 무엇인지는 호출자가 정한다 — 한 쌍(x, y)일
    수도, 한 시점의 **횡단면 전체**일 수도 있다(후자가 IC 의 단위다: 같은 시각의 심볼들을
    쪼개면 그 시각의 순위 구조가 사라진다).

    ``scalars`` = 각 단위의 대표 스칼라. n_eff 의 AR(1) 할인이 이 계열의 자기상관을 읽는다.
    길이는 ``units`` 와 같아야 한다 — 다르면 "몇 개의 독립 관측인가"를 다른 표본에서 답하는
    것이므로 거절한다.

    순환(circular) 인 이유: 길이 b 의 조각을 **감싸서** 뽑으면 모든 원소가 같은 확률로 뽑히고
    (끝이 덜 뽑히는 편향 없음) b 안의 시간 의존은 보존된다(Politis–Romano). 난수는
    ``random.Random(seed)`` 하나뿐이라 같은 (units, seed, resamples) 는 같은 숫자를 낸다.
    """
    if not 0.0 < alpha < 0.5:
        raise CrossSymbolRefused("alpha must be in (0, 0.5)")
    if resamples < 1:
        raise CrossSymbolRefused("resamples must be >= 1")
    if block_length is not None and (isinstance(block_length, bool) or not isinstance(block_length, int) or block_length < 1):
        raise CrossSymbolRefused("block_length must be >= 1 when given")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise CrossSymbolRefused("seed must be an int (determinism contract)")
    if len(scalars) != len(units):
        raise CrossSymbolRefused("scalars must carry one value per unit")

    count = len(units)
    resolved_block = block_length if block_length is not None else default_block_length(count)
    rule = EXPLICIT_BLOCK_RULE if block_length is not None else BLOCK_LENGTH_RULE
    if count == 0:
        return _absent_interval(
            n=0,
            alpha=alpha,
            seed=seed,
            resamples=resamples,
            block_length=resolved_block,
            rule=rule,
        )

    resolved_block = min(resolved_block, count)  # S05와 같은 명시 블록 clipping
    point = statistic(units)
    n_eff = min(effective_sample_size([[float(value)] for value in scalars]), float(count // resolved_block))
    if n_eff < minimum_sign_resolution_days(alpha):
        # S05에서 유도한 해상도 미만: 재추첨 횟수로 독립 관측을 만들 수 없다.
        return BootstrapInterval(
            point=point,
            lower=None,
            upper=None,
            n=count,
            n_eff=n_eff,
            block_length=resolved_block,
            block_length_rule=rule,
            resamples=resamples,
            resamples_used=0,
            seed=seed,
            alpha=alpha,
            degenerate=True,
        )

    rng = random.Random(seed)
    blocks = math.ceil(count / resolved_block)
    values: List[float] = []
    for _ in range(resamples):
        drawn: List[object] = []
        for _block in range(blocks):
            start = rng.randrange(count)
            for offset in range(resolved_block):
                drawn.append(units[(start + offset) % count])
        sample = statistic(drawn[:count])
        if sample is not None and math.isfinite(sample):
            values.append(float(sample))
    if not values:
        return BootstrapInterval(
            point=point,
            lower=None,
            upper=None,
            n=count,
            n_eff=n_eff,
            block_length=resolved_block,
            block_length_rule=rule,
            resamples=resamples,
            resamples_used=0,
            seed=seed,
            alpha=alpha,
            degenerate=True,
        )
    lower = quantile(values, alpha)
    upper = quantile(values, 1.0 - alpha)
    return BootstrapInterval(
        point=point,
        lower=lower,
        upper=upper,
        n=count,
        n_eff=n_eff,
        block_length=resolved_block,
        block_length_rule=rule,
        resamples=resamples,
        resamples_used=len(values),
        seed=seed,
        alpha=alpha,
        # 재표본 분포가 한 점이면 그것은 신뢰구간이 아니다 (``paired_block`` 과 같은 판정).
        degenerate=_resample_degenerate(values, count),
    )


def _resample_degenerate(values: Sequence[float], count: int) -> bool:
    """합산 순서의 상대 반올림 오차 O(n·eps)는 표본 분산의 증거가 아니다."""
    return math.isclose(max(values), min(values), rel_tol=count * math.ulp(1.0), abs_tol=0.0)


# ── 같은 재표본의 **정확한 빠른 경로** (충분통계) ────────────────────────────────────────
#
# :func:`circular_block_ci` 는 어떤 통계량이든 받는 일반 엔진이라 재표본마다 n 개의 단위를
# 다시 훑는다. 5 년 1 분봉 패널(n ~ 5e5)에 10 의 4 승 재표본을 곱하면 그것만으로 수십억 연산이라
# **실행이 불가능**하고, 실행할 수 없는 산출기는 "격자 전량 보고"를 못 지킨다.
#
# 상관·기울기·평균은 전부 **여섯 개의 합**(n, Σx, Σy, Σxx, Σyy, Σxy)의 함수다. 그래서 블록별
# 합을 한 번 만들어 두면 한 재표본의 값은 뽑힌 블록 수만큼의 덧셈으로 나온다 — O(n) 이 O(n/b)
# 가 된다. **뽑는 순서·개수·잘림은 일반 엔진과 글자 그대로 같다**(같은 ``random.Random(seed)``,
# 같은 ``ceil(n/b)`` 블록, 마지막 블록은 같은 길이로 잘림). 따라서 두 경로는 부동소수 합산 순서를
# 빼면 **같은 수**를 내고, 그 사실은 테스트가 잠근다(근사가 아니라 등가).


MOMENT_CORRELATION = "correlation"
MOMENT_SLOPE = "slope"
MOMENT_MEAN = "mean_y"
MOMENT_STATISTICS = (MOMENT_CORRELATION, MOMENT_SLOPE, MOMENT_MEAN)


@dataclass(frozen=True)
class MomentUnit:
    """한 재표본 단위의 충분통계 — 단위가 관측 1 개일 수도 횡단면 전체일 수도 있다."""

    count: float
    sum_x: float
    sum_y: float
    sum_xx: float
    sum_yy: float
    sum_xy: float

    @property
    def mean_y(self) -> float:
        return self.sum_y / self.count if self.count > 0 else 0.0


def moment_unit(xs: Sequence[float], ys: Sequence[float]) -> MomentUnit:
    """관측 묶음 하나의 충분통계 (길이가 다르면 거절 — 짝이 맞지 않는 표본이다)."""
    if len(xs) != len(ys):
        raise CrossSymbolRefused("moment unit needs paired x/y sequences")
    return MomentUnit(
        count=float(len(xs)),
        sum_x=float(sum(xs)),
        sum_y=float(sum(ys)),
        sum_xx=float(sum(value * value for value in xs)),
        sum_yy=float(sum(value * value for value in ys)),
        sum_xy=float(sum(x * y for x, y in zip(xs, ys))),
    )


def _moment_statistic(
    statistic: str,
    count: float,
    sum_x: float,
    sum_y: float,
    sum_xx: float,
    sum_yy: float,
    sum_xy: float,
) -> Optional[float]:
    """여섯 합에서 통계량 하나 — 분모가 0 이면 값을 지어내지 않고 ``None``."""
    if count <= 0.0:
        return None
    if statistic == MOMENT_MEAN:
        value = sum_y / count
        return value if math.isfinite(value) else None
    if count < 2.0:
        return None
    variance_x = sum_xx - sum_x * sum_x / count
    covariance = sum_xy - sum_x * sum_y / count
    # 충분통계의 빼기에서 소실된 분산(예: 같은 0.1 반복)은 0으로 취급한다.
    error_x = count * math.ulp(1.0) * (abs(sum_xx) + abs(sum_x * sum_x / count))
    if statistic == MOMENT_SLOPE:
        if variance_x <= error_x:
            return None
        value = covariance / variance_x
        return value if math.isfinite(value) else None
    variance_y = sum_yy - sum_y * sum_y / count
    error_y = count * math.ulp(1.0) * (abs(sum_yy) + abs(sum_y * sum_y / count))
    if variance_x <= error_x or variance_y <= error_y:
        return None
    value = covariance / math.sqrt(variance_x * variance_y)
    if not math.isfinite(value):
        return None
    return max(-1.0, min(1.0, value))


def _circular_window_sums(values: Sequence[float], length: int) -> array:
    """``s`` 에서 시작하는 길이 ``length`` 의 **순환** 창 합 — 전 시작점에 대해 O(n)."""
    count = len(values)
    prefix = array("d", [0.0] * (2 * count + 1))
    for position in range(2 * count):
        prefix[position + 1] = prefix[position] + float(values[position % count])
    return array("d", [prefix[start + length] - prefix[start] for start in range(count)])


def moment_block_ci(
    units: Sequence[MomentUnit],
    *,
    statistic: str,
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    block_length: Optional[int] = None,
) -> BootstrapInterval:
    """:func:`circular_block_ci` 와 **같은 재표본**의 충분통계 구현 (상관/기울기/평균).

    ``units`` 는 시간 오름차순이어야 한다(블록이 시간 의존을 보존하는 근거).
    """
    if statistic not in MOMENT_STATISTICS:
        raise CrossSymbolRefused(f"statistic must be one of {MOMENT_STATISTICS}")
    if not 0.0 < alpha < 0.5:
        raise CrossSymbolRefused("alpha must be in (0, 0.5)")
    if resamples < 1:
        raise CrossSymbolRefused("resamples must be >= 1")
    if block_length is not None and (isinstance(block_length, bool) or not isinstance(block_length, int) or block_length < 1):
        raise CrossSymbolRefused("block_length must be >= 1 when given")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise CrossSymbolRefused("seed must be an int (determinism contract)")

    count = len(units)
    resolved_block = block_length if block_length is not None else default_block_length(count)
    rule = EXPLICIT_BLOCK_RULE if block_length is not None else BLOCK_LENGTH_RULE
    if count == 0:
        return _absent_interval(
            n=0,
            alpha=alpha,
            seed=seed,
            resamples=resamples,
            block_length=resolved_block,
            rule=rule,
        )

    resolved_block = min(resolved_block, count)
    totals = [
        sum(unit.count for unit in units),
        sum(unit.sum_x for unit in units),
        sum(unit.sum_y for unit in units),
        sum(unit.sum_xx for unit in units),
        sum(unit.sum_yy for unit in units),
        sum(unit.sum_xy for unit in units),
    ]
    point = _moment_statistic(statistic, *totals)
    n_eff = min(effective_sample_size([[unit.mean_y] for unit in units]), float(count // resolved_block))
    if n_eff < minimum_sign_resolution_days(alpha):
        return BootstrapInterval(
            point=point,
            lower=None,
            upper=None,
            n=count,
            n_eff=n_eff,
            block_length=resolved_block,
            block_length_rule=rule,
            resamples=resamples,
            resamples_used=0,
            seed=seed,
            alpha=alpha,
            degenerate=True,
        )

    blocks = math.ceil(count / resolved_block)
    tail_length = count - (blocks - 1) * resolved_block
    # 평균은 Σy 와 n 만 쓴다 — 나머지 네 축을 만들지 않는 것이 IC 격자의 실행 가능성이다.
    fields = (
        ("count", "sum_y")
        if statistic == MOMENT_MEAN
        else ("count", "sum_x", "sum_y", "sum_xx", "sum_yy", "sum_xy")
    )
    columns = {
        name: [getattr(unit, name) for unit in units] for name in fields
    }
    full = {name: _circular_window_sums(column, resolved_block) for name, column in columns.items()}
    tail = {name: _circular_window_sums(column, tail_length) for name, column in columns.items()}

    rng = random.Random(seed)
    values: List[float] = []
    for _ in range(resamples):
        sums = {name: 0.0 for name in fields}
        for _block in range(blocks - 1):
            start = rng.randrange(count)
            for name in fields:
                sums[name] += full[name][start]
        start = rng.randrange(count)
        for name in fields:
            sums[name] += tail[name][start]
        sample = _moment_statistic(
            statistic,
            sums["count"],
            sums.get("sum_x", 0.0),
            sums["sum_y"],
            sums.get("sum_xx", 0.0),
            sums.get("sum_yy", 0.0),
            sums.get("sum_xy", 0.0),
        )
        if sample is not None and math.isfinite(sample):
            values.append(float(sample))
    if not values:
        return BootstrapInterval(
            point=point,
            lower=None,
            upper=None,
            n=count,
            n_eff=n_eff,
            block_length=resolved_block,
            block_length_rule=rule,
            resamples=resamples,
            resamples_used=0,
            seed=seed,
            alpha=alpha,
            degenerate=True,
        )
    return BootstrapInterval(
        point=point,
        lower=quantile(values, alpha),
        upper=quantile(values, 1.0 - alpha),
        n=count,
        n_eff=n_eff,
        block_length=resolved_block,
        block_length_rule=rule,
        resamples=resamples,
        resamples_used=len(values),
        seed=seed,
        alpha=alpha,
        degenerate=_resample_degenerate(values, count),
    )


# ── 통계량 (순수 스칼라 함수) ───────────────────────────────────────────────────────────


def pearson(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """표본상관. 표본이 2 미만이거나 한쪽 분산이 0 이면 ``None``(값을 지어내지 않는다)."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    if max(xs) == min(xs) or max(ys) == min(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    dx = [value - mean_x for value in xs]
    dy = [value - mean_y for value in ys]
    sum_x2 = sum(value * value for value in dx)
    sum_y2 = sum(value * value for value in dy)
    if sum_x2 <= 0.0 or sum_y2 <= 0.0:
        return None
    value = sum(a * b for a, b in zip(dx, dy)) / math.sqrt(sum_x2 * sum_y2)
    return max(-1.0, min(1.0, value))


def _midranks(values: Sequence[float]) -> Tuple[float, ...]:
    """동점은 평균 순위 — Spearman 이 동점을 임의 순서로 깨지 않게 한다."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        shared = (position + end) / 2.0 + 1.0
        for index in range(position, end + 1):
            ranks[order[index]] = shared
        position = end + 1
    return tuple(ranks)


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """순위 상관 (동점 = 평균 순위). 값의 크기가 아니라 **순서**만 읽는다.

    IC 를 순위로 재는 이유: 신호가 서수(RS 순위)이고, 시점마다 수익의 스케일이 다르다.
    수준을 그대로 섞으면 변동성이 큰 시점이 통계량을 지배한다.
    """
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return pearson(_midranks(xs), _midranks(ys))


def ols_slope(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """``y = a + b·x`` 의 b. 표본이 2 미만이거나 x 분산이 0 이면 ``None``."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    if max(xs) == min(xs):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance = sum((value - mean_x) ** 2 for value in xs)
    if variance <= 0.0:
        return None
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = covariance / variance
    return slope if math.isfinite(slope) else None


# ── H_LL: 공통 beta 제거 + 지연 상관 격자 ───────────────────────────────────────────────


@dataclass(frozen=True)
class ResidualFit:
    """``target = intercept + beta·anchor + residual`` 의 창 내 OLS 적합."""

    beta: float
    intercept: float
    residuals: Tuple[float, ...]


def residualize_common_beta(
    anchor: Sequence[float], target: Sequence[float]
) -> Optional[ResidualFit]:
    """알트 수익에서 **동시점 앵커 성분**을 제거한 잔차 (창 내 OLS).

    왜 창 내 OLS 이고 ``estimate_covariance`` 의 Σ̂ 원소비가 아닌가(둘 중 하나 선택 — 근거):
    Σ̂ 는 Ledoit-Wolf **수축** 추정이다. 수축은 비대각 성분을 목표(스케일 단위행렬) 쪽으로
    당기므로 ``cov(i,anchor)/var(anchor)`` 로 만든 β 는 체계적으로 **0 쪽으로 축소**된다.
    축소된 β 로 뺀 잔차에는 공통 성분이 남고, 그 잔여 공통 성분이 앵커의 자기상관을 타고
    지연 상관으로 나타난다 — 즉 이 실험이 **제거하려는 바로 그 오염**을 수축이 되살린다.
    Σ̂ 의 수축은 역행렬을 안정화하려는 배분의 목적에 맞는 것이고, 여기서 필요한 것은
    표본에 대한 정확한 사영이다. (사영이므로 잔차와 **동시점** 앵커의 상관은 정확히 0 이다 —
    합성 검정은 그 자명한 칸이 아니라 k≥1 에서 오염 제거를 확인한다.)
    """
    if len(anchor) != len(target):
        raise CrossSymbolRefused("anchor and target must be the same length")
    if len(anchor) < 3:
        return None
    slope = ols_slope(anchor, target)
    if slope is None:
        return None
    mean_x = sum(anchor) / len(anchor)
    mean_y = sum(target) / len(target)
    intercept = mean_y - slope * mean_x
    residuals = tuple(y - (intercept + slope * x) for x, y in zip(anchor, target))
    return ResidualFit(beta=slope, intercept=intercept, residuals=residuals)


@dataclass(frozen=True)
class LagReading:
    """격자 한 칸 — 지연 ``lag`` 스텝에서의 상관과 그 구간."""

    lag: int
    interval: BootstrapInterval

    def as_document(self) -> Dict[str, object]:
        return {"lag": self.lag, **self.interval.as_document()}


def lagged_correlation_grid(
    anchor: Sequence[float],
    target: Sequence[float],
    *,
    lags: Sequence[int],
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    minimum_samples: int = 30,
    coordinates: Optional[Sequence[datetime]] = None,
    step: Optional[timedelta] = None,
) -> Tuple[LagReading, ...]:
    """``corr(target[t], anchor[t-k])`` 를 **격자 전량**에 대해 구간과 함께 낸다.

    선택이 없다 — 최대치를 고르지도, 유의한 칸만 남기지도 않는다. 격자의 크기가 곧
    다중시험의 분모이고, 그 분모는 결과에 실려야 한다(:func:`family_alpha`).

    ``lags`` 는 0 이상의 정수여야 한다. k=0 은 동시점이고, 공통 beta 를 제거한 잔차를 넣었다면
    그 칸은 **구성상 0** 이다(OLS 사영의 성질) — 그것이 제거가 실제로 일어났다는 확인이다.
    각 칸은 서로 다른 seed(``seed + lag``)로 재표본한다: 같은 seed 를 쓰면 격자 칸들의 몬테카를로
    오차가 같은 방향으로 묶여, 인접 칸의 차이가 데이터가 아니라 난수 때문에 작아 보인다.
    """
    if len(anchor) != len(target):
        raise CrossSymbolRefused("anchor and target must be the same length")
    if (coordinates is None) != (step is None):
        raise CrossSymbolRefused("coordinates and step must be supplied together")
    if coordinates is not None:
        if len(coordinates) != len(anchor):
            raise CrossSymbolRefused("one coordinate is required per panel row")
        require_regular_coordinates(coordinates, step=step)
    if not lags:
        raise CrossSymbolRefused("lags must not be empty")
    if any(isinstance(lag, bool) or not isinstance(lag, int) for lag in lags):
        raise CrossSymbolRefused("lags must be integers")
    ordered_lags = sorted(set(int(lag) for lag in lags))
    if ordered_lags[0] < 0:
        raise CrossSymbolRefused("lags must be non-negative")
    if minimum_samples < 2:
        raise CrossSymbolRefused("minimum_samples must be >= 2")

    readings: List[LagReading] = []
    for lag in ordered_lags:
        pairs = [
            (float(anchor[position - lag]), float(target[position]))
            for position in range(lag, len(target))
        ]
        if len(pairs) < minimum_samples:
            readings.append(
                LagReading(
                    lag=lag,
                    interval=_absent_interval(
                        n=len(pairs),
                        alpha=alpha,
                        seed=seed + lag,
                        resamples=resamples,
                        block_length=default_block_length(len(pairs)),
                        rule=BLOCK_LENGTH_RULE,
                    ),
                )
            )
            continue
        interval = moment_block_ci(
            [
                MomentUnit(
                    count=1.0,
                    sum_x=x,
                    sum_y=y,
                    sum_xx=x * x,
                    sum_yy=y * y,
                    sum_xy=x * y,
                )
                for x, y in pairs
            ],
            statistic=MOMENT_CORRELATION,
            alpha=alpha,
            resamples=resamples,
            seed=seed + lag,
        )
        readings.append(LagReading(lag=lag, interval=interval))
    return tuple(readings)


# ── H_RS: 횡단면 순위 → 이후 초과수익 ───────────────────────────────────────────────────


@dataclass(frozen=True)
class CrossSectionReading:
    """한 시점·한 심볼의 (신호, 이후 수익) 짝."""

    symbol: str
    #: 배분이 실제로 곱하는 방향 점수 ∈ [-1, +1] (``conditional_mu_adjustment`` 의 사상).
    signal: float
    #: 그 시점 이후 h 구간의 앵커 대비 초과수익 (가격 분수).
    forward: float


@dataclass(frozen=True)
class CrossSection:
    """한 시점의 횡단면 — 블록 재표본의 **단위**(같은 시각의 심볼들은 쪼개지 않는다)."""

    coordinate: datetime
    readings: Tuple[CrossSectionReading, ...]

    def __post_init__(self) -> None:
        if self.coordinate.tzinfo is None or self.coordinate.utcoffset() is None:
            raise CrossSymbolRefused("cross-section coordinate must be timezone-aware")


def section_rank_correlation(section: CrossSection) -> Optional[float]:
    """한 시점의 순위상관 — IC 의 시점별 항. 순위를 낼 수 없으면 ``None``."""
    if len(section.readings) < 2:
        return None
    return spearman(
        [reading.signal for reading in section.readings],
        [reading.forward for reading in section.readings],
    )


def section_moment_unit(section: CrossSection) -> MomentUnit:
    """한 시점의 (신호, 이후수익) 충분통계 — 풀링 기울기의 재표본 단위."""
    return moment_unit(
        [reading.signal for reading in section.readings],
        [reading.forward for reading in section.readings],
    )


def cross_sectional_ic(
    sections: Sequence[CrossSection],
    *,
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    step: Optional[timedelta] = None,
) -> BootstrapInterval:
    """시점별 순위상관의 평균(IC)과 그 구간 — 재표본 단위는 **시점**이다.

    순위상관이 정의되지 않는 시점(심볼 2 미만·신호 전부 동점)은 표본에서 **먼저** 빠진다.
    그 시점에는 통계량 자체가 없으므로 평균의 항이 될 수 없고, 표본에 남겨 두면 "IC 가 있는
    시점"의 수가 부풀려진다. 남은 시점 위에서 블록 재표본한다.
    """
    measured = [(section.coordinate, section_rank_correlation(section)) for section in sections]
    measured = [(coordinate, value) for coordinate, value in measured if value is not None]
    if step is not None:
        require_regular_coordinates([coordinate for coordinate, _ in measured], step=step)
    values = [value for _, value in measured]
    return moment_block_ci(
        [
            MomentUnit(count=1.0, sum_x=0.0, sum_y=value, sum_xx=0.0, sum_yy=value * value, sum_xy=0.0)
            for value in values
        ],
        statistic=MOMENT_MEAN,
        alpha=alpha,
        resamples=resamples,
        seed=seed,
    )


def pooled_signal_slope(
    sections: Sequence[CrossSection],
    *,
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    step: Optional[timedelta] = None,
) -> BootstrapInterval:
    """방향점수 1 단위당 이후 초과수익(가격 분수)의 기울기와 그 구간.

    이 값이 계수의 **스케일 후보**다. 다만 다이얼 ``allocation.conditional_tilt_r`` 의 단위는
    R(거래당 위험)이지 가격 분수가 아니다 — 06 의 R 분모는 다리별 ``risk_unit_fraction``
    (= ``|진입−스톱| / 진입``, ``app/opportunity_gate._intent_risk_unit_fraction``)이므로
    ``tilt_r = slope / risk_unit_fraction`` 이고, 그 분모는 이 오프라인 표본에 존재하지 않는다.
    변환 없이 이 기울기를 다이얼에 적으면 단위가 다른 수를 R 이라 부르는 것이다.
    """
    if step is not None:
        require_regular_coordinates([section.coordinate for section in sections], step=step)
    return moment_block_ci(
        [section_moment_unit(section) for section in sections],
        statistic=MOMENT_SLOPE,
        alpha=alpha,
        resamples=resamples,
        seed=seed,
    )


# ── 좌표 정렬 (no-lookahead 의 자리) ────────────────────────────────────────────────────


def require_regular_coordinates(coordinates: Sequence[datetime], *, step: timedelta) -> None:
    """위치 기반 lag/블록에 앞서 실제 경과시간을 검증한다. 결측 시계를 압축하지 않는다."""
    if step <= timedelta(0):
        raise CrossSymbolRefused("step must be positive")
    if any(at.tzinfo is None or at.utcoffset() is None for at in coordinates):
        raise CrossSymbolRefused("coordinates must be timezone-aware")
    for left, right in zip(coordinates, coordinates[1:]):
        if right - left != step:
            raise CrossSymbolRefused(f"irregular panel: {left.isoformat()} -> {right.isoformat()}; expected {step}")


def excess_forward_return(
    closes: Mapping[datetime, float],
    anchor_closes: Mapping[datetime, float],
    coordinate: datetime,
    *,
    horizon: timedelta,
) -> Optional[float]:
    """``coordinate`` 에서 ``coordinate + horizon`` 까지의 앵커 대비 초과수익.

    **이 함수가 lookahead 경계다.** 읽는 좌표는 정확히 두 개, ``t`` 와 ``t + horizon`` 이며
    둘 다 **마감봉의 close_time** 이다. 신호는 ``t`` 이하의 마감봉으로만 만들어지므로
    (호출자 계약), 여기서 t 이전을 읽는 경로는 없다. 네 좌표(심볼·앵커 × 시작·끝) 중 하나라도
    없으면 ``None`` — 가장 가까운 봉으로 대체하지 않는다: 뒤로 대체하면 다른 시장시간의
    수익을 같은 표본에 섞는 일이고, 앞으로 대체하면 미래를 읽는 일이다.
    """
    if horizon <= timedelta(0):
        raise CrossSymbolRefused("horizon must be positive")
    end = coordinate + horizon
    start_price = _finite(closes.get(coordinate))
    end_price = _finite(closes.get(end))
    anchor_start = _finite(anchor_closes.get(coordinate))
    anchor_end = _finite(anchor_closes.get(end))
    if start_price is None or end_price is None or anchor_start is None or anchor_end is None:
        return None
    if start_price <= 0.0 or anchor_start <= 0.0:
        return None
    return (end_price - start_price) / start_price - (anchor_end - anchor_start) / anchor_start


def build_cross_sections(
    signals: Mapping[datetime, Mapping[str, float]],
    closes_by_symbol: Mapping[str, Mapping[datetime, float]],
    *,
    anchor_symbol: str,
    horizon: timedelta,
) -> Tuple[CrossSection, ...]:
    """시점별 신호와 **그 시점 이후** 초과수익을 짝지어 횡단면을 만든다.

    ``signals[t][symbol]`` = t 시점에 t 이하의 마감봉만으로 만들어진 방향 점수(호출자 계약).
    짝이 되는 수익은 :func:`excess_forward_return` 이 t → t+horizon 에서만 읽는다. 앵커 자신은
    횡단면에 들어가지 않는다 — 초과수익의 기준이 앵커라 그 자리의 값은 항상 0 이고, 순위 상관에
    상수를 하나 섞는 일이다.

    수익을 못 읽은 심볼은 그 시점에서 **빠지고**(추정 금지), 심볼이 2 미만 남은 시점은
    횡단면이 아니므로 통째로 빠진다.
    """
    anchor = anchor_symbol.strip().upper()
    anchor_closes = closes_by_symbol.get(anchor)
    if not anchor_closes:
        return ()
    sections: List[CrossSection] = []
    for coordinate in sorted(signals):
        readings: List[CrossSectionReading] = []
        for symbol in sorted(signals[coordinate]):
            normalized = symbol.strip().upper()
            if normalized == anchor:
                continue
            closes = closes_by_symbol.get(normalized)
            if not closes:
                continue
            signal = _finite(signals[coordinate][symbol])
            if signal is None:
                continue
            forward = excess_forward_return(
                closes, anchor_closes, coordinate, horizon=horizon
            )
            if forward is None:
                continue
            readings.append(
                CrossSectionReading(symbol=normalized, signal=signal, forward=forward)
            )
        if len(readings) >= 2:
            sections.append(
                CrossSection(coordinate=coordinate, readings=tuple(readings))
            )
    return tuple(sections)


def step_returns(
    series: Sequence[Tuple[datetime, float]], *, step: timedelta
) -> Tuple[Tuple[datetime, float], ...]:
    """정확히 한 케이던스의 마감봉 분수수익만 남긴다. 중복 좌표는 배선 오류다."""
    if step <= timedelta(0):
        raise CrossSymbolRefused("step must be positive")
    ordered = sorted(series, key=lambda item: item[0])
    out: List[Tuple[datetime, float]] = []
    for position in range(1, len(ordered)):
        previous_at, previous = ordered[position - 1]
        current_at, current = ordered[position]
        if current_at == previous_at:
            raise CrossSymbolRefused("duplicate close coordinate")
        if current_at - previous_at != step:
            continue
        if previous <= 0.0:
            continue
        out.append((current_at, (current - previous) / previous))
    return tuple(out)


def synchronized_step_returns(
    closes_by_symbol: Mapping[str, Sequence[Tuple[datetime, float]]],
    *,
    symbols: Sequence[str],
    step: timedelta,
) -> Tuple[Tuple[datetime, ...], Tuple[Tuple[float, ...], ...]]:
    """모든 심볼이 **같은 좌표에서** 한 스텝 수익을 가진 행만 (공통 패널).

    ``risk.joint_allocation.synchronized_samples`` 를 그대로 쓴다 — 공통 패널의 정의가 두 벌이
    되면 06 이 상관을 재는 표본과 이 실험이 재는 표본이 달라진다. 보간은 없다(그 규칙은
    그 함수의 계약이다).
    """
    observations: List[ReturnObservation] = []
    wanted = [symbol.strip().upper() for symbol in symbols]
    for symbol in wanted:
        series = closes_by_symbol.get(symbol)
        if not series:
            continue
        for coordinate, value in step_returns(series, step=step):
            observations.append(
                ReturnObservation(symbol=symbol, coordinate=coordinate, value=value)
            )
    return synchronized_samples(observations, symbols=wanted)


__all__ = [
    "BootstrapInterval",
    "MOMENT_CORRELATION",
    "MOMENT_MEAN",
    "MOMENT_SLOPE",
    "MOMENT_STATISTICS",
    "MomentUnit",
    "CrossSection",
    "CrossSectionReading",
    "CrossSymbolRefused",
    "EXPLICIT_BLOCK_RULE",
    "LagReading",
    "ResidualFit",
    "build_cross_sections",
    "circular_block_ci",
    "cross_sectional_ic",
    "excess_forward_return",
    "family_alpha",
    "lagged_correlation_grid",
    "moment_block_ci",
    "moment_unit",
    "ols_slope",
    "pearson",
    "pooled_signal_slope",
    "residualize_common_beta",
    "require_regular_coordinates",
    "section_moment_unit",
    "section_rank_correlation",
    "spearman",
    "step_returns",
    "synchronized_step_returns",
]
