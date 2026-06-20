"""IMP-054: Deribit 옵션 25δ Put-Call 스큐 클라이언트.

Deribit 공개 REST API (인증 불필요)를 사용해 BTC/ETH의
25δ Put-Call 스큐를 산출.

25δ 스큐 (근사)
--------------
    skew_25d = IV_OTM_put - IV_OTM_call  (vol points)

    • skew > 0  : put 보험 수요 높음 → 하방 공포 우세
    • skew < 0  : call 수요 높음  → 강세/투기 우세

주의
----
    정확한 25δ는 BSM 역산이 필요하지만, 실용적 근사로
    ATM 대비 ±10% strike의 IV 차이를 사용.
    (풍부한 유동성의 BTC에서 오차 2~3 vol pts 이내)

환경변수
--------
    DERIBIT_SKEW_ENABLED (기본 1) — OFF 시 None 반환
    DERIBIT_SKEW_CACHE_TTL_SEC (기본 600) — 캐시 TTL
    DERIBIT_SKEW_MIN_DAYS (기본 7) — 최소 만기 일수
    DERIBIT_SKEW_MAX_DAYS (기본 45) — 최대 만기 일수
    DERIBIT_SKEW_OTM_PUT_PCT (기본 0.90) — put strike ≈ spot × 이 값
    DERIBIT_SKEW_OTM_CALL_PCT (기본 1.10) — call strike ≈ spot × 이 값

핵심 API
--------
    client = DeribitSkewClient()
    result = client.get_skew("BTC")
    # result: SkewResult(skew_25d=float, put_iv=float, call_iv=float, ...) or None
"""

from __future__ import annotations

import logging
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib import request as _urllib_request

logger = logging.getLogger(__name__)

_DERIBIT_BASE = "https://www.deribit.com/api/v2/public"


# ── 환경변수 ──────────────────────────────────────────────────────────────────

def _env_flag(key: str, default: bool = True) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


# ── 결과 dataclass ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SkewResult:
    """Deribit 25δ 스큐 결과."""
    currency: str           # "BTC" | "ETH"
    skew_25d: float         # put_iv - call_iv (vol pts)
    put_iv: float           # OTM put IV (annualized %)
    call_iv: float          # OTM call IV (annualized %)
    atm_iv: float           # ATM IV (근사)
    expiry_days: float      # 사용된 만기까지의 남은 일수
    spot_price: float       # 사용된 기준 가격
    timestamp: str          # ISO-8601 UTC

    @property
    def sentiment(self) -> str:
        """스큐 기반 옵션 시장 심리."""
        if self.skew_25d > 15:
            return "extreme_fear"   # 강한 하방 헤지 수요
        if self.skew_25d > 7:
            return "fearful"        # 일반적 하방 헤지
        if self.skew_25d > 0:
            return "slight_fear"    # 약한 하방 선호
        if self.skew_25d > -5:
            return "slight_greed"   # 약한 call 수요
        return "greed"              # 강한 콜 수요 (투기)


@dataclass(frozen=True)
class MaxPainResult:
    """A1-ext: Deribit 옵션 max-pain(최대고통 행사가) — 만기 근접 시 가격 자석.

    max-pain = 모든 미결제 옵션의 내재가치 합이 **최소**가 되는 settlement 가격
    (= 옵션 매도자(딜러)가 최대로 이익 = 매수자가 최대로 손실 = "고통"). 만기에
    가까울수록 가격이 이 행사가로 끌리는 경향(pin). spot 이 max-pain 보다 위면 하방
    핀압력, 아래면 상방 핀압력. **distance_pct 가 신호**(만기 근접 + 거리 큼 = 강한 자석).
    """
    currency: str            # "BTC" | "ETH"
    max_pain_strike: float    # 최대고통 행사가
    spot_price: float         # 기준 underlying 가격
    distance_pct: float       # (spot - max_pain)/spot × 100. +=spot>maxpain(하방 핀압력)
    expiry_days: float        # 사용된(가장 가까운) 만기까지 일수
    total_oi: float           # 그 만기 총 OI (신뢰도 척도)
    n_strikes: int            # 집계된 행사가 수
    timestamp: str            # ISO-8601 UTC

    @property
    def pin_pressure(self) -> str:
        """핀 압력 방향·강도. 만기 3일 이내 + |distance|≥2% 에서만 'strong'."""
        if self.expiry_days > 3.0 or abs(self.distance_pct) < 1.0:
            return "weak"                       # 만기 멀거나 spot≈maxpain → 자석 약함
        strong = abs(self.distance_pct) >= 2.0
        if self.distance_pct > 0:               # spot > maxpain → 아래로 당김
            return "down_strong" if strong else "down"
        return "up_strong" if strong else "up"  # spot < maxpain → 위로 당김


def _parse_option_strike(name: str) -> Optional[float]:
    """'BTC-8JUN26-62500-P' → 62500.0. 파싱 실패 None."""
    m = re.search(r"-(\d+(?:\.\d+)?)-[CP]$", name)
    return float(m.group(1)) if m else None


def _option_is_put(name: str) -> bool:
    return name.endswith("-P")


# ── 클라이언트 ────────────────────────────────────────────────────────────────

class DeribitSkewClient:
    """Deribit 공개 REST API 기반 스큐 클라이언트.

    캐시 내장 — TTL 내에는 API 재호출 없음.
    네트워크 장애 시 None 반환 (graceful degradation).
    """

    def __init__(self, timeout: int = 10) -> None:
        self._timeout = timeout
        self._cache: Dict[str, Tuple[float, Optional[SkewResult]]] = {}
        # A1-ext: max-pain 별도 캐시(결과 타입 다름). negative-cache 동일 패턴.
        self._maxpain_cache: Dict[str, Tuple[float, Optional["MaxPainResult"]]] = {}

    def is_enabled(self) -> bool:
        return _env_flag("DERIBIT_SKEW_ENABLED", default=True)

    def is_maxpain_enabled(self) -> bool:
        # 검증된 순수 추가 데이터(옵션 핀, attribution 오염 0) → 정책상 default ON
        # ([[feedback_verified_features_default_on]]). skew(default ON)와 동형. rollback=0.
        return _env_flag("DERIBIT_MAXPAIN_ENABLED", default=True)

    def _cache_ttl(self) -> int:
        return _env_int("DERIBIT_SKEW_CACHE_TTL_SEC", 600)

    def _set_cache(self, key: str, val: Optional[SkewResult]) -> None:
        self._cache[key] = (time.monotonic(), val)

    def _fetch_json(self, url: str) -> Optional[dict]:
        try:
            with _urllib_request.urlopen(url, timeout=self._timeout) as resp:
                import json
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[deribit_skew] fetch failed %s: %s", url, exc)
            return None

    def _parse_expiry_days(self, instrument_name: str, now_ts: float) -> Optional[float]:
        """만기까지 남은 일수 계산."""
        m = re.search(r"-(\d+[A-Z]+\d+)-", instrument_name)
        if not m:
            return None
        try:
            dt = datetime.strptime(m.group(1), "%d%b%y").replace(tzinfo=timezone.utc)
            return (dt.timestamp() - now_ts) / 86400.0
        except ValueError:
            return None

    def get_skew(self, currency: str = "BTC") -> Optional[SkewResult]:
        """BTC/ETH 25δ 스큐 반환.

        Parameters
        ----------
        currency : str
            "BTC" 또는 "ETH".

        Returns
        -------
        SkewResult or None
            None = 비활성 또는 API 실패.
        """
        if not self.is_enabled():
            return None

        ccy = currency.upper()
        # negative 캐싱: 성공/실패(None) 모두 TTL 동안 유지 → 네트워크 실패 시 매 스캔 재fetch
        # 폭주·로그 스팸 차단(기존엔 실패 결과 None 이 '캐시 미스'로 오인돼 TTL 무효 → 250+ 스팸).
        if ccy in self._cache:
            ts, val = self._cache[ccy]
            if time.monotonic() - ts < self._cache_ttl():
                return val

        result = self._compute_skew(ccy)
        self._set_cache(ccy, result)
        return result

    def _compute_skew(self, currency: str) -> Optional[SkewResult]:
        """스큐 계산 핵심 로직."""
        min_days = _env_float("DERIBIT_SKEW_MIN_DAYS", 7.0)
        max_days = _env_float("DERIBIT_SKEW_MAX_DAYS", 45.0)
        put_pct = _env_float("DERIBIT_SKEW_OTM_PUT_PCT", 0.90)
        call_pct = _env_float("DERIBIT_SKEW_OTM_CALL_PCT", 1.10)

        url = f"{_DERIBIT_BASE}/get_book_summary_by_currency?currency={currency}&kind=option"
        data = self._fetch_json(url)
        if data is None:
            return None

        options: List[dict] = data.get("result", [])
        if not options:
            logger.warning("[deribit_skew] no options returned for %s", currency)
            return None

        now_ts = datetime.now(timezone.utc).timestamp()

        # 만기 필터: min_days ~ max_days
        valid: List[dict] = []
        for opt in options:
            days = self._parse_expiry_days(opt.get("instrument_name", ""), now_ts)
            if days is None:
                continue
            if min_days <= days <= max_days and opt.get("mark_iv") and opt.get("underlying_price"):
                opt["_days"] = days
                valid.append(opt)

        if not valid:
            logger.warning("[deribit_skew] no valid options for %s in %g~%g days", currency, min_days, max_days)
            return None

        # 가장 가까운 만기 그룹 선택
        min_days_found = min(o["_days"] for o in valid)
        # 같은 만기 (±1일 이내)
        group = [o for o in valid if abs(o["_days"] - min_days_found) <= 1.5]

        if not group:
            group = valid

        # 기준 가격 (underlying_price 중앙값)
        underlyings = sorted(o["underlying_price"] for o in group)
        spot = underlyings[len(underlyings) // 2]

        put_target = spot * put_pct
        call_target = spot * call_pct

        # 종목 이름에서 strike 파싱
        def _strike(name: str) -> Optional[float]:
            m = re.search(r"-(\d+(?:\.\d+)?)-[CP]$", name)
            return float(m.group(1)) if m else None

        def _option_type(name: str) -> str:
            return "put" if name.endswith("-P") else "call"

        puts = []
        calls = []
        atm_ivs = []

        for opt in group:
            name = opt.get("instrument_name", "")
            strike = _strike(name)
            if strike is None:
                continue
            iv = opt.get("mark_iv", 0.0)
            if not iv or iv <= 0:
                continue
            otype = _option_type(name)
            # ATM (±5% of spot)
            if abs(strike - spot) / spot < 0.05:
                atm_ivs.append(iv)
            # OTM put: 최근접 put strike to put_target
            if otype == "put":
                puts.append((abs(strike - put_target), iv, strike))
            elif otype == "call":
                calls.append((abs(strike - call_target), iv, strike))

        if not puts or not calls:
            logger.warning("[deribit_skew] insufficient puts/calls for %s", currency)
            return None

        # 가장 가까운 put/call IV 사용 (상위 3개 평균)
        puts.sort(key=lambda x: x[0])
        calls.sort(key=lambda x: x[0])
        put_iv = sum(p[1] for p in puts[:3]) / min(3, len(puts))
        call_iv = sum(c[1] for c in calls[:3]) / min(3, len(calls))
        atm_iv = sum(atm_ivs) / len(atm_ivs) if atm_ivs else (put_iv + call_iv) / 2.0

        skew = round(put_iv - call_iv, 2)

        result = SkewResult(
            currency=currency,
            skew_25d=skew,
            put_iv=round(put_iv, 2),
            call_iv=round(call_iv, 2),
            atm_iv=round(atm_iv, 2),
            expiry_days=round(min_days_found, 1),
            spot_price=round(spot, 2),
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        logger.info(
            "[deribit_skew] %s skew=%.1f (put=%.1f, call=%.1f, ATM=%.1f, days=%.0f, sentiment=%s)",
            currency, skew, put_iv, call_iv, atm_iv, min_days_found, result.sentiment,
        )
        return result

    def get_max_pain(self, currency: str = "BTC") -> Optional[MaxPainResult]:
        """가장 가까운 만기의 max-pain(핀 자석) 반환. 비활성/실패 None.

        DERIBIT_MAXPAIN_ENABLED 기본 ON(검증된 추가데이터 — MaxPainPin 엔진 소비). negative 캐싱.
        """
        if not self.is_maxpain_enabled():
            return None
        ccy = currency.upper()
        if ccy in self._maxpain_cache:
            ts, val = self._maxpain_cache[ccy]
            if time.monotonic() - ts < self._cache_ttl():
                return val
        result = self._compute_max_pain(ccy)
        self._maxpain_cache[ccy] = (time.monotonic(), result)
        return result

    def get_max_pain_cached(self, currency: str = "BTC") -> Optional[MaxPainResult]:
        """캐시된 max-pain 만 반환 — **네트워크 fetch 안 함**(미캐시/만료 → None). 소비자(market_state G5)가
        analyze_snapshot 핫패스서 안전히 읽는다(테스트=cold→None, 라이브=MaxPainPin 엔진 evaluate 가 스캔당 warm).
        get_max_pain(fetch 트리거)과 분리 — ①-갭3 observe 입력 전용."""
        ccy = str(currency or "").upper()
        entry = self._maxpain_cache.get(ccy)
        if entry is None:
            return None
        ts, val = entry
        if time.monotonic() - ts >= self._cache_ttl():
            return None
        return val

    def _compute_max_pain(self, currency: str) -> Optional[MaxPainResult]:
        """max-pain 계산: 가장 가까운 만기 옵션의 OI 가중 총 내재가치 최소 행사가."""
        url = f"{_DERIBIT_BASE}/get_book_summary_by_currency?currency={currency}&kind=option"
        data = self._fetch_json(url)
        if data is None:
            return None
        options: List[dict] = data.get("result", [])
        if not options:
            logger.warning("[deribit_maxpain] no options for %s", currency)
            return None

        now_ts = datetime.now(timezone.utc).timestamp()
        # (days, strike, is_put, oi, underlying) 로 정규화 — 만기지남/무OI/파싱실패 제외.
        annotated: List[tuple] = []
        for opt in options:
            name = opt.get("instrument_name", "")
            days = self._parse_expiry_days(name, now_ts)
            if days is None or days < 0:
                continue
            strike = _parse_option_strike(name)
            if strike is None or strike <= 0:
                continue
            try:
                oi = float(opt.get("open_interest", 0) or 0)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(oi) or oi <= 0:
                continue
            annotated.append((days, strike, _option_is_put(name), oi, opt.get("underlying_price")))

        if not annotated:
            return None
        # 가장 가까운 만기(±0.5일) 그룹만 — 핀 효과는 nearest expiry 에서 가장 강함.
        nearest = min(a[0] for a in annotated)
        group = [a for a in annotated if abs(a[0] - nearest) <= 0.5]
        if len(group) < 3:
            return None

        ups = sorted(a[4] for a in group if a[4] and math.isfinite(a[4]) and a[4] > 0)
        if not ups:
            return None
        spot = ups[len(ups) // 2]
        if spot <= 0:
            return None

        call_oi: Dict[float, float] = {}
        put_oi: Dict[float, float] = {}
        total_oi = 0.0
        for _days, strike, is_put, oi, _up in group:
            total_oi += oi
            (put_oi if is_put else call_oi)[strike] = (put_oi if is_put else call_oi).get(strike, 0.0) + oi

        strikes = sorted(set(list(call_oi) + list(put_oi)))
        if len(strikes) < 3:
            return None

        # max-pain = argmin_S Σ[call] oi·max(0,S-K) + Σ[put] oi·max(0,K-S).
        best_strike = None
        best_pain = None
        for s in strikes:
            pain = 0.0
            for k, oi in call_oi.items():
                if s > k:
                    pain += (s - k) * oi
            for k, oi in put_oi.items():
                if k > s:
                    pain += (k - s) * oi
            if best_pain is None or pain < best_pain:
                best_pain, best_strike = pain, s
        if best_strike is None:
            return None

        distance_pct = (spot - best_strike) / spot * 100.0
        if not math.isfinite(distance_pct):
            return None
        result = MaxPainResult(
            currency=currency,
            max_pain_strike=round(best_strike, 2),
            spot_price=round(spot, 2),
            distance_pct=round(distance_pct, 3),
            expiry_days=round(nearest, 2),
            total_oi=round(total_oi, 1),
            n_strikes=len(strikes),
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        logger.info(
            "[deribit_maxpain] %s max_pain=%.0f spot=%.0f dist=%+.2f%% days=%.1f oi=%.0f pin=%s",
            currency, best_strike, spot, distance_pct, nearest, total_oi, result.pin_pressure,
        )
        return result


def score_options_skew(skew_result: Optional[SkewResult], side: str) -> float:
    """Deribit 스큐 → signal score 보정량 계산.

    IMP-054: 스큐를 옵션 시장의 추가 방향성 신호로 사용.

    반환 범위: [-10, +10] (정수)

    기준
    ----
    LONG 시그널:
      - extreme_fear (skew > 15): 과도한 하방 헤지 → 역추세 롱 신호 +8
      - fearful (skew > 7): 중간 공포 → +4
      - slight_greed / greed (skew < -5): 콜 수요 우세 → 추세 롱 확인 +6
      - slight_fear (0~7): 중립 → +2

    SHORT 시그널:
      - greed (skew < -5): 콜 과열 → 역추세 숏 신호 +8
      - extreme_fear / fearful: 하방 헤지 우세 → 추세 숏 확인 +6
      - slight_fear: 중립 → +2
    """
    if skew_result is None:
        return 0.0

    sentiment = skew_result.sentiment
    s = side.lower()

    if s == "long":
        if sentiment == "extreme_fear":
            return 8.0   # 역추세 롱: 모두 팔 때 사라
        if sentiment == "fearful":
            return 4.0
        if sentiment in ("slight_greed", "greed"):
            return 6.0   # call chasing = 강세
        return 2.0       # slight_fear = 중립 롱

    elif s == "short":
        if sentiment == "greed":
            return 8.0   # 역추세 숏: call 과열
        if sentiment in ("extreme_fear", "fearful"):
            return 6.0   # 하방 헤지 = 추세 숏 확인
        return 2.0

    return 0.0


# ── 모듈 레벨 싱글톤 ──────────────────────────────────────────────────────────
# Phase 2 (2026-05-24): bot.py가 매 신호마다 DeribitSkewClient()를 새로 생성하면
# 인스턴스 캐시가 비어있어 매번 HTTP 호출 발생. 싱글톤 재사용으로 캐시 효과 확보.
_default_client: Optional[DeribitSkewClient] = None


def get_default_client() -> DeribitSkewClient:
    """프로세스 전역 싱글톤 반환. 첫 호출 시 생성, 이후 재사용."""
    global _default_client
    if _default_client is None:
        _default_client = DeribitSkewClient()
    return _default_client
