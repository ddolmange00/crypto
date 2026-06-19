"""IMP-024 — Hurst Exponent (Rescaled Range, R/S analysis).

시계열의 persistence 측정:
- H > 0.55 : trending (추세 지속)
- H < 0.45 : mean-reverting (역추세)
- 0.45~0.55 : random walk

용도:
- IMP-099 regime detector 보조 (ADX 외 추가 차원)
- TrendPullback vs MeanRevert preset 선택 근거

레퍼런스:
- Mandelbrot (1972), Lo (1991)
- 표준 구현: log(R/S) vs log(n) 회귀 기울기

§0-A: 임계 0.55/0.45는 학계 통념. 임의 박지 X — 함수 default 만 제공,
사용자가 직접 매핑 결정.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence


def hurst_exponent(series: Sequence[float], *, min_lag: int = 10, max_lag: int = 100) -> Optional[float]:
    """Rescaled Range 기반 Hurst exponent. None if 데이터 부족 or 계산 실패.

    Args:
        series: 가격(또는 log-price) 시계열
        min_lag/max_lag: lag 윈도우 범위 (조밀할수록 정밀, 짧을수록 빠름)

    Returns:
        H ∈ [0, 1] float or None.
    """
    n = len(series)
    if n < max_lag * 2:
        return None

    lags = list(range(min_lag, min(max_lag, n // 2) + 1))
    if len(lags) < 4:
        return None

    rs_values: list[float] = []
    log_lags: list[float] = []

    for lag in lags:
        # 분할: 시계열을 lag 길이 chunk로 분할
        chunks = [series[i:i + lag] for i in range(0, n - lag + 1, lag)]
        if not chunks:
            continue
        rs_chunk: list[float] = []
        for chunk in chunks:
            if len(chunk) < 2:
                continue
            mean = sum(chunk) / len(chunk)
            deviations = [x - mean for x in chunk]
            cumul = []
            s = 0.0
            for d in deviations:
                s += d
                cumul.append(s)
            rng = max(cumul) - min(cumul)
            variance = sum(d * d for d in deviations) / len(deviations)
            std = math.sqrt(variance) if variance > 0 else 0.0
            if std > 0 and rng > 0:
                rs_chunk.append(rng / std)
        if not rs_chunk:
            continue
        avg_rs = sum(rs_chunk) / len(rs_chunk)
        if avg_rs <= 0:
            continue
        rs_values.append(math.log(avg_rs))
        log_lags.append(math.log(lag))

    if len(rs_values) < 4:
        return None

    # 선형 회귀 기울기 (least squares)
    n_pts = len(rs_values)
    mean_x = sum(log_lags) / n_pts
    mean_y = sum(rs_values) / n_pts
    num = sum((log_lags[i] - mean_x) * (rs_values[i] - mean_y) for i in range(n_pts))
    den = sum((log_lags[i] - mean_x) ** 2 for i in range(n_pts))
    if den == 0:
        return None
    slope = num / den
    # clamp [0, 1] — 수치 오차 보정
    return max(0.0, min(1.0, slope))


def classify_hurst(h: Optional[float], *, trend_threshold: float = 0.55, revert_threshold: float = 0.45) -> str:
    """Hurst → 'trend'/'revert'/'random'/'unknown'."""
    if h is None:
        return "unknown"
    if h >= trend_threshold:
        return "trend"
    if h <= revert_threshold:
        return "revert"
    return "random"
