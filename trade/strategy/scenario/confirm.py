"""Phase C — 확증 스테이지 공통 계약 (A-C1, 2026-07-14).

관찰 → 의견 → **시나리오 도면** → **확증** → 진입 → 리스크 → 관리.

본 모듈 = **확증 모드·큐 상태 의미·retest-reclaim 판정** SSOT.
전이 실행(상태 쓰기·fire)은 ``queue.py`` 소유. 여기서는 순수 판정만.

설계 근거:
  · ``PIPELINE_SKELETON_PLAN.md`` Phase C
  · ``ENTRY_ARCHITECTURE_REDESIGN`` — retest-reclaim 확증 = 공통 계약
  · breakout raw 확증 전 체결 금지 (B-3.5 / A-C2 연계)

불변:
  · 큐 상태 **rename 금지** (영속 호환) — 의미 표만 고정
  · 새 주문경로 금지 · fire 는 기존 ENTER_1/2 + risk gate
  · lookahead 0 (확증 = 마감봉 low/high/close 만)
"""
from __future__ import annotations

import math
import os
from typing import Any, Mapping, Optional, Sequence

from trade.strategy.scenario.types import (
    ABORT,
    APPROACH_CONFIRM,
    BROKEN,
    ENTER_1,
    ENTER_2,
    MANAGE,
    OBS_FAMILY_BREAKOUT_STOP,
    OBS_FAMILY_LEVEL_RETEST,
    OBS_FAMILY_OWN_LEVEL,
    RECLAIMED,
    RETESTING,
    ST_BREAKOUT_RETEST_LONG,
    ST_OWN_LEVEL,
    ST_SUPPORT_BREAKDOWN_SHORT,
    ST_TREND_CONTINUATION_LONG,
    ST_TREND_CONTINUATION_SHORT,
    ST_IMPULSE_LONG,
    ST_IMPULSE_SHORT,
    ST_VPVR_BOUNCE_LONG,
    ST_VPVR_BOUNCE_SHORT,
    WATCH,
)

# retest_reclaim 확증 필수 도면(동적앵커·정적노드 무관 — 이름은 "reclaim confirm" 계약, anchor 종류 아님):
# §10: impulse 도 shallow-pullback 후 종가복귀 확증 필수(모멘텀 chase 방지) → retest_reclaim
# §7: 매물대 노드 반등도 rejection 확인 필수("닿자마자" 금지) → retest_reclaim (reclaim close)
_RECLAIM_CONFIRM_TYPES = (
    ST_TREND_CONTINUATION_LONG, ST_TREND_CONTINUATION_SHORT,
    ST_IMPULSE_LONG, ST_IMPULSE_SHORT,
    ST_VPVR_BOUNCE_LONG, ST_VPVR_BOUNCE_SHORT,
)

# ── 확증 모드 (도면 종류별 “언제 무장하나”) ──────────────────────────────
# zone_touch:     mark 가 enter1 터치 (MR / pullback / level-retest 라이브)
# retest_reclaim: 봉 기준 되돌림+reclaim (own_level · breakout_stop 확증 필수)
# strict_close:   retest_reclaim 별칭 (문서/C2 표기 호환)
CONFIRM_ZONE_TOUCH = "zone_touch"
CONFIRM_RETEST_RECLAIM = "retest_reclaim"
CONFIRM_STRICT_CLOSE = "strict_close"  # → resolve 시 retest_reclaim 로 정규화

_VALID_MODES = frozenset({CONFIRM_ZONE_TOUCH, CONFIRM_RETEST_RECLAIM, CONFIRM_STRICT_CLOSE})

# ── 큐 상태 의미 표 (rename 금지 — 의미만 문서/코드 SSOT) ────────────────
# role: plan_only | confirm_wait | confirm_ok | armed_leg1 | armed_leg2 | terminal_*
QUEUE_STATE_MEANING: dict[str, dict[str, Any]] = {
    WATCH: {
        "role": "plan_only",
        "ko": "도면만",
        "armed": False,
        "confirm_wait": False,
        "note": "시나리오 좌표 적재 · 확증 전",
    },
    APPROACH_CONFIRM: {
        "role": "confirm_wait",
        "ko": "확증 대기(근접)",
        "armed": False,
        "confirm_wait": True,
        "note": "target/confirm_level 근접 · fire 금지",
    },
    RETESTING: {
        "role": "confirm_wait",
        "ko": "확증 대기(retest)",
        "armed": False,
        "confirm_wait": True,
        "note": "named retest 중 · fire 금지",
    },
    BROKEN: {
        "role": "confirm_wait",
        "ko": "레벨 붕괴 관측",
        "armed": False,
        "confirm_wait": True,
        "note": "named break 이벤트 · reclaim 대기",
    },
    RECLAIMED: {
        "role": "confirm_ok",
        "ko": "reclaim 완료",
        "armed": False,
        "confirm_wait": False,
        "note": "확증 통과 직후 · ENTER 전이 직전 표기용",
    },
    ENTER_1: {
        "role": "armed_leg1",
        "ko": "1차 진입/무장",
        "armed": True,
        "confirm_wait": False,
        "note": "확증 통과 후 leg1 fire 가능",
    },
    ENTER_2: {
        "role": "armed_leg2",
        "ko": "2차 진입",
        "armed": True,
        "confirm_wait": False,
        "note": "leg2 fire 가능 (leg_policy 허용 시)",
    },
    MANAGE: {
        "role": "terminal_manage",
        "ko": "관리 인계",
        "armed": False,
        "confirm_wait": False,
        "note": "position_monitor 소유",
    },
    ABORT: {
        "role": "terminal_abort",
        "ko": "실패 폐기",
        "armed": False,
        "confirm_wait": False,
        "note": "invalidated|runaway|expired",
    },
}

PRE_ENTRY_STATES = frozenset({WATCH, APPROACH_CONFIRM, RETESTING, BROKEN, RECLAIMED})
CONFIRM_WAIT_STATES = frozenset({APPROACH_CONFIRM, RETESTING, BROKEN})
ARMED_STATES = frozenset({ENTER_1, ENTER_2})


def state_meaning(state: str) -> dict[str, Any]:
    """상태 라벨 → 의미 dict. 미지 상태 = 보수적 빈 메타."""
    return dict(QUEUE_STATE_MEANING.get(str(state or ""), {
        "role": "unknown", "ko": "미지", "armed": False, "confirm_wait": False, "note": "",
    }))


def is_armed_state(state: str) -> bool:
    return str(state or "") in ARMED_STATES


def is_confirm_wait_state(state: str) -> bool:
    return str(state or "") in CONFIRM_WAIT_STATES


def is_pre_entry_state(state: str) -> bool:
    return str(state or "") in PRE_ENTRY_STATES


def breakout_retest_path_enabled() -> bool:
    """A-C2: breakout_retest/breakdown → candle retest_reclaim 강제. default ON.

    ``CRYPTO_BREAKOUT_RETEST_PATH_ENABLED=0`` → zone_touch 롤백.
    raw stop-entry(``CRYPTO_ARCHETYPE_BREAKOUT_ENABLED``) 와 독립 · 기본 OFF 유지.
    """
    return os.getenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def resolve_confirm_mode(rec: Mapping[str, Any]) -> str:
    """시나리오 레코드 → 확증 모드.

    우선순위:
      1) 명시 ``confirm_mode`` 필드 (빌더/영속)
      2) scenario_type / observe_family 기본 매핑
      3) zone_touch (순수 MR 기본)

    retest_reclaim 필수:
      · own_level / breakout_stop
      · A-C2: breakout_retest_long / support_breakdown_short / level_retest family
        (path ON 시 — 확증 전 체결 금지, raw −EV 대비)
    """
    raw = str(rec.get("confirm_mode") or "").strip().lower()
    if raw in _VALID_MODES:
        return CONFIRM_RETEST_RECLAIM if raw == CONFIRM_STRICT_CLOSE else raw

    st = str(rec.get("scenario_type") or "").strip()
    of = str(rec.get("observe_family") or "").strip()
    if st == ST_OWN_LEVEL or of == OBS_FAMILY_OWN_LEVEL:
        return CONFIRM_RETEST_RECLAIM
    if of == OBS_FAMILY_BREAKOUT_STOP:
        return CONFIRM_RETEST_RECLAIM
    if st in _RECLAIM_CONFIRM_TYPES:   # §9/§10/§7: continuation·impulse 눌림 · 매물대 노드 rejection 확증
        return CONFIRM_RETEST_RECLAIM
    # A-C2: named level-retest · breakdown
    if breakout_retest_path_enabled():
        if st in (ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT):
            return CONFIRM_RETEST_RECLAIM
        if of == OBS_FAMILY_LEVEL_RETEST:
            return CONFIRM_RETEST_RECLAIM
    return CONFIRM_ZONE_TOUCH


def needs_candle_confirm(rec: Mapping[str, Any]) -> bool:
    """candles_fn 조회·retest_reclaim 판정이 필요한지."""
    return resolve_confirm_mode(rec) == CONFIRM_RETEST_RECLAIM


def resolve_confirm_level(rec: Mapping[str, Any]) -> Optional[float]:
    """확증 레벨. confirm_level 우선 · 없으면 enter1 프록시(own_level 미검증 폴백)."""
    for key in ("confirm_level", "enter1"):
        raw = rec.get(key)
        if raw is None or raw == "":
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            return v
    return None


def confirm_window_bars(style: Optional[str] = None) -> int:
    """확증 창(봉 수). env CRYPTO_CONFIRM_WINDOW → CRYPTO_OWNLEVEL_CONFIRM_WINDOW → 16.

    style 인자는 향후 style-aware 창용(현재 미소비 — 환경/기본만). 0-A: 직관 하드코딩 회피.
    """
    del style  # reserved
    for name in ("CRYPTO_CONFIRM_WINDOW", "CRYPTO_OWNLEVEL_CONFIRM_WINDOW"):
        raw = os.getenv(name)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            v = int(float(raw))
            if v >= 1:
                return v
        except (TypeError, ValueError):
            continue
    return 16


def filter_candles_since_enqueue(
    candles: Sequence[Any],
    enqueue_ts: Any,
    *,
    parse_ts_fn=None,
) -> list:
    """enqueue 이후 봉만 (pre-signal retest 오확증 차단).

    parse_ts_fn: queue._parse_ts 주입(순환 import 회피). None 이면 필터 스킵=원본 복사.
    timestamp 부재/파싱불가 봉은 **포함**(보수 — 미확증보다 확증쪽).
    enqueue 파싱 실패 시 raw candles.
    """
    if not candles:
        return []
    if parse_ts_fn is None or not enqueue_ts:
        return list(candles)
    enq = parse_ts_fn(enqueue_ts)
    if enq is None:
        return list(candles)
    enq_ms = enq.timestamp() * 1000.0
    out: list = []
    for c in candles:
        cts = getattr(c, "timestamp", None)
        try:
            cms = float(cts)
            if cms < 1e12:  # sec → ms
                cms *= 1000.0
        except (TypeError, ValueError):
            cms = None
        if cms is None or cms >= enq_ms:
            out.append(c)
    return out


def evaluate_retest_reclaim(
    rec: Mapping[str, Any],
    candles: Optional[Sequence[Any]],
    *,
    parse_ts_fn=None,
    window: Optional[int] = None,
) -> bool:
    """공통 retest-reclaim 확증 판정.

    True = 확증 통과 → 호출부가 ENTER_1 로 무장 가능.
    candles 없음/레벨 없음/미확증 → False (안전: 전진 금지).
    부작용 0 · lookahead 0.
    """
    if not candles:
        return False
    level = resolve_confirm_level(rec)
    if level is None:
        return False
    side = str(rec.get("side") or "long").lower()
    is_long = side == "long"
    win = int(window) if window is not None else confirm_window_bars(rec.get("trade_style"))
    if win < 1:
        return False
    since = filter_candles_since_enqueue(
        candles, rec.get("enqueue_ts", ""), parse_ts_fn=parse_ts_fn,
    )
    if not since:
        return False
    try:
        from trade.strategy.engines.setup_primitives import retest_reclaim_confirmed
        idx = retest_reclaim_confirmed(since, level, is_long=is_long, window=win)
        return idx is not None
    except Exception:  # noqa: BLE001 — 확증 실패=미통과(안전)
        return False


def default_confirm_mode_for_builder(
    *,
    scenario_type: str = "",
    observe_family: str = "",
    entry_mode: str = "",
) -> str:
    """빌더용 기본 confirm_mode (ZoneScenario 필드 세팅)."""
    st = str(scenario_type or "").strip()
    of = str(observe_family or "").strip()
    em = str(entry_mode or "").strip().lower()
    if st == ST_OWN_LEVEL or of in (OBS_FAMILY_OWN_LEVEL, OBS_FAMILY_BREAKOUT_STOP):
        return CONFIRM_RETEST_RECLAIM
    if st in _RECLAIM_CONFIRM_TYPES:   # §9/§10/§7: continuation·impulse 눌림 · 매물대 노드 rejection 확증
        return CONFIRM_RETEST_RECLAIM
    if em == "stop":
        # stop-entry 도면은 raw fire 금지 — 확증 모드 강제
        return CONFIRM_RETEST_RECLAIM
    if breakout_retest_path_enabled():
        if st in (ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT):
            return CONFIRM_RETEST_RECLAIM
        if of == OBS_FAMILY_LEVEL_RETEST:
            return CONFIRM_RETEST_RECLAIM
    return CONFIRM_ZONE_TOUCH


__all__ = [
    "CONFIRM_ZONE_TOUCH",
    "CONFIRM_RETEST_RECLAIM",
    "CONFIRM_STRICT_CLOSE",
    "QUEUE_STATE_MEANING",
    "PRE_ENTRY_STATES",
    "CONFIRM_WAIT_STATES",
    "ARMED_STATES",
    "state_meaning",
    "is_armed_state",
    "is_confirm_wait_state",
    "is_pre_entry_state",
    "breakout_retest_path_enabled",
    "resolve_confirm_mode",
    "needs_candle_confirm",
    "resolve_confirm_level",
    "confirm_window_bars",
    "filter_candles_since_enqueue",
    "evaluate_retest_reclaim",
    "default_confirm_mode_for_builder",
]
