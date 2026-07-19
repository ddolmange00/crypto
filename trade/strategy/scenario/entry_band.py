"""OWNER Phase B1 — EntryBand{best, worst} 구간 진입 계약.

점 좌표(enter1/enter2)는 band 의 대표값으로 유지(하위 호환).
밴드 규약(롱): structural_sl < … ≤ band_best ≤ band_worst
             leg2 는 leg1 보다 깊은(유리) 쪽.
숏은 미러.

WAIT_BETTER / FORCE_AT_EDGE 판정 순수 함수 포함(큐 상태기계 소비).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class EntryBand:
    """단일 leg 진입 구간. best=더 유리, worst=마지노선."""

    best: float
    worst: float
    weight: float = 0.5

    def as_dict(self) -> Dict[str, float]:
        return {"best": self.best, "worst": self.worst, "weight": self.weight}

    def mid(self) -> float:
        return 0.5 * (self.best + self.worst)

    def contains(self, price: float, *, side: str) -> bool:
        """가격이 구간 안(롱: best≤p≤worst, 숏: worst≤p≤best — best 가 유리)."""
        if not math.isfinite(price) or price <= 0:
            return False
        lo, hi = (self.best, self.worst) if side in ("long", "buy") else (self.worst, self.best)
        if lo > hi:
            lo, hi = hi, lo
        return lo <= price <= hi


def _side_l(side: Any) -> str:
    s = str(side or "").strip().lower()
    if s in ("long", "buy"):
        return "long"
    if s in ("short", "sell"):
        return "short"
    return s


def band_invariant_ok(band: EntryBand, *, side: str, structural_sl: float) -> bool:
    """롱: sl < best ≤ worst · 숏: worst ≤ best < sl."""
    side_l = _side_l(side)
    b, w, sl = float(band.best), float(band.worst), float(structural_sl)
    if not all(math.isfinite(x) and x > 0 for x in (b, w, sl)):
        return False
    if side_l == "long":
        return sl < b <= w
    if side_l == "short":
        return w <= b < sl
    return False


def build_entry_band_from_point(
    enter: float,
    structural_sl: float,
    side: str,
    *,
    atr: float = 0.0,
    half_width_atr: float = 0.15,
    weight: float = 0.5,
) -> Optional[EntryBand]:
    """점 좌표 → 소폭 구간(ATR·stop 거리 기반). 하위 호환 합성.

    half_width = min(half_width_atr·ATR, 0.35·|enter−sl|).
    롱: best = enter − hw, worst = enter + hw (단 sl < best).
    """
    side_l = _side_l(side)
    try:
        e = float(enter)
        sl = float(structural_sl)
        a = float(atr or 0.0)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(e) and e > 0 and math.isfinite(sl) and sl > 0):
        return None
    stop_dist = abs(e - sl)
    if stop_dist <= 0:
        return None
    hw_atr = max(0.0, half_width_atr) * a if (math.isfinite(a) and a > 0) else 0.0
    hw = min(hw_atr if hw_atr > 0 else 0.15 * stop_dist, 0.35 * stop_dist)
    if hw <= 0:
        hw = 0.05 * stop_dist
    if side_l == "long":
        best = e - hw
        worst = e + hw
        # 불변: sl < best
        if best <= sl:
            best = sl + max(1e-12, 0.05 * stop_dist)
        if best > worst:
            best, worst = worst, best
        band = EntryBand(best=float(best), worst=float(worst), weight=float(weight))
    elif side_l == "short":
        best = e + hw   # 숏: 더 유리 = 더 높은 가격
        worst = e - hw
        if best >= sl:
            best = sl - max(1e-12, 0.05 * stop_dist)
        if worst > best:
            worst, best = best, worst
        band = EntryBand(best=float(best), worst=float(worst), weight=float(weight))
    else:
        return None
    if not band_invariant_ok(band, side=side_l, structural_sl=sl):
        # 최후: 점 degenerate band (best=worst=enter) — 단 sl 불변
        if side_l == "long" and sl < e:
            return EntryBand(best=e, worst=e, weight=float(weight))
        if side_l == "short" and e < sl:
            return EntryBand(best=e, worst=e, weight=float(weight))
        return None
    return band


# OWNER B4: 관측 패밀리별 band half-width(×ATR) — 동일 mark 에서 전략 다르면 band 다름
_FAMILY_HALF_WIDTH_ATR = {
    "sweep": 0.25,              # 스윕 재탈환: 약간 넓은 재진입 구간
    "level_retest": 0.12,       # 돌파 재테스트: 타이트
    "trend_continuation": 0.18, # 눌림 구간
    "impulse": 0.10,            # 모멘텀: 좁은 창
    "mr": 0.20,
    "vpvr_bounce": 0.22,
    "own_level": 0.15,
}


def family_half_width_atr(observe_family: Any = None, scenario_type: Any = None) -> float:
    fam = str(observe_family or "").strip().lower()
    if fam in _FAMILY_HALF_WIDTH_ATR:
        return float(_FAMILY_HALF_WIDTH_ATR[fam])
    st = str(scenario_type or "").strip().lower()
    if "sweep" in st:
        return 0.25
    if "breakout" in st or "breakdown" in st:
        return 0.12
    if "impulse" in st:
        return 0.10
    if "trend_continuation" in st:
        return 0.18
    if "vpvr" in st:
        return 0.22
    return 0.15


def bands_from_enters(
    enter1: float,
    enter2: Optional[float],
    structural_sl: float,
    side: str,
    *,
    atr: float = 0.0,
    w1: float = 0.6,
    w2: float = 0.4,
    observe_family: Any = None,
    scenario_type: Any = None,
    half_width_atr: Optional[float] = None,
) -> Tuple[Optional[EntryBand], Optional[EntryBand]]:
    """enter1/enter2 점 → (band1, band2). enter2 없으면 band2=None.

    half_width_atr 미지정 시 family 차등(B4).
    """
    hw = half_width_atr if half_width_atr is not None else family_half_width_atr(
        observe_family, scenario_type,
    )
    b1 = build_entry_band_from_point(
        enter1, structural_sl, side, atr=atr, half_width_atr=hw, weight=w1,
    )
    b2 = None
    if enter2 is not None:
        try:
            e2 = float(enter2)
        except (TypeError, ValueError):
            e2 = 0.0
        if e2 > 0 and math.isfinite(e2):
            # leg2: 약간 더 깊은 구간 허용(유리 방향 탐색)
            b2 = build_entry_band_from_point(
                e2, structural_sl, side, atr=atr,
                half_width_atr=hw * 1.1, weight=w2,
            )
    return b1, b2


def plan_rr_at_full_fill(
    band1: Optional[EntryBand],
    band2: Optional[EntryBand],
    structural_sl: float,
    tp: float,
    side: str,
    *,
    conservative: bool = True,
    w1: float = 0.6,
    w2: float = 0.4,
    enter1: Optional[float] = None,
    enter2: Optional[float] = None,
) -> Optional[float]:
    """OWNER B3: 2차 포함 평단 기준 plan RR.

    conservative=True → leg ref = band_worst (1R worst-case).
    False → band mid / enter 점.
    """
    side_l = _side_l(side)
    try:
        sl = float(structural_sl)
        t = float(tp)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(sl) and sl > 0 and math.isfinite(t) and t > 0):
        return None

    def _ref(band: Optional[EntryBand], fallback: Optional[float]) -> Optional[float]:
        if band is not None:
            return float(band.worst if conservative else band.mid())
        if fallback is not None:
            try:
                v = float(fallback)
                return v if math.isfinite(v) and v > 0 else None
            except (TypeError, ValueError):
                return None
        return None

    r1 = _ref(band1, enter1)
    r2 = _ref(band2, enter2)
    if r1 is None:
        return None
    if r2 is not None:
        avg = w1 * r1 + w2 * r2
    else:
        avg = r1
    risk = abs(avg - sl)
    if risk <= 0:
        return None
    reward = abs(t - avg)
    return float(reward / risk)


# ── Queue 상태 판정 (B2) ──────────────────────────────────────────
# WAIT_BETTER: 구간 안이지만 아직 마지노선 전 · 더 좋은 자리 탐색
# FORCE_AT_EDGE: band_worst 도달 · 무효 아니면 진입
# DISCARD: invalidation (호출부가 SL 로 처리)

IN_BAND = "IN_BAND"
WAIT_BETTER = "WAIT_BETTER"
FORCE_AT_EDGE = "FORCE_AT_EDGE"
OUT_OF_BAND = "OUT_OF_BAND"


def classify_band_action(
    mark: float,
    band: EntryBand,
    *,
    side: str,
    force_at_edge: bool = True,
    edge_eps_frac: float = 0.02,
) -> str:
    """mark 대비 band 행동 라벨.

    · OUT_OF_BAND: 구간 밖
    · FORCE_AT_EDGE: worst 근처(≤ edge_eps · band_width) 또는 넘음(여전히 유효 쪽)
    · WAIT_BETTER: 구간 안 · best 쪽(더 유리 자리 여유)
    · IN_BAND: 구간 안 중간(체결 허용 가능)
    """
    side_l = _side_l(side)
    if not math.isfinite(mark) or mark <= 0:
        return OUT_OF_BAND
    b, w = float(band.best), float(band.worst)
    width = abs(w - b)
    eps = max(width * max(0.0, edge_eps_frac), 1e-12)

    if side_l == "long":
        lo, hi = (b, w) if b <= w else (w, b)
        if mark < lo - eps or mark > hi + eps:
            # 롱: best 아래(더 유리)면 아직 대기 가능 — best 이하면 WAIT 성격
            if mark < lo and mark > 0:
                return WAIT_BETTER  # 더 깊게 옴 = 더 좋음, 체결 유도는 호출부
            return OUT_OF_BAND
        if force_at_edge and mark >= (w - eps):
            return FORCE_AT_EDGE
        # best 근처 = 좋은 자리 → 체결 허용(IN_BAND); 중간 = WAIT_BETTER 소프트
        mid = 0.5 * (b + w)
        if mark <= mid:
            return IN_BAND
        return WAIT_BETTER
    # short
    lo, hi = (w, b) if w <= b else (b, w)
    if mark < lo - eps or mark > hi + eps:
        if mark > hi:
            return WAIT_BETTER
        return OUT_OF_BAND
    if force_at_edge and mark <= (w + eps):
        return FORCE_AT_EDGE
    mid = 0.5 * (b + w)
    if mark >= mid:
        return IN_BAND
    return WAIT_BETTER


def should_fire_leg1_in_band(
    mark: float,
    band: Optional[EntryBand],
    *,
    side: str,
    enter1_fallback: float,
    force_at_edge: bool = True,
) -> bool:
    """leg1 발주 여부. band 없으면 기존 점 터치 계약으로 폴백 신호는 호출부 _touched.

    band 있을 때: IN_BAND 또는 FORCE_AT_EDGE 또는 (롱) mark≤worst 이고 구간 진입.
    WAIT_BETTER 단독 = 미발주(더 좋은 자리 대기). FORCE 는 발주.
    DEEP_FAVORABLE(롱: sl < mark < best) 는 유리 체결 → True (min room 검사 포함).
    """
    if band is None:
        return False  # 호출부가 점 터치 사용
    side_l = _side_l(side)
    action = classify_band_action(mark, band, side=side, force_at_edge=force_at_edge)
    if action in (FORCE_AT_EDGE, IN_BAND):
        return True
    # DEEP_FAVORABLE: 밴드 best 너머 더 유리 쪽(롱↓/숏↑) — 평단 개선, 즉시 체결 유도
    # (SOL 라이브: mark < best 인데 candle retest 만 대기 = 기회 증발 사고)
    try:
        e1 = float(enter1_fallback)
    except (TypeError, ValueError):
        e1 = 0.0
    if action == WAIT_BETTER and e1 > 0:
        if side_l == "long" and mark <= e1 and mark >= band.best * 0.999:
            return True
        if side_l == "short" and mark >= e1 and mark <= band.best * 1.001:
            return True
        # 대표값 너머 더 깊은 유리 구간(단 best 밖): 기본 fire
        if side_l == "long" and mark < float(band.best) and mark <= e1:
            return True
        if side_l == "short" and mark > float(band.best) and mark >= e1:
            return True
    return action == WAIT_BETTER and e1 > 0 and (
        (side_l == "long" and mark <= e1) or (side_l == "short" and mark >= e1)
    )


def try_band_leg1_fire(
    rec: Dict[str, Any],
    mark: float,
    *,
    elapsed_min: float = 0.0,
    ttl: Optional[float] = None,
) -> Optional[str]:
    """큐 공용: EntryBand 기준 leg1 발주 여부 + action 라벨.

    MR / retest_reclaim 양쪽에서 동일 계약(OWNER B2 + 100년차 공격 체결).
    부작용: rec['band_action'] · rec['armed_limit_price'] 갱신(발주/대기 시).
    반환: 발주 시 band_action 문자열, 대기/불가 시 None.
    """
    band = entry_band_from_dict(rec.get("entry_band1"))
    if band is None:
        return None
    try:
        m = float(mark)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(m) and m > 0):
        return None
    side = str(rec.get("side") or "long")
    side_l = _side_l(side)
    force = bool(rec.get("force_at_edge", True))
    try:
        e1 = float(rec.get("enter1") or 0.0)
    except (TypeError, ValueError):
        e1 = 0.0
    try:
        sl = float(rec.get("structural_sl") or 0.0)
    except (TypeError, ValueError):
        sl = 0.0

    # SL 돌파 직전 유리 구간 — min room: |mark−sl| ≥ 0.25·|e1−sl| (R 붕괴 방지)
    if sl > 0 and e1 > 0:
        r_plan = abs(e1 - sl)
        r_live = abs(m - sl)
        if r_plan > 0 and r_live < 0.25 * r_plan:
            rec["band_action"] = "ROOM_TOO_THIN"
            return None
        # 롱: mark ≤ sl 이면 무효 영역 — 호출부가 ABORT 처리, 여기선 미발주
        if side_l == "long" and m <= sl:
            return None
        if side_l == "short" and m >= sl:
            return None

    fire = should_fire_leg1_in_band(
        m, band, side=side_l, enter1_fallback=e1, force_at_edge=force,
    )
    act = classify_band_action(m, band, side=side_l, force_at_edge=force)

    # DEEP_FAVORABLE 라벨 (best 너머 유리)
    if fire and act == WAIT_BETTER:
        if side_l == "long" and m < float(band.best):
            act = "DEEP_FAVORABLE"
        elif side_l == "short" and m > float(band.best):
            act = "DEEP_FAVORABLE"

    if fire:
        # urgency / mid 는 이미 should_fire 가 커버. 추가: TTL urgency on pure WAIT
        rec["band_action"] = act if act not in (OUT_OF_BAND,) else "IN_BAND"
        if rec.get("armed_limit_price") is None and act in (IN_BAND, WAIT_BETTER, "DEEP_FAVORABLE"):
            # 유리 체결 힌트: deep 이면 mark, 아니면 best
            if act == "DEEP_FAVORABLE":
                rec["armed_limit_price"] = float(m)
            else:
                rec["armed_limit_price"] = float(band.best)
        return str(rec["band_action"])

    # 미발주 가속: TTL urgency · ADX · mid · NEAR_EDGE (기존 queue MR 로직 이관)
    ttl_v = float(ttl if ttl is not None else (rec.get("ttl_min") or 0.0) or 0.0)
    if act == WAIT_BETTER:
        urg_frac = 0.70
        try:
            adx_h = rec.get("_trend_adx")
            if adx_h is not None and float(adx_h) >= 28.0:
                urg_frac = 0.40
        except (TypeError, ValueError):
            pass
        # 100년차: plan_rr 우수(≥2) + ADX 강하면 더 이른 FORCE (기회 선점)
        try:
            _prr = rec.get("plan_rr_at_full_fill_worst")
            if _prr is not None and float(_prr) >= 2.0:
                _adx2 = rec.get("_trend_adx")
                if _adx2 is not None and float(_adx2) >= 25.0:
                    urg_frac = min(urg_frac, 0.35)
                else:
                    urg_frac = min(urg_frac, 0.55)
        except (TypeError, ValueError):
            pass
        if ttl_v > 0 and float(elapsed_min or 0.0) >= urg_frac * ttl_v:
            rec["band_action"] = "URGENCY_FORCE"
            rec["armed_limit_price"] = float(band.best)
            return "URGENCY_FORCE"
        mid = 0.5 * (float(band.best) + float(band.worst))
        if side_l == "long" and m <= mid:
            rec["band_action"] = IN_BAND
            rec["armed_limit_price"] = float(band.best)
            return IN_BAND
        if side_l == "short" and m >= mid:
            rec["band_action"] = IN_BAND
            rec["armed_limit_price"] = float(band.best)
            return IN_BAND
        rec["band_action"] = WAIT_BETTER
        rec["armed_limit_price"] = float(band.best)
        return None

    if act == OUT_OF_BAND:
        try:
            atr_e = float(rec.get("atr") or 0.0)
        except (TypeError, ValueError):
            atr_e = 0.0
        near = max(atr_e * 0.35, abs(float(band.worst)) * 1e-4) if atr_e > 0 else 0.0
        if near > 0:
            if side_l == "long" and 0.0 < (m - float(band.worst)) <= near:
                rec["band_action"] = "NEAR_EDGE_FORCE"
                return "NEAR_EDGE_FORCE"
            if side_l == "short" and 0.0 < (float(band.worst) - m) <= near:
                rec["band_action"] = "NEAR_EDGE_FORCE"
                return "NEAR_EDGE_FORCE"
        # 롱: worst 위 runaway 쪽은 미발주. best 아래 deep 은 위에서 fire 처리.
        rec["band_action"] = OUT_OF_BAND
        return None

    if act in (FORCE_AT_EDGE, IN_BAND):
        rec["band_action"] = act
        return act
    rec["band_action"] = act
    return None


def entry_band_from_dict(d: Any) -> Optional[EntryBand]:
    if not isinstance(d, dict):
        return None
    try:
        best = float(d.get("best"))
        worst = float(d.get("worst"))
        w = float(d.get("weight", 0.5) or 0.5)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(best) and math.isfinite(worst) and best > 0 and worst > 0):
        return None
    return EntryBand(best=best, worst=worst, weight=w)


def bands_to_record_fields(
    b1: Optional[EntryBand], b2: Optional[EntryBand],
) -> Dict[str, Any]:
    """ZoneScenario / queue record 직렬화 필드."""
    out: Dict[str, Any] = {
        "entry_band1": b1.as_dict() if b1 else None,
        "entry_band2": b2.as_dict() if b2 else None,
        "force_at_edge": True,
    }
    return out


__all__ = [
    "EntryBand",
    "IN_BAND",
    "WAIT_BETTER",
    "FORCE_AT_EDGE",
    "OUT_OF_BAND",
    "band_invariant_ok",
    "build_entry_band_from_point",
    "bands_from_enters",
    "classify_band_action",
    "should_fire_leg1_in_band",
    "try_band_leg1_fire",
    "entry_band_from_dict",
    "bands_to_record_fields",
]
