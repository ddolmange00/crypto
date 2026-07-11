"""trade/strategy/scenario/zone_scenario.py — P1: zone 시나리오 planner (순수, 2026-06-12).

[Wave 2 S1 2026-07-11] engine/observe/analysis/ → trade/strategy/scenario/ 이주(로직 무변경).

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
from trade.strategy.scenario.policy import scenario_min_sl_pct
from trade.strategy.scenario.types import (
    ST_BREAKOUT_RETEST_LONG,
    ST_MEAN_REVERSION,
    ST_SUPPORT_BREAKDOWN_SHORT,
    ST_SWEEP_RECLAIM_LONG,
    ST_SWEEP_RECLAIM_SHORT,
    ZoneScenario,
)

# step4: tight-SL retest 기하로 가는 known scenario_type 화이트리스트(임의 문자열→MR 폴백, Codex S3 방어).
_TIGHT_SCENARIO_TYPES = frozenset({
    ST_BREAKOUT_RETEST_LONG, ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT, ST_SUPPORT_BREAKDOWN_SHORT,
})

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
    return scenario_min_sl_pct()


def build_zone_scenario(
    snapshot,
    side: str,
    engine: str,
    *,
    scenario_type: Optional[str] = None,
    decision_id: str = "",
    trade_style: str = "scalp",
    carry: Optional[dict] = None,
    block_reason: Optional[list] = None,
    p_win: Optional[float] = None,
) -> Optional[ZoneScenario]:
    """step4 디스패처(2026-06-16, STEP4_NAMED_SCENARIOS_DESIGN.md): scenario_type 별 진입 기하.
    scenario_type 미지정 시 _route_scenario_type(engine,side)로 결정. 신규 named 시나리오(non-MR)는 전부
    동일 **MR retest 기하 + tight SL**(상태기계 불요 — anti-FOMO retest-entry 통일):
      · 구조-레벨 breakout(_BREAKOUT_RETEST_ENGINES)+long → breakout-retest (S1)
      · sweep-reclaim(_SWEEP_RECLAIM_ENGINES)+long/short → sweep-reclaim (S2)
      · 구조-레벨 breakdown(_BREAKDOWN_SHORT_ENGINES)+short → breakdown-short (S3)
    그 외(MR 엔진 SupportBounce/TrendPullback·미등록·제외 래퍼 AlBrooks/MaxPain) → legacy MR(byte-identical).

    p_win (P4 Slice-2 S1, 2026-07-07): -EV enqueue 게이트의 승률 주입 seam. None(기본=라이브)이면
    현행 resolve_entry_p_win(engine_health TTL 캐시 — 디스크 read) 그대로(byte-identical). 백테가
    setup_win_prior 결정론 값을 주입해 라이브 engine_health 디스크 read(재현성/시간누설)를 차단한다.
    """
    st = scenario_type if scenario_type is not None else _route_scenario_type(engine, side)
    if st in _TIGHT_SCENARIO_TYPES:   # known constant 만 tight(임의 문자열→MR, Codex S3 방어)
        # 모든 신규 named 시나리오(breakout-retest/sweep-reclaim/breakdown) = **MR retest 기하 + tight SL**
        #   (broken/swept zone 바로 너머=무효선, single-leg). ⭐핵심(verify-before-build): anti-FOMO 도리상
        #   event-entry(돌파/reclaim 즉시) 대신 retest-entry 로 통일 → MR 'return to level'(mark→enter1)이
        #   곧 retest 진입 = **7-상태기계 불요**(RUNAWAY=retest 없이 달아남, INVALIDATED=무효). 검증:
        #   MR deep SL 은 이들을 RR<1 로 reject → tight SL 이 공급 복원(STEP4 S1/S2 합성테스트 확인).
        return _build_meanreversion(snapshot, side, engine, decision_id=decision_id,
                                    trade_style=trade_style, carry=carry,
                                    sl_mode="tight", out_scenario_type=st,
                                    block_reason=block_reason, p_win=p_win)
    return _build_meanreversion(snapshot, side, engine, decision_id=decision_id,
                                trade_style=trade_style, carry=carry,
                                block_reason=block_reason, p_win=p_win)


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


def _build_meanreversion(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "scalp",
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
        structural_sl = float(floor_zone.lo) - _sl_buffer_atr() * atr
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
        structural_sl = float(ceil_zone.hi) + _sl_buffer_atr() * atr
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

    # Phase 1-1b (2026-06-14): 최소 SL 거리 가드. stop_floor carve-out 으로 zone 진입은 노이즈 floor 를
    # 안 타므로(executor.py:528 zone skip), 구조 SL 이 노이즈보다 tight 하면 *즉시손절* 위험이 노출된다.
    #  · enter1 이 structural_sl 에 sub-floor 로 붙음 → 진입이 자기 무효화에 밀착한 저품질 zone → reject(None).
    #  · enter2(깊은 평단 leg)가 sub-floor 로 붙음 → enter2=None(단일-leg) — ADA enter2-SL 0.12% falling-knife 회피.
    # 임계=_min_sl_pct(stop_floor 노이즈 플로어 재사용). buffer(0.25×ATR)만으론 저ATR alt 에서 부족한 게 근본.
    _min_dist = _min_sl_pct() * float(enter1)
    if abs(float(enter1) - float(structural_sl)) < _min_dist:
        return _blk("min_sl_distance")
    if enter2 is not None and abs(float(enter2) - float(structural_sl)) < _min_dist:
        enter2 = None

    # room(B3) — enter1 기준 다음 반대 zone 거리
    room_fav_r = None
    room_sufficient = False
    eqr = None   # S2: room 산출여부 판별(None=미산출/open-ended=fail-soft 통과). except 시 None 유지.
    try:
        from engine.observe.analysis.entry_quality import compute_expected_net_r, resolve_taker_fee_rate
        # D4 parity: compute_expected_net_r 수식/시그니처 무변경 재사용. ssr(StyleSR)이
        # .nearest_support/.nearest_resistance(GradedZone .lo/.hi)를 duck-type 노출 → adapter 불요.
        # fee_rate=resolve_taker_fee_rate()(FEE_RATE env SSOT) 명시 전달 — squeeze(sr_levels)와 동일 소스로
        # room floor drift 0(Codex S1). 미전달 시 default(0.0004)라 FEE_RATE override 시 squeeze 와 어긋남.
        # fav_target=tp(구조 앵커) — room_fav_r/room_sufficient 를 *실제 tp* 로 산출해 enqueue tp↔room↔RR
        #   3종 좌표 통일(구: ssr.nearest_resistance 유도라 tp 와 어긋남). fee_rate=resolve(squeeze 동일 SSOT).
        eqr = compute_expected_net_r(enter1, structural_sl, side_l, ssr,
                                     fee_rate=resolve_taker_fee_rate(), fav_target=tp)
        if eqr is not None:
            room_fav_r = eqr["room_fav_r"]
            room_sufficient = bool(eqr["room_sufficient"])
    except Exception:  # noqa: BLE001 — room 산출 실패해도 시나리오는 유효(room=None)
        eqr = None

    # ── S2 enqueue 게이트(2026-06-15, tp_room 진단 패널) — 무공간·RR<1 -EV 셋업을 *큐 진입 전* 차단 ──
    #   (그동안 fire 에서 tp_room_blocked/eqs_poor 로 거부되던 것을 상류로 앞당김 = churn 제거, 진입품질↑).
    # ① room 게이트: room 이 *산출됐는데* 부족(room_fav_r ≤ 2×fee_r)이면 컷. eqr=None(미산출/open-ended)은
    #    통과(fail-soft 보수). room 은 fav_target=tp(=enter1 위 최근접 구조)로 산출 → enqueue tp ≡ room ≡
    #    fire tp_room(enter1 기준 overhead) 3종 동일 좌표(panel 2026-06-16, center-routing churn 근본 정합).
    if eqr is not None and not room_sufficient:
        return _blk("room_insufficient")
    # ② -EV 게이트(EV Stage-1, 2026-07-05): 계획 진입가 기준 EV<0 → 컷. EV=p_win×RR−(1−p_win)×1R.
    #    현행 RR<SEQ_RR_ABS_MIN rr_poor 컷 = breakeven 승률 가정의 EV<0 — is_negative_ev SSOT 로 재표현.
    #    default(ABS_MIN=1.0) 라이브 **byte-identical**(2-lens REFUTE 실측, round-3 격자 발산 0).
    #    Stage-2=등급/setup 별 p_win 차등(진입 확대) — ⚠️그때 fire D2(thesis_builder grade_from_rr=='poor')도
    #    is_negative_ev 로 통일 필요(2-lens S2 latent: 이원화 시 EV 통과→fire 재거부 churn). 신규 임계 0(0-A).
    #    squeeze/room/min_sl 등 -EV·안전 하드플로어 전부 불변(이 컷은 마지막 단일 컷).
    # RC2(2026-06-29): 2-leg 시나리오는 structural_sl 이 leg2 *아래* 라 leg1→SL RR 이 계획 RR 을 **과소평가**
    #    (P2 blended_avg_rr_gate 와 불일치) → 정당 laddered setup 까지 -EV 오판(FIL scalp 0.35→1.06·BTC swing
    #    0.63→1.24·ETH short swing 0.71→1.01 flip). 계획 평단(정적 테이퍼 0.6/0.4 보수, ladder_weights default
    #    정합)으로 RR 평가 → P2 정합. 단일-leg 은 enter1 그대로(불변). **측정 교정이지 selectivity 완화 아님**:
    #    진짜 -EV 는 blended 로도 통과 못함(XRP scalp 0.15→0.15·NEAR short scalp 0.04→0.15 유지, probe 검증).
    #    정밀 dynamic-weight RR 은 leg2 add 시점 blended_avg_rr_gate(P2/§b B3)가 재검(여긴 coarse 사전필터).
    from trade.entry.entry_quality_score import compute_rr, cost_r_from_geometry, is_negative_ev
    if enter2 is not None:
        from engine.execute.execution.blended_avg_rr_gate import blended_avg_entry, STATIC_BLENDED_LEG_WEIGHTS
        _w1, _w2 = STATIC_BLENDED_LEG_WEIGHTS   # SSOT(갭감사 2026-06-30: 2곳 0.6/0.4 drift 방지)
        _rr_basis = blended_avg_entry([(_w1, float(enter1)), (_w2, float(enter2))]) or enter1
    else:
        _rr_basis = enter1
    _entry_rr = compute_rr(_rr_basis, structural_sl, tp, side_l)
    # E3(2026-07-12): fee/slippage 를 cost_R 로 EV 에 편입 — fire D2/seq 와 3점 동일 SSOT(is_negative_ev
    # 이원화 방지). funding 미주입(parity: 구 fee_edge 무funding). _rr_basis/structural_sl = compute_rr 와 동일 geometry.
    _entry_cost_r = cost_r_from_geometry(_rr_basis, structural_sl, trade_style, side_l)
    # EV Stage-2 P2: p_win = 셋업별 shrunk 승률(engine_health TTL 캐시, 데이터 없음→setup prior fail-soft).
    # 효과: 회귀형(prior 0.55) breakeven RR 1.0→0.818(개방) · 추세형(0.40)→1.5(엄격화).
    # 배선 전 flip 리플레이(최근 20k entry_decisions): 개방 73 · 엄격화 6,649 — plan.md S2-a 의도 방향.
    # P4 Slice-2 S1(2026-07-07): p_win 인자 주입 시 그 값 사용(백테 결정론 — engine_health 디스크 미read).
    # None(기본=라이브 경로)이면 현행 resolve_entry_p_win 그대로(byte-identical).
    if p_win is None:
        from trade.entry.win_prior import resolve_entry_p_win
        p_win = resolve_entry_p_win(engine, trade_style)
    if is_negative_ev(_entry_rr, p_win=p_win, cost_r=_entry_cost_r):
        return _blk("rr_poor")   # rr None(산출불가)→True 포함(현행 보존). cost_R=fee 반영(E3)

    _c = carry or {}   # Phase 1.5 S2: ThesisBuilder 그룹 A 운반(decision-time 판단 보존). S3 전 미소비.
    return ZoneScenario(
        symbol=str(getattr(snapshot, "symbol", "") or ""),
        side=side_l,
        engine=str(engine or ""),
        scenario_type=str(out_scenario_type or ST_MEAN_REVERSION),
        enqueue_ts="",
        target_lo=float(target.lo),
        target_hi=float(target.hi),
        atr=atr,
        enter1=float(enter1),
        structural_sl=float(structural_sl),
        tp=float(tp),
        tp2=compute_tp2(float(tp), float(enter1), side_l),   # W2-S7(H-7): TP2 좌표 SSOT(enter1 앵커=구조 기준)
        enter2=float(enter2) if enter2 is not None else None,
        density=density,
        room_sufficient=room_sufficient,
        room_fav_r=room_fav_r,
        trade_style=_style,
        decision_id=str(decision_id or ""),
        conviction=float(_c.get("conviction") or 0.0),
        entry_evidence=float(_c.get("entry_evidence") or 0.0),   # ④-D′ 진단/귀속 carry(좌표 무관)
        n_bases=int(_c.get("n_bases") or 0),
        analysis_score=int(_c.get("analysis_score") or 55),       # ④-D′ A' tilt 적용된 결정값
        analysis_score_raw=int(_c.get("analysis_score_raw") or _c.get("analysis_score") or 55),
        regime_verdict=str(_c.get("regime_verdict") or ""),
        regime_block_reasons=list(_c.get("regime_block_reasons") or []),
        btc_thesis_aligned=_c.get("btc_thesis_aligned"),
        elig_verdict=str(_c.get("elig_verdict") or ""),
        elig_engine_net_r=_c.get("elig_engine_net_r"),
        elig_strength=float(_c.get("elig_strength") or 0.0),
        strategy_id=_c.get("strategy_id"),                        # S2 전략층 귀속(§1.5)
        fire_mode=str(_c.get("fire_mode") or ""),
        consensus_size_mult=float(_c.get("consensus_size_mult") or 1.0),   # W2-S5 레버 #2 배수 carry
    )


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
