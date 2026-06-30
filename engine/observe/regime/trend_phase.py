"""engine/observe/regime/trend_phase.py — 연속 추세국면(TrendPhase) 합성층.

SSOT 설계 = ``flow/MARKET_PHASE_READING_REDESIGN.md`` §3-1 (반창고 수술, 2026-06-30).

문제(대표님): 봇이 "지지 닿음=롱" 한 가지만 알아 *틀린 국면*에 진입한다 — 하락 초입(추세시작)엔
숏쳐야 하는데 dip-long 으로 칼날을 잡고, 하락 끝물(capitulation 후 바닥)엔 롱쳐야 하는데 이미
초입에 손절나 못 들어간다. 근본 = **흩어진 시장읽기 부품이 observe 에 갇혀 "국면→방향"으로 합성·
배선되지 않음**(부품 부재가 아님).

본 모듈은 **신규 계산을 하지 않는다** — 이미 repo 에 있는 4개 부품을 *합성*해 연속 국면 state +
방향 bias 를 산출한다(신설 엔진 난립 금지, 재사용 도리):
  1. ``regime_classifier.classify_trend_range`` (regime_classifier.py:127) → adx/hurst/trend_range.
       ⭐ 국면→방향 키스톤 = "High ADX + Low Hurst = 추세소진"(초입 adx>25&hurst>0.55 vs
          끝물 adx>25&hurst<0.45). 두 값 모두 그 함수가 이미 반환.
  2. ``trend_reversal.classify_trend_reversal`` (trend_reversal.py:339) → bullish/bearish_flip
       (CHoCH/BOS 등가물; early_warning/confirmed). 하락 초입 = bearish_flip, 바닥확인 = bullish_flip.
  3. ``approach_character.classify_approach_character`` (approach_character.py:50) → panic/orderly +
       approaching(support/resistance). capitulation 시그니처(panic+support+RSI<30).
  4. ``support_resistance_gate.detect_capitulation_breakdown`` (support_resistance_gate.py:62) → bool.

⚠️ 도리#1 정합(B-1, 2026-06-29 대표님 확정): 본 모듈은 **방향을 강제하지 않는다.** 산출하는
``phase_bias`` 는 -1..+1 *연속 소프트 신호*(하드게이트 아님 — "새 하드게이트 추가 금지" 수술원칙).
소비처(S2)가 이 bias 로 ① dip-long 을 markdown 초입에서 *부드럽게 억제* ② 확정 bearish/bullish_flip 을
*양의 시나리오로 승격* ③ capitulation_guard 를 bottoming 에서 *해제(끝물 롱 재활성)* 한다. 방향 자체는
여전히 setup 이 생성한다.

⚠️ lookahead 금지: 모든 입력 부품이 "종가 확정 봉만" 계약(각 모듈 docstring). 본 합성층은 마지막
확정봉 기준 스칼라만 읽고 미래봉을 인덱싱하지 않는다.

순수 read-only·결정론. 부작용 없음. 단독 빌드·테스트·검수 대상.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence, Tuple

from engine.observe.analysis.approach_character import classify_approach_character
from engine.observe.analysis.technical import ema_series, rsi
from engine.observe.analysis.trend_reversal import (
    BEARISH,
    BULLISH,
    KIND_CONFIRMED,
    KIND_EARLY,
    classify_trend_reversal,
)
from engine.observe.regime.regime_classifier import (
    _ADX_TREND,
    _HURST_RANGE,
    _HURST_TREND,
    classify_trend_range,
)

# ── 국면 라벨 (Wyckoff 4국면 ∪ markdown 세분, SOTA add1b42) ──────────────────────────
PHASE_ACCUMULATION = "accumulation"     # 바닥 다지기(range, 저변동) → 중립
PHASE_MARKUP = "markup"                 # 상승추세 진행 → 롱 우호
PHASE_DISTRIBUTION = "distribution"     # 천장 분산(상승 소진) → 숏 준비
PHASE_MARKDOWN_EARLY = "markdown_early" # 하락 초입(bearish CHoCH 확정) → 숏 우호, dip-롱 억제
PHASE_MARKDOWN_MID = "markdown_mid"     # 하락 진행(추세 지속) → 숏 우호
PHASE_CAPITULATION = "capitulation"     # 투매·소진 진행중(falling knife) → 롱 보류(아직)
PHASE_BOTTOMING = "bottoming"           # 소진 후 바닥확인(bullish CHoCH) → 롱 재활성(끝물 롱)
PHASE_UNDETERMINED = "undetermined"     # 데이터부족/판별불가 → 중립

# ── phase → 기준 방향 bias (-1 강한숏우호 .. +1 강한롱우호). confidence 로 스케일됨. ──
# 하드게이트 아님 — 소프트 라우팅 신호. via-negativa: 중립은 0(무영향).
_PHASE_BASE_BIAS = {
    PHASE_ACCUMULATION: 0.0,
    PHASE_MARKUP: +0.6,
    PHASE_DISTRIBUTION: +0.1,    # 아직 상승이나 소진 — 약한 롱(추세잔존)·숏준비
    PHASE_MARKDOWN_EARLY: -0.7,  # 하락 초입 = 강한 숏우호(대표님 "초입 숏")
    PHASE_MARKDOWN_MID: -0.5,
    PHASE_CAPITULATION: -0.1,    # 끝물 진행 = 거의 중립(낙하칼 — 롱 보류, 강한 숏도 늦음)
    PHASE_BOTTOMING: +0.5,       # 바닥확인 = 롱우호(대표님 "끝물 롱")
    PHASE_UNDETERMINED: 0.0,
}

# 1h 구조 방향(up/down) 판정 EMA (regime_cell 과 동일 철학: EMA20/50).
_DIR_EMA_FAST = 20
_DIR_EMA_SLOW = 50
# 바닥확인(bottoming) RSI 회복 상한 — oversold 이탈 중(과열 전).
_BOTTOMING_RSI_CEIL = 55.0
# 최소 캔들(approach_character 와 정합: RSI14+vol20+approach6 → 21).
_MIN_CANDLES_1H = 21


@dataclass(frozen=True)
class TrendPhaseState:
    """연속 추세국면 + 방향 bias. 부작용 없음(frozen)."""

    phase: str                       # PHASE_* 상수
    phase_bias: float                # -1..+1 소프트 방향신호(하드게이트 아님)
    confidence: float                # 0..1
    # ── 진단 필드(소비처·대시보드·cohort 가시화) ──
    direction: str = "flat"          # up | down | flat (1h EMA 구조)
    adx: Optional[float] = None
    hurst: Optional[float] = None
    trend_range: Optional[str] = None  # trend | range | transition
    is_exhaustion: bool = False      # ⭐ High ADX(>25) + Low Hurst(<0.45)
    reversal_kind: str = "none"      # none | early_warning | confirmed
    reversal_direction: str = "none" # none | bullish_flip | bearish_flip
    capitulation: bool = False
    approach_character: Optional[str] = None  # panic | orderly | neutral
    reasons: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def short_favored(self) -> bool:
        return self.phase_bias <= -0.3

    @property
    def long_favored(self) -> bool:
        return self.phase_bias >= 0.3


def _ohlc(candles: Sequence[object]) -> Tuple[list, list, list]:
    """close/high/low 원자 추출(어느 필드든 결측이면 그 캔들 제외 — 인덱스 정렬 보존)."""
    closes, highs, lows = [], [], []
    for cd in candles:
        try:
            c = float(getattr(cd, "close", None))
            h = float(getattr(cd, "high", None))
            lo = float(getattr(cd, "low", None))
        except (TypeError, ValueError):
            continue
        if c != c or h != h or lo != lo:  # NaN
            continue
        closes.append(c)
        highs.append(h)
        lows.append(lo)
    return highs, lows, closes


def _structure_direction(closes_1h: Sequence[float]) -> str:
    """1h EMA20/50 구조 방향 → up/down/flat (regime_cell 철학). lookahead-safe(확정봉만)."""
    if len(closes_1h) < _DIR_EMA_SLOW:
        return "flat"
    ema_f = ema_series(closes_1h, _DIR_EMA_FAST)
    ema_s = ema_series(closes_1h, _DIR_EMA_SLOW)
    if not ema_f or not ema_s:
        return "flat"
    close = closes_1h[-1]
    f, s = ema_f[-1], ema_s[-1]
    if f > s and close > s:
        return "up"
    if f < s and close < s:
        return "down"
    return "flat"


def classify_trend_phase(snapshot) -> Optional[TrendPhaseState]:
    """snapshot → 연속 추세국면 state (부품 합성, 신규 계산 0). 산출 불가 시 None.

    국면 결정 = 우선순위 캐스케이드(risk-first). 각 국면은 부품 스칼라의 *합의*로 판정.
    """
    candles_1h = tuple(getattr(snapshot, "candles_1h", ()) or ())
    if len(candles_1h) < _MIN_CANDLES_1H:
        return None
    highs_1h, lows_1h, closes_1h = _ohlc(candles_1h)
    if len(closes_1h) < _MIN_CANDLES_1H:
        return None

    # ── 부품 1: trend/range + 소진(adx/hurst) ──
    tr = classify_trend_range(highs_1h, lows_1h, closes_1h) or {}
    adx = tr.get("adx")
    hurst = tr.get("hurst")
    trend_range = tr.get("trend_range")
    is_exhaustion = (
        adx is not None and hurst is not None
        and adx > _ADX_TREND and hurst < _HURST_RANGE
    )

    # ── 부품 2: 추세전환(CHoCH/BOS) ──
    rev = classify_trend_reversal(
        candles_15m=tuple(getattr(snapshot, "candles_15m", ()) or ()),
        candles_1h=candles_1h,
        candles_4h=tuple(getattr(snapshot, "candles_4h", ()) or ()),
        candles_1d=tuple(getattr(snapshot, "candles_1d", ()) or ()),
    )
    rev_dir = rev.direction
    rev_kind = rev.kind
    rev_conf = float(rev.confidence)
    bearish_flip = rev_dir == BEARISH and rev_kind in (KIND_EARLY, KIND_CONFIRMED)
    bullish_flip = rev_dir == BULLISH and rev_kind in (KIND_EARLY, KIND_CONFIRMED)
    # ⚠️ 2-lens 검수(2026-06-30, safety+quant 합치): bottoming(=끝물 롱 *재활성* 게이트, 최고 falling-knife
    # 위험)은 **확정(KIND_CONFIRMED) bullish flip 만** 허용 — early_warning(약한 단일-TF 전환)은 dead-cat
    # 조기반등 통과 위험(5y 76.9% 추가붕괴). 비대칭이 옳다: bearish(롱 *억제*)는 early 도 허용(responsive
    # 억제=안전), bullish(롱 *재활성*)는 confirmed 만(공격적 진입=보수). markup 은 별개(이미 상승=저위험).
    bullish_flip_confirmed = rev_dir == BULLISH and rev_kind == KIND_CONFIRMED

    # ── 부품 3·4: 접근성격 + capitulation ──
    appr = classify_approach_character(snapshot, "long")  # character/approaching 은 side 독립
    appr_char = appr.get("character") if appr else None
    appr_approaching = appr.get("approaching") if appr else None
    capit = False
    try:
        from engine.execute.execution.support_resistance_gate import detect_capitulation_breakdown
        capit = bool(detect_capitulation_breakdown(snapshot))
    except Exception:  # noqa: BLE001 — 부품 실패는 흡수(합성 계속, capit=False)
        capit = False

    # RSI 회복(바닥확인용): 현재 vs 직전 확정봉(lookahead-safe).
    rsi_now = rsi(closes_1h, 14)
    rsi_prev = rsi(closes_1h[:-1], 14) if len(closes_1h) > 14 else None
    rsi_recovering = (
        rsi_now is not None and rsi_prev is not None
        and rsi_now > rsi_prev and rsi_now < _BOTTOMING_RSI_CEIL
    )

    direction = _structure_direction(closes_1h)
    reasons: list = []

    # ── 국면 캐스케이드 (우선순위: bottoming → capitulation → markdown_early → … ) ──
    # bottoming 을 capitulation 보다 먼저: 소진 중이라도 *상향 CHoCH + RSI 회복* 이면 바닥확인 우선
    # (대표님 "끝물 롱" = 소진 후 반전 잡기). 단 panic 진행중(approach=panic)이면 아직 낙하칼 → capitulation.
    # capitulation = *패닉/소진* 신호로만 판정(크루드 RSI<35 override 금지 — 추세장 RSI 상시극단·
    # 레인지 오발화로 역효과 검증됨 2026-06-30). 진짜 끝물 바닥은 실데이터의 detect_capitulation_breakdown
    # (패닉 급락+고거래량) + approach panic + High-ADX/Low-Hurst 소진이 잡는다(매끄러운 하락=markdown 정상).
    capit_context = (
        capit
        or (appr_char == "panic" and appr_approaching == "support")
        or (direction == "down" and is_exhaustion)
    )

    if (
        direction in ("down", "flat") and bullish_flip_confirmed and rsi_recovering
        and appr_char != "panic"
    ):
        phase = PHASE_BOTTOMING
        reasons.append("downtrend+확정bullish_CHoCH+RSI회복(소진후 바닥확인)")
    elif capit_context and not bullish_flip_confirmed:
        # capitulation 유지(neutral) — *확정* bullish flip 전까진 바닥확인 보류. early flip 만 있으면
        # 아직 capitulation(낙하칼 대기): 섣불리 롱(bottoming) 도 숏(markdown) 도 아님(risk-first).
        phase = PHASE_CAPITULATION
        reasons.append(
            "capitulation 진행중(falling-knife)"
            + (" [detect_capitulation_breakdown]" if capit else "")
            + (" [panic-support]" if appr_char == "panic" else "")
            + (" [High-ADX+Low-Hurst 소진]" if is_exhaustion else "")
        )
    elif bearish_flip and direction != "up":
        phase = PHASE_MARKDOWN_EARLY
        reasons.append("bearish_CHoCH 확정 + 비상승구조(하락 초입)")
    elif direction == "down":
        phase = PHASE_MARKDOWN_MID
        reasons.append("하락추세 지속(1h EMA20<50, close<EMA50)")
    elif direction == "up" and is_exhaustion:
        phase = PHASE_DISTRIBUTION
        reasons.append("상승추세 소진(High-ADX+Low-Hurst, 천장 분산)")
    elif direction == "up":
        # markup: 상승구조(EMA20>50, close>EMA50). bullish_flip 유무는 conf(아래)로만 반영(phase·bias 동일)
        # — 과거 is_initiation_trend 분기는 출력 0영향 dead distinction 이라 제거(2026-06-30 quant 검수 Q4).
        phase = PHASE_MARKUP
        reasons.append("상승추세(EMA 정렬" + ("+bullish_CHoCH" if bullish_flip else "") + ")")
    elif trend_range == "range" or (adx is not None and adx < _ADX_TREND):
        phase = PHASE_ACCUMULATION
        reasons.append("레인지/저ADX(바닥 다지기/중립)")
    else:
        phase = PHASE_UNDETERMINED
        reasons.append("판별불가(부품 합의 부족)")

    # bias = phase 기준값 × confidence (전환신호 강도). 전환 무관 국면은 trend-range 강도로 약식 스케일.
    base = _PHASE_BASE_BIAS[phase]
    if phase in (PHASE_MARKDOWN_EARLY, PHASE_BOTTOMING, PHASE_MARKUP) and rev_conf > 0:
        conf = max(0.4, min(1.0, rev_conf))  # 전환기반 국면은 rev confidence(바닥 0.4)
    elif phase in (PHASE_CAPITULATION, PHASE_DISTRIBUTION, PHASE_MARKDOWN_MID):
        conf = 0.6
    elif phase == PHASE_UNDETERMINED:
        conf = 0.0
    else:
        conf = 0.5
    phase_bias = round(base * conf, 3)

    return TrendPhaseState(
        phase=phase,
        phase_bias=phase_bias,
        confidence=round(conf, 3),
        direction=direction,
        adx=adx,
        hurst=hurst,
        trend_range=trend_range,
        is_exhaustion=is_exhaustion,
        reversal_kind=rev_kind,
        reversal_direction=rev_dir,
        capitulation=capit,
        approach_character=appr_char,
        reasons=tuple(reasons),
    )


def is_confirmed_counter_flip(trend_phase, side) -> bool:
    """S3: leg2(분할진입 추가) 방향에 *역행하는 확정 추세전환*인가 — 물타기 차단용.

    "큰 지지까지 기다렸다 2차 추가" 하되, 그 지지/저항이 *확정 붕괴/돌파* 중이면 추가하지 않는다
    (대표님 "왜 자꾸 1차진입해서 손절" — anti-martingale 강화). 확정 CHoCH 만 사용(임계 fiddling 없음):
      · long leg2 + 확정 bearish flip(지지 붕괴 방향) → True(취소)
      · short leg2 + 확정 bullish flip(저항 돌파 방향) → True(취소)
    그 외(미확정·정렬·중립·미산출) → False(기존 leg2 유지 — blended-RR/thesis-alive 가드가 별도 판정).
    """
    if trend_phase is None:
        return False
    if str(getattr(trend_phase, "reversal_kind", "none")) != KIND_CONFIRMED:
        return False
    direction = str(getattr(trend_phase, "reversal_direction", "none"))
    s = str(getattr(side, "value", side) or "").lower()
    if s in ("long", "buy") and direction == BEARISH:
        return True
    if s in ("short", "sell") and direction == BULLISH:
        return True
    return False
