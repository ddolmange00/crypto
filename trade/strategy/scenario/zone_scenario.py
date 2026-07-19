"""trade/strategy/scenario/zone_scenario.py — P1: zone 시나리오 planner (순수, 2026-06-12).

[Wave 2 S1 2026-07-11] engine/observe/analysis/ → trade/strategy/scenario/ 이주(로직 무변경).

⭐ 소유권 (PIPELINE_SKELETON Phase A, 2026-07-14 — 불가침):
  · 지지/저항 레벨 생산 = trade/levels (build_sr_map / select_style_sr). 본 모듈은 소비만.
  · enter / structural_sl / tp / enter2 / entry_mode / leg_policy = **본 시나리오 공장** 권위.
  · 전략(StrategySpec)·엔진 = side·thesis·style 힌트·strategy_id 의견만. 전략별 compute_sl/tp 금지.
  · 관리층 = structural_sl 상속·no-retreat·trail (진입 SL 재발명 금지).
  상세 산정 표 = flow_V2/03_strategy_scenario/PIPELINE_SKELETON_PLAN.md Phase B L1.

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
from types import SimpleNamespace
from typing import Optional, Tuple

from trade.levels.api import build_sr_map, select_style_sr
from trade.strategy.scenario.policy import (
    resolve_strategy_opinion,
    scenario_enter2_glue_floor,
    scenario_min_sl_distance,
    scenario_risk_distance_too_wide,
    scenario_sl_offset_atr,
    strategy_opinion_allows_scenario_type,
    strategy_opinion_min_rr_ok,
)
from trade.strategy.scenario.confirm import (
    CONFIRM_RETEST_RECLAIM,
    default_confirm_mode_for_builder,
)
from trade.strategy.scenario.types import (
    ST_BREAKOUT_RETEST_LONG,
    ST_MEAN_REVERSION,
    ST_OWN_LEVEL,
    ST_SUPPORT_BREAKDOWN_SHORT,
    ST_SWEEP_RECLAIM_LONG,
    ST_SWEEP_RECLAIM_SHORT,
    ST_TREND_CONTINUATION_LONG,
    ST_TREND_CONTINUATION_SHORT,
    ST_IMPULSE_LONG,
    ST_IMPULSE_SHORT,
    ST_VPVR_BOUNCE_LONG,
    ST_VPVR_BOUNCE_SHORT,
    ZoneScenario,
    archetype_for_scenario_type,
    is_sweep_scenario_type,
    observe_family_for_scenario_type,
    OBS_FAMILY_BREAKOUT_STOP,
    OBS_FAMILY_LEVEL_RETEST,
    OBS_FAMILY_TREND_CONTINUATION,
    OBS_FAMILY_IMPULSE,
    OBS_FAMILY_VPVR,
)

# B3: tight 화이트리스트는 policy.scenario_level_invalidation_types() SSOT
# (캘리브/env 로 후교체). 로컬 복제 금지 — 드리프트 방지.

# W2-S7(H-7): TP2 = 구조 TP(다음 반대 zone) 너머 이 비율만큼 확장(추세 연장 여지). 보수.
# 좌표 SSOT(zone_scenario)로 이관(구 scenario_fire._TP2_EXTENSION) — enqueue enter1 앵커 산출 + refresh 재앵커.
_TP2_EXTENSION = 0.5


def compute_tp2(tp: float, anchor: float, side: str) -> Optional[float]:
    """TP2 확장좌표 = tp ± _TP2_EXTENSION×|tp − anchor| (side 대칭).

    anchor = 확장 기준점. **enqueue/refresh = enter1**(좌표 SSOT — 구조 기준, I-16 정합);
    구 큐 레코드 fallback(fire.py)만 fire-mark. long: tp 위로 확장 / short: tp 아래로 확장.

    ⚠️ W2-S9 S2: short 극단기하(tp < anchor/3)에선 `tp − 0.5×(anchor−tp)` ≤ 0 이 산출될 수 있다 →
       None 반환(무의미 좌표 차단). tp2 는 **보조 청산 좌표**라 발주 불변식이 아니다 — 소비측(fire·
       Position store)이 None 을 'TP2 레그 없음'으로 처리(position_monitor `take_profit_2 is not None` 가드).
    """
    tp = float(tp)
    anchor = float(anchor)
    if str(side or "").lower() == "long":
        tp2 = tp + _TP2_EXTENSION * (tp - anchor)
    else:
        tp2 = tp - _TP2_EXTENSION * (anchor - tp)
    if not (math.isfinite(tp2) and tp2 > 0.0):
        return None
    return tp2


def build_zone_scenario(
    snapshot,
    side: str,
    engine: str,
    *,
    scenario_type: Optional[str] = None,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """step4 디스패처 + B3 sl_mode SSOT.

    scenario_type 미지정 시 _route_scenario_type(engine,side).
      · breakout/sweep/breakdown 라벨 → policy.scenario_sl_mode → tight|deep
      · MR("") → deep
    tight = 레벨 무효화(broken/swept zone 직전) + single-leg (프로: 스윕·레벨 재테스트)
    deep  = 더 깊은 구조 + enter2 scale-in

    B3: swing style 이라고 tight 를 deep 으로 덮지 않음(기본). 롤백만
    CRYPTO_SWING_MR_ROUTING_ENABLED=1 또는 calibration.force_swing_deep_on_level_types.

    trade_style (B1): 미해소 → style_unknown.
    """
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    # B1: style 해소 — 미상은 도면 산출 금지(scalp 강제 상속 차단)
    from trade.strategy.scenario.policy import (
        resolve_scenario_trade_style,
        scenario_sl_mode,
    )
    _sid = (carry or {}).get("strategy_id") if carry else None
    _style = resolve_scenario_trade_style(
        trade_style=trade_style, strategy_id=_sid,
    )
    if _style is None:
        return _blk("style_unknown")
    trade_style = _style

    # SCENARIO_ARCHETYPE_REDESIGN slice2 (2026-07-15 EV 확정): BREAKOUT archetype(long) 라우팅.
    # ⭐**swing-only**: retest-reclaim 확증 돌파는 swing 에서만 realizable +EV — 백테(day90/swing500,
    # 20bps 슬리피지) swing +0.36~0.64R·WR62~67% / **day 는 20bps 서 −EV(phantom-fragile)** →
    # day/scalp 는 auto-route skip=MR 유지. 증거=pipeline/results/bo_ev_swing500_slip20_20260715.txt.
    # `_build_breakout` 은 confirm_mode=retest_reclaim 강제(워처 evaluate_retest_reclaim 로 ENTER_1 게이트).
    # 엔진 필터 = **구조레벨 돌파 큐레이션**(_BREAKOUT_RETEST_ENGINES, DonchianVolumeBreakout 등) —
    # coarse thesis_type==BREAKOUT 은 momentum-impulse(MomentumBurst·VolatilityContraction·Scalp1m 등,
    # tight-SL retest 부적합) 를 잘못 포함(safety S2). 백테 커버리지(구조레벨 돌파)와 정합 + frozenset↔
    # thesis 이원화(researcher S2) 해소 — _route_scenario_type 의 breakout_retest_long 판정과 동일 소스.
    if (scenario_type is None and _archetype_breakout_enabled()
            and str(side or "").lower() == "long"
            and str(trade_style or "").lower() == "swing"
            and engine in _BREAKOUT_RETEST_ENGINES):
        return _build_breakout(snapshot, side, engine, decision_id=decision_id,
                               trade_style=trade_style, carry=carry,
                               block_reason=block_reason, p_win=p_win)
    st = scenario_type if scenario_type is not None else _route_scenario_type(engine, side)
    # B5: sweep 전용 진입점 (관측·후속 확증 자리). 기하=tight MR 재사용.
    if is_sweep_scenario_type(st):
        return _build_sweep_reclaim(
            snapshot, side, engine, decision_id=decision_id,
            trade_style=trade_style, carry=carry,
            out_scenario_type=st, block_reason=block_reason, p_win=p_win,
        )
    # SCENARIO_ARCHETYPE_REDESIGN §9: 강추세 continuation(동적 EMA 앵커). ⚠️safety S2 우선순위 교정 —
    #   **st 가 MR 로 라우팅될 때만**(sweep/breakdown/breakout 큐레이션 보존, 다양성 도리). 즉 named
    #   archetype 없이 MR 폴백될(강추세면 no_target_zone 날) 엔진만 continuation 으로 구제. trend_phase
    #   게이트 + 좌표 산출 성공 시만 override, None → 그대로 MR(fail-safe). default OFF 면 완전 inert.
    if (st == ST_MEAN_REVERSION and _archetype_continuation_enabled()
            and continuation_trend_gate(snapshot, str(side or "").lower())):
        _ct = (ST_TREND_CONTINUATION_LONG if str(side or "").lower() == "long"
               else ST_TREND_CONTINUATION_SHORT)
        _cscn = _build_continuation(
            snapshot, side, engine, decision_id=decision_id,
            trade_style=trade_style, carry=carry,
            out_scenario_type=_ct, block_reason=block_reason, p_win=p_win)
        if _cscn is not None:
            return _cscn
    # TRADING_STRATEGY_SYSTEM_DESIGN §10: IMPULSE(구조없는 모멘텀/변동성 확장). continuation **다음** 우선순위 —
    #   추세눌림(continuation, 깊은 EMA 되돌림=더 나은 RR)이 먼저 잡고, 눌림 부재/비-markup 서 발화한 모멘텀
    #   버스트(squeeze 릴리스·range 확장)만 impulse 로 구제. **st==MR 폴백 + 임펄스-thesis 엔진**일 때만
    #   (thesis SSOT 유도 = frozenset 이원화 회피, researcher S2). trend_phase 소진·저RVOL·rejection wick →
    #   builder None → 그대로 MR(fail-safe). default OFF 면 완전 inert.
    if (st == ST_MEAN_REVERSION and _archetype_impulse_enabled()
            and _is_impulse_engine(engine)):
        _it = (ST_IMPULSE_LONG if str(side or "").lower() == "long"
               else ST_IMPULSE_SHORT)
        _iscn = _build_impulse(
            snapshot, side, engine, decision_id=decision_id,
            trade_style=trade_style, carry=carry,
            out_scenario_type=_it, block_reason=block_reason, p_win=p_win)
        if _iscn is not None:
            return _iscn
    # TRADING_STRATEGY_SYSTEM_DESIGN §5·§7: 매물대 순수(VPVR 노드 반등). continuation/impulse(추세·모멘텀)
    #   **다음** = 레인지/D자형 조건 보완재. st==MR 폴백일 때만(정적 S/R zone 부재 or 추세 아님). D-shape 게이트
    #   + 지지/저항 HVN 산출 성공 시만 override. None → 그대로 MR(fail-safe). default OFF 면 완전 inert.
    if (st == ST_MEAN_REVERSION and _archetype_vpvr_enabled()):
        _vt = (ST_VPVR_BOUNCE_LONG if str(side or "").lower() == "long"
               else ST_VPVR_BOUNCE_SHORT)
        _vscn = _build_vpvr_pure(
            snapshot, side, engine, decision_id=decision_id,
            trade_style=trade_style, carry=carry,
            out_scenario_type=_vt, block_reason=block_reason, p_win=p_win)
        if _vscn is not None:
            return _vscn
    # B3: sl_mode = policy SSOT (레벨 무효화 archetype → tight, MR → deep)
    _mode = scenario_sl_mode(st, trade_style)
    scn = _build_meanreversion(
        snapshot, side, engine, decision_id=decision_id,
        trade_style=trade_style, carry=carry,
        sl_mode=_mode, out_scenario_type=st,
        block_reason=block_reason, p_win=p_win,
    )
    # A-C2: breakout/breakdown 라벨 → retest-reclaim 확증 경로 심화 (raw stop-entry 아님)
    return _apply_breakout_retest_confirm(scn, st)


# step4 S1 (Codex S2 narrow): breakout-retest 는 *구조-레벨 돌파*(수평/패턴 레벨 = retest 존재) 엔진만.
# ⚠️ thesis_type=BREAKOUT 는 너무 coarse — momentum-impulse(MomentumBurst MACD·Scalp1m EMA교차·Day5m
# Supertrend·VolatilityContraction BB·LiquidityGap 오더북·FundingFlow EMA) 는 *구조레벨 돌파-retest 아님*
# → tight-SL retest 기하 부적합. 아래는 thesis_type.py BREAKOUT 중 구조레벨 돌파(채널/레인지/차트패턴)만
# 큐레이션(각 엔진 thesis 근거, 0-A). 데이터 검증 후 확장. (DoubleTop/H&S 는 bearish=long 라우팅 무관.)
_BREAKOUT_RETEST_ENGINES = frozenset({
    "DonchianVolumeBreakout", "SessionRangeBreakout", "RangeBreakout",  # 채널/레인지 돌파(양방향)
    "AscendingTriangle", "SymmetricalTriangle",                          # 상방/양방향 패턴 돌파
    "BullFlag", "FallingWedge", "CupAndHandle",                          # bullish 지속/반전 돌파
    "DoubleBottom", "InverseHeadAndShoulders",                           # bullish 반전 돌파
    # 제외(Codex S2 재검수): CrowdedSqueeze(broken S/R level 미보장=funding/OI squeeze) /
    #   DescendingTriangle·BearFlag·RisingWedge(bearish=short-only, long 라우팅 무관). DoubleTop·H&S 도 bearish.
})

# step4 S2: sweep-reclaim 엔진 = thesis_type.LIQUIDITY_SWEEP(스톱헌트·스윕 후 reclaim/reject). swept zone 이
# reclaim 후 held = 그 zone 바로 너머 tight SL(=sweep 재실패선). ⚠️ AlBrooks2ndEntry(직전 스톱아웃 재진입=
# 방향불문 래퍼)·MaxPainPin(max-pain 자석fade=비구조)은 reversal carve-out 정신대로 *제외* → MR 폴백.
_SWEEP_RECLAIM_ENGINES = frozenset({
    "WyckoffSpring",            # swing_low 스프링(거짓 하락돌파 후 reclaim) — long
    "WyckoffUTAD",              # swing_high upthrust(거짓 상승돌파 후 reject) — short
    "HTFSwingFailure",          # 4h swing penetrate→reclaim — 양방향
    "LiquidationRecover",       # 청산 cascade 스윕+회복 — 양방향(whale-flow=liquidation_usdt 트리거 내장)
    "Tier1LiquidationReentry",  # 청산 60s 후 역방향 재진입
})

# step4 S3 (대표님 결정 2026-06-16): 지지 *붕괴* 숏 = 구조-레벨 하방 돌파 후 broken support 가 저항으로
# 전환, retest 에서 숏. short-capable 구조-breakout 엔진만(_BREAKOUT_RETEST_ENGINES 의 short 미러).
# ⚠️ short-edge-unproven([[feedback_short_edge_unproven]]) — 단 setup-driven(저항/breakdown→숏)은 대표님
# 방향철학 부합 + shadow/paper(데이터 수집) + 기존 short 도 이미 MR 발화중(신규 방향 아님, tight SL 만 복원).
# born_pct short(retest=enter1>mark) 합성테스트 확인. cohort 로 short edge 검증 후 유지/회수 판정.
_BREAKDOWN_SHORT_ENGINES = frozenset({
    "DonchianVolumeBreakout", "SessionRangeBreakout", "RangeBreakout", "SymmetricalTriangle",  # 양방향(하방)
    "DescendingTriangle", "BearFlag", "RisingWedge",   # bearish 패턴 돌파
    "DoubleTop", "HeadAndShoulders",                    # bearish 반전 돌파
})


def _route_scenario_type(engine: str, side: str) -> str:
    """engine + side → scenario_type. 미등록 → "" (legacy MR, 검증 경로 폴백, 0-A fail-safe).
    모든 신규 named 시나리오는 디스패처에서 동일 tight-SL retest 기하로 처리(상태기계 불요). 라우팅:
      · 구조-레벨 breakout(_BREAKOUT_RETEST_ENGINES) + long → breakout-retest (S1)
      · sweep-reclaim(_SWEEP_RECLAIM_ENGINES) + long/short → sweep-reclaim (S2)
      · 구조-레벨 breakdown(_BREAKDOWN_SHORT_ENGINES) + short → breakdown-short (S3, 대표님 결정 2026-06-16)
    AlBrooks/MaxPain 등 비방향·자석fade 래퍼는 allowlist 미포함 = 자동 MR(carve-out 정신 유지)."""
    try:
        s = str(side or "").lower()
        e = str(engine or "")
        if e in _BREAKOUT_RETEST_ENGINES and s == "long":
            return ST_BREAKOUT_RETEST_LONG
        if e in _SWEEP_RECLAIM_ENGINES:
            if s == "long":
                return ST_SWEEP_RECLAIM_LONG
            if s == "short":
                return ST_SWEEP_RECLAIM_SHORT
        if e in _BREAKDOWN_SHORT_ENGINES and s == "short":   # S3: 지지 붕괴 숏(short-capable 구조 돌파)
            return ST_SUPPORT_BREAKDOWN_SHORT
    except Exception:  # noqa: BLE001 — 라우팅 실패=MR 폴백(검증 경로, fail-safe)
        return ST_MEAN_REVERSION
    return ST_MEAN_REVERSION


def _assemble_scenario(
    *,
    enter1: float,
    structural_sl: float,
    tp: float,
    enter2: Optional[float],
    side_l: str,
    ssr,
    target,
    atr: float,
    density: int,
    engine: str,
    trade_style: str,
    out_scenario_type: str,
    snapshot,
    p_win: Optional[float],
    decision_id: str,
    carry: Optional[dict],
    block_reason: Optional[list],
    apply_room_gate: bool = True,
    entry_mode: str = "",
    leg_policy: str = "",
    sl_mode: str = "deep",
) -> Optional[ZoneScenario]:
    """coord(enter/sl/tp) → room·EV 게이트 → ZoneScenario. MR·breakout 공유 assembly(중복 회피).

    apply_room_gate: room 게이트(compute_expected_net_r)는 **enter1<mark(되돌아옴) MR-geometry 전제** —
      MR/pullback 만 True. breakout(enter1=res.hi>mark stop-entry)은 False(room 오산 회피 — EV/min_sl/coord
      는 caller 가 이미 검증, EV 게이트가 RR<breakeven 을 거름). = 단일함수 archetype 플래그(이원화 아님).
    좌표 불변식·min_sl 은 caller(builder) 책임(archetype 별 상이). 여기선 room+EV 게이트 + 생성만.
    room 산출(room_fav_r 필드)은 항상 시도(비-load-bearing 기록); 게이트 컷만 플래그 소관.
    entry_mode/leg_policy: B4 — leg_policy = scale_in 고정(single 폐기, 대표님 2026-07-15).
      enter2 없으면 합성(enter1↔SL fraction). tight 여도 enter2 보존.
    """
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    from trade.strategy.scenario.policy import (
        scenario_resolve_leg_policy,
        scenario_synthesize_enter2,
        scenario_enter2_glue_floor,
        scenario_default_enter2_fraction,
    )

    # 도면 메타: entry_mode 기하 유도 · leg_policy SSOT(B4 — single 폐기)
    _emode = str(entry_mode or "").strip().lower()
    if _emode not in ("limit", "stop", "market"):
        _emode = "limit" if apply_room_gate else "stop"
    # enter2 필수: 부재/glue 실패 시 합성. tight 라도 wipe 금지(구 B4 single 경로 폐기).
    def _enter2_ok(e2: Any) -> bool:
        try:
            v = float(e2)
        except (TypeError, ValueError):
            return False
        if not (v > 0 and v == v):
            return False
        if abs(v - float(structural_sl)) < scenario_enter2_glue_floor(float(enter1)):
            return False
        if side_l == "long" and not (float(structural_sl) < v < float(enter1)):
            return False
        if side_l == "short" and not (float(enter1) < v < float(structural_sl)):
            return False
        return True

    if not _enter2_ok(enter2):
        enter2 = None
        for _f in (scenario_default_enter2_fraction(), 0.25, 0.20, 0.15, 0.50):
            _syn = scenario_synthesize_enter2(
                float(enter1), float(structural_sl), side_l, fraction=_f,
            )
            if _enter2_ok(_syn):
                enter2 = _syn
                break
    if not _enter2_ok(enter2):
        return _blk("enter2_required")  # single 강등 금지 — 도면 실패
    _lpol = scenario_resolve_leg_policy(
        sl_mode=sl_mode, enter2=enter2, explicit=leg_policy or "scale_in",
    )
    if _lpol == "single":
        _lpol = "scale_in"  # 잔존 호출부 방어

    # room(B3) — enter1 기준 다음 반대 zone 거리 (기록용; 게이트는 apply_room_gate 소관)
    room_fav_r = None
    room_sufficient = False
    eqr = None
    try:
        from trade.observe.analysis.entry_quality import compute_expected_net_r, resolve_taker_fee_rate
        eqr = compute_expected_net_r(enter1, structural_sl, side_l, ssr,
                                     fee_rate=resolve_taker_fee_rate(), fav_target=tp)
        if eqr is not None:
            room_fav_r = eqr["room_fav_r"]
            room_sufficient = bool(eqr["room_sufficient"])
    except Exception:  # noqa: BLE001 — room 산출 실패해도 시나리오는 유효(room=None)
        eqr = None

    # ① room 게이트(MR-geometry 전용): room 산출됐는데 부족이면 컷. eqr=None(미산출)은 통과(fail-soft).
    if apply_room_gate and eqr is not None and not room_sufficient:
        return _blk("room_insufficient")
    # ② -EV 게이트(EV Stage-1): 계획 진입가 기준 EV<0 → 컷. 2-leg 은 blended 평단 RR(RC2). 순수 geometry.
    from trade.entry.entry_quality_score import compute_rr, cost_r_from_geometry, is_deep_negative_ev
    if enter2 is not None:
        from trade.execute.blended_avg_rr_gate import blended_avg_entry, STATIC_BLENDED_LEG_WEIGHTS
        _w1, _w2 = STATIC_BLENDED_LEG_WEIGHTS
        _rr_basis = blended_avg_entry([(_w1, float(enter1)), (_w2, float(enter2))]) or enter1
    else:
        _rr_basis = enter1
    _entry_rr = compute_rr(_rr_basis, structural_sl, tp, side_l)
    _entry_cost_r = cost_r_from_geometry(_rr_basis, structural_sl, trade_style, side_l)
    if p_win is None:
        from trade.entry.win_prior import resolve_entry_p_win
        # scenario_type-aware prior (추세 아키타입 오분류 우회) — fire/seq/kelly 전 지점 동일 전달로 SSOT.
        p_win = resolve_entry_p_win(engine, trade_style, out_scenario_type)
    # graded −EV(2026-07-15): deep(구조적 garbage)만 hard 차단. 얕은 −EV 는 시나리오 통과 →
    # seq 단일 지점서 ev_soft_size_mult 로 열되 작게(3점 동일 SSOT, 이원화 회피).
    if is_deep_negative_ev(_entry_rr, p_win=p_win, cost_r=_entry_cost_r):
        return _blk("rr_poor")

    _c = carry or {}
    _st = str(out_scenario_type or ST_MEAN_REVERSION)
    # A-D1: StrategySpec 의견 소비 — min_rr·allowed scenario_types·manage 힌트
    _sid = _c.get("strategy_id")
    _opinion = resolve_strategy_opinion(_sid)
    if not strategy_opinion_allows_scenario_type(_opinion, _st):
        return _blk("strategy_scenario_type")
    if not strategy_opinion_min_rr_ok(_opinion, _entry_rr):
        return _blk("strategy_min_rr")
    _obs = observe_family_for_scenario_type(_st)
    # OWNER C2: strategy_id → builder family 화이트리스트 (1:1 계약)
    try:
        from trade.strategy.scenario.strategy_builder_map import builder_family_allowed
        if not builder_family_allowed(_sid, observe_family=_obs, scenario_type=_st):
            return _blk("strategy_builder_family")
    except Exception:  # noqa: BLE001 — 맵 실패 시 의견 게이트만 유지
        pass
    _cmode = default_confirm_mode_for_builder(
        scenario_type=_st, observe_family=_obs, entry_mode=_emode,
    )
    _mtp = ""
    _mtr = ""
    _smin_rr = None
    if _opinion:
        _mtp = str(_opinion.get("manage_tp_profile") or "")
        _mtr = str(_opinion.get("manage_trail_profile") or "")
        _smin_rr = _opinion.get("min_rr")
    # level-retest / MR: confirm_level 미설정(enter1 프록시는 retest 모드에서만 의미).
    # stop-entry(breakout_stop) 는 호출부에서 confirm_level·observe_family 덮어씀.
    # OWNER B1: 점 enter → EntryBand 합성 (대표값 enter1/enter2 유지)
    _band1_d = None
    _band2_d = None
    try:
        from trade.strategy.scenario.entry_band import bands_from_enters, plan_rr_at_full_fill
        from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
        _w1, _w2 = _bw
        _b1, _b2 = bands_from_enters(
            float(enter1),
            float(enter2) if enter2 is not None else None,
            float(structural_sl),
            side_l,
            atr=float(atr or 0.0),
            w1=float(_w1),
            w2=float(_w2),
            observe_family=_obs,
            scenario_type=_st,
        )
        _band1_d = _b1.as_dict() if _b1 else None
        _band2_d = _b2.as_dict() if _b2 else None
        # B3 관측: worst-case 풀스케일 RR (게이트는 기존 blended enter 점 유지 — 기록만)
        _plan_rr_worst = plan_rr_at_full_fill(
            _b1, _b2, float(structural_sl), float(tp), side_l,
            conservative=True, w1=float(_w1), w2=float(_w2),
            enter1=float(enter1),
            enter2=float(enter2) if enter2 is not None else None,
        )
        _plan_rr_worst_v = float(_plan_rr_worst) if _plan_rr_worst is not None else None
    except Exception:  # noqa: BLE001 — band 합성 실패해도 점 좌표 시나리오 유효
        _band1_d = None
        _band2_d = None
        _plan_rr_worst_v = None
    # OWNER C1: InvalidationSpec (price_stop = structural_sl)
    _inval_d = None
    try:
        from trade.strategy.scenario.invalidation import (
            build_invalidation_spec, KIND_STRUCTURAL_SWING, KIND_LEVEL_BREAK,
        )
        _ikind = KIND_LEVEL_BREAK if _obs in ("level_retest", "sweep") else KIND_STRUCTURAL_SWING
        _ispec = build_invalidation_spec(
            side=side_l,
            structural_sl=float(structural_sl),
            kind=_ikind,
            anchor=float(structural_sl),
            strategy_id=str(_c.get("strategy_id") or ""),
            reason=f"{_st or 'scenario'}:structural_sl",
        )
        _inval_d = _ispec.as_dict() if _ispec else None
    except Exception:  # noqa: BLE001
        _inval_d = None
    return ZoneScenario(
        symbol=str(getattr(snapshot, "symbol", "") or ""),
        side=side_l,
        engine=str(engine or ""),
        scenario_type=_st,
        enqueue_ts="",
        target_lo=float(target.lo),
        target_hi=float(target.hi),
        atr=atr,
        enter1=float(enter1),
        structural_sl=float(structural_sl),
        tp=float(tp),
        tp2=compute_tp2(float(tp), float(enter1), side_l),
        enter2=float(enter2) if enter2 is not None else None,
        density=density,
        room_sufficient=room_sufficient,
        room_fav_r=room_fav_r,
        trade_style=trade_style,
        decision_id=str(decision_id or ""),
        conviction=float(_c.get("conviction") or 0.0),
        entry_evidence=float(_c.get("entry_evidence") or 0.0),
        n_bases=int(_c.get("n_bases") or 0),
        analysis_score=int(_c.get("analysis_score") or 55),
        analysis_score_raw=int(_c.get("analysis_score_raw") or _c.get("analysis_score") or 55),
        regime_verdict=str(_c.get("regime_verdict") or ""),
        regime_block_reasons=list(_c.get("regime_block_reasons") or []),
        btc_thesis_aligned=_c.get("btc_thesis_aligned"),
        elig_verdict=str(_c.get("elig_verdict") or ""),
        elig_engine_net_r=_c.get("elig_engine_net_r"),
        elig_strength=float(_c.get("elig_strength") or 0.0),
        strategy_id=_c.get("strategy_id"),
        fire_mode=str(_c.get("fire_mode") or ""),
        manage_tp_profile=_mtp,
        manage_trail_profile=_mtr,
        strategy_min_rr=_smin_rr if _smin_rr is not None else None,
        consensus_size_mult=float(_c.get("consensus_size_mult") or 1.0),
        entry_mode=_emode,
        leg_policy=_lpol,
        confirm_mode=_cmode,
        exit_archetype=archetype_for_scenario_type(_st),
        observe_family=_obs,
        entry_band1=_band1_d,
        entry_band2=_band2_d,
        force_at_edge=True,
        wait_better_policy="soft",
        invalidation=_inval_d,
        plan_rr_at_full_fill_worst=_plan_rr_worst_v,
    )


def _build_sweep_reclaim(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    out_scenario_type: str = ST_SWEEP_RECLAIM_LONG,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """B5: SWEEP 관측·확장 전용 빌더 진입점.

    기하 = tight mean-reversion (broken/swept zone 직전 SL + single-leg) — 프로 스윕 무효화.
    별 함수로 분리한 이유: funnel/cohort 가 observe_family=sweep 으로 집계하고,
    이후 스윕 전용 확증(윅 회복·CVD 등)을 여기만 확장하면 MR deep 경로와 섞이지 않음.
    """
    if out_scenario_type not in (ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT):
        # side 로 라벨 보정 (호출 실수 방어)
        side_l = str(side or "").lower()
        out_scenario_type = (
            ST_SWEEP_RECLAIM_LONG if side_l == "long" else ST_SWEEP_RECLAIM_SHORT
        )
    return _build_meanreversion(
        snapshot, side, engine,
        decision_id=decision_id, trade_style=trade_style, carry=carry,
        sl_mode="tight", out_scenario_type=out_scenario_type,
        block_reason=block_reason, p_win=p_win,
    )


def _build_meanreversion(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    sl_mode: str = "deep",
    out_scenario_type: str = ST_MEAN_REVERSION,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """ENTRY_CORE_REBUILD B2 — TF-aware strength-graded S/R(sr_levels) 에서 진입 시나리오 좌표 산출.

    sl_mode='deep'(기본=MR byte-identical): SL=cross-TF 더깊은 zone floor, enter2=평단 leg.
    sl_mode='tight'(breakout-retest/sweep): SL=진입(broken) zone 바로 아래, enter2=동일 band 깊은 쪽
      (scale-in — single 폐기, 대표님 2026-07-15).
    out_scenario_type: ZoneScenario.scenario_type 라벨(기본 ""=MR). 라우팅/cohort 귀속용(행동 동일).

    구식 build_zone_map(전 TF 무차별 병합·단일 15m-ATR tol·micro-pivot·role-by-center)을 폐기하고
    **스타일 참조 TF(StyleSpec.sr_tfs)의** 단일 S/R 생산자(sr_levels)를 소비한다. scalp 진입이 1d/주월봉
    좌표를 받던 TF 미스매치(조기청산 뿌리) 치료. ZoneScenario 계약은 보존(하류 scenario_fire/queue/thesis 무변경).

    좌표(long; short 미러):
      target=nearest_support(style TF), opposite=nearest_resistance(style TF).
      enter1=target.hi, enter2=cross-TF 더깊은 지지.hi, structural_sl=floor_zone.lo − buf(floor zone TF ATR),
      tp=opposite.lo. 불변 structural_sl<enter1<tp (∧ enter2 면 sl<enter2<enter1).
    추가 가드(B2 설계 패널):
      · D1 straddle: target 이 현재가 관통 band(role='straddle')거나 target is opposite → None(즉발 추격 차단).
      · born_pct 불변: long enter1<mark / short enter1>mark 아니면 None — '되돌아옴 진입' 강제(끝물 FOMO 차단).
    산출 불가(zone 부재/좌표 무효/스타일 미상) 시 None(큐 오염 차단).
    """
    def _blk(tag: str):
        # #3 계측(2026-07-02): enqueue block 사유 out-param — 관측 전용, 좌표/게이트 로직 무영향
        if block_reason is not None:
            block_reason.append(tag)
        return None

    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return _blk("side_invalid")
    # S2 (2026-06-14 deep-review): 빈 engine = fire 시 regime_side polarity 판정 불가(eng='ZoneScenario'
    # → legacy 오분류) → 큐 오염 차단. 정상 producer 는 항상 채움(edge 가드). (counter-trend hard-veto 는
    # 방향 재설계 site2 에서 폐기 — polarity 는 이제 favorability 품질점수에만 영향.)
    if not str(engine or "").strip():
        return _blk("engine_empty")

    # D7 — trade_style → 참조 TF(StyleSpec.sr_tfs). normalize 미상은 explicit None(broad except 금지,
    #   좌표불변 버그 마스킹 회피). maybe_enqueue 의 try/except 가 defense-in-depth 로 추가 감쌈.
    from trade.entry.trade_style_policy import get_style_spec, normalize_style
    _style = normalize_style(trade_style)
    if _style is None:
        return _blk("style_unknown")
    sr_tfs = get_style_spec(_style).sr_tfs

    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return _blk("mark_invalid")
    srmap = build_sr_map(snapshot, tfs=sr_tfs)
    if srmap is None:
        return _blk("sr_map_missing")
    ssr = select_style_sr(srmap, sr_tfs, mark)
    target = ssr.nearest_support if side_l == "long" else ssr.nearest_resistance
    opposite = ssr.nearest_resistance if side_l == "long" else ssr.nearest_support
    if target is None or opposite is None:
        return _blk("no_target_zone")
    # D1 — straddle(현재가가 zone 내부) = '되돌아옴 대기' 전제 붕괴(즉발 추격). target is opposite(동일
    #   band) 도 동치. → 큐 미적재(fail-closed). opposite.role 단독 reject 는 불필요(enter1<tp 불변이 흡수).
    if target is opposite or getattr(target, "role", "") == "straddle":
        return _blk("straddle")

    # floor/ceil zone TF 의 ATR (구조 zone 스케일 반영 — 단일 15m ATR 폐기). 무효 시 target TF fallback.
    def _atr_of(tf: str) -> float:
        tl = srmap.by_tf.get(tf)
        a = float(tl.atr) if tl is not None else 0.0
        return a if (a > 0 and math.isfinite(a)) else 0.0

    if side_l == "long":
        enter1 = float(target.hi)
        if not (enter1 < mark):                # born_pct 불변: 진입이 현재가 아래(되돌아옴)
            return _blk("born_pct")
        if sl_mode == "tight":
            # tight SL = broken/swept zone 바로 아래. enter2 = 동일 band 깊은 쪽(lo)
            # → 1차=hi 터치, 2차=band 안 더 좋은 평단 (single 폐기).
            deeper_zone = None
            enter2 = float(target.lo)
            floor_zone = target
        else:
            # cross-TF 더깊은 지지 pool (단일 TF hi-desc 정렬이 합치면 깨지므로 max(key=hi) 재선택)
            sup_pool = [z for t in sr_tfs if t in srmap.by_tf for z in srmap.by_tf[t].supports]
            deeper = [z for z in sup_pool if z.hi < target.lo and getattr(z, "role", "") != "straddle"]
            deeper_zone = max(deeper, key=lambda z: z.hi) if deeper else None
            enter2 = float(deeper_zone.hi) if deeper_zone is not None else None
            floor_zone = deeper_zone if deeper_zone is not None else target
        atr = _atr_of(floor_zone.tf) or _atr_of(target.tf)
        if atr <= 0:
            return _blk("atr_invalid")
        # 프로 SL: 구조 무효화(floor zone.lo) − 노이즈 버퍼×ATR 만. style 배수로 키우지 않음
        # (style 폭 = sr_tfs 가 고른 구조 거리로 자연 발생). policy.scenario_sl_offset_atr SSOT.
        _sl_off = scenario_sl_offset_atr(_style) * atr
        structural_sl = float(floor_zone.lo) - _sl_off
        # tight enter2=target.lo 가 SL(target.lo−buf) 과 glue 붙을 수 있음 → assemble 이 fraction 재합성.
        # tp = enter1 위 *최근접* 구조(all_zones — fire refresh_fire_coords 와 동일 pool·기준). 구
        #   tp=opposite.lo(=select_style_sr.nearest_resistance, **mark 기준**)는 P0b center-라우팅으로
        #   enter1~mark 사이 중간 저항(enqueue 때 mark 아래라 support 로 라우팅돼 res 후보서 누락)을 건너뛰어
        #   tp 를 과대설정 → 가격이 enter1 로 하락하면 그 중간구조가 overhead 로 재출현 → fire tp_room_blocked
        #   (3129건, 진입0 근본). enter1 기준 통일로 enqueue tp ≡ fire overhead → systematic churn 소멸.
        #   thin-room 은 RR/room 게이트(아래)·fire thesis D2(현재가 RR)가 거름(tp 만 정합, 게이트는 불변).
        overhead = [float(z.lo) for t in sr_tfs if t in srmap.by_tf
                    for z in (tuple(srmap.by_tf[t].supports) + tuple(srmap.by_tf[t].resistances))
                    if float(z.lo) > enter1]
        tp = min(overhead) if overhead else float(opposite.lo)   # opposite.lo>mark>enter1 ∴ 항상 non-empty(가드)
    else:  # short (미러)
        enter1 = float(target.lo)
        if not (enter1 > mark):                # born_pct 불변(미러)
            return _blk("born_pct")
        if sl_mode == "tight":
            deeper_zone = None
            enter2 = float(target.hi)   # 숏 2차 = band 위쪽(더 유리한 숏 평단)
            ceil_zone = target
        else:
            res_pool = [z for t in sr_tfs if t in srmap.by_tf for z in srmap.by_tf[t].resistances]
            deeper = [z for z in res_pool if z.lo > target.hi and getattr(z, "role", "") != "straddle"]
            deeper_zone = min(deeper, key=lambda z: z.lo) if deeper else None
            enter2 = float(deeper_zone.lo) if deeper_zone is not None else None
            ceil_zone = deeper_zone if deeper_zone is not None else target
        atr = _atr_of(ceil_zone.tf) or _atr_of(target.tf)
        if atr <= 0:
            return _blk("atr_invalid")
        _sl_off = scenario_sl_offset_atr(_style) * atr
        structural_sl = float(ceil_zone.hi) + _sl_off
        # tp = enter1 아래 *최근접* 구조(미러 — fire underfoot 와 동일 pool·기준). 구 tp=opposite.hi(mark
        #   기준 nearest_support)의 center-라우팅 과대설정 → fire tp_room_blocked 동일근본. enter1 기준 통일.
        underfoot = [float(z.hi) for t in sr_tfs if t in srmap.by_tf
                     for z in (tuple(srmap.by_tf[t].supports) + tuple(srmap.by_tf[t].resistances))
                     if float(z.hi) < enter1]
        tp = max(underfoot) if underfoot else float(opposite.hi)   # opposite.hi<mark<enter1 ∴ 항상 non-empty
    # density = target band 의 family_density(GradedZone 엔 .density 없음 — 명시 매핑, cohort 강도신호 보존).
    density = int(getattr(target, "family_density", 0) or 0)

    # 불변 검증 (좌표 무효 → None, 큐 오염 차단)
    coords = [enter1, structural_sl, tp]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in coords):
        return _blk("coords_invalid")
    if side_l == "long":
        if not (structural_sl < enter1 < tp):
            return _blk("coord_invariant")
        if enter2 is not None and not (structural_sl < enter2 < enter1):
            return _blk("coord_invariant_leg2")  # enter2 는 enter1 과 SL 사이(평단·SL 너머 금지)
    else:
        if not (tp < enter1 < structural_sl):
            return _blk("coord_invariant")
        if enter2 is not None and not (enter1 < enter2 < structural_sl):
            return _blk("coord_invariant_leg2")

    # min SL: 노이즈 플로어(너무 타이트 거부). max risk: style 한도 초과 시 SL 조임 없이 스킵(프로).
    # B-SW: enter1−sl 는 style scale(swing↑ reject). enter2 glue 는 base floor only —
    # style scale 을 glue 에 쓰면 swing 정상 2-leg 가 single 로 과다 drop(잔여 근본).
    _min_dist = scenario_min_sl_distance(float(enter1), _style)
    if abs(float(enter1) - float(structural_sl)) < _min_dist:
        return _blk("min_sl_distance")
    if enter2 is not None and abs(float(enter2) - float(structural_sl)) < scenario_enter2_glue_floor(
            float(enter1)):
        # single 강등 금지 — assemble 이 fraction 재합성 (enter2=None 으로 넘김)
        enter2 = None
    if scenario_risk_distance_too_wide(float(enter1), float(structural_sl), _style):
        return _blk("sl_too_wide")


    # room+EV 게이트 + ZoneScenario 생성 = 공유 assembly(MR·breakout). MR=room 게이트 적용(byte-identical).
    # leg_policy 항상 scale_in (assemble SSOT; single 폐기).
    return _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=enter2,
        side_l=side_l, ssr=ssr, target=target, atr=atr, density=density,
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=True,
        sl_mode=sl_mode, leg_policy="scale_in")


def build_ownlevel_scenario(signal, snapshot, *, block_reason=None, p_win=None):
    """라이브 유일 도면 빌더 — 엔진 자기좌표 → ScenarioPlan(ZoneScenario 컨테이너).

    2026-07-16: zone S/R 강제귀속 funnel **폐기**. 라이브 enqueue 는 이 함수만 사용
    (``maybe_enqueue_scenario``). **엔진이 감지한 자기 좌표**(TradeSignal entry/SL/TP1)를
    진입 도면으로. fire 는 queue watcher 확증 후. 순수 빌더 — 발주 0. EV deep-negative 컷만.

    ⚠️ signal.stop_loss 가 k×ATR 엔진이면 구조SL 개선은 엔진측 병행(본 빌더는 신호 SL 존중).
    """
    def _blk(tag):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    try:
        side_l = str(getattr(signal, "side", "") or "").lower()
        enter1 = float(signal.entry_price)
        sl = float(signal.stop_loss)
        tp = float(signal.take_profit_1)
    except (TypeError, ValueError, AttributeError):
        return _blk("ownlevel_bad_signal")
    if side_l not in ("long", "short"):
        return _blk("side_invalid")
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in (enter1, sl, tp)):
        return _blk("coords_invalid")
    if side_l == "long":
        if not (sl < enter1 < tp):
            return _blk("coord_invariant")
    else:
        if not (tp < enter1 < sl):
            return _blk("coord_invariant")

    # EV 게이트 (room off — zone-geometry 전용). 신호 자기좌표 RR 로 -EV 컷(is_negative_ev SSOT).
    from trade.entry.entry_quality_score import compute_rr, cost_r_from_geometry, is_deep_negative_ev
    from trade.strategy.scenario.policy import resolve_scenario_trade_style
    ts = resolve_scenario_trade_style(
        trade_style=getattr(signal, "trade_style", None),
        signal=signal,
        strategy_id=getattr(signal, "strategy_id", None),
    )
    if ts is None:
        return _blk("style_unknown")
    eng = str(getattr(signal, "engine_name", "") or getattr(signal, "source_engine", "")
              or getattr(signal, "signal", "") or "")
    rr = compute_rr(enter1, sl, tp, side_l)
    cost_r = cost_r_from_geometry(enter1, sl, ts, side_l)
    _pw = p_win
    if _pw is None:
        from trade.entry.win_prior import resolve_entry_p_win
        _pw = resolve_entry_p_win(eng, ts, ST_OWN_LEVEL)   # own_level=비추세 아키타입 → engine 기반(불변)
    # graded −EV(2026-07-15): deep 만 hard, 얕은 −EV 통과(seq soft open). 위 site 와 동일 SSOT.
    if is_deep_negative_ev(rr, p_win=_pw, cost_r=cost_r):
        return _blk("rr_poor")

    _tp2 = (float(signal.take_profit_2) if getattr(signal, "take_profit_2", None) is not None
            else compute_tp2(tp, enter1, side_l))
    _own_obs = observe_family_for_scenario_type(ST_OWN_LEVEL)
    # single 폐기: own_level 도 1·2차 scale_in (enter1↔SL fraction 합성)
    from trade.strategy.scenario.policy import scenario_synthesize_enter2
    _e2 = scenario_synthesize_enter2(enter1, sl, side_l)
    _atr_own = float(getattr(snapshot, "atr", 0.0) or 0.0)
    # OWNER B1/C1: ownlevel 도 band + invalidation (assemble 경로 외 누락 금지)
    _band1_own = _band2_own = _inval_own = None
    _rr_w_own = None
    try:
        from trade.strategy.scenario.entry_band import bands_from_enters, plan_rr_at_full_fill
        from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
        from trade.strategy.scenario.invalidation import (
            build_invalidation_spec, KIND_OWN_LEVEL,
        )
        _w1, _w2 = _bw
        _b1, _b2 = bands_from_enters(
            enter1, _e2, sl, side_l, atr=_atr_own,
            w1=float(_w1), w2=float(_w2),
            observe_family=_own_obs, scenario_type=ST_OWN_LEVEL,
        )
        _band1_own = _b1.as_dict() if _b1 else None
        _band2_own = _b2.as_dict() if _b2 else None
        _rr_w_own = plan_rr_at_full_fill(
            _b1, _b2, sl, tp, side_l, conservative=True,
            w1=float(_w1), w2=float(_w2), enter1=enter1, enter2=_e2,
        )
        _ispec = build_invalidation_spec(
            side=side_l, structural_sl=sl, kind=KIND_OWN_LEVEL, anchor=sl,
            strategy_id=str(getattr(signal, "strategy_id", "") or ""),
            reason="own_level:structural_sl",
        )
        _inval_own = _ispec.as_dict() if _ispec else None
    except Exception:  # noqa: BLE001
        pass
    return ZoneScenario(
        symbol=str(getattr(signal, "symbol", "") or ""),
        side=side_l,
        engine=eng,
        scenario_type=ST_OWN_LEVEL,
        enqueue_ts="",
        target_lo=(min(enter1, sl) if side_l == "long" else enter1),   # metadata(엔트리존 근사)
        target_hi=(enter1 if side_l == "long" else max(enter1, sl)),
        atr=_atr_own,
        enter1=enter1,
        structural_sl=sl,
        tp=tp,
        tp2=_tp2,
        enter2=_e2,
        density=0,
        trade_style=ts,
        decision_id=str(getattr(signal, "decision_id", "") or ""),
        strategy_id=getattr(signal, "strategy_id", None),
        # 확증 레벨 = 엔진 own_level(실 broken level). None=enter1 프록시(confirm.resolve, 미검증).
        confirm_level=(float(signal.own_level)
                       if getattr(signal, "own_level", None) is not None else None),
        entry_mode="market",
        leg_policy="scale_in",
        confirm_mode=default_confirm_mode_for_builder(
            scenario_type=ST_OWN_LEVEL, observe_family=_own_obs, entry_mode="market",
        ),
        exit_archetype=archetype_for_scenario_type(ST_OWN_LEVEL),
        observe_family=_own_obs,
        entry_band1=_band1_own,
        entry_band2=_band2_own,
        force_at_edge=True,
        wait_better_policy="soft",
        invalidation=_inval_own,
        plan_rr_at_full_fill_worst=float(_rr_w_own) if _rr_w_own is not None else None,
    )


def _archetype_breakout_enabled() -> bool:
    """BREAKOUT archetype builder(`_build_breakout`) on/off. **default ON (2026-07-15, 페이퍼 학습).**

    대표님 판정: 불완전 오프라인 백테(차등 사이징·전체 동적관리 미모델)로 on/off 결정 금지 —
    페이퍼(실거래 차단, 진짜 돈 0)에서 **실제로 돌려서** 실 사이징·관리·불타기 붙은 거동을 관측·튜닝·발전.
    오프라인은 총체적 계산오류 스크리닝 + 진입 primitive 선택까지만(phantom-fill 통찰 = chase 진입가 나쁨
    → 그래서 **2-leg: leg1=돌파 + leg2=res.lo 지지선 retest** 로 좋은 평단 확보 배선, 대표님 설계 2026-07-15).
    swing-only 게이트·엔진 화이트리스트(_BREAKOUT_RETEST_ENGINES)·confirm 배선 유효. funnel/shadow 로그로
    실 net-R 수집→튜닝. 롤백=CRYPTO_ARCHETYPE_BREAKOUT_ENABLED=0. (구 오프라인 −EV 판정은 실시스템 미반영이라 보류.)
    """
    return os.getenv("CRYPTO_ARCHETYPE_BREAKOUT_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "")


def _is_level_retest_scenario_type(scenario_type: Optional[str]) -> bool:
    st = str(scenario_type or "").strip()
    return st in (ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT)


def _apply_breakout_retest_confirm(
    scn: Optional[ZoneScenario],
    scenario_type: Optional[str],
) -> Optional[ZoneScenario]:
    """A-C2: level-retest 도면에 retest_reclaim 확증 계약을 심는다.

    기하(enter/SL/TP)는 tight MR 재사용 — 돌파 후 깨진 레벨이 support/resistance 로 재분류된
    nearest band retest. 차이는 **무장 조건**:
      · zone_touch(mark 터치) 금지
      · candle retest_reclaim(confirm_level=enter1) 필수
    confirm_mode · observe_family=level_retest. leg_policy/enter2 는 assemble scale_in 유지
    (single wipe 금지 — 대표님 2026-07-15).
    path OFF 또는 비-level_retest 타입 → scn 그대로.
    """
    from trade.strategy.scenario.confirm import breakout_retest_path_enabled

    if scn is None or not breakout_retest_path_enabled():
        return scn
    if not _is_level_retest_scenario_type(scenario_type or scn.scenario_type):
        return scn
    scn.confirm_mode = CONFIRM_RETEST_RECLAIM
    scn.confirm_level = float(scn.enter1)
    scn.entry_mode = scn.entry_mode or "limit"
    # scale_in 유지 — enter2 없으면 합성
    if scn.enter2 is None:
        from trade.strategy.scenario.policy import scenario_synthesize_enter2
        scn.enter2 = scenario_synthesize_enter2(
            float(scn.enter1), float(scn.structural_sl), scn.side,
        )
    scn.leg_policy = "scale_in"
    # level_retest 관측 축 고정 (raw breakout_stop 과 분리)
    if scn.observe_family == OBS_FAMILY_BREAKOUT_STOP or not scn.observe_family:
        scn.observe_family = OBS_FAMILY_LEVEL_RETEST
    return scn


def is_raw_breakout_default_off() -> bool:
    """Pin helper: breakout archetype flag OFF 여부 (테스트·docs).
    2026-07-15: default 는 이제 **ON**(swing 확증돌파 +EV) → 미설정 시 False. =0 명시 시 True."""
    return not _archetype_breakout_enabled()


def _build_breakout(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    out_scenario_type: str = ST_BREAKOUT_RETEST_LONG,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """BREAKOUT archetype(long): stop-entry above broken resistance — retest zone 불필요.

    SCENARIO_ARCHETYPE_REDESIGN §2-A. MR-retest 는 nearest_support(hi<mark) 필수 → 강추세엔 부재
    (no_target_zone 69% 병목). breakout 은 **nearest_resistance(lo>mark, 돌파 대상) 앵커** → support 불필요.
    좌표: enter1=res.hi(stop-entry)·SL=res.lo−buf×width_mult×atr(holistic style-SL)·TP=enter1+range height
    (measured move)·single-leg. born_pct 미적용(enter1=res.hi>mark 정상 = stop-entry). RR 정합(SL·TP 둘 다
    range 스케일 → 넓은 SL 이 RR 안 깸, slice1 고립 SL 실패 회피). room 게이트 skip(MR-geometry 전용 —
    apply_room_gate=False, EV/min_sl/coord 만). res None/height≤0/short → MR 폴백(fail-safe, 현행 이상 악화 0).
    short breakout(breakdown)=mirror 후속 슬라이스.
    """
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    def _mr_fallback():
        return _build_meanreversion(
            snapshot, side, engine, decision_id=decision_id, trade_style=trade_style,
            carry=carry, out_scenario_type=ST_MEAN_REVERSION,
            block_reason=block_reason, p_win=p_win)

    side_l = str(side or "").lower()
    if side_l != "long" or not str(engine or "").strip():
        return _mr_fallback()                       # short=mirror 후속 · 빈 engine=현행 처리
    from trade.entry.trade_style_policy import get_style_spec, normalize_style
    _style = normalize_style(trade_style)
    if _style is None:
        return _blk("style_unknown")
    sr_tfs = get_style_spec(_style).sr_tfs
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return _blk("mark_invalid")
    srmap = build_sr_map(snapshot, tfs=sr_tfs)
    if srmap is None:
        return _blk("sr_map_missing")
    ssr = select_style_sr(srmap, sr_tfs, mark)
    res = ssr.nearest_resistance
    if res is None:
        return _mr_fallback()                       # 돌파할 저항 부재 → MR 폴백(fail-safe)

    def _atr_of(tf: str) -> float:
        tl = srmap.by_tf.get(tf)
        a = float(tl.atr) if tl is not None else 0.0
        return a if (a > 0 and math.isfinite(a)) else 0.0

    atr = _atr_of(res.tf)
    if atr <= 0:
        return _blk("atr_invalid")
    enter1 = float(res.hi)                                        # stop-entry: 저항 band 상단 확정돌파
    # 프로 SL: 돌파 레벨 무효화(res.lo) − 노이즈 버퍼×ATR (style 배수 없음, MR 과 동일 SSOT)
    structural_sl = float(res.lo) - scenario_sl_offset_atr(_style) * atr
    sup = ssr.nearest_support
    height = (float(res.hi) - float(sup.hi)) if sup is not None else (float(res.hi) - float(res.lo))
    if height <= 0:
        return _mr_fallback()                       # 무효 range → MR 폴백
    tp = enter1 + height                                          # measured move(range height 투영)
    density = int(getattr(res, "family_density", 0) or 0)

    # coord 불변식(long): structural_sl < enter1 < tp. min / max-risk 가드.
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0
               for x in (enter1, structural_sl, tp)):
        return _blk("coords_invalid")
    if not (structural_sl < enter1 < tp):
        return _blk("coord_invariant")
    if abs(enter1 - structural_sl) < scenario_min_sl_distance(enter1, _style):
        return _blk("min_sl_distance")
    if scenario_risk_distance_too_wide(enter1, structural_sl, _style):
        return _blk("sl_too_wide")

    # ⭐대표님 설계(2026-07-15): 2-leg 돌파 — leg1=res.hi 돌파(runaway 안 놓침) + leg2=res.lo
    #   "지지선(깨진 저항=지지) retest" scale-in(되돌림 오면 좋은 평단). MR enter1/enter2 큐 machinery
    #   재사용. 페이퍼로 켜서 실 사이징·관리·불타기 붙은 진짜 거동 학습·튜닝(오프라인이 판정 못 하는 부분).
    #   res.lo > structural_sl(=res.lo−buf) 이므로 coord 정합. 되돌림 안 오면 leg1 단독(현행과 동일).
    enter2 = float(res.lo)
    scn = _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=enter2,
        side_l=side_l, ssr=ssr, target=res, atr=atr, density=density,
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=False,
        sl_mode="tight", leg_policy="scale_in")
    if scn is not None:
        # stop-entry breakout: 관측 축 분리(B5) + Phase C 확증 필수(raw fire 금지)
        scn.observe_family = OBS_FAMILY_BREAKOUT_STOP
        scn.confirm_mode = default_confirm_mode_for_builder(
            scenario_type=str(out_scenario_type or ""),
            observe_family=OBS_FAMILY_BREAKOUT_STOP,
            entry_mode="stop",
        )
        scn.confirm_level = float(enter1)  # broken resistance hi = reclaim 기준
        scn.entry_mode = "stop"
    return scn


# ── SCENARIO_ARCHETYPE_REDESIGN §9: TREND-CONTINUATION (side-symmetric, 2026-07-15) ──
# 강추세 no_target_zone(67%) 근본 = MR 이 *정적* S/R zone 을 앵커로 요구 → 강추세엔 부재. continuation 은
# **동적 EMA**(항상 존재)를 앵커로 → born_pct 형태(long enter1<mark)는 유지하되 zone 부재 우회. 파라미터는
# 전부 [실무통설] prior(0-A: env 노출·shrinkage 대상, 직관 하드코딩 아님). style별 진입 TF = 눌림 좌표 스케일.
_CONTINUATION_ENTRY_TF = {"scalp": "5m", "day": "15m", "swing": "4h"}


def _archetype_continuation_enabled() -> bool:
    """§9 continuation archetype on/off. **default OFF** — 오프라인(불변식·크래시·계산오류) 검증 +
    2-lens REFUTE 후 페이퍼 ON([[feedback_run_on_paper_not_kill_on_offline]]). 롤백=미설정/=0."""
    return os.getenv("CRYPTO_ARCHETYPE_CONTINUATION_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def _continuation_ema_periods() -> Tuple[int, int]:
    """(fast, slow) EMA 주기. prior 20/50(MA 정배열 표준). slow>fast>0 아니면 폴백."""
    try:
        f = int(float(os.getenv("CRYPTO_CONTINUATION_EMA_FAST", "20") or 20))
        s = int(float(os.getenv("CRYPTO_CONTINUATION_EMA_SLOW", "50") or 50))
    except (TypeError, ValueError):
        return 20, 50
    return (f, s) if (f > 0 and s > f) else (20, 50)


def _continuation_adx_min() -> float:
    """강추세 판정 ADX 하한. prior 25(Wilder canonical). ≤0 폴백 25."""
    try:
        v = float(os.getenv("CRYPTO_CONTINUATION_ADX_MIN", "25") or 25)
        return v if v > 0 else 25.0
    except (TypeError, ValueError):
        return 25.0


def _continuation_max_retrace() -> float:
    """되돌림 깊이 캡(>이면 continuation 무효→reversal 재분류). prior 0.618(golden). (0,1) 밖 폴백."""
    try:
        v = float(os.getenv("CRYPTO_CONTINUATION_MAX_RETRACE", "0.618") or 0.618)
        return v if 0.0 < v < 1.0 else 0.618
    except (TypeError, ValueError):
        return 0.618


def _continuation_min_retrace() -> float:
    """최소 되돌림 floor(<이면 얕은 눌림 → measured-move RR<1 → 거부, quant S2). prior 0.236(fib 얕음).
    [0,1) 밖 폴백. RR ≈ 1/((1−r)+off/impulse) 이므로 r floor 가 RR 하한을 만든다(비대칭 보장)."""
    try:
        v = float(os.getenv("CRYPTO_CONTINUATION_MIN_RETRACE", "0.236") or 0.236)
        return v if 0.0 <= v < 1.0 else 0.236
    except (TypeError, ValueError):
        return 0.236


def _continuation_lookback() -> int:
    """impulse(직전 추세폭)·swing 극점 산출 lookback 봉수. prior 30. <5 폴백 30."""
    try:
        v = int(float(os.getenv("CRYPTO_CONTINUATION_LOOKBACK", "30") or 30))
        return v if v >= 5 else 30
    except (TypeError, ValueError):
        return 30


def continuation_trend_gate(snapshot, side_l: str) -> bool:
    """§9 게이트: 강한 추세 + 미소진 + 방향정렬 → continuation 라우팅 여부. snapshot.trend_phase 소비.

    long : phase=markup ∧ direction=up ∧ ¬is_exhaustion ∧ adx>임계
    short: phase∈{markdown_early, markdown_mid} ∧ direction=down ∧ ¬is_exhaustion ∧ adx>임계
    trend_phase None(관측 결손)·소진·저ADX·방향 미정렬 → False(MR 폴백). 순수 read-only."""
    tp = getattr(snapshot, "trend_phase", None)
    if tp is None or getattr(tp, "is_exhaustion", False):
        return False
    adx = getattr(tp, "adx", None)
    try:
        if adx is None or float(adx) <= _continuation_adx_min():
            return False
    except (TypeError, ValueError):
        return False
    from trade.observe.regime.trend_phase import (
        PHASE_MARKUP, PHASE_MARKDOWN_EARLY, PHASE_MARKDOWN_MID,
    )
    phase = str(getattr(tp, "phase", "") or "")
    direction = str(getattr(tp, "direction", "") or "")
    if side_l == "long":
        return phase == PHASE_MARKUP and direction == "up"
    if side_l == "short":
        return phase in (PHASE_MARKDOWN_EARLY, PHASE_MARKDOWN_MID) and direction == "down"
    return False


def _build_continuation(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    out_scenario_type: str = ST_TREND_CONTINUATION_LONG,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """§9: 강추세 continuation 진입 — 동적 EMA 앵커(정적 S/R zone 불요 → no_target_zone 우회). side-symmetric.

    좌표(long; short 미러):
      enter1 = EMA(fast)  — 얕은 눌림(동적 지지)으로의 되돌림 대기. 요구 enter1<mark(markup 정배열=자연 성립).
      enter2 = EMA(slow)  — 더 깊은 되돌림(2-leg 평단). structural_sl = min(swing_low, EMA_slow) − off×ATR.
      tp     = enter1 + impulse(직전 lookback high−low = measured move 투영).
    거짓 continuation 배제: 되돌림 깊이 >max_retrace(0.618) → pullback_too_deep(reversal 재분류).
    불변식·room·EV = _assemble_scenario 공유(apply_room_gate=False — MR-geometry 아님). confirm=retest_reclaim
    (confirm_level=EMA_fast, "EMA 눌림 후 추세방향 종가 복귀"=확인봉). 산출 불가 → None(디스패처가 MR 폴백)."""
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return _blk("side_invalid")
    if not str(engine or "").strip():
        return _blk("engine_empty")
    from trade.entry.trade_style_policy import get_style_spec, normalize_style
    from trade.observe.analysis.technical import ema_series
    _style = normalize_style(trade_style)
    if _style is None:
        return _blk("style_unknown")
    entry_tf = _CONTINUATION_ENTRY_TF.get(_style)
    if entry_tf is None:
        return _blk("style_unknown")
    candles = list(getattr(snapshot, f"candles_{entry_tf}", ()) or ())
    f_per, s_per = _continuation_ema_periods()
    if len(candles) < s_per:
        return _blk("continuation_insufficient_candles")
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return _blk("mark_invalid")
    try:
        closes = [float(getattr(c, "close", 0.0) or 0.0) for c in candles]
    except (TypeError, ValueError):
        return _blk("continuation_bad_candles")
    ema_f_s = ema_series(closes, f_per)
    ema_s_s = ema_series(closes, s_per)
    if not ema_f_s or not ema_s_s:
        return _blk("continuation_ema_unavailable")
    ema_f = float(ema_f_s[-1])
    ema_s = float(ema_s_s[-1])

    # ATR = entry_tf 구조 스케일 (build_sr_map 재사용 — entry_tf ∈ style.sr_tfs 항상 성립)
    srmap = build_sr_map(snapshot, tfs=get_style_spec(_style).sr_tfs)
    atr = 0.0
    if srmap is not None:
        tl = srmap.by_tf.get(entry_tf)
        _a = float(tl.atr) if tl is not None else 0.0
        atr = _a if (_a > 0 and math.isfinite(_a)) else 0.0
    if atr <= 0:
        return _blk("atr_invalid")

    lb = _continuation_lookback()
    window = candles[-lb:] if len(candles) >= lb else candles
    try:
        swing_low = min(float(getattr(c, "low", 0.0) or 0.0) for c in window)
        swing_high = max(float(getattr(c, "high", 0.0) or 0.0) for c in window)
    except (TypeError, ValueError):
        return _blk("continuation_bad_candles")
    impulse = swing_high - swing_low
    if not (impulse > 0 and math.isfinite(impulse)):
        return _blk("continuation_no_impulse")
    max_retr = _continuation_max_retrace()
    min_retr = _continuation_min_retrace()
    _off = scenario_sl_offset_atr(_style) * atr

    enter1 = ema_f
    enter2 = ema_s
    if side_l == "long":
        if not (enter1 < mark):        # 눌림 대기: EMA 가 mark 아래(정배열) — 되돌림으로 체결
            return _blk("continuation_not_pullback")
        # 깊이 = *진입가(EMA 앵커)* 기준 되돌림(진입 시점 확정값, mark 기준 아님 — mark 기준은 깊은
        # 되돌림서 not_pullback 이 먼저 걸려 dead). >max=소진(reversal 재분류) / <min=얕음(measured-move
        # RR<1, quant S2 — 비대칭 미보장 차단). 둘 사이만 진입 자격.
        _r = (swing_high - enter1) / impulse
        if _r > max_retr:
            return _blk("pullback_too_deep")
        if _r < min_retr:
            return _blk("pullback_too_shallow")
        structural_sl = min(swing_low, ema_s) - _off
        tp = enter1 + impulse
    else:  # short 미러
        if not (enter1 > mark):
            return _blk("continuation_not_pullback")
        _r = (enter1 - swing_low) / impulse
        if _r > max_retr:
            return _blk("pullback_too_deep")
        if _r < min_retr:
            return _blk("pullback_too_shallow")
        structural_sl = max(swing_high, ema_s) + _off
        tp = enter1 - impulse

    # 불변식(양쪽 복제 — breakout long-only 비대칭 상속 금지)
    coords = [enter1, enter2, structural_sl, tp]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in coords):
        return _blk("coords_invalid")
    if side_l == "long":
        if not (structural_sl < enter1 < tp):
            return _blk("coord_invariant")
        if not (structural_sl < enter2 < enter1):
            return _blk("coord_invariant_leg2")
    else:
        if not (tp < enter1 < structural_sl):
            return _blk("coord_invariant")
        if not (enter1 < enter2 < structural_sl):
            return _blk("coord_invariant_leg2")
    if abs(enter1 - structural_sl) < scenario_min_sl_distance(enter1, _style):
        return _blk("min_sl_distance")
    # enter2 glue-floor (MR 정합, quant S2): leg2(EMA50)가 SL 에 붙으면(strong markup 서 swing_low>EMA50 →
    #   sl=EMA50−off, enter2=EMA50 → 간격 off 뿐) 체결 즉시 SL → single-leg 로 강등(leg2 좌표 제거).
    if enter2 is not None and abs(enter2 - structural_sl) < scenario_enter2_glue_floor(enter1):
        enter2 = None
    if scenario_risk_distance_too_wide(enter1, structural_sl, _style):
        return _blk("sl_too_wide")

    # target = 진입존 근사 metadata(zone 없음 — enter1/enter2 span). room 게이트 off라 ssr 미사용(fail-soft).
    # ⚠️ glue 로 enter2=None 가능 → None-safe span(단일 좌표면 lo=hi=enter1).
    _pts = [x for x in (enter1, enter2) if x is not None]
    _target = SimpleNamespace(lo=min(_pts), hi=max(_pts))
    scn = _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=enter2,
        side_l=side_l, ssr=None, target=_target, atr=atr,
        density=int(getattr(snapshot, "density", 0) or 0),
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=False,
        sl_mode="deep", leg_policy="scale_in")   # deep = enter2(EMA50 평단) 보존(tight 는 single 강제)
    if scn is not None:
        scn.observe_family = OBS_FAMILY_TREND_CONTINUATION
        scn.confirm_mode = CONFIRM_RETEST_RECLAIM
        scn.confirm_level = float(enter1)   # EMA 동적 지지 = 눌림 확증 레벨
        scn.entry_mode = "limit"
    return scn


# ── TRADING_STRATEGY_SYSTEM_DESIGN §10: IMPULSE (구조없는 모멘텀/변동성 확장, side-symmetric 2026-07-15) ──
# 근거 = 이중트랙 조사(외부 momentum-entry 통설 + 내부 누수맵). 돌파(구조레벨 retest)와 구별(§2): 임펄스는
# 구조 레벨 없이 RVOL 확장으로 즉발 → MR 폴백 no_target_zone 되는 마지막 누수. 핵심 설계(연구 반영):
#   · **RVOL 밴드**(2.0~5.0): 하한=진짜 임펄스, 상한 cap=climax(소진)봉 배제(one-sided floor 금지).
#   · **소진 필터(#1)**: trend_phase.is_exhaustion + rejection wick — 즉반전 climax 진입 차단.
#   · **tight stop**(확장-leg base=짧은 lookback) + **measured-move TP**(전체 swing 투영) → chase 임에도 RR↑.
#   · **shallow-pullback limit** 진입(market chase 금지 — 단일 주문경로 유지, resting+confirm 모델 정합).
#   · single-leg v1(pyramid average-UP add 는 관리층 §9/S6 — 여기서 dormant 금지).
# 파라미터 전부 [실무통설] prior(0-A: env 노출·shrinkage 대상, 직관 하드코딩 아님).
_IMPULSE_ENTRY_TF = {"scalp": "5m", "day": "15m", "swing": "4h"}


def _archetype_impulse_enabled() -> bool:
    """§10 impulse archetype on/off. **default OFF** — 오프라인(불변식·크래시·계산오류) 검증 +
    2-lens REFUTE 후 페이퍼 ON([[feedback_run_on_paper_not_kill_on_offline]]). 롤백=미설정/=0."""
    return os.getenv("CRYPTO_ARCHETYPE_IMPULSE_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def _impulse_short_enabled() -> bool:
    """§10 short 임펄스 게이트. **페이퍼는 ON**(`.env`=1) — continuation/vpvr 숏이 잠금 없이 라이브인 것과
    동일 규율. 숏-EV lock 을 페이퍼에 적용하면 catch-22(숏 미실행→데이터 0→영원히 미입증)라, 페이퍼서
    실행해 OBS_FAMILY_IMPULSE cohort 로 실측 net-R 을 쌓아 입증([[feedback_run_on_paper_not_kill_on_offline]]).
    코드 default 만 OFF(실계좌 전환 시 재검토 지점 — 실거래 보수). 롤백=.env 제거/=0."""
    return os.getenv("CRYPTO_IMPULSE_SHORT_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def _is_impulse_engine(engine: str) -> bool:
    """§10: 임펄스-thesis 엔진 판정 — **thesis SSOT 유도**(frozenset 하드카피 이원화 회피, researcher S2).
    BREAKOUT thesis ∧ 구조레벨 큐레이션(retest/breakdown) 미포함 = 모멘텀-임펄스(구조 retest 부적합):
    MomentumBurst·Scalp1m·VolatilityContraction·LiquidityGap·FundingFlow·CrowdedSqueeze·Day5m·
    TrendInitiation 등. 미등록 → UNKNOWN thesis → False(조용한 오분류 차단, 0-A)."""
    e = str(engine or "").strip()
    if not e:
        return False
    try:
        from trade.entry.thesis_type import ThesisType, resolve_thesis_type
    except Exception:  # noqa: BLE001 — import 실패=보수적 False(MR 폴백, fail-safe)
        return False
    if resolve_thesis_type(e) != ThesisType.BREAKOUT:
        return False
    return e not in _BREAKOUT_RETEST_ENGINES and e not in _BREAKDOWN_SHORT_ENGINES


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    """env float with (lo,hi] 범위 폴백(범위 밖=default). 0-A: 직관 하드코딩 회피·shrinkage 자리."""
    try:
        v = float(os.getenv(name, str(default)) or default)
        return v if (lo < v <= hi) else default
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int, lo: int) -> int:
    try:
        v = int(float(os.getenv(name, str(default)) or default))
        return v if v >= lo else default
    except (TypeError, ValueError):
        return default


def _build_impulse(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    out_scenario_type: str = ST_IMPULSE_LONG,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """§10: 모멘텀-임펄스 진입 — 구조레벨 없이 RVOL 확장으로 발화, tight-stop + measured-move. side-symmetric.

    좌표(long; short 미러):
      structural_sl = origin_low(확장-leg base, 짧은 lookback) − off×ATR   (tight — chase RR 보정)
      enter1        = mark − shallow×ATR                                   (shallow 눌림 limit — chase 금지)
      tp            = enter1 + impulse_proj(전체 swing 투영 = measured move)
    자격 필터(연구): RVOL∈[min,climax_cap] · ¬is_exhaustion · rejection-wick ≤ cap · RR ≥ min_rr.
    부적격/좌표불가 → None(디스패처 MR 폴백, fail-safe). single-leg(pyramid add=관리층). confirm=retest_reclaim."""
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return _blk("side_invalid")
    if side_l == "short" and not _impulse_short_enabled():
        return _blk("impulse_short_locked")   # G6: short-EV 미검증 lock(§11·§13) — MR 폴백
    if not str(engine or "").strip():
        return _blk("engine_empty")
    from trade.entry.trade_style_policy import get_style_spec, normalize_style
    _style = normalize_style(trade_style)
    if _style is None:
        return _blk("style_unknown")
    entry_tf = _IMPULSE_ENTRY_TF.get(_style)
    if entry_tf is None:
        return _blk("style_unknown")
    candles = list(getattr(snapshot, f"candles_{entry_tf}", ()) or ())
    rvol_lb = _env_int("CRYPTO_IMPULSE_RVOL_LOOKBACK", 20, 5)
    proj_lb = _env_int("CRYPTO_IMPULSE_PROJ_LOOKBACK", 30, 5)
    origin_lb = _env_int("CRYPTO_IMPULSE_ORIGIN_LOOKBACK", 3, 1)
    need = max(rvol_lb + 1, proj_lb, origin_lb)
    if len(candles) < need:
        return _blk("impulse_insufficient_candles")
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return _blk("mark_invalid")

    # ── RVOL 밴드 (하한=진짜 임펄스, 상한 cap=climax 배제; one-sided floor 아님) ──
    try:
        vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in candles]
    except (TypeError, ValueError):
        return _blk("impulse_bad_candles")
    prior_vols = vols[-(rvol_lb + 1):-1]
    avg_vol = sum(prior_vols) / len(prior_vols) if prior_vols else 0.0
    if not (math.isfinite(avg_vol) and avg_vol > 0):   # NaN/inf 볼륨 = 밴드 필터 우회 차단(safety S3)
        return _blk("impulse_no_volume_base")
    rvol = vols[-1] / avg_vol
    if not math.isfinite(rvol):
        return _blk("impulse_no_volume_base")
    if rvol < _env_float("CRYPTO_IMPULSE_RVOL_MIN", 2.0, 0.0, 1e9):
        return _blk("impulse_rvol_low")
    if rvol > _env_float("CRYPTO_IMPULSE_RVOL_CLIMAX_CAP", 5.0, 0.0, 1e9):
        return _blk("impulse_rvol_climax")   # 소진(climax)봉 — 즉반전 위험(연구 #4)

    # ── 소진 필터 #1: trend_phase.is_exhaustion (관측 결손 None=통과, wick/RVOL cap 이 커버) ──
    tp_state = getattr(snapshot, "trend_phase", None)
    if tp_state is not None and getattr(tp_state, "is_exhaustion", False):
        return _blk("impulse_exhaustion")

    # ── rejection wick: 확장봉 counter-wick 이 봉폭의 cap 초과 = 거부 = 진입 배제 ──
    eb = candles[-1]
    try:
        eb_h = float(getattr(eb, "high", 0.0) or 0.0)
        eb_l = float(getattr(eb, "low", 0.0) or 0.0)
        eb_o = float(getattr(eb, "open", 0.0) or 0.0)
        eb_c = float(getattr(eb, "close", 0.0) or 0.0)
    except (TypeError, ValueError):
        return _blk("impulse_bad_candles")
    _rng = eb_h - eb_l
    if _rng > 0:
        counter_wick = (eb_h - max(eb_o, eb_c)) if side_l == "long" else (min(eb_o, eb_c) - eb_l)
        if counter_wick / _rng > _env_float("CRYPTO_IMPULSE_WICK_MAX_FRAC", 0.5, 0.0, 1.0):
            return _blk("impulse_rejection_wick")

    # ── ATR = entry_tf 구조 스케일 (SR map 재사용, 팩토리 표준) ──
    srmap = build_sr_map(snapshot, tfs=get_style_spec(_style).sr_tfs)
    atr = 0.0
    if srmap is not None:
        tl = srmap.by_tf.get(entry_tf)
        _a = float(tl.atr) if tl is not None else 0.0
        atr = _a if (_a > 0 and math.isfinite(_a)) else 0.0
    if atr <= 0:
        return _blk("atr_invalid")

    # ── origin(확장-leg base, tight) + projection(전체 swing, measured move) ──
    try:
        ow = candles[-origin_lb:]
        origin_low = min(float(getattr(c, "low", 0.0) or 0.0) for c in ow)
        origin_high = max(float(getattr(c, "high", 0.0) or 0.0) for c in ow)
        pw = candles[-proj_lb:]
        swing_low = min(float(getattr(c, "low", 0.0) or 0.0) for c in pw)
        swing_high = max(float(getattr(c, "high", 0.0) or 0.0) for c in pw)
    except (TypeError, ValueError):
        return _blk("impulse_bad_candles")
    # measured-move 투영 = 전체 swing range, 단 **최근 확장-leg 의 배수로 캡**(quant S2 RR-inflation 봉합):
    #   full 30봉 range 를 3봉 tight-stop 과 짝지으면 오래된 무관 swing 이 RR 을 부풀려 min_rr floor 를 무력화.
    #   recent_leg(tight base→peak) 기준 k_cap 배로 상한 → target 이 실제 최근 모멘텀 스케일에 정합(RR 변별력 복원).
    #   ⚠️ 이 캡 이후에도 tp 는 fire 시점 refresh_fire_coords 가 실제 저항으로 재앵커(enqueue TP 는 상한값).
    recent_leg = (swing_high - origin_low) if side_l == "long" else (origin_high - swing_low)
    full_range = swing_high - swing_low
    k_cap = _env_float("CRYPTO_IMPULSE_PROJ_LEG_CAP", 3.0, 0.0, 1e9)
    if recent_leg > 0 and math.isfinite(recent_leg):
        impulse_proj = min(full_range, k_cap * recent_leg)
    else:
        impulse_proj = full_range
    if not (impulse_proj > 0 and math.isfinite(impulse_proj)):
        return _blk("impulse_no_range")

    off = scenario_sl_offset_atr(_style) * atr
    shallow = _env_float("CRYPTO_IMPULSE_SHALLOW_ATR", 0.5, 0.0, 1e9) * atr
    min_rr = _env_float("CRYPTO_IMPULSE_MIN_RR", 1.0, 0.0, 1e9)

    if side_l == "long":
        structural_sl = origin_low - off
        enter1 = mark - shallow
        tp = enter1 + impulse_proj
        risk = enter1 - structural_sl
        if risk <= 0:
            return _blk("impulse_enter_below_sl")   # shallow 눌림이 stop 아래 = 무의미
        if impulse_proj / risk < min_rr:
            return _blk("impulse_rr_poor")          # chase RR<floor — 비대칭 미보장 차단
    else:   # short 미러
        structural_sl = origin_high + off
        enter1 = mark + shallow
        tp = enter1 - impulse_proj
        risk = structural_sl - enter1
        if risk <= 0:
            return _blk("impulse_enter_below_sl")
        if impulse_proj / risk < min_rr:
            return _blk("impulse_rr_poor")

    # ── 불변식(양쪽 복제 — 비대칭 상속 금지) ──
    coords = [enter1, structural_sl, tp]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in coords):
        return _blk("coords_invalid")
    if side_l == "long":
        if not (structural_sl < enter1 < tp):
            return _blk("coord_invariant")
    else:
        if not (tp < enter1 < structural_sl):
            return _blk("coord_invariant")
    if abs(enter1 - structural_sl) < scenario_min_sl_distance(enter1, _style):
        return _blk("min_sl_distance")
    if scenario_risk_distance_too_wide(enter1, structural_sl, _style):
        return _blk("sl_too_wide")

    _target = SimpleNamespace(lo=enter1, hi=enter1)
    # assemble 이 enter2 합성 + scale_in 강제 (single 폐기)
    scn = _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=None,
        side_l=side_l, ssr=None, target=_target, atr=atr,
        density=int(getattr(snapshot, "density", 0) or 0),
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=False,
        sl_mode="tight", leg_policy="scale_in")
    if scn is not None:
        scn.observe_family = OBS_FAMILY_IMPULSE
        scn.confirm_mode = CONFIRM_RETEST_RECLAIM
        scn.confirm_level = float(enter1)   # shallow 눌림 = 종가복귀 확증 레벨
        scn.entry_mode = "limit"
    return scn


# ── TRADING_STRATEGY_SYSTEM_DESIGN §5·§7: 매물대 순수(VPVR v2 노드 반등, side-symmetric 2026-07-15) ──
# 대표님 "매물대로 지지·손절 구간 정하기" 구현. VPVR v2 HVN(고물량 shelf=지지/저항) 반등 진입 · SL=지지 HVN
# 하위 LVN 뒤(or HVN 너머) · TP=반대편 HVN/POC. D자형(균형 프로파일=레인지) 게이트로 추세장 배제(continuation
# 소관). 파라미터 전부 env(0-A). mean-revert 계열(비추세 archetype → p_win=revert prior 고WR).
_VPVR_ENTRY_TF = {"scalp": "5m", "day": "15m", "swing": "4h"}


def _archetype_vpvr_enabled() -> bool:
    """§7 매물대 archetype on/off. **default OFF** — 오프라인 검증 + 2-lens REFUTE 후 페이퍼 ON
    ([[feedback_run_on_paper_not_kill_on_offline]]). 롤백=미설정/=0."""
    return os.getenv("CRYPTO_ARCHETYPE_VPVR_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def _vpvr_dshape_theta() -> float:
    """D자형 판정 임계 = VA_width/total_range 하한(≥=균형=레인지). prior 0.5(VA 가 range 절반 이상).
    (0,1] 밖 폴백. 낮은 값=좁은 VA=추세 프로파일(P/b자형) → 매물대 반등 부적합."""
    try:
        v = float(os.getenv("CRYPTO_VPVR_DSHAPE_THETA", "0.5") or 0.5)
        return v if 0.0 < v <= 1.0 else 0.5
    except (TypeError, ValueError):
        return 0.5


def _vpvr_zone_k_atr() -> float:
    """노드 존폭 버퍼 = k×ATR(§6-2 zone_width=max(bin_size,k×ATR)). prior 0.5. <0 폴백."""
    try:
        v = float(os.getenv("CRYPTO_VPVR_ZONE_K_ATR", "0.5") or 0.5)
        return v if v >= 0 else 0.5
    except (TypeError, ValueError):
        return 0.5


def _vpvr_poc_centrality_max() -> float:
    """D자형 판정: |POC − VA중심|/VA폭 상한(POC 가 VA 중앙부 = 단봉 균형). prior 0.30. bimodal(POC 가
    한 클러스터로 편향)·P/b자형(추세 skew)을 배제 — 2-lens REFUTE F4 봉합(VA-width 만으론 bimodal 통과).
    (0,0.5] 밖 폴백. **trend_phase-독립** = trend_phase None 결손 시에도 추세 프로파일 차단(safety S2)."""
    try:
        v = float(os.getenv("CRYPTO_VPVR_POC_CENTRALITY_MAX", "0.30") or 0.30)
        return v if 0.0 < v <= 0.5 else 0.30
    except (TypeError, ValueError):
        return 0.30


def _vpvr_is_dshape(vp, snapshot) -> bool:
    """§7 D자형(균형=레인지) 게이트: ①VA_width/total_range ≥ θ ②**POC 가 VA 중앙부**(bimodal·P/b 배제,
    trend_phase-독립) ③trend_phase 강추세 아님. 하나라도 실패 → False(매물대 반등은 균형 레인지서만 유효).
    순수 read-only."""
    total = float(vp.price_max) - float(vp.price_min)
    if total <= 0:
        return False
    va_w = float(vp.vah) - float(vp.val)
    if va_w <= 0 or va_w / total < _vpvr_dshape_theta():
        return False   # 좁은 VA = P/b자형(추세) → 배제
    # POC-centrality: bimodal(VA 넓지만 POC 가 한 극단 클러스터) / P·b skew 배제. trend_phase-독립 방어.
    va_center = (float(vp.vah) + float(vp.val)) / 2.0
    if abs(float(vp.poc) - va_center) / va_w > _vpvr_poc_centrality_max():
        return False
    tp = getattr(snapshot, "trend_phase", None)
    if tp is not None:
        from trade.observe.regime.trend_phase import (
            PHASE_MARKUP, PHASE_MARKDOWN_EARLY, PHASE_MARKDOWN_MID,
        )
        if str(getattr(tp, "phase", "") or "") in (
                PHASE_MARKUP, PHASE_MARKDOWN_EARLY, PHASE_MARKDOWN_MID):
            return False   # 강추세 = 매물대 반등 부적합
    return True


def _build_vpvr_pure(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    out_scenario_type: str = ST_VPVR_BOUNCE_LONG,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """§5·§7: 매물대 노드 반등 — VPVR v2 HVN(지지/저항) 반등, SL=LVN 뒤/HVN 너머, TP=반대 HVN/POC. side-symmetric.

    좌표(long; short 미러):
      enter1 = 진입가 아래 최근접 지지 HVN(반등 대기 limit, enter1<mark)
      sl     = 지지 HVN 하위 최근접 LVN 뒤(−zone) / LVN 부재 시 지지 HVN 너머(−zone)  [지지 붕괴=무효]
      tp     = enter1 위 최근접 저항 HVN / POC(위) / VAH                                [매물대 반대편]
    D자형(균형·레인지) 게이트 필수(추세장 배제). zone = max(bin_size, k×ATR)(§6-2). single-leg. confirm=
    retest_reclaim(노드 rejection close). 노드 부재/불가 → None(디스패처 MR 폴백, fail-safe)."""
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return _blk("side_invalid")
    if not str(engine or "").strip():
        return _blk("engine_empty")
    from trade.entry.trade_style_policy import get_style_spec, normalize_style
    from trade.observe.analysis.volume_profile import compute_volume_profile_v2
    _style = normalize_style(trade_style)
    if _style is None:
        return _blk("style_unknown")
    entry_tf = _VPVR_ENTRY_TF.get(_style)
    if entry_tf is None:
        return _blk("style_unknown")
    candles = list(getattr(snapshot, f"candles_{entry_tf}", ()) or ())
    if len(candles) < 10:
        return _blk("vpvr_insufficient_candles")
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return _blk("mark_invalid")

    vp = compute_volume_profile_v2(candles)
    if vp is None or not vp.hvn:
        return _blk("vpvr_no_nodes")
    if not _vpvr_is_dshape(vp, snapshot):
        return _blk("vpvr_not_dshape")   # 추세/P자형 → 매물대 반등 배제

    # ATR = entry_tf 구조 스케일 (SR map 재사용)
    srmap = build_sr_map(snapshot, tfs=get_style_spec(_style).sr_tfs)
    atr = 0.0
    if srmap is not None:
        tl = srmap.by_tf.get(entry_tf)
        _a = float(tl.atr) if tl is not None else 0.0
        atr = _a if (_a > 0 and math.isfinite(_a)) else 0.0
    if atr <= 0:
        return _blk("atr_invalid")
    zone = max(float(vp.bin_size), _vpvr_zone_k_atr() * atr)

    hvns = sorted(vp.hvn, key=lambda nd: nd.price)
    lvns = sorted(vp.lvn, key=lambda nd: nd.price)
    if side_l == "long":
        below = [nd for nd in hvns if nd.price < mark]      # 지지 후보(mark 아래)
        if not below:
            return _blk("vpvr_no_support")
        support = below[-1]                                  # 최근접 지지
        enter1 = float(support.price)
        lvn_below = [nd for nd in lvns if nd.price < support.price]
        structural_sl = (float(lvn_below[-1].price) - zone) if lvn_below else (enter1 - zone)
        # TP §7: **POC 우선**(평균회귀 1차 목표 — 반대편 far HVN 은 RR 부풀림, F3 봉합) → 없으면 저항 HVN → VAH
        if float(vp.poc) > enter1:
            tp = float(vp.poc)
        else:
            above = [nd for nd in hvns if nd.price > enter1]
            tp = float(above[0].price) if above else float(vp.vah)
    else:  # short 미러 — 저항 반등 숏
        above = [nd for nd in hvns if nd.price > mark]
        if not above:
            return _blk("vpvr_no_resistance")
        resistance = above[0]
        enter1 = float(resistance.price)
        lvn_above = [nd for nd in lvns if nd.price > resistance.price]
        structural_sl = (float(lvn_above[0].price) + zone) if lvn_above else (enter1 + zone)
        # TP §7 미러: POC 우선(평균회귀) → 없으면 지지 HVN → VAL
        if float(vp.poc) < enter1:
            tp = float(vp.poc)
        else:
            below = [nd for nd in hvns if nd.price < enter1]
            tp = float(below[-1].price) if below else float(vp.val)

    # 불변식(양쪽 복제)
    coords = [enter1, structural_sl, tp]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in coords):
        return _blk("coords_invalid")
    if side_l == "long":
        if not (structural_sl < enter1 < tp):
            return _blk("coord_invariant")
        if not (enter1 < mark):
            return _blk("vpvr_not_pullback")   # 지지가 mark 위면 반등 진입 불가
    else:
        if not (tp < enter1 < structural_sl):
            return _blk("coord_invariant")
        if not (enter1 > mark):
            return _blk("vpvr_not_pullback")
    if abs(enter1 - structural_sl) < scenario_min_sl_distance(enter1, _style):
        return _blk("min_sl_distance")
    if scenario_risk_distance_too_wide(enter1, structural_sl, _style):
        return _blk("sl_too_wide")
    # RR floor(반등도 fee_floor 이격 — 얕은 TP 거부). risk·reward 양수 확정.
    _risk = abs(enter1 - structural_sl)
    _reward = abs(tp - enter1)
    if _risk <= 0 or _reward / _risk < 1.0:
        return _blk("vpvr_rr_poor")

    _target = SimpleNamespace(lo=enter1, hi=enter1)
    scn = _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=None,
        side_l=side_l, ssr=None, target=_target, atr=atr,
        density=int(getattr(snapshot, "density", 0) or 0),
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=False,
        sl_mode="tight", leg_policy="scale_in")
    if scn is not None:
        scn.observe_family = OBS_FAMILY_VPVR
        scn.confirm_mode = CONFIRM_RETEST_RECLAIM
        scn.confirm_level = float(enter1)   # 지지/저항 노드 = rejection 확증 레벨
        scn.entry_mode = "limit"
    return scn


def _reanchor_destroys_plan_rr(
    rec: dict, mark: float, new_tp: float, side: str,
) -> bool:
    """OWNER B3: TP 재앵커가 fire 시점 deep −EV(eqs_poor) 를 만들면 True → 재앵커 거부.

    실측(2026-07-15): reanchor 가 room 을 0.3% 로 붕괴 → RR≈0.2 → eqs_poor 3회 →
    fire_block_persistent + zone cooldown = 0-fill 루프. 계획 RR 은 2차 평단 SSOT 로 유지.
    """
    try:
        from trade.entry.entry_quality_score import (
            compute_rr, cost_r_from_geometry, is_deep_negative_ev,
        )
        from trade.entry.win_prior import resolve_entry_p_win
        sl = float(rec.get("structural_sl") or 0.0)
        if not (sl > 0 and new_tp > 0 and mark > 0):
            return False
        # 재앵커 후 좌표 무결성 자체 붕괴면 destroy
        if side == "long" and not (sl < mark < new_tp):
            return True
        if side == "short" and not (new_tp < mark < sl):
            return True
        _rr_basis = float(mark)
        _e2 = rec.get("enter2")
        if _e2 is not None:
            try:
                _e2f = float(_e2)
                if _e2f > 0.0:
                    from trade.execute.blended_avg_rr_gate import (
                        blended_avg_entry, STATIC_BLENDED_LEG_WEIGHTS,
                    )
                    _w1, _w2 = STATIC_BLENDED_LEG_WEIGHTS
                    _rr_basis = blended_avg_entry([(_w1, mark), (_w2, _e2f)]) or mark
            except (TypeError, ValueError):
                pass
        rr = compute_rr(_rr_basis, sl, float(new_tp), side)
        style = str(rec.get("trade_style") or "")
        cost = cost_r_from_geometry(_rr_basis, sl, style, side)
        p_win = resolve_entry_p_win(
            str(rec.get("engine") or ""), style, str(rec.get("scenario_type") or ""),
        )
        return bool(is_deep_negative_ev(rr, p_win=p_win, cost_r=cost))
    except Exception:  # noqa: BLE001 — 판정 실패 시 재앵커 허용(fail-open 기존 경로)
        return False


def refresh_fire_coords(rec: dict, mark: float, snapshot) -> Tuple[Optional[dict], Optional[str]]:
    """ENTRY_CORE_REBUILD B3a — fire-시점 stale-TP/free-fall 검증(enqueue 좌표 최대 TTL 4h stale).

    설계 패널(task wscrqny2w) + Codex 교정(thread 019ec561): SL/TP 좌표를 *갱신하지 않는다*
    (frozen 유지 → R_unit 불변 → kelly_sizing/qty 영향 0 = blow-out 경로 없음). 반환
    (updates|None, skip_reason|None): (None,None)=frozen 그대로 발주 / (None,reason)=발주 금지
    (_fire_fn 이 'skipped' → scenario_queue revert+retry).

    ⚠️ Codex S2 교정: 원설계의 '진입쪽 fresh target.role==support' 게이트는 **버그** —
    long fire 는 mark<=enter1=target.hi 라 fire 시점 가격이 *진입 support 밴드 안*(role 이 straddle
    로 재분류) → 정상 fire 를 거의 다 structure_gone 으로 오차단. 또 'TP 추월'은 _coords_valid
    (scenario_fire.py:46 sl<mark<tp)가 이미 잡고, 'SL 돌파'는 scenario_queue INVALIDATED·D2 RR 이
    이미 잡음. 따라서 *기존 가드가 못 잡는 유일 갭* = **stale 낙관적 TP**(4h 사이 frozen_tp 안쪽에 더
    가까운 반대구조 형성 → D2 는 frozen tp 라 room 과대평가). 그것만 *반대측* fresh 구조로 검출(진입측
    straddle 함정 무관 — long 은 가격이 support 에 있어 resistance 는 멀리 위, 재분류 없음).

    반환 = (updates, skip_reason). skip_reason 있으면 precheck 가 skip / updates 있으면 precheck 가 좌표 재앵커.
    게이트(P2.5 2026-06-15 — center-routing-agnostic, selector list-멤버십 비의존):
      ① free-fall(skip): 진입측 구조 전무 = long 은 lo<=m 인 zone 이 *하나도* 없음 / short 은 hi>=m 인 zone 없음
         = 가격이 모든 구조 아래·위로 이탈(칼받기). ⚠️ 구판은 select_style_sr.nearest_support None 으로
         판정했는데 P0b center-routing 후 가격이 지지밴드 *하반부*(mark<center)면 그 밴드가 resistance 로
         라우팅돼 None=false skip(Codex S2) → 전 zone pool 의 lo/hi 로 '진짜 모든 구조 이탈'만 검출.
      ② tp 재앵커(2026-06-21, 구 tp_room_blocked binary block 폐기): frozen_tp 안쪽(**enter1**↔frozen_tp 사이)에 fresh 반대구조 형성
         (long: enter1 < zone.lo < frozen_tp / short: frozen_tp < zone.hi < enter1, enter1 strictly 너머만)
         = 계획 TP 도달 전 새 저항/지지 = stale 낙관 TP → **그 신규구조로 TP 재앵커**(updates={"tp":...}),
         binary skip 아님(과설계 교정 2026-06-21). 재앵커 tp=min{z.lo>enter1}(long)=enqueue 앵커 동일계산을
         fire 현재구조로 refresh. ⚠️ 기준=enter1(계획 진입가) 이지 m 아님(panel 2026-06-16) — m<=enter1 이라
         m 기준은 enter1~m 사이 *진입측* 구조까지 오집계해 정상 fire 과차단. 미변 시 min==frozen_tp=updates 없음
         (통과), enqueue 후 *새* 구조만 재앵커. 재앵커 tp 의 RR/좌표 적정성은 하류 build_thesis D1/D2 가 재검(거부 시 skip).
    검증불가(스타일 미상/srmap 결손/예외)=frozen 진행(G5 fail-soft, byte-identical; snapshot 결손은
    R0 keystone 이 _fire_fn 진입 전 이미 skip). 순수·read-only(rec 비파괴 — updates 반환만, precheck 가 사본 적용).
    임계 없음(0-A): 'frozen_tp 안쪽에 *어떤* 반대구조라도 있으면' 재앵커 — 강도/거리 게이팅은 cohort 후.
    """
    try:
        side = str(rec.get("side") or "").lower()
        if side not in ("long", "short"):
            return None, None                    # 무결성은 _bss/_bt 가 잡음 → frozen 진행
        m = float(mark)
        frozen_tp = float(rec.get("tp"))
        if not (m > 0 and frozen_tp > 0):
            return None, None
        # S2(panel 2026-06-16): enter1 검증가드 — disk record 손상(enter1 None/str/0, scenario_queue.py:505
        #   acknowledged) 시 broad except 에 의존해 silent frozen 진행하지 말고 명시 가드(side/m/frozen_tp 와
        #   동일 스타일). enter1<=0 이면 'z.lo>enter1' 전부 참=가짜 tp_room_blocked, None 이면 TypeError.
        enter1 = float(rec.get("enter1") or 0.0)
        if not (enter1 > 0 and math.isfinite(enter1)):
            return None, None                    # enter1 결손=검증불가 → frozen 진행(fail-soft)
        from trade.entry.trade_style_policy import get_style_spec, normalize_style
        _style = normalize_style(rec.get("trade_style"))
        if _style is None:
            return None, None                    # 스타일 미상=검증불가 → frozen 진행
        sr_tfs = get_style_spec(_style).sr_tfs
        srmap = build_sr_map(snapshot, tfs=sr_tfs)
        if srmap is None or not srmap.by_tf:
            return None, None                    # 캔들결손/구조 전무=검증불가 → frozen 진행(byte-identical)
        # P2.5(2026-06-15): free-fall 판정을 selector(list 멤버십) 대신 전 zone pool 의 lo/hi 로
        #   center-routing-agnostic 하게. P0b 후 build_tf_levels 가 center 단일라우팅 → fire 시점 가격이
        #   진입 지지밴드 *하반부*(mark<center)면 그 밴드가 resistance 로 라우팅돼 select_style_sr.
        #   nearest_support=None → false "no_support"(Codex S2). 대신 '진입측 구조(lo<=m 인 zone)가
        #   하나라도 있으면 catch 가능 = free-fall 아님'으로 판정 → 진짜 '모든 구조 아래로 이탈(칼받기)'만 skip.
        all_zones = [z for t in sr_tfs if t in srmap.by_tf
                     for z in (tuple(srmap.by_tf[t].supports) + tuple(srmap.by_tf[t].resistances))]
        # ② tp_room 의 기준 = **enter1**(frozen 계획 진입가), m 아님(panel 2026-06-16). fire 는 long 에서
        #   m<=enter1 일 때 트리거(scenario_queue _touched)라 m 기준 overhead 는 enter1~m 사이 *진입측* 구조
        #   (price 가 cheaper 진입 — tp 장애물 아님)까지 오집계해 정상 fire 과차단. enter1 기준이면 enqueue
        #   tp 앵커(min(z.lo>enter1))와 동일 정의 → 미변 시 min==frozen_tp=통과, enqueue 후 *새* 구조만 차단
        #   (= 본래 staleness 목적 정확 복원). ① free-fall 은 *live* 조건이라 m 유지(둘은 다른 질문).
        if side == "long":
            # ① free-fall(live m): 진입측 지지 전무(lo<=m 인 zone 없음 = 가격이 모든 구조 아래로 이탈)
            if not any(float(z.lo) <= m for z in all_zones):
                return None, "no_support"
            # ② stale 낙관 TP(enter1 기준): enter1↔frozen_tp 사이 새 저항(enter1 strictly 위만)
            overhead = [float(z.lo) for z in all_zones if float(z.lo) > enter1]
            if overhead and min(overhead) < frozen_tp:
                # 재앵커(2026-06-21, 과설계 교정): binary block 폐기 → 신규 구조(min overhead)로 TP 정정.
                # OWNER B3 (2026-07-15): 재앵커가 deep −EV(eqs_poor)로 도면을 죽이면 **재앵커 거부**
                # (frozen TP 유지) — fire_block_persistent 쿨다운으로 0-fill 루프 방지.
                # min(overhead)=enqueue tp 앵커와 동일 계산을 fire 시점 현재구조로 refresh.
                _blk = min(overhead)
                if _reanchor_destroys_plan_rr(rec, m, _blk, side):
                    # keep frozen_tp; soft-size hint for fire (room 축소 관측)
                    return {
                        "reanchor_rejected": True,
                        "rejected_tp": _blk,
                        "reanchor_margin": "rr_preserve_frozen",
                    }, None
                _nr = (_blk - enter1) / enter1 * 100.0
                _pr = (frozen_tp - enter1) / enter1 * 100.0
                # W2-S7(H-7·I-16): tp2 도 재앵커 tp 기준 동일규칙(enter1 앵커) 재계산 → stale tp2 차단.
                return {"tp": _blk, "tp2": compute_tp2(_blk, enter1, "long"),
                        "reanchor_margin": f"new_room={_nr:.3f}% planned={_pr:.3f}%"}, None
        else:  # short (미러)
            if not any(float(z.hi) >= m for z in all_zones):
                return None, "no_resistance"
            underfoot = [float(z.hi) for z in all_zones if float(z.hi) < enter1]
            if underfoot and max(underfoot) > frozen_tp:
                # 재앵커(미러): 신규 구조(max underfoot)로 TP 정정. OWNER B3 RR 보존 동일.
                _blk = max(underfoot)
                if _reanchor_destroys_plan_rr(rec, m, _blk, side):
                    return {
                        "reanchor_rejected": True,
                        "rejected_tp": _blk,
                        "reanchor_margin": "rr_preserve_frozen",
                    }, None
                _nr = (enter1 - _blk) / enter1 * 100.0
                _pr = (enter1 - frozen_tp) / enter1 * 100.0
                # W2-S7(H-7·I-16): tp2 도 재앵커 tp 기준 동일규칙(enter1 앵커, 미러) 재계산 → stale tp2 차단.
                return {"tp": _blk, "tp2": compute_tp2(_blk, enter1, "short"),
                        "reanchor_margin": f"new_room={_nr:.3f}% planned={_pr:.3f}%"}, None
        return None, None                        # 통과 → frozen 좌표 그대로 발주
    except Exception:  # noqa: BLE001 — G5 검증 자체 실패=fail-soft frozen 진행(과차단·crash 금지)
        return None, None


__all__ = ["build_zone_scenario", "refresh_fire_coords", "compute_tp2"]
