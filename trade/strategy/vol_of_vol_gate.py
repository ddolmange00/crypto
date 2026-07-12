"""AB-0028 / IMP-377 §3 — vol-of-vol 진입 동결 게이트 (승률 메타게이트).

주인님 "손절 잘해도 100/100 손절나면 꽝" — 가장 손절나기 쉬운 구간(레짐전이) 사전회피.

ATR% 의 rolling std 가 상위(vol_of_vol_high, D1 vol_state 산출) = 변동성의 변동성↑ =
레짐 전이/expansion 구간 → fakeout(가짜돌파) 비율 최고. 이 구간에 breakout/momentum
신규진입을 동결("거래 안 하는 것도 엣지"). mean-reversion 은 chop 에서 오히려 유효 → 면제.

R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — on/off live 고정.
  - on(기본 ON=live): vov_high + freeze-engine → should_block=True → caller 가 진입 차단.
  - off(env CRYPTO_VOL_OF_VOL_FREEZE_ENABLED=0): rollback — 무영향.
검증설계(레짐전이 fakeout 회피 = vol clustering / vol-of-vol expansion 문헌). side 미사용 ·
engine_type/환경 기반 = 품질/안전 게이트(도리: enforce 적합). 진입 경로 전용 — exit 무관.

순수 판정 모듈 — 부작용 없음. 차단 실행은 caller(executor) 책임(fail-open).
"""
from __future__ import annotations

import os
from dataclasses import dataclass

# breakout/momentum/추세지속 — 전이 fakeout 에 취약. mean-reversion(CrowdedSqueeze/KeltnerRSI/
# FundingContrarian/VWAPReclaim/Scalp3m[BB역추세] 등)은 chop 에서 유효하므로 면제(기본 set 제외).
# Codex S2: Scalp3m=BB 평균회귀 → 면제(제거). FundingFlow=OI 확장 돌파 → freeze(추가).
# R9(2026-06-23) Codex S2 uncertain: 이 allowlist 는 *의도된 부분집합*이다 — thesis BREAKOUT 전체
# (LiquidityGap·chart pattern 넥라인돌파 등)를 다 넣지 않았다. 완전성 확장은 Stage-2 cohort
# (어떤 엔진이 실제 전이구간 fakeout 손실을 내는지)로 결정한다 — 직관 추가 금지(0-A). 미등재=면제(보수).
_DEFAULT_FREEZE_ENGINES = frozenset({
    "DonchianVolumeBreakout", "SessionRangeBreakout", "MomentumBurst",
    "Day5m", "Day15m", "VolatilityContraction", "Scalp1m", "Scalp1mAlma",
    "TrendPullback", "Breakdown", "FundingFlow",
})


def vol_of_vol_freeze_enabled() -> bool:
    """on/off (default ON=live freeze). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 —
    검증설계 live 고정, 단순 on/off 만. off(env CRYPTO_VOL_OF_VOL_FREEZE_ENABLED=0)=rollback(무영향)."""
    raw = os.environ.get("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _freeze_engines() -> frozenset:
    raw = os.environ.get("CRYPTO_VOL_OF_VOL_FREEZE_ENGINES", "").strip()
    if not raw:
        return _DEFAULT_FREEZE_ENGINES
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


@dataclass(frozen=True)
class FreezeDecision:
    would_freeze: bool
    enabled: bool
    reason: str

    @property
    def should_block(self) -> bool:
        """enabled(live) + would_freeze → caller 가 진입 차단."""
        return self.enabled and self.would_freeze


def evaluate_freeze(snapshot, engine_name) -> FreezeDecision:
    """레짐전이(vol_of_vol_high) + breakout/momentum 엔진이면 freeze 판정.

    off(env=0)면 즉시 no-freeze(rollback). mean-reversion 등 면제 엔진은 no-freeze.
    """
    enabled = vol_of_vol_freeze_enabled()
    if not enabled:
        return FreezeDecision(False, enabled, "off")
    if not getattr(snapshot, "vol_of_vol_high", False):
        return FreezeDecision(False, enabled, "vov_normal")
    if str(engine_name or "") not in _freeze_engines():
        return FreezeDecision(False, enabled, "exempt_engine")
    return FreezeDecision(True, enabled, "vol_of_vol_transition")
