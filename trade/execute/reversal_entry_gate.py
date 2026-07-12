"""추세전환 진입 게이트 (G-REVERSAL entry) — 결정론, LLM 무관.

주인님 지시(2026-06-08): "하락→상승 전환구간에도 계속 숏쳐서 손실이 큼. 추세전환 구간에
대응하도록." 기존 regime_side_gate 는 *steady-state* regime(현 추세)로 방향을 보므로 전환
*초기*(아직 하락 라벨이지만 bullish_flip 시작)를 못 잡는다. 본 게이트는 검증된 결정론 분류기
``engine.observe.analysis.trend_reversal.classify_trend_reversal`` 를 진입 직전에 호출해, **신호 방향이
감지된 추세전환과 반대**(숏인데 bullish_flip / 롱인데 bearish_flip)면 진입을 차단한다.

- LLM 무관(orchestrator scenario trigger 와 별개; 그건 CRYPTO_TREND_REVERSAL_ENABLED, R9: mode 폐기).
- 보수적: ``confirmed`` 전환 + confidence ≥ 임계만 차단(early_warning·저신뢰는 미차단=과차단 방지).
- [재설계 2026-06-15, ② S0] mode 토글 폐기 → **상시 enforce**(도리#6: 방식 env 토글 금지). 단
  분류기 lagging move 를 자기 thesis 로 fade/reverse 하는 명시 vetted 엔진셋만 carve-out 면제(아래 참조).
- 안전: 분류기 데이터부족은 kind=none(allow). 게이트 자체는 broad-except 로 버그를 삼키지
  않는다(0-A) — classify 예외는 caller(executor)로 전파. ⚠️ executor 는 본 게이트를 *additive
  보호*로 보고 **fail-OPEN**(예외 시 loud ERROR + 진입 허용=게이트 이전 동작)으로 감싼다(핵심
  안전게이트 regime_side/setup_quality 의 fail-closed 와 다름 — 게이트 버그가 전 진입 정지 금지).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from engine.observe.analysis.trend_reversal import (
    BEARISH,
    BULLISH,
    KIND_CONFIRMED,
    classify_trend_reversal,
)

_FALSE = {"", "0", "false", "no", "off"}

# [재설계 2026-06-15, ② S0 — Codex 적대검수 후 수정] reversal 게이트 carve-out = *명시 vetted 엔진셋*.
# ⚠️ 초안은 thesis_type 레지스트리(S_TIER projection 용)의 {SUPPORT_BOUNCE,LIQUIDITY_SWEEP} 를 재사용했으나
# Codex S0 3건 적발(실코드 확인): 그 넓은 집합엔 자석/평균회귀(MaxPainPin·NakedPOCRevisit fade)와 방향-불문
# 래퍼(AlBrooks2ndEntry — inner 가 trend 면 continuation)가 섞여 → 확정 bullish_flip 에 fade-short 가 면제되는
# "계속 숏" 누수(대표님 직격 회귀). 따라서 carve-out 을 projection 레지스트리에서 **분리** — 여기엔
# *분류기가 보고하는 lagging move 를 자기 thesis 로 fade/reverse 하는* 엔진만 둔다(각 evaluate() 대조).
# leak(역전구간 계속 숏=손실) >> self-cancel(정당 진입 1건 놓침) → fail-safe: 미등록/의심 = enforce(차단).
_REVERSAL_CARVEOUT_ENGINES = frozenset({
    "WyckoffSpring",            # long: 거짓 하락돌파(spring)→반전상승 — 하락 lagging move 를 fade
    "WyckoffUTAD",             # short: 거짓 상승돌파(upthrust)→반전하락 — 상승 lagging move 를 fade
    "HTFSwingFailure",         # 4h swing penetrate→reclaim = 스윙실패 반전
    "LiquidationRecover",      # 청산 cascade 스윕+회복 반전
    "Tier1LiquidationReentry", # 청산 직후 역방향 = 반전
    "SupportDipLong",          # 주요지지(strength≥4) 반등 = 구조적 반전상승(support_bounce_study 검증)
    # ⚠️ 제외(=enforce, Codex S0): MaxPainPin/NakedPOCRevisit(자석 평균회귀 — 추세 fade 아님),
    #   AlBrooks2ndEntry(방향-불문 래퍼: source_engine 미보존, inner 가 trend 면 continuation),
    #   VWAPReclaim/Scalp3m/FVGSignal(동적레벨 bounce — 진짜 추세 거스를 수 있어 확정전환 시 차단이 옳음).
})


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
    """신호 방향이 확정 추세전환과 반대면 차단(상시 enforce, 도리#6). 단 reversal/bounce 엔진은 면제.

    [재설계 2026-06-15, ② S0] mode 토글 폐기 → 상시 enforce. carve-out: source_engine 이 명시 vetted
    엔진셋(_REVERSAL_CARVEOUT_ENGINES — 거짓돌파/스윙실패/청산회복/주요지지 반등 = lagging move fade)이면
    면제(self-cancel 방지). 자석 fade·방향-불문 래퍼·동적레벨 bounce·미등록 은 enforce(확정전환 거스르면
    차단 = 대표님 "전환구간 계속 숏" 방지).
    데이터부족/전환없음/방향정렬 → allow. classify 예외는 전파(executor 가 fail-OPEN 처리)."""
    side = str(getattr(signal, "side", "") or "").lower()
    if side not in ("long", "short"):
        return _ALLOW
    # carve-out: 분류기 lagging move 를 자기 thesis 로 fade/reverse 하는 엔진만 면제(명시 vetted 셋, projection
    # 레지스트리와 분리 — Codex S0). source_engine 우선(zone fire 는 engine_name="ZoneScenario", source_engine=
    # 원엔진). 미등록 = enforce(fail-safe 누수차단). AlBrooks 처럼 source_engine 미보존 래퍼는 engine_name 으로
    # 떨어져 미등록=enforce(의도 — 래퍼는 inner 가 trend 면 continuation 이라 carve-out 부적합).
    _engine = str(getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "")
    if _engine in _REVERSAL_CARVEOUT_ENGINES:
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
        blocks=True,                # 상시 enforce(mode 토글 폐기, 도리#6). carve-out 은 위에서 면제됨.
        would_block=True,
        reason=reason,
        direction=report.direction,
        horizon=report.horizon,
        kind=report.kind,
        confidence=report.confidence,
    )


__all__ = ["evaluate_reversal_entry_gate", "ReversalGateResult"]
