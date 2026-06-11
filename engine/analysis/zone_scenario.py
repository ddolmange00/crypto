"""engine/analysis/zone_scenario.py — P1: zone 시나리오 planner (순수, 2026-06-12).

ZONE_SCENARIO_OVERHAUL §5 P1. 엔진이 *방향(side)* 만 주면, **B2 ConfluenceZoneMap 의 가격 band
경계에서 진입 시나리오 좌표(enter1·enter2·structural_sl·tp)를 산출**한다(ATR 배수 아님 — 주인님 비전).
즉발 신호의 entry/SL/TP(고정 RR)를 폐기하고, 구조(zone)가 진입/청산 좌표를 정한다.

geometry (long = 지지에서 반등 기대 / short = 저항에서 거부 기대, 부호 대칭):
  long:  target = nearest_support band. enter1 = target.hi(band 상단 = 하락하며 첫 접촉).
         enter2 = 다음 *더 깊은*(아래) 지지 band.hi (평단). structural_sl = 최저 진입 zone.lo − buffer·ATR
         (구조 너머). tp = nearest_resistance.lo (다음 반대 zone, B3 room 동일소스).
  short: 미러(저항 band.lo 진입, 더 높은 저항 평단, SL = 최고 zone.hi + buffer, tp = 지지 band.hi).
불변: enter1 > enter2 > structural_sl (long). structural_sl 은 enter2 *산출 전 고정*(no-retreat 정합,
Codex §5b). room(B3 compute_expected_net_r)로 room_sufficient·room_fav_r emit. 좌표 무효 시 None(큐 오염 차단).

순수 read-only. P0 scenario_queue 가 소비. scan-pass 가 observe enqueue(실 execute 와 병행 측정).
"""
from __future__ import annotations

import math
import os
from typing import Optional

from engine.analysis.confluence_zone_map import build_zone_map
from engine.execution.scenario_queue import ZoneScenario


def _sl_buffer_atr() -> float:
    """structural_sl = 최저/최고 진입 zone 너머 buffer×ATR (structural_stop _ATR_BUFFER 정합)."""
    raw = os.getenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", "0.25")
    try:
        v = float(raw)
        return v if v == v and v >= 0 else 0.25
    except (TypeError, ValueError):
        return 0.25


def build_zone_scenario(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "scalp",
) -> Optional[ZoneScenario]:
    """B2 zone map → ZoneScenario 좌표. 산출 불가(zone 부재/좌표 무효) 시 None.

    enter1/enter2/sl/tp 를 zone band 경계에서 산출. 불변(enter1>enter2>sl for long) 위반·room 미정의 시 None.
    """
    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return None
    zm = build_zone_map(snapshot)
    if zm is None or zm.atr <= 0:
        return None
    atr = float(zm.atr)
    buf = _sl_buffer_atr() * atr

    if side_l == "long":
        target = zm.nearest_support           # 진입 지지 band
        opposite = zm.nearest_resistance       # tp = 다음 저항
        if target is None or opposite is None:
            return None
        # 다음 더 깊은(아래) 지지 = target.lo 아래 band 중 가장 가까운 것
        deeper = [z for z in zm.zones if z.role == "support" and z.hi < target.lo]
        deeper_zone = max(deeper, key=lambda z: z.hi) if deeper else None
        enter1 = target.hi                     # band 상단(하락하며 첫 접촉)
        enter2 = deeper_zone.hi if deeper_zone else None
        floor_zone = deeper_zone if deeper_zone is not None else target
        structural_sl = floor_zone.lo - buf    # 최저 진입 zone 너머
        tp = opposite.lo                       # 다음 저항 band 하단
        density = int(getattr(target, "density", 0) or 0)
    else:  # short (미러)
        target = zm.nearest_resistance
        opposite = zm.nearest_support
        if target is None or opposite is None:
            return None
        deeper = [z for z in zm.zones if z.role == "resistance" and z.lo > target.hi]
        deeper_zone = min(deeper, key=lambda z: z.lo) if deeper else None
        enter1 = target.lo
        enter2 = deeper_zone.lo if deeper_zone else None
        ceil_zone = deeper_zone if deeper_zone is not None else target
        structural_sl = ceil_zone.hi + buf
        tp = opposite.hi
        density = int(getattr(target, "density", 0) or 0)

    # 불변 검증 (좌표 무효 → None, 큐 오염 차단)
    coords = [enter1, structural_sl, tp]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in coords):
        return None
    if side_l == "long":
        if not (structural_sl < enter1 < tp):
            return None
        if enter2 is not None and not (structural_sl < enter2 < enter1):
            return None  # enter2 는 enter1 과 SL 사이(평단·SL 너머 금지)
    else:
        if not (tp < enter1 < structural_sl):
            return None
        if enter2 is not None and not (enter1 < enter2 < structural_sl):
            return None

    # room(B3) — enter1 기준 다음 반대 zone 거리
    room_fav_r = None
    room_sufficient = False
    try:
        from engine.analysis.entry_quality import compute_expected_net_r
        eqr = compute_expected_net_r(enter1, structural_sl, side_l, zm)
        if eqr is not None:
            room_fav_r = eqr["room_fav_r"]
            room_sufficient = bool(eqr["room_sufficient"])
    except Exception:  # noqa: BLE001 — room 산출 실패해도 시나리오는 유효(room=None)
        pass

    return ZoneScenario(
        symbol=str(getattr(snapshot, "symbol", "") or ""),
        side=side_l,
        engine=str(engine or ""),
        enqueue_ts="",
        target_lo=float(target.lo),
        target_hi=float(target.hi),
        atr=atr,
        enter1=float(enter1),
        structural_sl=float(structural_sl),
        tp=float(tp),
        enter2=float(enter2) if enter2 is not None else None,
        density=density,
        room_sufficient=room_sufficient,
        room_fav_r=room_fav_r,
        trade_style=str(trade_style or "scalp"),
        decision_id=str(decision_id or ""),
    )


def maybe_enqueue_scenario(snapshot, side: str, engine: str, *,
                           decision_id: str = "", trade_style: str = "scalp"):
    """scan-pass observe hook: scenario_entry 켜졌으면 build+enqueue(실 execute 와 병행 측정).

    default OFF → 즉시 no-op(build 안 함=byte-identical). fail-soft — 스캔/매매 경로 무영향.
    """
    try:
        from engine.execution.scenario_queue import is_scenario_entry_enabled, enqueue_scenario
        if not is_scenario_entry_enabled():
            return None
        scn = build_zone_scenario(snapshot, side, engine, decision_id=decision_id, trade_style=trade_style)
        if scn is not None:
            return enqueue_scenario(scn)
    except Exception:  # noqa: BLE001 — scenario observe 실패는 스캔/매매 무영향
        return None
    return None


__all__ = ["build_zone_scenario", "maybe_enqueue_scenario"]
