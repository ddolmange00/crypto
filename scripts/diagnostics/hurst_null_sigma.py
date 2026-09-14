"""Hurst R/S 귀무분포 재측정 — 밴드(``observe/conditions._HURST_TREND``/``_HURST_RANGE``)의 근거.

왜 스크립트인가: ``_HURST_NULL_SIGMA`` 는 "리터럴 하나"가 아니라 **특정 구성에서의 측정치**다
(창 길이 n, lag 격자 ``min_lag..max_lag_cap``, 추정기 = Anis-Lloyd 보정 R/S). 창을 옮기면 그
sigma 는 측정되지 않은 값이 되고, 밴드가 선언한 오탐율은 거짓이 된다. 그래서 창을 옮기는 슬라이스는
같은 절차를 **재현 가능하게** 다시 돌려 근거를 만들어야 한다(§3-A: 근거 없이 값 이동 금지).

절차(2026-08-10 원측정과 동일):
  1. i.i.d. Gaussian **로그 수익률** n 개를 draw 만큼 뽑는다(가격이 아니라 증분 — 가격을 넣으면
     R/S 가 H≈1 로 포화한다, ``indicators.hurst_from_closes`` 주석 참조).
  2. 각 draw 를 누적해 가격 경로로 만들고 ``hurst_from_closes`` 를 라이브와 **같은 진입점**으로
     호출한다(추정기를 여기서 다시 구현하지 않는다 — 두 곳이 다른 식을 갖는 순간 이 측정은 거짓).
  3. 표본 표준편차 = null sigma, 몬테카를로 표준오차 = sigma / sqrt(2*(draws-1)).
  4. 밴드 z 를 적용한 뒤 **실측 양측 오탐율**을 같은 draw 에서 센다(선언한 10% 와 대조).

사용:
    PYTHONPATH=00_auto_trade/src python3 scripts/diagnostics/hurst_null_sigma.py \
        --windows 480 512 1024 --draws 6000 --seed 20260913

결과 기록 = ``pipeline/results/session_20260913_upgrade_bundle/maps/hurst_null_sigma_remeasure.md``.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from typing import Sequence

from auto_trade.market_data.conditions import _HURST_BAND_Z, _HURST_MAX_LAG_CAP, _HURST_MIN_LAG
from auto_trade.market_data.indicators import hurst_from_closes


def _draw_closes(rng: random.Random, returns: int) -> list[float]:
    """i.i.d. Gaussian 로그 수익률 ``returns`` 개를 누적한 가격 경로(길이 returns+1)."""
    price = 100.0
    closes = [price]
    for _ in range(returns):
        price *= math.exp(rng.gauss(0.0, 0.01))
        closes.append(price)
    return closes


def measure(window: int, draws: int, seed: int) -> dict:
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(draws):
        value = hurst_from_closes(
            _draw_closes(rng, window), max_lag_cap=_HURST_MAX_LAG_CAP
        )
        if value is not None:
            values.append(value)
    sigma = statistics.stdev(values)
    median = statistics.median(values)
    mean = statistics.fmean(values)
    trend = 0.5 + _HURST_BAND_Z * sigma
    range_ = 0.5 - _HURST_BAND_Z * sigma
    outside = sum(1 for value in values if value > trend or value < range_)
    return {
        "returns_window": window,
        "draws": draws,
        "usable_draws": len(values),
        "seed": seed,
        "min_lag": _HURST_MIN_LAG,
        "max_lag_cap": _HURST_MAX_LAG_CAP,
        "null_sigma": sigma,
        "mc_standard_error": sigma / math.sqrt(2.0 * (len(values) - 1)),
        "null_median": median,
        "null_mean": mean,
        "band_z": _HURST_BAND_Z,
        "trend_threshold": trend,
        "range_threshold": range_,
        "measured_two_sided_false_positive_rate": outside / len(values),
    }


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=int, nargs="+", default=[480, 512, 1024])
    parser.add_argument("--draws", type=int, default=6000)
    parser.add_argument("--seed", type=int, default=20260913)
    args = parser.parse_args(argv)
    results = [measure(window, args.draws, args.seed) for window in args.windows]
    json.dump(results, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - operator entry point
    raise SystemExit(main(sys.argv[1:]))
