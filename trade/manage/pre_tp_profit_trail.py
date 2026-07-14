"""engine/manage/manage/pre_tp_profit_trail.py — IMP(2026-06-01) pre-TP 결정론적 이익 트레일.

배경(주인님 지적): 이익보호가 (1)BE_R(+1R) (2)Chandelier(TP1 후) (3)LLM 재량(trigger-scorer
스로틀로 calm 포지션은 ~30분에 한 번만 리뷰) 에만 의존 → **entry~+1R/TP1 구간 + calm 포지션의
중간이익이 무방비**. "롱이 오르다 중반 눌리고 반등하면 그 눌림 지점에 SL" 같은 결정론 트레일 부재.

해법: **매 monitor 틱 실행**(LLM 무관) 되는 결정론적 트레일 —
- TP1 *전* 에만 동작(TP1 후엔 Chandelier 가 인계).
- favorable_r ≥ trigger 면(충분히 이익) SL 을 **wider-of-two** 로 트레일한다 (B-WOT 2026-07-14):
  · 구조 = 최근 스윙극값 ∓ ATR버퍼 (`compute_structural_trail_candidate`)
  · ATR peak = peak ∓ mult×ATR (**mark-추종 아님** — 구 "팍 쪼임" 재도입 금지)
  · wider = long min / short max → 구조 조기 flip 시 ATR 이 하한, 구조 넓으면 구조 유지
  · 구조 불명확(캔들 부족) 시 ATR peak 단독 백업 (no-op 공백 봉합)
- 대표님 2026-07-08: 구 `mark ∓ ATR×mult` 단독 삭제. B-WOT offline(paper n=60) wire 판정.
- **early-SL-guard 와 일관**(allow_sl_tighten 통과) + ratchet-only + 단방향.
- BE_R/Chandelier 와 중복 없음(트리거·구간 분리).

플래그: CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED(default ON) / _TRIGGER_R(0.5).
        CRYPTO_PRE_TP_WOT_ATR_MULT(default 2.0) / _SWING(default 3.0) = 수치 튜닝 only.
        스윙 lookback·버퍼 = structural_stop SSOT.
"""
from __future__ import annotations

import os
from typing import Any, Optional

from .chandelier_stop import update_position_sl_ratchet, update_recent_extreme
from trade.levels.stops import compute_wider_of_two_trail_candidate
# R3 dedup(2026-06-13): _favorable_r verbatim copy → r_multiples SSOT 위임(inline 동작 정확 보존).
from trade.execute.r_multiples import favorable_r as _favorable_r


def is_enabled() -> bool:
    return os.getenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _uses_swing_trail(trade_style: Any) -> bool:
    # swing **및 day** = 긴 보유 → 넓은/늦은 트레일(조기절단 방지). scalp 만 빠른 0.5R/2.0x.
    # TF_STYLE_SR_REDESIGN(2026-06-14): DAY tier(240min) live 유입 → swing 측 트레일로 묶음
    # (대표님 핵심불만=조기절단). enum-safe: Position.trade_style 은 TradeStyle enum → .value 우선.
    v = getattr(trade_style, "value", trade_style)
    return str(v or "").strip().lower() in ("swing", "day")


def _trigger_r(trade_style: str = "") -> float:
    # IMP-331: 스윙/day 는 더 늦게 trail(1.0R) — 작은 +R 에 본절로 당겨 노이즈 반등에 털리는 것 방지
    # (ETH 사고: 0.99R 에서 본절 당김 → 반등 청산). 값 근거=breakeven 1R 일관. scalp 만 0.5R.
    # TF_STYLE_SR_REDESIGN: day(240min hold)는 swing 측(1.0R) — 짧은 0.5R 은 day move 조기절단.
    if _uses_swing_trail(trade_style):
        try:
            return max(0.0, float(os.getenv("CRYPTO_PRE_TP_TRAIL_TRIGGER_R_SWING", "1.0")))
        except (TypeError, ValueError):
            return 1.0
    try:
        return max(0.0, float(os.getenv("CRYPTO_PRE_TP_TRAIL_TRIGGER_R", "0.5")))
    except (TypeError, ValueError):
        return 0.5


def _wot_atr_mult(trade_style: Any = "") -> float:
    """B-WOT peak-ATR 배수(수치 튜닝 env only — 방식 on/off 토글 아님).

    scalp default 2.0 · swing/day 3.0 (구 pre-TP ATR mult 관례 · offline atr_mult=2.0 wire).
    """
    if _uses_swing_trail(trade_style):
        raw = os.getenv("CRYPTO_PRE_TP_WOT_ATR_MULT_SWING", "3.0")
        default = 3.0
    else:
        raw = os.getenv("CRYPTO_PRE_TP_WOT_ATR_MULT", "2.0")
        default = 2.0
    try:
        v = float(raw)
        return v if (v == v and v > 0) else default
    except (TypeError, ValueError):
        return default


def apply_pre_tp_profit_trail(
    position: Any, mark: float, atr: Optional[float], candles: Any = None,
) -> bool:
    """pre-TP1 결정론 이익 트레일 1 cycle. Returns True if SL ratcheted.

    매 틱 호출. tp1_hit 후엔 no-op(Chandelier 인계). favorable_r<trigger 면 no-op.
    ``candles`` = 트레일 TF 캔들(모니터가 스냅샷에서 공급, 기본 15m).
    B-WOT: candidate = wider(structure, peak-ATR). 구조 불가 시 peak-ATR 백업.
    """
    if not is_enabled():
        return False
    if getattr(position, "tp1_hit", False):
        return False  # post-TP1 = Chandelier 영역
    try:
        mark_f = float(mark)
    except (TypeError, ValueError):
        return False
    if mark_f <= 0:
        return False
    try:
        atr_f = float(atr)
    except (TypeError, ValueError):
        return False
    if atr_f <= 0 or atr_f != atr_f:
        return False

    # IMP-331: trade_style 별 trigger (swing/day 는 늦게 1.0R → 노이즈 내성↑, scalp 0.5R).
    _ts = getattr(position, "trade_style", "")
    fav_r = _favorable_r(position, mark_f)
    if fav_r is None or fav_r < _trigger_r(_ts):
        return False  # 아직 충분히 이익 아님 → 트레일 안 함(swing 1.0R / scalp 0.5R)

    # peak 갱신(ATR 앵커) — chandelier 와 동일 recent_high/low ratchet
    try:
        update_recent_extreme(position, mark_f)
    except Exception:  # noqa: BLE001 — peak 실패해도 구조 후보는 진행
        pass

    # B-WOT: wider(structure, peak-ATR). mark-follow 단독 금지.
    candidate = compute_wider_of_two_trail_candidate(
        position, candles, atr_f, mark_f, atr_mult=_wot_atr_mult(_ts),
    )
    if candidate is None or candidate <= 0:
        return False

    # early-SL-guard 일관성: 조기/우호부족 시 조임 금지 (favorable_r≥trigger 라 통상 통과)
    try:
        from .stop_tighten_guard import allow_sl_tighten
        ok, _ = allow_sl_tighten(position, candidate, mark_f)
        if not ok:
            return False
    except Exception:  # noqa: BLE001 — 가드 실패는 트레일 보류(보수)
        return False

    # ratchet-only(단방향) — 절대 SL 완화/역행 안 함
    return update_position_sl_ratchet(position, candidate)
