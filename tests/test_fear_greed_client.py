"""Tests for FearGreedClient."""
from __future__ import annotations

import io
import json
import time
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.fear_greed_client import FearGreedClient


def _make_response(value: int) -> MagicMock:
    """urlopen 컨텍스트 매니저 mock — value 값을 가진 API 응답 반환."""
    payload = json.dumps({
        "data": [
            {
                "value": str(value),
                "value_classification": "Fear",
                "timestamp": "1716000000",
            }
        ]
    }).encode()
    resp = MagicMock()
    resp.read.return_value = payload
    resp.__enter__ = lambda s: s
    resp.__exit__ = MagicMock(return_value=False)
    return resp


class TestFearGreedClient:
    def test_get_index_returns_int(self):
        """API 응답 정상 → int 반환."""
        client = FearGreedClient(cache_ttl_seconds=3600)
        mock_resp = _make_response(25)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            result = client.get_index()
        assert result == 25
        assert isinstance(result, int)

    def test_get_index_extreme_fear(self):
        """극단 공포 값(15) → 15 반환."""
        client = FearGreedClient(cache_ttl_seconds=3600)
        mock_resp = _make_response(15)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            result = client.get_index()
        assert result == 15

    def test_get_index_extreme_greed(self):
        """극단 탐욕 값(85) → 85 반환."""
        client = FearGreedClient(cache_ttl_seconds=3600)
        mock_resp = _make_response(85)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            result = client.get_index()
        assert result == 85

    def test_get_index_api_failure_returns_none(self):
        """캐시 없을 때 API 실패 → None 반환."""
        client = FearGreedClient(cache_ttl_seconds=3600)
        with patch("urllib.request.urlopen", side_effect=OSError("connection error")):
            result = client.get_index()
        assert result is None

    def test_get_index_uses_cache(self):
        """캐시 유효 시간 내 두 번째 호출 → API 재호출 안 함."""
        client = FearGreedClient(cache_ttl_seconds=3600)
        mock_resp = _make_response(42)
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
            result1 = client.get_index()
            result2 = client.get_index()
        # urlopen은 1번만 호출되어야 함
        assert mock_urlopen.call_count == 1
        assert result1 == 42
        assert result2 == 42

    def test_get_index_cache_expires(self):
        """TTL 만료 후 API 재호출 발생."""
        client = FearGreedClient(cache_ttl_seconds=1)
        mock_resp_1 = _make_response(30)
        mock_resp_2 = _make_response(70)

        with patch("urllib.request.urlopen", return_value=mock_resp_1):
            result1 = client.get_index()

        # 캐시 만료 시뮬레이션: _cached_at을 2초 전으로 설정
        client._cached_at = time.time() - 2

        with patch("urllib.request.urlopen", return_value=mock_resp_2):
            result2 = client.get_index()

        assert result1 == 30
        assert result2 == 70

    def test_get_index_api_failure_returns_stale_cache(self):
        """캐시 있는 상태에서 API 실패 → stale 캐시 반환."""
        client = FearGreedClient(cache_ttl_seconds=1)
        mock_resp = _make_response(55)

        with patch("urllib.request.urlopen", return_value=mock_resp):
            client.get_index()  # 캐시 적재

        # 캐시 만료 후 API 실패 시 stale 반환
        client._cached_at = time.time() - 2
        with patch("urllib.request.urlopen", side_effect=OSError("network error")):
            result = client.get_index()

        assert result == 55  # stale 캐시 반환
