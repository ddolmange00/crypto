"""지지/저항 인식 진입 게이트 (S/R-aware entry) — 결정론, LLM 무관.

주인님 지시(2026-06-08): "하락추세 단타라도 *주요 지지선*에 숏치면 불트랩에 당함. 지지선
닿으면 오히려 롱이 고수. 지금처럼 지지선에 계속 숏 = 개미 매매." → 신호 방향이 주요 S/R
레벨과 **반대로 불리**하면(숏인데 주요 지지선 근접 / 롱인데 주요 저항선 근접) 진입 차단.

원리(고수 매매):
    - 주요 *지지선* 근접 → 숏 금지(반등 bull-trap). 그 자리는 롱 자리(SupportDipLong 엔진 담당).
    - 주요 *저항선* 근접 → 롱 금지(거부 down). 그 자리는 숏 자리.
    - 허용(좋은 셋업): 숏+저항, 롱+지지. (이 게이트는 *불리한 방향*만 막는다.)

검증된 `engine.analysis.key_levels.analyze_key_levels` 재사용. "주요"=strength≥임계(PDL/PWL=4~5,
intraday swing=2 제외). 보수: proximity_pct 내 + 주요 레벨만. 모드 off/observe/enforce.
안전: 데이터부족/레벨없음/방향유리 → allow. additive 보호 → executor 가 fail-OPEN 으로 감쌈
(게이트 버그가 전 진입 정지 금지). 게이트 자체는 broad-except 로 버그 마스킹 안 함(0-A).
"""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.analysis.key_levels import analyze_key_levels
from engine.analysis.technical import rsi as _rsi

logger = logging.getLogger(__name__)

_FALSE = {"", "0", "false", "no", "off"}


def sr_entry_gate_mode() -> str:
    """off | observe | enforce. default observe(차단 안 함, would-be 로깅)."""
    raw = os.environ.get("CRYPTO_SR_ENTRY_GATE_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "observe"


def _resistance_enforce() -> bool:
    """롱-into-resistance 차단을 enforce 할지. default off(observe). Codex S2: 데이터연구는
    *지지선(PDL/PWL)* 측만 검증됨 — 저항 대칭(롱-into-resistance)은 미검증이라 enforce 모드여도
    이 플래그 전까진 관측만(would_block 로깅, 미차단). 저항측 별도 연구 통과 시 ON."""
    return os.environ.get("CRYPTO_SR_RESISTANCE_ENFORCE", "0").strip().lower() not in _FALSE


def _capit_enabled() -> bool:
    return os.environ.get("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", "1").strip().lower() not in _FALSE


def _capit_rsi_max() -> float:
    try:
        return float(os.environ.get("CRYPTO_SR_CAPIT_RSI_MAX", "30"))
    except (TypeError, ValueError):
        return 30.0


def _capit_vol_mult() -> float:
    try:
        return float(os.environ.get("CRYPTO_SR_CAPIT_VOL_MULT", "2.0"))
    except (TypeError, ValueError):
        return 2.0


def _capit_drop_pct() -> float:
    try:
        return float(os.environ.get("CRYPTO_SR_CAPIT_DROP_PCT", "-0.03"))
    except (TypeError, ValueError):
        return -0.03


def detect_capitulation_breakdown(snapshot: Any) -> bool:
    """순수 capitulation 탐지(1h): RSI<30 + 거래량≥2x(prev-20avg) + 6봉 급락(≤-3%). *enable 게이트 없음*.

    Codex S2 decouple(2026-06-08): SR 게이트의 capitulation 예외(숏 허용)와 SupportDipLong 의
    capitulation 가드(롱 진입 보류)가 *독립 flag* 로 같은 탐지를 공유하도록, 탐지 로직만 분리.
    각 호출부가 자기 flag(CRYPTO_SR_CAPIT_EXCEPTION_ENABLED / CRYPTO_SUPPORT_DIP_CAPIT_GUARD)로 게이트.

    근거 — `scripts/support_bounce_study.py` (5y, 3심볼, ~5k swing 이벤트, Codex /codex-quant 검증):
    swing TF(1h 진입 + 일/주 PDL·PWL 레벨)에서 세 조건 *동시* 충족 시 지지선이 **~69% 붕괴**
    (평시 터치는 ~70% 반등). thresholds 는 env 로 튜닝."""
    candles_1h = getattr(snapshot, "candles_1h", None) or ()
    if len(candles_1h) < 25:
        return False
    closes = [float(getattr(c, "close", 0) or 0) for c in candles_1h]
    vols = [float(getattr(c, "volume", 0) or 0) for c in candles_1h]
    # Codex S2: finite(NaN/inf) 가드 — NaN 은 <=/>=/> 비교를 모두 통과해 잘못 True 가능.
    # RSI 는 *전체* closes 를 쓰므로 subset 이 아니라 전 리스트를 검사(앞쪽 inf 가 RSI 오염).
    if not all(math.isfinite(x) and x > 0 for x in closes):
        return False
    if not all(math.isfinite(v) and v >= 0 for v in vols):
        return False
    r = _rsi(closes, 14)
    if r is None or not math.isfinite(r) or r >= _capit_rsi_max():
        return False
    prev = vols[-21:-1]
    avg = sum(prev) / len(prev) if prev else 0.0
    if avg <= 0 or vols[-1] < _capit_vol_mult() * avg:
        return False
    if (closes[-1] - closes[-7]) / closes[-7] > _capit_drop_pct():
        return False
    return True


def is_capitulation_breakdown(snapshot: Any) -> bool:
    """SR 게이트용 — CRYPTO_SR_CAPIT_EXCEPTION_ENABLED 게이트 + 탐지(decouple wrapper)."""
    return _capit_enabled() and detect_capitulation_breakdown(snapshot)


def _proximity_pct() -> float:
    try:
        return max(0.0, float(os.environ.get("CRYPTO_SR_ENTRY_GATE_PROXIMITY_PCT", "0.005")))
    except (TypeError, ValueError):
        return 0.005


def _min_strength() -> int:
    """"주요" 레벨 최소 strength(PDL/PWL=4). intraday swing(2) 제외 → 노이즈 과차단 방지."""
    try:
        return int(os.environ.get("CRYPTO_SR_ENTRY_GATE_MIN_STRENGTH", "4"))
    except (TypeError, ValueError):
        return 4


@dataclass(frozen=True)
class SRGateResult:
    blocks: bool
    would_block: bool
    reason: str
    level_type: str = ""
    level_price: float = 0.0
    distance_pct: float = 0.0


_ALLOW = SRGateResult(False, False, "")


def _nearest_strong(levels, current_price: float, want_support: bool,
                    proximity: float, min_strength: int) -> Optional[Any]:
    """current_price proximity 내 주요(strength≥min) 지지/저항 레벨 중 가장 가까운 것."""
    best = None
    best_dist = proximity + 1.0
    for lvl in levels or ():
        price = float(getattr(lvl, "price", 0.0) or 0.0)
        if price <= 0:
            continue
        if int(getattr(lvl, "strength", 0) or 0) < min_strength:
            continue
        is_sup = bool(getattr(lvl, "is_support", lambda: False)())
        is_res = bool(getattr(lvl, "is_resistance", lambda: False)())
        if want_support and not is_sup:
            continue
        if not want_support and not is_res:
            continue
        # 가격 위치(role-flip 과차단 방지, Codex S2): 지지는 현재가가 그 *위/at*(위에서 테스트=
        # 불트랩)일 때만, 저항은 현재가가 그 *아래/at*(아래서 테스트=거부)일 때만 차단. 이미 돌파한
        # 레벨(지지 아래로 이탈한 breakdown / 저항 위로 돌파한 breakout)은 제외(정상 추세진입 허용).
        if want_support and current_price < price:
            continue  # 현재가 < 지지 = 지지 하향이탈(breakdown) → 숏 정상, 미차단
        if (not want_support) and current_price > price:
            continue  # 현재가 > 저항 = 저항 상향돌파(breakout) → 롱 정상, 미차단
        dist = abs(current_price - price) / current_price if current_price > 0 else 1.0
        if dist <= proximity and dist < best_dist:
            best, best_dist = lvl, dist
    return best


def evaluate_sr_entry_gate(signal: Any, snapshot: Any) -> SRGateResult:
    """신호 방향이 주요 S/R 과 불리(숏↔지지 / 롱↔저항)하면 차단(enforce)/로깅(observe)."""
    mode = sr_entry_gate_mode()
    if mode == "off":
        return _ALLOW
    side = str(getattr(signal, "side", "") or "").lower()
    if side not in ("long", "short"):
        return _ALLOW
    price = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    candles_1d = getattr(snapshot, "candles_1d", None) or None
    if price <= 0 or not candles_1d:
        return _ALLOW
    candles_1h = getattr(snapshot, "candles_1h", None) or None

    report = analyze_key_levels(price, candles_1d, candles_1h, proximity_pct=_proximity_pct())

    # 숏 → 주요 지지선 근접이면 불트랩 차단. 롱 → 주요 저항선 근접이면 거부 차단.
    want_support = (side == "short")
    lvl = _nearest_strong(report.levels, price, want_support, _proximity_pct(), _min_strength())
    if lvl is None:
        return _ALLOW

    lvl_price = float(getattr(lvl, "price", 0.0) or 0.0)
    dist = abs(price - lvl_price) / price if price > 0 else 0.0

    # 붕괴(capitulation) 예외: 숏-at-support 인데 붕괴 시그니처(RSI<30+vol≥2x+급락)면 지지선이
    # ~69% 무너짐(데이터) → 숏 정당 → 차단 안 함(불트랩이 아니라 진짜 breakdown). 롱-into-resistance
    # 에는 미적용(연구 대상=지지선). default ON, env 로 off/튜닝.
    if want_support and is_capitulation_breakdown(snapshot):
        # Codex S3 관측: capitulation allow 는 would_block=False 라 journal 미기록 → 로그로 표면화.
        logger.info(
            "[sr_gate] capitulation breakdown — short allowed at %s %.6g (dist=%.2f%%)",
            getattr(lvl, "level_type", "?"), lvl_price, dist * 100,
        )
        return SRGateResult(
            blocks=False, would_block=False,
            reason=f"capitulation_breakdown_short_allowed: level={getattr(lvl,'level_type','?')} "
                   f"price={lvl_price:.6g} dist={dist*100:.2f}%",
            level_type=str(getattr(lvl, "level_type", "")),
            level_price=lvl_price, distance_pct=round(dist * 100, 3),
        )

    label = "short_into_support_bulltrap" if want_support else "long_into_resistance"
    reason = (
        f"{label}: side={side} level={getattr(lvl, 'level_type', '?')} "
        f"price={lvl_price:.6g} strength={getattr(lvl, 'strength', 0)} dist={dist*100:.2f}%"
    )
    # Codex S2 scope: support/short 측만 데이터 검증됨 → enforce. resistance/long 측은 별도 검증
    # 전까진 enforce 모드여도 관측만(would_block=True, blocks=False), CRYPTO_SR_RESISTANCE_ENFORCE 로 ON.
    if want_support:
        _blocks = (mode == "enforce")
    else:
        _blocks = (mode == "enforce" and _resistance_enforce())
    return SRGateResult(
        blocks=_blocks,
        would_block=True,
        reason=reason,
        level_type=str(getattr(lvl, "level_type", "")),
        level_price=lvl_price,
        distance_pct=round(dist * 100, 3),
    )


__all__ = [
    "sr_entry_gate_mode", "evaluate_sr_entry_gate", "SRGateResult",
    "is_capitulation_breakdown", "detect_capitulation_breakdown",
]
