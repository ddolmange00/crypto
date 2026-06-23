"""BTC 도미넌스 기반 자금순환 단계 분류 (PDF §4.4).

PDF 자금순환 5단계:
- 1단계: BTC 강세 (도미넌스 상승, ~60%+)
- 2단계: ETH 강세 (BTC.D 하락 시작, ~55~60%)
- 3단계: 메이저 알트 (BTC.D ~50~55%)
- 4단계: 잡코인 시즌 (BTC.D <50%, "알트시즌")
- 5단계: 자금 BTC 회귀 (BTC.D 반등)

봇 적용: phase 분류만 제공(daily_bias_report 소비). ⚠️ 방향 가산점(long/short_bonus)은
2026-06-23 제거됨 — 방향=setup주도 도리(지지롱/저항숏)상 도미넌스 방향편향 가산점 금지 + 소비처 0(dead).
phase 는 시장국면 *맥락*으로만 쓰고 진입 방향을 가산점으로 밀지 않는다.

Refs: #4 PDF §4.4 자금순환, #13 BTC 도미넌스 데이터
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# 도미넌스 임계
_BTC_STRONG = 60.0       # ≥60: BTC 강세
_BTC_BALANCED_LOW = 55.0 # 55~60: ETH 강세 시작
_ETH_TRANSITION = 50.0   # 50~55: 메이저 알트 전환
# < 50: 잡코인 시즌


# 단계 상수
PHASE_BTC_STRONG = "btc_strong"          # 1단계
PHASE_ETH_STRONG = "eth_strong"          # 2단계
PHASE_MAJOR_ALT = "major_alt"            # 3단계
PHASE_ALT_SEASON = "alt_season"          # 4단계
PHASE_UNKNOWN = "unknown"                # 데이터 없음


@dataclass(frozen=True)
class DominancePhase:
    phase: str                 # PHASE_*
    btc_dominance_pct: float
    eth_dominance_pct: float
    description: str
    # R9/dormant-정리(2026-06-23): 방향 가산점(btc/eth_long_bonus·altcoin_favored·long/short_bonus_for)
    # 전부 제거 — 소비처 0(완전 dead) + 방향=setup주도 도리 위반(가산점 방향편향 금지). phase 분류만 유지
    # (daily_bias_report 소비). [[feedback_no_dormant_finish_and_integrate]]


def classify_phase(btc_dominance_pct: float, eth_dominance_pct: float) -> DominancePhase:
    """BTC.D / ETH.D → 자금순환 단계 분류 (단일 시점).

    BTC.D ≥60: BTC 강세
    55~60: ETH 강세 시작 (자금 BTC → ETH)
    50~55: 메이저 알트로 확산
    <50: 잡코인 시즌
    """
    btc = btc_dominance_pct
    eth = eth_dominance_pct

    if btc >= _BTC_STRONG:
        return DominancePhase(
            phase=PHASE_BTC_STRONG,
            btc_dominance_pct=btc,
            eth_dominance_pct=eth,
            description=f"BTC dominance {btc:.1f}% — BTC 강세 (1단계)",
        )
    if btc >= _BTC_BALANCED_LOW:
        return DominancePhase(
            phase=PHASE_ETH_STRONG,
            btc_dominance_pct=btc,
            eth_dominance_pct=eth,
            description=f"BTC {btc:.1f}% / ETH {eth:.1f}% — 자금 BTC→ETH (2단계)",
        )
    if btc >= _ETH_TRANSITION:
        return DominancePhase(
            phase=PHASE_MAJOR_ALT,
            btc_dominance_pct=btc,
            eth_dominance_pct=eth,
            description=f"BTC {btc:.1f}% — 메이저 알트 확산 (3단계)",
        )
    return DominancePhase(
        phase=PHASE_ALT_SEASON,
        btc_dominance_pct=btc,
        eth_dominance_pct=eth,
        description=f"BTC {btc:.1f}% — 알트시즌 (4단계)",
    )


def fetch_and_classify() -> Optional[DominancePhase]:
    """실시간 fetch + 분류 (CoinGecko /global 호출). 실패 시 None."""
    from engine.observe.scanner.coingecko_client import fetch_global
    g = fetch_global()
    if g is None:
        return None
    return classify_phase(g.btc_dominance_pct, g.eth_dominance_pct)
