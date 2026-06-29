"""engine/execute/execution/style_regime_size.py — §d phase-fit: trade_style × regime(phase) 소프트 사이즈 모듈레이션.

설계 SSOT = flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §d (trade_style × regime 차등 생애주기).

문제(§d): 같은 사이징을 모든 style×regime 에 쓰면 phase-mismatch 에서 출혈한다 — scalp 은
*rotational/accumulation*(chop)에서 노이즈를 우위로 쓰지만 *clean expansion*(trend)에선 강함을 fade 하다
overtrading 자멸; swing 은 *expansion*(trend)에서 우위지만 *accumulation*(chop)에선 churn 을 인내로 착각해
출혈. [Upper Hand Lab phase-specific-risk-rules — deep-spec §d 출처]

해법: regime(phase) 신호 = `classify_regime_cell` 의 **vol 차원(trend=expansion / chop=accumulation)**, ADX 기반
(순수함수, 상태 I/O 0). phase-mismatch 셀만 **down-only** 소프트 배수로 사이즈 축소:
  · scalp × expansion(trend) → ×scalp_expansion(<1)  (추세 fade 자멸 회피)
  · swing × accumulation(chop) → ×swing_accumulation(<1)  (횡보 churn 회피)
  · 그 외(home regime·day·unknown) → 1.0 (no-op, byte-identical)

불변식(안전):
- **down-only**: 배수 ≤ 1.0 (위험 *증가* 불가 — phase-mismatch 에서 줄이기만). clamp [floor, 1.0].
- **방향 veto 아님**(도리#1): size 모듈레이션만, 진입 자체/방향은 안 막음.
- **기존 regime-keyed threshold 와 비중복**: threshold 는 regime-*균일* 선별(on/neutral/off → grade↑/vol↑);
  본 모듈은 *style-specific* phase-fit(scalp는 trend서, swing은 chop서) — 다른 축.
- **수치 = 0-A 문헌 prior(Stage-1)**, Stage-2 봇-ON cohort 로 per-cell EV 정합. env override 로 비상 롤백.
"""
from __future__ import annotations

from typing import Optional

from engine.execute.execution.trade_style_policy import normalize_style
from engine.infra.common.env import env_bool as _env_bool, env_float as _env_float


def is_enabled() -> bool:
    """§d phase-fit size 모듈레이션 활성. default ON(검증된 구조 분리, 대표님 도리). OFF=전 셀 1.0(no-op)."""
    return _env_bool("CRYPTO_STYLE_REGIME_SIZE_ENABLED", True)


def _factor(name: str, default: float) -> float:
    """env override 된 phase-mismatch 배수. **down-only clamp [0.3, 1.0]** — 위험 증가 불가(>1 거부),
    과축소(<0.3) 방지. 파싱 불가/범위밖 → default."""
    v = _env_float(name, default)
    if v != v or v <= 0.0:          # NaN/비양수 → default
        return default
    return min(1.0, max(0.3, v))    # down-only + floor


def style_regime_size_factor(trade_style: Optional[str], snapshot: object) -> float:
    """trade_style × regime(phase) → 소프트 사이즈 배수(≤1.0). phase-mismatch 셀만 축소, 그 외 1.0.

    Args:
        trade_style: 신호의 trade_style(scalp/day/swing; enum/str/None 허용 — normalize).
        snapshot: candles_1h 보유 MarketSnapshot(classify_regime_cell 입력).
    Returns:
        [0.3, 1.0] 배수. 비활성/미상/home regime/day → 1.0(no-op).
    """
    if not is_enabled():
        return 1.0
    style = normalize_style(trade_style)   # 미상(unknown/None) → None → 아래 두 분기 모두 미해당 → 1.0(no-op)
    try:
        from engine.observe.regime.regime_cell import classify_regime_cell
        cell, _reason = classify_regime_cell(snapshot)
    except Exception:  # noqa: BLE001 — 산출 실패는 모듈레이션 안 함(no-op, 사이즈 흐름 무영향)
        return 1.0
    if not cell or cell == "unknown":
        return 1.0
    # expansion = *clean directional* 추세(up/down_trend)만. flat_trend(high-ADX·무방향=whipsaw/transitional)은
    # clean expansion 아님 → scalp 페널티 제외(§d 의도=깨끗한 추세를 fade 할 때만 자멸). (safety-lens S3 정밀화)
    is_expansion = cell in ("up_trend", "down_trend")
    is_accumulation = cell.endswith("_chop")  # low-ADX 횡보(전 chop=rotational) = accumulation, swing churn
    # phase-fit mismatch 셀만 down-scale (0-A: Upper Hand Lab phase-specific-risk-rules)
    if style == "scalp" and is_expansion:
        return _factor("CRYPTO_STYLE_REGIME_SCALP_EXPANSION", 0.75)
    if style == "swing" and is_accumulation:
        return _factor("CRYPTO_STYLE_REGIME_SWING_ACCUMULATION", 0.75)
    return 1.0   # home regime(scalp×chop, swing×trend) · day(균형) · flat → no-op


__all__ = ["is_enabled", "style_regime_size_factor"]
