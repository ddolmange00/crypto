"""engine/execute/execution/pre_tp_giveback.py — IMP-359 Pre-TP MFE Giveback Capture (live).

배경(주인님 익절 확보 관심 + IMP-356-360 설계서): TP1 도달 *전* 이라도 MFE(최대 우호 R)가
일정 R 도달 후 **되돌림(giveback)** 시 SL 을 fee-aware micro-profit 위치로 ratchet → "이미 난
이익을 확실히 챙김". 기존 `pre_tp_profit_trail`(ATR 거리 추종)은 저변동/range 에서 ATR 거리가
너무 넓어(추세 없음) 중간이익을 못 챙기는 갭이 있다. giveback 은 peak 대비 *되돌린 비율*로
판정하므로 저변동에서도 빠르게 익절 확보(설계서 "quiet/range 는 trend 보다 낮은 trigger 필요").

메커니즘:
- TP1 *전* 에만(TP1 후엔 Chandelier 가 인계).
- peak_r(=position.max_favorable_r, monitor 가 매 틱 갱신) ≥ trigger_R 로 의미있는 이익 도달 +
  giveback(peak_r − 현재 fav_r) 이 절대 R 또는 fraction 임계 초과 시 →
  would_sl = entry ± (peak_r × keep_fraction) × initial_risk (locked-profit 위치).
- no-retreat: would_sl 이 현재 SL 보다 *보호방향*(롱=위/숏=아래)일 때만 ratchet.
- fee-aware: locked_r < min_net_profit_r 이면 skip(수수료 못 커버하는 미세 락 방지).

**플래그**(R9 2026-06-23, 대표님 도리: observe 중간상태 제거 — 독립무기 on/off):
`CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED`(default ON=live `update_position_sl_ratchet` no-retreat ratchet /
off=rollback). MODE 토글 폐기.

⚠️ **임계값 = 0-A 연구·실무 합의 디폴트**(trigger 0.5R=의미있는 이익·keep 0.5=peak MFE 절반 락[trailing
표준]·frac 0.5=50% 되돌림[클래식]·min_net 0.1R=taker 왕복 fee floor). Stage-2 cohort(mfe_path giveback
분포 scripts/analyze_mfe_path.py giveback_r_p50/p75, engine×regime cell)로 *보정*은 봇 ON 후 — 보정 전에도
설계는 live(데이터-게이팅 금지, [[feedback_design_first_data_last]]). no-retreat·crossed-stop·fee 가드가 안전 바닥.
[[feedback_promote_preserve_scalp_profit]] [[feedback_backtest_vs_testnet]]
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.execute.execution.base import PositionSide


def is_enabled() -> bool:
    """on/off (default ON=live ratchet). R9(2026-06-23, 대표님 도리): MODE(observe/enforce) 제거 —
    검증설계 live 고정. off(env CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED=0)=rollback(판정 NONE=SL 무변경)."""
    return os.getenv("CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _f(env: str, default: float) -> float:
    try:
        return float(os.getenv(env, str(default)))
    except (TypeError, ValueError):
        return default


# ── 임계 (0-A 연구·실무 합의 디폴트, live. Stage-2 cohort=mfe_path giveback 분포로 *보정* 봇ON 후) ──
def _trigger_r() -> float:
    """peak_r 이 이 R 이상 도달해야 giveback 판정(의미있는 이익 전엔 무시)."""
    return max(0.0, _f("CRYPTO_GIVEBACK_TRIGGER_R", "0.5"))


def _giveback_r() -> float:
    """절대 되돌림 임계(R). peak−fav 이 이 이상이면 발화 후보."""
    return max(0.0, _f("CRYPTO_GIVEBACK_R", "0.3"))


def _giveback_frac() -> float:
    """되돌림 비율 임계(peak 대비). 절대 R 또는 이 비율 중 하나 충족 시 발화 후보."""
    v = _f("CRYPTO_GIVEBACK_FRAC", "0.5")
    return min(max(v, 0.0), 1.0)


def _keep_fraction() -> float:
    """peak_r 의 몇 배를 락할지(locked_r = peak_r × keep). (0,1]."""
    v = _f("CRYPTO_GIVEBACK_KEEP_FRACTION", "0.5")
    return min(max(v, 0.0), 1.0)


def _min_net_profit_r() -> float:
    """fee-aware 하한 — locked_r 이 이 미만이면 skip(수수료 못 커버하는 미세 락 방지)."""
    return max(0.0, _f("CRYPTO_GIVEBACK_MIN_NET_PROFIT_R", "0.1"))


@dataclass(frozen=True)
class GivebackDecision:
    action: str                  # "NONE" | "RATCHET"
    would_sl: Optional[float]
    peak_r: Optional[float]
    giveback_r: Optional[float]
    locked_r: Optional[float]
    reason: str


_NONE = GivebackDecision("NONE", None, None, None, None, "")


def evaluate_giveback(
    position: Any,
    mark: float,
    peak_r: Optional[float],
    fav_r: Optional[float],
) -> GivebackDecision:
    """1 cycle giveback 판정. SL 을 바꾸지 않음(순수 판정) — 호출부가 is_enabled() on/off 만 분기(R9: observe 없음).

    Returns RATCHET(would_sl) when MFE peak gave back enough to lock fee-aware profit,
    else NONE. would_sl 은 no-retreat(현 SL 보다 보호방향)일 때만 RATCHET.
    """
    if not is_enabled():
        return _NONE
    if getattr(position, "tp1_hit", False):
        return _NONE  # TP1 후엔 Chandelier 영역
    if peak_r is None or fav_r is None:
        return _NONE
    try:
        peak = float(peak_r)
        fav = float(fav_r)
        mark_f = float(mark)
    except (TypeError, ValueError):
        return _NONE
    # Codex S2: NaN/inf 가드 — mark<=0 필터는 nan/inf 를 통과시킨다(nan 비교는 False).
    if not (math.isfinite(peak) and math.isfinite(fav) and math.isfinite(mark_f)):
        return _NONE
    if mark_f <= 0 or peak < _trigger_r():
        return _NONE

    giveback = peak - fav
    if giveback <= 0:
        return _NONE  # 신고가 갱신 중 — 되돌림 없음
    frac = (giveback / peak) if peak > 0 else 0.0
    # 절대 R 또는 비율 중 하나라도 임계 초과해야 발화(저변동=작은 절대 R 이라 frac 로도 포착).
    if giveback < _giveback_r() and frac < _giveback_frac():
        return _NONE

    locked_r = peak * _keep_fraction()
    if locked_r < _min_net_profit_r():
        return _NONE  # fee 못 커버하는 미세 락 방지

    try:
        entry = float(position.entry_price)
        init_sl = getattr(position, "initial_stop_loss", None) or position.stop_loss
        init_sl = float(init_sl)
    except (TypeError, ValueError):
        return _NONE
    risk = abs(entry - init_sl)
    if risk <= 0 or entry <= 0:
        return _NONE

    is_long = position.side == PositionSide.LONG
    would_sl = (entry + locked_r * risk) if is_long else (entry - locked_r * risk)
    if not math.isfinite(would_sl) or would_sl <= 0:
        return _NONE

    # Codex S1: crossed-stop 방지 — would_sl 이 현재가보다 보호방향 *너머*(롱 would_sl≥mark /
    # 숏 would_sl≤mark)면 SL 이 현재가를 추월 → 다음 틱까지 stale crossed-stop(이번 틱 _sl_hit_now
    # 는 ratchet 前 값이라 즉시청산도 안 됨). 락 목표가 현재가 너머인 경우(되돌림이 keep 지점보다
    # 깊음 = locked_r≥fav_r)는 보수적으로 NONE. would_sl 은 항상 현재가보다 안쪽이어야 정상 ratchet.
    if (is_long and would_sl >= mark_f) or (not is_long and would_sl <= mark_f):
        return _NONE

    # no-retreat: 현 SL 보다 보호방향(롱=위/숏=아래)일 때만 의미.
    cur_sl = position.stop_loss
    if cur_sl is not None:
        try:
            cur = float(cur_sl)
            if (is_long and would_sl <= cur) or (not is_long and would_sl >= cur):
                return _NONE
        except (TypeError, ValueError):
            pass

    reason = (
        f"giveback {giveback:.2f}R (peak {peak:.2f}→{fav:.2f}, frac {frac:.0%}) "
        f"lock {locked_r:.2f}R @ {would_sl:.4f}"
    )
    return GivebackDecision("RATCHET", would_sl, peak, round(giveback, 4),
                            round(locked_r, 4), reason)


__all__ = (
    "is_enabled",
    "GivebackDecision",
    "evaluate_giveback",
)
