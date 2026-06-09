"""추세전환 진입 게이트 (G-REVERSAL entry) — 결정론, LLM 무관.

주인님 지시(2026-06-08): "하락→상승 전환구간에도 계속 숏쳐서 손실이 큼. 추세전환 구간에
대응하도록." 기존 regime_side_gate 는 *steady-state* regime(현 추세)로 방향을 보므로 전환
*초기*(아직 하락 라벨이지만 bullish_flip 시작)를 못 잡는다. 본 게이트는 검증된 결정론 분류기
``engine.analysis.trend_reversal.classify_trend_reversal`` 를 진입 직전에 호출해, **신호 방향이
감지된 추세전환과 반대**(숏인데 bullish_flip / 롱인데 bearish_flip)면 진입을 차단한다.

- LLM 무관(orchestrator scenario trigger 와 별개; 그건 CRYPTO_TREND_REVERSAL_MODE).
- 보수적: ``confirmed`` 전환 + confidence ≥ 임계만 차단(early_warning·저신뢰는 미차단=과차단 방지).
- 3-모드: off(no-op) / observe(would-be 차단 로깅, 진입 허용) / enforce(차단).
- 안전: 분류기 데이터부족은 kind=none(allow). 게이트 자체는 broad-except 로 버그를 삼키지
  않는다(0-A) — classify 예외는 caller(executor)로 전파. ⚠️ executor 는 본 게이트를 *additive
  보호*로 보고 **fail-OPEN**(예외 시 loud ERROR + 진입 허용=게이트 이전 동작)으로 감싼다(핵심
  안전게이트 regime_side/setup_quality 의 fail-closed 와 다름 — 게이트 버그가 전 진입 정지 금지).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from engine.analysis.trend_reversal import (
    BEARISH,
    BULLISH,
    KIND_CONFIRMED,
    classify_trend_reversal,
)

_FALSE = {"", "0", "false", "no", "off"}


def reversal_entry_gate_mode() -> str:
    """off | observe | enforce. default observe(=차단 안 함, would-be 로깅)."""
    raw = os.environ.get("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "observe"


def _min_confidence() -> float:
    try:
        return max(0.0, min(1.0, float(os.environ.get("CRYPTO_REVERSAL_ENTRY_GATE_MIN_CONF", "0.5"))))
    except (TypeError, ValueError):
        return 0.5


def _require_confirmed() -> bool:
    """True 면 confirmed 전환만 차단(early_warning 제외). default True(보수)."""
    return os.environ.get("CRYPTO_REVERSAL_ENTRY_GATE_CONFIRMED_ONLY", "1").strip().lower() not in _FALSE


@dataclass(frozen=True)
class ReversalGateResult:
    blocks: bool            # enforce 모드 + 충돌 + 임계충족 → True
    would_block: bool       # 모드 무관, 차단 조건 충족 여부(observe 로깅용)
    reason: str             # "" if no conflict
    direction: str          # bullish_flip | bearish_flip | none
    horizon: str            # short_term | long_term | both | none
    kind: str               # confirmed | early_warning | none
    confidence: float


_ALLOW = ReversalGateResult(False, False, "", "none", "none", "none", 0.0)


def evaluate_reversal_entry_gate(signal: Any, snapshot: Any) -> ReversalGateResult:
    """신호 방향이 감지된 추세전환과 반대면 차단(enforce) 또는 would-be 로깅(observe).

    데이터부족/전환없음/방향정렬 → allow. classify 예외는 전파(executor 가 fail-OPEN 처리)."""
    mode = reversal_entry_gate_mode()
    if mode == "off":
        return _ALLOW
    side = str(getattr(signal, "side", "") or "").lower()
    if side not in ("long", "short"):
        return _ALLOW

    report = classify_trend_reversal(
        candles_5m=getattr(snapshot, "candles_5m", None) or None,
        candles_15m=getattr(snapshot, "candles_15m", None) or None,
        candles_1h=getattr(snapshot, "candles_1h", None) or None,
        candles_4h=getattr(snapshot, "candles_4h", None) or None,
        candles_1d=getattr(snapshot, "candles_1d", None) or None,
    )
    if not report.is_active:
        return _ALLOW

    # 충돌: 숏 진입인데 bullish_flip(상승전환) / 롱 진입인데 bearish_flip(하락전환).
    conflict = (
        (side == "short" and report.direction == BULLISH)
        or (side == "long" and report.direction == BEARISH)
    )
    if not conflict:
        return _ALLOW
    # 보수 임계: confirmed 만(옵션) + confidence ≥ min.
    if _require_confirmed() and report.kind != KIND_CONFIRMED:
        return _ALLOW
    if report.confidence < _min_confidence():
        return _ALLOW

    flip_label = "bullish_reversal" if report.direction == BULLISH else "bearish_reversal"
    reason = (
        f"{flip_label}_{side}_block: dir={report.direction} kind={report.kind} "
        f"horizon={report.horizon} conf={report.confidence:.2f}"
    )
    return ReversalGateResult(
        blocks=(mode == "enforce"),
        would_block=True,
        reason=reason,
        direction=report.direction,
        horizon=report.horizon,
        kind=report.kind,
        confidence=report.confidence,
    )


__all__ = ["reversal_entry_gate_mode", "evaluate_reversal_entry_gate", "ReversalGateResult"]
