"""Crypto Fear & Greed Index 클라이언트 (alternative.me).

API: GET https://api.alternative.me/fng/?limit=1
응답 예:
{
  "data": [{"value": "25", "value_classification": "Fear", "timestamp": "..."}]
}

반환: int (0-100) 또는 None (API 실패 시).
- 0~20: Extreme Fear
- 21~40: Fear
- 41~59: Neutral
- 60~79: Greed
- 80~100: Extreme Greed

캐시: 1시간 (지수는 일 1회 업데이트이나 안전하게 1시간 캐시).
API 키 불필요.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Optional

logger = logging.getLogger(__name__)

_URL = "https://api.alternative.me/fng/?limit=1"
_TIMEOUT = 8
_CACHE_TTL = 3600  # 1시간


class FearGreedClient:
    """Fear & Greed Index 클라이언트 (캐시 내장)."""

    def __init__(self, cache_ttl_seconds: int = _CACHE_TTL) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._cached_value: Optional[int] = None
        self._cached_at: float = 0.0

    def get_index(self) -> Optional[int]:
        """현재 Fear & Greed Index 반환 (0-100). API 실패 시 None."""
        now = time.time()
        if self._cached_value is not None and now - self._cached_at < self._cache_ttl:
            return self._cached_value

        try:
            req = urllib.request.Request(
                _URL,
                headers={"User-Agent": "crypto-project-fear-greed/1.0"},
            )
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                data = json.loads(resp.read().decode())
            value = int(data["data"][0]["value"])
            self._cached_value = value
            self._cached_at = now
            return value
        except Exception as exc:
            logger.warning("FearGreedClient: API 실패 — %s", exc)
            return self._cached_value  # stale 캐시라도 반환 (완전 실패보다 나음)
