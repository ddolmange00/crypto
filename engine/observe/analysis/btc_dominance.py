"""BTC 도미넌스 기반 자금순환 단계 분류 (PDF §4.4).

PDF 자금순환 5단계:
- 1단계: BTC 강세 (도미넌스 상승, ~60%+)
- 2단계: ETH 강세 (BTC.D 하락 시작, ~55~60%)
- 3단계: 메이저 알트 (BTC.D ~50~55%)
- 4단계: 잡코인 시즌 (BTC.D <50%, "알트시즌")
- 5단계: 자금 BTC 회귀 (BTC.D 반등)

봇 적용 (보조 가산점, 차단 없음):
- 1단계 (BTC.D ≥60): BTC long +5
- 2단계 (BTC.D 55~60): BTC long +2, ETH long +3
- 3단계 (BTC.D 50~55): BTC long 0, ETH/메이저 long +3
- 4단계 (BTC.D <50): BTC long -3 (자금 빠짐), 알트 +5 → 현 봇은 BTC/ETH 위주이므로 BTC 진입 보수
- 5단계 (단계 시계열 누적 시 검출, 단일 시점에선 1단계와 구분 불가)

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
    btc_long_bonus: int        # BTCUSDT 롱 가산점
    eth_long_bonus: int        # ETHUSDT 롱 가산점
    altcoin_favored: bool      # SOL/XRP 등 알트에 우호적인 환경

    def long_bonus_for(self, symbol: str) -> int:
        """심볼별 롱 가산점."""
        sym = symbol.upper()
        if sym == "BTCUSDT":
            return self.btc_long_bonus
        if sym == "ETHUSDT":
            return self.eth_long_bonus
        if sym in ("SOLUSDT", "XRPUSDT") and self.altcoin_favored:
            return 3
        return 0

    def short_bonus_for(self, symbol: str) -> int:
        """IMP-092 (2026-05-24): 심볼별 숏 가산점.

        phase 별 정책:
        - PHASE_ALT_SEASON (BTC.D 약세): alt 자금 빠짐 → alt 숏 우호
        - PHASE_BTC_STRONG: BTC 강세 → BTC 숏 비우호
        - 기본: 0

        long_bonus 와 대칭이지만 보수 — default 0 (env 활성화 후만).
        """
        import os
        if os.environ.get("CRYPTO_DOMINANCE_SHORT_BIAS_ENABLED", "0") in ("0", "", "false"):
            return 0
        sym = symbol.upper()
        if self.phase == "alt_season":
            if sym in ("SOLUSDT", "XRPUSDT", "AVAXUSDT", "LINKUSDT", "ADAUSDT"):
                return 3   # alt 숏 우호
            if sym == "BTCUSDT":
                return -3  # BTC 숏 비우호 (자금 빠지면 BTC는 상대 강세)
        if self.phase == "btc_strong":
            if sym == "BTCUSDT":
                return -5  # BTC 강세 → BTC 숏 강한 비우호
        return 0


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
            btc_long_bonus=5,
            eth_long_bonus=0,
            altcoin_favored=False,
        )
    if btc >= _BTC_BALANCED_LOW:
        return DominancePhase(
            phase=PHASE_ETH_STRONG,
            btc_dominance_pct=btc,
            eth_dominance_pct=eth,
            description=f"BTC {btc:.1f}% / ETH {eth:.1f}% — 자금 BTC→ETH (2단계)",
            btc_long_bonus=2,
            eth_long_bonus=3,
            altcoin_favored=False,
        )
    if btc >= _ETH_TRANSITION:
        return DominancePhase(
            phase=PHASE_MAJOR_ALT,
            btc_dominance_pct=btc,
            eth_dominance_pct=eth,
            description=f"BTC {btc:.1f}% — 메이저 알트 확산 (3단계)",
            btc_long_bonus=0,
            eth_long_bonus=3,
            altcoin_favored=True,
        )
    return DominancePhase(
        phase=PHASE_ALT_SEASON,
        btc_dominance_pct=btc,
        eth_dominance_pct=eth,
        description=f"BTC {btc:.1f}% — 알트시즌 (4단계)",
        btc_long_bonus=-3,        # 자금 빠짐 → BTC 보수
        eth_long_bonus=2,
        altcoin_favored=True,
    )


def fetch_and_classify() -> Optional[DominancePhase]:
    """실시간 fetch + 분류 (CoinGecko /global 호출). 실패 시 None."""
    from engine.observe.scanner.coingecko_client import fetch_global
    g = fetch_global()
    if g is None:
        return None
    return classify_phase(g.btc_dominance_pct, g.eth_dominance_pct)
