"""Regime-aware directional quality gate — 자연흐름 untangle Step 1 (IMP-254).

문제(데이터 확정): `confluence.score` 는 long-bias(50기준, >50 강세)인데 grade 게이트가
side 무관하게 `score < cutoff` 로 차단 → 하락장에서 뜨는 추세추종 숏(낮은 long-bias score)이
구조적으로 전멸(BTC 숏 2,041건 median score 15 차단). block_long/short(방향 허가)는 이미
통과한 신호들이라, '품질 측정'이 long-bias 인 게 근본 원인.

교정(최소·무회귀):
- **추세추종 엔진 + 레짐 정렬** 신호 → 품질을 **방향대칭 favorability** 로 측정
  (롱 = score, 숏 = 100 − score). 하락장 추세숏 → 100−15 = 85 → 통과.
- **레짐 반대 방향**(up_trend 추세숏 / down_trend 추세롱) → `side_permission_blocked`.
- **그 외 엔진**(역추세·contrarian·reversal·MR, 또는 regime 미상) → **legacy(현행 long-bias score)**
  유지 → 현재 잘 동작하는 contrarian 숏 무회귀.

엔진 polarity 는 #2 감사(2026-05-30, 각 evaluate() 읽고 검증)에서 분류한 **명백한 추세추종**만
포함(보수적). 모호/역추세 엔진은 legacy. flag CRYPTO_REGIME_SIDE_GATE_ENABLED **default OFF**.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

_FALSE = {"", "0", "false", "no", "off"}

# #2 감사 근거 — '명백한 추세추종'(레짐 정렬 시 favorability 적용 대상)만 보수적으로 포함.
# 모호(Fibonacci/Elliott/VWAPReclaim/FVG/VolatilityContraction)·역추세/reversal
# (Scalp3m/KeltnerRSI/CVDDivergence/Wyckoff*/HTFSwingFailure/LiquidationRecover)·
# contrarian(Funding*/CrowdedSqueeze/LongShortRatio/FearGreed)·micro(LiquidityGap)는 제외(legacy).

# default ON (정합성 수정 — 하락장 숏 구조차단 교정이 목적; testnet 이 검증환경). 롤백 =0.
_TREND_FOLLOWING = frozenset({
    "TrendPullback",
    "Breakdown",
    "MomentumBurst",
    "Day5m",
    "Day15m",
    "Scalp1m",
    "Scalp1mAlma",
    "DonchianVolumeBreakout",
    "SessionRangeBreakout",
})


def regime_side_gate_enabled() -> bool:
    return os.getenv("CRYPTO_REGIME_SIDE_GATE_ENABLED", "1").strip().lower() not in _FALSE


@dataclass(frozen=True)
class RegimeSideResult:
    eligible: bool
    reason: str            # ok / side_permission_blocked / setup_quality_blocked / legacy_pass
    effective_score: float
    raw_score: float
    regime: Optional[str]  # e.g. "down_trend" / None
    trend: Optional[str]   # up / down / flat / None
    polarity: str          # trend_following / legacy
    side: str


def _side(signal: Any) -> str:
    return str(getattr(signal, "side", "") or "").lower()


def _resolve_trend(snapshot: Any) -> Optional[str]:
    """snapshot 1h 캔들 → up/down/flat (산출 불가 시 None). regime_cell SSOT 사용."""
    if snapshot is None:
        return None
    try:
        from engine.regime.regime_cell import classify_regime_cell
        cell, _ = classify_regime_cell(snapshot)
    except (NameError, AttributeError, ImportError, TypeError, KeyError):
        # 코드버그(regime_cell rename→ImportError, classify 내부 계약 드리프트→
        # AttributeError/TypeError 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A).
        # 데이터 부족은 classify_regime_cell 이 예외가 아닌 "unknown" 반환으로 처리하므로
        # 이 except 엔 코드버그만 도달한다. 조용한 None degrade → trend 미상 → legacy
        # long-bias score 부활(방향대칭 favorability 상실) 방지.
        raise
    except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 None
        return None
    if not cell or cell == "unknown":
        return None
    return cell.split("_", 1)[0]  # up / down / flat


def evaluate_regime_side(signal: Any, snapshot: Any, *, cutoff: float) -> RegimeSideResult:
    """레짐 정렬 + 방향대칭 품질로 진입 적격성 판정 (flag ON 시 executor 가 사용)."""
    side = _side(signal)
    eng_name = str(getattr(signal, "engine_name", "") or "")
    # Phase 1-2 (2026-06-14): zone scenario 는 engine_name="ZoneScenario"(학습 분리)라 polarity 판정엔
    # *원엔진*(source_engine)을 쓴다 — 안 그러면 추세추종 엔진의 역추세 zone 진입이 legacy 로 빠져
    # side_permission_blocked 를 우회한다(ADA Donchian 롱 = 이 우회의 피해). 반등/역추세 엔진은 여전히
    # _TREND_FOLLOWING 밖 → legacy=무차단(반등보존, 블루프린트 정합). 비-scenario 신호는 source_engine=""
    # → eng=eng_name 그대로(무회귀).
    eng = str(getattr(signal, "source_engine", "") or "") or eng_name
    is_zone = (
        eng_name == "ZoneScenario"
        or str(getattr(signal, "sl_basis", "") or "") == "zone_scenario"
    )
    raw = float(getattr(signal, "analysis_score", 0) or 0)
    polarity = "trend_following" if eng in _TREND_FOLLOWING else "legacy"

    trend = _resolve_trend(snapshot) if polarity == "trend_following" else None

    # legacy 경로: 추세추종 아님 or regime 미상 → 현행 long-bias score 그대로 (무회귀)
    if polarity != "trend_following" or trend is None:
        eligible = raw >= cutoff
        return RegimeSideResult(
            eligible, "legacy_pass" if eligible else "setup_quality_blocked",
            raw, raw, None, trend, polarity, side,
        )

    regime = f"{trend}_?"  # 표시용(정확 셀명은 journal 에서 별도)
    # 추세추종 + 알려진 trend: 레짐 반대 방향이면 side permission 차단 (zone 포함 — 원엔진 polarity).
    counter = (trend == "up" and side == "short") or (trend == "down" and side == "long")
    if counter:
        return RegimeSideResult(
            False, "side_permission_blocked", raw, raw, regime, trend, polarity, side,
        )

    # 정렬(또는 flat): 방향대칭 favorability — 숏은 100 − long_bias_score.
    # ⚠️ zone 진입은 analysis_score 가 placeholder(55, scenario_fire)라 100−raw 변환이 *정렬된 숏*을
    # 거짓 차단한다 → zone 은 변환 skip, 구조 도달 자체가 품질근거로 pass(counter 차단은 위에서 이미 적용).
    # (zone 의 진짜 score/conviction 전파는 후속 1-8 — 그때 favorability 정상 적용.)
    if is_zone:
        return RegimeSideResult(
            True, "ok", raw, raw, regime, trend, polarity, side,
        )
    eff = raw if side == "long" else (100.0 - raw)
    eligible = eff >= cutoff
    return RegimeSideResult(
        eligible, "ok" if eligible else "setup_quality_blocked",
        eff, raw, regime, trend, polarity, side,
    )


__all__ = ["regime_side_gate_enabled", "evaluate_regime_side", "RegimeSideResult"]
