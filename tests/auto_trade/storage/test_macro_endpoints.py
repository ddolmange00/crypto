"""Macro endpoint allowlist (O6 Stage 1) — hosts, paths, credential-param names."""

from __future__ import annotations

import pytest

from auto_trade.storage.macro_endpoints import (
    FINNHUB_HOST,
    FRED_HOST,
    YAHOO_HOST,
    credential_param_names,
    host_keys,
    macro_host,
)


def test_macro_hosts_are_pinned_and_contain_no_exchange_host() -> None:
    """이 집합이 늘어나는 것 자체가 검토 지점 — 거래소 호스트는 절대 들어올 수 없다."""
    assert set(host_keys()) == {"finnhub", "fred", "yahoo"}
    for key in host_keys():
        host = macro_host(key)
        assert "binance" not in host.netloc
        assert host.base_url.startswith("https://")
        # 주문/계정 표면은 어떤 호스트에도 존재할 수 없다.
        assert not any("order" in p or "account" in p for p in host.paths)


def test_yahoo_is_a_keyless_read_only_index_feed() -> None:
    """Yahoo 는 비공식 벤더 — 키 없음, 읽기 전용 차트 경로 하나뿐.

    Finnhub 이 인덱스(^VIX/^TNX)를 구독 차단하기 때문에 존재한다(2026-07-22 실측: 빈 payload).
    실패는 전부 MacroFreshness.DEAD 로 강등되어 매매에 중립이며, 사라져도 이 nudge 만 잃는다.
    """
    host = macro_host("yahoo")
    assert host.netloc == YAHOO_HOST == "query1.finance.yahoo.com"
    assert host.credential_param == ""  # 키 없음
    # 심볼이 PATH 에 들어가므로 각 심볼 경로를 명시 pin 한다 — prefix 와일드카드면
    # "임의 Yahoo 차트 경로"가 열려 allowlist 의 의미가 사라진다.
    assert host.paths == frozenset(
        {"/v8/finance/chart/%5EVIX", "/v8/finance/chart/%5ETNX"}
    )


def test_a_keyless_host_contributes_no_credential_param_name() -> None:
    """빈 자격증명 이름이 가드 집합을 오염시키면 안 된다(실제 파라미터 이름만 남아야)."""
    assert "" not in credential_param_names()
    assert credential_param_names() == frozenset({"token", "api_key"})


def test_finnhub_host_and_paths() -> None:
    host = macro_host("finnhub")
    assert host.netloc == FINNHUB_HOST == "finnhub.io"
    assert host.credential_param == "token"
    assert "/api/v1/quote" in host.paths
    assert "/api/v1/calendar/earnings" in host.paths
    # No order/account path exists.
    assert not any("order" in p or "account" in p for p in host.paths)


def test_fred_host_correct_not_v2_nxdomain_host() -> None:
    host = macro_host("fred")
    # V2 called api.FRED.stlouisfed.org (NXDOMAIN). The correct host has no 'fred.' prefix.
    assert host.netloc == FRED_HOST == "api.stlouisfed.org"
    assert not host.netloc.startswith("api.fred.")
    assert host.credential_param == "api_key"
    assert "/fred/series/observations" in host.paths


def test_credential_param_names() -> None:
    assert credential_param_names() == frozenset({"token", "api_key"})


def test_unknown_host_raises() -> None:
    with pytest.raises(ValueError):
        macro_host("binance")
