"""Kelly Criterion 포지션 사이징 헬퍼 (Ref: #64).

Full Kelly: f* = (b·p - q) / b
- p = win rate (승률)
- q = 1 - p (패율)
- b = 평균 수익 R / 평균 손실 R (payoff ratio)

봇 적용 (Half Kelly 권장):
- Full Kelly는 변동성 크고 drawdown 깊음
- Half Kelly = f* / 2 → 변동성 60% 줄이고 기대수익 75% 유지
- 음수 Kelly → 진입하지 말 것 (시그널 자체 부적격)

사용 패턴:
- 백테스트 결과로 win_rate, avg_win_r, avg_loss_r 추출
- compute_kelly() → f* 계산
- f* × 0.5 (Half Kelly) × max_risk_per_trade_pct 적용

본 모듈은 헬퍼만 제공. 동적 risk_pct는 별도 통합 (운영자 선택).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class KellyResult:
    full_kelly: float       # f* (음수면 진입 X)
    half_kelly: float       # f* / 2 (권장)
    payoff_ratio: float     # b = avg_win / avg_loss
    win_rate: float
    sample_size: int


def compute_kelly(
    win_rate: float,
    avg_win_r: float,
    avg_loss_r: float,
    sample_size: int = 0,
) -> Optional[KellyResult]:
    """Win rate + payoff ratio → Kelly fraction.

    avg_win_r, avg_loss_r은 R 단위 (positive numbers).
    """
    if not (0 <= win_rate <= 1):
        return None
    if avg_win_r <= 0 or avg_loss_r <= 0:
        return None
    b = avg_win_r / avg_loss_r
    p = win_rate
    q = 1 - p
    full = (b * p - q) / b
    return KellyResult(
        full_kelly=full,
        half_kelly=full / 2.0,
        payoff_ratio=b,
        win_rate=win_rate,
        sample_size=sample_size,
    )


def kelly_from_trades(pnl_r_list: List[float], min_sample: int = 30) -> Optional[KellyResult]:
    """과거 거래의 PnL R 리스트 → Kelly 계산.

    Args:
        pnl_r_list: 각 거래의 R 배수 (양수=수익, 음수=손실)
        min_sample: 최소 거래 수 (통계 유의)

    Returns:
        KellyResult, sample 부족 시 None
    """
    if len(pnl_r_list) < min_sample:
        return None
    wins = [r for r in pnl_r_list if r > 0]
    losses = [-r for r in pnl_r_list if r < 0]
    if not wins or not losses:
        return None
    win_rate = len(wins) / len(pnl_r_list)
    avg_win = sum(wins) / len(wins)
    avg_loss = sum(losses) / len(losses)
    return compute_kelly(win_rate, avg_win, avg_loss, sample_size=len(pnl_r_list))


def recommended_risk_pct(
    kelly: KellyResult,
    cap_pct: float = 0.02,
    use_half_kelly: bool = True,
) -> float:
    """Kelly 결과 → 권장 risk_pct (0~cap_pct 범위).

    음수 Kelly → 0 (진입 X). Full Kelly가 너무 크면 cap_pct로 제한.
    """
    f = kelly.half_kelly if use_half_kelly else kelly.full_kelly
    if f <= 0:
        return 0.0
    return min(f, cap_pct)
