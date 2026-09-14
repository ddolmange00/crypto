"""Paired circular-block bootstrap over daily log returns (R4 §4 비교 계약).

두 정책 A·B 를 **같은 시장경로·공유자본·실행모델**로 돌렸을 때, 주 통계량은 KST 달력일
로그수익의 차 Δℓ_d = ℓ_d(B) − ℓ_d(A) 다(R4 §4 "측정 사다리"). 이 모듈은 그 Δ 열 하나에서
**단측 신뢰하한**을 내는 산출기이고, 판정 규칙은 셋뿐이다:

* ``PASS``          — lcb(단측 1−α) > 0. B 가 A 보다 낫다는 주장이 그 오류예산 안에서 선다.
* ``REJECT``        — ucb(단측 1−α) < 0. B 가 A 보다 **못하다**가 같은 예산 안에서 선다.
  (R4 실패경로 ①의 반증 형태 = "paired Δℓ 상한 ≤ 0". 여기서는 0 을 포함하지 않는 엄격 부등호로
  둔다 — 정확히 0 인 상한은 무차별이지 열등의 증거가 아니다.)
* ``INCONCLUSIVE``  — 그 밖 전부. 여기에는 **퇴화 표본**이 포함된다: 재표본 평균이 전부 같은
  값이면(pair 1 일, 또는 모든 Δ 가 동일) 구간은 신뢰구간이 아니라 점이므로 어떤 부호도
  판정 근거가 아니다. 그 상태에서 ``ucb < 0`` 을 REJECT 로 읽으면 **하루짜리 표본으로 정책
  열등을 선언**하게 된다(2026-09-08 실측으로 잡힌 실패).

왜 **블록** 부트스트랩인가: 일 로그수익은 독립이 아니다(포지션이 날을 넘고, 레짐이 며칠씩
간다). i.i.d. 재표본은 그 의존을 지워 구간을 좁게 만들고 = 없는 유의성을 만든다. 순환 블록
(circular block, Politis–Romano)은 길이 b 의 연속 조각을 감싸서 뽑으므로 b 안의 의존은
보존되고, 모든 원소가 같은 확률로 뽑혀 표본 평균이 편향되지 않는다.

**블록 길이 규칙은 선언이고 자동 추정이 아니다**: ``b = max(1, round(n^(1/3)))``. 데이터로
b 를 고르면 그 선택 자체가 자유도가 되어(같은 데이터를 두 번 쓰는 것) 하한이 낙관 쪽으로
휜다. 규칙을 고정하고 결과에 ``block_length`` 를 실어, 다른 b 로 본 결과는 **다른 시험**으로
기록되게 한다(호출자가 명시로 주면 그 값을 쓰되 결과가 그것을 인용한다).

**파산은 평균에 섞지 않되, 판정을 지배한다**: 계좌가 0 이 되는 날의 로그수익은 −∞ 이고
(R4 §4 "log 0 = −∞ 를 유한 페널티로 바꾸지 않는다") 유한 평균의 표본이 될 수 없다. 그런 날은
pair 에서 빠지고 ``bankrupt_days_a``/``bankrupt_days_b`` 가 센다. 그러나 **세는 것만으로는
부족했다**: 구판은 파산일을 빼고 나머지 날의 평균으로 판정했으므로 마지막 날 파산한 B 가
앞선 날의 +Δ 로 ``PASS`` 를 살 수 있었다(2026-09-08 실측: 30 일 표본에서 lcb=0.02 → PASS,
bankrupt_days=1). 그것은 생존편향이고 DESIGN §15.4 의 "전체 달력일·**파산 포함**" 위반이다.
파산은 통계량이 아니라 **terminal 결과**이므로 부호 판정보다 앞선다:

* B 파산 → ``REJECT``(``bankrupt_arm:b``). 자본을 잃은 정책이 이긴 것이 될 수 없다.
* A 파산·B 생존 → ``PASS_BY_SURVIVAL``(``bankrupt_arm:a``). 이것은 통계적 PASS 와 **다른
  사실**이다(구간이 0 을 넘었기 때문이 아니라 상대가 죽었기 때문이다) — 같은 라벨로 섞으면
  승격 심사가 "α 예산 안에서 우월"과 "상대가 파산"을 구분하지 못한다. 단 **생존은 관측된
  사실이어야 한다**: B 의 유한 관측일이 ``min_days`` 미만이면 그것은 생존이 아니라 표본
  부재이므로 ``INCONCLUSIVE``(``survival_without_sample:<n>/<min>``)다 — 구판은 B 가 전부
  결측(``n_days=0``)이어도 생존승을 냈다(2026-09-08 R2 검수 S1).
* 둘 다 파산 → ``INCONCLUSIVE``(``bankrupt_arm:both``). 비교가 성립하지 않는다.

**표본이 부호를 낼 해상도부터 가진다**: 귀무 하에서 n 일의 Δ 가 전부 같은 부호일 확률은
0.5^n 이다. 그 값이 α 보다 크면 "전부 양수"는 α 예산 안에서 아무것도 증명하지 못하므로,
pair 가 ``min_days = ceil(log2(1/α))`` 미만인 결과는 부트스트랩 구간과 무관하게
``INCONCLUSIVE``(``n_days_below_sign_resolution:<n>/<min>``)다. α=0.0125 → 7 일. 이 하한은
하드코딩이 아니라 **부호검정 해상도에서 유도**된 값이다(2026-09-08 실측: n=2·Δ={0.01,0.03}
에서 구판이 lcb=0.01 → ``PASS``).

**가설은 한쪽이다**: 한 산출에서 PASS(하한>0)와 REJECT(상한<0)를 동시에 판정하면 총 오류예산이
2α 가 된다. 호출자가 ``alternative`` 로 어느 쪽을 묻는지 선언하고(``"greater"`` = "B 가 더
낫다", ``"less"`` = "B 가 더 못하다"), 판정은 **그 한쪽 경계만** 읽는다. 반대쪽 경계도 결과에
실리지만 그것은 정보이지 판정 근거가 아니다(§15.4 단계당 α 단측).

난수는 ``random.Random(seed)`` 하나뿐이다(전역 상태 미사용) — 같은 (a, b, days, seed) 는 같은
숫자를 낸다.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from datetime import date
from typing import Dict, Mapping, Optional, Sequence, Tuple

#: 단계당 오류예산 (DESIGN_V2_REBUILD §15.4 측정 사다리 — 단측).
DEFAULT_ALPHA = 0.0125
#: 기본 재표본 수. 하한의 몬테카를로 오차가 판정을 흔들지 않을 만큼 크고(1e4), 30 일 창에서
#: 수십 ms 로 끝난다.
DEFAULT_RESAMPLES = 10_000
#: 순환 블록 길이 규칙 (선언 — 자동 추정 금지). n^(1/3) 은 블록 부트스트랩의 표준 차수다.
BLOCK_LENGTH_RULE = "circular:b=max(1, round(n**(1/3)))"

VERDICT_PASS = "PASS"
VERDICT_REJECT = "REJECT"
VERDICT_INCONCLUSIVE = "INCONCLUSIVE"
#: A 가 파산하고 B 가 살아남았다 — 통계적 PASS 와 **섞지 않기 위한** 별도 값.
VERDICT_PASS_BY_SURVIVAL = "PASS_BY_SURVIVAL"

#: 단측 가설. ``greater`` = "B − A > 0" 을 묻는다(판정 경계 = 하한), ``less`` = "B − A < 0"
#: 을 묻는다(판정 경계 = 상한).
ALTERNATIVE_GREATER = "greater"
ALTERNATIVE_LESS = "less"
ALTERNATIVES = (ALTERNATIVE_GREATER, ALTERNATIVE_LESS)


def minimum_sign_resolution_days(alpha: float) -> int:
    """부호검정 해상도가 요구하는 최소 pair 일수 = ``ceil(log2(1/alpha))``.

    귀무(Δ 의 부호가 동전) 하에서 n 일이 전부 같은 부호일 확률은 0.5^n 이다. 그 확률이 α 이하가
    되는 가장 작은 n 이 "전부 같은 부호"가 α 예산 안에서 증거가 되기 시작하는 지점이고, 그보다
    짧은 창은 부트스트랩 구간이 무엇을 말하든 판정 재료가 없다. 상수를 고르지 않고 α 에서
    **유도**하므로 오류예산을 바꾸면 하한도 함께 움직인다.
    """
    if not 0.0 < alpha < 1.0:
        raise PairedBlockRefused("alpha must be in (0, 1) to derive a sign resolution")
    return max(1, math.ceil(math.log(1.0 / alpha, 2)))


class PairedBlockRefused(ValueError):
    """입력이 계약을 어긴다 — 조용한 기본값 대신 큰 실패."""


@dataclass(frozen=True)
class PairedBlockResult:
    """한 번의 paired block 비교 결과 — 판정과 **그 판정을 만든 좌표 전량**."""

    #: 평균 Δℓ_d (B − A). pair 가 없으면 ``None``.
    mean_diff: Optional[float]
    #: 단측 1−α 신뢰하한 (재표본 평균 분포의 α 분위수).
    lcb_one_sided: Optional[float]
    #: 단측 1−α 신뢰상한 (재표본 평균 분포의 1−α 분위수).
    ucb_one_sided: Optional[float]
    #: 실제로 쓴 순환 블록 길이.
    block_length: int
    #: 실제로 돈 재표본 수.
    resamples: int
    #: pair 가 성립한 날 수 (= 재표본의 n).
    n_days: int
    #: 양쪽 중 한쪽이라도 파산 terminal 이라 pair 에서 제외한 날 수.
    bankrupt_days: int
    #: 양쪽 중 한쪽에만 있거나 결측이라 pair 가 성립하지 않은 날 수.
    unpaired_days: int
    seed: int
    alpha: float
    verdict: str
    #: 블록 길이가 어떻게 정해졌는지 (규칙 문자열 또는 ``"explicit"``).
    block_length_rule: str
    #: A 가 파산 terminal 이었던 날 수 (판정을 지배한다 — 통계량이 아니다).
    bankrupt_days_a: int = 0
    #: B 가 파산 terminal 이었던 날 수.
    bankrupt_days_b: int = 0
    #: 이 판정이 물은 단측 가설 (``greater``/``less``).
    alternative: str = ALTERNATIVE_GREATER
    #: 부호검정 해상도가 요구한 최소 pair 일수 (α 에서 유도).
    minimum_days: int = 0
    #: 왜 이 verdict 인가 — 통계적 판정이면 빈 문자열.
    verdict_reason: str = ""

    def as_document(self) -> Dict[str, object]:
        return dict(sorted(asdict(self).items()))


def _finite(value: object) -> Optional[float]:
    """유한 실수면 그 값, 아니면 ``None`` (bool 은 수치가 아니다)."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _is_bankrupt(value: object) -> bool:
    """파산 terminal 표기 — ``-inf`` 또는 ``float("-inf")`` 로 실린 날."""
    return isinstance(value, float) and math.isinf(value) and value < 0.0


def default_block_length(count: int) -> int:
    """:data:`BLOCK_LENGTH_RULE` 의 유일한 구현 — 다른 모듈도 이 함수를 부른다.

    2026-09-09(S10) 공개: ``learn/cross_symbol_predictive`` 가 같은 순환 블록 규칙으로 구간을
    내면서 식을 한 벌 더 적으면, 같은 데이터에서 두 개의 다른 블록 길이(= 다른 하한)가 나온다.
    규칙 문자열과 그 구현은 한 자리에 있어야 그 사고가 구조적으로 불가능하다.
    """
    return max(1, int(round(count ** (1.0 / 3.0))))


def _quantile(ordered: Sequence[float], q: float) -> float:
    """Type-7 선형보간 분위수 (``learn/excursion_stats.quantile`` 과 같은 정의)."""
    if not ordered:
        raise PairedBlockRefused("quantile of an empty sample")
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[int(position)])
    weight = position - lower
    return float(ordered[lower] * (1.0 - weight) + ordered[upper] * weight)


def paired_block_bootstrap(
    a: Mapping[date, object],
    b: Mapping[date, object],
    *,
    days: Sequence[date],
    alpha: float = DEFAULT_ALPHA,
    block_length: Optional[int] = None,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int,
    alternative: str = ALTERNATIVE_GREATER,
) -> PairedBlockResult:
    """Δℓ_d = b[d] − a[d] 의 순환 블록 부트스트랩 단측 구간과 판정.

    ``a``/``b`` = KST 달력일 → 그 날의 로그수익 ℓ_d. 값 규약:

    * 유한 실수 = 그 날의 ℓ_d.
    * ``float("-inf")`` = **파산 terminal**(계좌 0). 그 날은 pair 에서 빠지고 ``bankrupt_days``
      가 센다 — 유한 평균에 섞지 않는다(R4 §4).
    * ``None``/키 부재/비유한 = **결측**. 0 으로 채우지 않는다(무거래일의 0 과 "자정 평가를 못
      한 날"은 다른 사실이다) — ``unpaired_days`` 가 센다.

    ``days`` = 비교 창의 **전체 KST 달력일**(무거래일 포함). 양쪽에 유한값이 있는 날만 pair 가
    되고, 그 순서가 블록의 시간축이므로 오름차순 정렬해 쓴다.

    ``alternative`` = 묻는 단측 가설. 판정은 그 한쪽 경계만 읽고 반대쪽은 정보 필드다(총 오류
    예산 = α). 파산 팔이 있으면 그 사실이 부호 판정보다 앞선다(모듈 docstring).
    """
    if alternative not in ALTERNATIVES:
        raise PairedBlockRefused(
            f"alternative must be one of {ALTERNATIVES} (the judged side is declared, "
            "not inferred — a two-sided read of a one-sided budget spends 2α)"
        )
    if not 0.0 < alpha < 0.5:
        raise PairedBlockRefused("alpha must be in (0, 0.5)")
    if resamples < 1:
        raise PairedBlockRefused("resamples must be >= 1")
    if block_length is not None and block_length < 1:
        raise PairedBlockRefused("block_length must be >= 1 when given")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise PairedBlockRefused("seed must be an int (determinism contract)")

    ordered_days = sorted(set(days))
    if len(ordered_days) != len(list(days)):
        # 같은 날을 두 번 세면 그 날의 가중치가 두 배가 된다 — 조용히 중복 제거하지 않는다.
        raise PairedBlockRefused("days must not repeat a calendar day")

    diffs: list = []
    bankrupt = 0
    bankrupt_a = 0
    bankrupt_b = 0
    unpaired = 0
    #: B 가 **살아 있는 것을 실제로 본** 날 수 — 생존승의 표본(A 가 결측·파산인 날도 포함한다:
    #: 그 날 B 가 살아 있었다는 사실은 pair 여부와 무관하다).
    finite_b = 0
    for day in ordered_days:
        left_raw = a.get(day)
        right_raw = b.get(day)
        left_dead = _is_bankrupt(left_raw)
        right_dead = _is_bankrupt(right_raw)
        if not right_dead and _finite(right_raw) is not None:
            finite_b += 1
        if left_dead or right_dead:
            bankrupt += 1
            bankrupt_a += 1 if left_dead else 0
            bankrupt_b += 1 if right_dead else 0
            continue
        left = _finite(left_raw)
        right = _finite(right_raw)
        if left is None or right is None:
            unpaired += 1
            continue
        diffs.append(right - left)

    count = len(diffs)
    minimum_days = minimum_sign_resolution_days(alpha)
    # 파산은 통계량이 아니라 terminal 결과다 — 부호 판정보다 **앞선다**(모듈 docstring).
    terminal_verdict, terminal_reason = _bankrupt_verdict(
        bankrupt_a, bankrupt_b, finite_days_b=finite_b, minimum_days=minimum_days
    )
    resolved_block = block_length if block_length is not None else default_block_length(count)
    rule = "explicit" if block_length is not None else BLOCK_LENGTH_RULE
    if count == 0:
        return PairedBlockResult(
            mean_diff=None,
            lcb_one_sided=None,
            ucb_one_sided=None,
            block_length=max(1, resolved_block),
            resamples=resamples,
            n_days=0,
            bankrupt_days=bankrupt,
            unpaired_days=unpaired,
            seed=seed,
            alpha=alpha,
            verdict=terminal_verdict or VERDICT_INCONCLUSIVE,
            block_length_rule=rule,
            bankrupt_days_a=bankrupt_a,
            bankrupt_days_b=bankrupt_b,
            alternative=alternative,
            minimum_days=minimum_days,
            verdict_reason=terminal_reason or "no_paired_days",
        )

    mean_diff = sum(diffs) / count
    # 블록이 표본보다 길면 재표본이 원 표본의 순환 사본 하나로 굳어 분산이 0 이 된다 —
    # 표본 길이로 잘라 "그 표본에서 가능한 가장 긴 블록"으로 둔다(그 사실은 결과가 싣는다).
    resolved_block = min(max(1, resolved_block), count)
    blocks_per_resample = math.ceil(count / resolved_block)

    rng = random.Random(seed)
    means: list = []
    for _ in range(resamples):
        total = 0.0
        taken = 0
        for _block in range(blocks_per_resample):
            start = rng.randrange(count)
            for offset in range(resolved_block):
                if taken >= count:
                    break
                total += diffs[(start + offset) % count]
                taken += 1
            if taken >= count:
                break
        means.append(total / count)
    means.sort()

    lcb = _quantile(means, alpha)
    ucb = _quantile(means, 1.0 - alpha)
    if terminal_verdict is not None:
        # 살아남은 날의 구간은 계속 싣는다(정보) — 판정만 파산이 가져간다.
        verdict, reason = terminal_verdict, terminal_reason
    elif count < minimum_days:
        # 부호검정 해상도 미만 — 재표본 구간이 무엇을 말하든 판정 재료가 없다.
        verdict = VERDICT_INCONCLUSIVE
        reason = f"n_days_below_sign_resolution:{count}/{minimum_days}"
    elif ucb <= lcb:
        # **퇴화 표본은 판정하지 않는다.** 재표본 평균이 전부 같은 값이면 그 구간은 신뢰구간이
        # 아니라 **점 하나**이고, 그때 ``ucb < 0`` 은 "B 가 열등하다"가 아니라 "차이의 산포를
        # 잴 재료가 없다"는 뜻이다. 가장 흔한 원인은 pair 가 1 일뿐인 짧은 창이고(순환 재표본이
        # 그 하루를 반복해 뽑을 뿐이다), 모든 날의 Δ 가 정확히 같은 경우도 같다.
        # 실측 발견(2026-09-08 A/B 1회 실행): n_days=1 에서 lcb=ucb=mean 이 되어 **REJECT** 가
        # 나왔다 — 하루짜리 표본으로 정책 열등을 선언하는 것은 이 산출기가 막아야 할 바로 그
        # 거짓 판정이다.
        verdict = VERDICT_INCONCLUSIVE
        reason = "degenerate_resample_interval"
    elif alternative == ALTERNATIVE_GREATER:
        # 묻는 것은 "B 가 더 낫다" 하나 — 상한은 결과에 실리지만 판정하지 않는다.
        verdict = VERDICT_PASS if lcb > 0.0 else VERDICT_INCONCLUSIVE
        reason = "" if lcb > 0.0 else "lower_bound_not_above_zero"
    else:
        verdict = VERDICT_REJECT if ucb < 0.0 else VERDICT_INCONCLUSIVE
        reason = "" if ucb < 0.0 else "upper_bound_not_below_zero"
    return PairedBlockResult(
        mean_diff=mean_diff,
        lcb_one_sided=lcb,
        ucb_one_sided=ucb,
        block_length=resolved_block,
        resamples=resamples,
        n_days=count,
        bankrupt_days=bankrupt,
        unpaired_days=unpaired,
        seed=seed,
        alpha=alpha,
        verdict=verdict,
        block_length_rule=rule,
        bankrupt_days_a=bankrupt_a,
        bankrupt_days_b=bankrupt_b,
        alternative=alternative,
        minimum_days=minimum_days,
        verdict_reason=reason,
    )


def _bankrupt_verdict(
    bankrupt_a: int,
    bankrupt_b: int,
    *,
    finite_days_b: int,
    minimum_days: int,
) -> Tuple[Optional[str], str]:
    """파산 팔이 만드는 terminal 판정 — 없으면 ``(None, "")``.

    ``finite_days_b`` = B 가 살아 있는 것을 본 날 수. A 파산으로 생존승을 주려면 그 수가
    부호검정 해상도(``minimum_days``) 이상이어야 한다 — 아무 날도 관측되지 않은 정책은
    "살아남은" 것이 아니라 **본 적이 없는** 것이다(2026-09-08 R2 검수 S1).
    """
    if bankrupt_a and bankrupt_b:
        return VERDICT_INCONCLUSIVE, "bankrupt_arm:both"
    if bankrupt_b:
        return VERDICT_REJECT, "bankrupt_arm:b"
    if bankrupt_a:
        if finite_days_b < minimum_days:
            return (
                VERDICT_INCONCLUSIVE,
                f"survival_without_sample:{finite_days_b}/{minimum_days}",
            )
        return VERDICT_PASS_BY_SURVIVAL, "bankrupt_arm:a"
    return None, ""


__all__ = [
    "ALTERNATIVES",
    "ALTERNATIVE_GREATER",
    "ALTERNATIVE_LESS",
    "BLOCK_LENGTH_RULE",
    "default_block_length",
    "DEFAULT_ALPHA",
    "DEFAULT_RESAMPLES",
    "PairedBlockRefused",
    "PairedBlockResult",
    "VERDICT_INCONCLUSIVE",
    "VERDICT_PASS",
    "VERDICT_PASS_BY_SURVIVAL",
    "VERDICT_REJECT",
    "minimum_sign_resolution_days",
    "paired_block_bootstrap",
]
