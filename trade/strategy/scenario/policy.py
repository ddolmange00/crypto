"""Shared scenario policy — style resolve + SL + tight routing + deferred calibration.

PIPELINE_SKELETON B1/B2′/B3 (2026-07-14):

프로 SL:
  1) 가격 = 가설 무효화 구조 + 노이즈 버퍼만 (style 배수로 키우지 않음)
  2) style 폭 = sr_tfs 가 고른 구조 거리
  3) 계좌 한도 = 사이징 1R + 관리 R 백스톱
  4) 너무 멀면 SL 조임 없이 스킵 (max risk %)

B3 tight 라우팅 (레벨 무효화 archetype 만 tight SL):
  · tight = broken/swept **레벨 직전** SL + **scale-in leg2** (sweep / breakout_retest / breakdown)
  · deep  = 더 깊은 구조 floor + scale-in leg2     (MR pullback)
  · single 폐기(대표님 2026-07-15) — tight/deep 모두 1·2차
  · swing 이라고 tight 를 deep 으로 바꾸지 않음(스윕·레벨 무효화 왜곡 금지)
  · 구 CRYPTO_SWING_MR_ROUTING_ENABLED 는 **default OFF** 롤백 전용

후방 한계 배선 (Stage-2 실측 후 파일/env 만으로 교체):
  CRYPTO_SCENARIO_CALIBRATION_PATH → JSON
  {
    "sl_buffer_atr": 0.25,
    "min_sl_pct": 0.0035,
    "max_risk_pct": {"scalp": 0.02, "day": 0.08, "swing": 0.15},
    "level_invalidation_types": ["breakout_retest_long", "sweep_reclaim_long", ...],
    "force_swing_deep_on_level_types": false
  }
  없으면 코드 default + 개별 env 키.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional

logger = logging.getLogger(__name__)

# ── 잠정 prior (캘리브레이션 파일·env 가 이기면 교체) ───────────────────────
_DEFAULT_MAX_RISK_PCT = {
    "scalp": 0.020,
    "day": 0.080,
    "swing": 0.150,
}

# scenario_type 라벨 — types.py 와 문자열 동기 (import 순환 회피: 문자열 상수)
_DEFAULT_LEVEL_INVALIDATION_TYPES = frozenset({
    "breakout_retest_long",
    "support_breakdown_short",
    "sweep_reclaim_long",
    "sweep_reclaim_short",
})

_CAL_CACHE: Optional[Dict[str, Any]] = None
_CAL_MTIME: Optional[float] = None


def _calibration_path() -> Optional[Path]:
    raw = (os.getenv("CRYPTO_SCENARIO_CALIBRATION_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser()
    # 프로젝트 기본 슬롯 — 파일 없으면 no-op (나중에 드롭인)
    try:
        from config.settings import PROJECT_ROOT
        return Path(PROJECT_ROOT) / "data" / "learning" / "scenario_calibration.json"
    except Exception:  # noqa: BLE001
        return Path("data/learning/scenario_calibration.json")


def scenario_calibration(force_reload: bool = False) -> Dict[str, Any]:
    """후방 한계 해결용 캘리브레이션 dict. 파일 없으면 {}."""
    global _CAL_CACHE, _CAL_MTIME
    path = _calibration_path()
    if path is None:
        return {}
    try:
        if not path.is_file():
            _CAL_CACHE, _CAL_MTIME = {}, None
            return {}
        mtime = path.stat().st_mtime
        if (
            not force_reload
            and _CAL_CACHE is not None
            and _CAL_MTIME is not None
            and mtime == _CAL_MTIME
        ):
            return _CAL_CACHE
        data = json.loads(path.read_text(encoding="utf-8"))
        _CAL_CACHE = data if isinstance(data, dict) else {}
        _CAL_MTIME = mtime
        return _CAL_CACHE
    except Exception as exc:  # noqa: BLE001 — 캘리브 실패=default 경로 (매매 비차단)
        logger.debug("scenario_calibration load fail %s: %s", path, exc)
        return _CAL_CACHE if _CAL_CACHE is not None else {}


def clear_scenario_calibration_cache() -> None:
    """테스트·핫리로드용."""
    global _CAL_CACHE, _CAL_MTIME
    _CAL_CACHE, _CAL_MTIME = None, None


def scenario_min_sl_pct() -> float:
    """|entry−sl|/entry 하한 (노이즈 플로어)."""
    cal = scenario_calibration().get("min_sl_pct")
    if cal is not None:
        try:
            v = float(cal)
            if 0.0 < v < 0.1:
                return v
        except (TypeError, ValueError):
            pass
    raw = os.getenv("CRYPTO_STOP_FLOOR_PCT", "0.0035")
    try:
        value = float(raw)
        return value if 0.0 < value < 0.1 else 0.0035
    except (TypeError, ValueError):
        return 0.0035


def scenario_sl_buffer_atr() -> float:
    """구조 무효화 너머 노이즈 버퍼(ATR 배수). style 배수 없음."""
    cal = scenario_calibration().get("sl_buffer_atr")
    if cal is not None:
        try:
            v = float(cal)
            if v == v and v >= 0.0:
                return v
        except (TypeError, ValueError):
            pass
    raw = os.getenv("CRYPTO_SCENARIO_SL_BUFFER_ATR")
    if raw is None or str(raw).strip() == "":
        raw = os.getenv("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", "0.25")
    try:
        v = float(raw)
        return v if v == v and v >= 0.0 else 0.25
    except (TypeError, ValueError):
        return 0.25


def scenario_sl_offset_atr(trade_style: Any = None) -> float:
    """structural_sl 오프셋(ATR 배수). style 무시 — 노이즈만. API 호환용 인자 유지."""
    return float(scenario_sl_buffer_atr())


# B-SW: style-aware min SL distance scale (swing 과소 SL 방지 — 하한만 키움, 고립 확대 아님).
# 캘리브 파일 min_sl_style_scale 로 덮어쓰기 가능. prior — Stage-2 실측 후 조정.
_DEFAULT_MIN_SL_STYLE_SCALE = {
    "scalp": 1.0,
    "day": 1.1,
    "swing": 1.35,
}


def scenario_min_sl_style_scale(trade_style: Any = None) -> float:
    """min_sl_distance 배수. swing↑ = 타이트 SL 도면 reject↑ → 더 넓은 구조 필요."""
    from trade.entry.trade_style_policy import normalize_style
    sk = normalize_style(trade_style) or "day"
    cal = scenario_calibration().get("min_sl_style_scale")
    if isinstance(cal, dict) and sk in cal:
        try:
            v = float(cal[sk])
            if v > 0 and v == v:
                return v
        except (TypeError, ValueError):
            pass
    return float(_DEFAULT_MIN_SL_STYLE_SCALE.get(sk, 1.0))


def scenario_min_sl_distance(entry: float, trade_style: Any = None) -> float:
    """|enter1−sl| 하한 가격. B-SW: style scale(swing↑) — 타이트 도면 reject, SL 고립 확대 아님.

    ⚠️ enter2↔sl glue 판정에는 쓰지 말 것 — style scale 이 swing leg2 를 과다 drop 함.
    enter2 glue = :func:`scenario_enter2_glue_floor` (base noise only).
    """
    e = float(entry)
    if not (e > 0.0):
        return 0.0
    return scenario_min_sl_pct() * e * scenario_min_sl_style_scale(trade_style)


def scenario_enter2_glue_floor(entry: float) -> float:
    """|enter2−sl| 글루 하한 — **style scale 없음**(base ``min_sl_pct`` × entry).

    B-SW residual(2026-07-14): enter1 품질 게이트에 style scale(swing 1.35×)을 쓰되,
    enter2 glue 에도 동일 scale 을 쓰면 스윙이 정상 2-leg 를 single 로 떨어뜨림
    (enter2−sl 이 base floor 는 넘지만 style floor 에 못 미치는 구간). glue 는 노이즈
    플로어(좌표 붕괴 방지)만 — style 폭은 sr_tfs·enter1 min_sl 에서 처리.
    """
    e = float(entry)
    if not (e > 0.0):
        return 0.0
    return scenario_min_sl_pct() * e


def scenario_max_risk_pct(trade_style: Any) -> float:
    """스타일별 허용 최대 리스크 거리. 0 이하면 검사 OFF.

    우선순위: calibration.max_risk_pct[style] → env 전역/스타일 → default.
    """
    from trade.entry.trade_style_policy import normalize_style

    s = normalize_style(trade_style) or "day"
    cal = scenario_calibration().get("max_risk_pct")
    if isinstance(cal, dict) and s in cal:
        try:
            v = float(cal[s])
            if v == v and v >= 0.0:
                return v
        except (TypeError, ValueError):
            pass

    global_raw = os.getenv("CRYPTO_SCENARIO_MAX_RISK_PCT")
    if global_raw is not None and str(global_raw).strip() != "":
        try:
            v = float(global_raw)
            return v if v == v and v >= 0.0 else 0.0
        except (TypeError, ValueError):
            pass

    env_key = {
        "scalp": "CRYPTO_SCENARIO_MAX_RISK_PCT_SCALP",
        "day": "CRYPTO_SCENARIO_MAX_RISK_PCT_DAY",
        "swing": "CRYPTO_SCENARIO_MAX_RISK_PCT_SWING",
    }.get(s, "CRYPTO_SCENARIO_MAX_RISK_PCT_DAY")
    raw = os.getenv(env_key)
    if raw is not None and str(raw).strip() != "":
        try:
            v = float(raw)
            return v if v == v and v >= 0.0 else 0.0
        except (TypeError, ValueError):
            pass
    return float(_DEFAULT_MAX_RISK_PCT.get(s, 0.080))


def scenario_risk_distance_too_wide(
    entry: float,
    structural_sl: float,
    trade_style: Any,
) -> bool:
    """무효화 거리 > style 한도 → True (셋업 스킵, SL 조임 금지)."""
    e = float(entry)
    sl = float(structural_sl)
    if not (e > 0.0 and sl > 0.0 and e != sl):
        return False
    cap = float(scenario_max_risk_pct(trade_style))
    if cap <= 0.0:
        return False
    return abs(e - sl) / e > cap


def scenario_level_invalidation_types() -> FrozenSet[str]:
    """tight SL 이 정당한 scenario_type 집합 (레벨 무효화 archetype).

    캘리브/env 로 확장·축소 가능 → 뒤에 실측으로 리스트만 갈아끼움.
    env: CRYPTO_SCENARIO_LEVEL_INVALIDATION_TYPES=a,b,c
    """
    cal = scenario_calibration().get("level_invalidation_types")
    if isinstance(cal, (list, tuple)) and cal:
        return frozenset(str(x).strip() for x in cal if str(x).strip())
    raw = os.getenv("CRYPTO_SCENARIO_LEVEL_INVALIDATION_TYPES", "").strip()
    if raw:
        return frozenset(p.strip() for p in raw.split(",") if p.strip())
    return _DEFAULT_LEVEL_INVALIDATION_TYPES


def scenario_force_swing_deep_on_level_types() -> bool:
    """구 swing→deep 강제 (롤백 전용). **default OFF** (B3 프로 기본).

    True 면 level-invalidation 타입도 swing style 에서 deep(2-leg) — 스윕 왜곡 가능.
    env CRYPTO_SWING_MR_ROUTING_ENABLED=1 또는 calibration.force_swing_deep_on_level_types.
    """
    cal = scenario_calibration().get("force_swing_deep_on_level_types")
    if isinstance(cal, bool):
        return cal
    # B3: default OFF (구 default ON 폐기 — 프로: 스윕/레벨 무효화는 swing 이어도 tight)
    return os.getenv("CRYPTO_SWING_MR_ROUTING_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def scenario_default_enter2_fraction() -> float:
    """enter1↔SL 사이 2차 진입 fraction (0~1, exclusive).

    CRYPTO_LADDER_LEG2_RISK_FRACTION 와 동일 키(0.33) — ladder fixed_fraction 과 좌표 정렬.
    """
    try:
        v = float(os.getenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.33"))
    except (TypeError, ValueError):
        v = 0.33
    return v if 0.0 < v < 1.0 else 0.33


def scenario_synthesize_enter2(
    enter1: float,
    structural_sl: float,
    side: Any,
    *,
    fraction: Optional[float] = None,
) -> Optional[float]:
    """구조 2차 진입 좌표 합성: enter1 과 structural_sl **사이**(scale-in 방향).

    long:  enter2 = enter1 − f·(enter1−sl)  (더 낮은 평단)
    short: enter2 = enter1 + f·(sl−enter1)  (더 높은 평단)

    불변 실패·비유한 → None. glue floor 는 호출부에서 재판정.
    대표님 2026-07-15: 시나리오 single 폐기 — 도면 조립 시 enter2 필수.
    """
    try:
        e1 = float(enter1)
        sl = float(structural_sl)
    except (TypeError, ValueError):
        return None
    if not (e1 > 0 and sl > 0 and e1 == e1 and sl == sl):
        return None
    f = scenario_default_enter2_fraction() if fraction is None else float(fraction)
    if not (0.0 < f < 1.0):
        f = 0.33
    side_l = str(side or "").lower()
    if side_l in ("long", "buy"):
        if not (sl < e1):
            return None
        e2 = e1 - f * (e1 - sl)
    elif side_l in ("short", "sell"):
        if not (e1 < sl):
            return None
        e2 = e1 + f * (sl - e1)
    else:
        return None
    if not (e2 > 0 and e2 == e2):
        return None
    # 좌표 불변 재확인
    if side_l in ("long", "buy") and not (sl < e2 < e1):
        return None
    if side_l in ("short", "sell") and not (e1 < e2 < sl):
        return None
    return float(e2)


def scenario_resolve_leg_policy(
    *,
    sl_mode: str = "deep",
    enter2: Any = None,
    explicit: Any = None,
) -> str:
    """leg_policy SSOT: scale_in | pyramid (single 폐기 — 대표님 2026-07-15).

    시나리오 도면은 **항상 1·2차**. tight/deep 와 무관.
      · enter2 유효 → scale_in
      · enter2 없음 → scale_in (호출부가 synthesize — single 로 강등 금지)
      · pyramid = 예약(순방향 불타기) — 명시 시에만
      · explicit "single" 은 **무시**하고 scale_in 으로 정규화 (잔존 호출부 호환)

    sl_mode 인자는 하위 호환 시그니처 유지(미소비 — tight≠single).
    """
    del sl_mode  # tight/deep 는 SL 기하만, leg 정책과 분리
    ex = str(explicit or "").strip().lower()
    if ex == "pyramid":
        return "pyramid"
    # single 포함 그 외 → scale_in (enter2 유무 무관; 좌표 합성은 assemble/queue 책임)
    try:
        e2 = float(enter2) if enter2 is not None else 0.0
    except (TypeError, ValueError):
        e2 = 0.0
    if e2 > 0.0 and e2 == e2:
        return "scale_in"
    if ex == "scale_in":
        return "scale_in"
    return "scale_in"


def scenario_allows_leg2(
    *,
    leg_policy: Any = None,
    enter2: Any = None,
) -> bool:
    """큐 ENTER_1→ENTER_2 허용 여부. leg_policy 권위 + enter2 좌표 이중 조건.

    · pyramid → False (pyramid 는 시나리오 reverse-leg2 아님)
    · single → False (폐기 정책; 잔존 레코드 호환)
    · scale_in 또는 빈 레거시 → enter2 유효할 때만 True
    """
    pol = str(leg_policy or "").strip().lower()
    if pol in ("single", "pyramid"):
        return False
    try:
        e2 = float(enter2) if enter2 is not None else 0.0
    except (TypeError, ValueError):
        return False
    return e2 > 0.0 and e2 == e2


def leg2_window_env_override() -> Optional[float]:
    """CRYPTO_SCENARIO_LEG2_WINDOW_MIN 이 *유효 override* 인지 판정하는 SSOT.

    유효(parse 성공 ∧ >0 ∧ non-NaN)면 그 값(float), 아니면 None(비어있음/무효/≤0/NaN → style 폴백).
    scenario_leg2_window_min 의 env 채택 조건과 queue._leg2_window_min 의 90분 하한 skip 판정이
    **동일 기준**을 쓰도록(이원화 방지) 이 함수를 공유한다. grok S1(2026-07-19): 구 queue 의
    "존재만"(비어있지 않음) 판정은 env="0"/"abc"/"nan" 이면 policy 는 style default 로 폴백하는데
    queue 는 90분 하한을 skip → scale_in 대기창이 scalp 30분으로 silent 붕괴했다.
    """
    raw = os.getenv("CRYPTO_SCENARIO_LEG2_WINDOW_MIN")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if v > 0 and v == v:
        return v
    return None


def scenario_leg2_window_min(trade_style: Any = None) -> float:
    """ENTER_1 후 leg2 대기창(분). style-aware + 캘리브 덮어쓰기.

    calibration.leg2_window_min: {scalp, day, swing} 또는 숫자 전역.
    env CRYPTO_SCENARIO_LEG2_WINDOW_MIN 전역 override (기존 queue 와 동일 키, 유효성=leg2_window_env_override).
    """
    from trade.entry.trade_style_policy import normalize_style

    override = leg2_window_env_override()
    if override is not None:
        return override

    defaults = {"scalp": 30.0, "day": 120.0, "swing": 720.0}
    cal = scenario_calibration().get("leg2_window_min")
    s = normalize_style(trade_style) or "day"
    if isinstance(cal, dict) and s in cal:
        try:
            v = float(cal[s])
            if v > 0 and v == v:
                return v
        except (TypeError, ValueError):
            pass
    if cal is not None and not isinstance(cal, dict):
        try:
            v = float(cal)
            if v > 0 and v == v:
                return v
        except (TypeError, ValueError):
            pass
    return float(defaults.get(s, 120.0))


def scenario_sl_mode(
    scenario_type: Any,
    trade_style: Any = None,
) -> str:
    """시나리오 도면 SL 모드: 'tight' | 'deep'.

    tight — 진입(broken/swept) 존 직전 무효화 (leg 는 항상 scale_in — single 폐기)
    deep  — 더 깊은 구조 floor + scale-in enter2

    B3: archetype(시나리오 타입)이 권위. style 로 tight 를 무시하지 않음
    (단 force_swing_deep 롤백 플래그만 예외).
    """
    from trade.entry.trade_style_policy import normalize_style

    st = str(scenario_type or "").strip()
    if st not in scenario_level_invalidation_types():
        return "deep"
    # level-invalidation → tight, unless legacy swing force-deep
    if (
        scenario_force_swing_deep_on_level_types()
        and normalize_style(trade_style) == "swing"
    ):
        return "deep"
    return "tight"


def resolve_scenario_trade_style(
    *,
    trade_style: Any = None,
    signal: Any = None,
    strategy_id: Optional[str] = None,
) -> Optional[str]:
    """시나리오 경로 trade_style SSOT. 조용한 scalp 폴백 금지."""
    from trade.entry.trade_style_policy import normalize_style

    s = normalize_style(trade_style)
    if s is not None:
        return s
    if signal is not None:
        s = normalize_style(getattr(signal, "trade_style", None))
        if s is not None:
            return s
    sid = str(strategy_id or "").strip()
    if sid:
        try:
            from trade.strategy.strategies import get_strategy

            spec = get_strategy(sid)
            if spec is not None:
                s = normalize_style(getattr(spec, "trade_style", None))
                if s is not None:
                    return s
        except Exception:  # noqa: BLE001
            pass
    return None


def resolve_strategy_opinion(strategy_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """A-D1: StrategySpec → 시나리오 공장이 소비하는 **의견 스냅샷** (주문 경로 아님).

    전략 = 가설·제약 생산자. SL/TP 공식 스위치 금지. 반환 dict 키:
      strategy_id, trade_style, min_rr, allowed_scenario_types (tuple|None),
      manage_tp_profile, manage_trail_profile, priority, grade_curve

    strategy_id 없음/미등록/예외 → None (의견 없음 = 공장 default 경로, fail-soft).
    """
    sid = str(strategy_id or "").strip()
    if not sid:
        return None
    try:
        from trade.strategy.strategies import get_strategy
        from trade.entry.trade_style_policy import normalize_style

        spec = get_strategy(sid)
        if spec is None:
            return None
        ec = getattr(spec, "entry_condition", None)
        mp = getattr(spec, "manage_policy", None)
        sz = getattr(spec, "sizing_policy", None)
        allowed = getattr(ec, "scenario_types", None) if ec is not None else None
        min_rr = getattr(ec, "min_rr", None) if ec is not None else None
        try:
            min_rr_f = float(min_rr) if min_rr is not None else None
            if min_rr_f is not None and not (min_rr_f == min_rr_f and min_rr_f > 0):
                min_rr_f = None
        except (TypeError, ValueError):
            min_rr_f = None
        try:
            from trade.strategy.scenario.strategy_builder_map import (
                preferred_builder_family, allowed_builder_families,
            )
            _pref = preferred_builder_family(sid)
            _allw = allowed_builder_families(sid)
        except Exception:  # noqa: BLE001
            _pref, _allw = None, None
        return {
            "strategy_id": sid,
            "trade_style": normalize_style(getattr(spec, "trade_style", None)),
            "min_rr": min_rr_f,
            "allowed_scenario_types": (
                tuple(sorted(str(x) for x in allowed)) if allowed is not None else None
            ),
            "manage_tp_profile": (
                str(getattr(mp, "tp_profile", None) or "").strip() if mp is not None else ""
            ),
            "manage_trail_profile": (
                str(getattr(mp, "trail_profile", None) or "").strip() if mp is not None else ""
            ),
            "priority": int(getattr(spec, "priority", 50) or 50),
            "grade_curve": (
                str(getattr(sz, "grade_curve", None) or "default") if sz is not None else "default"
            ),
            # OWNER C2
            "preferred_builder": _pref,
            "allowed_builder_families": (
                tuple(sorted(_allw)) if _allw is not None else None
            ),
        }
    except Exception as exc:  # noqa: BLE001 — 의견 실패=무의견 (도면은 계속)
        logger.debug("resolve_strategy_opinion fail sid=%s: %s", sid, exc)
        return None


def strategy_opinion_allows_scenario_type(
    opinion: Optional[Dict[str, Any]],
    scenario_type: Any,
) -> bool:
    """의견의 allowed_scenario_types 가 있으면 타입 멤버십 검사. 의견/허용셋 없음 → True."""
    if not opinion:
        return True
    allowed = opinion.get("allowed_scenario_types")
    if allowed is None:
        return True
    st = str(scenario_type if scenario_type is not None else "")
    return st in set(allowed)


def strategy_opinion_min_rr_ok(
    opinion: Optional[Dict[str, Any]],
    planned_rr: Optional[float],
) -> bool:
    """의견 min_rr 대비 계획 RR. 의견/min_rr/rr 관측불가 → True (입증 못하면 억제 안 함)."""
    if not opinion:
        return True
    floor = opinion.get("min_rr")
    if floor is None or planned_rr is None:
        return True
    try:
        rr = float(planned_rr)
        fl = float(floor)
    except (TypeError, ValueError):
        return True
    if not (rr == rr and fl == fl):  # NaN
        return True
    return rr >= fl


__all__ = [
    "scenario_calibration",
    "clear_scenario_calibration_cache",
    "scenario_min_sl_pct",
    "scenario_min_sl_style_scale",
    "scenario_sl_buffer_atr",
    "scenario_sl_offset_atr",
    "scenario_min_sl_distance",
    "scenario_enter2_glue_floor",
    "scenario_max_risk_pct",
    "scenario_risk_distance_too_wide",
    "scenario_level_invalidation_types",
    "scenario_force_swing_deep_on_level_types",
    "scenario_sl_mode",
    "scenario_default_enter2_fraction",
    "scenario_synthesize_enter2",
    "scenario_resolve_leg_policy",
    "scenario_allows_leg2",
    "scenario_leg2_window_min",
    "resolve_scenario_trade_style",
    "resolve_strategy_opinion",
    "strategy_opinion_allows_scenario_type",
    "strategy_opinion_min_rr_ok",
]
