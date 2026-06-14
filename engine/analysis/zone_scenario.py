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


def _min_sl_pct() -> float:
    """zone 진입 최소 SL 거리(entry 대비). Phase 1-1b — stop_floor carve-out(zone=floor skip) 후
    구조 SL 이 노이즈보다 tight 하면 즉시손절 위험 → 최소거리 미달 zone 정리. 임계는 stop_floor 의
    노이즈 플로어(CRYPTO_STOP_FLOOR_PCT, 이미 캘리브레이션됨)를 재사용한다(직관 신규임계 금지, 0-A).
    범위밖/파싱불가 → 0.0035(=stop_floor._floor_pct 와 동일 default)."""
    raw = os.getenv("CRYPTO_STOP_FLOOR_PCT", "0.0035")
    try:
        v = float(raw)
        return v if 0.0 < v < 0.1 else 0.0035
    except (TypeError, ValueError):
        return 0.0035


def build_zone_scenario(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "scalp",
    carry: Optional[dict] = None,
) -> Optional[ZoneScenario]:
    """B2 zone map → ZoneScenario 좌표. 산출 불가(zone 부재/좌표 무효) 시 None.

    enter1/enter2/sl/tp 를 zone band 경계에서 산출. 불변(enter1>enter2>sl for long) 위반·room 미정의 시 None.
    """
    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return None
    # S2 (2026-06-14 deep-review): 빈 engine = fire 시 regime_side polarity 판정 불가(eng='ZoneScenario'
    # → legacy → counter-trend side_permission_blocked 우회) → 큐 오염 차단. 정상 producer 는 항상 채움(edge 가드).
    if not str(engine or "").strip():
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

    # Phase 1-1b (2026-06-14): 최소 SL 거리 가드. stop_floor carve-out 으로 zone 진입은 노이즈 floor 를
    # 안 타므로(executor.py:528 zone skip), 구조 SL 이 노이즈보다 tight 하면 *즉시손절* 위험이 노출된다.
    #  · enter1 이 structural_sl 에 sub-floor 로 붙음 → 진입이 자기 무효화에 밀착한 저품질 zone → reject(None).
    #  · enter2(깊은 평단 leg)가 sub-floor 로 붙음 → enter2=None(단일-leg) — ADA enter2-SL 0.12% falling-knife 회피.
    # 임계=_min_sl_pct(stop_floor 노이즈 플로어 재사용). buffer(0.25×ATR)만으론 저ATR alt 에서 부족한 게 근본.
    _min_dist = _min_sl_pct() * float(enter1)
    if abs(float(enter1) - float(structural_sl)) < _min_dist:
        return None
    if enter2 is not None and abs(float(enter2) - float(structural_sl)) < _min_dist:
        enter2 = None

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

    _c = carry or {}   # Phase 1.5 S2: ThesisBuilder 그룹 A 운반(decision-time 판단 보존). S3 전 미소비.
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
        conviction=float(_c.get("conviction") or 0.0),
        n_bases=int(_c.get("n_bases") or 0),
        analysis_score=int(_c.get("analysis_score") or 55),
        regime_verdict=str(_c.get("regime_verdict") or ""),
        regime_block_reasons=list(_c.get("regime_block_reasons") or []),
        btc_thesis_aligned=_c.get("btc_thesis_aligned"),
        elig_verdict=str(_c.get("elig_verdict") or ""),
        elig_engine_net_r=_c.get("elig_engine_net_r"),
        elig_strength=float(_c.get("elig_strength") or 0.0),
    )


def maybe_enqueue_scenario(snapshot, side: str, engine: str, *,
                           decision_id: str = "", trade_style: str = "scalp",
                           carry: Optional[dict] = None):
    """scan-pass observe hook: scenario_entry 켜졌으면 build+enqueue(실 execute 와 병행 측정).

    default OFF → 즉시 no-op(build 안 함=byte-identical). fail-soft — 스캔/매매 경로 무영향.
    carry(Phase 1.5 S2): ThesisBuilder 그룹 A 운반값(conviction/n_bases/analysis_score/regime_verdict/
    elig/btc_thesis_aligned) — rec 에 실어 fire 까지 보존. S3 전 미소비(행동 무변경).
    """
    try:
        from engine.execution.scenario_queue import is_scenario_entry_enabled, enqueue_scenario
        if not is_scenario_entry_enabled():
            return None
        scn = build_zone_scenario(snapshot, side, engine, decision_id=decision_id,
                                  trade_style=trade_style, carry=carry)
        if scn is not None:
            return enqueue_scenario(scn)
    except Exception:  # noqa: BLE001 — scenario observe 실패는 스캔/매매 무영향
        return None
    return None


__all__ = ["build_zone_scenario", "maybe_enqueue_scenario"]
