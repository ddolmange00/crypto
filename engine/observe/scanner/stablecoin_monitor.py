"""Stablecoin depeg 모니터 — 시스템 리스크 감지 후 KillSwitch 자동 트리거.

PDF/실전 사례:
- 2022 Terra/UST 붕괴, 2023 USDC 일시 depeg 등 — depeg는 시장 폭락 트리거
- 1% 이상 이탈: 진입 보수 (entry_only)
- 2% 이상 이탈: 긴급 정지 (all_block)

Refs: #93 Stablecoin depeg monitoring
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# 모니터링 대상 (CoinGecko ID → 표시용 심볼)
_STABLECOINS: Dict[str, str] = {
    "tether": "USDT",
    "usd-coin": "USDC",
    "dai": "DAI",
    "first-digital-usd": "FDUSD",
}

# 임계값
_DEPEG_WARN_PCT = 1.0     # ≥1% 이탈 → entry_only
_DEPEG_CRIT_PCT = 2.0     # ≥2% 이탈 → all_block
_REQUEST_TIMEOUT = 10
_USER_AGENT = "crypto-project-stablecoin-monitor/1.0"
_CG_BASE = "https://api.coingecko.com/api/v3/simple/price"


def _resolve_cg_api_key() -> Optional[str]:
    """COINGECKO_API_KEY 또는 COINGECKO_API 환경변수에서 키 조회."""
    return os.getenv("COINGECKO_API_KEY") or os.getenv("COINGECKO_API") or None


@dataclass(frozen=True)
class StablecoinPriceSample:
    symbol: str
    price_usd: float
    depeg_pct: float          # |1 - price| × 100, 음수일 수 있음 (1보다 낮으면 negative)
    abs_depeg_pct: float      # abs(depeg_pct)


@dataclass(frozen=True)
class DepegReport:
    samples: List[StablecoinPriceSample]
    max_abs_depeg_pct: float
    max_depeg_symbol: str
    severity: str             # "ok" / "warn" / "critical"
    trigger_reason: str       # 비어있으면 정상

    @property
    def should_trigger_kill(self) -> bool:
        return self.severity in ("warn", "critical")


def _default_fetcher() -> Optional[dict]:
    """CoinGecko에서 stablecoin 가격 조회. 실패 시 None.

    COINGECKO_API(_KEY) 환경변수에 Demo 키가 있으면 헤더로 전송 → rate limit 완화.
    """
    ids = ",".join(_STABLECOINS.keys())
    url = f"{_CG_BASE}?ids={ids}&vs_currencies=usd"
    headers = {"User-Agent": _USER_AGENT}
    api_key = _resolve_cg_api_key()
    if api_key:
        headers["x-cg-demo-api-key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        logger.warning("CoinGecko stablecoin fetch failed: %s", exc)
        return None


class StablecoinMonitor:
    """Stablecoin depeg 모니터.

    - check_pegs(): 1회 조회 + DepegReport 반환
    - auto_trigger(): warn/critical 시 KillSwitch 자동 활성화
    """

    def __init__(
        self,
        fetcher: Callable[[], Optional[dict]] = _default_fetcher,
        warn_pct: float = _DEPEG_WARN_PCT,
        crit_pct: float = _DEPEG_CRIT_PCT,
    ) -> None:
        self._fetch = fetcher
        self._warn_pct = warn_pct
        self._crit_pct = crit_pct

    def check_pegs(self) -> Optional[DepegReport]:
        raw = self._fetch()
        if not raw:
            return None

        samples: List[StablecoinPriceSample] = []
        max_abs = 0.0
        max_sym = ""
        for cg_id, sym in _STABLECOINS.items():
            entry = raw.get(cg_id)
            if not entry or "usd" not in entry:
                continue
            price = float(entry["usd"])
            depeg = (price - 1.0) * 100.0  # +면 비싸짐, -면 싸짐
            abs_depeg = abs(depeg)
            samples.append(StablecoinPriceSample(
                symbol=sym, price_usd=price, depeg_pct=depeg, abs_depeg_pct=abs_depeg,
            ))
            if abs_depeg > max_abs:
                max_abs = abs_depeg
                max_sym = sym

        if not samples:
            return None

        if max_abs >= self._crit_pct:
            severity = "critical"
            reason = f"stablecoin_depeg_critical_{max_sym}_{max_abs:.2f}%"
        elif max_abs >= self._warn_pct:
            severity = "warn"
            reason = f"stablecoin_depeg_warn_{max_sym}_{max_abs:.2f}%"
        else:
            severity = "ok"
            reason = ""

        return DepegReport(
            samples=samples,
            max_abs_depeg_pct=max_abs,
            max_depeg_symbol=max_sym,
            severity=severity,
            trigger_reason=reason,
        )

    def auto_trigger(self) -> Optional[DepegReport]:
        """check_pegs() 후 임계 초과 시 KillSwitch 자동 활성화.

        Returns: DepegReport (None이면 fetch 실패)
        """
        report = self.check_pegs()
        if report is None or not report.should_trigger_kill:
            return report

        from engine.risk.risk.kill_switch import set_kill
        mode = "all_block" if report.severity == "critical" else "entry_only"
        set_kill(active=True, reason=report.trigger_reason, mode=mode)
        logger.warning(
            "[STABLECOIN] %s depeg %.2f%% → KillSwitch %s",
            report.max_depeg_symbol, report.max_abs_depeg_pct, mode,
        )
        return report
