"""IMP-054: DeribitSkewClient 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.deribit_skew_client import (
    DeribitSkewClient,
    SkewResult,
    score_options_skew,
)


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_skew(skew_25d: float, sentiment: str = "fearful") -> SkewResult:
    return SkewResult(
        currency="BTC",
        skew_25d=skew_25d,
        put_iv=50.0 + skew_25d / 2,
        call_iv=50.0 - skew_25d / 2,
        atm_iv=50.0,
        expiry_days=14.0,
        spot_price=65_000.0,
        timestamp="2026-05-23T12:00:00+00:00",
    )


def _future_expiry_code(days: int = 14) -> str:
    """현재 기준 days 후 만기를 deribit instrument 형식(예: '19JUN26')으로 동적 생성.

    2026-06-05: 기존 mock 은 만기를 '5JUN26' 으로 하드코딩 → 그 날짜 도래 시 _compute_skew 의
    min/max_days 윈도우 밖이 되어 'no valid options' → 테스트 시간폭탄. 현재+N일로 항상 유효.
    """
    d = datetime.now(timezone.utc) + timedelta(days=days)
    return d.strftime("%d%b%y").upper()  # '%d' leading-zero 는 _parse_expiry_days \d+ 매치 OK


def _mock_book_summary(currency: str = "BTC") -> dict:
    """get_book_summary_by_currency mock 응답."""
    spot = 74_500.0
    exp = _future_expiry_code(14)  # 약 14일 만기(시간폭탄 방지 — 하드코딩 날짜 금지)
    return {
        "result": [
            # ATM calls
            {"instrument_name": f"{currency}-{exp}-75000-C", "mark_iv": 45.0, "underlying_price": spot},
            {"instrument_name": f"{currency}-{exp}-74000-C", "mark_iv": 44.5, "underlying_price": spot},
            # OTM call (~+10% = ~82000)
            {"instrument_name": f"{currency}-{exp}-82000-C", "mark_iv": 38.0, "underlying_price": spot},
            {"instrument_name": f"{currency}-{exp}-83000-C", "mark_iv": 37.5, "underlying_price": spot},
            # OTM put (~-10% = ~67000)
            {"instrument_name": f"{currency}-{exp}-67000-P", "mark_iv": 52.0, "underlying_price": spot},
            {"instrument_name": f"{currency}-{exp}-68000-P", "mark_iv": 51.5, "underlying_price": spot},
            # ATM puts
            {"instrument_name": f"{currency}-{exp}-75000-P", "mark_iv": 46.0, "underlying_price": spot},
        ]
    }


# ── 비활성 ────────────────────────────────────────────────────────────────────

class TestDisabled:
    def test_disabled_returns_none(self, monkeypatch):
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "0")
        client = DeribitSkewClient()
        result = client.get_skew("BTC")
        assert result is None


# ── 스큐 계산 ─────────────────────────────────────────────────────────────────

class TestComputeSkew:

    def test_positive_skew_when_put_iv_higher(self, monkeypatch):
        """OTM put IV > OTM call IV → positive skew."""
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        monkeypatch.setenv("DERIBIT_SKEW_MIN_DAYS", "0")
        monkeypatch.setenv("DERIBIT_SKEW_MAX_DAYS", "60")
        monkeypatch.setenv("DERIBIT_SKEW_OTM_PUT_PCT", "0.90")
        monkeypatch.setenv("DERIBIT_SKEW_OTM_CALL_PCT", "1.10")

        client = DeribitSkewClient()
        with patch.object(client, "_fetch_json", return_value=_mock_book_summary("BTC")):
            result = client.get_skew("BTC")

        assert result is not None
        # put_iv(~51.75) > call_iv(~37.75) → skew > 0
        assert result.skew_25d > 0
        assert result.put_iv > result.call_iv

    def test_result_fields_populated(self, monkeypatch):
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        monkeypatch.setenv("DERIBIT_SKEW_MIN_DAYS", "0")
        monkeypatch.setenv("DERIBIT_SKEW_MAX_DAYS", "60")

        client = DeribitSkewClient()
        with patch.object(client, "_fetch_json", return_value=_mock_book_summary("BTC")):
            result = client.get_skew("BTC")

        assert result is not None
        assert result.currency == "BTC"
        assert result.spot_price > 0
        assert result.expiry_days >= 0
        assert result.timestamp != ""

    def test_api_failure_returns_none(self, monkeypatch):
        """API 실패 → None (graceful degradation)."""
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        client = DeribitSkewClient()
        with patch.object(client, "_fetch_json", return_value=None):
            result = client.get_skew("BTC")
        assert result is None

    def test_empty_result_returns_none(self, monkeypatch):
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        client = DeribitSkewClient()
        with patch.object(client, "_fetch_json", return_value={"result": []}):
            result = client.get_skew("BTC")
        assert result is None

    def test_cache_hit_avoids_second_call(self, monkeypatch):
        """캐시 TTL 내에는 두 번째 호출 시 fetch 없음."""
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        monkeypatch.setenv("DERIBIT_SKEW_CACHE_TTL_SEC", "300")
        monkeypatch.setenv("DERIBIT_SKEW_MIN_DAYS", "0")
        monkeypatch.setenv("DERIBIT_SKEW_MAX_DAYS", "60")

        client = DeribitSkewClient()
        call_count = {"n": 0}

        def _mock_fetch(url):
            call_count["n"] += 1
            return _mock_book_summary("BTC")

        with patch.object(client, "_fetch_json", side_effect=_mock_fetch):
            client.get_skew("BTC")
            client.get_skew("BTC")

        assert call_count["n"] == 1  # 두 번째는 캐시 히트

    def test_failure_negative_cached_avoids_refetch(self, monkeypatch):
        """2026-06-05: API 실패(None)도 TTL 동안 캐시 → 재호출 시 fetch 재시도 안 함(로그 스팸 차단).

        기존 버그: 실패 결과 None 이 '캐시 미스'로 오인돼 매 스캔(15s) 재fetch → 250+ WARNING 스팸.
        """
        monkeypatch.setenv("DERIBIT_SKEW_ENABLED", "1")
        monkeypatch.setenv("DERIBIT_SKEW_CACHE_TTL_SEC", "300")
        client = DeribitSkewClient()
        call_count = {"n": 0}

        def _fail_fetch(url):
            call_count["n"] += 1
            return None  # 네트워크 실패 모사

        with patch.object(client, "_fetch_json", side_effect=_fail_fetch):
            assert client.get_skew("BTC") is None
            assert client.get_skew("BTC") is None

        assert call_count["n"] == 1  # 실패도 TTL 동안 캐시 → 2번째는 재fetch 안 함


# ── sentiment ─────────────────────────────────────────────────────────────────

class TestSentiment:

    @pytest.mark.parametrize("skew, expected", [
        (20.0, "extreme_fear"),
        (10.0, "fearful"),
        (3.0,  "slight_fear"),
        (-2.0, "slight_greed"),
        (-8.0, "greed"),
    ])
    def test_sentiment_classification(self, skew, expected):
        result = _make_skew(skew)
        assert result.sentiment == expected


# ── score_options_skew ────────────────────────────────────────────────────────

class TestScoreOptionsSkew:

    def test_none_skew_returns_zero(self):
        assert score_options_skew(None, "long") == 0.0

    def test_extreme_fear_long_returns_8(self):
        """극단 공포 + long → 역추세 +8."""
        skew = _make_skew(20.0)
        assert score_options_skew(skew, "long") == 8.0

    def test_fearful_long_returns_4(self):
        skew = _make_skew(10.0)
        assert score_options_skew(skew, "long") == 4.0

    def test_greed_long_returns_6(self):
        """call 과열 + long → 강세 확인 +6."""
        skew = _make_skew(-8.0)
        assert score_options_skew(skew, "long") == 6.0

    def test_greed_short_returns_8(self):
        """call 과열 + short → 역추세 숏 +8."""
        skew = _make_skew(-8.0)
        assert score_options_skew(skew, "short") == 8.0

    def test_extreme_fear_short_returns_6(self):
        """극단 공포 + short → 추세 숏 확인 +6."""
        skew = _make_skew(20.0)
        assert score_options_skew(skew, "short") == 6.0

    def test_slight_fear_long_returns_2(self):
        skew = _make_skew(3.0)
        assert score_options_skew(skew, "long") == 2.0

    def test_unknown_side_returns_zero(self):
        skew = _make_skew(10.0)
        assert score_options_skew(skew, "neutral") == 0.0
