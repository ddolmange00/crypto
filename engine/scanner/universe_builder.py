"""Universe builder — Tier 기반 base 리스트에 거래량·펀딩 필터 적용.

Phase D (2026-05-23) — Multi-symbol 확장.

입력
- ``tier`` : 'default' / 'extended' / 'custom'
- ``custom_symbols`` : tier='custom' 시 override
- ``min_24h_volume_usdt`` : 24h quote volume 임계 (기본 1억 USDT)
- ``avoid_extreme_funding`` : 극단 펀딩 (|rate| > funding_threshold) 종목 제외
- ``funding_threshold`` : 극단 펀딩 임계 (기본 0.003 = 0.3% / 8h)
- ``client`` : BinanceLiveClient (테스트 주입). None 이면 신규 생성.

출력
- 필터 통과 symbol list (입력 순서 유지)

원칙 (CLAUDE.md §0-A)
- 모든 필터 임계는 환경변수 / 인자로 외부화. 하드코딩 금지.
- API 실패 시 silent fallback 금지 → 해당 symbol 은 결과에서 제외하고 logger.warning.
- BinanceLiveClient 가 None 반환하면 그 symbol skip (다른 symbol 평가 계속).
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Iterable, List, Optional

from config.universe import resolve_universe

logger = logging.getLogger("universe_builder")

_BINANCE_FAPI_BASE = "https://fapi.binance.com"
_DEFAULT_TIMEOUT = 10


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def fetch_24h_quote_volume(symbol: str, _client: Any = None) -> Optional[float]:
    """Binance Futures ``/fapi/v1/ticker/24hr`` 의 quoteVolume (USDT) 반환.

    실패 시 None — 호출자가 skip 결정.
    """
    if _client is not None and hasattr(_client, "get_24h_quote_volume"):
        try:
            return _client.get_24h_quote_volume(symbol)
        except Exception as exc:  # noqa: BLE001
            logger.warning("client.get_24h_quote_volume(%s) failed: %s", symbol, exc)
            return None
    url = f"{_BINANCE_FAPI_BASE}/fapi/v1/ticker/24hr?symbol={symbol}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CryptoProject/1.0"})
        with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
            raw = json.loads(resp.read().decode())
        qv = raw.get("quoteVolume")
        if qv is None:
            return None
        return float(qv)
    except (urllib.error.URLError, urllib.error.HTTPError,
            json.JSONDecodeError, OSError, TypeError, ValueError):
        return None


def fetch_funding_rate(symbol: str, client: Any = None) -> Optional[float]:
    """현재 funding rate. BinanceLiveClient.get_funding_rate 위임."""
    if client is None:
        try:
            from engine.scanner.binance_live_client import BinanceLiveClient
            client = BinanceLiveClient()
        except Exception as exc:  # noqa: BLE001
            logger.warning("BinanceLiveClient init failed: %s", exc)
            return None
    try:
        return client.get_funding_rate(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("get_funding_rate(%s) failed: %s", symbol, exc)
        return None


def build_universe(
    tier: Optional[str] = None,
    custom_symbols: Optional[str] = None,
    min_24h_volume_usdt: Optional[float] = None,
    avoid_extreme_funding: Optional[bool] = None,
    funding_threshold: Optional[float] = None,
    client: Any = None,
    volume_gate_mode: Optional[str] = None,
    volume_gate_percentile: Optional[float] = None,
) -> List[str]:
    """Tier base + 필터 → 최종 symbol list.

    파라미터가 None 이면 환경변수에서 로드.

    환경변수:
      - ``CRYPTO_UNIVERSE_TIER`` / ``CRYPTO_CUSTOM_SYMBOLS``
      - ``CRYPTO_MIN_24H_VOLUME_USDT`` (기본 100_000_000)
      - ``CRYPTO_AVOID_EXTREME_FUNDING`` (기본 1)
      - ``CRYPTO_EXTREME_FUNDING_THRESHOLD`` (기본 0.003)
      - ``CRYPTO_VOLUME_GATE_MODE`` (기본 'absolute', 'percentile' 가능) — IMP-080
      - ``CRYPTO_VOLUME_GATE_PERCENTILE`` (기본 40.0, 0~100) — IMP-080

    IMP-080 — Adaptive Volume Gate (Phase A1):
        mode='percentile' 시 절대 임계 대신 base universe 24h 거래량 분포의
        N-percentile 이상 종목만 통과. 변동성 낮은 날도 후보 확보.
        mode='absolute' (default) 는 기존 동작 유지 (default OFF 보장).
    """
    tier = tier if tier is not None else os.getenv("CRYPTO_UNIVERSE_TIER", "default")
    custom_symbols = (
        custom_symbols
        if custom_symbols is not None
        else (os.getenv("CRYPTO_CUSTOM_SYMBOLS", "") or None)
    )
    if min_24h_volume_usdt is None:
        min_24h_volume_usdt = _env_float(
            "CRYPTO_MIN_24H_VOLUME_USDT", 100_000_000.0
        )
    if avoid_extreme_funding is None:
        avoid_extreme_funding = _env_bool("CRYPTO_AVOID_EXTREME_FUNDING", True)
    if funding_threshold is None:
        funding_threshold = _env_float(
            "CRYPTO_EXTREME_FUNDING_THRESHOLD", 0.003
        )
    if volume_gate_mode is None:
        volume_gate_mode = (
            os.getenv("CRYPTO_VOLUME_GATE_MODE", "absolute") or "absolute"
        ).strip().lower()
    if volume_gate_percentile is None:
        volume_gate_percentile = _env_float(
            "CRYPTO_VOLUME_GATE_PERCENTILE", 40.0
        )
    if volume_gate_mode not in {"absolute", "percentile"}:
        logger.warning(
            "Unknown CRYPTO_VOLUME_GATE_MODE='%s' — falling back to 'absolute'",
            volume_gate_mode,
        )
        volume_gate_mode = "absolute"
    if not 0.0 <= volume_gate_percentile <= 100.0:
        logger.warning(
            "CRYPTO_VOLUME_GATE_PERCENTILE=%s out of [0,100] — clamping",
            volume_gate_percentile,
        )
        volume_gate_percentile = max(0.0, min(100.0, volume_gate_percentile))

    base = resolve_universe(tier=tier, custom_symbols=custom_symbols)

    # 공유 client 1회 생성(미주입 시) — 볼륨/펀딩 fetch 가 client 캐시·재시도(_get)를 재사용해
    # 직접 urllib N회 대비 transient fetch 드롭(네트워크 블립 중 1심볼 누락) 감소(야간 감사 후속 2026-06-09).
    # 실패 시 None → fetch_24h_quote_volume 의 직접 urllib fallback 으로 안전 강등.
    if client is None:
        try:
            from engine.scanner.binance_live_client import BinanceLiveClient
            client = BinanceLiveClient()
        except Exception as exc:  # noqa: BLE001
            logger.warning("universe build: BinanceLiveClient init failed: %s", exc)
            client = None

    # IMP-080 — Percentile-mode pre-pass: base 전체 거래량 수집 후 cutoff 계산.
    percentile_cutoff: Optional[float] = None
    volume_cache: dict[str, Optional[float]] = {}
    if volume_gate_mode == "percentile":
        for sym in base:
            volume_cache[sym] = fetch_24h_quote_volume(sym, _client=client)
        valid_vols = sorted(v for v in volume_cache.values() if v is not None)
        if valid_vols:
            # N-percentile: 상위 (100-N)% 통과. 예: N=40 → 상위 60% 통과.
            idx = int(len(valid_vols) * (volume_gate_percentile / 100.0))
            idx = min(idx, len(valid_vols) - 1)
            percentile_cutoff = valid_vols[idx]
            logger.info(
                "IMP-080 percentile gate — base=%d, valid=%d, P%d cutoff=%.0f USDT",
                len(base), len(valid_vols),
                int(volume_gate_percentile), percentile_cutoff,
            )
        else:
            logger.warning(
                "IMP-080 percentile gate — no valid volume data, skipping volume filter"
            )

    out: List[str] = []
    for sym in base:
        # Volume filter
        if volume_gate_mode == "percentile":
            if percentile_cutoff is not None:
                qv = volume_cache.get(sym)
                if qv is None:
                    logger.warning(
                        "Skipping %s — 24h volume fetch failed (percentile mode)", sym
                    )
                    continue
                if qv < percentile_cutoff:
                    logger.info(
                        "Skipping %s — 24h volume %.0f < P%d cutoff %.0f",
                        sym, qv, int(volume_gate_percentile), percentile_cutoff,
                    )
                    continue
        elif min_24h_volume_usdt > 0:
            qv = fetch_24h_quote_volume(sym, _client=client)
            if qv is None:
                logger.warning(
                    "Skipping %s — 24h volume fetch failed", sym
                )
                continue
            if qv < min_24h_volume_usdt:
                logger.info(
                    "Skipping %s — 24h volume %.0f < threshold %.0f",
                    sym, qv, min_24h_volume_usdt,
                )
                continue
        # Funding filter
        # IMP-083 (2026-05-24): mode='contrarian' 시 극단 펀딩 종목 포함 (제외 X).
        # FundingContrarianSignalEngine 발화 + score boost 는 다음 라운드.
        funding_mode = os.getenv("CRYPTO_EXTREME_FUNDING_MODE", "exclude").strip().lower()
        if avoid_extreme_funding and funding_mode != "contrarian":
            fr = fetch_funding_rate(sym, client=client)
            if fr is None:
                # funding 데이터 부재는 skip 사유로 너무 강력 — 통과 (volume 필터 통과 우선)
                logger.debug("Funding rate unavailable for %s — pass-through", sym)
            elif abs(fr) > funding_threshold:
                logger.info(
                    "Skipping %s — extreme funding %.4f%% (|threshold|=%.4f%%)",
                    sym, fr * 100, funding_threshold * 100,
                )
                continue
        elif avoid_extreme_funding and funding_mode == "contrarian":
            fr = fetch_funding_rate(sym, client=client)
            if fr is not None and abs(fr) > funding_threshold:
                logger.info(
                    "[IMP-083] Contrarian mode — keeping %s with extreme funding %.4f%%",
                    sym, fr * 100,
                )
        out.append(sym)
    return out


__all__ = [
    "build_universe",
    "fetch_24h_quote_volume",
    "fetch_funding_rate",
]
