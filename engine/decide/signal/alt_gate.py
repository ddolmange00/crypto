"""IMP-052: 3-tier Alt-coin Gate — BTC / Major-alt / Small-alt 전략 분기.

계층 분류:
  - BTC tier    : BTCUSDT — 게이트 없음 (챔피언 시그널 그대로 통과)
  - Major-alt   : ETHUSDT / SOLUSDT / XRPUSDT / BNBUSDT
                  → BTC 방향 정렬 게이트 (misalign + score < 70 → block)
  - Small-alt   : 그 외 모든 심볼
                  → alt_score 종합 게이트 (grade C 또는 block_entry → block)

핵심 API:
    evaluate_alt_gate(signal, snapshot, btc_snapshot) → AltGateResult

BTC 방향은 btc_snapshot.candles_15m 마지막 2봉 close 차이로 추론.
    - 5분봉 없을 경우 15m 마지막 봉 → 직전 봉 가격 변화로 대체.
    - btc_snapshot이 None이면 "neutral" (gate 미발동).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal
from engine.decide.signal.alt_specific.btc_alignment import get_btc_direction
from engine.decide.signal.alt_specific.sector_map import get_sector
from engine.decide.signal.alt_specific.alt_score import compute_alt_score, AltSignalResult
from engine.decide.signal.alt_specific.alt_relative_strength import compute_alt_btc_rs  # IMP-056
from engine.decide.signal.tier_classifier import classify_symbol_tier, TIER_BTC, TIER_MAJOR_ALT  # IMP-055
from engine.execute.execution.trade_style_policy import normalize_style  # S2-b: style SSOT

logger = logging.getLogger(__name__)

# ── 계층 정의 — SSOT: engine/decide/signal/tier_classifier.py ──────────────────────

# Major-alt: BTC 역방향 + signal score 이 임계값 미만이면 block
_MAJOR_ALT_BTC_MISALIGN_SCORE_THRESHOLD = 70
# IMP-056: RS 상승 중이면 BTC 역방향이어도 완화된 임계값 (독주 패턴)
_MAJOR_ALT_RS_UP_MISALIGN_THRESHOLD = 60
# IMP-056: RS 하락 중이면 BTC 방향 정렬 임계값 강화
_MAJOR_ALT_RS_DOWN_MISALIGN_THRESHOLD = 80

# Small-alt: grade C → block
_SMALL_ALT_BLOCK_GRADES = frozenset({"C"})


# ── 결과 dataclass ─────────────────────────────────────────────────────────────

@dataclass
class AltGateResult:
    """evaluate_alt_gate() 반환값."""
    symbol: str
    tier: str                    # "btc" / "major_alt" / "small_alt"
    passed: bool                 # True → 진입 허용
    block_reason: str            # "" if passed
    alt_score_result: Optional[AltSignalResult] = None  # small_alt 전용 (None otherwise)
    # IMP-282 (P5): 차단 사유의 범주 라벨 (gate_policy 3단 분류용). "" if passed.
    # 숫자 파싱 없이 reason 의 안정 토큰으로 분류 → drop/shadow/execute 매핑.
    block_kind: str = ""
    # IMP-282 (P5 핫픽스): EXECUTE 후보(score_low/btc_misalign)의 연속 margin.
    # ratio=value/threshold 로 deep-miss(score 0)를 execute 에서 제외(데이터 오염 방지).
    # min-floor 의미(값 클수록 통과 근접). 미상이면 None → 보수적 shadow.
    block_value: Optional[float] = None
    block_threshold: Optional[float] = None


# ── 내부 헬퍼 ─────────────────────────────────────────────────────────────────

def _classify_block_kind(reason: str) -> str:
    """차단 reason → 범주 라벨 (IMP-282 3단 분류용). 안정 토큰 매칭(숫자 파싱 X).

    범주: orderflow_opposite(방향 반대) / funding_extreme(군집 극단) / squeeze(숏스퀴즈) /
          liquidity(스프레드·거래대금·청산·오더북결측) / rvol_low(거래량 임계) /
          score_low(점수 임계) / btc_misalign(BTC 방향) / grade_c(복합 저품질) / other.
    ⚠️ 순서 중요: squeeze reason 에 'rvol' 포함 → squeeze 를 rvol 보다 먼저 검사.
    """
    r = (reason or "").lower()
    if not r:
        return ""
    if "orderflow_misaligned" in r:
        return "orderflow_opposite"
    if "funding_extreme" in r:
        return "funding_extreme"
    if "squeeze" in r:
        return "squeeze"
    if ("spread" in r or "quote_vol" in r or "liquidation_risk" in r
            or "orderflow_unavailable" in r):
        return "liquidity"
    if "rvol" in r:
        return "rvol_low"
    if "entry_score_min" in r or "low_score" in r:
        return "score_low"
    if "btc_misalign" in r:  # major_alt_btc_misalign / btc_misaligned
        return "btc_misalign"
    if "grade_c" in r or "grade=c" in r:
        return "grade_c"
    return "other"


def _score_low_margin(signal: Any, snapshot: Any):
    """score_low 차단의 (score, entry_score_min) 재계산 (helper 와 동일 입력, 무변경).

    IMP-282 핫픽스 margin 용. 실패 시 (None, None) — 보수적 shadow 유도.
    """
    try:
        from engine.infra.policy.tier_policy_resolver import resolve_tier_policy
        sym = signal.symbol.upper()
        style = getattr(signal, "trade_style", "scalp") or "scalp"
        regime = getattr(snapshot, "regime", "neutral") or "neutral"
        policy = resolve_tier_policy(sym, style=style, regime=regime)
        score = float(getattr(signal, "analysis_score", 0) or 0)
        return score, float(policy.entry_score_min)
    except Exception:  # noqa: BLE001
        return None, None


# _classify_tier → tier_classifier.classify_symbol_tier 으로 위임 (IMP-055 SSOT 통합)
def _classify_tier(symbol: str) -> str:
    return classify_symbol_tier(symbol)


def _get_btc_direction_from_snapshot(btc_snapshot: Optional[MarketSnapshot]) -> str:
    """btc_snapshot의 15m 캔들에서 BTC 방향 추론.

    마지막 봉 close (현재) vs 직전 봉 close (약 15분 전) 비교.
    btc_alignment.get_btc_direction()의 5분 임계(0.15%)와 동일 로직 사용.
    15m 봉 가격 차이이므로 실제 5m 임계보다 완화됨을 감안해 동일 함수 사용.
    """
    if btc_snapshot is None:
        return "neutral"
    candles = btc_snapshot.candles_15m
    if not candles or len(candles) < 2:
        return "neutral"
    now_price = candles[-1].close
    prev_price = candles[-2].close
    oi_change = btc_snapshot.open_interest_change_pct
    return get_btc_direction(now_price, prev_price, oi_change)


def _compute_rvol(snapshot: MarketSnapshot, lookback: int = 20) -> Optional[float]:
    """현재 봉 거래량 / 직전 lookback봉 평균 거래량."""
    candles = snapshot.candles_15m
    if not candles or len(candles) < 2:
        return None
    current_vol = candles[-1].volume
    prior = candles[-(lookback + 1):-1] if len(candles) >= lookback + 1 else candles[:-1]
    if not prior:
        return None
    avg_vol = sum(c.volume for c in prior) / len(prior)
    if avg_vol <= 0:
        return None
    return current_vol / avg_vol


def _compute_spread_pct(snapshot: MarketSnapshot) -> Optional[float]:
    """orderbook에서 bid-ask spread 비율 산출."""
    ob = snapshot.orderbook
    if ob is None:
        return None
    bids = ob.get("bid_prices", [])
    asks = ob.get("ask_prices", [])
    if not bids or not asks:
        return None
    best_bid = bids[0]
    best_ask = asks[0]
    mid = (best_bid + best_ask) / 2.0
    if mid <= 0:
        return None
    return (best_ask - best_bid) / mid


def _compute_tfi(snapshot: MarketSnapshot) -> Optional[float]:
    """Taker Flow Imbalance: (ask_vol_sum - bid_vol_sum) / total_vol.

    ask_volumes = taker sell 압력 (마켓 매도 = ask 소진)
    bid_volumes = taker buy 압력  (마켓 매수 = bid 소진)
    TFI = (bid_vol - ask_vol) / (bid_vol + ask_vol)
        > 0 → taker buy 우세 (long 유리)
        < 0 → taker sell 우세 (short 유리)
    """
    ob = snapshot.orderbook
    if ob is None:
        return None
    ask_vols = ob.get("ask_volumes", [])
    bid_vols = ob.get("bid_volumes", [])
    if not ask_vols or not bid_vols:
        return None
    ask_sum = sum(ask_vols)
    bid_sum = sum(bid_vols)
    total = ask_sum + bid_sum
    if total <= 0:
        return None
    return (bid_sum - ask_sum) / total


def _compute_recent_quote_volume(snapshot: MarketSnapshot, lookback: int = 4) -> Optional[float]:
    """Phase 2-D: 최근 N봉 quote volume (close * volume) 합 (USDT 단위).

    candles_15m 기준 default lookback=4 → 약 1시간. 작은 알트의 일시적
    빈 봉(거래량 0) 회피 + 단발 급등 노이즈 회피.
    """
    candles = snapshot.candles_15m
    if not candles:
        return None
    tail = candles[-lookback:] if len(candles) >= lookback else candles
    if not tail:
        return None
    total = 0.0
    for c in tail:
        if c.close > 0 and c.volume > 0:
            total += c.close * c.volume
    return total if total > 0 else None


def _compute_obi(snapshot: MarketSnapshot, levels: int = 5) -> Optional[float]:
    """Phase 2-D: orderbook bid-ask volume imbalance.

    OBI = (bid_sum - ask_sum) / (bid_sum + ask_sum) ∈ [-1, +1]
        > 0 → bid 우세 (롱 유리)
        < 0 → ask 우세 (숏 유리)
    """
    ob = snapshot.orderbook
    if ob is None:
        return None
    bids = ob.get("bid_volumes", [])[:levels]
    asks = ob.get("ask_volumes", [])[:levels]
    if not bids or not asks:
        return None
    bid_sum = sum(float(v) for v in bids if v)
    ask_sum = sum(float(v) for v in asks if v)
    total = bid_sum + ask_sum
    if total <= 0:
        return None
    return (bid_sum - ask_sum) / total


def _is_phase_2d_hard_gate_enabled() -> bool:
    """Phase 2-D: small-alt event-momentum hard gate 활성. default ON."""
    import os as _os
    return _os.getenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    import os as _os
    raw = _os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _short_rvol_floor_override() -> Optional[float]:
    """IMP-269: short 전용 rvol floor override (env). 미설정 시 None(= long floor 그대로).

    근거(shadow 671건 분석 2026-05-31): small-alt **short** 의 rvol_low 차단 cohort 가
    rvol 버킷 무관하게 양의 EV([0,0.5) +0.094% / [0.5,0.8) +0.003% / [0.8,1.0) +0.407%,
    전체 566건 WR48% avgPnL +0.073%) → short 에선 rvol 이 EV 변별력 없음. floor 가 +EV 숏을
    구조적으로 막음(하락장 bleed-short 는 거래량 없이도 흐름). long 은 펌프 확인용으로 유지.
    """
    import os as _os
    raw = _os.getenv("CRYPTO_PHASE_2D_MIN_RVOL_SHORT")
    if raw is None or raw.strip() == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _phase_2d_min_rvol(side: str = "long") -> float:
    import os as _os
    if side == "short":
        ov = _short_rvol_floor_override()
        if ov is not None:
            return ov
    if _os.getenv("CRYPTO_PHASE_2D_MIN_RVOL") is not None:
        return _env_float("CRYPTO_PHASE_2D_MIN_RVOL", 1.5)
    return _env_float("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", 1.5)


# ── S2-b: phase-2d 타이밍/미시구조 게이트 style-aware (STYLE_SEPARATION_DESIGN P1-1) ──
# rvol·orderflow·spread 는 *장중 타이밍 확증* 게이트로, 예측 지평이 보유 horizon 이 길어질수록
# 빠르게 감쇠한다(IMP-269: rvol short EV 변별력 0; BOT_ON 검증: rvol 이 정당 swing short 차단,
# MFE +1.89%). 따라서 enforcement weight 를 scalp(완전)→day(절반)→swing(면제)로 단조 감소시킨다
# — StyleSpec/leverage_policy/triple_barrier 가 쓰는 동일 단조 보간 원칙(S1 안전망 단조성 테스트와 정합).
# scalp=1.0 → 기존 scalp 거동 byte-identical(회귀 무변). 품질·안전 게이트(quote_vol·liquidation·
# tier_policy)는 style-blind 유지(이 weight 미적용). 값은 0-A 보간 기본값 + env override(TBD-data P5).
_PHASE_2D_TIMING_WEIGHT_DEFAULTS = {"scalp": 1.0, "day": 0.5, "swing": 0.0}


def _phase_2d_timing_weight(style: Optional[str]) -> float:
    """style → 타이밍 게이트 enforcement weight (1.0=full scalp, 0.0=면제/bypass).

    미상 style → 'scalp'(=가장 엄격, fail-safe: 모름이 게이트를 *느슨하게* 만들지 않음).
    env override: CRYPTO_PHASE_2D_TIMING_WEIGHT_{SCALP|DAY|SWING}. [0,1] clamp.
    """
    import os as _os
    s = normalize_style(style) or "scalp"
    default = _PHASE_2D_TIMING_WEIGHT_DEFAULTS[s]
    raw = _os.getenv(f"CRYPTO_PHASE_2D_TIMING_WEIGHT_{s.upper()}")
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return default


def _orderflow_aligned(
    *,
    side: str,
    obi: Optional[float],
    tfi: Optional[float],
    min_obi_align: float,
    min_tfi_align: float,
) -> bool:
    """True if OBI or TFI confirms the intended entry side."""
    if side == "long":
        return (
            (obi is not None and obi >= min_obi_align) or
            (tfi is not None and tfi >= min_tfi_align)
        )
    if side == "short":
        return (
            (obi is not None and obi <= -min_obi_align) or
            (tfi is not None and tfi <= -min_tfi_align)
        )
    return False


def _evaluate_small_alt_hard_gate(
    signal: TradeSignal,
    snapshot: MarketSnapshot,
) -> tuple[bool, str]:
    """Phase 2-D — Small-alt event-momentum hard gate.

    PHASE_STATUS.md Phase 2-D 완료 조건:
    "Small alts use an event-momentum hard gate combining RVOL, quote volume,
     spread stability, orderbook/TFI alignment, and liquidation-risk checks."

    검사 항목:
      1. RVOL >= min_threshold
      2. quote_volume_recent (최근 1h quote vol) >= min_threshold
      3. spread_stability (현재 spread <= max_threshold)
      4. orderflow alignment (OBI 또는 TFI sign이 side와 일치)
      5. liquidation risk: adverse large liquidation 차단
      6. tier_policy.tier == small_alt (tier sanity; P1b: entry_score_min 방향-편향 veto 제거)

    Returns:
        (passed, block_reason) — passed=True 이면 block_reason="".
    """
    sym = signal.symbol
    side = signal.side
    # S2-b: 타이밍/미시구조 게이트(rvol·orderflow·spread)에만 style timing-weight 적용. 품질·안전
    # 게이트(quote_vol·liquidation)는 weight 미적용. (tier_policy 는 weight 안 받지만 자체
    # entry_score_min 으로 이미 style-aware.) unknown style → scalp(가장 엄격, fail-safe).
    trade_style = normalize_style(getattr(signal, "trade_style", None)) or "scalp"
    timing_w = _phase_2d_timing_weight(trade_style)

    # 1) RVOL — event momentum 증거. 누락도 차단한다. (IMP-269: short 전용 floor 분리)
    #    S2-b: weight 로 완화(swing w=0 → min_rvol=0 → bypass; scalp w=1 → 무변).
    min_rvol = _phase_2d_min_rvol(side) * timing_w
    if min_rvol > 0:
        rvol = _compute_rvol(snapshot)
        if rvol is None or rvol < min_rvol:
            return False, (
                f"phase_2d_hard_gate: rvol "
                f"{(rvol or 0):.2f}x < min {min_rvol:.2f}x"
            )

    # 2) quote_volume_recent — 시장 유동성 절대값 검증
    min_quote_vol = _env_float("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", 1_000_000.0)
    if min_quote_vol > 0:
        recent_qv = _compute_recent_quote_volume(snapshot, lookback=4)
        if recent_qv is None or recent_qv < min_quote_vol:
            return False, (
                f"phase_2d_hard_gate: quote_vol "
                f"{(recent_qv or 0):.0f} < min {min_quote_vol:.0f} USDT (1h)"
            )

    # 3) spread_stability — 호가 스프레드 안정성 (즉시 체결 가능성)
    #    S2-b: ceiling 이므로 weight 가 줄면 한도를 *완화*(base/w). swing(w=0) → 전면 면제(즉시
    #    체결 정밀도가 multi-day 타겟엔 무의미). scalp(w=1) → base 그대로(무변).
    max_spread_pct = _env_float("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", 0.001)
    if timing_w <= 0:
        max_spread_pct = 0.0  # swing 면제
    elif max_spread_pct > 0:
        max_spread_pct = max_spread_pct / timing_w
    if max_spread_pct > 0:
        spread = _compute_spread_pct(snapshot)
        if spread is None:
            return False, "phase_2d_hard_gate: spread_unavailable (orderbook missing)"
        if spread > max_spread_pct:
            return False, (
                f"phase_2d_hard_gate: spread "
                f"{spread * 100:.3f}% > max {max_spread_pct * 100:.3f}%"
            )

    # 4) orderflow alignment — OBI 또는 TFI 중 하나가 side와 일치해야 한다.
    #    S2-b: floor 이므로 weight 로 *완화*(base×w). swing(w=0) → 둘 다 0 → 아래 if False → bypass.
    #    default 연쇄(tfi default=obi)는 scaling 前에 해소해 scalp byte-identical 유지.
    base_obi_align = _env_float("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", 0.1)
    base_tfi_align = _env_float("CRYPTO_SMALL_ALT_MIN_TFI_ALIGN", base_obi_align)
    min_obi_align = base_obi_align * timing_w
    min_tfi_align = base_tfi_align * timing_w
    if min_obi_align > 0 or min_tfi_align > 0:
        obi = _compute_obi(snapshot, levels=5)
        tfi = _compute_tfi(snapshot)
        if obi is None and tfi is None:
            return False, "phase_2d_hard_gate: orderflow_unavailable (OBI/TFI missing)"
        if not _orderflow_aligned(
            side=side,
            obi=obi,
            tfi=tfi,
            min_obi_align=max(0.0, min_obi_align),
            min_tfi_align=max(0.0, min_tfi_align),
        ):
            return False, (
                f"phase_2d_hard_gate: orderflow_misaligned "
                f"side={side} obi={(obi if obi is not None else 0):+.3f} "
                f"tfi={(tfi if tfi is not None else 0):+.3f}"
            )

    # 5) liquidation-risk — 큰 adverse liquidation 은 small-alt 진입 차단.
    liq_threshold = _env_float("CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT", 250_000.0)
    if liq_threshold > 0:
        liq_usdt = snapshot.liquidation_usdt
        try:
            liq_abs = abs(float(liq_usdt or 0.0))
        except (TypeError, ValueError):
            liq_abs = 0.0
        if liq_abs >= liq_threshold:
            liq_signal = _derive_liquidation_signal(snapshot)
            adverse = (
                (side == "long" and liq_signal == "long") or
                (side == "short" and liq_signal == "short") or
                liq_signal not in ("long", "short")
            )
            if adverse:
                return False, (
                    f"phase_2d_hard_gate: liquidation_risk "
                    f"{liq_abs:.0f} >= {liq_threshold:.0f} side={side} signal={liq_signal}"
                )

    # 6) tier_policy approval — small_alt authority(tier sanity)만. ⭐P1b(2026-06-29) entry_score_min
    #    방향-편향 score veto 제거(도리#1): analysis_score 는 confluence 방향점수(강세정렬↑/역추세↓)라
    #    절대 cutoff = de-facto directional veto("지지선 반전 롱" 사멸). 이 veto 는 fire-time zone_aux 가
    #    'score_low' penalty 로 소비(gate_score 감점) → 제거 시 그 감점 소멸(scout size↑). 진입 score
    #    권위 = executor cond_sat(IMP-255 side-neutral) + grade scout(P1a). 여기선 tier 정합성만 검증.
    #    (side-neutral 품질은 위 1~5 = rvol/quote_vol/spread/orderflow/liquidation 가 담당.)
    try:
        from engine.decide.signal.tier_classifier import TIER_SMALL_ALT
        from engine.infra.policy.tier_policy_resolver import resolve_tier_policy
        style = getattr(signal, "trade_style", "scalp") or "scalp"
        regime = getattr(snapshot, "regime", "neutral") or "neutral"
        policy = resolve_tier_policy(sym, style=style, regime=regime)
        if policy.tier != TIER_SMALL_ALT:
            return False, (
                f"phase_2d_hard_gate: tier_policy_unexpected_tier "
                f"{policy.tier} for {sym}"
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[phase_2d] tier_policy resolve failed %s: %s", sym, exc)
        # tier_policy 미작동 = 안전하게 차단 (보수)
        return False, f"phase_2d_hard_gate: tier_policy_error:{exc.__class__.__name__}"

    return True, ""


def _derive_liquidation_signal(snapshot: MarketSnapshot) -> Optional[str]:
    """liquidation_usdt 부호로 청산 방향을 판정한다.

    MarketSnapshot 생성 경로의 부호 정책:
      - 양수: long liquidation
      - 음수: short liquidation
      - 0/None/invalid: neutral
    """
    liq = snapshot.liquidation_usdt
    try:
        liq_value = float(liq or 0.0)
    except (TypeError, ValueError):
        return "neutral"
    if liq_value > 0:
        return "long"
    if liq_value < 0:
        return "short"
    return "neutral"

# ── 공개 API ──────────────────────────────────────────────────────────────────

def evaluate_alt_gate(
    signal: TradeSignal,
    snapshot: MarketSnapshot,
    btc_snapshot: Optional[MarketSnapshot],
) -> AltGateResult:
    """3-tier alt gate 평가.

    Parameters
    ----------
    signal
        챔피언 엔진이 발화한 TradeSignal.
    snapshot
        해당 심볼의 현재 MarketSnapshot.
    btc_snapshot
        BTC MarketSnapshot. BTC 방향 추론에 사용.
        None이면 BTC 방향 = "neutral" (대신 gate 미발동).

    Returns
    -------
    AltGateResult
        passed=True → 진입 허용, passed=False → 차단 (block_reason 포함).
    """
    sym = signal.symbol.upper()
    tier = _classify_tier(sym)

    # ── BTC tier: 항상 통과 ──────────────────────────────────────────────────
    if tier == "btc":
        return AltGateResult(
            symbol=sym,
            tier="btc",
            passed=True,
            block_reason="",
        )

    # ── Major-alt tier: BTC 방향 + Alt/BTC 상대강도 게이트 ─────────────────────
    if tier == "major_alt":
        btc_direction = _get_btc_direction_from_snapshot(btc_snapshot)
        side = signal.side

        # IMP-056: Alt/BTC 15분봉 상대강도 계산
        rs_result = compute_alt_btc_rs(
            snapshot.candles_15m,
            btc_snapshot.candles_15m if btc_snapshot is not None else [],
        )

        # RS 상태에 따라 임계값 동적 조정
        # - RS 상승(독주): BTC 역방향이어도 완화 (BTC 횡보 중 알트 독주 패턴 허용)
        # - RS 하락(약세): BTC 방향 정렬 요구 강화 (BTC 하락 시 더 쉽게 블록)
        if rs_result.trend == "up":
            threshold = _MAJOR_ALT_RS_UP_MISALIGN_THRESHOLD   # 60 (완화)
        elif rs_result.trend == "down":
            threshold = _MAJOR_ALT_RS_DOWN_MISALIGN_THRESHOLD  # 80 (강화)
        else:
            threshold = _MAJOR_ALT_BTC_MISALIGN_SCORE_THRESHOLD  # 70 (기본)

        btc_misaligned = (
            (side == "long" and btc_direction == "down") or
            (side == "short" and btc_direction == "up")
        )

        # ⭐P1b(2026-06-29): major_alt btc_misalign + analysis_score veto 제거(G1 0-fill·도리#1).
        # BTC 방향 vs side 는 *방향성*(side 입력) → hard-veto 금지(방향은 S/R 이 결정, BTC/regime/MTF 는
        # confluence.score 소프트 가중만). 과거: btc 역방향 + 방향-편향 score<thresh = 하드차단 = "BTC 하락 중
        # 알트 롱"(역추세 좋은자리) 사멸. 이제 기록만(zone_aux 도 btc_misalign=기록만, 도리#1 정합).
        if btc_misaligned and signal.analysis_score < threshold:
            logger.info(
                "[alt_gate] OBSERVE(no-veto) %s %s — major_alt_btc_misalign: btc=%s, "
                "rs=%s(%s%%), side=%s, score=%s, thresh=%s",
                sym, side, btc_direction, rs_result.trend,
                rs_result.rs_5bar_change_pct, side, signal.analysis_score, threshold,
            )

        logger.debug(
            "[alt_gate] PASS %s %s (major_alt, btc=%s, rs=%s, score=%d)",
            sym, side, btc_direction, rs_result.trend, signal.analysis_score,
        )
        return AltGateResult(
            symbol=sym,
            tier="major_alt",
            passed=True,
            block_reason="",
        )

    # ── Small-alt tier: 종합 alt_score 게이트 ────────────────────────────────
    btc_direction = _get_btc_direction_from_snapshot(btc_snapshot)
    side = signal.side

    # Phase 2-D (2026-05-25): event-momentum hard gate — default ON.
    # RVOL / quote_vol / spread / OBI-or-TFI / liquidation / tier_policy 모두 통과해야 진행.
    if _is_phase_2d_hard_gate_enabled():
        _hard_passed, _hard_reason = _evaluate_small_alt_hard_gate(signal, snapshot)
        if not _hard_passed:
            logger.info("[alt_gate] BLOCK %s %s — %s", sym, side, _hard_reason)
            _hk = _classify_block_kind(_hard_reason)
            # IMP-282 핫픽스: score_low 만 margin 공급(deep score-miss execute 제외).
            _hv, _ht = _score_low_margin(signal, snapshot) if _hk == "score_low" else (None, None)
            return AltGateResult(
                symbol=sym,
                tier="small_alt",
                passed=False,
                block_reason=_hard_reason,
                block_kind=_hk,
                block_value=_hv,
                block_threshold=_ht,
            )

    rvol = _compute_rvol(snapshot)

    # S2-b: legacy IMP-058 vol gate 도 phase-2d 와 동일 timing weight 를 적용(두 rvol 게이트 일관).
    # 이게 실제 rvol 차단(3.0x, phase-2d 1.5x 보다 엄격)이라 phase-2d 만 면제하면 swing 이 여기서 막힘
    # (Codex S2 / BOT_ON: NEAR/ADA swing short rvol 차단). swing w=0 → 0 → bypass; scalp w=1 → 무변.
    _vol_timing_w = _phase_2d_timing_weight(normalize_style(getattr(signal, "trade_style", None)) or "scalp")

    # IMP-058: Small-alt 거래량 3x 하드블록 (잡알트 핵심 필터)
    # 레포트 근거: "20봉 평균 대비 3배 이상" 필수 조건
    import os as _os
    _small_alt_vol_enabled = _os.getenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1") not in ("0", "false")
    _small_alt_vol_min_x = _env_float("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", 3.0)
    # IMP-269: short 전용 rvol floor override (phase_2d 와 동일 — 두 게이트 일관).
    if side == "short":
        _ov = _short_rvol_floor_override()
        if _ov is not None:
            _small_alt_vol_min_x = _ov
    _small_alt_vol_min_x *= _vol_timing_w  # S2-b: style 완화/면제
    if _small_alt_vol_enabled and _small_alt_vol_min_x > 0:
        if rvol is not None and rvol < _small_alt_vol_min_x:
            _vol_reason = (
                f"small_alt_vol_gate: rvol={rvol:.2f}x < {_small_alt_vol_min_x:.1f}x (20봉 평균)"
            )
            logger.info("[alt_gate] BLOCK %s %s — %s", sym, side, _vol_reason)
            return AltGateResult(
                symbol=sym,
                tier="small_alt",
                passed=False,
                block_reason=_vol_reason,
                block_kind=_classify_block_kind(_vol_reason),
            )

    # IMP-058: Small-alt 숏 스퀴즈 방어
    # 잡알트 숏은 스퀴즈 위험 — 급등(RVOL>5) + BTC 중립 이상이면 숏 차단
    _small_alt_short_guard = _os.getenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "1") not in ("0", "false")
    if _small_alt_short_guard and side == "short":
        _squeeze_risk = (
            (rvol is not None and rvol >= 5.0) and  # 거래량 폭발 중
            btc_direction in ("up", "neutral")        # BTC 약세 아님
        )
        if _squeeze_risk:
            _squeeze_reason = (
                f"small_alt_short_squeeze_risk: rvol={rvol:.2f}x >= 5x, btc={btc_direction}"
            )
            logger.info("[alt_gate] BLOCK %s %s — %s", sym, side, _squeeze_reason)
            return AltGateResult(
                symbol=sym,
                tier="small_alt",
                passed=False,
                block_reason=_squeeze_reason,
                block_kind=_classify_block_kind(_squeeze_reason),
            )

    spread_pct = _compute_spread_pct(snapshot)
    tfi = _compute_tfi(snapshot)
    liquidation_signal = _derive_liquidation_signal(snapshot)
    sector = get_sector(sym)
    # sector_aligned: BTC 방향과 섹터 동반 여부 — 방향 정렬되면 True
    sector_aligned: Optional[bool]
    if sector is None:
        sector_aligned = None
    elif btc_direction == "neutral":
        sector_aligned = None
    else:
        # 단순 정렬: long+up / short+down
        sector_aligned = (
            (side == "long" and btc_direction == "up") or
            (side == "short" and btc_direction == "down")
        )

    alt_result: AltSignalResult = compute_alt_score(
        symbol=sym,
        rvol=rvol,
        oi_change_pct=snapshot.open_interest_change_pct,
        liquidation_signal=liquidation_signal,
        btc_direction=btc_direction,
        side=side,
        funding_rate=snapshot.funding_rate,
        sector_aligned=sector_aligned,
        spread_pct=spread_pct,
        tfi=tfi,
    )

    blocked = alt_result.block_entry or alt_result.grade in _SMALL_ALT_BLOCK_GRADES
    block_reason = ""
    if blocked:
        if alt_result.block_entry:
            block_reason = f"small_alt_block: {alt_result.block_reason}"
        else:
            block_reason = (
                f"small_alt_grade_c: total_score={alt_result.total_score:.1f}, "
                f"grade={alt_result.grade}"
            )
        logger.info("[alt_gate] BLOCK %s %s — %s", sym, side, block_reason)
    else:
        logger.debug(
            "[alt_gate] PASS %s %s (small_alt, grade=%s, score=%.1f)",
            sym, side, alt_result.grade, alt_result.total_score,
        )

    return AltGateResult(
        symbol=sym,
        tier="small_alt",
        passed=not blocked,
        block_reason=block_reason,
        alt_score_result=alt_result,
        block_kind=_classify_block_kind(block_reason) if blocked else "",
    )
