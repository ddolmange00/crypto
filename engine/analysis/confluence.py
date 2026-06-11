"""Confluence gate that combines chart, volatility, event, and book analysis."""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from typing import Mapping, Optional, Tuple

from engine.analysis.events import EventRiskReport, score_crypto_event_risk
from engine.analysis.ichimoku import compute_ichimoku, ichimoku_score_bonus
from engine.analysis.intraday_pattern import compute_intraday_score
from engine.analysis.ma_alignment import compute_ma_alignment
from engine.analysis.market_bias import MarketBiasReport, evaluate_market_bias
from engine.analysis.multi_timeframe import MultiTimeframeReport, analyze_multi_timeframe
from engine.analysis.orderbook import OrderbookReport, analyze_orderbook
from engine.analysis.regime import REGIME_BEAR, REGIME_BULL, REGIME_RANGE, RegimeReport, classify_regime
from engine.analysis.volatility import VolatilityReport, classify_volatility_regime
from engine.analysis.volume_profile import compute_volume_profile


MAX_ORDERBOOK_SCORE_IMPACT = 12


@dataclass(frozen=True)
class CryptoAnalysisReport:
    symbol: str
    multi_timeframe: MultiTimeframeReport
    volatility: VolatilityReport
    event_risk: EventRiskReport
    market_bias: MarketBiasReport
    orderbook: OrderbookReport
    regime: RegimeReport
    score: int
    verdict: str
    block_entry: bool
    block_long: bool
    block_short: bool
    reasons: Tuple[str, ...]
    # 비방향 *안전* 하드블록(volatility·event_risk·stand_down·tier1 event). block_long/short 의 안전
    # 성분 = bypass 불가(§16 B5 direction_block.has_safety_block SSOT). 기존 구성자 호환 위해 default False.
    hard_block: bool = False

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "multi_timeframe": self.multi_timeframe.to_dict(),
            "volatility": self.volatility.to_dict(),
            "event_risk": self.event_risk.to_dict(),
            "market_bias": self.market_bias.to_dict(),
            "orderbook": self.orderbook.to_dict(),
            "score": self.score,
            "regime": {
                "regime": self.regime.regime,
                "confidence": self.regime.confidence,
                "score": self.regime.score,
                "adx": self.regime.adx_value,
            },
            "verdict": self.verdict,
            "block_entry": self.block_entry,
            "block_long": self.block_long,
            "block_short": self.block_short,
            "hard_block": self.hard_block,
            "reasons": list(self.reasons),
        }


logger = logging.getLogger(__name__)


def _log_regime_direction_block(symbol: str, regime, suppressed_side: str) -> None:
    """B1 키스톤 observe (2026-06-11, §16): regime이 방향을 HARD-BLOCK(bear→block_long /
    bull→block_short, confluence.py 장세정책)하는 빈도·맥락 계측. **행동 불변**(block 은 그대로) —
    logger 만 추가. 이게 ~100% 숏의 코드근본(모든 zone/approach 게이트 상류서 방향강제)이라, demote
    (soft prior화) 전에 "얼마나·어느 regime서 어느 방향을 죽이나"를 데이터로 확정한다. support-long 은
    하락장도 +EV(+0.315%, support_bounce_study)라 blanket bear→block_long 은 EV 누수 의심.
    analyzer=scripts/analyze_regime_direction_block.py. demote(soft prior)는 cohort+Codex 후 별도 enforce.
    """
    if os.getenv("CRYPTO_REGIME_DIRECTION_BLOCK_OBSERVE", "1").strip().lower() in (
        "0", "false", "no", "off", ""
    ):
        return
    try:
        logger.info(
            "regime_direction_block symbol=%s regime=%s conf=%s suppressed=%s",
            symbol or "?", getattr(regime, "regime", "?"),
            getattr(regime, "confidence", "?"), suppressed_side,
        )
    except Exception:  # noqa: BLE001 — additive observe, 실패해도 분석 흐름 무영향
        pass


def analyze_snapshot(snapshot: object) -> CryptoAnalysisReport:
    symbol = str(getattr(snapshot, "symbol", "")).upper()
    candles_by_tf = {
        "15m": tuple(getattr(snapshot, "candles_15m", ()) or ()),
        "1h": tuple(getattr(snapshot, "candles_1h", ()) or ()),
    }
    candles_4h = tuple(getattr(snapshot, "candles_4h", ()) or ())
    candles_1d = tuple(getattr(snapshot, "candles_1d", ()) or ())
    if candles_4h:
        candles_by_tf["4h"] = candles_4h
    if candles_1d:
        candles_by_tf["1d"] = candles_1d
    multi_timeframe = analyze_multi_timeframe(candles_by_tf)
    volatility = classify_volatility_regime(
        tuple(getattr(snapshot, "candles_15m", ()) or ())
    )
    event_risk = score_crypto_event_risk(
        {
            "funding_rate": getattr(snapshot, "funding_rate", 0.0),
            "open_interest_change_pct": getattr(
                snapshot, "open_interest_change_pct", None
            ),
            "long_short_ratio": getattr(snapshot, "long_short_ratio", None),
            "liquidation_usdt": getattr(snapshot, "liquidation_usdt", None),
            "basis_pct": getattr(snapshot, "basis_pct", None),
            "news_sentiment": getattr(snapshot, "news_sentiment", None),
            "event_flags": getattr(snapshot, "event_flags", ()),
        }
    )
    market_bias = evaluate_market_bias(
        us_indices=getattr(snapshot, "us_indices", None),
        macro_events=tuple(getattr(snapshot, "macro_events", ()) or ()),
        earnings_events=tuple(getattr(snapshot, "earnings_events", ()) or ()),
        speech_events=tuple(getattr(snapshot, "speech_events", ()) or ()),
        social_events=tuple(getattr(snapshot, "social_events", ()) or ()),
        liquidity_context={
            "funding_rate": getattr(snapshot, "funding_rate", 0.0),
            "open_interest_change_pct": getattr(
                snapshot, "open_interest_change_pct", None
            ),
            "liquidation_usdt": getattr(snapshot, "liquidation_usdt", None),
        },
        volatility_context=volatility.to_dict(),
    )
    orderbook = analyze_orderbook(getattr(snapshot, "orderbook", None))

    score = 50 + int(round(multi_timeframe.weighted_score * 12))
    score += int(round(market_bias.score * 0.35))
    orderbook_score = 0
    if orderbook.signal == "strong_buy":
        orderbook_score = 10
    elif orderbook.signal == "buy":
        orderbook_score = 5
    elif orderbook.signal == "sell":
        orderbook_score = -7
    elif orderbook.signal == "strong_sell":
        orderbook_score = -12
    orderbook_score = max(
        -MAX_ORDERBOOK_SCORE_IMPACT,
        min(MAX_ORDERBOOK_SCORE_IMPACT, orderbook_score),
    )
    score += orderbook_score

    if volatility.zone == "quiet":
        score += 3
    elif volatility.zone == "elevated":
        score -= 3
    elif volatility.zone == "extreme":
        score -= 8
    elif volatility.zone == "crisis":
        score -= 15

    score -= event_risk.score // 5

    # ── MA 정·역배열 (Step 10, 정보 표시 only) ────────────────────────
    # 가산점 합산은 score에 반영 X — 백테스트에서 다른 가산과 충돌해 1h 회귀 발생.
    # reasons에만 표시하여 운영 시 시그널 품질 판단에 활용.
    ma_reason = ""
    candles_4h_seq = getattr(snapshot, "candles_4h", None) or ()
    if candles_4h_seq and len(candles_4h_seq) >= 125:
        ma = compute_ma_alignment([c.close for c in candles_4h_seq])
        if ma is not None and (ma.is_perfect_long or ma.is_perfect_short):
            tag = "정배열" if ma.is_perfect_long else "역배열"
            ma_reason = f"MA 4h {tag}"

    # ── Volume Profile (Step 10, 정보 표시 only) ────────────────────────
    vp_reason = ""
    candles_1h_seq = getattr(snapshot, "candles_1h", None) or ()
    if candles_1h_seq and len(candles_1h_seq) >= 20:
        vp = compute_volume_profile(candles_1h_seq, buckets=20)
        if vp is not None and vp.current_position != "in_value":
            vp_reason = f"VP {vp.current_position} POC={vp.poc:.2f}"

    # ── 일목균형표 보조 필터 가산 (Step 8) ──────────────────────────────
    # 1d 캔들 기준, 양쪽 가산 (block 없음)
    ichi_long_bonus = 0
    ichi_short_bonus = 0
    ichi_reason = ""
    candles_1d_seq = getattr(snapshot, "candles_1d", None) or ()
    if candles_1d_seq and len(candles_1d_seq) >= 78:   # 52+26 봉 최소
        ichi = compute_ichimoku(candles_1d_seq)
        if ichi is not None:
            ichi_long_bonus, ichi_short_bonus = ichimoku_score_bonus(ichi)
            if ichi_long_bonus or ichi_short_bonus:
                cloud_tag = "bull" if ichi.is_bullish_cloud else "bear"
                ichi_reason = f"ichimoku 1d {cloud_tag}_cloud +L{ichi_long_bonus}/+S{ichi_short_bonus}"

    # 일목 가산은 양/음 평균을 score에 반영 (block_long/short 결정 후 reasons에 명시)
    # 현재 score는 long 기준이므로 long_bonus만 우선 가산 (단, bear regime일 때는 short_bonus)
    score += ichi_long_bonus   # confluence.score는 롱 기준
    # short 가산은 reasons에만 기록 (실제 short 시그널 엔진은 별도 점수 사용)

    # ── Intraday 시간대 패턴 가산 (Step 14) ────────────────────────────
    last_candle = None
    candles_15m = getattr(snapshot, "candles_15m", None) or ()
    if candles_15m:
        last_candle = candles_15m[-1]
    candle_ts = getattr(last_candle, "timestamp", None) if last_candle else None
    intraday = compute_intraday_score(now=candle_ts) if candle_ts else None
    intraday_reason = ""
    if intraday is not None:
        # 양방향 동일 정책 — long_bonus 사용
        score += intraday.score_long_bonus
        if intraday.score_long_bonus != 0 or intraday.is_weekend:
            intraday_reason = f"intraday {intraday.session}"

    # ── Tier-1 무료 stack hooks (microstructure / macro_bias / events) ─
    # 모두 snapshot 의 *선택적* attribute 로만 동작 — 미장착 시 no-op.
    tier1_reasons: list = []
    tier1_block_long = False
    tier1_block_short = False
    tier1_block_entry_event = False

    # IMP-057: VWAP 위치 → 계층별 score 가산 (BTC=±15, Major=±10, Small=±5)
    if _env_flag("CRYPTO_VWAP_SCORE_ENABLED", default=True):
        try:
            from engine.analysis.vwap import compute_vwap
            from engine.signal.tier_classifier import classify_symbol_tier as _cts
            _candles_15m_vwap = getattr(snapshot, "candles_15m", None) or ()
            if len(_candles_15m_vwap) >= 10:
                _vwap_v = compute_vwap(_candles_15m_vwap)
                if _vwap_v is not None:
                    _tier_vwap = _cts(symbol)
                    _vwap_max = {"btc": 15, "major_alt": 10, "small_alt": 5}.get(_tier_vwap, 5)
                    # 가격이 VWAP 위: 롱 유리 +max, 아래: 롱 불리 -max (절반 감쇠 적용)
                    _last_close = getattr(_candles_15m_vwap[-1], "close", None)
                    if _last_close is not None:
                        _vwap_gap_pct = (_last_close - _vwap_v.vwap) / _vwap_v.vwap * 100
                        # ±2σ 이내에서 선형 스케일링; 2σ 초과는 cap
                        # VWAPValue.sigma 직접 속성 없음 → upper_1sigma - vwap 가 1σ
                        _vwap_sigma = (_vwap_v.upper_1sigma - _vwap_v.vwap)
                        if _vwap_sigma <= 0:
                            _vwap_sigma = max(abs(_vwap_v.vwap) * 0.005, 1.0)
                        _gap_in_sigma = (_last_close - _vwap_v.vwap) / _vwap_sigma
                        _vwap_score = int(round(max(-1.0, min(1.0, _gap_in_sigma / 2.0)) * _vwap_max))
                        score += _vwap_score
                        if abs(_vwap_score) >= 3:
                            _pos_tag = "위" if _vwap_score > 0 else "아래"
                            tier1_reasons.append(
                                f"VWAP[{_tier_vwap}] {_pos_tag} {_vwap_gap_pct:+.2f}% → {_vwap_score:+d}pt"
                            )
        except (NameError, AttributeError, ImportError):
            # 코드버그(vwap/tier_classifier rename→ImportError, VWAPValue 계약 드리프트→
            # AttributeError 등)는 ERROR 로 명시 표면화(0-A·per-case). re-raise 는 안 함:
            # VWAP 는 confluence score 의 additive 컴포넌트라 re-raise 시 전체 score 빌더가
            # 죽는다(컴포넌트-격리 설계 보존). ⚠️ TypeError/ValueError/ZeroDivisionError 는
            # narrow 안 함 — compute_vwap/division 이 데이터(빈·0 vwap)에서 낼 수 있어 graceful.
            # silent 0 degrade(VWAP 위치 score 누락)를 데이터 실패로 오분류하던 것 차단.
            import logging
            logging.getLogger(__name__).error(
                "VWAP score CODE BUG (not data) — component dropped (silent 0)"
            )
        except Exception:  # noqa: BLE001 — 데이터/parse 실패(빈 vwap·0除算 등)는 graceful 0
            pass

    micro = getattr(snapshot, "microstructure", None)
    if micro and _env_flag("CRYPTO_MICROSTRUCTURE_ENABLED", default=True):
        # IMP-055: 계층별 차등 마이크로스트럭처 스코어링
        from engine.signal.tiered_micro_scorer import score_micro_by_tier
        from engine.signal.tier_classifier import classify_symbol_tier
        _micro_tier = classify_symbol_tier(symbol)
        ms_score, ms_reason, ms_side_pref = score_micro_by_tier(micro, _micro_tier)
        score += ms_score
        if ms_reason:
            tier1_reasons.append(ms_reason)
        # 강한 micro side → 반대 방향 보조 차단은 하지 않는다 (스캘핑 양방향 유지).
        _ = ms_side_pref

    # NOTE: macro_bias / events 훅 — MarketSnapshot에 해당 필드가 없으므로 항상 None.
    # 향후 snapshot에 macro_bias: dict, events: list 필드 추가 시 자동 활성화되는 확장 포인트.
    # (현재 macro_events·us_indices 등은 evaluate_market_bias()로 별도 처리됨 — 라인 92~106)
    macro = getattr(snapshot, "macro_bias", None)
    if macro and _env_flag("CRYPTO_MACRO_BIAS_ENABLED", default=True):
        m_score_long, m_score_short, m_reason, m_block_long, m_block_short = _score_macro_bias(macro)
        score += m_score_long  # confluence.score 는 롱 기준
        if m_reason:
            tier1_reasons.append(m_reason)
        tier1_block_long = tier1_block_long or m_block_long
        tier1_block_short = tier1_block_short or m_block_short

    events_data = getattr(snapshot, "events", None)
    if events_data and _env_flag("CRYPTO_EVENT_GATE_ENABLED", default=True):
        ev_block, ev_size_mult, ev_reason = _score_events(events_data)
        if ev_block:
            tier1_block_entry_event = True
        if ev_reason:
            tier1_reasons.append(ev_reason)
        # entry_size_multiplier 는 신호엔진 단에서 소비 — confluence 점수에는 미반영.
        _ = ev_size_mult

    score = max(0, min(100, score))

    # ── 장세 판별 (Step 11) ────────────────────────────────────────────
    regime = classify_regime(snapshot)

    # ── block_long / block_short 분리 ──────────────────────────────────
    # stand_down: 방향 무관 전면 차단
    stand_down = market_bias.posture == "stand_down"
    hard_block = (
        volatility.block_entry
        or event_risk.block_entry
        or stand_down
        or tier1_block_entry_event
    )

    block_long = (
        hard_block
        or market_bias.block_long
        or multi_timeframe.verdict in {"BEAR_ALIGNED", "DEAD_CAT"}
        or tier1_block_long
    )
    block_short = hard_block or market_bias.block_short or tier1_block_short

    # 장세 정책 적용 (memory/feedback_high_return.md):
    # - bull → 숏 추가 차단
    # - bear → 롱 추가 차단
    # - range → 양방향 허용 (기존 그대로)
    if regime.regime == REGIME_BULL and regime.confidence in ("high", "medium"):
        block_short = True
        _log_regime_direction_block(symbol, regime, "short")   # B1 observe (행동 불변)
    elif regime.regime == REGIME_BEAR and regime.confidence in ("high", "medium"):
        block_long = True
        _log_regime_direction_block(symbol, regime, "long")    # B1 observe (행동 불변 — 100%숏 근본 계측)

    # block_entry는 양방향 모두 막힐 때만 True (하위 호환)
    block_entry = block_long and block_short

    reasons_long: list = []
    reasons_short: list = []
    shared_reasons: list = []

    for r in tier1_reasons:
        if r:
            shared_reasons.append(r)
    if tier1_block_entry_event:
        shared_reasons.append("event gate (Tier-1)")
    if intraday_reason:
        shared_reasons.append(intraday_reason)
    if ichi_reason:
        shared_reasons.append(ichi_reason)
    if ma_reason:
        shared_reasons.append(ma_reason)
    if vp_reason:
        shared_reasons.append(vp_reason)
    if stand_down:
        shared_reasons.append("market bias stand-down")
    if volatility.block_entry:
        shared_reasons.append(volatility.reason)
    if event_risk.block_entry:
        shared_reasons.append(f"event gate {event_risk.gate}")
    if not stand_down and market_bias.block_long:
        reasons_long.append(f"market bias favors {market_bias.preferred_side}")
    if multi_timeframe.verdict in {"BEAR_ALIGNED", "DEAD_CAT"}:
        reasons_long.append(f"MTF {multi_timeframe.verdict}")
    if not stand_down and market_bias.block_short:
        reasons_short.append(f"market bias favors {market_bias.preferred_side}")
    # strong_sell orderbook: 롱 차단, 숏에는 무관
    if orderbook.signal == "strong_sell":
        reasons_long.append("strong sell-side orderbook pressure")
    # 장세 사유
    if regime.regime == REGIME_BULL and regime.confidence != "low":
        reasons_short.append(f"regime BULL ({regime.confidence})")
    elif regime.regime == REGIME_BEAR and regime.confidence != "low":
        reasons_long.append(f"regime BEAR ({regime.confidence})")

    all_reasons = shared_reasons + reasons_long + reasons_short
    if not all_reasons:
        all_reasons.append(multi_timeframe.recommendation)

    # verdict는 롱 기준 — 숏 신호 엔진은 block_short만 참조
    if block_long:
        verdict = "BLOCK"
    elif score >= 75 and multi_timeframe.verdict == "BULL_ALIGNED":
        verdict = "STRONG_LONG"
    elif score >= 60:
        verdict = "ALLOW_LONG"
    elif score >= 45:
        verdict = "WAIT"
    else:
        verdict = "AVOID"

    return CryptoAnalysisReport(
        symbol=symbol,
        multi_timeframe=multi_timeframe,
        volatility=volatility,
        event_risk=event_risk,
        market_bias=market_bias,
        orderbook=orderbook,
        regime=regime,
        score=score,
        verdict=verdict,
        block_entry=block_entry,
        block_long=block_long,
        block_short=block_short,
        reasons=tuple(all_reasons),
        hard_block=hard_block,   # §16 B5: 안전 하드블록 노출(tier1 event 포함 — has_safety_block SSOT)
    )


# ----------------------------------------------------------------------
# Tier-1 free-stack helpers (microstructure / macro_bias / events)
# ----------------------------------------------------------------------

def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _score_microstructure(
    micro: Mapping[str, object],
) -> Tuple[int, str, str]:
    """Map microstructure aggregate to a long-side score delta + reason.

    Returns ``(score_delta, reason, side_pref)``. ``score_delta`` is added
    to the long-biased ``confluence.score`` (positive favors long).

    OBI + TFI **confluence boost** (academic recommendation, ★★★ report 5.3):
    Order Book Imbalance has a high single-source false-positive rate (book
    spoofing). When OBI and Trade Flow Imbalance agree on the same non-neutral
    side, the *additional* OBI+TFI contribution is doubled (2x) on top of the
    base ``net_strength`` impact. When only one of the two fires, no extra
    boost (single-source penalty is implicit: it stays at base weighting).
    Caps the total micro impact at ±10 points (vs ±6 base) so a fully aligned
    OBI+TFI+other-signal can register but still cannot dominate the chart.
    """
    net_side = str(micro.get("net_side", "neutral"))
    try:
        net_strength = float(micro.get("net_strength", 0.0) or 0.0)
    except (TypeError, ValueError):
        net_strength = 0.0

    base_max = 6
    boost_max = 4  # additional headroom reserved for OBI+TFI confluence

    obi = micro.get("obi") if isinstance(micro, Mapping) else None
    tfi = micro.get("tfi") if isinstance(micro, Mapping) else None
    obi_side = ""
    tfi_side = ""
    obi_strength = 0.0
    tfi_strength = 0.0
    if isinstance(obi, Mapping):
        obi_side = str(obi.get("signal_side", "neutral"))
        try:
            obi_strength = float(obi.get("strength", 0.0) or 0.0)
        except (TypeError, ValueError):
            obi_strength = 0.0
    if isinstance(tfi, Mapping):
        tfi_side = str(tfi.get("signal_side", "neutral"))
        try:
            tfi_strength = float(tfi.get("strength", 0.0) or 0.0)
        except (TypeError, ValueError):
            tfi_strength = 0.0

    confluence_ok = (
        obi_side == tfi_side and obi_side in ("long", "short")
    )

    boost_extra = 0
    boost_tag = ""
    if confluence_ok:
        combined = min(1.0, (obi_strength + tfi_strength) / 2.0)
        # Doubled extra contribution on top of base.
        boost_extra = int(round(combined * boost_max))
        if obi_side == "short":
            boost_extra = -boost_extra
        boost_tag = f" +OBI/TFI confluence {obi_side}"

    if net_side == "long":
        delta = int(round(net_strength * base_max))
        delta += max(0, boost_extra) if confluence_ok and obi_side == "long" else 0
        if delta:
            reason = f"micro net=long ({net_strength:.2f}){boost_tag if obi_side == 'long' else ''}"
        else:
            reason = ""
        return delta, reason, "long"
    if net_side == "short":
        delta = -int(round(net_strength * base_max))
        delta += min(0, boost_extra) if confluence_ok and obi_side == "short" else 0
        if delta:
            reason = f"micro net=short ({net_strength:.2f}){boost_tag if obi_side == 'short' else ''}"
        else:
            reason = ""
        return delta, reason, "short"

    # net_side neutral — OBI+TFI confluence alone can still register a small
    # tilt (when net_strength happens to round to 0 but confluence is solid).
    if confluence_ok and boost_extra:
        side_pref = "long" if boost_extra > 0 else "short"
        return boost_extra, f"OBI/TFI confluence {side_pref}", side_pref
    return 0, "", "neutral"


def _score_macro_bias(
    macro: Mapping[str, object],
) -> Tuple[int, int, str, bool, bool]:
    """Map macro_bias dict to score deltas + soft block flags.

    Returns ``(long_score_delta, short_score_delta, reason, block_long, block_short)``.

    Policy:
    * ``risk_regime == "OFF"``         → -5 long, +3 short, no hard block
      (chart-level signals can still trade against the macro).
    * ``risk_regime == "ON"``          → +5 long, -3 short.
    * ``dxy_pressure == "STRONG_DOLLAR"`` → -3 long (crypto inverse to USD).
    * ``dxy_pressure == "WEAK_DOLLAR"``   → +3 long.
    * ``yield_pressure == "RISING"``      → -2 long.
    * No hard block flags — macro is contextual only, never an entry kill.
    """
    risk_regime = str(macro.get("risk_regime", "NEUTRAL"))
    dxy_pressure = str(macro.get("dxy_pressure", "NEUTRAL"))
    yield_pressure = str(macro.get("yield_pressure", "NEUTRAL"))

    long_delta = 0
    short_delta = 0
    parts: list = []

    if risk_regime == "ON":
        long_delta += 5
        short_delta -= 3
        parts.append("risk-on")
    elif risk_regime == "OFF":
        long_delta -= 5
        short_delta += 3
        parts.append("risk-off")

    if dxy_pressure == "STRONG_DOLLAR":
        long_delta -= 3
        parts.append("DXY+")
    elif dxy_pressure == "WEAK_DOLLAR":
        long_delta += 3
        parts.append("DXY-")

    if yield_pressure == "RISING":
        long_delta -= 2
        parts.append("yields+")
    elif yield_pressure == "FALLING":
        long_delta += 1
        parts.append("yields-")

    reason = f"macro {' '.join(parts)}" if parts else ""
    # Tier-1 macro never hard-blocks — it shifts probabilities.
    return long_delta, short_delta, reason, False, False


def _score_events(
    events: object,
) -> Tuple[bool, float, str]:
    """Apply event-gate policy from an `events` payload on the snapshot.

    Accepts either:

    * a dict with pre-computed ``{"block_entry": bool, "size_multiplier": float,
      "reason": str}`` — used by tests / pre-built scanners; OR
    * a list/tuple of event dicts in the schema returned by
      :func:`engine.event_calendar.upcoming_events` — in which case the
      module helpers are consulted.
    """
    # Pre-aggregated payload
    if isinstance(events, Mapping):
        block = bool(events.get("block_entry", False))
        try:
            size_mult = float(events.get("size_multiplier", 1.0) or 1.0)
        except (TypeError, ValueError):
            size_mult = 1.0
        reason = str(events.get("reason", "")) or ("event block" if block else "")
        return block, size_mult, reason

    # Raw event list
    try:
        from engine.event_calendar import (
            entry_size_multiplier as _ev_size,
            should_block_entry as _ev_block,
        )
    except Exception:  # pragma: no cover — circular safety
        return False, 1.0, ""

    if not isinstance(events, (list, tuple)):
        return False, 1.0, ""

    block, ev = _ev_block(events=events)
    if block and ev is not None:
        return True, 1.0, f"event block ({ev.get('event', '')})"
    size_mult, ev = _ev_size(events=events)
    if size_mult != 1.0 and ev is not None:
        return False, size_mult, f"event vol-catch ×{size_mult:.2f}"
    return False, 1.0, ""
