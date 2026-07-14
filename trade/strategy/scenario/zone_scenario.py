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
    ZoneScenario,
    archetype_for_scenario_type,
    is_sweep_scenario_type,
    observe_family_for_scenario_type,
    OBS_FAMILY_BREAKOUT_STOP,
    OBS_FAMILY_LEVEL_RETEST,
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
    entry_mode/leg_policy: B4 — leg_policy = policy.scenario_resolve_leg_policy(sl_mode, enter2).
    """
    def _blk(tag: str):
        if block_reason is not None:
            block_reason.append(tag)
        return None

    from trade.strategy.scenario.policy import scenario_resolve_leg_policy

    # 도면 메타: entry_mode 기하 유도 · leg_policy SSOT(B4)
    _emode = str(entry_mode or "").strip().lower()
    if _emode not in ("limit", "stop", "market"):
        _emode = "limit" if apply_room_gate else "stop"
    # tight 는 enter2 무시(single). deep+enter2 → scale_in.
    _e2_for_pol = enter2 if str(sl_mode or "").lower() != "tight" else None
    if str(sl_mode or "").lower() == "tight":
        enter2 = None  # B4: tight 도면에 enter2 좌표 잔존 금지 (큐·RR 오인 차단)
    _lpol = scenario_resolve_leg_policy(
        sl_mode=sl_mode, enter2=_e2_for_pol if enter2 is None else enter2, explicit=leg_policy,
    )
    # enter2 와 leg_policy 정합: single 이면 좌표도 None
    if _lpol == "single":
        enter2 = None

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
        p_win = resolve_entry_p_win(engine, trade_style)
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
    sl_mode='tight'(step4 #4 breakout-retest, S1): SL=진입(broken) zone 바로 아래, single-leg(평단추가 금지).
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
            deeper_zone = None    # breakout-retest: 단일 leg(거짓돌파 위로 평단추가 금지) + SL=broken zone 바로 아래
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
            deeper_zone = None    # (S3 breakdown short 미러) 단일 leg + SL=broken zone 바로 위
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
        enter2 = None
    if scenario_risk_distance_too_wide(float(enter1), float(structural_sl), _style):
        return _blk("sl_too_wide")


    # room+EV 게이트 + ZoneScenario 생성 = 공유 assembly(MR·breakout). MR=room 게이트 적용(byte-identical).
    return _assemble_scenario(
        enter1=enter1, structural_sl=structural_sl, tp=tp, enter2=enter2,
        side_l=side_l, ssr=ssr, target=target, atr=atr, density=density,
        engine=engine, trade_style=_style, out_scenario_type=out_scenario_type,
        snapshot=snapshot, p_win=p_win, decision_id=decision_id,
        carry=carry, block_reason=block_reason, apply_room_gate=True,
        sl_mode=sl_mode)


def build_ownlevel_scenario(signal, snapshot, *, block_reason=None, p_win=None):
    """ENTRY_ARCHITECTURE_REDESIGN 항목3 슬라이스1a — 엔진 자기좌표 → ZoneScenario (funnel 우회).

    zone S/R 강제귀속(방향만 소비, entry/SL/TP 폐기) 대신 **엔진이 감지한 자기 좌표**(TradeSignal.
    entry_price/stop_loss/take_profit_1)를 그대로 진입 좌표로. fire 는 queue watcher 가 retest_reclaim
    확증으로(zone-touch 아님, 1b). 순수 빌더 — 발주·상태변경 0. EV 게이트(is_negative_ev)만 적용
    (room 게이트는 zone-geometry enter1<mark 전제라 skip). coord 불변식 위반/EV<0/좌표무효 → None.

    ⚠️ signal.stop_loss 가 k×ATR 엔진이면 **구조SL 개선 대상**(per-engine, 대표님 정정 2026-07-14) — 본
       빌더는 신호 SL 을 그대로 존중하고 엔진측 구조SL 화는 병행. 확증 레벨(1b)=broken level(per-engine
       own_level 필드 정식화 전 v1 은 enter1 근처). flag 미배선(순수 빌더 — 1c dispatch 서 CRYPTO_OWNLEVEL_
       ENTRY_ENABLED default OFF 로 연결). 부작용 0.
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
        _pw = resolve_entry_p_win(eng, ts)
    # graded −EV(2026-07-15): deep 만 hard, 얕은 −EV 통과(seq soft open). 위 site 와 동일 SSOT.
    if is_deep_negative_ev(rr, p_win=_pw, cost_r=cost_r):
        return _blk("rr_poor")

    _tp2 = (float(signal.take_profit_2) if getattr(signal, "take_profit_2", None) is not None
            else compute_tp2(tp, enter1, side_l))
    _own_obs = observe_family_for_scenario_type(ST_OWN_LEVEL)
    return ZoneScenario(
        symbol=str(getattr(signal, "symbol", "") or ""),
        side=side_l,
        engine=eng,
        scenario_type=ST_OWN_LEVEL,
        enqueue_ts="",
        target_lo=(min(enter1, sl) if side_l == "long" else enter1),   # metadata(엔트리존 근사)
        target_hi=(enter1 if side_l == "long" else max(enter1, sl)),
        atr=float(getattr(snapshot, "atr", 0.0) or 0.0),
        enter1=enter1,
        structural_sl=sl,
        tp=tp,
        tp2=_tp2,
        enter2=None,                       # single-leg (다중신호=관리 §2-D)
        density=0,
        trade_style=ts,
        decision_id=str(getattr(signal, "decision_id", "") or ""),
        # 확증 레벨 = 엔진 own_level(실 broken level). None=enter1 프록시(confirm.resolve, 미검증).
        confirm_level=(float(signal.own_level)
                       if getattr(signal, "own_level", None) is not None else None),
        entry_mode="market",
        leg_policy="single",
        confirm_mode=default_confirm_mode_for_builder(
            scenario_type=ST_OWN_LEVEL, observe_family=_own_obs, entry_mode="market",
        ),
        exit_archetype=archetype_for_scenario_type(ST_OWN_LEVEL),
        observe_family=_own_obs,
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
    single-leg · confirm_mode · observe_family=level_retest.
    path OFF 또는 비-level_retest 타입 → scn 그대로.
    Rollback: set CRYPTO_BREAKOUT_RETEST_PATH_ENABLED=0 then restart.
    """
    from trade.strategy.scenario.confirm import breakout_retest_path_enabled

    if scn is None or not breakout_retest_path_enabled():
        return scn
    if not _is_level_retest_scenario_type(scenario_type or scn.scenario_type):
        return scn
    scn.confirm_mode = CONFIRM_RETEST_RECLAIM
    scn.confirm_level = float(scn.enter1)
    scn.entry_mode = scn.entry_mode or "limit"
    scn.leg_policy = "single"
    scn.enter2 = None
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
                # min(overhead)=enqueue tp 앵커(zone_scenario.py:246)와 동일 계산을 fire 시점 현재구조로 refresh —
                # staleness 본의(stale 낙관 TP)는 '차단'이 아니라 '현실 TP로 정정'. RR/좌표 재검은 precheck 하류
                # build_thesis D1(coord_invalid: 재앵커 tp<mark)·D2(rr<SEQ_RR_ABS_MIN→eqs_poor)가 담당(중복 로직
                # 금지). updates 로 반환 → precheck 가 signal+thesis-view 갱신(큐 rec 비파괴). 실측: SOL new_room
                # 2.117%/planned 2.351%(RR 1.88)가 통째 차단되던 0-fill 근본. new_room= 토큰 유지(모니터 호환).
                _blk = min(overhead)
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
                # 재앵커(미러): 신규 구조(max underfoot)로 TP 정정. RR/좌표 재검=build_thesis D1/D2.
                _blk = max(underfoot)
                _nr = (enter1 - _blk) / enter1 * 100.0
                _pr = (enter1 - frozen_tp) / enter1 * 100.0
                # W2-S7(H-7·I-16): tp2 도 재앵커 tp 기준 동일규칙(enter1 앵커, 미러) 재계산 → stale tp2 차단.
                return {"tp": _blk, "tp2": compute_tp2(_blk, enter1, "short"),
                        "reanchor_margin": f"new_room={_nr:.3f}% planned={_pr:.3f}%"}, None
        return None, None                        # 통과 → frozen 좌표 그대로 발주
    except Exception:  # noqa: BLE001 — G5 검증 자체 실패=fail-soft frozen 진행(과차단·crash 금지)
        return None, None


__all__ = ["build_zone_scenario", "refresh_fire_coords", "compute_tp2"]
