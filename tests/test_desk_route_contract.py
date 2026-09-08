"""S16-d Desk v2 five-screen, static-module, and widget-route contracts."""
from __future__ import annotations

import copy
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import scripts.ops.crypto_desk as desk
import scripts.ops.desk_data as desk_data
from auto_trade.infra.config import CORE_SYMBOLS


SCREENS = ("ops", "opportunity", "portfolio", "research", "learning")
MODULES = (
    "shell.html",
    "charts.js",
    "ops.js",
    "opportunity.js",
    "portfolio.js",
    "research.js",
    "learning.js",
)


class _Reader:
    def v3_account(self, _limit):
        return {
            "account": {"seed": 10_000, "today_realized": 0.0, "total_realized_net": 0.0},
            "open_positions": [],
        }


@pytest.fixture()
def contract_server(monkeypatch):
    admin = {
        "kill": {"available": True, "kill_entries": 0},
        "liveness": {"today": {}, "signals": []},
        "processes": {"bot": {"verdict": "정지"}, "counts": {}},
        "recurrence": {"checks": []},
    }
    trade_extras = {
        "today": {}, "risk": {}, "decisions": [], "scenario_queue": {"rows": []},
        "gate": {"recent": []},
    }
    monkeypatch.setattr(desk, "_fetch_v3_admin", lambda: admin)
    monkeypatch.setitem(sys.modules, "desk_data", desk_data)
    monkeypatch.setattr(desk, "_reader", lambda: _Reader())
    monkeypatch.setattr(desk, "_cached", lambda _key, producer: producer())
    monkeypatch.setattr(desk, "autotrade_enabled", lambda: False)
    monkeypatch.setattr(desk, "_overview", lambda: {
        "available": True, "account": {}, "summary": {}, "costs": {},
    })
    monkeypatch.setattr(desk, "_funnel", lambda: {"available": True, "axes": []})
    monkeypatch.setattr(desk, "_briefing", lambda: {
        "available": True, "desk_view": {}, "ai": None, "kst_day": "2026-09-08",
        "recent_days": [], "recent_days_denominator": {}, "sections": [],
    })
    monkeypatch.setattr(desk, "_replay_datasets", lambda: [])
    monkeypatch.setattr(desk, "_replay_bundles", lambda: [])

    monkeypatch.setattr(desk_data, "trade_extras", lambda _reader: trade_extras)
    monkeypatch.setattr(desk_data, "market_view_payload", lambda: {"available": True})
    monkeypatch.setattr(desk_data, "exposure_budget_payload", lambda _reader: {"available": True})
    monkeypatch.setattr(desk_data, "order_book_board", lambda: {"available": True, "symbols": []})
    monkeypatch.setattr(desk_data, "stream_plane_payload", lambda _reader: {"available": True})
    monkeypatch.setattr(desk_data, "excursion_census_payload", lambda: {"available": True})
    monkeypatch.setattr(desk_data, "observe_payload", lambda symbol: {"available": True, "symbol": symbol})
    monkeypatch.setattr(desk_data, "observe_extras", lambda *_args: {})
    monkeypatch.setattr(desk_data, "order_book_payload", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "market_view_for_symbol", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "depth_ladder_payload", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "strategy_roster", lambda _reader: {"available": True, "rows": []})
    monkeypatch.setattr(desk_data, "graduation_queue", lambda: {"available": True, "proposals": []})
    monkeypatch.setattr(desk_data, "insights_payload", lambda _reader: {"available": True, "insights": []})
    monkeypatch.setattr(desk_data, "llm_review_panel", lambda: {
        "available": True, "reviews": {}, "manage_shadow": {},
    })
    monkeypatch.setattr(desk_data, "replay_entries", lambda: [])

    server = ThreadingHTTPServer(("127.0.0.1", 0), desk.DeskHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _get(base: str, path: str) -> tuple[bytes, object]:
    with urllib.request.urlopen(base + path, timeout=20) as response:
        return response.read(), response.headers


def _contracts() -> dict[str, dict[str, list[str]]]:
    shell = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="desk-route-contracts" type="application/json">(.*?)</script>',
        shell,
        re.DOTALL,
    )
    assert match, "화면 route 계약 JSON이 셸에 없습니다"
    return json.loads(match.group(1))


def _assert_widget_contract(
    contracts: dict[str, dict[str, list[str]]], payloads: dict[str, dict]
) -> None:
    for screen, routes in contracts.items():
        for route, keys in routes.items():
            assert route in payloads, f"{screen}: route 응답 없음: {route}"
            missing = [key for key in keys if key not in payloads[route]]
            assert not missing, f"{screen} {route}: 생산되지 않은 바인딩 키 {missing}"


def test_seven_modules_have_one_shell_five_screens_and_one_chart_stack():
    root = Path("scripts/ops/desk")
    assert tuple(path.name for path in sorted(root.iterdir())) == tuple(sorted(MODULES))
    bundle = desk._desk_ui_source_bundle()
    for screen in SCREENS:
        assert f'id="pg-{screen}"' in bundle
        assert f"{screen}: () => load" in bundle
    assert bundle.count("const LWC_SRC =") == 1
    assert "lightweight-charts@5.2.1" in bundle
    assert "s.integrity = LWC_INTEGRITY" in bundle
    assert "s.crossOrigin = 'anonymous'" in bundle


def test_root_and_allowlisted_modules_preserve_security_headers(contract_server):
    body, headers = _get(contract_server, "/")
    assert b'id="pg-ops"' in body
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert headers["X-Crypto-Desk-Server"] == "1"
    for name in MODULES[1:]:
        body, headers = _get(contract_server, f"/desk/{name}")
        assert body
        assert headers.get_content_type() == "text/javascript"
        assert headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    with pytest.raises(urllib.error.HTTPError) as rejected:
        _get(contract_server, "/desk/../crypto_desk.py")
    assert rejected.value.code == 404


def test_status_projects_the_infra_universe_without_a_ui_symbol_array(contract_server):
    body, _headers = _get(contract_server, "/api/status")
    status = json.loads(body)
    assert status["universe"] == list(CORE_SYMBOLS) == list(desk_data.SYMBOLS)
    bundle = desk._desk_ui_source_bundle()
    assert "let SYMS = [];" in bundle and "s.universe.filter" in bundle
    assert not re.search(r"(?:const|let|var)\s+SYMS\s*=\s*\[[^\]]*USDT", bundle)
    assert "DOGEUSDT" not in bundle


def test_five_screen_widget_routes_produce_every_declared_key_and_mutations_fail(
    contract_server,
):
    contracts = _contracts()
    assert tuple(contracts) == SCREENS
    paths = {route for routes in contracts.values() for route in routes}
    payloads = {}
    for route in paths:
        body, _headers = _get(contract_server, route)
        payloads[route] = json.loads(body)
    _assert_widget_contract(contracts, payloads)

    # One removed producer key per screen must be detected by the same contract assertion.
    for screen in SCREENS:
        route, keys = next(iter(contracts[screen].items()))
        mutated = copy.deepcopy(payloads)
        mutated[route].pop(keys[0], None)
        with pytest.raises(AssertionError, match="생산되지 않은 바인딩 키"):
            _assert_widget_contract({screen: contracts[screen]}, mutated)


class _ScreenParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.first_hosts: dict[str, list[str]] = {screen: [] for screen in SCREENS}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        node_id = values.get("id", "")
        if tag == "section" and node_id.startswith("pg-"):
            self.current = node_id[3:]
        if self.current in self.first_hosts and node_id:
            self.first_hosts[self.current].append(node_id)

    def handle_endtag(self, tag):
        if tag == "section":
            self.current = None


def test_mobile_dom_keeps_each_screen_first_decision_host_and_native_tables():
    shell = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    parser = _ScreenParser()
    parser.feed(shell)
    expected = {
        "ops": "trade-strip",
        "opportunity": "opportunity-decision",
        "portfolio": "portfolio-strip",
        "research": "btest-strip",
        "learning": "roster-strip",
    }
    for screen, host in expected.items():
        assert host in parser.first_hosts[screen], f"{screen}: 첫 결정 객체 접근 host 누락"
    phone_css = shell.split("@media (max-width: 36rem)")[-1]
    assert "min-height: 44px" in phone_css
    assert "table { display: block; overflow-x: auto" in shell
    assert "td[colspan]" in shell


def test_routes_keyboard_polling_cards_and_forbidden_copy_contracts():
    bundle = desk._desk_ui_source_bundle()
    assert "const SCREEN_NAMES = ['ops', 'opportunity', 'portfolio', 'research', 'learning'];" in bundle
    assert "const map = { '1': 'ops', '2': 'opportunity', '3': 'portfolio', '4': 'research', '5': 'learning' };" in bundle
    assert "if (e.key === 'Escape') { go('hub'); return; }" in bundle
    assert "window.addEventListener('hashchange', routeFromHash)" in bundle
    assert "}, 15000);" in bundle and "document.hidden" in bundle
    for card in (
        "operating-state", "positions-protection", "decision-funnel", "active-scenarios",
        "gate-margins", "market-context", "exposure-budget", "orderbook-pressure",
        "replay-progress", "strategy-attribution", "graduation-queue", "excursion-learning",
        "llm-reviews", "runtime-log",
    ):
        assert f'data-card="{card}"' in bundle, f"카드 귀속 누락: {card}"
    assert "후보" not in bundle
    assert "통과율" not in bundle
