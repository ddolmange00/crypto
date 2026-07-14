"""Engine-emitted setup conditions — Step 2 심화 배치5 (spring-bar primitives).

배경(ENGINE_AUDIT_2026-05-30 / IMP-260): Wyckoff Spring/UTAD 는 핵심 품질이 *spring/upthrust 봉*
에서 측정되는데, engine_profile 의 generic `cond_volume_surge` 는 `[-1]` 만 본다 → 측정봉 불일치
(spring 이 `[-2]` 면 엉뚱한 봉 측정) → "잘못된 유형으로 공부" 위험으로 legacy 처리됐다.

해결: 엔진이 *자기 측정봉*에서 직접 graded 조건을 계산해 `TradeSignal.setup_conditions` 로 emit.
engine_profile.extract_condition_evidence 가 emitted dict 를 우선 소비(없으면 generic fallback).

정규화 규약(IMP-259 와 동일 앵커): 엔진 *발화 임계*에서 0.5(=발화 신호는 항상 quality 통과,
over-block 없음), 임계의 2× 극단에서 1.0 → grade 변별. 모든 값 0..1.
"""
from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

from trade.entry.threshold_resolver import resolve as _resolve_th


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def retest_reclaim_confirmed(
    candles: Sequence,
    level: float,
    *,
    is_long: bool,
    window: int,
) -> Optional[int]:
    """돌파 확증 게이트 — 거짓돌파 배제 필터(거짓돌파·runaway 선별용, WR 조건화).

    돌파 트리거 후 ``candles``(트리거 이후 봉, window 이내)에서 가격이 돌파레벨로 **되돌아왔다가
    레벨 위(long)/아래(short)로 완전 재복귀(reclaim)** 한 최초 봉 index. 없으면 None(=미확증→진입 배제).
      long : low ≤ level ∧ close ≥ level  (되돌림 + 레벨 위 복귀)
      short: high ≥ level ∧ close ≤ level (미러)

    거짓돌파(되돌아와 레벨 반대편 마감)와 runaway(되돌림 없이 달아남)를 **둘 다 배제** → WR 급등
    (18-20%→46-64%, realizable 조건화 효과 — 확증 종가 후 진입은 정당).
    ⚠️⚠️ **EV 정정(2026-07-14, 적대검증 CONFIRMED)**: 초기 "strict reclaim=+EV(net-R swing +0.54~0.75R)"
    주장은 **phantom-fill artifact**(EV 하니스가 확증봉에서 레벨 즉시체결 가정 + reclaim survivorship)에서
    나온 착시였음. **realizable 기하(라이브 시장가·즉시 지정가·reclaim-gated hybrid) 전부 −EV**(breakout
    own-level long, day −0.10~−0.40R·swing −0.15~−0.27R). 이 게이트의 가치 = **거짓돌파 배제(WR 조건화)**
    이지 +EV 보증 아님. own-level 진입경로(CRYPTO_OWNLEVEL_ENTRY_ENABLED)는 default OFF·미검증.
    상세=flow_V2/04_entry/ENTRY_ARCHITECTURE_REDESIGN.md §8. 확증봉 이후부터 진입(호출부가 index+1 소비).
    lookahead 0: 각 봉 마감(low/high/close)만. 순수·부작용 0. window≤0/빈 candles → None.
    """
    if window <= 0 or not candles:
        return None
    lvl = float(level)
    w = min(int(window), len(candles))
    for c in range(w):
        b = candles[c]
        try:
            lo, hi, cl = float(b.low), float(b.high), float(b.close)
        except (TypeError, ValueError, AttributeError):
            continue
        if is_long:
            if lo <= lvl and cl >= lvl:
                return c
        else:
            if hi >= lvl and cl <= lvl:
                return c
    return None


def spring_bar_conditions(
    *,
    spring_volume: float,
    avg_volume: float,
    reclaim_volume: float,
    same_bar: bool,
    sweep_depth: float,
    atr: float,
    vol_mult: float,
) -> Dict[str, float]:
    """Wyckoff Spring/UTAD 의 spring/upthrust 봉 기준 graded 품질 (side-agnostic).

    - spring_volume_surge: spring 봉 거래량 / 직전 평균. 임계(vol_mult)→0.5, 2×임계→1.0.
    - reclaim_volume_drop: effort-result. (spring_vol − reclaim_vol)/spring_vol (0..1).
      same_bar(스프링=리클레임 동일봉)면 측정 불가 → 중립 0.5.
    - sweep_penetration: 스윙 침범 깊이 / ATR. 깊을수록 더 많은 스탑 청소(강한 스프링).
      0.5×ATR 침범→0.5, 1×ATR→1.0 (clamp). 침범 0/ATR≤0 → 0.0/중립.

    측정봉이 엔진의 실제 spring 봉과 일치 → generic 추출기의 봉 불일치 근본 해소.
    """
    out: Dict[str, float] = {}

    # 1. spring 봉 거래량 분출 (임계 앵커)
    if avg_volume > 0 and vol_mult > 0:
        ratio = spring_volume / avg_volume
        out["spring_volume_surge"] = _clamp01(ratio / (2.0 * vol_mult))
    else:
        out["spring_volume_surge"] = 0.5

    # 2. 리클레임 거래량 감소 (effort-result divergence)
    if same_bar:
        out["reclaim_volume_drop"] = 0.5  # 동일봉 → 측정 불가, 중립
    elif spring_volume > 0:
        out["reclaim_volume_drop"] = _clamp01(
            (spring_volume - reclaim_volume) / spring_volume
        )
    else:
        out["reclaim_volume_drop"] = 0.5

    # 3. 스윙 침범 깊이 (스탑 청소 강도) — 0.5×ATR→0.5, 1×ATR→1.0
    if atr > 0 and sweep_depth > 0:
        out["sweep_penetration"] = _clamp01(sweep_depth / atr)
    else:
        out["sweep_penetration"] = 0.0

    return out


def mr_band_conditions(
    *,
    penetration: float,
    atr: float,
    rsi_curr: float,
    rsi_ob: float,
    rsi_os: float,
    side: str,
) -> Dict[str, float]:
    """Keltner/BB mean-reversion 복귀 + RSI 50선 모멘텀 graded 품질 (KeltnerRSI 용).

    KeltnerRSI evaluate 검증 조건(측정봉 [-2]밖→[-1]복귀):
    - mr_band_reclaim: 직전봉이 밴드 밖으로 나간 깊이 / ATR (깊이 클수록 강한 MR 되돌림).
      penetration = (band_lower − prev_close)[long] / (prev_close − band_upper)[short].
      0.5×ATR→0.5, 1×ATR→1.0 (clamp). 발화는 penetration>0 보장 → 0 경계는 약(0.0).
    - rsi_50_momentum: RSI 50선 크로스 폭. long=(rsi_curr−50)/(rsi_ob−50),
      short=(50−rsi_curr)/(50−rsi_os). 50 직상/직하→0(갓 크로스), ob/os 경계→1.
      (과매수/과매도 회피 게이트는 엔진이 이진 처리 → graded 제외.)

    측정봉이 엔진의 실제 reclaim 봉([-1])과 일치 → generic cond_rsi_room(부호/측정 불일치) 해소.
    """
    out: Dict[str, float] = {}

    if atr > 0 and penetration > 0:
        out["mr_band_reclaim"] = _clamp01(penetration / atr)
    else:
        out["mr_band_reclaim"] = 0.0

    is_long = str(side).lower() in ("long", "buy")
    if is_long:
        denom = rsi_ob - 50.0
        out["rsi_50_momentum"] = _clamp01((rsi_curr - 50.0) / denom) if denom > 0 else 0.5
    else:
        denom = 50.0 - rsi_os
        out["rsi_50_momentum"] = _clamp01((50.0 - rsi_curr) / denom) if denom > 0 else 0.5

    return out


def swing_failure_conditions(
    *,
    penetration: float,
    reversal_close: float,
    atr: float,
    rsi: float,
    side: str,
) -> Dict[str, float]:
    """4h swing-failure(liquidity grab) reversal graded 품질 (HTFSwingFailure 용).

    측정봉: 4h prev([-2])=침범, 4h last([-1])=회복, RSI=15m.
    - swing_penetration: prev 봉이 swing 을 침범한 깊이 / ATR(4h). 깊을수록 강한 유동성 그랩.
      short=(prev.high−swing_h)/atr, long=(swing_l−prev.low)/atr. 0.5×→0.5/1×→1.0.
    - reversal_close_strength: last 봉이 swing 안으로 회복한 거리 / ATR(4h). 회복 확실성.
      short=(swing_h−last.close)/atr, long=(last.close−swing_l)/atr.
    - rsi_reversal_room: **reversal 부호**(generic cond_rsi_room 과 반대 — legacy 사유). short(반락
      기대)=과매수쪽 유리 (rsi−50)/15, long(반등)=과매도쪽 유리 (50−rsi)/15. 50→0, 65/35→1.

    호출부가 penetration/reversal_close 를 side 부호 맞춰 양수로 전달(엔진 책임).
    """
    out: Dict[str, float] = {}
    out["swing_penetration"] = _clamp01(penetration / atr) if atr > 0 and penetration > 0 else 0.0
    out["reversal_close_strength"] = (
        _clamp01(reversal_close / atr) if atr > 0 and reversal_close > 0 else 0.0
    )
    is_long = str(side).lower() in ("long", "buy")
    if is_long:
        out["rsi_reversal_room"] = _clamp01((50.0 - rsi) / 15.0)
    else:
        out["rsi_reversal_room"] = _clamp01((rsi - 50.0) / 15.0)
    return out


def liquidation_recover_conditions(
    *,
    liq_magnitude: float,
    threshold: float,
    sweep_depth: float,
    recovery: float,
    atr: float,
) -> Dict[str, float]:
    """Liquidation cascade + stop-hunt sweep + recovery graded 품질 (LiquidationRecover 용).

    측정봉: liq=snapshot, sweep=15m[-2], recovery=15m[-1] (side-agnostic — 호출부가 부호맞춰 양수).
    - liq_magnitude: |liq| / threshold. 임계→0.5, 2×→1.0 (IMP-259 임계앵커).
    - sweep_depth: prev 봉이 직전 10봉 극단을 이탈한 깊이 / ATR. 깊을수록 강한 스탑헌트.
      long=(prior_low−prev.low)/atr, short=(prev.high−prior_high)/atr. 0.5×→0.5/1×→1.0.
    - recovery_strength: last 봉이 극단 안으로 회복한 거리 / ATR. 반전 확실성.
      long=(last.close−prior_low)/atr, short=(prior_high−last.close)/atr.
    """
    out: Dict[str, float] = {}
    out["liq_magnitude"] = (
        _clamp01(liq_magnitude / (2.0 * threshold)) if threshold > 0 else 0.5
    )
    out["sweep_depth"] = _clamp01(sweep_depth / atr) if atr > 0 and sweep_depth > 0 else 0.0
    out["recovery_strength"] = _clamp01(recovery / atr) if atr > 0 and recovery > 0 else 0.0
    return out


def crowded_squeeze_conditions(
    *,
    funding: float,
    funding_extreme: float,
    lsr: float,
    lsr_high: float,
    lsr_low: float,
    side: str,
) -> Dict[str, float]:
    """Crowded-trade squeeze confluence graded 품질 (CrowdedSqueeze 용).

    contrarian/reversal — generic cond_funding_extreme/cond_lsr_extreme 는 *다른 임계*
    (0.0005 / 0.4·2.5)라 CrowdedSqueeze 발화 신호(0.0003 / 1.15·0.85)를 0.05 수준으로 저평가
    → over-block(legacy 사유). 여기선 **엔진 자기 임계 앵커**로 측정(임계→0.5, 2×→1.0).

    side="short"(long_crowded fade): funding 양수 극단 + LSR 高.
    side="long"(short_crowded fade): funding 음수 극단 + LSR 低.
    """
    out: Dict[str, float] = {}
    is_short = str(side).lower() in ("short", "sell")
    if is_short:
        out["funding_squeeze"] = (
            _clamp01(funding / (2.0 * funding_extreme)) if funding_extreme > 0 else 0.5
        )
        denom = lsr_high - 1.0
        out["lsr_squeeze"] = _clamp01((lsr - 1.0) / (2.0 * denom)) if denom > 0 else 0.5
    else:
        out["funding_squeeze"] = (
            _clamp01(-funding / (2.0 * funding_extreme)) if funding_extreme > 0 else 0.5
        )
        denom = 1.0 - lsr_low
        out["lsr_squeeze"] = _clamp01((1.0 - lsr) / (2.0 * denom)) if denom > 0 else 0.5
    return out


def fvg_conditions(
    *,
    gap_pct: float,
    gap_ref_pct: float,
    mid_distance: float,
    atr: float,
) -> Dict[str, float]:
    """Fair Value Gap graded 품질 (FVG 용).

    측정봉: gap 은 3봉 패턴, mid revisit 은 last 봉([-1]).
    - fvg_gap_size: gap 폭(entry 대비 %) / 기준 gap%. 기준→0.5, 2×→1.0. 큰 gap = 강한 불균형.
    - fvg_mid_proximity: last 봉이 gap mid 에 얼마나 근접했나 / ATR. 0이 정확히 mid 터치(최강),
      ATR 만큼 떨어지면 0. 1−(거리/ATR) clamp. mid 정타일수록 진입 타이밍 정확.

    generic 추출기엔 gap·mid 차원이 전무 → 엔진 emit (측정봉 일치).
    """
    out: Dict[str, float] = {}
    out["fvg_gap_size"] = (
        _clamp01(gap_pct / (2.0 * gap_ref_pct)) if gap_ref_pct > 0 else 0.5
    )
    if atr > 0:
        out["fvg_mid_proximity"] = _clamp01(1.0 - abs(mid_distance) / atr)
    else:
        out["fvg_mid_proximity"] = 0.5
    return out


def orderbook_gap_conditions(
    *,
    obi: float,
    obi_threshold: float,
    gap_bps: float,
    gap_ref_bps: float,
    side: str,
) -> Dict[str, float]:
    """Orderbook imbalance + liquidity gap graded 품질 (LiquidityGap 용 — OBI 중앙 프리미티브).

    측정: orderbook 스냅샷(봉 무관). side 부호 정합(long=+OBI, short=−OBI).
    - obi_magnitude: |signed OBI| / 임계. 임계→0.5, 2×→1.0. signed = long 이면 obi, short 이면 −obi.
    - gap_size: gap_bps / 기준 bps. 기준→0.5, 2×→1.0. 큰 gap = 큰 유동성 공백(빠른 이동 여지).

    generic 추출기엔 orderbook 차원이 전무 → 엔진 emit.
    """
    out: Dict[str, float] = {}
    is_long = str(side).lower() in ("long", "buy")
    signed_obi = obi if is_long else -obi
    out["obi_magnitude"] = (
        _clamp01(signed_obi / (2.0 * obi_threshold)) if obi_threshold > 0 else 0.5
    )
    out["gap_size"] = _clamp01(gap_bps / (2.0 * gap_ref_bps)) if gap_ref_bps > 0 else 0.5
    return out


def crowd_fade_conditions(
    *,
    z: float,
    thr: float,
    div: float,
    taker: float,
    side: str,
) -> Dict[str, float]:
    """CrowdFade(군중↔스마트머니 LSR 괴리 fade) graded 품질 — 측정봉 정확 emit.

    측정(엔진 evaluate 트리거봉 값):
    - div_zscore_extreme: |z| / (2×thr). thr(=_z_threshold)→0.5, 2×thr→1.0. z·div 동부호 게이트라
      |z| 가 양방향 fade 강도(부호는 side 가 이미 해소).
    - div_magnitude: |div|(=|ln(crowd/top)|) / 0.5. 군중↔스마트머니 로그-비 갭 절대크기.
    - taker_aggression: fade 측 taker 공격 전환 강도. short=(1−taker)/0.3, long=(taker−1)/0.3
      (게이트가 short taker<1 / long taker>1 보장 → 발화 시 양수·단조).

    generic 추출기엔 LSR/taker 차원이 전무 → 엔진 emit (engine_profile DEFAULT 회피).
    """
    out: Dict[str, float] = {}
    out["div_zscore_extreme"] = _clamp01(abs(z) / (2.0 * thr)) if thr > 0 else 0.5
    out["div_magnitude"] = _clamp01(abs(div) / 0.5)
    if str(side).lower() == "short":
        out["taker_aggression"] = _clamp01((1.0 - taker) / 0.3)
    else:
        out["taker_aggression"] = _clamp01((taker - 1.0) / 0.3)
    return out


def spot_perp_cvd_conditions(
    *,
    z: float,
    thr: float,
    div: float,
    perp_imb: float,
    side: str,
) -> Dict[str, float]:
    """SpotPerpCVD(spot-perp taker CVD 괴리 fade) graded 품질 — 측정봉 정확 emit.

    측정(엔진 트리거봉 값):
    - cvd_div_zscore: |z| / (2×thr). thr→0.5, 2×thr→1.0 (주 게이트, 부호는 side 해소).
    - spot_perp_div_magnitude: |div|(=|spot_imb−perp_imb|, [-2,2]) / 0.20. 흡수 괴리 절대크기.
    - perp_chase_imbalance: fade 반대편 perp 군중추격 강도. long=max(0,−perp_imb)/0.5,
      short=max(0,perp_imb)/0.5 (게이트가 long perp_imb<0 / short perp_imb>0 보장).
    weight 0.5/0.25/0.25 (z=주게이트, div·perp=보강). generic 추출기엔 CVD 차원 전무 → emit.
    """
    out: Dict[str, float] = {}
    out["cvd_div_zscore"] = _clamp01(abs(z) / (2.0 * thr)) if thr > 0 else 0.5
    out["spot_perp_div_magnitude"] = _clamp01(abs(div) / 0.20)
    opposing = max(0.0, -perp_imb) if str(side).lower() == "long" else max(0.0, perp_imb)
    out["perp_chase_imbalance"] = _clamp01(opposing / 0.50)
    return out


def max_pain_pin_conditions(
    *,
    distance_pct: float,
    expiry_days: float,
    total_oi: float,
    min_oi: float,
) -> Dict[str, float]:
    """MaxPainPin(Deribit max-pain 핀 fade) graded 품질 — 옵션체인 차원(가격/지표와 직교).

    측정(엔진 게이트 임계에 앵커 = 엔진-내부 상수):
    - pin_distance: |distance_pct| / 4.0. strong 게이트 2%→0.5, 4%→1.0. 자석거리(부호=side).
    - expiry_proximity: 1 − expiry_days/3.0. 게이트 ≤3d, 0d→1.0·3d→0.0 (가까울수록 강·역수).
    - oi_conviction: total_oi / (2×min_oi). OI 게이트 floor→0.5, 2×→1.0 (자석 신뢰도).

    generic 추출기엔 옵션 차원 전무 → 엔진 emit.
    """
    out: Dict[str, float] = {}
    out["pin_distance"] = _clamp01(abs(distance_pct) / 4.0)
    out["expiry_proximity"] = _clamp01(1.0 - expiry_days / 3.0)
    out["oi_conviction"] = _clamp01(total_oi / (2.0 * min_oi)) if min_oi > 0 else 0.5
    return out


def gex_reversal_conditions(
    *,
    expiry_days: float,
    expiry_max: float,
    atm_oi: float,
    total_oi: float,
    disp_pct: float,
    disp_ref: float,
) -> Dict[str, float]:
    """GEXReversal(딜러 감마 만기 반전 fade) graded 품질 — 옵션 감마 차원(가격/지표와 직교).

    측정(엔진 게이트 임계에 앵커 = 엔진-내부 env):
    - gex_expiry_proximity: 1 − expiry_days/expiry_max. 게이트 ≤expiry_max, 0d→1.0(FRL 만기집중).
    - atm_oi_concentration: atm_oi/total_oi. 만기 ATM OI 집중도(FRL: high ATM OI 일자 최강).
    - displacement_extent: |disp_pct|/disp_ref. 만기창 변위 크기(과확장일수록 반전 EV↑, fade 대상).

    generic 추출기엔 옵션-감마 차원 전무 → 엔진 emit.
    """
    out: Dict[str, float] = {}
    out["gex_expiry_proximity"] = _clamp01(1.0 - expiry_days / expiry_max) if expiry_max > 0 else 0.5
    out["atm_oi_concentration"] = _clamp01(atm_oi / total_oi) if total_oi > 0 else 0.5
    out["displacement_extent"] = _clamp01(abs(disp_pct) / disp_ref) if disp_ref > 0 else 0.5
    return out


def mtf_confluence_conditions(
    *,
    proximity: float,
    pullback_tol: float,
    rvol: float,
    min_rvol: float,
    rs_pct: Optional[float],
    rs_min_pct: float,
    side: str,
) -> Dict[str, float]:
    """MTFConfluenceSwing(4H+1H EMA 정렬 눌림 재개) graded 품질 — 측정봉 정확 emit.

    측정(엔진 게이트 임계 앵커 = 엔진-내부 env):
    - pullback_tightness: 1 − (proximity/pullback_tol). EMA20 근접도(가까울수록 강·역수, 게이트 경계→0).
    - rvol_expansion: rvol / (2×min_rvol). min_rvol→0.5, 2×→1.0 (트리거봉 거래량 확장).
    - rs_leadership: side-aware 상대강도 percentile. long=(pct−rs_min_pct)/(100−rs_min_pct),
      short=((100−pct)−rs_min_pct)/(100−rs_min_pct) — 게이트(long pct≥rs_min, short pct≤100−rs_min)와 정합.

    htf_trend_separation 은 엔진이 EMA 부호만 쓰고 graded gap 미계산 → "이미 계산됨" 위반이라 제외(3-key).
    """
    out: Dict[str, float] = {}
    out["pullback_tightness"] = (1.0 - _clamp01(proximity / pullback_tol)) if pullback_tol > 0 else 0.5
    out["rvol_expansion"] = _clamp01(rvol / (2.0 * min_rvol)) if min_rvol > 0 else 0.5
    denom = 100.0 - rs_min_pct
    if rs_pct is None or denom <= 0:
        out["rs_leadership"] = 0.5
    elif str(side).lower() == "long":
        out["rs_leadership"] = _clamp01((rs_pct - rs_min_pct) / denom)
    else:
        out["rs_leadership"] = _clamp01(((100.0 - rs_pct) - rs_min_pct) / denom)
    return out


__all__ = [
    "spring_bar_conditions",
    "mr_band_conditions",
    "swing_failure_conditions",
    "liquidation_recover_conditions",
    "crowded_squeeze_conditions",
    "fvg_conditions",
    "orderbook_gap_conditions",
    "crowd_fade_conditions",
    "spot_perp_cvd_conditions",
    "max_pain_pin_conditions",
    "gex_reversal_conditions",
    "mtf_confluence_conditions",
    "fade_sl_tp",
    "retest_reclaim_confirmed",
]


def fade_sl_tp(snapshot, candles: Sequence, atr_value: float, side: str
               ) -> Optional[Tuple[float, float, float]]:
    """fade geometry SL/TP — 4 fade 엔진(basis_extreme/crowd/spot_perp/max_pain) 공용 SSOT.

    ATR geometry: SL=신호캔들 극단 너머 sl_mult×ATR(wick 안쪽 노이즈 손절 회피), TP=RR 배수
    (SL 이 신호캔들 극단으로 확장돼도 R:R 보존). 반환 (stop_loss, tp1, tp2) 또는 None(risk<=0·부호검증 실패).
    레벨 SSOT 수렴 1-c: 4엔진 byte-identical 복붙을 여기로 수렴(거동 불변). apply_sltp_multiplier 후처리는 각 엔진 유지.
    """
    try:
        _th = _resolve_th(
            snapshot.symbol, "scalp",
            getattr(snapshot, "regime", "neutral"),
            vol_state=getattr(snapshot, "vol_state", None),
        )
        sl_mult = float(_th.get("atr_sl_mult", 1.30))
        tp1_mult = float(_th.get("atr_tp1_mult", 1.80))
        tp2_mult = float(_th.get("atr_tp2_mult", 3.00))
    except Exception:  # noqa: BLE001
        sl_mult, tp1_mult, tp2_mult = 1.30, 1.80, 3.00
    tp1_r = max(0.5, tp1_mult / sl_mult) if sl_mult > 0 else 1.38
    tp2_r = max(tp1_r, tp2_mult / sl_mult) if sl_mult > 0 else 2.31

    entry = float(candles[-1].close)
    last = candles[-1]
    last_high = float(getattr(last, "high", entry) or entry)
    last_low = float(getattr(last, "low", entry) or entry)

    if side == "short":
        stop_loss = max(entry + sl_mult * atr_value, last_high + 0.10 * atr_value)
        risk = stop_loss - entry
        if risk <= 0:
            return None
        take_profit_1 = entry - tp1_r * risk
        take_profit_2 = entry - tp2_r * risk
        if not (take_profit_2 <= take_profit_1 < entry < stop_loss):
            return None
    else:
        stop_loss = min(entry - sl_mult * atr_value, last_low - 0.10 * atr_value)
        risk = entry - stop_loss
        if risk <= 0:
            return None
        take_profit_1 = entry + tp1_r * risk
        take_profit_2 = entry + tp2_r * risk
        if not (stop_loss < entry < take_profit_1 <= take_profit_2):
            return None

    return stop_loss, take_profit_1, take_profit_2
