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

from typing import Dict, Optional


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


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


__all__ = [
    "spring_bar_conditions",
    "mr_band_conditions",
    "swing_failure_conditions",
    "liquidation_recover_conditions",
    "crowded_squeeze_conditions",
    "fvg_conditions",
    "orderbook_gap_conditions",
]
