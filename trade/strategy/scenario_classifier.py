"""engine/decide/signal/scenario_classifier.py — price-action 시나리오 분류기 (observe).

② 차트패턴/방향 A→A' 슬라이스 C-3. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §4 + STEP4_NAMED_SCENARIOS.

## 왜 (라우팅의 맹점)
STEP4 스캐폴딩(zone_scenario._route_scenario_type)은 scenario_type 을 **엔진 *이름*만** 보고 정한다
(_BREAKOUT_RETEST_ENGINES 등 frozenset). 즉 *live 가격행동을 안 본다* — WyckoffSpring 이라서 sweep-reclaim
기하를 받지, 실제 그 봉이 reclaim 했는지(Spring) vs 종가가 beyond 로 뚫고 follow-through 했는지(Breakdown=
무효화)를 라우터가 구분 못 한다. 특히 MR("")로 폴백된 다수 엔진은 가격행동 시나리오 점검이 *전무*.

본 모듈은 그 빠진 축 — 후보 신호가 닿은 S/R zone 과의 **실제 상호작용**(침투 깊이·reclaim·follow-through·
거래량)으로 시나리오를 *분류*(observe) 하고, 엔진명-라우팅과 **일치하는지** 기록한다. cohort 가 "라우팅이
가격행동과 어긋난 진입의 net-R 이 더 나쁜가"를 검정 → 후속 enforce(thesis_type SSOT 라우팅 통일/상태머신
S1+ 분기, 둘 다 born_pct S0·고아 불변식 codex_required)의 *근거*. = 분류기는 라우팅의 검증층.

## Spring(sweep-reclaim) vs Breakdown(followthrough) 판별 (설계 §4)
- **sweep_reclaim** (Spring/UTAD): zone 을 wick 으로 [floor, cap]% 침투 + 비정상 거래량 + 종가 reclaim
  (지지 위로/저항 아래로 복귀). = 스탑헌트 후 반전(LIQUIDITY_SWEEP).
- **breakdown** (follow-through, no reclaim): 종가가 zone beyond 마감 + 연속 follow-through + reclaim 없음.
  = long-지지에선 *무효화*, short-지지붕괴에선 *논거*.
- **mr_bounce**: zone 접촉·미미한 침투(<floor)·돌파 없음 = 기본 평균회귀(MR).
- **ambiguous**: 어느 것도 불명확.

## 도리 정합
- ⚠️**④-D′ 이후 정정**: scn_pa(route_agrees)는 `entry_evidence` tilt 가 favorability 신호로 **읽어 analysis_score ±5점
  변경 → fire-grade 간접 영향**(kill=`CRYPTO_ENTRY_EVIDENCE_TILT=0`). scenario_type **라우팅·상태머신 자체는 불변**(이
  모듈은 분류 기록만, 라우팅 미수행). enforce 는 cohort+Codex 후(설계 §8, born_pct S0 면 codex_required).
  (구 "어떤 라우팅/사이징도 안 읽음/byte-identical" 문구는 tilt 배선으로 stale — 2026-06-22 정정.)
- 재사용·재계산 0: 이미 fetch 된 zone(.lo/.hi)+candles 만 받는 순수 함수. setup_primitives 정규화 규약 동형.
- 방향=setup 불변(분류는 *측정*, veto/방향게이트 아님). 수치=설계/문헌 prior(0-A, forward 보정 대상).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Sequence, Tuple

# scenario_type 상수(라우팅 일치 비교용) — types.py SSOT 재사용.
from trade.strategy.scenario.types import (
    ST_MEAN_REVERSION,
    ST_BREAKOUT_RETEST_LONG,
    ST_SUPPORT_BREAKDOWN_SHORT,
    ST_SWEEP_RECLAIM_LONG,
    ST_SWEEP_RECLAIM_SHORT,
)

# ── 임계 (설계/문헌 prior — forward 보정 대상, 추측 아닌 합의값) ─────────────────────────
_PEN_FLOOR_PCT = 0.001   # 침투 floor: 가격 0.1% 미만 침투 = '접촉'(미돌파) → mr_bounce
_PEN_CAP_PCT = 0.025     # 침투 cap: 2.5% 초과 침투 = 더이상 sweep 아님(추세 이탈)
_VOL_ABNORMAL = 1.5      # 침투봉 거래량 ≥ 1.5×직전평균 = 비정상(스탑헌트 분출, setup_primitives vol_mult 동대역)
_SCAN_BARS = 3           # 최근 N봉서 zone 상호작용 탐색(스윙 봉 위치 불확실 흡수)
_VOL_LOOKBACK = 20       # 평균거래량 기준봉 수
_FOLLOWTHROUGH_BARS = 2  # 종가 beyond 연속 N봉 = follow-through(reclaim 부재 확증)


def _finite(v: object, default: float = 0.0) -> float:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


@dataclass(frozen=True)
class ScenarioClass:
    """price-action 시나리오 분류(observe). 라이브 라우팅과 별개 진단 라벨."""
    pa_class: str                  # sweep_reclaim/breakdown/mr_bounce/ambiguous
    confidence: float              # [0,1] 분류 확신(침투·거래량·reclaim 강도 종합)
    penetration_pct: float         # zone 침투 깊이 / mark (양수=침투)
    reclaimed: bool                # 종가가 zone 우호측으로 복귀했나
    followthrough: bool            # 종가 beyond 연속(reclaim 부재)
    abnormal_vol: float            # 침투봉 거래량 / 직전평균
    route_scenario_type: str = ""  # 엔진명-라우팅이 고른 scenario_type(비교 대상)
    route_agrees: Optional[bool] = None  # pa_class ↔ route 일치(None=비교불가)
    details: Dict[str, float] = field(default_factory=dict)

    def as_observe_dict(self) -> dict:
        return {
            "scn_pa_class": self.pa_class,
            "scn_pa_confidence": round(self.confidence, 4),
            "scn_pa_penetration_pct": round(self.penetration_pct, 5),
            "scn_pa_reclaimed": self.reclaimed,
            "scn_pa_followthrough": self.followthrough,
            "scn_pa_abnormal_vol": round(self.abnormal_vol, 3),
            "scn_pa_route_type": self.route_scenario_type,
            "scn_pa_route_agrees": self.route_agrees,
        }


def _avg_volume(candles: Sequence[Any], end_idx: int, lookback: int) -> float:
    """end_idx(미포함) 직전 lookback 봉 평균 거래량. 부족하면 가용분."""
    lo = max(0, end_idx - lookback)
    vols = [_finite(getattr(c, "volume", 0.0)) for c in candles[lo:end_idx]]
    vols = [v for v in vols if v > 0]
    return sum(vols) / len(vols) if vols else 0.0


def classify_scenario(side: str, candles: Sequence[Any], zone_lo: float, zone_hi: float,
                      mark: float, *, route_scenario_type: str = "") -> Optional[ScenarioClass]:
    """후보 신호가 닿은 S/R zone 과의 가격행동 상호작용 → 시나리오 분류(observe).

    side: long(지지 zone) / short(저항 zone). candles: 시계열(.high/.low/.close/.volume).
    zone_lo/zone_hi: target zone 밴드(long=nearest_support, short=nearest_resistance).
    mark: 현재가(침투% 정규화). 부족/무효 입력 → None.
    """
    s = str(side or "").lower()
    if s not in ("long", "short"):
        return None
    mark = _finite(mark, 0.0)   # None/NaN/inf → 0.0 (Codex S3: malformed mark → 무효 분류 방지)
    n = len(candles or ())
    if n < _SCAN_BARS + 2 or mark <= 0:
        return None
    lo = _finite(zone_lo)
    hi = _finite(zone_hi)
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= 0 or lo <= 0 or hi < lo:
        return None

    recent = candles[-_SCAN_BARS:]
    last = candles[-1]
    last_close = _finite(getattr(last, "close", 0.0))
    if last_close <= 0:
        return None

    # ── 침투 깊이 (long: 지지 lo 아래로 / short: 저항 hi 위로) ──
    if s == "long":
        lows = [_finite(getattr(c, "low", 0.0)) for c in recent]
        extreme = min([v for v in lows if v > 0], default=lo)
        pen_abs = max(0.0, lo - extreme)               # 지지 아래 침투
        reclaimed = last_close >= lo                    # 종가가 지지 위로 복귀
        beyond_close = last_close < lo                  # 종가 지지 아래(붕괴)
    else:  # short
        highs = [_finite(getattr(c, "high", 0.0)) for c in recent]
        extreme = max([v for v in highs if v > 0], default=hi)
        pen_abs = max(0.0, extreme - hi)               # 저항 위 침투
        reclaimed = last_close <= hi                    # 종가가 저항 아래로 복귀
        beyond_close = last_close > hi                  # 종가 저항 위(돌파지속)

    pen_pct = pen_abs / mark if mark > 0 else 0.0

    # ── 침투봉 거래량 (가장 깊은 침투 봉) vs 직전 평균 ──
    pen_bar_idx = n - 1
    if s == "long":
        # recent 중 low 최소 봉
        base = n - len(recent)
        deepest = min(range(len(recent)),
                      key=lambda i: _finite(getattr(recent[i], "low", float("inf")), float("inf")))
        pen_bar_idx = base + deepest
    else:
        base = n - len(recent)
        deepest = max(range(len(recent)),
                      key=lambda i: _finite(getattr(recent[i], "high", float("-inf")), float("-inf")))
        pen_bar_idx = base + deepest
    pen_vol = _finite(getattr(candles[pen_bar_idx], "volume", 0.0))
    avg_vol = _avg_volume(candles, pen_bar_idx, _VOL_LOOKBACK)
    abnormal_vol = (pen_vol / avg_vol) if avg_vol > 0 else 0.0

    # ── follow-through: 종가 beyond 연속 N봉 (reclaim 부재 확증) ──
    tail = candles[-_FOLLOWTHROUGH_BARS:]
    if s == "long":
        followthrough = all(_finite(getattr(c, "close", 0.0)) < lo for c in tail) and beyond_close
    else:
        followthrough = all(_finite(getattr(c, "close", 0.0)) > hi for c in tail) and beyond_close

    # ── 분류 ──
    pa_class = "ambiguous"
    confidence = 0.0
    if pen_pct < _PEN_FLOOR_PCT:
        # 미미한 침투 = 접촉/반등 (MR).
        pa_class = "mr_bounce"
        confidence = _finite(0.5 + 0.0)  # 약한 기본확신
    elif _PEN_FLOOR_PCT <= pen_pct <= _PEN_CAP_PCT and reclaimed and abnormal_vol >= _VOL_ABNORMAL:
        # 적정 침투 + reclaim + 비정상 거래량 = Spring/UTAD sweep-reclaim.
        pa_class = "sweep_reclaim"
        # 확신 = 거래량 분출(임계 2×→1) × 침투 적정성.
        vol_score = min(1.0, abnormal_vol / (2.0 * _VOL_ABNORMAL))
        pen_score = min(1.0, pen_pct / _PEN_CAP_PCT)
        confidence = _finite(0.5 + 0.5 * 0.5 * (vol_score + pen_score))
    elif followthrough and not reclaimed:
        # 종가 beyond 연속 = breakdown follow-through(reclaim 실패).
        pa_class = "breakdown"
        ft_score = min(1.0, pen_pct / _PEN_CAP_PCT)
        confidence = _finite(0.5 + 0.5 * ft_score)
    elif pen_pct > _PEN_CAP_PCT:
        # 과대 침투(>cap) = 추세이탈(sweep 아님) → breakdown 쪽.
        pa_class = "breakdown" if not reclaimed else "ambiguous"
        confidence = 0.4 if pa_class == "breakdown" else 0.2
    else:
        pa_class = "ambiguous"
        confidence = 0.3

    confidence = max(0.0, min(1.0, confidence))

    route = str(route_scenario_type or "")
    route_agrees = _route_agreement(pa_class, route, s)

    return ScenarioClass(
        pa_class=pa_class, confidence=round(confidence, 4),
        penetration_pct=pen_pct, reclaimed=bool(reclaimed),
        followthrough=bool(followthrough), abnormal_vol=abnormal_vol,
        route_scenario_type=route, route_agrees=route_agrees,
        details={"pen_abs": pen_abs, "pen_vol": pen_vol, "avg_vol": avg_vol},
    )


def _route_agreement(pa_class: str, route: str, side: str) -> Optional[bool]:
    """pa_class(가격행동) ↔ route(엔진명 scenario_type) 일치 여부(observe 진단). 비교불가 → None."""
    if not route and pa_class == "mr_bounce":
        return True                       # MR 라우팅 ↔ MR 가격행동 일치
    if route in (ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT):
        return pa_class == "sweep_reclaim"
    if route == ST_SUPPORT_BREAKDOWN_SHORT:
        return pa_class == "breakdown"
    if route == ST_BREAKOUT_RETEST_LONG:
        # breakout-retest = 돌파 후 되돌림 retest → mr_bounce(되돌아옴) 또는 sweep 와 양립.
        return pa_class in ("mr_bounce", "sweep_reclaim")
    if route == ST_MEAN_REVERSION:
        return pa_class == "mr_bounce"
    return None                           # 미상 route → 비교 불가


__all__ = ["ScenarioClass", "classify_scenario"]
