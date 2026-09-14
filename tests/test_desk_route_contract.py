"""S16-d Desk v2 five-screen, static-module, and widget-route contracts."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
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
from auto_trade.storage.config import CORE_SYMBOLS


SCREENS = ("brief", "watch", "trade", "btest", "grow")
RENDERER_MODULES = ("ops", "opportunity", "portfolio", "research", "learning")
MODULES = (
    "shell.html",
    "charts.js",
    "ops.js",
    "opportunity.js",
    "portfolio.js",
    "research.js",
    "learning.js",
    "workbench.js",
)


class _Reader:
    def trade_journal(self, *, limit=50, as_of=None):
        return {"schema_version": 1, "available": True, "as_of": None,
                "open_positions": [], "closed_positions": [], "closed_limit": limit,
                "closed_truncated": False, "missing": [], "sources": []}

    def v3_account(self, _limit):
        return {
            "available": True,
            "account": {"seed": 10_000, "today_realized": 0.0, "total_realized_net": 0.0},
            "open_positions": [],
        }


@pytest.fixture()
def contract_server(monkeypatch, tmp_path):
    from dashboard.desk_interpretation import initialize_archive

    archive = tmp_path / "ollama_desk_brief.sqlite3"
    initialize_archive(archive)
    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: archive)
    admin = {
        "kill": {"available": True, "kill_entries": 0},
        "liveness": {"today": {}, "signals": []},
        "processes": {"bot": {"verdict": "정지"}, "counts": {}},
        "recurrence": {"checks": []},
    }
    trade_extras = {
        "today": {}, "risk": {}, "decisions": [], "scenario_queue": {"rows": []},
        "gate": {"recent": []}, "reason": None, "calibration_note": None,
    }
    # ``wait`` is the liveness option ``/api/status`` passes (never queue behind a producer);
    # the double must accept it or the route stops being exercised at all.
    monkeypatch.setattr(desk, "_fetch_v3_admin", lambda *_args, **_kwargs: admin)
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
        "costs": {}, "funnel": {}, "today_exit_count": 0,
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
        # 빗각 도면 + 표시 캔들 시각 기준(2026-09-13) — 차트가 읽는 키는 전부 생산돼야 한다.
        "drawings": [],
        "drawings_reason": None,
        "chart_cutoff": {"tf": "15m", "fetched_at": None, "last_closed_close_ms": None},
    })
    monkeypatch.setattr(desk_data, "observe_extras", lambda *_args: {"chart_tf": "15m", "source_evidence": {
        "schema": "desk_source_evidence.v1", "symbol": "BTCUSDT", "series": [], "available": False,
    }, "decision": {
        "schema": "desk_market_decision.v1", "symbol": "BTCUSDT", "status": "missing",
        "market_state": None, "hypotheses": [], "timeline": [],
    }, "liquidation_estimate": {  # U5: fillWatch reads j.liquidation_estimate (assumption list + scorecard)
        "schema": "desk_liquidation_estimate.v1", "symbol": "BTCUSDT", "available": False,
        "reason": "liquidation_estimate_history_not_recorded",
    }, "kinetics": {  # U4: fillWatch reads j.kinetics (level/velocity/acceleration + insufficiency)
        "schema": "desk_kinetics.v1", "symbol": "BTCUSDT", "tf": "15m", "available": False,
        "reason": "이 심볼의 kinetics 기록 없음 — 봇이 아직 변화율을 남기지 않았음.",
        "observed_at": None, "frame_id": None, "timeframes": [], "horizon_seconds": [],
        "z_window_seconds": None, "series": {},
    }})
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
    monkeypatch.setattr(desk_data, "self_improvement_payload", lambda: {
        "available": True,
        "schema_version": "desk.self-improvement.v1",
        "analytics": {},
        "drift": [],
        "board": [],
        "registry": {},
        "coverage": {},
        "drift_thresholds": {},
        "generated_at": None,
        "cutoff": None,
        "errors": {},
    })
    monkeypatch.setattr(desk_data, "replay_entries", lambda: [])
    monkeypatch.setattr(
        desk_data,
        "_risk_decisions_db_path",
        lambda: tmp_path / "risk_decisions.sqlite3",
        raising=False,
    )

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
    "portfolio": (
        ("portfolio.js", "loadPortfolio", "j", "/api/trade"),
        ("portfolio.js", "renderR4Portfolio", "portfolio", "/api/portfolio"),
        ("portfolio.js", "renderR4Portfolio", "sizing", "/api/sizing_cells"),
    ),
    "research": (
        ("research.js", "loadBtest", "setup", "/api/replay/setup"),
        ("research.js", "loadBtest", "j", "/api/bundle_drafts"),
        ("research.js", "btLoadEntries", "j", "/api/replay/entries"),
        ("research.js", "renderTrials", "trials", "/api/trials"),
    ),
    "learning": (
        ("learning.js", "loadRoster", "j", "/api/roster"),
        ("learning.js", "loadGraduation", "j", "/api/graduation"),
        ("learning.js", "loadGrow", "j", "/api/insights"),
        ("learning.js", "loadLlmReviews", "j", "/api/llm/reviews"),
        ("learning.js", "loadLearningTradeEvidence", "j", "/api/trade"),
        ("learning.js", "loadLearningTradeEvidence", "brief", "/api/briefing"),
        ("learning.js", "renderR4Policy", "growth", "/api/growth_policy"),
        ("learning.js", "renderR4Policy", "risk", "/api/risk_policy"),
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


def _historical_r4_contracts() -> dict[str, dict[str, list[str]]]:
    """Compatibility only: retained R4 endpoints/modules, not the active inline UI."""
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

def _contracts() -> dict[str, dict[str, list[str]]]:
    """Route contracts derive only from the active inline document."""
    source = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    bindings = {
        'brief': [('renderBriefSnapshot','brief','/api/briefing'), ('renderBriefSnapshot','tradeNow','/api/trade')],
        'watch': [('fillWatch','j','/api/observe')],
        'trade': [('renderStatus','s','/api/status'), ('loadTrade','j','/api/trade'), ('loadPerf','j','/api/overview')],
        'btest': [('loadBtest','setup','/api/replay/setup'), ('loadBtest','j','/api/bundle_drafts'), ('btLoadEntries','j','/api/replay/entries')],
        'grow': [('loadRoster','j','/api/roster'), ('loadGraduation','j','/api/graduation'), ('loadGrow','j','/api/insights'), ('loadLlmReviews','j','/api/llm/reviews'), ('loadSelfImprovement','j','/api/self_improvement')],
    }
    return {screen: {route: sorted(_read_keys(source, function, variable))
                     for function, variable, route in rows}
            for screen, rows in bindings.items()}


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
  if (!nodes.has(id)) nodes.set(id, { id, innerHTML: '', style: {}, querySelector() { return null; }, classList: { add() {}, remove() {}, toggle() {} } });
  return nodes.get(id);
};
const MISSING_DISPLAY = '— / 계측 없음';
const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isNum = value => value !== null && value !== undefined && isFinite(Number(value));
const num = (value, digits = 2) => isNum(value) ? Number(value).toLocaleString(undefined, {maximumFractionDigits: digits}) : MISSING_DISPLAY;
const whyText = (reason, fallback) => `<span class="why missing">${MISSING_DISPLAY} · ${esc(reason || fallback || '사유 미기재')}</span>`;
const start = src.indexOf('function obiRow(');
const end = src.indexOf('function renderOrderBookCard(', start);
eval(src.slice(start,end) + '\n;globalThis.__renderPortfolioBoard = renderMarketBand;');
globalThis.__renderPortfolioBoard(payload);
process.stdout.write($("trade-market").innerHTML);
"""
    proc = subprocess.run(
        [node, "-e", script, str(Path("scripts/ops/desk/shell.html").resolve())],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _render_r4_widgets(payloads: dict[str, dict]) -> dict[str, str]:
    """Retained standalone R4 module compatibility; never appended to the active shell."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node executable is required for the Desk renderer contract")
    script = r"""
const fs = require('fs');
const payloads = JSON.parse(fs.readFileSync(0, 'utf8'));
const nodes = new Map();
const $ = id => {
  if (!nodes.has(id)) nodes.set(id, { id, innerHTML: '', textContent: '', style: {}, classList: { add() {}, remove() {}, toggle() {} } });
  return nodes.get(id);
};
const MISSING_DISPLAY = '— / 계측 없음';
const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isNum = value => value !== null && value !== undefined && isFinite(Number(value));
const num = (value, digits = 2) => isNum(value) ? Number(value).toLocaleString(undefined, {maximumFractionDigits: digits}) : MISSING_DISPLAY;
const countDisplay = (value, suffix = '') => isNum(value) ? `${Number(value).toLocaleString()}${suffix}` : MISSING_DISPLAY;
const whyText = (reason, fallback) => `<span class="why missing">${MISSING_DISPLAY} · ${esc(reason || fallback || '사유 미기재')}</span>`;
for (const [file, exportLine] of [
  [process.argv[1], ';globalThis.__renderR4Portfolio = renderR4Portfolio;'],
  [process.argv[2], ';globalThis.__renderTrials = renderTrials;'],
  [process.argv[3], ';globalThis.__renderR4Policy = renderR4Policy;'],
]) eval(fs.readFileSync(file, 'utf8') + exportLine);
globalThis.__renderR4Portfolio(payloads.portfolio, payloads.sizing);
globalThis.__renderTrials(payloads.trials);
globalThis.__renderR4Policy(payloads.growth, payloads.risk);
process.stdout.write(JSON.stringify({
  portfolio: $('portfolio-r4').innerHTML,
  research: $('research-trials').innerHTML,
  learning: $('learning-r4').innerHTML,
}));
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(Path("scripts/ops/desk/portfolio.js").resolve()),
            str(Path("scripts/ops/desk/research.js").resolve()),
            str(Path("scripts/ops/desk/learning.js").resolve()),
        ],
        input=json.dumps(payloads, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _run_universe_probe() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node executable is required for the Desk universe contract")
    script = r"""
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');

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
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame(fn) { fn(); return 1; },
  matchMedia() { return {matches: false, addEventListener() {}}; },
  URL, Date, Math, JSON, Object, Array, Number, String, Boolean, Map, Set, Promise, Error,
  isFinite, isNaN, parseFloat, parseInt, encodeURIComponent,
  confirm() { return false; }, prompt() { return ''; }, alert() {},
  fetches,
};
sandbox.addEventListener = () => {};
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
SYMS = []; curSym = ''; watchWarmPromise = null; curPage = 'watch';
const __before = fetches.length;
warmWatchAtBoot(); loadWatch(true);
const __empty = {fetches:fetches.slice(__before), tabs:$('sym-tabs').innerHTML, body:$('watch-main').innerHTML};
curPage = 'hub'; renderStatus(__status);
globalThis.__result = {success:__success, failure:__failure, empty:__empty, recoveredTabs:$('sym-tabs').innerHTML};
`;
new vm.Script(common.replace('initSidebar();', '').replace(/\nboot\(\);\s*$/, '') + '\n' + epilogue, {filename:'desk-universe-probe.js'}).runInContext(sandbox);
process.stdout.write(JSON.stringify(sandbox.__result));
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(Path("scripts/ops/desk/shell.html").resolve()),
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
    bundle = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    for screen in SCREENS:
        assert f'id="pg-{screen}"' in bundle
        assert f"{screen}:" in bundle
    assert bundle.count("const LWC_SRC =") == 1
    assert "lightweight-charts@5.2.1" in bundle
    assert "s.integrity = LWC_INTEGRITY" in bundle
    assert "s.crossOrigin = 'anonymous'" in bundle


def test_active_shell_does_not_load_dormant_screen_modules():
    shell = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    assert not re.findall(r'<script[^>]+src=["\']/desk/', shell)
    script = shell[shell.index('<script>'):shell.rindex('</script>')]
    definitions = re.findall(r'(?m)^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', script)
    assert len(definitions) == len(set(definitions)), 'duplicate inline function declarations'
    assert script.count('const LWC_SRC =') == 1


def test_status_failure_keeps_last_universe_redraws_tabs_and_blocks_empty_observe():
    result = _run_universe_probe()
    assert result["success"]["syms"] == ["BTCUSDT", "ETHUSDT"]
    assert "BTC" in result["success"]["tabs"]
    assert result["failure"]["syms"] == result["success"]["syms"]
    assert result["failure"]["curSym"] == "BTCUSDT"
    assert result["failure"]["lastStatusUniverse"] == ["BTCUSDT", "ETHUSDT"]
    assert result["failure"]["tabs"] == result["success"]["tabs"]
    assert result["empty"]["fetches"] == []
    assert result["empty"]["tabs"] == "", "유니버스 미수신 시 이전 심볼 버튼을 남기지 않습니다"
    assert "빈 심볼 관찰 요청 차단" in result["empty"]["body"] or (
        "서버 유니버스 미수신" in result["empty"]["body"]
    )
    assert "BTC" in result["recoveredTabs"]


def test_root_and_allowlisted_modules_preserve_security_headers(contract_server):
    body, headers = _get(contract_server, "/")
    assert b'id="pg-brief"' in body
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
    bundle = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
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
        if len(literals & ticker_literals) >= 2:
            # Macro reaction axes are a fixed API schema, separate from the trading universe.
            assert array == "['BTC','ETH','NQ','DXY']", f"하드코딩 거래 유니버스: {array}"
    assert "SYMS = s.universe.filter" in bundle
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

    for route in ("/api/growth_policy", "/api/portfolio", "/api/sizing_cells", "/api/risk_policy", "/api/trials"):
        payloads[route] = json.loads(_get(contract_server, route)[0])
    expected_slices = {
        "/api/growth_policy": "S15",
        "/api/portfolio": "S15",
        "/api/sizing_cells": "S15",
        "/api/risk_policy": "S17",
        "/api/trials": "S14",
    }
    for route, producer_slice in expected_slices.items():
        payload = payloads[route]
        assert payload["schema_version"] == "desk.r4-slot.v1"
        assert payload["available"] is True
        assert payload["produced"] is False
        assert payload["producer_slice"] == producer_slice
        assert payload["reason"].startswith(f"미생산({producer_slice})")
        assert payload["as_of_kst"].endswith("+09:00")
        assert isinstance(payload["units"], dict) and payload["units"]
    assert payloads["/api/portfolio"]["geometry_produced"] is True
    assert payloads["/api/portfolio"]["geometry_producer_slice"] == "S03"
    assert payloads["/api/risk_policy"]["baseline_census_produced"] is True
    assert payloads["/api/risk_policy"]["baseline_census_producer_slice"] == "S03"
    rendered = _render_r4_widgets(
        {
            "portfolio": payloads["/api/portfolio"],
            "sizing": payloads["/api/sizing_cells"],
            "trials": payloads["/api/trials"],
            "growth": payloads["/api/growth_policy"],
            "risk": payloads["/api/risk_policy"],
        }
    )
    assert "계측 없음(S03 생산자)" in rendered["portfolio"]
    assert "실집계(S03)" not in rendered["portfolio"]
    assert "계측 없음(S03 생산자)" in rendered["learning"]


def test_r4_loaders_fetch_exact_routes_and_call_their_renderers():
    root = Path("scripts/ops/desk")
    cases = (
        ("portfolio.js", "loadR4Portfolio", {"/api/portfolio", "/api/sizing_cells"}, "renderR4Portfolio("),
        ("research.js", "loadTrials", {"/api/trials"}, "renderTrials("),
        ("learning.js", "loadR4Policy", {"/api/growth_policy", "/api/risk_policy"}, "renderR4Policy("),
    )
    for filename, loader, expected_routes, renderer_call in cases:
        source = (root / filename).read_text(encoding="utf-8")
        body = _js_function_body(source, loader)
        routes = set(re.findall(r"fetch\(['\"]([^'\"]+)['\"]", body))
        assert routes == expected_routes
        assert renderer_call in body


def test_each_r4_route_missing_key_is_detected_from_renderer_source(
    contract_server,
    monkeypatch,
):
    cases = (
        ("portfolio", "/api/portfolio", "r4_portfolio_payload", "geometry_rows"),
        ("portfolio", "/api/sizing_cells", "r4_sizing_cells_payload", "unmeasured_cells"),
        ("research", "/api/trials", "r4_trials_payload", "trial_count"),
        ("learning", "/api/growth_policy", "r4_growth_policy_payload", "evaluation_horizon_kst_days"),
        ("learning", "/api/risk_policy", "r4_risk_policy_payload", "baseline_total"),
    )
    contracts = _historical_r4_contracts()
    for screen, route, producer_name, removed_key in cases:
        original = getattr(desk_data, producer_name)

        def without_key(original=original, removed_key=removed_key):
            payload = original()
            payload.pop(removed_key)
            return payload

        with monkeypatch.context() as scoped:
            scoped.setattr(desk_data, producer_name, without_key)
            body, _headers = _get(contract_server, route)
        payload = json.loads(body)
        assert removed_key not in payload
        with pytest.raises(AssertionError, match=removed_key):
            _assert_widget_contract(
                {screen: {route: contracts[screen][route]}},
                {route: payload},
            )


def test_r4_producer_failure_keeps_schema_and_renders_as_missing(
    contract_server,
    monkeypatch,
):
    monkeypatch.setattr(desk, "_cached", lambda _key, _producer: None)
    routes = (
        "/api/growth_policy",
        "/api/portfolio",
        "/api/sizing_cells",
        "/api/risk_policy",
        "/api/trials",
    )
    payloads = {}
    for route in routes:
        body, _headers = _get(contract_server, route)
        payload = json.loads(body)
        payloads[route] = payload
        assert payload["schema_version"] == "desk.r4-slot.v1"
        assert payload["available"] is False
        assert payload["produced"] is False
        assert payload["producer_slice"] in {"S14", "S15", "S17"}
        assert payload["units"]
        assert payload["reason"].startswith("조회 실패 —")

    contracts = _historical_r4_contracts()
    r4_contracts = {
        screen: {route: keys for route, keys in screen_routes.items() if route in routes}
        for screen, screen_routes in contracts.items()
    }
    _assert_widget_contract(r4_contracts, payloads)
    rendered = _render_r4_widgets(
        {
            "portfolio": payloads["/api/portfolio"],
            "sizing": payloads["/api/sizing_cells"],
            "trials": payloads["/api/trials"],
            "growth": payloads["/api/growth_policy"],
            "risk": payloads["/api/risk_policy"],
        }
    )
    combined = " ".join(rendered.values())
    assert "조회 실패" in combined
    assert "undefined" not in combined
    assert "NaN" not in combined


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
            "unit_cash": 100.0,
            "equity": 10_000.0,
            "claims": [],
            "basis_kr": "테스트 원장",
        }

    monkeypatch.setattr(desk_data, "exposure_budget_payload", exposure_without_unit_r)
    body, _headers = _get(contract_server, "/api/trade")
    payload = json.loads(body)
    assert "unit_r_fraction" not in payload["exposure"]
    assert "exposure" in _read_keys(desk._DESK_SHELL_PATH.read_text(encoding="utf-8"), "renderMarketBand", "j")

    rendered = _render_portfolio(payload)
    assert "— / 계측 없음" in rendered
    assert "1R 비율 미산출" in rendered


def test_portfolio_partial_exposure_keeps_reason_below_compact_summary():
    rendered = _render_portfolio({"exposure": {
        "available": True, "long_r": None, "short_r": 0, "gross_r": None,
        "reason": "원장 일부 손상 <sample>",
    }})
    assert "원장 일부 손상 &lt;sample&gt;" in rendered
    assert "0.00R" in rendered
    assert "— / 계측 없음" in rendered


def test_r4_census_is_shared_across_routes_and_consumers_cannot_mutate_it(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    db = tmp_path / "shared-census.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE risk_decisions (seq INTEGER PRIMARY KEY, lane TEXT, verdict TEXT, evaluated_at REAL)")
        connection.execute("INSERT INTO risk_decisions VALUES (1,'entry','allowed',0)")
    monkeypatch.setattr(desk_data, "_risk_decisions_db_path", lambda: db)
    original = desk_data._read_r4_geometry_census
    calls, lock = [], threading.Lock()
    def read(path):
        with lock:
            calls.append(path)
        return original(path)
    monkeypatch.setattr(desk_data, "_read_r4_geometry_census", read)
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: desk_data._r4_geometry_census(), range(8)))
    assert len(calls) == 1 and all(row["total_rows"] == 1 for row in responses)
    responses[0]["baseline_total"]["evaluated_n"] = 999
    assert desk_data.r4_portfolio_payload()["geometry_total_rows"] == 1
    assert desk_data.r4_risk_policy_payload()["baseline_total"]["evaluated_n"] != 999
    assert len(calls) == 1
    now = desk_data.time.monotonic()
    monkeypatch.setattr(desk_data.time, "monotonic", lambda: now + 6)
    with sqlite3.connect(db) as connection:
        connection.execute("INSERT INTO risk_decisions VALUES (2,'entry','denied',0)")
    assert desk_data.r4_portfolio_payload()["geometry_total_rows"] == 2
    assert len(calls) == 2


def test_r4_geometry_census_uses_only_instrumented_rows_and_preserves_missing(
    monkeypatch,
    tmp_path,
):
    db = tmp_path / "risk_decisions.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE risk_decisions ("
            "seq INTEGER PRIMARY KEY, lane TEXT NOT NULL, verdict TEXT NOT NULL, "
            "evaluated_at REAL NOT NULL, geometry_json TEXT)"
        )
        geometries = [
            {
                "policy_version": "economic-geometry-v1",
                "equity_quote": 1_000.0,
                "initial_margin_quote": 100.0,
                "leverage": 5.0,
                "liquidation_headroom_quote": 5.0,
                "blended_liquidation_headroom_quote": None,
                "baseline": {
                    "lane": "entry",
                    "gates": ["reward_to_risk_below_floor"],
                    "would_deny": ["reward_to_risk_below_floor"],
                },
            },
            {
                "policy_version": "economic-geometry-v1",
                "equity_quote": 2_000.0,
                "initial_margin_quote": 200.0,
                "leverage": 10.0,
                "liquidation_headroom_quote": 10.0,
                "blended_liquidation_headroom_quote": None,
                "baseline": {
                    "lane": "entry",
                    "gates": ["entry_cost_over_fee_floor"],
                    "would_deny": ["entry_cost_over_fee_floor"],
                },
            },
            {
                "policy_version": "economic-geometry-v1",
                "equity_quote": 1_500.0,
                "initial_margin_quote": None,
                "leverage": None,
                "liquidation_headroom_quote": None,
                "blended_liquidation_headroom_quote": 7.0,
                "baseline": {
                    "lane": "add",
                    "gates": ["add_rung_reward_under_fee_floor"],
                    "would_deny": [],
                },
            },
        ]
        connection.executemany(
            "INSERT INTO risk_decisions(seq, lane, verdict, evaluated_at, geometry_json) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (1, "entry", "allowed", 1_788_800_000.0, json.dumps(geometries[0])),
                (2, "entry", "deny", 1_788_800_100.0, json.dumps(geometries[1])),
                (3, "add", "deny", 1_788_800_200.0, json.dumps(geometries[2])),
                (4, "entry", "deny", 1_788_700_000.0, None),
                (5, "entry", "deny", 1_788_800_300.0, "{"),
                (
                    6,
                    "add",
                    "allowed",
                    1_788_800_400.0,
                    json.dumps({**geometries[2], "policy_version": "economic-geometry-v2"}),
                ),
                (
                    7,
                    "entry",
                    "allowed",
                    1_788_800_500.0,
                    json.dumps(
                        {
                            "policy_version": "economic-geometry-v1",
                            "baseline": {
                                "lane": "add",
                                "gates": ["add_rung_reward_under_fee_floor"],
                                "would_deny": [],
                            },
                        }
                    ),
                ),
            ],
        )
    monkeypatch.setattr(desk_data, "_risk_decisions_db_path", lambda: db)

    portfolio = desk_data.r4_portfolio_payload()
    risk = desk_data.r4_risk_policy_payload()

    assert portfolio["geometry_total_rows"] == 7
    assert portfolio["geometry_rows"] == 4
    assert portfolio["geometry_missing_rows"] == 1
    assert portfolio["geometry_malformed_rows"] == 1
    assert portfolio["geometry_unsupported_version_rows"] == 1
    assert portfolio["geometry_policy_versions"] == [
        {"version": "economic-geometry-v1", "count": 4},
        {"version": "economic-geometry-v2", "count": 1},
    ]
    assert portfolio["geometry_missing_by_lane"] == [{"lane": "entry", "count": 1}]
    assert portfolio["geometry_malformed_by_lane"] == [{"lane": "entry", "count": 1}]
    assert portfolio["margin_distribution"] == {
        "n": 2,
        "missing_n": 2,
        "min": 100.0,
        "p10": 110.0,
        "p50": 150.0,
        "p90": 190.0,
        "max": 200.0,
    }
    assert portfolio["liquidation_headroom_distribution"]["p50"] == 7.5
    assert portfolio["first_geometry_at_kst"].endswith("+09:00")
    assert portfolio["last_geometry_at_kst"].endswith("+09:00")

    assert risk["baseline_total"]["evaluated_n"] == 3
    assert risk["baseline_total"]["old_would_deny_n"] == 2
    assert risk["baseline_total"]["old_deny_new_allowed_n"] == 1
    assert risk["baseline_total"]["old_deny_new_deny_n"] == 1
    assert risk["baseline_total"]["old_no_deny_new_deny_n"] == 1
    assert risk["baseline_total"]["old_no_deny_new_allowed_n"] == 0
    assert risk["baseline_lane_mismatch_rows"] == 1
    assert risk["baseline_missing_by_lane"] == [{"lane": "entry", "count": 1}]
    assert risk["baseline_malformed_by_lane"] == [{"lane": "entry", "count": 1}]
    by_lane = {row["lane"]: row for row in risk["baseline_by_lane"]}
    assert by_lane["entry"]["old_would_deny_n"] == 2
    assert by_lane["entry"]["old_no_deny_new_allowed_n"] == 0
    assert by_lane["add"]["old_no_deny_new_deny_n"] == 1
    assert risk["baseline_would_deny_reasons"] == [
        {"reason": "entry_cost_over_fee_floor", "count": 1},
        {"reason": "reward_to_risk_below_floor", "count": 1},
    ]


def test_r4_geometry_census_without_geometry_column_keeps_all_rows_missing(
    monkeypatch,
    tmp_path,
):
    db = tmp_path / "risk_decisions.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE risk_decisions ("
            "seq INTEGER PRIMARY KEY, lane TEXT NOT NULL, verdict TEXT NOT NULL, "
            "evaluated_at REAL NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO risk_decisions VALUES (?, ?, ?, ?)",
            [
                (1, "entry", "deny", 1_788_700_000.0),
                (2, "add", "no_inputs", 1_788_700_100.0),
            ],
        )
    monkeypatch.setattr(desk_data, "_risk_decisions_db_path", lambda: db)

    portfolio = desk_data.r4_portfolio_payload()
    risk = desk_data.r4_risk_policy_payload()

    assert portfolio["geometry_ledger_available"] is True
    assert portfolio["geometry_total_rows"] == 2
    assert portfolio["geometry_rows"] == 0
    assert portfolio["geometry_missing_rows"] == 2
    assert portfolio["geometry_malformed_rows"] == 0
    assert portfolio["geometry_missing_by_lane"] == [
        {"lane": "entry", "count": 1},
        {"lane": "add", "count": 1},
    ]
    assert risk["baseline_total"]["evaluated_n"] == 0


def test_r4_geometry_census_excludes_rows_not_yet_available(
    monkeypatch,
    tmp_path,
):
    db = tmp_path / "risk_decisions.sqlite3"
    geometry = json.dumps(
        {
            "policy_version": "economic-geometry-v1",
            "equity_quote": 1_000.0,
            "initial_margin_quote": 100.0,
            "baseline": {
                "lane": "entry",
                "gates": ["reward_to_risk_below_floor"],
                "would_deny": ["reward_to_risk_below_floor"],
            },
        }
    )
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE risk_decisions ("
            "seq INTEGER PRIMARY KEY, lane TEXT NOT NULL, verdict TEXT NOT NULL, "
            "evaluated_at REAL NOT NULL, available_at REAL NOT NULL, geometry_json TEXT)"
        )
        connection.executemany(
            "INSERT INTO risk_decisions VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, "entry", "allowed", 1_788_800_000.0, 1_788_800_000.0, geometry),
                (2, "entry", "deny", 1_788_800_100.0, 9_999_999_999.0, geometry),
            ],
        )
    monkeypatch.setattr(desk_data, "_risk_decisions_db_path", lambda: db)

    portfolio = desk_data.r4_portfolio_payload()
    risk = desk_data.r4_risk_policy_payload()

    assert portfolio["geometry_availability_axis"] == "available_at"
    assert portfolio["geometry_ledger_total_rows"] == 2
    assert portfolio["geometry_total_rows"] == 1
    assert portfolio["geometry_future_unavailable_rows"] == 1
    assert portfolio["geometry_rows"] == 1
    assert risk["baseline_ledger_total_rows"] == 2
    assert risk["baseline_future_unavailable_rows"] == 1
    assert risk["baseline_total"]["evaluated_n"] == 1


def test_r4_widgets_keep_produced_census_distinct_from_unproduced_slots(
    monkeypatch,
    tmp_path,
):
    db = tmp_path / "risk_decisions.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE risk_decisions ("
            "seq INTEGER PRIMARY KEY, lane TEXT NOT NULL, verdict TEXT NOT NULL, "
            "evaluated_at REAL NOT NULL, geometry_json TEXT)"
        )
        connection.execute(
            "INSERT INTO risk_decisions VALUES (?, ?, ?, ?, ?)",
            (
                1,
                "entry",
                "allowed",
                1_788_800_000.0,
                json.dumps(
                    {
                        "policy_version": "economic-geometry-v1",
                        "equity_quote": 1_000.0,
                        "initial_margin_quote": 100.0,
                        "leverage": 5.0,
                        "liquidation_headroom_quote": 5.0,
                        "blended_liquidation_headroom_quote": None,
                        "baseline": {
                            "lane": "entry",
                            "gates": ["reward_to_risk_below_floor"],
                            "would_deny": ["reward_to_risk_below_floor"],
                        },
                    }
                ),
            ),
        )
    monkeypatch.setattr(desk_data, "_risk_decisions_db_path", lambda: db)
    rendered = _render_r4_widgets(
        {
            "portfolio": desk_data.r4_portfolio_payload(),
            "sizing": desk_data.r4_sizing_cells_payload(),
            "trials": desk_data.r4_trials_payload(),
            "growth": desk_data.r4_growth_policy_payload(),
            "risk": desk_data.r4_risk_policy_payload(),
        }
    )

    assert "실집계(S03)" in rendered["portfolio"]
    assert "증거금 p50" in rendered["portfolio"] and "100" in rendered["portfolio"]
    assert "평가자산 W p50" in rendered["portfolio"]
    assert "미생산(S15)" in rendered["portfolio"]
    assert "옛 정책 거부" in rendered["learning"]
    assert "신 정책 허용" in rendered["learning"]
    assert "옛 비거부→신 허용" in rendered["learning"]
    assert "옛 비거부→신 거부" in rendered["learning"]
    assert "미생산(S15)" in rendered["learning"]
    assert "미생산(S17)" in rendered["learning"]
    assert "미생산(S14)" in rendered["research"]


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
    for screen in SCREENS:
        assert f'{screen}-strip' in parser.first_hosts[screen]
    css = re.sub(r'\s+', '', shell.split('</style>')[0])
    assert '@media(max-width:800px)' in css
    assert 'overflow-x:auto' in css
    assert '.brief-panel' in css and '.brief-board' in css
    assert 'aria-controls="desk-sidebar"' in shell


def test_routes_keyboard_polling_cards_and_forbidden_copy_contracts():
    bundle = desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    for token in ('brief: loadBrief', 'watch: loadWatch', 'trade: loadTrade', 'btest: loadBtest', 'grow: loadGrow',
                  "event.key === 'Escape'", "window.addEventListener('hashchange', routeFromHash)",
                  'clearPageTimers()', 'document.hidden', 'watchTimer = setInterval(',
                  'renderBriefPanels(', 'restoreFolds(panel)', 'aria-expanded'):
        assert token in bundle
    for host in ('trade-left','trade-right','perf-left','perf-right','grow-right','log-view'):
        assert f'id="{host}"' in bundle
    assert '통과율' not in bundle


@pytest.mark.parametrize("available", [True, False])
def test_trade_keeps_position_availability_distinct_from_admin(contract_server, monkeypatch, available):
    monkeypatch.setattr(_Reader, "v3_account", lambda self, limit: {
        "available": available, "reason": None if available else "fixture ledger failed",
        "account": {}, "open_positions": []})
    payload = json.loads(_get(contract_server, "/api/trade")[0])
    assert payload["available"] is True
    assert payload["positions_available"] is available
    assert payload["positions_reason"] == (None if available else "fixture ledger failed")


@pytest.mark.parametrize("pnl,qty,age", [(12.5, 2.0, 1.5), (-4.5, 0.25, 0), (0, 0, 0), (None, None, None)])
def test_trade_preserves_position_amounts_and_mark_provenance(contract_server, monkeypatch, pnl, qty, age):
    row = {"position_id": "fixture-position", "symbol": "BTCUSDT", "side": "LONG",
           "entry_price": 60000, "mark_price": 60005, "qty": qty,
           "unrealized_pnl_usdt": pnl, "roe_pct": pnl,
           "mark_observed_at": "2026-09-10T01:02:03+00:00" if age is not None else None,
           "mark_age_min": age, "mark_source": '<img src=x onerror="bad()">',
           "unrealized_basis": "reader supplied; no API recalculation", "hold_min": 12,
           "stop_loss": 59900, "take_profit_1": 60200, "leverage": 5}
    monkeypatch.setattr(_Reader, "v3_account", lambda self, limit: {
        "available": True, "account": {}, "open_positions": [row]})
    payload = json.loads(_get(contract_server, "/api/trade")[0])
    assert payload["positions_available"] is True
    assert len(payload["open_positions"]) == 1
    projected = payload["open_positions"][0]
    for field, value in row.items():
        if field != "side":
            assert projected[field] == value, field
    assert projected["direction"] == "LONG"


def test_trade_carries_the_campaign_attribution_reason_to_the_screen(contract_server, monkeypatch):
    """리더가 적은 캠페인 귀속 사유가 ``/api/trade`` 변환을 살아서 통과한다(astra A7d S2).

    ``dashboard/crypto_reader`` 는 ``exposure_legacy_parents_v1`` 을 읽어 "이 부모는 캠페인
    레인 밖" 또는 "그 표를 못 읽었다"를 문장으로 남기는데, 화이트리스트 변환이 그 키를
    떨어뜨리면 화면에는 영원히 데스크 자신의 '기록되지 않았습니다'만 남는다 — 생산자만 있고
    소비자가 없는 §3-O① 그대로다. 뮤테이션: 변환에서 그 키를 지우면 이 테스트가 깨진다.
    """
    reason = "캠페인 원장 이전 부모(legacy_unattributed) — 캠페인 계획·ADD 대상 아님"
    row = {"position_id": "campaign-fixture", "symbol": "BTCUSDT", "side": "LONG",
           "campaign_reason": reason}
    monkeypatch.setattr(_Reader, "v3_account", lambda self, limit: {
        "available": True, "account": {}, "open_positions": [row]})
    projected = json.loads(_get(contract_server, "/api/trade")[0])["open_positions"][0]
    assert projected["campaign_reason"] == reason
    # 사유가 없는 부모는 지어내지 않는다 — 키는 있고 값은 None(빈칸과 미기록을 섞지 않는다).
    monkeypatch.setattr(_Reader, "v3_account", lambda self, limit: {
        "available": True, "account": {},
        "open_positions": [{"position_id": "plain", "symbol": "BTCUSDT"}]})
    plain = json.loads(_get(contract_server, "/api/trade")[0])["open_positions"][0]
    assert "campaign_reason" in plain and plain["campaign_reason"] is None


@pytest.mark.parametrize("kind", ["planned_band", "reserve_only", "single"])
def test_trade_preserves_design_bands_without_replacing_live_protection(contract_server, monkeypatch, kind):
    plan = {"enter1_low": 99, "enter1_high": 101,
            "enter2_low": 95 if kind == "planned_band" else None,
            "enter2_high": 96 if kind == "planned_band" else None,
            "add_plan": {"kind": kind, "note": "saved allocation"},
            "sl": 90, "targets": [{"low": 110, "high": 112}]}
    row = {"position_id": "position-a", "symbol": "BTCUSDT", "plan": plan,
           "plan_source": "saved design", "plan_reason": None, "queue_state": "triggered",
           "stop_loss": 97, "take_profit_1": None, "live_tp_note": "TP cancelled"}
    monkeypatch.setattr(_Reader, "v3_account", lambda self, limit: {
        "available": True, "account": {}, "open_positions": [row]})
    projected = json.loads(_get(contract_server, "/api/trade")[0])["open_positions"][0]
    for key, value in row.items():
        assert projected[key] == value
    assert projected["stop_loss"] != plan["sl"]
    assert projected["take_profit_1"] is None


def test_rejected_route_quotes_projection_and_resolves_explicit_paths(contract_server, monkeypatch, tmp_path):
    from dashboard import crypto_reader, rejected_journal
    calls = []
    learning, risk = tmp_path / "learning.sqlite3", tmp_path / "risk.sqlite3"
    monkeypatch.setattr(crypto_reader, "_v3_learning_db_path", lambda: learning)
    monkeypatch.setattr(crypto_reader, "_v3_risk_decisions_db_path", lambda: risk)
    expected = {"available": True, "rows": [{"root_id": "root", "status": "unmeasured"}]}
    def project(**kwargs):
        calls.append(kwargs)
        return expected
    monkeypatch.setattr(rejected_journal, "rejected_journal", project)
    response = json.loads(_get(contract_server, "/api/rejected")[0])
    assert {key: response[key] for key in expected} == expected
    assert response["desk_evidence"]["state"] == "saved"
    assert response["desk_interpretation"]["state"] == "pending"
    assert calls == [{"learning_path": learning, "risk_path": risk}]
