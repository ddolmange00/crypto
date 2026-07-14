"""trade/entry/seq_quality.py — Smart Entry Quality (SEQ) 4-mode SSOT.

⭐ 2026-05-23 Phase B 포팅 — STOCKBOT_V2 `engine/seq_engine.py` (R27) 기반.

목적
- 단타/스캘핑 진입 정밀도 향상 — 시그널 발화 후 시간 경과 + 가격 드리프트 + RVOL
  + 실시간 R:R 4축으로 진입 모드를 4-mode 로 분기한다.
- ENTER_NOW (즉시 시장가) / ENTER_LIMIT (호가 정렬 지정가) / QUEUE_PULLBACK
  (5~30분 풀백 대기) / SKIP (차단).

학술 backing
- Heston-Korajczyk-Sadka (2010): 모멘텀 처음 30분 가장 강함 → age 기반 감쇠
- Pro Trader Dashboard: 풀백 진입 핵심 필터 = Volume Dry-Up (RVOL 압축)
- "얇은 추격" (가격 상승 + RVOL<1.0) = 기관 매수 없는 가격 스파이크 → QUEUE

회귀 안전
- 데이터 누락 → drift_quality / momentum "N/A", ENTER_LIMIT 보수 통과
- env ``CRYPTO_SEQ_ENABLED=0`` 시 호출 측이 우회 가능
- Frozen dataclass → 호출 후 mutate 차단
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

from trade.entry.seq_thresholds import SEQ_LIVE_RR_MIN, SEQ_RR_ABS_MIN, SEQ_RR_ENTER_NOW
from .trade_style_policy import normalize_style, STYLE_SPECS, SCALP


# ─────────────────────────────────────────────────────────────────────────────
# 환경변수 SSOT (CLAUDE.md 0-C §14 — 하드코딩 최소화)
# ─────────────────────────────────────────────────────────────────────────────
def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v <= 0:  # NaN/<=0 차단
            return default
        return v
    except (TypeError, ValueError):
        return default


SEQ_AGE_FRESH_MIN = _env_float("CRYPTO_SEQ_AGE_FRESH_MIN", 2.0)
SEQ_AGE_WARM_MIN  = _env_float("CRYPTO_SEQ_AGE_WARM_MIN", 5.0)
SEQ_AGE_STALE_MIN = _env_float("CRYPTO_SEQ_AGE_STALE_MIN", 15.0)
SEQ_DRIFT_THRESHOLD     = _env_float("CRYPTO_SEQ_DRIFT_THRESHOLD", 0.001)
# IMP-369: 엔진 설계 R:R(entry 기준 1.5R) 과 SEQ live R:R(현재가 기준) 정의 불일치 해소.
# 발화순간 cur≈entry → live R:R≈1.5 에 걸터앉아, 유리쪽 0.05×ATR drift 만으로 1.5 밑→QUEUE 강등.
# 문턱(1.5)이 단타엔진 설계천장(1.5R)과 같아 1.3~1.5 최선 진입이 전수 QUEUE(0.5사이즈)로 갇힘.
# 1.3 으로 하향 → 1.3~1.5 구간을 ENTER_LIMIT_CONSERVATIVE(0.8사이즈)로 승격. ABS_MIN=1.0(쓰레기 SKIP) 유지.
# 롤백: 환경변수 CRYPTO_SEQ_LIVE_RR_MIN=1.5. (geometry-mismatch 정합성 수정 — EV 개선 아님)
SEQ_RVOL_MOM_HIGH       = _env_float("CRYPTO_SEQ_RVOL_MOM_HIGH", 2.0)
SEQ_RVOL_MOM_MID        = _env_float("CRYPTO_SEQ_RVOL_MOM_MID", 1.0)
SEQ_SIZE_FRESH_CONS     = _env_float("CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE", 0.8)
SEQ_SIZE_STALE          = _env_float("CRYPTO_SEQ_SIZE_STALE", 0.7)


# 4-mode SSOT 라벨
ENTER_NOW                = "ENTER_NOW"
ENTER_LIMIT              = "ENTER_LIMIT"
ENTER_LIMIT_CONSERVATIVE = "ENTER_LIMIT_CONSERVATIVE"
QUEUE_PULLBACK           = "QUEUE_PULLBACK"
SKIP                     = "SKIP"


# ─────────────────────────────────────────────────────────────────────────────
# Dataclass SSOT
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class SignalHealth:
    """단일 시그널의 건강도 (실행 시점 평가)."""
    age_min: float          # 시그널 발화 후 경과 분
    age_score: int          # 100/70/40/10
    age_label: str          # Fresh / Warm / Stale / Expired
    drift_quality: str      # "모멘텀 지속" / "보통 지속" / "얇은 추격" / "건강한 풀백" / "보통 풀백" / "고거래량 하락" / "N/A"
    momentum: str           # "Intact" / "Partial" / "Broken" / "N/A"
    live_rr: Optional[float]
    rvol: Optional[float]
    data_complete: bool
    notes: dict = field(default_factory=dict)


@dataclass(frozen=True)
class EntryModeDecision:
    """진입 모드 결정 결과."""
    mode: str               # ENTER_NOW / ENTER_LIMIT / ENTER_LIMIT_CONSERVATIVE / QUEUE_PULLBACK / SKIP
    size_mult: float        # 1.0 기준 (보수 0.7~0.8 / SKIP 0.0)
    reason: str


# ─────────────────────────────────────────────────────────────────────────────
# 내부 헬퍼
# ─────────────────────────────────────────────────────────────────────────────
def _style_age_multiplier(trade_style: Any = None) -> float:
    """S2-c: SEQ age 창 style 배수 (STYLE_SEPARATION_DESIGN §1 — SEQ age = 타이밍 게이트).

    age 2/5/15분 창은 scalp-native(Heston-Korajczyk-Sadka 2010: 모멘텀 첫 30분 강함 → 분 단위 감쇠).
    swing/day 는 보유 horizon 이 길어 분 단위 신호 노후화 페널티가 부적합(스윙 15분 신호 Stale→QUEUE
    강등 = 봇 ON 발견 결함). 배수 = **StyleSpec.max_hold ratio**(scalp 기준) — 직관 박기 아닌 기존
    SSOT(trade_style_policy) 소비(0-A). scalp=10/10=1.0(byte-identical) / day=60/10=6.0 / swing=1440/10=144.0.
    age staleness 허용도가 보유한도에 비례(scalp 10분 보유는 15분 노후신호 불가, swing 1440분 보유는 수시간 허용).
    unknown/None → 1.0(=scalp 가장 엄격, fail-safe). 다른 3축(drift/momentum/RR)은 age 와 무관하게 그대로 적용.
    """
    s = normalize_style(trade_style)
    if s is None:
        return 1.0
    scalp_hold = STYLE_SPECS[SCALP].max_hold_native_min
    if scalp_hold <= 0:
        return 1.0
    return STYLE_SPECS[s].max_hold_native_min / scalp_hold


def _age_score(age_min: float, trade_style: Any = None) -> tuple[int, str]:
    m = _style_age_multiplier(trade_style)  # S2-c: scalp=1.0 → byte-identical
    if age_min < SEQ_AGE_FRESH_MIN * m:
        return 100, "Fresh"
    if age_min < SEQ_AGE_WARM_MIN * m:
        return 70, "Warm"
    if age_min < SEQ_AGE_STALE_MIN * m:
        return 40, "Stale"
    return 10, "Expired"


def _parse_ts(ts_val: Any) -> Optional[datetime]:
    """ISO str / epoch / datetime → tz-aware datetime (UTC)."""
    if ts_val is None:
        return None
    if isinstance(ts_val, datetime):
        return ts_val if ts_val.tzinfo else ts_val.replace(tzinfo=timezone.utc)
    if isinstance(ts_val, (int, float)):
        try:
            return datetime.fromtimestamp(float(ts_val), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(ts_val, str):
        try:
            dt = datetime.fromisoformat(ts_val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _drift_quality(
    fire_price: Optional[float],
    current_price: Optional[float],
    rvol: Optional[float],
    side: str = "long",
) -> str:
    """가격 드리프트 × RVOL → 모멘텀의 질 판정 (side-aware).

    drift 를 **포지션 방향 기준 favorable** 로 환산: long 은 상승, short 은 하락이 favorable.
    favorable 이동(우리 방향) = 추격 zone(모멘텀 지속/얇은 추격), adverse 이동(반대) = 풀백 zone.
    side='long' default → 기존 동작 보존. (deep-review 2026-06-11: side-blind 반전 결함 교정.)
    """
    if (fire_price is None or current_price is None or rvol is None
            or fire_price <= 0 or current_price <= 0):
        return "N/A"
    drift = (current_price - fire_price) / fire_price
    # short 은 하락이 favorable → 부호 반전해 long 기준으로 통일.
    fav_drift = drift if str(side).lower() != "short" else -drift
    favorable = fav_drift > SEQ_DRIFT_THRESHOLD   # 우리 방향으로 이동(추격 zone)
    adverse = fav_drift < -SEQ_DRIFT_THRESHOLD    # 반대 방향(풀백 zone)

    if favorable:
        if rvol > SEQ_RVOL_MOM_HIGH:
            return "모멘텀 지속"
        if rvol >= SEQ_RVOL_MOM_MID:
            return "보통 지속"
        return "얇은 추격"        # 거래량 없는 가격 스파이크(추격)
    if adverse:
        if rvol < 0.7:
            return "건강한 풀백"
        if rvol < 1.2:
            return "보통 풀백"
        return "고거래량 하락"     # 반대방향 고거래량(악성)
    return "보통 지속"


def _momentum_state(snapshot: Any, side: str = "long") -> str:
    """snapshot(dict 또는 obj) 에서 RSI / mark_price / ema 로 모멘텀 판정 (side-aware).

    long: RSI>50·price>ema20 → Intact / RSI<40·price<ema50 → Broken.
    short: 미러 — RSI<50·price<ema20 → Intact / RSI>60·price>ema50 → Broken.
    side='long' default → 기존 동작 보존. (deep-review 2026-06-11: side-blind 반전 결함 교정.)
    """
    # snapshot 은 dict 또는 obj (속성 접근) 둘 다 허용
    def _get(key: str) -> Any:
        if snapshot is None:
            return None
        if isinstance(snapshot, dict):
            return snapshot.get(key)
        return getattr(snapshot, key, None)

    rsi    = _get("rsi")
    price  = _get("price") if _get("price") is not None else _get("mark_price")
    ema20  = _get("ema20")
    ema50  = _get("ema50")

    if rsi is None or price is None:
        return "N/A"
    try:
        rsi = float(rsi); price = float(price)
    except (TypeError, ValueError):
        return "N/A"

    # ema 는 선택 입력 — malformed(비수치) 데이터는 해당 조건 미적용(데이터 실패, 코드버그
    # 아님). rsi/price 와 동일하게 데이터-safe 변환해 float() 가 try 밖에서 TypeError 를 내
    # 상류(executor SEQ 게이트)의 code-bug re-raise 로 데이터 hiccup 이 진입 crash 되는 것 차단.
    def _opt_float(v: Any) -> Optional[float]:
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    ema20 = _opt_float(ema20)
    ema50 = _opt_float(ema50)

    if str(side).lower() == "short":
        # 미러: 하락추세 정렬 = 건강한 숏. RSI 낮음·price<ema = Intact.
        if rsi < 50 and (ema20 is None or price < ema20):
            return "Intact"
        if 50 <= rsi <= 60:
            return "Partial"
        if rsi > 60 or (ema50 is not None and price > ema50):
            return "Broken"
        return "Partial"
    if rsi > 50 and (ema20 is None or price > ema20):
        return "Intact"
    if 40 <= rsi <= 50:
        return "Partial"
    if rsi < 40 or (ema50 is not None and price < ema50):
        return "Broken"
    return "Partial"


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def _derive_candle_inputs(snapshot: Any) -> dict:
    """R3 (2026-06-11): SEQ momentum/drift 입력(rsi/ema20/ema50/price/rvol)을
    ``snapshot.candles_15m`` 에서 계산.

    MarketSnapshot 에는 rsi/ema/rvol 직접 필드가 없어 momentum 이 항상 "N/A",
    drift 가 rvol 부재로 "N/A" → SEQ 4축 중 2축(끝자락 추격·모멘텀)이 사실상 죽어 있었다.

    **lookahead 전제 (deep-review 2026-06-11 정정):** candles_15m 가 마감봉일 때만 lookahead 없음.
    라이브 경로는 `CRYPTO_DROP_FORMING_BAR=1`(default) 로 forming 봉을 drop 하므로 그 전제 하에 성립.
    그 env 를 OFF(='0') 하면 candles_15m[-1] 이 진행중 forming 봉이라 closes[-1]/vols[-1] 이 intrabar
    repaint 될 수 있다(이 경로는 observe-only 라 게이트/학습 미반영). 표본부족/malformed→{}.
    ema50 은 표본<50 이면 degenerate(짧은창 시드)라 산출하지 않음(momentum 은 ema20 만으로 판정).
    """
    candles = (snapshot.get("candles_15m") if isinstance(snapshot, dict)
               else getattr(snapshot, "candles_15m", None))
    if not candles or len(candles) < 20:
        return {}
    try:
        closes = [float(c.close) for c in candles]
        vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in candles]
    except (TypeError, ValueError, AttributeError):
        return {}
    # NaN/Inf close 차단(malformed 데이터 → degenerate 지표 방지, rvol 와 동일 위생).
    import math as _math
    if any(not _math.isfinite(x) for x in closes):
        return {}
    try:
        from trade.observe.analysis.technical import rsi as _rsi_fn, ema as _ema_fn
    except ImportError:
        return {}
    out: dict = {}
    r = _rsi_fn(closes, 14)
    if r is not None:
        out["rsi"] = r
    e20 = _ema_fn(closes, 20)
    if e20 is not None:
        out["ema20"] = e20
    # ema50 은 표본 충분할 때만 — <50 은 짧은창 fallback 으로 통계 의미가 달라 Broken 오판 유발.
    if len(closes) >= 50:
        e50 = _ema_fn(closes, 50)
        if e50 is not None:
            out["ema50"] = e50
    out["price"] = closes[-1]
    # rvol = 마지막 마감봉 볼륨 / 직전 20봉 평균(마지막 제외) — closed-only 정합.
    prior = vols[-21:-1] if len(vols) >= 21 else vols[:-1]
    if prior:
        avg = sum(prior) / len(prior)
        if avg > 0:
            out["rvol"] = vols[-1] / avg
    return out


def compute_signal_health(
    signal: Any,
    snapshot: Any,
    *,
    fire_ts: Any = None,
    fire_price: Optional[float] = None,
    live_rr: Optional[float] = None,
    rvol: Optional[float] = None,
    now: Optional[datetime] = None,
    derive_from_candles: bool = False,
    trade_style: Any = None,
) -> SignalHealth:
    """시그널 건강도 평가 (Stage 1).

    Args:
        signal: TradeSignal 또는 dict (선택). entry_price/stop_loss/take_profit_1 사용.
        snapshot: MarketSnapshot 또는 dict — mark_price/rsi/ema20 등 추출
        fire_ts: 시그널 발화 시각 (ISO str / epoch / datetime). None 이면 now 사용.
        fire_price: 발화 당시 가격 (drift 계산용). None 이면 signal.entry_price.
        live_rr: 실시간 R:R (외부 계산 후 주입). None 이면 signal 로 자동 계산.
        rvol: relative volume. None 이면 snapshot 에서 추출.
        now: 테스트용 override.
        trade_style: S2-c — age 창 style 배수용. None 이면 signal.trade_style 에서 추출(미상 → scalp).
    """
    if now is None:
        now = datetime.now(timezone.utc)

    # S2-c: age 창 style-aware. 명시 인자 우선, 없으면 signal 에서 추출(executor 가 signal 만 넘김).
    if trade_style is None and signal is not None:
        trade_style = (signal.get("trade_style") if isinstance(signal, dict)
                       else getattr(signal, "trade_style", None))

    # R3: snapshot 직접 필드 부재 시 candles_15m 에서 momentum/drift 입력 계산(default OFF).
    _derived = _derive_candle_inputs(snapshot) if derive_from_candles else {}

    # Age
    dump_dt = _parse_ts(fire_ts)
    if dump_dt is None:
        # fire_ts 없으면 fresh 가정 (방금 발화)
        age_min = 0.0
        age_score_v, age_label = 100, "Fresh"
        ts_complete = False
    else:
        age_min = max(0.0, (now - dump_dt).total_seconds() / 60.0)
        age_score_v, age_label = _age_score(age_min, trade_style)  # S2-c: style 배수
        ts_complete = True

    # current price
    def _snap_get(key: str) -> Any:
        if snapshot is None:
            return None
        if isinstance(snapshot, dict):
            return snapshot.get(key)
        return getattr(snapshot, key, None)

    cur = _snap_get("mark_price") or _snap_get("price")
    try:
        cur = float(cur) if cur is not None else None
    except (TypeError, ValueError):
        cur = None

    # fire_price fallback → signal.entry_price
    fp = fire_price
    if fp is None and signal is not None:
        fp = getattr(signal, "entry_price", None) if not isinstance(signal, dict) else signal.get("entry_price")
    try:
        fp = float(fp) if fp is not None else None
    except (TypeError, ValueError):
        fp = None

    # rvol
    if rvol is None:
        rvol = _snap_get("rvol") or _snap_get("vol_ratio")
    if rvol is None and _derived:
        rvol = _derived.get("rvol")
    try:
        rvol_f = float(rvol) if rvol is not None else None
        if rvol_f is not None and (rvol_f != rvol_f or rvol_f < 0):
            rvol_f = None
    except (TypeError, ValueError):
        rvol_f = None

    # live_rr: 주입 우선, 없으면 signal 로 계산
    rr = live_rr
    if rr is None and signal is not None and cur is not None:
        try:
            if isinstance(signal, dict):
                sl = signal.get("stop_loss"); tp = signal.get("take_profit_1") or signal.get("take_profit_2")
                side = signal.get("side", "long")
            else:
                sl = getattr(signal, "stop_loss", None); tp = getattr(signal, "take_profit_1", None) or getattr(signal, "take_profit_2", None)
                side = getattr(signal, "side", "long")
            sl = float(sl) if sl is not None else None
            tp = float(tp) if tp is not None else None
            if sl is not None and tp is not None:
                if side == "short":
                    risk = sl - cur; reward = cur - tp
                else:
                    risk = cur - sl; reward = tp - cur
                if risk > 0 and reward > 0:
                    rr = reward / risk
        except (TypeError, ValueError, ZeroDivisionError):
            rr = None

    # signal side (drift/momentum side-aware 판정용) — default long. deep-review 2026-06-11.
    if isinstance(signal, dict):
        _sig_side = signal.get("side", "long")
    elif signal is not None:
        _sig_side = getattr(signal, "side", "long")
    else:
        _sig_side = "long"

    drift = _drift_quality(fp, cur, rvol_f, _sig_side)

    # momentum: snapshot 에서 가져옴. signal 에 ema/rsi 가 있으면 우선.
    # R3: snapshot 직접 필드 부재 시 candle-derived 로 보강(직접 필드 우선).
    if _derived:
        _mom_snap = dict(_derived)
        for _k in ("rsi", "price", "mark_price", "ema20", "ema50"):
            _v = _snap_get(_k)
            if _v is not None:
                _mom_snap[_k] = _v
        mom = _momentum_state(_mom_snap, _sig_side)
    else:
        mom = _momentum_state(snapshot, _sig_side)

    complete = ts_complete and drift != "N/A" and mom != "N/A" and rr is not None

    return SignalHealth(
        age_min=age_min, age_score=age_score_v, age_label=age_label,
        drift_quality=drift, momentum=mom,
        live_rr=rr, rvol=rvol_f,
        data_complete=complete,
        notes={"fire_price": fp, "current": cur},
    )


def _seq_ev_margins() -> "tuple[float, float]":
    """(margin_limit, margin_now) — EV Stage-2 S2-b: 기존 RR env 에서 **호출 시** 유도.

    margin = default_win_prior()×(1+RR_th)−1 (= entry_ev(RR_th) — EV 는 rr 의 단조 아핀변환이라
    p_win 미주입 시 `entry_ev(rr)≥margin ⟺ rr≥RR_th` 완전 등가 = 거동보존, 격자 전수 테스트
    tests/test_seq_ev_parity.py). 신규 env CRYPTO_SEQ_EV_MARGIN_LIMIT/_NOW 는 **명시 override 전용**
    (미설정=유도값 — 방식 개편 도리: 신규 임계 0). margin 은 R 단위 EV 라 0/음수도 유효 설정.
    """
    import math as _math
    from .entry_quality_score import default_win_prior
    p0 = default_win_prior()
    m_limit = p0 * (1.0 + SEQ_LIVE_RR_MIN) - 1.0
    m_now = p0 * (1.0 + SEQ_RR_ENTER_NOW) - 1.0
    for key, derived in (("CRYPTO_SEQ_EV_MARGIN_LIMIT", m_limit),
                         ("CRYPTO_SEQ_EV_MARGIN_NOW", m_now)):
        raw = os.getenv(key)
        if raw not in (None, ""):
            try:
                v = float(raw)
                if _math.isfinite(v):   # NaN/±inf 거부 (0/음수는 유효 — EV margin).
                    # ±inf 는 EV 게이트를 통째로 뒤집으므로(−inf → Fresh rr=1.0 을 ENTER_NOW) 거부.
                    if key.endswith("LIMIT"):
                        m_limit = v
                    else:
                        m_now = v
            except (TypeError, ValueError):
                pass
    return m_limit, m_now


def decide_entry_mode(health: SignalHealth, p_win: Optional[float] = None,
                      cost_r: float = 0.0) -> EntryModeDecision:
    """진입 모드 결정 (Stage 3 매트릭스 — EV Stage-2 S2-b: RR 문턱의 EV-margin 등가 재표현).

    평가 우선순위:
      1) momentum=Broken → SKIP
      2) drift_quality="얇은 추격" → QUEUE_PULLBACK
      3) is_deep_negative_ev(rr, p_win, cost_r) → SKIP (deep 구조적 garbage 만 hard, 3점 SSOT).
         얕은 −EV 는 차단 안 함 → 4) 매트릭스로 흘러 Kelly 가 사이징(−EV→0, Kelly-governed 2026-07-15).
         rr None 은 4)-전단 보수 통과(거동보존)
      4) age × EV-margin 매트릭스 (margin = 기존 RR env 유도, _seq_ev_margins)

    p_win: 셋업별 shrunk 승률(win_prior.resolve_entry_p_win — 슬라이스 2에서 executor 주입).
    None=현행(default_win_prior 균일 breakeven) — **판정(mode·size_mult) byte-identical**
    (격자 전수 대조 tests/test_seq_ev_parity.py). 주입 시 enqueue/fire 와 동일 EV 축으로
    자동 차등([[project_seq_rr_gate_lock]] 마진락 완화 동반).
    cost_r(E3, 2026-07-12): fee/slippage R-환산 비용 — **step-3 −EV 하드플로어에만** 주입(enqueue/fire
    와 3점 SSOT). 기본 0.0 → 매트릭스(step-4 timing)는 불변 = parity 테스트 byte-identical. cost_r>0 →
    하드플로어 조임(일방 stricter-superset: 통과 케이스 tiering 불변, marginal SKIP 만 추가, research §C).
    """
    from .entry_quality_score import entry_ev, is_deep_negative_ev

    # 1) Broken momentum
    if health.momentum == "Broken":
        return EntryModeDecision(SKIP, 0.0, "momentum Broken (RSI<40 or price<EMA50)")

    # 2) 얇은 추격
    if health.drift_quality == "얇은 추격":
        return EntryModeDecision(
            QUEUE_PULLBACK, 0.0,
            "thin_chase (price up + RVOL<1.0) — 풀백 대기 강제",
        )

    rr = health.live_rr
    # 3) EV deep floor — graded (2026-07-15, "신호는 열고 사이즈로 차별", Kelly-governed).
    #    deep −EV(구조적 garbage)만 hard SKIP. 얕은 −EV(−floor ≤ EV < 0)는 차단하지 않고 아래
    #    age 매트릭스로 흘러 QUEUE/ENTER 라벨을 받되, **최종 사이즈는 Kelly(_compute_size_mult)가 지배** —
    #    Kelly f=EV/rr 이 −EV 를 0 으로 사이징하므로 얕은 −EV 는 자연히 미개방(Kelly=−EV 사이징 SSOT,
    #    중복 하드게이트 제거 = 대표님 2026-07-15 판정). enqueue/fire 와 deep floor 동일 SSOT.
    #    is_deep_negative_ev(None)=True 라 rr None 가드 유지(데이터 없음 → 아래 ENTER_LIMIT 보수, deep 오변경 방지).
    if rr is not None and is_deep_negative_ev(rr, p_win, cost_r=cost_r):
        _ev0 = entry_ev(rr, p_win, cost_r=cost_r)
        return EntryModeDecision(
            SKIP, 0.0,
            f"EV {_ev0:.2f}R < deep floor (live R:R {rr:.2f}) 절대 SKIP",
        )

    if rr is None:
        # 데이터 없음 — 보수 통과
        return EntryModeDecision(ENTER_LIMIT, 1.0, "live_rr unknown → ENTER_LIMIT 보수")

    ev = entry_ev(rr, p_win)
    m_limit, m_now = _seq_ev_margins()
    label = health.age_label
    rvol = health.rvol

    # Fresh
    if label == "Fresh":
        if ev >= m_now:
            return EntryModeDecision(ENTER_NOW, 1.0, f"Fresh + EV {ev:.2f}R≥{m_now:.2f}R")
        if ev >= m_limit:
            return EntryModeDecision(
                ENTER_LIMIT_CONSERVATIVE, SEQ_SIZE_FRESH_CONS,
                f"Fresh + EV {m_limit:.2f}~{m_now:.2f}R (×{SEQ_SIZE_FRESH_CONS})",
            )
        return EntryModeDecision(QUEUE_PULLBACK, 1.0, f"Fresh + EV<{m_limit:.2f}R → 풀백 대기")

    # Warm
    if label == "Warm":
        if ev >= m_now and health.momentum == "Intact":
            return EntryModeDecision(ENTER_LIMIT, 1.0, f"Warm + EV≥{m_now:.2f}R + Intact")
        return EntryModeDecision(QUEUE_PULLBACK, 1.0, f"Warm + EV<{m_now:.2f}R or !Intact → 풀백 대기")

    # Stale
    if label == "Stale":
        if ev >= m_now and rvol is not None and rvol > SEQ_RVOL_MOM_HIGH:
            return EntryModeDecision(
                ENTER_LIMIT_CONSERVATIVE, SEQ_SIZE_STALE,
                f"Stale + EV≥{m_now:.2f}R + RVOL>{SEQ_RVOL_MOM_HIGH} (×{SEQ_SIZE_STALE})",
            )
        return EntryModeDecision(QUEUE_PULLBACK, 1.0, "Stale → 풀백 대기")

    # Expired
    if health.momentum == "Intact":
        return EntryModeDecision(QUEUE_PULLBACK, 1.0, "Expired + Intact → 풀백 큐")
    return EntryModeDecision(SKIP, 0.0, f"Expired ({health.age_min:.1f}min) + momentum {health.momentum}")


def is_seq_enabled() -> bool:
    """env toggle. 1/true → 활성, 0/false/"" → 비활성."""
    raw = os.getenv("CRYPTO_SEQ_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")
