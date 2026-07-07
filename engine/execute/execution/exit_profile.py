"""engine/execute/execution/exit_profile.py — 진입유형별 청산 파라미터 프로파일(순수).

대표님 지시: "어떤 진입엔 어떻게(SL 타이트/와이드·BE 빠름/늦음)" 구체화. 현재 chandelier 배수는
진입유형 무관 고정 3.0 → 추세형은 너무 타이트(추세 풀백에 조기 트레일컷), 역추세/스캘프는 너무
와이드. GPT-Pro 전략 매트릭스로 엔진/스타일별 trail 배수·BE 트리거를 차등한다.

직관: **추세형=와이드 trail(풀백 견딤)+늦은 BE / 역추세·스캘프=타이트 trail+빠른 BE.**
순수 함수 — 호출자(chandelier/breakeven)가 default 주입, 프로파일 미적용 시 default 반환.
기본 매매 시스템에 포함된다. 명시적 env OFF 는 rollback/진단용으로만 남긴다.
"""
from __future__ import annotations

import os
from typing import Optional


def is_exit_profile_enabled() -> bool:
    """진입유형별 exit 프로파일 활성. default ON; env OFF is rollback/diagnostic only."""
    return os.getenv("CRYPTO_EXIT_PROFILE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off", "")


# 엔진별 (chandelier_mult, be_trigger_r). GPT-Pro 매트릭스. 미등재 → 스타일 fallback.
#   추세형: 와이드 trail(2.75) + 늦은 BE(1.0R) — 추세 풀백 견디고 러너 키움.
#   진짜 스윙: 가장 와이드(3.25) + 늦은 BE(1.0R).
#   초단타/역추세: 타이트 trail(1.5~1.75) + BE 0.8R — trail 은 빠른 회전용, BE 는 승자 이익잠금.
#   ⭐ W3(2026-07-08, mfe_path 73포지션 reconstructor SSOT): scalp/역추세 BE trigger 0.4~0.5→0.8R.
#     근거: 0.4R 도달 후 0R 되눌림 9건 = 최종 승자 7 vs 패자 2(3.5:1 러너킬). 패자는 peak 중앙 0.12R
#     이라 0.4R BE 를 애초에 못 arm → 0.4R BE 는 손실보호엔 무력하고 승자만 죽였다. BE 역할 = 손실
#     보호가 아니라 승자 이익잠금 → 0.8R 부터 arm(러너에 room). 손실보호는 별도 early_loss_cut(L1)로.
_ENGINE_PROFILE = {
    # 추세형
    "Breakdown": (2.75, 1.0),
    "TrendPullback": (2.75, 1.0),
    "MomentumBurst": (2.75, 1.0),
    "DonchianVolumeBreakout": (2.75, 1.0),
    "SessionRangeBreakout": (2.75, 1.0),
    "VWAPReclaim": (2.5, 0.8),
    # 진짜 스윙
    "MTFConfluenceSwing": (3.25, 1.0),
    "Day15m": (3.25, 1.0),
    "Day5m": (2.75, 0.8),
    # 구조형 reversal
    "FibonacciPullback": (2.5, 0.9),
    "WyckoffSpring": (2.5, 0.9),
    "WyckoffUTAD": (2.5, 0.9),
    "HTFSwingFailure": (2.75, 0.9),
    "ElliottWave": (2.5, 0.9),
    # 초단타 — 타이트 trail + BE 0.8R(W3: 승자 이익잠금, 러너킬 방지)
    "Scalp1m": (1.75, 0.8),
    "Scalp1mAlma": (1.75, 0.8),
    "Scalp3m": (1.75, 0.8),
    # 역추세/평균회귀 — 가장 타이트 trail + BE 0.8R(W3)
    "FundingContrarian": (1.5, 0.8),
    "LongShortRatioExtreme": (1.5, 0.8),
    "LongShortRatioFlatFunding": (1.5, 0.8),  # Phase 4 포켓 — 원본 LSR 동일 청산 프로필(Codex S1)
    "CrowdedSqueeze": (1.5, 0.8),
    "KeltnerRSI": (1.5, 0.8),
}
# trade_style fallback(엔진 미등재 시). 3-tier(scalp/day/swing) — day 는 swing<day<scalp 중간 trail.
_STYLE_PROFILE = {
    "swing": (3.0, 1.0),
    "day": (2.75, 0.8),    # S1(STYLE_SEPARATION): day tier fallback. 미등재 day 가 default 로 떨어지던 것 봉합(Day5m 프로필 일관, 신규수치 0)
    "scalp": (2.0, 0.8),   # W3(2026-07-08): BE trigger 0.5→0.8R(승자 이익잠금·러너킬 방지)
}


def _lookup(engine_name: str, trade_style: str):
    eng = str(engine_name or "")
    if eng in _ENGINE_PROFILE:
        return _ENGINE_PROFILE[eng]
    st = str(getattr(trade_style, "value", trade_style) or "").lower()
    return _STYLE_PROFILE.get(st)


def resolve_chandelier_mult(engine_name: str, trade_style, default: float) -> float:
    """진입유형별 chandelier ATR 배수. 프로파일 OFF/미등재 → default. env clamp [1.0, 5.0]."""
    if not is_exit_profile_enabled():
        return default
    prof = _lookup(engine_name, trade_style)
    if prof is None:
        return default
    m = float(prof[0])
    return max(1.0, min(5.0, m))


# TP 상향(연장) 금지 엔진 — 역추세/평균회귀/초단타는 추세타기 대상 아님(GPT-Pro). 연장하면
# 평균회귀 thesis 와 충돌(가격이 곧 되돌아옴). 추세형만 TP2 연장 허용.
_TP_EXTEND_DENY = frozenset({
    "FundingContrarian", "LongShortRatioExtreme", "LongShortRatioFlatFunding",
    "CrowdedSqueeze", "KeltnerRSI",
    "CounterScalp", "ScalpRevert", "Scalp1m", "Scalp1mAlma", "Scalp3m",
    "Tier1FundingCliff", "Tier1OBIExtreme", "Tier1LiquidationReentry",
})


def is_tp_extend_denied(engine_name: str) -> bool:
    """TP 상향(연장) 금지 진입유형 여부 — 역추세/평균회귀/초단타. env override 가능.

    CRYPTO_TP_EXTEND_DENY_ENGINES csv 로 deny set override. 미설정 시 기본 deny set.
    """
    eng = str(engine_name or "")
    raw = os.getenv("CRYPTO_TP_EXTEND_DENY_ENGINES", "").strip()
    deny = {e.strip() for e in raw.split(",") if e.strip()} if raw else _TP_EXTEND_DENY
    return eng in deny


def resolve_be_trigger_r(engine_name: str, trade_style, default: float) -> Optional[float]:
    """진입유형별 BE(break-even) 트리거 R. 프로파일 OFF/미등재 → default. clamp [0.2, 2.0]."""
    if not is_exit_profile_enabled():
        return default
    prof = _lookup(engine_name, trade_style)
    if prof is None:
        return default
    r = float(prof[1])
    return max(0.2, min(2.0, r))


__all__ = [
    "is_exit_profile_enabled",
    "resolve_chandelier_mult",
    "resolve_be_trigger_r",
]
