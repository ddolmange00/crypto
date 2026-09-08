"""S16-d Desk v2 five-screen, static-module, and widget-route contracts."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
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
        "gate": {"recent": []}, "reason": None,
    }
    monkeypatch.setattr(desk, "_fetch_v3_admin", lambda: admin)
    monkeypatch.setitem(sys.modules, "desk_data", desk_data)
    monkeypatch.setattr(desk, "_reader", lambda: _Reader())
    monkeypatch.setattr(desk, "_cached", lambda _key, producer: producer())
    monkeypatch.setattr(desk, "autotrade_enabled", lambda: False)
    monkeypatch.setattr(desk, "_overview", lambda: {
        "available": True, "account": {}, "summary": {}, "costs": {},
        "open_count": 0, "recent_exits": [], "regret_items": [],
    })
    monkeypatch.setattr(desk, "_funnel", lambda: {
        "available": True,
        "axes": [],
        "as_of_kst": None,
        "calendar_day_denominator": None,
        "kst_day": "2026-09-08",
        "reason": None,
        "unit_note": None,
    })
    monkeypatch.setattr(desk, "_briefing", lambda: {
        "available": True, "desk_view": {}, "ai": None, "kst_day": "2026-09-08",
        "recent_days": [], "recent_days_denominator": {}, "sections": [], "llm": {},
    })
    monkeypatch.setattr(desk, "_replay_datasets", lambda: [])
    monkeypatch.setattr(desk, "_replay_bundles", lambda: [])

    monkeypatch.setattr(desk_data, "trade_extras", lambda _reader: trade_extras)
    monkeypatch.setattr(desk_data, "market_view_payload", lambda: {"available": True})
    monkeypatch.setattr(desk_data, "exposure_budget_payload", lambda _reader: {"available": True})
    monkeypatch.setattr(desk_data, "order_book_board", lambda: {"available": True, "symbols": []})
    monkeypatch.setattr(desk_data, "stream_plane_payload", lambda _reader: {"available": True})
    monkeypatch.setattr(desk_data, "excursion_census_payload", lambda: {"available": True})
    monkeypatch.setattr(desk_data, "observe_payload", lambda symbol: {
        "available": True,
        "symbol": symbol,
        "name": symbol.replace("USDT", ""),
        "description": "",
        "candles": [],
        "markers": [],
        "observed": {},
        "live": {},
        "live_bar_flow": {},
        "live_structure": {},
        "direction": {},
        "direction_panel": {},
        "momentum": {},
        "momentum_meta": {},
        "plan": {},
        "data_catalog": {},
    })
    monkeypatch.setattr(desk_data, "observe_extras", lambda *_args: {})
    monkeypatch.setattr(desk_data, "order_book_payload", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "market_view_for_symbol", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "depth_ladder_payload", lambda _symbol: {"available": True})
    monkeypatch.setattr(desk_data, "strategy_roster", lambda _reader: {
        "available": True, "rows": [], "count": 0, "note": None, "perf_note": None,
    })
    monkeypatch.setattr(desk_data, "graduation_queue", lambda: {"available": True, "proposals": []})
    monkeypatch.setattr(desk_data, "insights_payload", lambda _reader: {
        "available": True,
        "insights": [],
        "strategies": [],
        "dial_overrides": [],
        "dial_note": None,
        "note": None,
    })
    monkeypatch.setattr(desk_data, "llm_review_panel", lambda: {
        "available": True, "reviews": {}, "manage_shadow": {}, "read_errors": [],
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


_RENDER_BINDINGS = {
    "ops": (
        ("shell.html", "renderStatus", "s", "/api/status"),
        ("ops.js", "loadTrade", "j", "/api/trade"),
        ("ops.js", "loadTrade", "tradeOverview", "/api/overview"),
        ("ops.js", "loadPerf", "j", "/api/overview"),
        ("ops.js", "loadPerf", "brief", "/api/briefing"),
    ),
    "opportunity": (
        ("opportunity.js", "loadBrief", "brief", "/api/briefing"),
        ("opportunity.js", "loadBrief", "tradeNow", "/api/trade"),
        ("opportunity.js", "fillWatch", "j", "/api/observe"),
        ("shell.html", "funnelCard", "fn", "/api/funnel"),
        ("opportunity.js", "loadOpportunityDecision", "j", "/api/trade"),
    ),
    "portfolio": (("portfolio.js", "loadPortfolio", "j", "/api/trade"),),
    "research": (
        ("research.js", "loadBtest", "setup", "/api/replay/setup"),
        ("research.js", "loadBtest", "j", "/api/bundle_drafts"),
        ("research.js", "btLoadEntries", "j", "/api/replay/entries"),
    ),
    "learning": (
        ("learning.js", "loadRoster", "j", "/api/roster"),
        ("learning.js", "loadGraduation", "j", "/api/graduation"),
        ("learning.js", "loadGrow", "j", "/api/insights"),
        ("learning.js", "loadLlmReviews", "j", "/api/llm/reviews"),
        ("learning.js", "loadLearningTradeEvidence", "j", "/api/trade"),
        ("learning.js", "loadLearningTradeEvidence", "brief", "/api/briefing"),
    ),
}


def _js_function_body(source: str, name: str) -> str:
    """Extract one top-level classic-script function without parsing template braces."""
    match = re.search(
        rf"(?m)^(?:async\s+)?function\s+{re.escape(name)}\s*\([^)]*\)\s*\{{",
        source,
    )
    assert match, f"JS 함수를 찾지 못했습니다: {name}"
    start = match.end()
    next_function = re.search(
        r"(?m)^(?:async\s+)?function\s+[A-Za-z_$][\w$]*\s*\(",
        source[start:],
    )
    end = start + next_function.start() if next_function else len(source)
    return source[start:end]


def _read_keys(source: str, function: str, variable: str) -> set[str]:
    body = _js_function_body(source, function)
    dot = re.findall(
        rf"\b{re.escape(variable)}(?:\?\.|\.)\s*([A-Za-z_$][\w$]*)",
        body,
    )
    bracket = re.findall(
        rf"""\b{re.escape(variable)}\s*\[\s*['"]([^'"]+)['"]\s*\]""",
        body,
    )
    # Successful payloads intentionally omit explanatory failure fields; those
    # are renderer fallbacks, not required route bindings.
    keys = {
        key for key in set(dot) | set(bracket)
        if key not in {"reason", "blank_reason"} and not key.endswith("_reason")
    }
    assert keys, f"{function} 렌더가 {variable}의 키를 읽지 않습니다"
    return keys


def _contracts() -> dict[str, dict[str, list[str]]]:
    """Derive route keys from production renderers; no hand-maintained key JSON."""
    root = Path("scripts/ops/desk")
    sources = {name: (root / name).read_text(encoding="utf-8") for name in MODULES}
    contracts: dict[str, dict[str, set[str]]] = {}
    for screen, bindings in _RENDER_BINDINGS.items():
        contracts[screen] = {}
        for filename, function, variable, route in bindings:
            contracts[screen].setdefault(route, set()).update(
                _read_keys(sources[filename], function, variable)
            )
    return {
        screen: {route: sorted(keys) for route, keys in routes.items()}
        for screen, routes in contracts.items()
    }

def _assert_widget_contract(
    contracts: dict[str, dict[str, list[str]]], payloads: dict[str, dict]
) -> None:
    for screen, routes in contracts.items():
        for route, keys in routes.items():
            assert route in payloads, f"{screen}: route 응답 없음: {route}"
            missing = [key for key in keys if key not in payloads[route]]
            assert not missing, f"{screen} {route}: 생산되지 않은 바인딩 키 {missing}"


def _render_portfolio(payload: dict) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node executable is required for the Desk renderer contract")
    script = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const nodes = new Map();
const $ = id => {
  if (!nodes.has(id)) nodes.set(id, { id, innerHTML: '', style: {}, classList: { add() {}, remove() {}, toggle() {} } });
  return nodes.get(id);
};
const MISSING_DISPLAY = '— / 계측 없음';
const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isNum = value => value !== null && value !== undefined && isFinite(Number(value));
const num = (value, digits = 2) => isNum(value) ? Number(value).toLocaleString(undefined, {maximumFractionDigits: digits}) : MISSING_DISPLAY;
const whyText = (reason, fallback) => `<span class="why missing">${MISSING_DISPLAY} · ${esc(reason || fallback || '사유 미기재')}</span>`;
eval(src + '\n;globalThis.__renderPortfolioBoard = renderPortfolioBoard;');
globalThis.__renderPortfolioBoard(payload);
process.stdout.write($("portfolio-market").innerHTML);
"""
    proc = subprocess.run(
        [node, "-e", script, str(Path("scripts/ops/desk/portfolio.js").resolve())],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _run_universe_probe() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node executable is required for the Desk universe contract")
    script = r"""
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const opportunity = fs.readFileSync(process.argv[2], 'utf8');
const common = html.match(/<script>\s*(const H =[\s\S]*?)<\/script>/)[1];
const nodes = new Map();
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {
    id, innerHTML: '', textContent: '', style: {}, dataset: {}, open: false,
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {}, remove() {}, querySelectorAll() { return []; },
  });
  return nodes.get(id);
}
const fetches = [];
const sandbox = {
  console: {log() {}, warn() {}, error() {}},
  document: {
    hidden: false,
    getElementById: node,
    querySelectorAll() { return []; },
    addEventListener() {},
    createElement(tag) { return node(`created-${tag}-${nodes.size}`); },
  },
  location: {hash: ''}, history: {replaceState() {}},
  fetch(url) { fetches.push(String(url)); return Promise.resolve({ok: true, json: async () => ({})}); },
  setInterval() { return 1; }, clearInterval() {}, setTimeout() { return 1; }, clearTimeout() {},
  requestAnimationFrame(fn) { fn(); return 1; },
  matchMedia() { return {matches: false}; },
  URL, Date, Math, JSON, Object, Array, Number, String, Boolean, Map, Set, Promise, Error,
  isFinite, isNaN, parseFloat, parseInt, encodeURIComponent,
  confirm() { return false; }, prompt() { return ''; }, alert() {},
  fetches,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
const epilogue = `
const __status = {universe:['BTCUSDT','ETHUSDT'], bot_alive:false, autotrade_enabled:false,
  kill_active:false, open_positions:0, today:{}};
renderStatus(__status);
const __success = {syms:[...SYMS], curSym, tabs:$('sym-tabs').innerHTML};
renderStatus(null);
const __failure = {syms:[...SYMS], curSym, tabs:$('sym-tabs').innerHTML, lastStatusUniverse:[...lastStatus.universe]};
SYMS = []; curSym = ''; watchWarmPromise = null; curPage = 'opportunity';
const __before = fetches.length;
warmWatchAtBoot(); loadWatch(true);
const __empty = {fetches:fetches.slice(__before), tabs:$('sym-tabs').innerHTML, body:$('watch-main').innerHTML};
curPage = 'hub'; renderStatus(__status);
globalThis.__result = {success:__success, failure:__failure, empty:__empty, recoveredTabs:$('sym-tabs').innerHTML};
`;
new vm.Script(common + '\n' + opportunity + '\n' + epilogue, {filename:'desk-universe-probe.js'}).runInContext(sandbox);
process.stdout.write(JSON.stringify(sandbox.__result));
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(Path("scripts/ops/desk/shell.html").resolve()),
            str(Path("scripts/ops/desk/opportunity.js").resolve()),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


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


def test_screen_modules_do_not_call_functions_owned_by_another_screen_module():
    root = Path("scripts/ops/desk")
    screen_sources = {
        f"{screen}.js": (root / f"{screen}.js").read_text(encoding="utf-8")
        for screen in SCREENS
    }
    consumers = {
        **screen_sources,
        "charts.js": (root / "charts.js").read_text(encoding="utf-8"),
    }
    for owner, source in screen_sources.items():
        functions = re.findall(
            r"(?m)^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(",
            source,
        )
        for function in functions:
            for consumer, consumer_source in consumers.items():
                if consumer == owner:
                    continue
                assert not re.search(rf"\b{re.escape(function)}\b", consumer_source), (
                    f"{consumer}가 {owner}의 {function}을 교차 참조합니다"
                )


def test_status_failure_keeps_last_universe_redraws_tabs_and_blocks_empty_observe():
    result = _run_universe_probe()
    assert result["success"]["syms"] == ["BTCUSDT", "ETHUSDT"]
    assert "BTC" in result["success"]["tabs"]
    assert result["failure"]["syms"] == result["success"]["syms"]
    assert result["failure"]["curSym"] == "BTCUSDT"
    assert result["failure"]["lastStatusUniverse"] == ["BTCUSDT", "ETHUSDT"]
    assert result["failure"]["tabs"] == result["success"]["tabs"]
    assert result["empty"]["fetches"] == []
    assert "서버 유니버스 미수신" in result["empty"]["tabs"]
    assert "빈 심볼 관찰 요청 차단" in result["empty"]["body"] or (
        "서버 유니버스 미수신" in result["empty"]["body"]
    )
    assert "BTC" in result["recoveredTabs"]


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
        versioned, versioned_headers = _get(contract_server, f"/desk/{name}?v=a8687d18")
        assert versioned == body
        assert versioned_headers.get_content_type() == "text/javascript"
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
    assert "SYMS.map(s => s.replace('USDT', '')).map" in bundle
    ticker_literals = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE"}
    for array in re.findall(r"\[[^\[\]]*\]", bundle, re.DOTALL):
        literals = {
            literal.removesuffix("USDT")
            for literal in re.findall(
                r"['\"]((?:BTC|ETH|SOL|XRP|BNB|DOGE)(?:USDT)?)['\"]",
                array,
            )
        }
        assert len(literals & ticker_literals) < 2, f"하드코딩 티커 목록: {array}"
    assert "DOGEUSDT" not in bundle


def test_five_screen_widget_routes_produce_every_js_read_key(contract_server):
    contracts = _contracts()
    assert tuple(contracts) == SCREENS
    paths = {route for routes in contracts.values() for route in routes}
    payloads = {}
    for route in paths:
        request = route + ("?symbol=BTCUSDT&tf=15m" if route == "/api/observe" else "")
        body, _headers = _get(contract_server, request)
        payloads[route] = json.loads(body)
    _assert_widget_contract(contracts, payloads)


def test_producer_key_removal_reaches_response_and_missing_renderer(
    contract_server,
    monkeypatch,
):
    def exposure_without_unit_r(_reader):
        return {
            "available": True,
            "long_r": 0.0,
            "short_r": 0.0,
            "gross_r": 0.0,
            "max_side_r": 2.0,
            "max_gross_r": 3.0,
            "unit_cash": 100.0,
            "equity": 10_000.0,
            "claims": [],
            "basis_kr": "테스트 원장",
        }

    monkeypatch.setattr(desk_data, "exposure_budget_payload", exposure_without_unit_r)
    body, _headers = _get(contract_server, "/api/trade")
    payload = json.loads(body)
    assert "unit_r_fraction" not in payload["exposure"]
    assert "exposure" in _contracts()["portfolio"]["/api/trade"]

    rendered = _render_portfolio(payload)
    assert "— / 계측 없음" in rendered
    assert "1R 비율 미산출" in rendered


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
    assert "const WATCH_POLL_MS = 12000;" in bundle
    assert "}, WATCH_POLL_MS);" in bundle
    assert "setInterval(whenVisible(refresh), 7000);" in bundle
    assert "}, 15000);" in bundle and "document.hidden" in bundle
    assert "let briefLens = 'today', btPollTimer = null;" in bundle
    assert "lastMarkets = null, briefLens" not in bundle
    assert "btSetup = null, btPollTimer" not in bundle
    for card in (
        "operating-state", "positions-protection", "decision-funnel", "active-scenarios",
        "gate-margins", "market-context", "exposure-budget", "orderbook-pressure",
        "replay-progress", "strategy-attribution", "graduation-queue", "excursion-learning",
        "llm-reviews", "runtime-log",
    ):
        assert f'data-card="{card}"' in bundle, f"카드 귀속 누락: {card}"
    assert "<h3>지금 내 자리 " in bundle
    assert '<h3>시장관 <span class="note">결정 근거' in bundle
    assert '<h3>학습 셀 졸업 승인 큐 <span class="note">사람 승인 경계' in bundle
    assert bundle.count("<h3>") == 94
    assert "후보" not in bundle
    assert "통과율" not in bundle
