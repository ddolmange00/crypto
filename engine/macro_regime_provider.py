"""IMP-362: Macro risk-regime SSOT provider.

"현재 시장 macro risk regime" 이라는 **단일 사실**을 한 곳에서 산출/캐시한다.
두 소비자가 이 provider 만 의존한다:

* scanner — ``engine.scanner.market_data._resolve_market_regime()`` →
  ``MarketSnapshot.regime`` → signal ``_resolve_th`` (threshold cell 선택)
* signal  — ``engine.signal.regime_preset_selector`` → 활성 엔진 preset 선택

근본 원인(고친 것)
------------------
IMP-361 이전: regime 이 두 곳(scanner ``_resolve_market_regime`` + signal
``regime_preset_selector``)에서 **독립 산출**됐다. 각자 ``compute_macro_bias()`` 를
자체(또는 무) 캐시로 호출 → ① 같은 scan 안에서 두 경로가 다른 regime 을 볼 수 있고
(preset=보수 + threshold=느슨 같은 안전 약화 조합), ② 계약(대문자 ON/OFF/NEUTRAL vs
소문자 on/off/neutral)이 call site 마다 ``.lower()``/대문자 비교로 흩어져 드리프트했다.

설계
----
* 단일 캐시 스냅샷 — ``RLock`` + monotonic TTL(``CRYPTO_REGIME_CACHE_TTL_SEC``, 기본 300s).
  스캔 루프(daemon) + telegram 스레드 동시 접근 → RLock 보호.
* TTL 캐시가 scan 당 ``1(preset) + N(symbol)`` 중복 호출을 **TTL 당 1회**로 수렴 →
  Codex S3(매 snapshot ``compute_macro_bias`` → 새 USMarketClient/FRED fetch) 해소.
  추가로 공유 ``USMarketClient`` 를 소유해 TTL 갱신 시에도 5분 하위 캐시를 재사용.
* 명시 계약 필드 — ``risk_regime``(대문자) + ``threshold_regime``(소문자) 둘 다 제공 →
  call site 가 casing 을 재유도하지 않는다(드리프트 차단).
* 플래그 ``CRYPTO_MACRO_REGIME_RESOLVE_ENABLED``(기본 ON) — OFF 면 regime 을
  "NEUTRAL"/"neutral" 로 고정(IMP-361 OFF 동작과 동일 = 롤백 경로).
* compute 실패/이상값 → "neutral" 안전 폴백(스냅샷 ``error`` 기록, 캐시 미저장 →
  다음 호출 재시도).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# macro_bias 는 모듈 속성으로 호출(테스트가 engine.macro_bias.compute_macro_bias 를 patch 가능)
import engine.macro_bias as _macro_bias

_VALID_UPPER = ("ON", "OFF", "NEUTRAL")


@dataclass(frozen=True)
class MacroRegimeSnapshot:
    """Scan-cycle 동안 불변인 regime 사실. 두 소비자가 동일 객체에서 읽는다."""

    risk_regime: str            # "ON" | "OFF" | "NEUTRAL" (preset selector 계약)
    threshold_regime: str       # "on" | "off" | "neutral" (threshold_resolver 계약)
    reasons: Tuple[str, ...] = ()
    source: str = "live"        # live | cache | degraded | disabled | error
    as_of: float = 0.0          # time.monotonic() at compute
    error: Optional[str] = None


# ── module state ──────────────────────────────────────────────────────
_LOCK = threading.RLock()
_CACHE: Optional[MacroRegimeSnapshot] = None
_US_CLIENT = None  # lazily-built shared USMarketClient (5min 하위 캐시 재사용)


def _resolve_enabled() -> bool:
    raw = os.getenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _ttl_seconds() -> float:
    raw = os.getenv("CRYPTO_REGIME_CACHE_TTL_SEC")
    if raw is None or raw.strip() == "":
        return 300.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 300.0


def _neutral_snapshot(source: str, error: Optional[str] = None) -> MacroRegimeSnapshot:
    return MacroRegimeSnapshot(
        risk_regime="NEUTRAL",
        threshold_regime="neutral",
        reasons=(),
        source=source,
        as_of=time.monotonic(),
        error=error,
    )


def _get_us_client():
    """공유 USMarketClient (5분 캐시). compute 호출에 주입해 중복 fetch 방지."""
    global _US_CLIENT
    if _US_CLIENT is None:
        from engine.scanner.us_market_client import USMarketClient
        _US_CLIENT = USMarketClient(cache_ttl_seconds=300)
    return _US_CLIENT


def get_macro_regime(force_refresh: bool = False) -> MacroRegimeSnapshot:
    """현재 macro regime SSOT 스냅샷.

    캐시 TTL 내면 캐시 반환. 만료/``force_refresh`` 시 1회 재산출(RLock).
    플래그 OFF → "neutral" 고정. compute 실패/이상값 → "neutral" 폴백(미캐시).
    """
    global _CACHE
    if not _resolve_enabled():
        return _neutral_snapshot(source="disabled")

    now = time.monotonic()
    with _LOCK:
        cached = _CACHE
        if (
            not force_refresh
            and cached is not None
            and (now - cached.as_of) < _ttl_seconds()
        ):
            return cached

        try:
            result = _macro_bias.compute_macro_bias(us_client=_get_us_client())
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[macro_regime_provider] compute_macro_bias failed: %s — NEUTRAL fallback",
                exc,
            )
            return _neutral_snapshot(source="error", error=str(exc))

        rr_upper = str((result or {}).get("risk_regime", "") or "").upper()
        if rr_upper not in _VALID_UPPER:
            logger.warning(
                "[macro_regime_provider] unexpected risk_regime=%r → NEUTRAL fallback",
                rr_upper,
            )
            snap = _neutral_snapshot(
                source="degraded", error=f"invalid risk_regime={rr_upper!r}"
            )
            return snap

        source = str((result or {}).get("source", "live"))
        snap = MacroRegimeSnapshot(
            risk_regime=rr_upper,
            threshold_regime=rr_upper.lower(),
            reasons=tuple((result or {}).get("reasons", ()) or ()),
            source=source,
            as_of=time.monotonic(),
            error=None,
        )
        # IMP-362 (Codex S2-B): degraded(yfinance/FRED 일시 실패 → indices 부재로
        # NEUTRAL) 결과는 캐시하지 않는다. 캐시하면 데이터 복구 후에도 최대 TTL 동안
        # neutral 에 고정된다. 미캐시 → 다음 호출 재시도(하위 USMarketClient 5분 캐시가
        # 폭주는 흡수). live/cache 결과만 TTL 캐시.
        if source != "degraded":
            _CACHE = snap
        return snap


def reset_cache() -> None:
    """provider regime 캐시 강제 만료 (테스트/모니터링용).

    IMP-362 (Codex S3): 하위 공유 USMarketClient 의 5분 캐시는 의도적으로 유지한다
    (regime 재산출 시 같은 macro 입력 재사용 = scan-cycle 동일성에 유리). 외부 데이터
    강제 refetch 가 필요한 경우는 USMarketClient 를 직접 다뤄야 한다(이 함수 범위 밖).
    """
    global _CACHE
    with _LOCK:
        _CACHE = None


__all__ = ("MacroRegimeSnapshot", "get_macro_regime", "reset_cache")
