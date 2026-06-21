"""Daily directional bias report.

Aggregates all macro signals into a single daily verdict:
  LONG_FAVORED   — conditions favor long positions today
  SHORT_FAVORED  — conditions favor short positions today
  NEUTRAL        — no clear directional edge
  STAND_DOWN     — high-risk event day, avoid new positions

Designed to run once before the US market open (22:30 KST) and be
broadcast via Telegram as a morning briefing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyBiasReport:
    verdict: str                   # LONG_FAVORED | SHORT_FAVORED | NEUTRAL | STAND_DOWN
    confidence: str                # HIGH | MEDIUM | LOW
    score: int                     # composite score (-100 to +100)
    reasons: Tuple[str, ...]
    caution_windows: Tuple[str, ...]  # time windows to avoid entries
    generated_at: str              # ISO-8601 UTC
    components: Dict[str, int]

    def to_telegram_message(self) -> str:
        emoji = {
            "LONG_FAVORED": "📈",
            "SHORT_FAVORED": "📉",
            "NEUTRAL": "↔️",
            "STAND_DOWN": "🚫",
        }.get(self.verdict, "❓")
        conf_label = {"HIGH": "높음", "MEDIUM": "보통", "LOW": "낮음"}.get(self.confidence, self.confidence)
        lines = [
            f"{emoji} <b>오늘의 방향성: {self.verdict}</b>",
            f"신뢰도: {conf_label} | 점수: {self.score:+d}",
            "",
            "<b>핵심 근거:</b>",
        ]
        for reason in self.reasons[:6]:
            lines.append(f"• {reason}")
        if self.caution_windows:
            lines.append("")
            lines.append("<b>주의 시간대:</b>")
            for window in self.caution_windows:
                lines.append(f"⚠️ {window}")
        lines.append(f"\n생성: {self.generated_at[:16]} UTC")
        return "\n".join(lines)


# 뉴스/소셜의 daily_bias(추세) 기여 절대 캡 — verdict 가 regime/grade tier 에 영향하므로 뉴스가
# 단독으로 추세 verdict 를 흔들지 못하게(도리#1: 뉴스=소프트 맥락). FAVORED 임계(±15)보다 작게.
_NEWS_TREND_CAP = 10


def generate_daily_bias(
    us_indices: Optional[Dict[str, Any]] = None,
    macro_events: Optional[List[Dict[str, Any]]] = None,
    earnings_events: Optional[List[Dict[str, Any]]] = None,
    social_events: Optional[List[Dict[str, Any]]] = None,
    btc_candles_4h: Optional[List[Any]] = None,
    btc_candles_1d: Optional[List[Any]] = None,
    *,
    fetch_live_market_data: bool = True,
) -> DailyBiasReport:
    """Generate today's directional bias report.

    All inputs are optional — the report degrades gracefully with
    lower confidence when data is missing.
    """
    now = datetime.now(timezone.utc)
    score = 0
    reasons: List[str] = []
    caution_windows: List[str] = []
    components: Dict[str, int] = {}
    stand_down = False

    # ------------------------------------------------------------------
    # 1. US indices direction
    # ------------------------------------------------------------------
    if us_indices:
        nasdaq_chg = float(us_indices.get("nasdaq_change_pct") or 0)
        sp500_chg = float(us_indices.get("sp500_change_pct") or 0)
        vix_level = float(us_indices.get("vix_level") or 0)
        risk_move = nasdaq_chg * 0.6 + sp500_chg * 0.4

        if risk_move >= 1.5:
            pts = 30
            score += pts
            components["us_indices"] = pts
            reasons.append(f"나스닥/S&P500 강한 상승 ({nasdaq_chg:+.2f}% / {sp500_chg:+.2f}%)")
        elif risk_move >= 0.5:
            pts = 15
            score += pts
            components["us_indices"] = pts
            reasons.append(f"미국 지수 상승 ({nasdaq_chg:+.2f}%)")
        elif risk_move <= -1.5:
            pts = -30
            score += pts
            components["us_indices"] = pts
            reasons.append(f"나스닥/S&P500 강한 하락 ({nasdaq_chg:+.2f}% / {sp500_chg:+.2f}%)")
        elif risk_move <= -0.5:
            pts = -15
            score += pts
            components["us_indices"] = pts
            reasons.append(f"미국 지수 하락 ({nasdaq_chg:+.2f}%)")

        if vix_level >= 30:
            pts = -20
            score += pts
            components["vix_extreme"] = pts
            reasons.append(f"VIX 극단적 공포 수준 ({vix_level:.1f})")
            stand_down = True
        elif vix_level >= 20:
            pts = -10
            score += pts
            components["vix_elevated"] = pts
            reasons.append(f"VIX 상승 ({vix_level:.1f}) — 변동성 주의")

    # ------------------------------------------------------------------
    # 2. Macro event calendar
    # ------------------------------------------------------------------
    if macro_events:
        for event in macro_events:
            name = str(event.get("name") or "")
            impact = int(event.get("impact") or 1)
            minutes = float(event.get("minutes_to_release") or 9999)
            direction = str(event.get("direction") or "")
            surprise = float(event.get("surprise_score") or 0)

            if impact >= 4 and 0 <= minutes <= 4 * 60:
                # Upcoming high-impact event today
                release_utc_str = _minutes_to_utc_str(now, minutes)
                caution_windows.append(
                    f"{name} — {release_utc_str} (±2시간 신규 진입 자제)"
                )
                stand_down = True
                reasons.append(f"오늘 {name} 발표 예정")

            if direction == "risk_on" and minutes < 0:
                pts = min(20, 8 + impact * 3)
                score += pts
                components["macro_surprise"] = components.get("macro_surprise", 0) + pts
                reasons.append(f"{name} 서프라이즈 — risk-on ({surprise:+.2f})")
            elif direction == "risk_off" and minutes < 0:
                pts = -min(20, 8 + impact * 3)
                score += pts
                components["macro_surprise"] = components.get("macro_surprise", 0) + pts
                reasons.append(f"{name} 미스 — risk-off ({surprise:+.2f})")

    # ------------------------------------------------------------------
    # 3. Earnings events
    # ------------------------------------------------------------------
    if earnings_events:
        for event in earnings_events:
            ticker = str(event.get("ticker") or "")
            direction = str(event.get("direction") or "")
            minutes = float(event.get("minutes_to_release") or 9999)
            surprise_pct = float(event.get("surprise_pct") or 0)

            if 0 <= minutes <= 24 * 60:
                release_utc_str = _minutes_to_utc_str(now, minutes)
                caution_windows.append(f"{ticker} 어닝 — {release_utc_str}")
                reasons.append(f"오늘 {ticker} 실적 발표 예정")

            if direction == "risk_on" and minutes < 0:
                pts = 15 if ticker == "NVDA" else 10
                score += pts
                components["earnings"] = components.get("earnings", 0) + pts
                reasons.append(f"{ticker} 어닝 비트 (+{surprise_pct:.1f}%) — 시장 강세 기대")
            elif direction == "risk_off" and minutes < 0:
                pts = -15 if ticker == "NVDA" else -10
                score += pts
                components["earnings"] = components.get("earnings", 0) + pts
                reasons.append(f"{ticker} 어닝 미스 ({surprise_pct:.1f}%) — 시장 약세 우려")

    # ------------------------------------------------------------------
    # 4. Social shocks
    # ------------------------------------------------------------------
    if social_events:
        _MAX_SOCIAL_AGE_MINUTES = 90
        _social_pts = 0
        for event in social_events:
            # TTL 만료 체크: timestamp 기준 90분 초과 이벤트 무시
            ts_str = event.get("timestamp")
            if ts_str:
                try:
                    ts_text = str(ts_str).strip().replace("Z", "+00:00")
                    ts_dt = datetime.fromisoformat(ts_text)
                    if ts_dt.tzinfo is None:
                        ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                    age_minutes = (now - ts_dt).total_seconds() / 60
                    ttl = float(event.get("ttl_minutes") or _MAX_SOCIAL_AGE_MINUTES)
                    if age_minutes < 0 or age_minutes > max(ttl, _MAX_SOCIAL_AGE_MINUTES):
                        logger.debug("Social event out of fresh window (%.0f min): %s", age_minutes, event)
                        continue
                except Exception:
                    # 신선도 검증 불가(timestamp 파싱 실패) → fail-closed: stale 누설 방지 위해 제외.
                    logger.debug("Social event timestamp unparseable, skipping: %s", event)
                    continue

            speaker = str(event.get("speaker") or "")
            direction = str(event.get("direction") or "")
            impact = int(event.get("impact") or 1)
            sentiment = float(event.get("sentiment") or 0)
            headline = str(event.get("headline") or "")[:80]

            if direction == "risk_on" and abs(sentiment) >= 0.5:
                _social_pts += 6 + impact * 2
                reasons.append(f"{speaker or '소셜'} 강세 발언: {headline}")
            elif direction == "risk_off" and abs(sentiment) >= 0.5:
                _social_pts -= 6 + impact * 2
                reasons.append(f"{speaker or '소셜'} 약세 발언: {headline}")
        # [뉴스 소비모델 2026-06-15, 도리#1] 뉴스/소셜의 추세(daily_bias) 기여를 ±_NEWS_TREND_CAP 로 캡.
        # daily_bias.verdict 는 regime_from_bias_verdict→regime/grade tier 에 영향(진입 영향) → 뉴스가
        # *단독으로* verdict 를 흔들면 안 됨(뉴스=소프트 추세맥락이지 방향 결정 아님). 캡<FAVORED 임계(±15)
        # = 뉴스 단독으로 NEUTRAL↔FAVORED 못 넘김. 과거 무캡(다건 합산 ±48 가능)이 verdict 좌우 가능했음.
        _social_pts = max(-_NEWS_TREND_CAP, min(_NEWS_TREND_CAP, _social_pts))
        if _social_pts:
            score += _social_pts
            components["social"] = components.get("social", 0) + _social_pts

    # ------------------------------------------------------------------
    # 5. BTC chart trend (4h + 1d)
    # ------------------------------------------------------------------
    if btc_candles_4h and len(btc_candles_4h) >= 20:
        trend_pts = _btc_trend_score(btc_candles_4h, "4h")
        score += trend_pts
        if trend_pts > 0:
            components["btc_4h"] = trend_pts
            reasons.append(f"BTC 4h 상승추세 확인 (점수: +{trend_pts})")
        elif trend_pts < 0:
            components["btc_4h"] = trend_pts
            reasons.append(f"BTC 4h 하락추세 (점수: {trend_pts})")

    if btc_candles_1d and len(btc_candles_1d) >= 20:
        trend_pts = _btc_trend_score(btc_candles_1d, "1d")
        score += trend_pts
        if trend_pts > 0:
            components["btc_1d"] = trend_pts
            reasons.append(f"BTC 일봉 상승추세 (점수: +{trend_pts})")
        elif trend_pts < 0:
            components["btc_1d"] = trend_pts
            reasons.append(f"BTC 일봉 하락추세 (점수: {trend_pts})")

    # ------------------------------------------------------------------
    # Live market-data sections (BTC.D / basis / cross-exchange) — task #9:
    # these call *current* network endpoints; skipped in backtest to avoid
    # lookahead contamination + infeasible per-bar fetches.
    # ------------------------------------------------------------------
    if fetch_live_market_data:
        # --- BTC 도미넌스 자금순환 단계 (Step 5) ---
        try:
            from engine.observe.analysis.btc_dominance import (
                PHASE_ALT_SEASON,
                PHASE_BTC_STRONG,
                PHASE_ETH_STRONG,
                PHASE_MAJOR_ALT,
                fetch_and_classify,
            )
            phase = fetch_and_classify()
            if phase is not None:
                # 단계별 BTC bias 가산 (BTC long을 가산/감점)
                phase_score_map = {
                    PHASE_BTC_STRONG: (10, "BTC 도미넌스 강세 → BTC long 우호"),
                    PHASE_ETH_STRONG: (4, "BTC→ETH 자금 이동 (2단계)"),
                    PHASE_MAJOR_ALT: (0, "메이저 알트 확산 (3단계) — BTC 중립"),
                    PHASE_ALT_SEASON: (-8, "알트시즌 — BTC 자금 빠짐"),
                }
                pts, msg = phase_score_map.get(phase.phase, (0, ""))
                if pts != 0:
                    score += pts
                    components["btc_dominance"] = pts
                    reasons.append(f"{msg} (BTC.D {phase.btc_dominance_pct:.1f}%, 점수 {pts:+d})")
                else:
                    reasons.append(f"BTC.D {phase.btc_dominance_pct:.1f}% — {phase.phase}")
        except (NameError, ImportError) as exc:
            # 코드버그(btc_dominance/coingecko 모듈·심볼 rename→ImportError, 상수 오타→
            # NameError)는 외부데이터로 발생 불가 = 순수 코드버그 → ERROR 로 **명시 표면화**
            # (과거 timedelta 동형, 'fetch skipped' 로 위장돼 BTC.D score 누락이 데이터
            # 실패처럼 보이던 것 차단). ⚠️ 단 re-raise 는 안 한다(0-A·per-case·Codex S1):
            # 이 블록은 generate_daily_bias 의 컴포넌트-격리 try 중 하나라 re-raise 시
            # 리포트 전체가 죽고, _morning_bias_loop(bot.py:4057, 네트워크 보호용 정당
            # broad)가 삼켜 daily_bias_verdict 가 stale/None → STAND_DOWN 진입게이트가
            # fail-OPEN 된다. 컴포넌트 1개(BTC.D ±score) drop 이 게이트 상실보다 안전 →
            # loud-graceful(crash X, 그러나 silent/오분류 X).
            import logging
            logging.getLogger(__name__).error(
                "BTC dominance CODE BUG (not a data failure) — component dropped: %s", exc
            )
        except Exception as exc:  # noqa: BLE001 — 외부 API/데이터 실패는 무시 (graceful degradation)
            import logging
            logging.getLogger(__name__).warning("BTC dominance fetch skipped: %s", exc)

        # --- Step 17: Basis (perp/spot) + Cross-Exchange (Coinbase / 김프) ---
        try:
            from engine.observe.scanner.basis_monitor import compute_basis
            basis = compute_basis("BTCUSDT")
            if basis is not None:
                pts = basis.long_bonus   # long_bonus가 양수이면 long_favored 가산
                if pts != 0:
                    score += pts
                    components["basis"] = pts
                    reasons.append(
                        f"perp basis {basis.basis_pct:+.2f}% ({basis.state}, 점수 {pts:+d})"
                    )
        except Exception as exc:
            import logging
            logging.getLogger(__name__).debug("basis fetch skipped: %s", exc)

        try:
            from engine.observe.scanner.cross_exchange import compute_cross_exchange
            cross = compute_cross_exchange()
            if cross is not None:
                pts = cross.long_bonus
                if pts != 0 or cross.state != "normal":
                    score += pts
                    components["cross_exchange"] = pts
                    kp = (
                        f"김프 {cross.kimchi_premium_pct:+.2f}%"
                        if cross.kimchi_premium_pct is not None else ""
                    )
                    cp = (
                        f"Coinbase프리미엄 {cross.coinbase_premium_pct:+.2f}%"
                        if cross.coinbase_premium_pct is not None else ""
                    )
                    reasons.append(
                        f"교차거래소 [{cross.state}] {kp} {cp} (점수 {pts:+d})"
                    )
        except Exception as exc:
            import logging
            logging.getLogger(__name__).debug("cross-exchange fetch skipped: %s", exc)

    # ------------------------------------------------------------------
    # Verdict
    # ------------------------------------------------------------------
    score = max(-100, min(100, score))

    if stand_down:
        verdict = "STAND_DOWN"
        confidence = "HIGH"
    elif score >= 35:
        verdict = "LONG_FAVORED"
        confidence = "HIGH" if score >= 55 else "MEDIUM"
    elif score <= -35:
        verdict = "SHORT_FAVORED"
        confidence = "HIGH" if score <= -55 else "MEDIUM"
    elif score >= 15:
        verdict = "LONG_FAVORED"
        confidence = "LOW"
    elif score <= -15:
        verdict = "SHORT_FAVORED"
        confidence = "LOW"
    else:
        verdict = "NEUTRAL"
        confidence = "LOW"

    if not reasons:
        reasons.append("데이터 불충분 — 기본값 NEUTRAL")

    return DailyBiasReport(
        verdict=verdict,
        confidence=confidence,
        score=score,
        reasons=tuple(reasons),
        caution_windows=tuple(caution_windows),
        generated_at=now.isoformat(),
        components=components,
    )


def _btc_trend_score(candles: List[Any], timeframe: str) -> int:
    """Simple EMA-based trend score for BTC candles."""
    try:
        closes = [float(getattr(c, "close", 0) or 0) for c in candles]
        if len(closes) < 20:
            return 0
        ema20 = _ema(closes, 20)
        ema50 = _ema(closes, 50) if len(closes) >= 50 else None
        price = closes[-1]
        score = 0
        weight = 15 if timeframe == "1d" else 10
        if price > ema20:
            score += weight
        else:
            score -= weight
        if ema50 is not None:
            if ema20 > ema50:
                score += weight
            else:
                score -= weight
        return score
    except Exception:  # noqa: BLE001
        return 0


def _ema(values: List[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2 / (period + 1)
    result = values[0]
    for v in values[1:]:
        result = v * k + result * (1 - k)
    return result


def _minutes_to_utc_str(now: datetime, minutes: float) -> str:
    from datetime import timedelta
    target = now + timedelta(minutes=minutes)
    return target.strftime("%H:%M UTC")
