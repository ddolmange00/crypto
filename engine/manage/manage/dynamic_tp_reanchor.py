"""engine/execute/execution/dynamic_tp_reanchor.py — IMP-301 (B1) 동적 TP2 재앵커링.

배경: TP2 가 진입 시 고정 → 강한 추세도 정적 TP2 에서 전량청산(winner 잘림).
해법(GPT-Pro xhigh 설계, 주인님 B1): TP1 도달·이익확보 후 **강한 추세 지속** 시 TP2 를
**바깥으로만 ratchet**(LONG 증가 / SHORT 감소) → "이기는 포지션 달리게". 실제 보호는
기존 Chandelier SL trail(TP1 후 ATR ratchet)이 담당 — TP2 는 cap 을 밀어줄 뿐.

안전 불변식(ratchet-only): TP2 는 진입 반대방향(이익방향)으로만 이동. **절대 현재가 안쪽으로
이동 금지**(LONG new_tp2≤mark → 즉시 TP2 hit 유발). cap 제거(=None)는 안 함 — additive 유지
(ATR/Chandelier 실패 시 방어층 보존, GPT 권고).

게이팅(전부 충족): binance_virtual + flag ON + tp1_hit + partial_tp1_done + BE-secured +
execution_r≥MIN_R + trend-intact(LONG bullish/SHORT bearish) + 정적 TP2 가 실제 도전받을 때.

⑤-S3 (TP enforce, 2026-06-20): structural_exit_target(ZoneScenario.tp, S0a carry)이 ATR candidate 보다
바깥이면 그 구조 목표까지 TP2 확장(blind ATR offset 대신 시나리오 구조 목표 우선). 기존 게이트·ratchet-only
불변식 전부 적용, SL 무관, 구조목표 너머 안 감, None/legacy/inf·nan → ATR 가격 거동(reason src= 태그만 추가).

기본 시스템(default ON — 명시적 OFF 는 rollback/진단용):
  CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED (0)
  CRYPTO_DYNAMIC_TP2_REANCHOR_MIN_R (2.0)        — 활성 최소 execution_r
  CRYPTO_DYNAMIC_TP2_REANCHOR_ATR_MULT (1.5)     — offset = mark ± atr×mult
  CRYPTO_DYNAMIC_TP2_REANCHOR_MIN_GAP_R (0.25)   — offset 하한(risk 배수)
  CRYPTO_DYNAMIC_TP2_REANCHOR_MAX_GAP_R (1.25)   — offset 상한(ATR 급등 과확장 차단)

순수 함수 — position.take_profit_2 만 mutate(ratchet-only). 주문/리스크/.env 무변경.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.execute.execution.base import PositionSide
from engine.execute.execution.r_multiples import execution_r


def is_enabled() -> bool:
    return os.getenv("CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, str(default)))
        return v
    except (TypeError, ValueError):
        return default


def min_r() -> float:
    return _env_float("CRYPTO_DYNAMIC_TP2_REANCHOR_MIN_R", 2.0)


def atr_mult() -> float:
    v = _env_float("CRYPTO_DYNAMIC_TP2_REANCHOR_ATR_MULT", 1.5)
    return v if v > 0 else 1.5


def min_gap_r() -> float:
    v = _env_float("CRYPTO_DYNAMIC_TP2_REANCHOR_MIN_GAP_R", 0.25)
    return v if v > 0 else 0.25


def max_gap_r() -> float:
    v = _env_float("CRYPTO_DYNAMIC_TP2_REANCHOR_MAX_GAP_R", 1.25)
    return v if v > 0 else 1.25


@dataclass(frozen=True)
class ReanchorResult:
    applied: bool
    old_tp2: Optional[float]
    new_tp2: Optional[float]
    reason: str


def _be_secured(position: Any) -> bool:
    """SL 이 본절(진입가) 이상으로 확보됐나 (이익방향)."""
    sl = getattr(position, "stop_loss", None)
    entry = float(getattr(position, "entry_price", 0.0) or 0.0)
    if sl is None or entry <= 0:
        return False
    if position.side == PositionSide.LONG:
        return float(sl) >= entry
    return float(sl) <= entry


def apply_dynamic_tp2_reanchor(
    position: Any,
    mark: float,
    atr: Optional[float],
    *,
    trend: Optional[str],
    mode: str,
) -> ReanchorResult:
    """게이팅 통과 시 TP2 를 바깥으로 ratchet (position.take_profit_2 mutate). 아니면 no-op.

    Returns ReanchorResult(applied, old_tp2, new_tp2, reason).
    """
    if not is_enabled():
        return ReanchorResult(False, getattr(position, "take_profit_2", None), None, "disabled")
    # IMP-353: paper(메인넷-가격) 도 binance_virtual 과 동일한 비실거래 검증 venue →
    # 동일 전략 geometry 보존(전환 시 TP2 재앵커 동작 일치). 실거래 mode 만 차단.
    if mode not in ("binance_virtual", "paper"):
        return ReanchorResult(False, None, None, "mode_not_validation_venue")
    if not getattr(position, "tp1_hit", False) or not getattr(position, "partial_tp1_done", False):
        return ReanchorResult(False, None, None, "pre_tp1")
    # Codex S2: re-anchor 의 give-back 보호는 Chandelier SL trail 이 담당 → Chandelier OFF 면
    # TP2 만 밀고 보호층이 없어짐 → 전제 붕괴. Chandelier 활성 시에만 재앵커링(self-consistent).
    try:
        from engine.manage.manage import chandelier_stop as _chand
        if not _chand.is_enabled():
            return ReanchorResult(False, getattr(position, "take_profit_2", None), None, "chandelier_off")
    except Exception:  # noqa: BLE001
        return ReanchorResult(False, getattr(position, "take_profit_2", None), None, "chandelier_unavailable")
    old_tp2 = getattr(position, "take_profit_2", None)
    if old_tp2 is None:
        return ReanchorResult(False, None, None, "no_tp2")
    # 진입유형 deny — 역추세/평균회귀/초단타는 TP 연장 금지(추세타기 대상 아님, GPT-Pro).
    try:
        from engine.execute.execution.exit_profile import is_tp_extend_denied
        _eng = getattr(position, "signal_engine", "") or ""
        if is_tp_extend_denied(_eng):
            return ReanchorResult(False, old_tp2, None, f"engine_denied:{_eng}")
    except Exception:  # noqa: BLE001
        pass
    if mark is None or mark <= 0 or atr is None or atr <= 0:
        return ReanchorResult(False, old_tp2, None, "no_mark_or_atr")
    if not _be_secured(position):
        return ReanchorResult(False, old_tp2, None, "be_not_secured")

    entry = float(getattr(position, "entry_price", 0.0) or 0.0)
    isl = getattr(position, "initial_stop_loss", None)
    if entry <= 0 or isl is None:
        return ReanchorResult(False, old_tp2, None, "no_entry_or_isl")
    risk = abs(entry - float(isl))
    if risk <= 0:
        return ReanchorResult(False, old_tp2, None, "zero_risk")

    r = execution_r(position, mark)
    if r is None or r < min_r():
        return ReanchorResult(False, old_tp2, None, f"r_below_min ({r})")

    is_long = position.side == PositionSide.LONG
    t = (trend or "").strip().lower()
    if is_long and t != "bullish":
        return ReanchorResult(False, old_tp2, None, f"trend_not_bullish ({t})")
    if not is_long and t != "bearish":
        return ReanchorResult(False, old_tp2, None, f"trend_not_bearish ({t})")

    # 정적 TP2 가 실제 도전받을 때만 (LONG mark>=old_tp2 / SHORT mark<=old_tp2)
    if is_long and mark < float(old_tp2):
        return ReanchorResult(False, old_tp2, None, "tp2_not_challenged")
    if not is_long and mark > float(old_tp2):
        return ReanchorResult(False, old_tp2, None, "tp2_not_challenged")

    # offset = clamp(atr×mult, risk×min_gap_r, risk×max_gap_r)
    offset = max(atr * atr_mult(), risk * min_gap_r())
    offset = min(offset, risk * max_gap_r())

    # ⑤-S3 (TP enforce): 시나리오 구조 익절선(structural_exit_target = ZoneScenario.tp, S0a carry)이 ATR offset
    # candidate 보다 더 바깥(이익방향)이면 그 구조 목표까지 확장 — blind ATR offset 보다 시나리오 구조 목표가
    # 의미있다. 구조 목표 *너머* 로는 안 감(natural cap). None/legacy/비수치/inf·nan/비양수 → ATR 가격 거동
    # (reason 에 src= 태그만 추가, TP2 가격 거동 동일).
    _set = getattr(position, "structural_exit_target", None)
    try:
        _set = float(_set) if _set is not None else None
    except (TypeError, ValueError):
        _set = None
    if _set is not None and (not math.isfinite(_set) or _set <= 0):
        _set = None    # inf/nan/비양수 구조목표 무시(corrupt persist/주입 → TP2=inf 방어, Codex S2)
    _src = "atr"
    if is_long:
        candidate = mark + offset
        if _set is not None and _set > candidate:
            candidate, _src = _set, "structural"
        # ratchet-only invariant: 바깥으로만 + 현재가/진입가/SL 바깥
        if not (candidate > mark and candidate > float(old_tp2)):
            return ReanchorResult(False, old_tp2, None, "no_outward_gain")
        position.take_profit_2 = candidate
    else:
        candidate = mark - offset
        if _set is not None and 0 < _set < candidate:
            candidate, _src = _set, "structural"
        if not (0 < candidate < mark and candidate < float(old_tp2)):
            return ReanchorResult(False, old_tp2, None, "no_outward_gain")
        position.take_profit_2 = candidate

    return ReanchorResult(True, float(old_tp2), float(candidate),
                          f"r={r:.2f} offset={offset:.6f} atr={atr:.6f} src={_src}")


__all__ = ["apply_dynamic_tp2_reanchor", "ReanchorResult", "is_enabled"]
