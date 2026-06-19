"""AB-0028 / IMP-377 §3 — vol-of-vol 진입 동결 게이트 (승률 메타게이트).

주인님 "손절 잘해도 100/100 손절나면 꽝" — 가장 손절나기 쉬운 구간(레짐전이) 사전회피.

ATR% 의 rolling std 가 상위(vol_of_vol_high, D1 vol_state 산출) = 변동성의 변동성↑ =
레짐 전이/expansion 구간 → fakeout(가짜돌파) 비율 최고. 이 구간에 breakout/momentum
신규진입을 동결("거래 안 하는 것도 엣지"). mean-reversion 은 chop 에서 오히려 유효 → 면제.

mode:
  - off(기본): 무영향.
  - observe: would-freeze 만 판정(caller 가 journal). 행동 무변경.
  - enforce: should_block=True → caller 가 진입 차단.

순수 판정 모듈 — 부작용 없음. 차단 실행은 caller(executor) 책임.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

# breakout/momentum/추세지속 — 전이 fakeout 에 취약. mean-reversion(CrowdedSqueeze/KeltnerRSI/
# FundingContrarian/VWAPReclaim/Scalp3m[BB역추세] 등)은 chop 에서 유효하므로 면제(기본 set 제외).
# Codex S2: Scalp3m=BB 평균회귀 → 면제(제거). FundingFlow=OI 확장 돌파 → freeze(추가).
_DEFAULT_FREEZE_ENGINES = frozenset({
    "DonchianVolumeBreakout", "SessionRangeBreakout", "MomentumBurst",
    "Day5m", "Day15m", "VolatilityContraction", "Scalp1m", "Scalp1mAlma",
    "TrendPullback", "Breakdown", "FundingFlow",
})


def vol_of_vol_freeze_mode() -> str:
    """off | observe | enforce. default observe."""
    raw = os.environ.get("CRYPTO_VOL_OF_VOL_FREEZE_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "off"


def _freeze_engines() -> frozenset:
    raw = os.environ.get("CRYPTO_VOL_OF_VOL_FREEZE_ENGINES", "").strip()
    if not raw:
        return _DEFAULT_FREEZE_ENGINES
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


@dataclass(frozen=True)
class FreezeDecision:
    would_freeze: bool
    mode: str
    reason: str

    @property
    def should_block(self) -> bool:
        """enforce 모드 + would_freeze → caller 가 진입 차단."""
        return self.mode == "enforce" and self.would_freeze


def evaluate_freeze(snapshot, engine_name) -> FreezeDecision:
    """레짐전이(vol_of_vol_high) + breakout/momentum 엔진이면 freeze 판정.

    off 모드면 즉시 no-freeze. mean-reversion 등 면제 엔진은 no-freeze.
    """
    mode = vol_of_vol_freeze_mode()
    if mode == "off":
        return FreezeDecision(False, mode, "off")
    if not getattr(snapshot, "vol_of_vol_high", False):
        return FreezeDecision(False, mode, "vov_normal")
    if str(engine_name or "") not in _freeze_engines():
        return FreezeDecision(False, mode, "exempt_engine")
    return FreezeDecision(True, mode, "vol_of_vol_transition")
