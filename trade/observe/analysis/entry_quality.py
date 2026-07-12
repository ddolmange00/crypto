"""engine/observe/analysis/entry_quality.py — B3: expected_net_R 기하 (Layer3 QUALITY, 2026-06-11).

마스터플랜 §16 B3 / CONFLUENCE_ZONE_DESIGN §8-2(#1 레버). 진입의 **"움직일 room 이 있나"**를
정량화 = MFE median 0.31R(room 없음) 근본을 *진입 시점에* 직접 측정.

expected_net_R = p_hit · R_fav − (1−p_hit) · R_adv − fee_R
  - R_fav  = 다음 *반대* zone 까지 거리 / R_unit (short→아래 support, long→위 resistance) — B2 zone map.
  - R_adv  = SL 까지 = 1.0 (SL 이 adverse barrier, 정의상 1R).
  - fee_R  = 왕복 수수료 / R_unit (taker 기준 2×fee_rate×entry).
  - p_hit  = SL 전에 R_fav 도달 확률(first-passage).

⚠️ **정직한 핵심(0-A)**: driftless(무드리프트) Brownian first-passage 는 p_hit=1/(R_fav+1) →
expected_net_R = **항상 −fee_R**(구조적 zero-edge null). 즉 *기하 단독은 엣지를 못 만든다*(M1 "room
단독 FAIL" 재확인). 진짜 엣지 = **empirical p_hit**(이 진입이 *실제로* MFE≥R_fav 도달하는 비율)이
driftless 를 초과할 때 = 접근성격(B5)·평균회귀가 주는 drift. 그래서 본 함수는 **기하 + driftless null
만 산출(observe)**하고, empirical p_hit/expected_net_R 은 cohort(mfe_path)가 측정한다. **uncalibrated
p_hit 으로 게이트 금지**(§16 정직평결). room_sufficient(R_fav > 2×fee_R) = 최소 생존조건(왕복비 2배).
"""
from __future__ import annotations

import math
import os
from typing import Optional

_DEFAULT_TAKER_FEE_RATE = 0.0004   # settings.fee_rate default(taker). maker 면 절반 → fee_R 절반.


def resolve_taker_fee_rate() -> float:
    """편도 taker fee_rate SSOT — FEE_RATE env(=settings.fee_rate 의 소스, settings.py:384)를 직접 읽는다.
    load_settings()는 비캐시(매콜 재구성)라 hot path(room/squeeze 게이트) 부적합 → FEE_RATE env 직접 읽기로
    동일 SSOT 추종(cheap). room_sufficient(squeeze 와 동일 fee floor)·squeeze 가 공유해 drift 0.
    검증/fallback = _DEFAULT_TAKER_FEE_RATE(settings 와 동일 0≤fee<0.01 범위)."""
    try:
        v = float(os.getenv("FEE_RATE", _DEFAULT_TAKER_FEE_RATE))
        return v if 0.0 <= v < 0.01 else _DEFAULT_TAKER_FEE_RATE
    except (TypeError, ValueError):
        return _DEFAULT_TAKER_FEE_RATE


def compute_expected_net_r(
    entry_price: float,
    stop_loss: float,
    side: str,
    zone_map,
    *,
    fee_rate: Optional[float] = None,
    fav_target: Optional[float] = None,
) -> Optional[dict]:
    """진입 기하 → expected_net_R 컴포넌트(observe). 산출 불가 시 None.

    zone_map: B2 ZoneMap(nearest_support/nearest_resistance). 반대 zone 없으면(open-ended) None.
    반환 dict: room_fav_r / fee_r / p_hit_driftless / exp_net_r_driftless / room_sufficient.
    fee_rate=None(기본)이면 resolve_taker_fee_rate()(FEE_RATE env SSOT) — 모든 caller 가 override 추종
    (default 생략 footgun 차단, Codex S2; squeeze 와 동일 floor 보장). 명시 전달 시 그 값.
    fav_target=None(기본)이면 favorable 거리를 zone_map(nearest 반대 zone)에서 유도(기존 동작 byte-identical).
    명시 시(예: 구조 앵커 tp)는 그 가격까지의 거리로 room 산출 — producer 의 *실제 tp* 와 room_sufficient/
    room_fav_r 를 정합시켜 enqueue tp↔room↔RR 3종을 동일 좌표로 통일(fire tp_room 과도 정합).
    """
    if fee_rate is None:
        fee_rate = resolve_taker_fee_rate()
    if not all(isinstance(x, (int, float)) for x in (entry_price, stop_loss)):
        return None
    if entry_price <= 0 or stop_loss <= 0:
        return None
    if fav_target is None and zone_map is None:   # zone 유도 경로만 zone_map 필수(fav_target 경로는 불요)
        return None
    r_unit = abs(float(entry_price) - float(stop_loss))
    if r_unit <= 0 or not math.isfinite(r_unit):
        return None

    side_l = str(side or "").lower()
    if fav_target is not None:
        # 명시 favorable 목표가(구조 앵커 tp) — zone_map 유도 대신 직접 사용(producer tp 와 room 정합).
        if not isinstance(fav_target, (int, float)) or not math.isfinite(float(fav_target)) or fav_target <= 0:
            return None
        zone = None                               # density 미상(fav_target 경로) → zone_density=0
        if side_l == "short":
            fav_dist = entry_price - float(fav_target)   # 아래로 이동
        elif side_l == "long":
            fav_dist = float(fav_target) - entry_price    # 위로 이동
        else:
            return None
    elif side_l == "short":
        zone = getattr(zone_map, "nearest_support", None)
        fav_dist = (entry_price - zone.hi) if zone is not None else None   # 아래로 이동
    elif side_l == "long":
        zone = getattr(zone_map, "nearest_resistance", None)
        fav_dist = (zone.lo - entry_price) if zone is not None else None   # 위로 이동
    else:
        return None
    if fav_dist is None or fav_dist <= 0 or not math.isfinite(fav_dist):
        return None

    room_fav_r = fav_dist / r_unit
    fee_r = (2.0 * float(fee_rate) * float(entry_price)) / r_unit
    # driftless first-passage: P(+room_fav 먼저 도달 vs −1R) = 1/(room_fav+1). (대칭 random walk)
    p_hit = 1.0 / (room_fav_r + 1.0)
    exp_net_r = p_hit * room_fav_r - (1.0 - p_hit) * 1.0 - fee_r   # ≡ −fee_r (null)
    return {
        "room_fav_r": round(room_fav_r, 3),
        "fee_r": round(fee_r, 4),
        "p_hit_driftless": round(p_hit, 3),
        "exp_net_r_driftless": round(exp_net_r, 4),
        "room_sufficient": bool(room_fav_r > 2.0 * fee_r),
        "zone_density": int(getattr(zone, "density", 0) or 0),
    }


__all__ = ["compute_expected_net_r"]
