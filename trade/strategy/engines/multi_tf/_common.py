"""Shared helpers for the multi_tf signal package.

Only utility code lives here — every engine still owns its own evaluate()
to preserve the project's "one engine = one file" convention.
"""

from __future__ import annotations

import os
from typing import Optional, Sequence

from trade.observe.analysis.technical import ema_series, wilder_atr


def _build_allowed_symbols() -> frozenset:
    """CRYPTO_MTF_ALLOWED_SYMBOLS env로 오버라이드 가능.
    미설정 시 운영 4종 기본값. 콤마 구분, 예: BTCUSDT,ETHUSDT,DOGEUSDT"""
    raw = os.getenv("CRYPTO_MTF_ALLOWED_SYMBOLS", "").strip()
    if raw:
        return frozenset(s.strip().upper() for s in raw.split(",") if s.strip())
    return frozenset({"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"})

ALLOWED_SYMBOLS = _build_allowed_symbols()


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def average_volume(volumes, lookback: int) -> Optional[float]:
    """Mean of the *previous* ``lookback`` volumes (excludes the current bar).

    Returns None if there are not enough bars.
    """
    if len(volumes) < lookback + 1:
        return None
    window = volumes[-1 - lookback:-1]
    if not window:
        return None
    return sum(window) / len(window)


# 1h HTF 추세정렬 판정 (RC-1 처방 — 2026-07-06 추세 스캘핑 진단).
# 저TF 추세추종 엔진(Scalp1m/Scalp1mAlma/Day5m)이 상위추세(1h) 컨텍스트 없이
# 단일TF 지표만으로 chop 구간에서 역행 발화하던 결함을 차단한다. 패턴 SSOT = Day15m
# (day_15m_signal.py:98-105, 1h EMA20 vs EMA50) — 5개 저TF 엔진 중 유일하게 HTF 정렬을
# 보유했고 페이퍼/데모 양 venue 실측에서 일관 최선(session_20260706 진단 §3).
_HTF_EMA_FAST = 20
_HTF_EMA_SLOW = 50


def htf_trend_bias(
    candles_1h: Sequence,
    fast: int = _HTF_EMA_FAST,
    slow: int = _HTF_EMA_SLOW,
) -> Optional[str]:
    """1h EMA(fast) vs EMA(slow) 추세 방향 → 'long' / 'short' / None.

    ⚠️ **추세추종(trend-following) 엔진 전용** (§3-J latent-coupling, 2-lens 검수 T3): 호출부가
    `side != bias → 차단`으로 쓰면 상위추세 정렬 setup 만 통과시킨다. **reversal/counter-trend/
    mean-reversion 엔진에 재사용 금지** — 역추세 setup(예: 지지 반등 롱 in 하락 1h)을 부당 차단한다.
    신규 배선 시 style/방향성 분리(도리#1 = per-engine setup 정의이지 pipeline 방향 veto 아님).

    None = 데이터 불충분(< ``slow`` 봉) 또는 flat(EMA 동률). **불충분=None=fail-open**: 호출 엔진은
    None 이면 게이트를 건너뛴다. fail-open 은 candles_1h 가 **실제로 부재/부족할 때만** 발동한다 —
    ①정적 단위테스트(candles_1h=[]) ②라이브 API degradation(<50봉). 라이브 producer
    (market_data.py:342, 1h 100봉 fetch)·백테 simulator(simulator.py:246, 1h 60봉 공급) **양쪽 다
    ≥50봉을 채우므로 게이트는 라이브·백테 공히 활성**(2-lens T7 — parity 상 desirable). ``ema_series``
    는 봉 수 < period 여도 bar[0] 시드 degraded EMA 를 반환하므로(부정확) ``slow`` 봉 하한을 강제한다.
    """
    if not candles_1h or len(candles_1h) < slow:
        return None
    closes = [c.close for c in candles_1h]
    ema_fast = ema_series(closes, fast)
    ema_slow = ema_series(closes, slow)
    if not ema_fast or not ema_slow:
        return None
    f, s = ema_fast[-1], ema_slow[-1]
    if f > s:
        return "long"
    if f < s:
        return "short"
    return None


def htf_chop(
    candles_1h: Sequence,
    min_sep_atr: float = 0.5,
    fast: int = _HTF_EMA_FAST,
    slow: int = _HTF_EMA_SLOW,
    atr_period: int = 14,
) -> Optional[bool]:
    """1h chop(약추세) 감지 — EMA20/50 분리 < ``min_sep_atr`` × 1h ATR = 방향 불명확(chop).

    근본(2026-07-13 진단): `htf_trend_bias`는 EMA가 *정확히* 같을 때만 None이라 1h가 살짝만 기울어도
    방향을 줘 → 약추세(chop)에서 모멘텀/돌파 엔진이 발화(거짓돌파·whipsaw). 이 primitive가 **분리 크기**로
    chop 을 판정해 그 구간 억제(외부 SOTA: 돌파/모멘텀은 추세장에서만, chop 억제 = 견고).

    임계 = **ATR-상대**(가격% 아님 — 심볼·변동성 불변, 0-A 정합). 0.5 = EMA20/50가 반 ATR 안 = 무의미
    분리 = chop. env ``CRYPTO_HTF_CHOP_MIN_SEP_ATR`` 튜닝(prior, backtest 게이트로 확정 대상).

    반환: True=chop(억제) · False=명확추세 · None=데이터부족(< ``slow`` 봉 = fail-open, 억제 안 함).
    """
    if not candles_1h or len(candles_1h) < slow:
        return None
    closes = [c.close for c in candles_1h]
    ef = ema_series(closes, fast)
    es = ema_series(closes, slow)
    if not ef or not es:
        return None
    try:
        atr = wilder_atr(list(candles_1h), atr_period)
    except Exception:  # noqa: BLE001
        atr = None
    if not atr or atr <= 0:
        return None
    thr = env_float("CRYPTO_HTF_CHOP_MIN_SEP_ATR", min_sep_atr)
    return abs(ef[-1] - es[-1]) < thr * atr


def htf_chop_enabled() -> bool:
    """1h chop 억제 게이트 on/off (default ON=risk-reducing, env=0 rollback). 개별 무기 토글(도리)."""
    return env_flag("CRYPTO_HTF_CHOP_GATE_ENABLED", default=True)


def lowtf_htf_align_enabled() -> bool:
    """저TF 추세엔진 HTF 정렬 게이트 on/off (default ON=live).

    rollback = ``CRYPTO_LOWTF_HTF_ALIGN_ENABLED=0`` → 게이트 무영향(진단 前 거동).
    개별 무기 on/off 규약(도리) — 방식개편 토글 아님.
    """
    return env_flag("CRYPTO_LOWTF_HTF_ALIGN_ENABLED", default=True)
