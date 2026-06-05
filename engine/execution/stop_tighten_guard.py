"""engine/execution/stop_tighten_guard.py — IMP-286 진입 직후 조기 SL 래칫 차단.

배경(2026-06-01 데이터): testnet HARD_SL_HIT 24건 0%WR -4.98% = 손실 전부.
원인=타점 아니라 **진입 minute-0 손실측 SL 조임**(BTC_FAST_SL regime 핑계 24/24 손실측,
LLM TIGHTEN_SL 무가드 직접대입). 좋은 진입을 정상 눌림(노이즈) 전에 조여 털림.

해법: **조임(SL을 현재가 쪽으로 당겨 손실여유 축소)을, 진입 후 (최소 보유시간) OR
(최소 우호이동 R) 중 하나라도 충족하기 전엔 차단.** 두 escape 조건이라:
- 시간이 충분히 지났거나(min_hold) / 가격이 우호적으로 충분히 움직였으면(min_favorable_r) → 허용.
- 둘 다 아니면(=진입 직후 + 우호이동 없음) → 차단(조기 래칫 = 노이즈 즉사 방지).

BE-R(+1R 트리거)·Chandelier(TP1 후)는 우호이동이 이미 커서 자연 통과 → 정상관리 무영향.
주범(BTC_FAST_SL regime-0R, LLM minute-0)만 차단됨.

플래그: CRYPTO_EARLY_SL_GUARD_ENABLED (default ON; =0 시 항상 허용=legacy).
        CRYPTO_EARLY_SL_MIN_HOLD_SEC (default 180), CRYPTO_EARLY_SL_MIN_FAVORABLE_R (default 0.5).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Optional, Tuple


def _enabled() -> bool:
    return os.getenv("CRYPTO_EARLY_SL_GUARD_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _min_hold_sec() -> float:
    try:
        return max(0.0, float(os.getenv("CRYPTO_EARLY_SL_MIN_HOLD_SEC", "180")))
    except (TypeError, ValueError):
        return 180.0


def _min_favorable_r() -> float:
    try:
        return max(0.0, float(os.getenv("CRYPTO_EARLY_SL_MIN_FAVORABLE_R", "0.5")))
    except (TypeError, ValueError):
        return 0.5


def _is_long(position: Any) -> bool:
    side = getattr(position, "side", None)
    sv = str(getattr(side, "value", side) or "").upper()
    return sv in ("LONG", "BUY")


def _hold_seconds(position: Any, now: Optional[datetime]) -> Optional[float]:
    opened = getattr(position, "opened_at", None)
    if not isinstance(opened, datetime):
        return None
    ref = now
    if ref is None:
        ref = datetime.now(opened.tzinfo) if opened.tzinfo else datetime.now()
    try:
        return (ref - opened).total_seconds()
    except (TypeError, ValueError):
        return None


def _favorable_r(position: Any, mark: float) -> Optional[float]:
    """현재 미실현 R (MFE proxy). 진입 대비 우호이동 / 초기 리스크."""
    entry = getattr(position, "entry_price", None)
    init_sl = getattr(position, "initial_stop_loss", None) or getattr(position, "stop_loss", None)
    try:
        entry = float(entry); init_sl = float(init_sl); mark = float(mark)
    except (TypeError, ValueError):
        return None
    risk = abs(entry - init_sl)
    if risk <= 0 or entry <= 0:
        return None
    fav = (mark - entry) if _is_long(position) else (entry - mark)
    return fav / risk


def allow_sl_tighten(
    position: Any, proposed_sl: float, mark: float, *, now: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """조기 SL 조임 허용 여부.

    Returns (allowed, reason). allowed=False 면 호출자는 SL 을 바꾸지 말 것.
    - guard OFF → 항상 허용(legacy).
    - 조임 아님(완화/동일/신규설정) → 허용.
    - 조임이면: hold≥min_hold OR favorable_r≥min_favorable_r → 허용. 둘 다 아니면 차단.
    """
    if not _enabled():
        return True, "guard_disabled"
    try:
        proposed_sl = float(proposed_sl)
    except (TypeError, ValueError):
        return True, "bad_proposed_sl"  # 판단 불가 → 간섭 안 함(보수)
    cur_sl = getattr(position, "stop_loss", None)
    if cur_sl is None:
        return True, "no_current_sl"  # 스탑 없던 곳에 설정 — 조임 아님
    try:
        cur_sl = float(cur_sl)
    except (TypeError, ValueError):
        return True, "bad_current_sl"
    is_long = _is_long(position)
    # 조임 = SL 을 현재가 쪽으로(롱: 위로 / 숏: 아래로) 당김
    tighten = (proposed_sl > cur_sl) if is_long else (proposed_sl < cur_sl)
    if not tighten:
        return True, "loosen_or_same"

    hold = _hold_seconds(position, now)
    hold_ok = hold is not None and hold >= _min_hold_sec()
    fav_r = _favorable_r(position, mark)
    fav_ok = fav_r is not None and fav_r >= _min_favorable_r()
    if hold_ok or fav_ok:
        return True, f"earned hold={None if hold is None else round(hold)}s r={None if fav_r is None else round(fav_r,2)}"
    return False, (
        f"early_block hold={None if hold is None else round(hold)}s<{_min_hold_sec():.0f}s "
        f"& r={None if fav_r is None else round(fav_r,2)}<{_min_favorable_r():.2f}"
    )
