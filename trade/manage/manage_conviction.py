"""trade/manage/manage_conviction.py — 관리층 다인자 conviction 종합기 (POSITION_MGMT_REDESIGN §2-A).

시스템의 뇌: 열린 포지션마다 여러 인자(모멘텀·구조·거래량·CVD·funding·OI·GEX·macro·news·event)를
정규화[-1,1] → 가중 종합 → **conviction_delta ∈[-1,1]**. 부호 = 포지션 thesis 생존(+)/사멸(−),
크기 = 확신. 이 하나의 연속 스칼라가 하류 **네 결정**을 전부 구동한다(어느 것도 하드 게이트 아님):
  ① 트레일 버퍼 폭(conviction↑ → 넓혀 러너 room, ↓ → 조임)  ② 불타기 게이트(conviction↑ 에만 add)
  ③ 2차신호 대처(관계×상태×conviction)                     ④ ladder 대기 vs 취소(conviction 음전환 시 취소)

## 왜 (C-분류 갭 — "거래량만" 실수의 구조적 원인)
진입엔 `market_state_score`(정규화→직교그룹→shrunk-IC) 다인자 종합기가 있으나 **관리엔 대응물 부재**.
그래서 관리가 조야한 결정론 ~7축 + LLM ~5축에 머물고 observe 팔레트를 미소비. 본 모듈이 그 갭을
메운다 — 진입 aggregator 패턴(정규화→가중합) 이식이되 관리 인자 전용.

## 하드코딩 회피 (대표님 도리 — 전부 연속·시장조건부)
- 가중치 = **prior(연구근거 반영)→forward IC 재가중**(하드코딩 magic 아님, 저널로 확정). 기본 prior 는
  외부 SOTA 근거강도 반영: 모멘텀(Kaminski-Lo peer-review=유일 견고) > 구조(외부검증=리테일 lore 편중) >
  소프트prior(exit-multi-factor 크립토 미검증). = 이론-prior(0-A), 임의값 아님.
- **하드 게이트 없음** — conviction_delta 는 연속 스칼라, 하류가 soft-band 으로 소비.
- 인자 정규화는 factor별(caller 소관 — 진입/observe/replay 문맥마다 소스 다름), 본 모듈은 **generic 종합**
  (관심사 분리 — 진입/관리/replay 어디서든 동일 종합 수학 재사용).

순수 함수·부작용 0 — None/NaN-safe(미관측 인자는 종합에서 자동 제외, 등가중 상쇄 아님·present만 재정규화).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Dict, Optional

# ── 기본 prior 가중 (외부 SOTA 근거강도 반영 — forward IC 재가중 대상, 하드코딩 magic 아님) ──
#   momentum: Kaminski-Lo(JFM 2014, peer-reviewed) = 유일 견고 앵커 → 최고.
#   structure: 외부검증 "리테일 lore 편중"(peer-review 0) → 중간(백본 강등, §1).
#   volume/derivatives/macro/news/approach: exit-multi-factor 크립토 미검증 → 낮은 soft-prior.
DEFAULT_MANAGE_WEIGHTS: Dict[str, float] = {
    "momentum": 1.0,
    "structure": 0.6,
    "volume": 0.4,
    "derivatives": 0.4,
    "macro": 0.3,
    "news": 0.3,
    "approach": 0.2,
}


def _finite(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def linear_norm(x: Optional[float], ref: float, *, invert: bool = False) -> Optional[float]:
    """threshold-anchor 정규화 → [-1,1]. x=ref → ±1(포화). ref>0 필수. None/비유한 → None.
    (market_state_score._z_anchor 동형 — 단순 선형 clamp 버전.)"""
    f = _finite(x)
    if f is None or ref <= 0:
        return None
    z = _clamp(f / ref)
    return -z if invert else z


def tanh_norm(x: Optional[float], scale: float, *, invert: bool = False) -> Optional[float]:
    """smooth 정규화 → (-1,1). unbounded 입력 안전(포화 매끄러움). scale>0 필수."""
    f = _finite(x)
    if f is None or scale <= 0:
        return None
    z = math.tanh(f / scale)
    return -z if invert else z


@dataclass(frozen=True)
class ManageConviction:
    delta: float                                  # ∈[-1,1] 종합 conviction (부호=thesis 생존/사멸)
    n_factors: int                                # 종합에 실제 참여한(관측된) 인자 수
    components: Dict[str, float] = field(default_factory=dict)   # 정규화된 인자값(관측분)
    reason: str = ""

    def is_alive(self, theta: float = 0.0) -> bool:
        """thesis 생존(트레일 room 자격). theta = soft-band 임계(하드 아님)."""
        return self.delta >= theta


def manage_conviction_weights() -> Dict[str, float]:
    """가중 SSOT. env ``CRYPTO_MANAGE_CONVICTION_WEIGHTS``(JSON dict) 오버라이드 = forward 재가중 튜닝점
    (섀도우 관찰하며 조정). 미설정/파싱불가 → DEFAULT_MANAGE_WEIGHTS(이론-prior)."""
    raw = os.getenv("CRYPTO_MANAGE_CONVICTION_WEIGHTS")
    if raw and raw.strip():
        try:
            import json
            d = json.loads(raw)
            if isinstance(d, dict):
                out = {}
                for k, v in d.items():
                    fv = _finite(v)
                    if fv is not None and fv >= 0:
                        out[str(k)] = fv
                if out:
                    return out
        except (ValueError, TypeError):
            pass
    return dict(DEFAULT_MANAGE_WEIGHTS)


def synthesize_conviction(
    factors: Dict[str, Optional[float]],
    weights: Optional[Dict[str, float]] = None,
) -> ManageConviction:
    """정규화 인자[-1,1] dict → conviction_delta ∈[-1,1] (가중 평균, present만 재정규화).

    factors: name → 정규화값[-1,1] 또는 None(미관측). None/비유한/범위밖(clamp)은 자동 처리.
    weights: name → 비음 prior 가중(미지정 → manage_conviction_weights()). present 인자 가중만 정규분모.

    미관측 인자는 **등가중 상쇄가 아니라 present 집합에서 제외 후 재정규화**(진입 aggregator 정합 —
    관측 안 된 축이 0으로 delta 를 희석하지 않음). present 0개 → neutral(delta 0, n 0).
    """
    w = weights if weights is not None else manage_conviction_weights()
    present: Dict[str, float] = {}
    for name, val in factors.items():
        f = _finite(val)
        if f is not None:
            present[name] = _clamp(f)
    if not present:
        return ManageConviction(0.0, 0, {}, "no_factors")
    wsum = sum(max(0.0, w.get(name, 1.0)) for name in present)
    if wsum <= 0:
        # 가중이 전부 0(미배선) → 등가중 폴백(정보 유지)
        delta = sum(present.values()) / len(present)
        return ManageConviction(_clamp(delta), len(present), present, "equal_fallback")
    delta = sum(v * max(0.0, w.get(name, 1.0)) for name, v in present.items()) / wsum
    return ManageConviction(_clamp(delta), len(present), present, "weighted")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    v = _finite(raw)
    return v if v is not None else default


def manage_trail_defer_theta() -> float:
    """트레일 defer conviction 임계(delta≥θ → 이번 cycle tighten 보류 = 러너 room). env
    ``CRYPTO_MANAGE_TRAIL_DEFER_THETA`` (default 0.0 = thesis alive 면 room, 섀도우 튜닝 가능).
    **하드 게이트 아님** — defer 는 보호 tighten 을 이번 틱 생략할 뿐 SL 을 손실측으로 넓히지 않는다
    (no-retreat 무관·S0 불가). 음전환(conviction<θ)이면 defer 안 함(정상 이익잠금)."""
    return _env_float("CRYPTO_MANAGE_TRAIL_DEFER_THETA", 0.0)


def manage_pyramid_conviction_theta() -> float:
    """불타기(pyramid) add conviction 게이트 임계(delta≥θ 에만 add = 진짜 추세). env
    ``CRYPTO_MANAGE_PYRAMID_CONVICTION_THETA`` (default 0.30 = replay struct_pyramid pyr_thr, 섀도우
    튜닝 가능). **위험 감소 게이트** — conviction 낮으면 add 차단. 미제공(None) 시 무시(데이터부재 분기)."""
    return _env_float("CRYPTO_MANAGE_PYRAMID_CONVICTION_THETA", 0.30)


def manage_time_stop_conviction_theta() -> float:
    """time-stop 연장 conviction 임계(delta≥θ = 추세 살아있음 → native→cap 연장 = winner 시간컷 방지).
    env ``CRYPTO_MANAGE_TIME_STOP_THETA`` (default 0.0, 섀도우 튜닝 가능). **SL 안 넓힘** — 연장은 2차청산
    (stale 컷) 유예일 뿐 SL/트레일 보호 불변(no-retreat·S0 무관). proof/giveback 안전게이트 별도 유지."""
    return _env_float("CRYPTO_MANAGE_TIME_STOP_THETA", 0.0)


def manage_tp_downward_conviction_theta() -> float:
    """TP 하향(조기익절) conviction 임계(delta≥θ = 추세 살아있음 → runner → TP 하향 금지 = 러너 더 먹기).
    env ``CRYPTO_MANAGE_TP_DOWNWARD_THETA`` (default 0.0, 섀도우 튜닝 가능). **SL 안 넓힘** — TP 하향은 이익
    조기확정, conviction↑ 시 보류해 러너 room. 음전환이면 하향(약추세 조기익절). proof(fav≥lock_min_r)
    안전게이트 별도 유지. 미제공(None) 시 runner(classify_state SSOT) 폴백. §8 결정16 winner-timing 동형."""
    return _env_float("CRYPTO_MANAGE_TP_DOWNWARD_THETA", 0.0)


def manage_be_defer_theta() -> float:
    """B-BE: BE 이동 지연 conviction 임계. delta≥θ(추세 살아있음)이면 정적 R 트리거만으로
    즉시 BE 이동하지 않고 **extra_r** 를 더 요구(러너 room — premature BE 후 wick 스탑 방지).
    env ``CRYPTO_MANAGE_BE_DEFER_THETA`` (default 0.0 = thesis alive 면 defer 대역 활성).
    None conviction = 정적 경로(기존 byte-identical). **SL 후퇴 없음** — 이동 시점도 보호방향 only."""
    return _env_float("CRYPTO_MANAGE_BE_DEFER_THETA", 0.0)


def manage_be_defer_extra_r() -> float:
    """B-BE: conviction≥θ 일 때 BE 트리거에 가산하는 추가 R. env ``CRYPTO_MANAGE_BE_DEFER_EXTRA_R``
    (default 0.25). 0 이면 conviction 경로도 정적 트리거와 동일(효과 분리/rollback)."""
    return max(0.0, _env_float("CRYPTO_MANAGE_BE_DEFER_EXTRA_R", 0.25))


def manage_thesis_mss_defer_theta() -> float:
    """§8 결정5: 4H-MSS-flip thesis 무효화 컷의 conviction-defer 임계. conviction defer 는 단일 경로로
    **항상 적용**(구식 즉시컷으로 되돌리는 on/off 토글 없음) — 다만 **임계값은 env 로 섀도우 튜닝** 가능.
    env ``CRYPTO_MANAGE_THESIS_MSS_DEFER_THETA`` (default 0.30 = pyramid '진짜 추세' 앵커 재사용).
    15m conviction delta≥θ 이면 4H MSS flip 을 whipsaw 로 보고 defer(구조 SL ⑤-S5 에 위임), 미만이면 그 tick
    즉시 컷. 즉시 컷은 conviction<θ / 구조 실침범 / 데이터부재의 **데이터-기반 자연분기**(끄는 토글 아님).
    slice2b conviction-CUT(net-neg 삭제)와 정반대 방향(컷 추가 아닌 whipsaw 컷 유예)."""
    return _env_float("CRYPTO_MANAGE_THESIS_MSS_DEFER_THETA", 0.30)


def manage_promotion_conviction_theta() -> float:
    """§8 결정20: scalp→swing 승격(호라이즌 확장=TP2 확대·장기보유) conviction 임계.
    delta≥θ(추세 살아있음)에만 승격 허용 = winner-timing(§8.1 spine: horizon 결정은 연속 drift 함수).
    승격 게이트는 단일 경로로 **항상 적용**(정적 승격으로 되돌아가는 on/off 토글/우회 없음) — 다만 **임계값은
    env 로 섀도우 튜닝** 가능. env ``CRYPTO_MANAGE_PROMOTION_THETA`` (default 0.0 = thesis alive=delta≥0
    이면 확장 허용).

    **subtractive 추가 게이트(위험 감소):** 조야한 trend-flip 게이트는 유지하고 그 위에 conviction 을 얹어,
    momentum/structure 가 net-negative(추세 사멸)면 lagging trend 라벨이 favored 여도 승격 차단(약추세에
    호라이즌 확장 방지). conviction None → 데이터부재 자연분기(캔들 부족 시만, 토글 아님). SL 안 넓힘
    (promote_to_swing no-retreat 유지). 승격을 *완화*하지 않음(추가 차단만) = S0/S1 불가."""
    return _env_float("CRYPTO_MANAGE_PROMOTION_THETA", 0.0)


def manage_heat_cap_conviction_floor() -> float:
    """§8 결정14: 불타기 add-누적 heat 캡(pyramiding max_total_mult=Elder per-position heat proxy)을
    conviction 으로 **조이는 강도**의 floor. conviction 조임은 단일 경로로 **항상 적용**(정적 캡으로 되돌리는
    on/off 토글 없음) — 다만 **강도(floor)는 env 로 섀도우 튜닝** 가능. env ``CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR``
    (default 0.5 = add 게이트 통과 최소 conviction 에서 여분 누적예산의 절반만 허용). 낮출수록 약 conviction 서 더 조임.

    **subtractive-only(위험 감소·S0 불가):** conviction↑ → 정적 캡까지, conviction↓ → 코어(1.0×) 쪽으로 조임.
    코어(1.0×)는 항상 보호(eff 는 1.0 밑으로 안 감), 정적 캡은 절대 천장(초과 불가 — floor>1 이면 heat>static
    이 되므로 **[0,1] 안전 clamp**: 튜닝 제한이 아니라 캡 초과 방지)."""
    v = _env_float("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", 0.5)
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def heat_cap_conviction_scale(conviction: Optional[float], theta_lo: Optional[float] = None) -> float:
    """conviction → add-누적 heat 캡 스케일 ∈ [floor, 1.0] (§8 결정14, **subtractive**).

    theta_lo(하한 앵커, default = manage_pyramid_conviction_theta 0.30 = add 게이트 floor) 에서 floor,
    conviction 1.0 에서 1.0 으로 선형. conviction=None/비유한 → 1.0(조임 없음, 하위호환). floor=1.0 → 항상 1.0.

    소비: pyramiding_engine 이 effective_max_total_mult = 1.0 + (static−1.0)×scale 로 누적 캡을 연속 조절.
    conviction↑=진짜 추세 → 정적 캡까지 누적 허용, conviction↓=약한 확신 → 코어 쪽으로 조여 과누적 방지.
    **정적 캡 초과 불가(천장 불변)·코어 1.0× 항상 허용(하한 불변) = 안전 백스톱 무손상.**"""
    c = _finite(conviction)
    if c is None:
        return 1.0
    floor = manage_heat_cap_conviction_floor()
    if floor >= 1.0:
        return 1.0
    lo = theta_lo if theta_lo is not None else manage_pyramid_conviction_theta()
    span = 1.0 - lo
    if span <= 0:
        return 1.0
    frac = (c - lo) / span
    frac = 0.0 if frac < 0.0 else 1.0 if frac > 1.0 else frac
    return floor + (1.0 - floor) * frac


def _ema_last(vals: list, span: float) -> float:
    if not vals:                                  # 빈 리스트 방어(헬퍼 단독 호출 안전, Grok/deepseek S3)
        return 0.0
    a = 2.0 / (span + 1.0)
    e = vals[0]
    for v in vals:
        e += a * (v - e)
    return e


def conviction_from_candles(
    *,
    candles,
    atr: Optional[float],
    is_long: bool,
    ema_fast: float = 9.0,
    ema_slow: float = 21.0,
    mom_scale: float = 0.5,
    struct_scale: float = 3.0,
    struct_frac: int = 3,
) -> ManageConviction:
    """라이브 관리틱 conviction (price 유도: 모멘텀 EMA-slope + 구조 여유폭).

    replay(manage_replay policy_conviction) 대비: 모멘텀 EMA = byte-identical(streaming EMA 동일).
    구조 = **부호 계약 동형**(직전 확정 swing 아래로 이탈하면 struct_raw<0)이나 policy_conviction 의
    ``last_swing`` 과 **레벨-identical은 아님**(policy 는 init_sl 시드·틱 스트리밍 갱신; 여기선 candle 리스트서
    최근 확정 fractal pivot 재탐색). = **부호/방향 SSOT**이지 레벨 SSOT 아님(Grok/quant REFUTE S2, 2026-07-13).

    candles = ``Candle``(.high/.low/.close) 리스트, **ascending(candles[-1]=최신)** 계약(klines 관례).
    ⚠️ 구조 ref 는 rolling min(현재봉 포함, low[-1]≤close[-1]→항상≥0 부호축퇴) 이 아니라 **fractal 확정
       swing** 사용 → 이탈 시 음수 복원(quant REFUTE S2 수정).
    atr None/≤0·표본부족·struct_scale≤0 → 해당 인자 제외/neutral(보수). 확정 swing 부재 → 모멘텀만
    (구조 제외, 희석 아님). 소프트prior(funding/OI/GEX/CVD/macro/news)는 후속 배관 — factors dict 추가 시
    동일 종합기 흡수. 부작용 0.
    """
    try:
        closes = [float(c.close) for c in candles] if candles else []
        highs = [float(c.high) for c in candles] if candles else []
        lows = [float(c.low) for c in candles] if candles else []
    except (TypeError, ValueError, AttributeError):
        return ManageConviction(0.0, 0, {}, "bad_candles")
    a = _finite(atr)
    if a is None or a <= 0 or len(closes) < int(ema_slow) + 1:
        return ManageConviction(0.0, 0, {}, "insufficient")
    ef = _ema_last(closes, ema_fast)
    es = _ema_last(closes, ema_slow)
    mom_raw = (ef - es) / a
    if not is_long:
        mom_raw = -mom_raw
    factors: Dict[str, Optional[float]] = {"momentum": tanh_norm(mom_raw, mom_scale)}
    # 구조 ref = 직전 확정 swing(fractal frac, policy_conviction 동일 로직) — 최근→과거 탐색.
    m = len(closes)
    fr = max(1, int(struct_frac))
    ref: Optional[float] = None
    for c in range(m - 1 - fr, fr - 1, -1):
        if is_long:
            if lows[c] == min(lows[c - fr:c + fr + 1]):
                ref = lows[c]
                break
        else:
            if highs[c] == max(highs[c - fr:c + fr + 1]):
                ref = highs[c]
                break
    if ref is not None and struct_scale > 0:      # struct_scale≤0 방어(div0 차단, Grok/deepseek S2)
        last = closes[-1]
        struct_raw = ((last - ref) if is_long else (ref - last)) / (struct_scale * a)
        factors["structure"] = tanh_norm(struct_raw, 1.0)
    return synthesize_conviction(factors)


def palette_factors(palette: Optional[Dict[str, object]]) -> Dict[str, Optional[float]]:
    """observe 소프트prior 팔레트(snapshot 파생) → 정규화[-1,1] factors.

    **record-only(2026-07-13 slice3): 라이브 conviction 결정은 미소비** — 부호/가중이 forward IC 로만
    확정될 대상이라(설계 §4: 소프트prior 가중 전부 forward 실측, exit-multi-factor 크립토 미검증) raw
    정규화값만 반환·저널한다. position-sign 미적용(예: funding 이 롱에 유리/불리인지는 forward IC 가 결정).
    성적표로 IC>0 확인된 인자만 이후 conviction 에 가중 편입(진입 market_state_score 와 동일 규율).

    정규화 anchor = 진입 market_state_score prior(_FUND_EXTREME 0.003·_BASIS_REF 0.001 등) 재사용.
    palette = {funding, oi_chg, lsr, basis, taker} raw dict. None/비유한 인자는 제외. 부작용 0.
    """
    if not palette:
        return {}
    out: Dict[str, Optional[float]] = {}
    _f = _finite(palette.get("funding"))
    if _f is not None:
        out["funding"] = tanh_norm(_f, 0.003)         # _FUND_EXTREME
    _oi = _finite(palette.get("oi_chg"))
    if _oi is not None:
        out["oi_chg"] = tanh_norm(_oi, 5.0)           # OI 변화 5%≈notable
    _lsr = _finite(palette.get("lsr"))
    if _lsr is not None:
        out["lsr"] = tanh_norm(_lsr - 1.0, 1.0)        # LSR 1.0=중립
    _b = _finite(palette.get("basis"))
    if _b is not None:
        out["basis"] = tanh_norm(_b, 0.001)            # _BASIS_REF
    _tk = _finite(palette.get("taker"))
    if _tk is not None:
        out["taker"] = tanh_norm(_tk - 1.0, 1.0)       # taker ratio 1.0=중립
    return out


__all__ = [
    "DEFAULT_MANAGE_WEIGHTS",
    "ManageConviction",
    "linear_norm",
    "tanh_norm",
    "manage_conviction_weights",
    "synthesize_conviction",
    "manage_trail_defer_theta",
    "manage_pyramid_conviction_theta",
    "manage_time_stop_conviction_theta",
    "manage_tp_downward_conviction_theta",
    "manage_be_defer_theta",
    "manage_be_defer_extra_r",
    "manage_promotion_conviction_theta",
    "manage_thesis_mss_defer_theta",
    "manage_heat_cap_conviction_floor",
    "heat_cap_conviction_scale",
    "conviction_from_candles",
    "palette_factors",
]
