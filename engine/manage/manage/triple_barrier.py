"""Triple Barrier — TP1 / TP2 / Time stop 3중 결정성 청산.

⭐ 2026-05-23 cranky-wilbur Phase A: STOCKBOT 청산 알고리즘 포팅.

학술 backing:
  - Marcos López de Prado (2018) "Advances in Financial Machine Learning" Ch.3.
  - 단방향 SL/TP 외에 시간 경계 추가 → 결정성 보장.

단타 max_hold (env config):
  scalp = 60 min   (CRYPTO_MAX_HOLD_SCALP_MIN)
  day   = 240 min  (CRYPTO_MAX_HOLD_DAY_MIN)    -- TradeStyle.DAY (P3 배선, SSOT ON 시 활성)
  swing = 1440 min (CRYPTO_MAX_HOLD_SWING_MIN)

env 게이트:
  CRYPTO_TRIPLE_BARRIER_ENABLED (default ON)

IMP-A3 (2026-05-25) — 엔진별 분봉 세분화 :
  CRYPTO_TB_PER_ENGINE_ENABLED (default OFF) — 활성 시 multi_tf 엔진 이름 기반
  max_hold 우선 사용. 1m 단타 스캘핑이 5분~1시간 보유로 늘어지는 것을 방지.
  매핑 (env 오버라이드 가능):
    Scalp1m → 2  min  (CRYPTO_MAX_HOLD_SCALP_1M_MIN)
    Scalp3m → 10 min  (CRYPTO_MAX_HOLD_SCALP_3M_MIN)
    Day5m   → 20 min  (CRYPTO_MAX_HOLD_DAY_5M_MIN)
    Day15m  → 60 min  (CRYPTO_MAX_HOLD_DAY_15M_MIN)
  엔진 이름 매칭 실패 시 기존 스타일 매핑 fallback.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from engine.execute.execution.base import Position, PositionSide, TradeStyle

logger = logging.getLogger(__name__)


# IMP-A3: 엔진별 default max_hold (분). env 변수로 오버라이드 가능.
_PER_ENGINE_DEFAULTS: dict = {
    "Scalp1m": ("CRYPTO_MAX_HOLD_SCALP_1M_MIN", 2),
    "Scalp3m": ("CRYPTO_MAX_HOLD_SCALP_3M_MIN", 10),
    "Day5m":   ("CRYPTO_MAX_HOLD_DAY_5M_MIN",   20),
    "Day15m":  ("CRYPTO_MAX_HOLD_DAY_15M_MIN",  60),
}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
        if v < 0:
            return default
        return v
    except (TypeError, ValueError):
        return default


from engine.infra.common.env import env_bool as _env_bool  # R1: env commons SSOT (byte-identical)


from engine.infra.common.env import env_float as _env_float  # R1: env commons SSOT (byte-identical)


def is_enabled() -> bool:
    return _env_bool("CRYPTO_TRIPLE_BARRIER_ENABLED", True)


def is_per_engine_enabled() -> bool:
    """IMP-A3: 엔진별 분봉 세분화 활성 여부. default ON."""
    return _env_bool("CRYPTO_TB_PER_ENGINE_ENABLED", True)


def is_fill_grace_enabled() -> bool:
    """IMP-290 (2026-06-01): 체결 후 TIME_STOP 유예(조기진입 유예) 활성 여부.

    배경(주인님 우려): 단타 native max_hold(예: Scalp1m 2분)가 너무 타이트 →
    "진입 지점이 무조건 바닥" 가정 압박. fill 직후 grace 동안 TIME_STOP 만 유예해
    조기 진입에 숨 쉴 공간 부여(평단/ladder 없이). default ON; explicit OFF is rollback.
    """
    return _env_bool("CRYPTO_TB_FILL_GRACE_ENABLED", True)


_FILL_GRACE_MAX_MIN = 60  # 상한 — "조기진입 유예"는 분 단위라 60분 초과 무의미(오설정 가드).


def fill_grace_minutes() -> int:
    """IMP-290: TIME_STOP 유예 분(default 3, 토론 권고 3~5 의 보수적 하단).

    운영 오설정 방지: 60분 상한 clamp(_env_int 가 음수→default 처리). grace 가
    과도하게 크면 TIME_STOP 이 무력화될 수 있어 sane cap 적용.
    """
    return min(_env_int("CRYPTO_TB_FILL_GRACE_MIN", 3), _FILL_GRACE_MAX_MIN)


def within_fill_grace(holding_minutes: Optional[int]) -> bool:
    """IMP-290: 체결 후 grace 분 미만이면 True → TIME_STOP 평가 skip.

    enabled OFF / holding_minutes None / grace<=0 → False(유예 없음, 기존 동작).
    ⚠️ TIME_STOP 만 유예 — SL/TP 는 별도 경로라 영향 없음(호출부에서 분리 보장).
    """
    if not is_fill_grace_enabled():
        return False
    if holding_minutes is None:
        return False
    g = fill_grace_minutes()
    if g <= 0:
        return False
    return holding_minutes < g


def get_max_hold_for_engine(engine_name: str) -> Optional[int]:
    """IMP-A3: 엔진 이름 기반 max_hold (분). 매핑 없으면 None.

    매핑 테이블에 정의된 엔진(Scalp1m/Scalp3m/Day5m/Day15m) 만 반환.
    그 외(TrendPullback, MomentumBurst 등 5분 폴링 기반) 는 None →
    호출부에서 기존 스타일 매핑(get_max_hold_minutes)으로 fallback.
    """
    if not engine_name:
        return None
    entry = _PER_ENGINE_DEFAULTS.get(engine_name)
    if entry is None:
        return None
    env_name, default = entry
    return _env_int(env_name, default)


def is_extend_on_proof_enabled() -> bool:
    """IMP-289 (2026-06-01): Option C — 입증 기반 hold-time 확장 게이트.

    default ON. per-engine native horizon(짧은 고삐)으로 시작한 SWING 포지션이
    *입증*되면 swing horizon 으로 확장. OFF 시 순수 per-engine(짧은 고삐 고정).
    """
    return _env_bool("CRYPTO_TB_EXTEND_ON_PROOF", True)


def _proof_r_threshold() -> float:
    """입증 판정 favorable-R 임계 (default 0.5R)."""
    return _env_float("CRYPTO_TB_PROOF_R", 0.5)


def is_hold_proven(position: Position, favorable_r: Optional[float] = None) -> bool:
    """IMP-289: 포지션이 swing horizon 확장 자격을 *입증*했는가.

    입증 신호(셋 중 하나):
      - tp1_hit: 부분익절 도달(이익 실현 = 입증)
      - promoted_at: 진짜 SCALP→SWING 승격 발생(수익 임계 통과)
      - favorable_r >= CRYPTO_TB_PROOF_R(0.5R): 중간 진행 입증(mark 제공 시)
    """
    if getattr(position, "tp1_hit", False):
        return True
    if getattr(position, "promoted_at", None) is not None:
        return True
    if favorable_r is not None:
        try:
            if float(favorable_r) >= _proof_r_threshold():
                return True
        except (TypeError, ValueError):
            return False
    return False


def resolve_max_hold(position: Position, favorable_r: Optional[float] = None) -> int:
    """IMP-A3: position-specific max_hold. 엔진 매핑 > 스타일 매핑.

    per_engine_enabled OFF 또는 position.signal_engine 미매핑 시 기존 스타일
    기반 매핑(get_max_hold_minutes)으로 fallback — 100% 회귀 호환.

    IMP-289 (Option C, 2026-06-01): per-engine ON 일 때, SWING 으로 resolved/승격된
    포지션은 native(짧은) horizon 으로 시작하되 *입증*(is_hold_proven)되면 swing
    horizon 으로 확장한다 — "day가 입증되면 스윙처럼" (주인님 의도). 입증 전엔
    native 고삐(예: Day15m 60min) 유지로 5m/15m edge 의 24h overstay 차단.
    SCALP 스타일/미입증/extend OFF 면 native 그대로(기존 동작).
    """
    if is_per_engine_enabled():
        engine_name = getattr(position, "signal_engine", "") or ""
        per_engine = get_max_hold_for_engine(engine_name)
        if per_engine is not None and per_engine > 0:
            style_hold = get_max_hold_minutes(position.trade_style)
            # Option C: SWING + 입증 + style horizon 이 더 길 때만 확장(축소 금지).
            if (
                is_extend_on_proof_enabled()
                and position.trade_style == TradeStyle.SWING
                and style_hold > per_engine
                and is_hold_proven(position, favorable_r)
            ):
                return style_hold
            return per_engine
    return get_max_hold_minutes(position.trade_style)


def _exit_vol_maxhold_mode() -> str:
    """AB-0027 D6 slice3: off | observe | enforce. default observe."""
    raw = os.environ.get("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "off"


def _maxhold_lengthen_enabled() -> bool:
    """enforce 내 calm 연장(factor>1.0) 허용 여부. **default OFF(downside-only)** — 첫 슬라이스는
    단축만(panic/elevated cut).

    ⚠️ Codex S2: lengthen ON 전 **ATS 엔진캡(_ENGINE_EXTEND_CAP) 보존** 필요. D6 는 ATS 적용 後
    곱하므로 calm 1.25×ATS_cap 이 캡을 초과할 수 있다(예: 240→300). 연장 opt-in 시 final=min(엔진캡,
    vol_adjusted) 합성 + 테스트 선결. (현재 default OFF 라 downside-only 경로 무영향.)"""
    raw = os.environ.get("CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED")
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def apply_vol_state_to_max_hold(base_hold: int, vol_state: Optional[str]) -> int:
    """D6 slice3: max_hold(분)을 vol_state 로 적응. off/observe → base 그대로(byte-identical).

    enforce → base × max_hold_vol_factor. **downside-only 기본**: panic/elevated 단축(노출↓);
    calm 연장(factor>1.0)은 lengthen 서브플래그 OFF(기본)면 무시 → 보유 연장 금지(치명방향 차단).
    결과는 ≥1분(양수) 보장. vol_state None / factor 1.0 → 무변경.
    """
    # Codex S2: base_hold≤0 = time-stop 비활성(>0 게이트). D6 가 1분으로 뒤집지 않게 그대로 반환.
    if base_hold is None or base_hold <= 0:
        return base_hold
    mode = _exit_vol_maxhold_mode()
    if mode != "enforce" or vol_state is None:
        if mode == "observe" and vol_state is not None:
            try:
                from engine.decide.signal.threshold_resolver import max_hold_vol_factor
                f = max_hold_vol_factor(vol_state)
                if f != 1.0:
                    logger.info("[exit_vol] max_hold %d->%d vol=%s (observe, 무적용)",
                                base_hold, max(1, int(round(base_hold * f))), vol_state)
            except Exception:  # noqa: BLE001
                pass
        return base_hold
    try:
        from engine.decide.signal.threshold_resolver import max_hold_vol_factor
        factor = max_hold_vol_factor(vol_state)
    except Exception:  # noqa: BLE001 — 실패 시 무변경(보수)
        return base_hold
    if not (factor == factor and factor > 0) or factor == 1.0:
        return base_hold
    if factor > 1.0 and not _maxhold_lengthen_enabled():
        return base_hold   # downside-only — calm 연장 무시
    try:
        adjusted = max(1, int(round(base_hold * factor)))
    except (TypeError, ValueError, OverflowError):
        return base_hold
    logger.info("[exit_vol] max_hold %d->%d vol=%s (enforce)", base_hold, adjusted, vol_state)
    return adjusted


def get_max_hold_minutes(style: TradeStyle) -> int:
    """스타일별 max_hold (분). scalp 60 / day 240 / swing 1440.

    TF_STYLE_SR_REDESIGN P3: DAY 를 style 맵에 배선(그동안 get_max_hold_day_minutes 가
    정의됐으나 호출되지 않아 DAY 가 scalp-60 을 상속하던 dead-code 갭 해소). DAY 가 day-leverage
    (8/6/4)와 scalp-60 타임스톱을 동시에 받던 비정합을 봉합 — DAY 는 이제 240분(CRYPTO_MAX_HOLD_DAY_MIN).
    ⚠️ byte-identical 기본값: STYLE_SSOT OFF(default) 에선 DAY 포지션이 생성되지 않아(executor 가
    scalp/swing 만 산출) 이 분기는 미도달 → scalp/swing 동작 불변. SSOT ON 일 때만 DAY 가 240 을 받음.
    """
    if style == TradeStyle.SWING:
        return _env_int("CRYPTO_MAX_HOLD_SWING_MIN", 1440)
    if style == TradeStyle.DAY:
        return get_max_hold_day_minutes()
    # default scalp
    return _env_int("CRYPTO_MAX_HOLD_SCALP_MIN", 60)


def get_max_hold_day_minutes() -> int:
    """단타 day(중-단기) max_hold — 별도 호출용."""
    return _env_int("CRYPTO_MAX_HOLD_DAY_MIN", 240)


@dataclass(frozen=True)
class ExitDecision:
    """Triple Barrier 청산 결정."""
    reason: str          # "tp1" / "tp2" / "time_stop"
    exit_price: float    # 청산 가격 (mark_price 또는 barrier)
    full_exit: bool      # True=전량 / False=부분 (TP1)
    detail: str          # 사람이 읽을 수 있는 사유


def evaluate_triple_barrier(
    position: Position,
    current_price: float,
    current_time: Optional[datetime] = None,
    holding_minutes: Optional[int] = None,
) -> Optional[ExitDecision]:
    """Triple Barrier 청산 결정.

    우선순위: TP2 (tp1_hit 후) > TP1 > Time stop.
    SL은 별도 경로(PositionMonitor 1단계)에서 평가 — Triple Barrier 범위 외.

    Args:
        position: Position
        current_price: 현재가
        current_time: 현재 시각 (None → datetime.now(UTC))
        holding_minutes: 보유 분 (None → position.opened_at 으로 계산)

    Returns:
        ExitDecision 또는 None (barrier 미도달).
    """
    if not is_enabled():
        return None
    if current_price is None or current_price <= 0:
        return None

    is_long = position.side == PositionSide.LONG

    # 1. TP2 (tp1_hit 후만 평가)
    if position.tp1_hit and position.take_profit_2 is not None:
        tp2 = position.take_profit_2
        tp2_hit = (is_long and current_price >= tp2) or \
                  (not is_long and current_price <= tp2)
        if tp2_hit:
            return ExitDecision(
                reason="tp2",
                exit_price=current_price,
                full_exit=True,
                detail=f"TP2({tp2:.4f}) hit @ {current_price:.4f}",
            )

    # 2. TP1 (tp1_hit=False, partial_tp1_done=False)
    if (not position.tp1_hit) and (not position.partial_tp1_done) \
            and position.take_profit_1 is not None:
        tp1 = position.take_profit_1
        tp1_hit = (is_long and current_price >= tp1) or \
                  (not is_long and current_price <= tp1)
        if tp1_hit:
            return ExitDecision(
                reason="tp1",
                exit_price=current_price,
                full_exit=False,
                detail=f"TP1({tp1:.4f}) hit @ {current_price:.4f}",
            )

    # 3. Time stop
    # IMP-A3: position-specific resolver (엔진별 분봉 세분화 우선, fallback=style)
    # IMP-289: favorable_r 전달 → SWING 입증 시 native→swing horizon 확장.
    _fav_r: Optional[float] = None
    try:
        from engine.execute.execution.r_multiples import execution_r
        _fav_r = execution_r(position, current_price)
    except Exception:  # noqa: BLE001 — R 산출 실패는 입증신호 미제공(tp1_hit/promoted_at 만 사용)
        _fav_r = None
    max_hold = resolve_max_hold(position, favorable_r=_fav_r)
    if max_hold > 0:
        hm = holding_minutes
        if hm is None:
            if position.opened_at is None:
                return None
            ct = current_time if current_time is not None else datetime.now(timezone.utc)
            opened = position.opened_at
            if opened.tzinfo is None:
                opened = opened.replace(tzinfo=timezone.utc)
            hm = int((ct - opened).total_seconds() / 60)
        # IMP-290: fill grace — 체결 후 grace 분 미만이면 TIME_STOP 유예(SL/TP 무관).
        if hm >= max_hold and not within_fill_grace(hm):
            return ExitDecision(
                reason="time_stop",
                exit_price=current_price,
                full_exit=True,
                detail=f"time_stop {hm}min >= max_hold {max_hold}min "
                       f"(style={position.trade_style.value})",
            )

    return None
