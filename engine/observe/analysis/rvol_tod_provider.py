"""AB-0027 / IMP-377 D3 — RVOL time-of-day baseline provider.

문제: 브레이크아웃 엔진들의 거래량 확인 게이트(`last_vol >= mult × avg20`)가 **평탄
avg20**(직전 20봉≈5시간 평균)을 baseline 으로 쓴다. 그러나 코인 거래량은 시각·요일
시즌성이 거대하다(실측 2026-06-06: BTC/ETH 모두 최번/최한산 UTC시각 볼륨비 ~4.6x,
평일/주말 ~2.05x). 평탄 baseline 은 ① US세션(13-15h UTC)엔 이미 높아 진짜 돌파를 놓치고
② 한산대(19-23h·03-05h)엔 낮아 얇은 유동성의 가짜 돌파를 통과시킨다.

해법: **동일 (UTC시각, 평일/주말) 버킷의 과거 거래량 중앙값**을 baseline 으로 제공.
"지금 이 시각 기준으로 비정상 볼륨인가"를 공정하게 판정한다. 중앙값(평균 아님) = 엔진이
잡으려는 그 스파이크에 baseline 이 오염되지 않게.

설계(`macro_regime_provider` 미러):
* RLock + monotonic TTL 캐시(`CRYPTO_RVOL_TOD_CACHE_TTL_SEC`, 기본 300s). 스캔 daemon +
  telegram 스레드 동시접근 보호. 네트워크 fetch 를 TTL 당 (symbol,interval) 1회로 수렴.
* 데이터원 = `binance_live_client.get_klines_range`(None=실패 / []=빈범위 구분 → 실패 미캐시).
* **결정성**: 기준시각은 항상 `candles[-1].timestamp`(UTC), **절대 datetime.now() 안 씀** →
  테스트 결정성 + 백테/replay lookahead 안전.
* **lookahead 가드(S0)**: 버킷 표본에서 **현재봉 제외**(timestamp < 기준시각). 현재봉이 자기
  baseline 을 부풀리면 안 됨. zero-volume 봉 제외(엔진 count(non_zero) 관례 parity).
* **2-플래그 observe→enforce**(behavior-changing 게이트 — default OFF):
  - `CRYPTO_RVOL_TOD_ENABLED`(기본 OFF): 마스터 compute 스위치.
  - `CRYPTO_RVOL_TOD_ENFORCE`(기본 OFF): OFF=관측(tod 계산·불일치 로깅, 게이트는 avg20 유지),
    ON=게이트 baseline 을 tod 로 전환.
* **롤백 불변식**: 비활성/표본부족/degraded → caller 는 avg20 그대로(byte-identical). enforce OFF
  에서도 게이트 동작은 avg20 → 롤백 = `CRYPTO_RVOL_TOD_ENABLED=0`(런타임 플래그, 무재배포).
"""
from __future__ import annotations

import logging
import math
import os
import statistics
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# (utc_hour 0..23, "weekday"|"weekend"). 2-group: 과거 history(~15-30일)로 48버킷은 표본 확보
# 가능하나 7×24=168버킷은 starve. 버킷 키 함수 중앙화 → 추후 요일군 확장 시 call site 무변경.
BucketKey = Tuple[int, str]

# TF별 history lookback(일). Binance klines limit 1500 캡 내 표본깊이 최대화.
#   15m × 15일 = 1440봉(<1500). 5m × 5일 = 1440. 1m × 1일 = 1440. 1h × 30일 = 720.
_HISTORY_DAYS: Dict[str, int] = {"1h": 30, "15m": 15, "5m": 5, "1m": 1}
_DEFAULT_HISTORY_DAYS = 15
_FETCH_LIMIT = 1500
_MS_PER_DAY = 86_400_000


@dataclass(frozen=True)
class RvolTodBaseline:
    """(symbol, interval, bucket) 의 거래량 baseline 사실 + degradation 채널."""

    baseline_volume: float          # 버킷 중앙값. 무효 시 0.0 sentinel.
    bucket_key: BucketKey
    sample: int                     # 중앙값에 들어간 봉 수
    source: str                     # live | degraded | disabled | insufficient | error
    as_of: float = 0.0              # time.monotonic()
    reasons: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def usable(self) -> bool:
        return self.source == "live" and self.baseline_volume > 0.0


# ── module state ──────────────────────────────────────────────────────
_LOCK = threading.RLock()
# (symbol, interval) → (as_of_monotonic, window_end_ms, raw ascending Candle list).
# 네트워크 fetch만 캐시(심볼·인터벌당 단일 엔트리 — 일 경계 변경 시 덮어씀 → provider 누수 0).
# 버킷팅(현재봉 제외·중앙값)은 live 기준시각으로 매 호출 in-memory 수행(lookahead 정확).
_HISTORY_CACHE: Dict[Tuple[str, str], Tuple[float, int, list]] = {}
_MS_PER_HOUR = 3_600_000
_CLIENT = None  # lazily-built BinanceLiveClient (테스트 seam: _get_client patch)


def _flag_on(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() not in ("0", "false", "no", "off", "")


def _resolve_enabled() -> bool:
    # behavior-changing 게이트 → default OFF (macro 와 반대 polarity, 의도적).
    return _flag_on(os.getenv("CRYPTO_RVOL_TOD_ENABLED"))


def _resolve_enforce() -> bool:
    return _flag_on(os.getenv("CRYPTO_RVOL_TOD_ENFORCE", "1"))  # 2026-07-02 도리: observe→enforce ON


def _ttl_seconds() -> float:
    # 기본 3600s(1h): 윈도우가 일 경계 snap 이라 당일 내 데이터 불변 → 잦은 refetch 는 순수 낭비.
    # 일 경계 변경은 cache 의 end_ms 비교가 즉시 무효화(정확성은 TTL 아닌 day-key 가 보장).
    raw = os.getenv("CRYPTO_RVOL_TOD_CACHE_TTL_SEC")
    if raw is None or raw.strip() == "":
        return 3600.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 3600.0


def _min_sample() -> int:
    raw = os.getenv("CRYPTO_RVOL_TOD_MIN_SAMPLE")
    if raw is None or raw.strip() == "":
        return 5
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 5


def _history_days(interval: str) -> int:
    return _HISTORY_DAYS.get(interval, _DEFAULT_HISTORY_DAYS)


def _weekday_group(ts: datetime) -> str:
    return "weekend" if ts.weekday() >= 5 else "weekday"  # Sat=5, Sun=6 (UTC)


def _bucket_key(ts: datetime) -> BucketKey:
    return (ts.hour, _weekday_group(ts))


def _as_utc(ts: datetime) -> datetime:
    # Candle.timestamp 는 tz-aware UTC(_parse_kline) 지만 방어적으로 강제.
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _get_client():
    """공유 BinanceLiveClient (lazy). 테스트는 이 함수를 monkeypatch 로 stub 주입."""
    global _CLIENT
    if _CLIENT is None:
        from engine.observe.scanner.binance_live_client import BinanceLiveClient
        _CLIENT = BinanceLiveClient()
    return _CLIENT


def _get_history(symbol: str, interval: str, ref_ms: int, force_refresh: bool) -> Optional[list]:
    """(symbol, interval) 의 ~N일 raw klines (ascending). TTL 캐시 + no-cache-on-degraded.

    None = 네트워크/HTTP 실패(degraded — 미캐시, 다음 호출 재시도). [] = 빈범위(insufficient).
    """
    now = time.monotonic()
    ckey = (symbol, interval)
    # 윈도우 end 를 UTC 일 경계로 snap → ① replay/backtest 정확성(각 일자=고유 올바른 윈도우,
    # 현재데이터 누수 0) ② 클라이언트 range-cache 키가 일 1회만 변경(drift 키 누수율 bound).
    # 15일 (시각,요일군) 중앙값엔 당일봉 불필요 → 정보손실 없음.
    end_ms = (int(ref_ms) // _MS_PER_DAY) * _MS_PER_DAY
    start_ms = end_ms - _history_days(interval) * _MS_PER_DAY
    # macro_regime_provider 선례: fetch 를 락 안에서(double-check) → 동시 진입 중복 fetch 차단.
    # 직렬화 비용 bounded(per-(symbol,interval), TTL·일경계당 1회). degraded(None)는 미캐시 → 재시도.
    with _LOCK:
        cached = _HISTORY_CACHE.get(ckey)
        if (
            not force_refresh and cached is not None
            and cached[1] == end_ms                      # 같은 일자 윈도우만 재사용
            and (now - cached[0]) < _ttl_seconds()
        ):
            return cached[2]

        try:
            candles = _get_client().get_klines_range(
                symbol, interval, start_ms, end_ms, limit=_FETCH_LIMIT
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[rvol_tod] get_klines_range(%s,%s) raised: %s", symbol, interval, exc)
            return None
        if candles is None:
            return None  # degraded — 미캐시
        _HISTORY_CACHE[ckey] = (time.monotonic(), end_ms, candles)  # 단일 엔트리 덮어씀
        return candles


def compute_tod_baseline(
    symbol: str,
    candles: Sequence,
    interval: str,
    force_refresh: bool = False,
) -> RvolTodBaseline:
    """candles[-1] 의 (시각,요일군) 버킷 거래량 중앙값. 절대 datetime.now() 안 씀."""
    if not _resolve_enabled():
        return RvolTodBaseline(0.0, (-1, ""), 0, "disabled")
    if not candles:
        return RvolTodBaseline(0.0, (-1, ""), 0, "insufficient", reasons=("no candles",))

    ref_ts = _as_utc(candles[-1].timestamp)
    bucket = _bucket_key(ref_ts)
    ref_ms = int(ref_ts.timestamp() * 1000)

    history = _get_history(symbol, interval, ref_ms, force_refresh)
    if history is None:
        return RvolTodBaseline(0.0, bucket, 0, "degraded", reasons=("fetch failed",))
    if not history:
        return RvolTodBaseline(0.0, bucket, 0, "insufficient", reasons=("empty history",))

    # lookahead 가드: 현재봉(>=기준시각) 제외 + zero-volume 제외 + 동일 버킷.
    samples: List[float] = []
    for c in history:
        cts = _as_utc(c.timestamp)
        if cts >= ref_ts:                       # 현재봉/미래봉 제외 (자기 baseline 오염 방지)
            continue
        vol = float(getattr(c, "volume", 0.0) or 0.0)
        # Codex S2: inf 는 vol<=0 통과·median=inf·usable → enforce 시 무한 baseline(항상 차단).
        # NaN·inf 둘 다 finite 검증으로 제외(데이터 공백/이상치).
        if not math.isfinite(vol) or vol <= 0.0:
            continue
        if _bucket_key(cts) == bucket:
            samples.append(vol)

    if len(samples) < _min_sample():
        return RvolTodBaseline(0.0, bucket, len(samples), "insufficient",
                               reasons=(f"sample={len(samples)}<{_min_sample()}",))

    try:
        med = float(statistics.median(samples))
    except statistics.StatisticsError:
        return RvolTodBaseline(0.0, bucket, len(samples), "error", reasons=("median failed",))
    if not (med > 0.0):
        return RvolTodBaseline(0.0, bucket, len(samples), "insufficient", reasons=("median<=0",))

    # 성공 = median 산출됨. (history 가 캐시/라이브냐는 _get_history 내부 관심사 — 여기선 "live".)
    return RvolTodBaseline(med, bucket, len(samples), "live")


def tod_baseline_or_none(
    symbol: str, candles: Sequence, interval: str, force_refresh: bool = False
) -> Optional[float]:
    """usable 한 tod baseline volume, 아니면 None(caller=avg20 fallback)."""
    b = compute_tod_baseline(symbol, candles, interval, force_refresh)
    return b.baseline_volume if b.usable else None


def gate_volume_baseline(
    symbol: str,
    candles: Sequence,
    interval: str,
    avg_fallback: float,
    last_vol: float,
    mult: float,
    engine: str = "",
) -> float:
    """브레이크아웃 거래량 게이트(`last_vol >= mult × baseline`)가 쓸 baseline.

    - 비활성(default) → avg_fallback (현재 동작과 byte-identical).
    - observe(ENABLED=1, ENFORCE=0) → tod 계산, **게이트 불일치 시에만** 로깅, avg_fallback 반환(무변경).
    - enforce(ENABLED=1, ENFORCE=1) → tod usable 면 tod, 아니면 avg_fallback.

    avg_fallback 은 caller 가 이미 >0 보장(엔진의 `if avg_vol<=0: return None` 선행).
    """
    if not _resolve_enabled():
        return avg_fallback

    b = compute_tod_baseline(symbol, candles, interval)
    if not b.usable:
        return avg_fallback  # degraded/insufficient/error → 현재 동작 보존

    if _resolve_enforce():
        return b.baseline_volume

    # observe: 게이트 결정이 바뀌는 경우(불일치)만 로깅 — 바운드(임계 근처 봉만), hot-path I/O 최소.
    try:
        block_avg = last_vol < mult * avg_fallback
        block_tod = last_vol < mult * b.baseline_volume
        if block_avg != block_tod:
            logger.info(
                "rvol_tod_observe engine=%s symbol=%s bucket=%s avg20=%.1f tod=%.1f "
                "sample=%d last=%.1f mult=%.2f would_block_avg=%s would_block_tod=%s",
                engine or "?", symbol, b.bucket_key, avg_fallback, b.baseline_volume,
                b.sample, last_vol, mult, block_avg, block_tod,
            )
    except Exception:  # noqa: BLE001 — 관측 로깅이 게이트를 절대 깨지 않게
        pass
    return avg_fallback


def market_rvol_ratio(symbol: str = "BTCUSDT", interval: str = "15m") -> Optional[float]:
    """D4 세션 bellwether: 마지막 **closed** 봉 볼륨 / tod중앙값. None=불가(caller=중립).

    get_candles 의 마지막 원소([-1])는 forming 봉(부분 볼륨) → **[-2]**(마지막 closed) 사용
    (lookahead/intra-bar 불안정 차단). 분모(tod중앙값)는 compute_tod_baseline 이 일경계 snap +
    현재봉 제외로 산출 → 분자·분모 모두 closed-only 정합. 비활성/degraded/표본부족/0 → None.
    """
    if not _resolve_enabled():
        return None
    try:
        candles = _get_client().get_candles(symbol, interval, limit=64)
        if not candles or len(candles) < 2:
            return None
        # forming 봉([-1]) 제외 → 기준봉 = 마지막 closed([-2]). compute_tod_baseline 이 이 기준봉의
        # (시각,요일군) 버킷을 쓰도록 candles[:-1] 전달 → 분자(마지막 closed)와 baseline 버킷 정합.
        ref_candles = candles[:-1]
        last_closed = ref_candles[-1]                   # == candles[-2]
        base = compute_tod_baseline(symbol, ref_candles, interval)
        if not base.usable or base.baseline_volume <= 0:
            return None
        vol = float(getattr(last_closed, "volume", 0.0) or 0.0)
        if not math.isfinite(vol) or vol <= 0:
            return None
        return vol / base.baseline_volume
    except Exception:  # noqa: BLE001 — bellwether 산출 실패는 절대 스캔/게이트로 전파 금지
        return None


def reset_cache() -> None:
    """history 캐시 강제 만료 (테스트/모니터링용)."""
    with _LOCK:
        _HISTORY_CACHE.clear()


__all__ = (
    "RvolTodBaseline",
    "compute_tod_baseline",
    "tod_baseline_or_none",
    "gate_volume_baseline",
    "market_rvol_ratio",
    "reset_cache",
)
