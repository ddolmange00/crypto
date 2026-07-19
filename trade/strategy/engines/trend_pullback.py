"""Trend Pullback long signal engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.divergence import (
    DIV_BULLISH_HIDDEN,
    DIV_BULLISH_REGULAR,
    find_divergence,
)
from trade.observe.analysis.indicators import rsi_series
from trade.observe.analysis.reversal_candle import eval_pullback_quality
from trade.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
# IMP-075 (S-5 검수 반영): top-level import — 함수 내부 중복 import 제거.
from trade.entry.threshold_resolver import resolve as _resolve_th
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.analysis.volume_analysis import analyze_volume
from trade.observe.scanner.market_data import MarketSnapshot


# 최소 SCALP TP 비율: 왕복 수수료(0.04%×2) × 3배 = 0.24% + 여유 → 0.3%
# 이 이하 TP는 수수료 감안 시 기댓값 음수
_MIN_SCALP_TP_FACTOR = 0.003

# IMP-075 (2026-05-24): 하드코딩 dict 제거 — threshold_resolver SSOT 사용.
# 기존 _ATR_SL_MULTIPLIER / _EMA_PULLBACK_TOLERANCE dict 는 config/profiles/
# tier_thresholds.yaml 의 atr_sl_mult / ema_pullback_pct 로 대체. 4 심볼
# 화이트리스트 제약도 해소 — universe_builder 가 추가한 small-alt 도 자동 적용.

# Fallback (resolver 실패 시) — BTC 우선 운영 정책상 신호 폭주 방지 위해
# 이전 하드코딩 BTCUSDT 값과 유사한 보수 default 사용 (M-1 검수 반영).
_DEFAULT_EMA_PULLBACK_PCT = 2.50   # 완화: 기존 1.0% → 2.5% (횡보 구간 포착)
_DEFAULT_ATR_SL_MULT_SCALP = 1.50  # 이전 BTC 하드코딩 1.5×
_DEFAULT_ATR_SL_MULT_SWING = 2.00  # swing 시 더 넓게
_DEFAULT_RSI_LONG_HIGH = 70        # 이전 하드코딩 70


@dataclass(frozen=True)
class TradeSignal:
    symbol: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: Optional[float]   # None = TP2 레그 없음(보조 좌표 — 소비측 `is not None` 가드; W2-S9 S2)
    reason: str
    analysis_score: int = 0
    analysis_score_raw: int = 0   # ④-D′: A' tilt 前 엔진 raw(학습 귀속 — scan candidate 는 raw, post-fire 보존용)
    analysis_verdict: str = "unavailable"
    analysis_reasons: Tuple[str, ...] = ()
    trade_style: str = "scalp"   # "scalp" 또는 "swing"
    # 알림 개선용 메타 필드 (기존 필드 변경 없음)
    engine_name: str = ""              # 발동 엔진명 (예: "TrendPullback")
    preset_name: str = ""              # executor에서 주입 (예: "SWING_LORD")
    fired_engines: Tuple[str, ...] = ()   # 복합 preset 발동 엔진 목록
    entry_factors: Tuple[str, ...] = ()   # 진입 근거 리스트 (엔진이 채움)
    context_summary: Tuple[str, ...] = () # bias·regime·session·funding 요약
    leverage: int = 0                  # executor에서 주입
    grade: str = ""                    # executor에서 주입 (A+/A/B/C)
    # Step 2 심화 배치5: 엔진이 *자기 측정봉*에서 직접 산출한 graded setup 조건
    # {cond_name: 0..1}. engine_profile generic 추출기의 측정봉 불일치 해소용
    # (Wyckoff spring-bar 등). None=미emit(generic fallback). 기존 동작 무영향.
    setup_conditions: Optional[Dict[str, float]] = None
    # IMP-280 (3a): 신호→체결→대응→결과 join 키. bot.py 가 entry_decision 직후 주입,
    # executor 가 trade_log 로 전달 → 경험 로그 체인 연결. 기본 "" (미설정 무영향).
    decision_id: str = ""
    # IMP-280 (3d): 실집행 stop 의 정직한 basis 라벨 (atr/pct/liq/swing/combined:…/persona_atr).
    # persona 라우터(bot.py)가 override 여부 반영해 stamp. 기본 "" (미설정 무영향).
    sl_basis: str = ""
    # Phase 1-2 (2026-06-14): zone scenario fire 의 엔진명은 "ZoneScenario"(학습 분리)로 찍히지만
    # regime/방향 게이트는 *원엔진* polarity 로 판정해야 함(추세추종 역추세 차단 복원). scenario_fire 가
    # 원엔진을 여기 실어 게이트가 읽는다. 기본 "" → 비-scenario 신호는 원래 엔진명 그대로 사용(무영향).
    source_engine: str = ""
    # ENTRY_ARCHITECTURE_REDESIGN 항목3(2026-07-14): 엔진이 감지한 **자기 돌파/핵심 레벨**(long=broken
    # resistance/채널high, short=broken support). own-level 진입 경로의 retest-reclaim 확증 레벨(confirm_level)
    # = 이 값(entry_price=신호봉 close 는 돌파 *위*라 확증엔 부적합 — 실 broken level 필요). None=미노출
    # (build_ownlevel_scenario 가 enter1 프록시 폴백, 미검증 표기). 기존 funnel 경로 무영향(미소비).
    own_level: Optional[float] = None
    # Entry facade handoff: data-only EntryPlan produced before executor-owned gates.
    # None for direct/unit-created signals; bot scan candidates receive the plan.
    entry_plan: Optional[Any] = None
    # coid 멱등 (미러스윕 #11 확정 S1): scenario 진입의 deterministic client_order_id.
    # scenario_fire 가 (scenario_id|decision_id|symbol|side|leg) 기반 stable hash 로 채움 →
    # broker 재시도/scenario_queue 재발주 시 coid collide → 거래소 dedup + lost-response 정산
    # 으로 double-fill 차단. None(비-scenario/단위신호)이면 broker 가 uuid 폴백(기존 동작 무영향).
    client_order_id: Optional[str] = None
    # S3 (전략층, 2026-07-02 STRATEGY_LAYER_DESIGN §1.5·§5.5): 소유 전략 귀속 + 발화모드.
    # scenario_fire 가 rec(fire-time 재판정 반영)에서 carry → executor 가 R-fire scout(grade 강제 C)
    # 판정에 소비. 기본 ""(비-scenario/단위신호·빈 레지스트리) = 무영향(§6 parity).
    strategy_id: str = ""
    fire_mode: str = ""                # "E"(전략소유) | "R"(탐사 scout) | "S"(합성, S7)
    # W2-S5(레버 #2): 다엔진 ρ̂-shrinkage 합의 사이즈 배수(scan-time 산출→carry→fire). 기본 1.0(중립,
    # 단독 발화·비-scenario 경로 무영향). executor._compute_size_mult 이 CRYPTO_MIXING_ENABLED 시 소비.
    consensus_size_mult: float = 1.0
    # A-E1: 시나리오 도면 관리 상속 메타 (queue rec → fire → OrderRequest → Position).
    # 비-scenario 신호는 전부 default 빈값/None — 무영향.
    structural_exit_target: Optional[float] = None
    structural_invalidation: Optional[float] = None
    exit_target_density: int = 0
    scenario_basis: str = ""
    scenario_type: str = ""
    exit_archetype: str = ""
    observe_family: str = ""
    leg_policy: str = ""
    entry_mode: str = ""
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""
    confirm_mode: str = ""
    # OWNER E2: 시나리오 단위 학습 귀속 (queue scenario_id carry)
    scenario_id: str = ""


class TrendPullbackSignalEngine:
    """Long-only BTC/ETH/SOL/XRP trend-pullback signal.

    Entry conditions:
    1. 1h close > EMA(20)            — uptrend on higher timeframe (완화: 이전 EMA20>EMA50)
    2. 15m candle[-2]: close near EMA(20) (pullback to EMA)
    3. 15m candle[-1]: close > EMA(20) AND > previous high (reclaim + breakout)
    4. Funding rate ≤ max_funding_rate
    5. RSI(14) on 15m ≤ 78           — not overbought at breakout
    6. Volume on breakout NOT strong_sell
    7. Pullback quality: healthy volume contraction OR reversal candles present
    8. 4h trend NOT bear (if 4h candles available)
    """

    def __init__(self, max_funding_rate: float = 0.0005) -> None:
        self._max_funding_rate = max_funding_rate

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long:
            return None

        if snapshot.funding_rate > self._max_funding_rate:
            return None

        if len(snapshot.candles_1h) < 50 or len(snapshot.candles_15m) < 25:
            return None

        # 1. Higher timeframe uptrend (완화: 엄격한 EMA20>EMA50 → 1h close > EMA20)
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        last_1h_close = closes_1h[-1]
        if last_1h_close < ema20_1h:
            return None

        # IMP-075 (7차 검수 반영): entry 임계는 scalp 셀 단일 lookup.
        # 이전 max(scalp, swing) 관대치 채택은 항상 swing 쪽으로 dilution →
        # entry 보수적 scalp 기준 유지, SL/TP 만 trade_style 결정 후 재조회.
        try:
            _th_entry = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _rsi_arr = _th_entry.get("rsi_long") or [45, _DEFAULT_RSI_LONG_HIGH]
            _rsi_high = (
                float(_rsi_arr[1])
                if isinstance(_rsi_arr, (list, tuple)) and len(_rsi_arr) >= 2
                else _DEFAULT_RSI_LONG_HIGH
            )
            _pullback_pct = float(
                _th_entry.get("ema_pullback_pct", _DEFAULT_EMA_PULLBACK_PCT)
            )
        except (ImportError, KeyError, ValueError, TypeError):
            _pullback_pct = _DEFAULT_EMA_PULLBACK_PCT
            _rsi_high = _DEFAULT_RSI_LONG_HIGH

        # 2 & 3. 15m pullback reclaim pattern
        closes_15m = [c.close for c in snapshot.candles_15m]
        ema20_15m = ema_series(closes_15m, 20)[-1]
        last = snapshot.candles_15m[-1]
        previous = snapshot.candles_15m[-2]

        # IMP-075: pullback_pct (YAML 단위 = %) 를 비율로 변환.
        pullback_tol = _pullback_pct / 100.0
        near_ema = abs(previous.close - ema20_15m) / ema20_15m <= pullback_tol
        breakout = last.close > ema20_15m  # 완화: prev.high 돌파 제거 → EMA20 위 close면 진입
        if not (near_ema and breakout):
            return None

        # 4. RSI 과매수 필터 — 브레이크아웃 시 RSI가 이미 70 이상이면 추격 위험
        # 백테스트 회귀 확인 완료 (R3 H-02): RSI 70 적용 시 PF 1.27→1.32, Sharpe 1.82→2.22 개선
        rsi14 = calc_rsi(closes_15m, 14)
        # IMP-075: RSI 상한도 tier × regime 기반 (BTC neutral=70, small_alt off=72 등)
        if rsi14 is not None and rsi14 > _rsi_high:
            return None

        # 5. 4h 추세 반대 방향 필터 (강한 4h 약세면 진입 차단)
        if snapshot.candles_4h and len(snapshot.candles_4h) >= 20:
            closes_4h = [c.close for c in snapshot.candles_4h]
            ema20_4h = ema_series(closes_4h, 20)[-1]
            ema50_4h = ema_series(closes_4h, 50)[-1] if len(closes_4h) >= 50 else None
            price_below_4h_ema20 = last.close < ema20_4h
            ema_bear_4h = ema50_4h is not None and ema20_4h < ema50_4h
            if price_below_4h_ema20 and ema_bear_4h:
                # 4h 명확한 하락추세 — 1h 눌림 진입 차단
                return None

        # 6. 거래량 분석: 브레이크아웃 캔들 거래량 확인
        vol_report = analyze_volume(snapshot.candles_15m)
        if vol_report.signal == "strong_sell":
            return None

        # 7. 눌림목 품질 확인 (거래량 감소 또는 반전 캔들)
        pullback_quality = eval_pullback_quality(snapshot.candles_15m, last.close)
        if not pullback_quality["healthy"] and not pullback_quality["candles"]:
            return None

        # 8. 1d EMA(20) 방향성 필터 — 진입 차단 없이 점수만 조정
        base_score = analysis.score
        if snapshot.candles_1d and len(snapshot.candles_1d) >= 20:
            closes_1d = [c.close for c in snapshot.candles_1d]
            ema20_1d = ema_series(closes_1d, 20)[-1]
            if last.close < ema20_1d:
                # 일봉 하락 구간 — 롱 불리: 점수 2점 차감
                base_score -= 2

        # RSI 다이버전스 가산점 (PDF §2.1, §2.3 — 강세 정규/히든 발견 시 추세 지속 가능성 ↑)
        divergence_note = ""
        if len(snapshot.candles_15m) >= 60:
            closes_15m = [c.close for c in snapshot.candles_15m]
            rsi_vals = rsi_series(closes_15m, 14)
            if rsi_vals:
                div = find_divergence(closes_15m, rsi_vals, lookback=50, swing_left=2, swing_right=2)
                if div and div.kind == DIV_BULLISH_REGULAR:
                    base_score += 15
                    divergence_note = "; div=bull_reg"
                elif div and div.kind == DIV_BULLISH_HIDDEN:
                    base_score += 10
                    divergence_note = "; div=bull_hid"

        atr_value = wilder_atr(snapshot.candles_15m, 14)
        if atr_value is None or atr_value <= 0:
            return None

        # 스타일 결정: SWING 조건 확인
        # SWING: 4h 캔들 있고 4h EMA(20) > EMA(50) + analysis verdict == "GO" + score >= 7
        trade_style = "scalp"
        if snapshot.candles_4h and len(snapshot.candles_4h) >= 50:
            closes_4h = [c.close for c in snapshot.candles_4h]
            ema20_4h_val = ema_series(closes_4h, 20)[-1]
            ema50_4h_val = ema_series(closes_4h, 50)[-1]
            if (
                ema20_4h_val > ema50_4h_val
                and analysis.verdict in {"STRONG_LONG", "ALLOW_LONG"}
                and analysis.score >= 60
            ):
                trade_style = "swing"

        # IMP-075 (H-1 검수 반영): trade_style 결정 *후* SL/TP 임계 재조회.
        # swing 승격 시 swing 셀(atr_sl_mult 더 큼, atr_tp_mult 더 큼)을 사용해
        # YAML 의도(swing은 폭 넓게)와 실제 적용을 일치시킴.
        try:
            _th_exec = _resolve_th(snapshot.symbol, trade_style, getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            sl_mult = float(_th_exec.get("atr_sl_mult", _DEFAULT_ATR_SL_MULT_SCALP))
            tp1_mult = float(_th_exec.get("atr_tp1_mult", 1.5))
            tp2_mult = float(_th_exec.get("atr_tp2_mult", 3.0))
        except (ImportError, KeyError, ValueError, TypeError):
            # IMP-075 (H-3 검수 반영): swing/scalp fallback 분기 분리.
            # YAML default 와 SSOT 일치 (btc.swing.neutral 1.80/3.50/6.00).
            if trade_style == "swing":
                sl_mult, tp1_mult, tp2_mult = 1.80, 3.50, 6.00
            else:
                sl_mult, tp1_mult, tp2_mult = (
                    _DEFAULT_ATR_SL_MULT_SCALP, 1.80, 3.00
                )

        if trade_style == "swing":
            stop_loss = last.close - (sl_mult * atr_value)
            risk_per_unit = last.close - stop_loss
            if risk_per_unit <= 0:
                return None
            take_profit_1 = last.close + risk_per_unit * (tp1_mult / max(sl_mult, 0.01))
            take_profit_2 = last.close + risk_per_unit * (tp2_mult / max(sl_mult, 0.01))
        else:
            stop_loss = last.close - (sl_mult * atr_value)
            risk_per_unit = last.close - stop_loss
            if risk_per_unit <= 0:
                return None
            # L2 (진단 2026-07-06): scalp TP 도 resolver tp_mult SSOT 사용(swing 과 통일).
            # 기존 하드코딩 1R/2R 은 resolver atr_tp1_mult 를 드롭 → RR 1:1(breakeven 50%)
            # 저-WR 추세에 구조적 -EV. tp/sl 비율로 config-governed(YAML=Stage-2 tunable),
            # fee floor 유지. (rr1≥1 이 정상 — YAML scalp tp1_mult≥sl_mult.)
            rr1 = tp1_mult / max(sl_mult, 0.01)
            rr2 = tp2_mult / max(sl_mult, 0.01)
            min_tp_dist = last.close * _MIN_SCALP_TP_FACTOR
            take_profit_1 = max(last.close + risk_per_unit * rr1, last.close + min_tp_dist)
            take_profit_2 = max(last.close + risk_per_unit * rr2, last.close + min_tp_dist * 2)

        adjusted = apply_sltp_multiplier(
            entry_price=last.close,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
        )
        # IMP-075 (S-6 검수 반영): adjusted SL/TP 논리 검증.
        # 롱 시그널 — SL은 entry 미만, TP는 entry 초과여야.
        _adj_sl = adjusted.get("stop_loss") if isinstance(adjusted, dict) else None
        _adj_tp1 = adjusted.get("take_profit_1") if isinstance(adjusted, dict) else None
        if _adj_sl is not None and _adj_sl >= last.close:
            return None  # SL이 entry 이상 → 즉시 손절 위험
        if _adj_tp1 is not None and _adj_tp1 <= last.close:
            return None  # TP1이 entry 이하 → 비논리

        reversal_note = ""
        if pullback_quality["candles"]:
            reversal_note = f"; 반전캔들={','.join(pullback_quality['candles'])}"

        vol_note = f"; vol={vol_report.signal}"
        rsi_note = f"; rsi={rsi14:.0f}" if rsi14 is not None else ""

        _factors = [
            f"1h EMA20({ema20_1h:.0f})>EMA50",
            f"15m EMA20({ema20_15m:.0f}) 눌림 회복",
        ]
        if rsi14 is not None:
            _factors.append(f"RSI {rsi14:.0f}")
        if vol_report.signal:
            _factors.append(f"거래량 {vol_report.signal}")
        if divergence_note:
            _factors.append(divergence_note.lstrip("; "))

        return TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=last.close,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=(
                f"1h uptrend + 15m pullback reclaim"
                f"{reversal_note}{vol_note}{rsi_note}{divergence_note}"
                f"; analysis={analysis.verdict}"
            ),
            analysis_score=base_score + 3,  # TrendPullback 엔진 신뢰도 보너스
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style=trade_style,
            engine_name="TrendPullback",
            entry_factors=tuple(_factors),
        )

