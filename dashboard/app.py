"""Read-only crypto dashboard -- a FastAPI app that RENDERS the bot's exported state.

The crypto bot exports one self-describing snapshot (``crypto_dashboard.v2``, produced by
``trade.infra.ops.crypto_dashboard_state``). This app merely reads that JSON via CryptoReader
and paints the three crypto tabs (매매현황 / 핵심 진단 / 자세한 진단). It replaces the old
dependency on the STOCKBOT_V3 dashboard so the crypto bot has its own UI.

There are NO mutating endpoints. Every route is GET; there is no buy/sell/cancel path, no form,
no POST handler -- a POST to any path returns 405 by construction (read-only is enforced by the
absence of write routes, verified in tests). The app reads NO secrets: it only reads the exported
``crypto_dashboard.json`` (data/state files) and fetches public testnet klines for charts.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from config.settings import Settings
from dashboard.crypto_reader import CryptoReader

# Canonical snapshot path (path SSOT = config.settings.Settings.crypto_dashboard_path =
# <PROJECT_ROOT>/data/crypto_dashboard.json). env CRYPTO_DASHBOARD_STATE overrides.
DEFAULT_CRYPTO_STATE = str(Settings.crypto_dashboard_path)
DEFAULT_PORT = 9102  # env CRYPTO_DASHBOARD_PORT overrides (avoid stock dashboard's 9101 clash)
_TEMPLATE = Path(__file__).parent / "templates" / "index.html"


def create_app(crypto_state_path: str | Path = DEFAULT_CRYPTO_STATE) -> FastAPI:
    crypto = CryptoReader(crypto_state_path)
    app = FastAPI(title="CRYPTO BOT Dashboard", docs_url=None, redoc_url=None)

    # localhost only -- the dashboard is an operator-local view, never exposed.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost", "http://127.0.0.1"],
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(_TEMPLATE.read_text(encoding="utf-8"))

    @app.get("/api/crypto")
    def crypto_state() -> JSONResponse:
        """Crypto bot's exported snapshot (system/pnl/engines/diagnostics/alerts)."""
        return JSONResponse(crypto.state())

    @app.get("/api/crypto/alerts")
    def crypto_alerts() -> JSONResponse:
        """Crypto system-health alerts (what needs fixing)."""
        return JSONResponse(crypto.alerts())

    @app.get("/api/crypto/analysis")
    def crypto_analysis() -> JSONResponse:
        """Crypto detailed analysis sub-object (gates/ai/queue/shadow/policy_lab/reviews)."""
        return JSONResponse(crypto.analysis())

    @app.get("/api/crypto/chart")
    def crypto_chart(symbol: str = "BTCUSDT", interval: str = "4h", limit: int = 300) -> JSONResponse:
        """Per-symbol candlestick (live testnet klines) + entry/exit markers."""
        return JSONResponse(crypto.chart(symbol, interval, limit))

    @app.get("/api/crypto/v3_decisions")
    def crypto_v3_decisions(limit: int = 50) -> JSONResponse:
        """V3 manage-decision journal — read DIRECTLY from ``learning.sqlite3`` (read-only).

        NOT a passthrough of the V2 export snapshot (``/api/crypto``). The V3 decision journal is
        the runtime's own durable CONTENT SSOT (``auto_trade.infra.decision_journal``), so the
        dashboard opens it read-only and quotes it verbatim. Wiring V3-journal reads into the V2
        bot export loop would couple two independent planes (V2 export ↔ V3 durable store); the
        direct read keeps them decoupled. Absent file / empty DB → honest "runtime 대기" (never
        raises). Read-only by construction: GET only, ``mode=ro`` sqlite, no write path.
        """
        return JSONResponse(crypto.v3_decisions(limit))

    @app.get("/api/crypto/v3_account")
    def crypto_v3_account(limit: int = 50) -> JSONResponse:
        """V3 paper-shadow 매매현황 — read DIRECTLY from ``runtime.sqlite3`` (effect store, read-only).

        The V2 bot was retired at the 2026-07-20 cutover; its export snapshot (``/api/crypto``) is
        archived. The core trading panels (open positions / exit fills / PnL curve / account KPIs)
        now quote the V3 runtime's durable effect store instead, opened read-only (``mode=ro``,
        GET only, no write path) — decoupled from the V2 export plane exactly like
        ``/api/crypto/v3_decisions``. Absent file / empty store / corrupt → honest fallback.
        """
        return JSONResponse(crypto.v3_account(limit))

    return app


def main() -> None:  # pragma: no cover -- thin uvicorn launcher
    import uvicorn

    # The dashboard reads NO secrets, so it must boot with defaults even when .env is absent.
    # We read only the (non-secret) snapshot path + port from the environment, never load_dotenv.
    crypto_state = os.environ.get("CRYPTO_DASHBOARD_STATE") or DEFAULT_CRYPTO_STATE
    try:
        port = int(os.environ.get("CRYPTO_DASHBOARD_PORT") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    app = create_app(crypto_state)
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":  # pragma: no cover
    main()
