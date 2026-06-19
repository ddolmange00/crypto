"""IMP-203 Sprint 4-A — TriggerScorer.

매 틱/봉마다 트리거 이벤트 수집 → MarketContext.trigger_weights 동적 가중치 적용
→ 점수 산출 → 임계 통과 시 LLM 호출 발동 (Sprint 4-B Reviewer 가 처리).

원칙:
- LLM 호출은 비싼 자원. 의미 있는 순간만 발동 (CLAUDE.md 0-F 근본 추적).
- 트리거 가중치 자체도 IMP-201 MarketContext 에서 동적 (정적 +30/+25 폐기).
- 안전: 동일 (symbol, side) 쿨다운 30초. 즉시발동(점수≥100)은 쿨다운 무시.

기본 가중치(시장 가중치 1.0 기준 baseline) — `_BASE_WEIGHTS`:
- 변동성: atr_spike, volume_spike, oi_spike
- 모멘텀: rsi_extreme, ema_cross, macd_divergence
- 시그널: same_dir_signal, opposite_signal
- 호가/청산: large_liquidation, obi_flip
- R-mile: r_milestone_win (+0.5R/+1R/+2R/+3R), r_milestone_loss (-0.5R/-0.8R)
- 이벤트: fomc_close, btc_dom_flip
- 시간: heartbeat_10m, heartbeat_30m
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from engine.learn.ai_native.schemas import MarketContext

logger = logging.getLogger("crypto.engine.learn.ai_native.trigger_scorer")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def trigger_threshold() -> int:
    """LLM 호출 발동 임계. default 60. env override."""
    try:
        return int(os.environ.get("CRYPTO_AINC_TRIGGER_THRESHOLD", "60"))
    except (TypeError, ValueError):
        return 60


def trigger_immediate_threshold() -> int:
    """쿨다운 무시 즉시발동 임계. default 100."""
    try:
        return int(os.environ.get("CRYPTO_AINC_TRIGGER_IMMEDIATE", "100"))
    except (TypeError, ValueError):
        return 100


def trigger_cooldown_sec() -> int:
    """동일 포지션 쿨다운(초). default 30."""
    try:
        return int(os.environ.get("CRYPTO_AINC_TRIGGER_COOLDOWN_SEC", "30"))
    except (TypeError, ValueError):
        return 30


# ── 기본 가중치 (baseline — MarketContext.trigger_weights × 1.0 곱) ─────────


_BASE_WEIGHTS: dict[str, float] = {
    # 변동성
    "atr_spike": 30.0,
    "volume_spike": 25.0,
    "oi_spike": 20.0,
    # 모멘텀
    "rsi_extreme": 15.0,
    "ema_cross": 15.0,
    "macd_divergence": 10.0,
    # 시그널
    "same_dir_signal": 25.0,
    "opposite_signal": 35.0,
    # 호가 / 청산
    "large_liquidation": 30.0,
    "obi_flip": 25.0,
    # R-multiple
    "r_milestone_win": 15.0,    # +0.5R/+1R/+2R/+3R 도달
    "r_milestone_loss": 20.0,   # -0.5R/-0.8R 도달
    # 이벤트
    "fomc_close": 25.0,
    "btc_dom_flip": 20.0,
    # 추세전환 (AB-0020 G-REVERSAL) — 단독 발화 안 되고 stress 동반 시 LLM 리뷰 우선
    "trend_reversal_short": 30.0,   # 보유 scalp 주의 (단기 5m/15m 구조 전환)
    "trend_reversal_long": 35.0,    # 장기 1h/4h/1d 구조 전환 (포지션 방어)
    # 시간 (anti-stale). 30m heartbeat must cross the default threshold by
    # itself so quiet open positions still receive periodic review evidence.
    "heartbeat_10m": 10.0,
    "heartbeat_30m": 60.0,
    # 시간청산 임박 (2026-06-11): 보유가 max_hold 임박 시 LLM 선제 리뷰 → 상황 판단 후
    # EXTEND_HORIZON 으로 홀딩 가능. threshold(60) 위 margin(70) — 시나리오 동적가중치가 mild
    # 하향(×0.86까지)해도 단독으로 threshold 교차 유지(deep-review S3: '단독 교차 보장' 강건화).
    "time_stop_imminent": 70.0,
}


def base_weight(event: str) -> float:
    return _BASE_WEIGHTS.get(event, 0.0)


# ── 데이터 구조 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TriggerEvent:
    """단일 트리거 이벤트."""
    name: str                       # _BASE_WEIGHTS 의 key
    detail: str = ""                # 디버그용 (예: "RSI 5m 71.3")
    intensity: float = 1.0          # 0.0~2.0 — 사람 같은 emphasis 배수


@dataclass(frozen=True)
class TriggerDecision:
    """TriggerScorer 산출. ``should_call_llm`` 가 True 면 Sprint 4-B 호출."""
    score: int
    threshold: int
    should_call_llm: bool
    immediate: bool                 # ≥immediate_threshold (쿨다운 무시)
    contributing: tuple[tuple[str, float], ...]   # ((event, contributed_score), ...)
    cooldown_blocked: bool          # 쿨다운으로 차단됐는가 (score 충족했어도)
    reason: str                     # 짧은 사유


# ── 핵심 함수 ────────────────────────────────────────────────────────────────


def compute_score(
    events: list[TriggerEvent] | tuple[TriggerEvent, ...],
    ctx: Optional[MarketContext] = None,
) -> tuple[int, tuple[tuple[str, float], ...]]:
    """이벤트 list → 가중 합산 점수.

    Args:
        events: 이번 틱/봉에 발생한 트리거 이벤트들
        ctx: MarketContext (None 이면 baseline 1.0 사용)

    Returns:
        (총점, contributing list) — 총점은 max 200으로 clamp.
    """
    contributing: list[tuple[str, float]] = []
    total = 0.0
    for ev in events:
        base = base_weight(ev.name)
        if base <= 0:
            continue
        dyn = 1.0
        if ctx is not None:
            dyn = float(ctx.trigger_weights.get(ev.name, 1.0))
            # clamp dyn to 0.0~2.0 (방어)
            dyn = max(0.0, min(2.0, dyn))
        intensity = max(0.0, min(2.0, float(ev.intensity)))
        contribution = base * dyn * intensity
        total += contribution
        contributing.append((ev.name, round(contribution, 2)))

    # 점수 clamp 0~200 (즉시발동 임계 100 위로도 표현 가능)
    score = int(round(max(0.0, min(200.0, total))))
    return score, tuple(contributing)


# ── 쿨다운 매니저 ────────────────────────────────────────────────────────────


class TriggerCooldown:
    """동일 (symbol, side) 쿨다운 관리. thread-safe."""

    def __init__(self, cooldown_sec: Optional[int] = None):
        self._cooldown_sec = cooldown_sec if cooldown_sec is not None else trigger_cooldown_sec()
        self._last_fire: dict[tuple[str, str], datetime] = {}
        self._lock = threading.RLock()

    def is_blocked(self, symbol: str, side: str, now: Optional[datetime] = None) -> bool:
        with self._lock:
            key = (symbol.upper(), side.upper())
            last = self._last_fire.get(key)
            if last is None:
                return False
            now = now or datetime.now(timezone.utc)
            return (now - last).total_seconds() < self._cooldown_sec

    def mark_fired(self, symbol: str, side: str, now: Optional[datetime] = None) -> None:
        with self._lock:
            key = (symbol.upper(), side.upper())
            self._last_fire[key] = now or datetime.now(timezone.utc)

    def reset(self, symbol: str, side: str) -> None:
        with self._lock:
            key = (symbol.upper(), side.upper())
            self._last_fire.pop(key, None)

    def reset_all(self) -> None:
        with self._lock:
            self._last_fire.clear()


# ── Scorer (통합 진입점) ────────────────────────────────────────────────────


class TriggerScorer:
    """이벤트 list + ctx + 쿨다운 → TriggerDecision."""

    def __init__(
        self,
        *,
        threshold: Optional[int] = None,
        immediate_threshold: Optional[int] = None,
        cooldown: Optional[TriggerCooldown] = None,
    ):
        self._threshold = threshold if threshold is not None else trigger_threshold()
        self._imm = (
            immediate_threshold if immediate_threshold is not None else trigger_immediate_threshold()
        )
        self._cooldown = cooldown or TriggerCooldown()

    @property
    def cooldown(self) -> TriggerCooldown:
        return self._cooldown

    def evaluate(
        self,
        symbol: str,
        side: str,
        events: list[TriggerEvent] | tuple[TriggerEvent, ...],
        *,
        ctx: Optional[MarketContext] = None,
        now: Optional[datetime] = None,
        mark_on_fire: bool = True,
    ) -> TriggerDecision:
        """주 진입점.

        Args:
            symbol: 포지션 심볼
            side: "LONG"/"SHORT"
            events: 이번 틱 발생 이벤트
            ctx: MarketContext (None → 정적 가중치)
            now: 시각 (테스트용 주입)
            mark_on_fire: True 면 발동 시 쿨다운 마킹.

        Returns:
            TriggerDecision
        """
        score, contributing = compute_score(events, ctx=ctx)
        immediate = score >= self._imm
        cooldown_blocked = self._cooldown.is_blocked(symbol, side, now=now)

        # 즉시발동은 쿨다운 무시
        if immediate:
            should = True
            reason = f"immediate (score={score}≥{self._imm})"
        elif score >= self._threshold:
            if cooldown_blocked:
                should = False
                reason = f"cooldown blocked (score={score}≥{self._threshold} but within {self._cooldown._cooldown_sec}s)"
            else:
                should = True
                reason = f"threshold passed (score={score}≥{self._threshold})"
        else:
            should = False
            reason = f"below threshold (score={score}<{self._threshold})"

        if should and mark_on_fire:
            self._cooldown.mark_fired(symbol, side, now=now)

        return TriggerDecision(
            score=score,
            threshold=self._threshold,
            should_call_llm=should,
            immediate=immediate,
            contributing=contributing,
            cooldown_blocked=cooldown_blocked,
            reason=reason,
        )


# ── 모듈 싱글톤 ──────────────────────────────────────────────────────────────
_default_scorer: Optional[TriggerScorer] = None
_default_lock = threading.Lock()


def get_default_scorer() -> TriggerScorer:
    global _default_scorer
    with _default_lock:
        if _default_scorer is None:
            _default_scorer = TriggerScorer()
        return _default_scorer
