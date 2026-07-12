"""IMP-362: Macro risk-regime SSOT provider.

"현재 시장 macro risk regime" 이라는 **단일 사실**을 한 곳에서 산출/캐시한다.
두 소비자가 이 provider 만 의존한다:

* scanner — ``engine.observe.scanner.market_data._resolve_market_regime()`` →
  ``MarketSnapshot.regime`` → signal ``_resolve_th`` (threshold cell 선택)
* signal  — ``engine.decide.signal.regime_preset_selector`` → 활성 엔진 preset 선택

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# macro_bias 는 모듈 속성으로 호출(테스트가 engine.macro_bias.compute_macro_bias 를 patch 가능)
import trade.observe.macro_bias as _macro_bias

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
_LAST_REGIME = ""  # 직전 *emit* 된 risk_regime (전이 observe 로깅 기준, _LOCK 보호)


def _utc_now() -> datetime:
    """dwell 히스테리시스 기준 wall-clock (테스트 주입용 — monkeypatch 가능).

    캐시 TTL 은 time.monotonic() 인데 RegimeStateStore dwell 은 wall-clock(ISO) 이므로
    둘을 섞지 않게 dwell 에는 항상 이 함수의 wall-clock 을 쓴다(시계 desync 차단).
    """
    return datetime.now(timezone.utc)


def _hysteresis_min() -> int:
    """R4-② dwell-time(분). default 0 = OFF(byte-identical 원시 라벨). 음수/오입력 → 0."""
    raw = os.getenv("CRYPTO_MACRO_REGIME_HYSTERESIS_MIN")
    if raw is None or raw.strip() == "":
        return 0
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return 0


def _hysteresis_store_path() -> Path:
    raw = os.getenv("CRYPTO_MACRO_REGIME_HYSTERESIS_PATH")
    if raw:
        return Path(raw)
    return Path("/Users/ljm/CRYPTO_PROJECT/data/regime_state/_macro.json")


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
        from trade.observe.scanner.us_market_client import USMarketClient
        _US_CLIENT = USMarketClient(cache_ttl_seconds=300)
    return _US_CLIENT


def get_macro_regime(force_refresh: bool = False) -> MacroRegimeSnapshot:
    """현재 macro regime SSOT 스냅샷.

    캐시 TTL 내면 캐시 반환. 만료/``force_refresh`` 시 1회 재산출(RLock).
    플래그 OFF → "neutral" 고정. compute 실패/이상값 → "neutral" 폴백(미캐시).
    """
    global _CACHE, _LAST_REGIME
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
        reasons = tuple((result or {}).get("reasons", ()) or ())

        # R4-② macro regime 히스테리시스 (2026-06-11): 원시 _classify_risk_regime 은 hard-threshold
        # (VIX≥25·SPX≤-1%·SPX≥0.5&VIX≤16 등, macro_bias.py:151-176)라 입력이 경계를 진동하면
        # OFF↔NEUTRAL↔ON whipsaw → preset(regime_preset_selector)·threshold cell(threshold_resolver)
        # 이 인접 스캔마다 교란된다. dwell-time 보류(기존 RegimeStateStore 재사용)로 평활:
        # CRYPTO_MACRO_REGIME_HYSTERESIS_MIN(분) >0 이면 min_duration 내 반대 flip 보류(직전 라벨 유지),
        # default 0=OFF → 원시 라벨 그대로(byte-identical). dwell 은 wall-clock(_utc_now), 캐시 TTL 은
        # monotonic — 의도적 분리(시계 desync 차단). 평활 실패는 원시 라벨 fail-soft(행동 보존).
        # 관측(항상, byte-identical): emit 라벨 *전이* 시 logger 기록 → flip-rate cohort
        # (scripts/analyze_macro_regime_transitions.py). enforce(HYSTERESIS_MIN>0)는 cohort+Codex 후.
        emit_upper = rr_upper
        hyst_min = _hysteresis_min()
        # degraded(데이터 일시중단 → transient NEUTRAL)는 dwell/전이에서 제외: 평활은 classifier
        # whipsaw(live 결과)만 대상이고, 데이터 outage 가 dwell 상태를 오염(NEUTRAL pin)하면 안 된다.
        if source != "degraded":
            if hyst_min > 0:
                try:
                    from trade.infra.state.regime_state import RegimeStateStore
                    store = RegimeStateStore(_hysteresis_store_path(), min_duration_minutes=hyst_min)
                    rec = store.propose(
                        rr_upper, reason=(";".join(reasons) or "macro"), now=_utc_now())
                    if rec.name in _VALID_UPPER:
                        emit_upper = rec.name
                    if emit_upper != rr_upper:
                        logger.info(
                            "[macro_regime] hysteresis held raw=%s emit=%s (dwell %dm)",
                            rr_upper, emit_upper, hyst_min,
                        )
                except Exception as exc:  # noqa: BLE001 — 평활 실패=원시 라벨 fail-soft(행동 보존)
                    logger.debug("[macro_regime] hysteresis propose failed: %s", exc)
                    emit_upper = rr_upper

            if emit_upper != _LAST_REGIME:
                logger.info(
                    "macro_regime_transition from=%s to=%s raw=%s hyst=%dm reasons=%s",
                    _LAST_REGIME or "INIT", emit_upper, rr_upper, hyst_min,
                    "|".join(reasons) or "-",
                )
                _LAST_REGIME = emit_upper

        snap = MacroRegimeSnapshot(
            risk_regime=emit_upper,
            threshold_regime=emit_upper.lower(),
            reasons=reasons,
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
    global _CACHE, _LAST_REGIME
    with _LOCK:
        _CACHE = None
        _LAST_REGIME = ""


__all__ = ("MacroRegimeSnapshot", "get_macro_regime", "reset_cache")
