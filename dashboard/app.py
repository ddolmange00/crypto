"""Read-only crypto dashboard -- a FastAPI app that RENDERS the V3 bot's durable state.

**RETIRED SURFACE (2026-08-17, slice U-i).** The live UI is the desk (:9103,
``scripts/ops/crypto_desk.py``), which imports ``dashboard.crypto_reader`` IN-PROCESS -- so this
web-server shell is no longer part of the running system: ``ctl bot start`` does not start it any
more (``--with-dash`` is an explicit manual opt-in). The file is kept only until the two panels
that still exist nowhere else are migrated to the desk: the LLM trade-review aggregate and the
manage-shadow comparison, both served by ``/api/crypto/analysis`` (stores
``ollama_reviews.sqlite3`` / ``ollama_manage_shadow.sqlite3``, both 0 rows as of 2026-08-17,
producers still scheduled by the desk's LLM cycle). Everything else here is already covered by the
desk: v3_status / v3_account / v3_admin (incl. the recurrence audit) / v3_decisions / logs /
daily_review / chart+markers. ``dashboard/crypto_reader.py`` is NOT retired -- it is the desk's
data layer.

**Data sources (2026-07-21).** The V2 bot's export snapshot (``crypto_dashboard.v2``, produced by
``trade.infra.ops.crypto_dashboard_state``) was deleted by the 2026-07-20 V2 purge, so ``/api/crypto``
now permanently serves the honest offline snapshot. The live planes are the V3 runtime's own durable
sqlite stores, read directly (``mode=ro``) by ``CryptoReader``:

* ``/api/crypto/v3_status``    — kill authority (``authority_versions``), per-lane liveness
  heartbeats, entry-gate telemetry, flow observations, calibration cells.
* ``/api/crypto/v3_account``   — shadow account, open positions, exits, PnL curve.
* ``/api/crypto/v3_decisions`` — manage-decision journal.

``/api/crypto`` is kept only so the archived-panel shells can state *why* they are blank; it must
never be read as a live status source (its ``data_source.available`` is ``False``).

There are NO mutating endpoints. Every route is GET; there is no buy/sell/cancel path, no form,
no POST handler -- a POST to any path returns 405 by construction (read-only is enforced by the
absence of write routes, verified in tests). The app reads NO secrets: it reads local state files
plus Binance **mainnet public** klines (unauthenticated GET) for charts.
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
        """V2 export snapshot (system/pnl/engines/diagnostics/alerts) — **retired source**.

        The producer was purged at the 2026-07-20 cutover, so this always returns the offline
        snapshot with ``data_source.available = False``. Safety-bearing fields inside it are
        ``None`` (미확인), NOT ``False`` — read kill/liveness from ``/api/crypto/v3_status``.
        """
        return JSONResponse(crypto.state())

    @app.get("/api/crypto/v3_status")
    def crypto_v3_status() -> JSONResponse:
        """V3 runtime truth — kill authority · liveness · gate telemetry · observations · calibration.

        Read DIRECTLY from the V3 durable stores (``runtime`` / ``learning`` / ``observations`` /
        ``calibration`` ``.sqlite3``), each opened ``mode=ro`` — the same decoupling contract as
        ``/api/crypto/v3_decisions``. This is the authoritative source for "is the kill switch on"
        and "is the bot still moving", both of which the dead V2 export can no longer answer.

        Fail-soft per section: a missing/corrupt DB yields ``available=False`` + reason for that
        section only. ``kill`` never degrades to "inactive" — unreadable means 미확인.
        """
        return JSONResponse(crypto.v3_status())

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
        """Per-symbol candlestick (Binance **mainnet** public klines) + entry/exit markers.

        venue=paper shadow prices against mainnet public data, so the chart quotes mainnet too
        (single price plane). Unauthenticated GET only — no key, no signing, no order path.
        """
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

    @app.get("/api/crypto/v3_admin")
    def crypto_v3_admin() -> JSONResponse:
        """관리자 패널 — 프로세스 생존·레인 하트비트·kill·**재발 감사**·구현 상태.

        대표님 2026-07-21 요청("관리자 패널 느낌")의 데이터면. 읽기 전용이며 **제어 동작이 없다**
        — start/stop/restart 는 ``scripts/ops/crypto_ctl.py`` 소관이고, 브라우저 GET 하나가 라이브
        봇을 건드릴 수 있는 경로는 만들지 않는다. 프로세스 조회도 ``os.kill(pid, 0)``(존재 확인
        전용)과 ``ps``(조회 전용)뿐이라 봇에 어떤 신호도 가지 않는다.
        """
        return JSONResponse(crypto.v3_admin())

    @app.get("/api/crypto/logs")
    def crypto_logs(
        name: str = "runtime", lines: int = 200,
        level: str = "", q: str = "",
    ) -> JSONResponse:
        """봇/대시보드 로그 tail(읽기 전용).

        ``name`` 은 allowlist 키(``runtime``/``dashboard``)로만 해석되어 경로 순회가 성립하지
        않는다. 파일 전체를 로드하지 않고 **끝에서 고정 바이트 창**만 읽으므로 로그가 커져도
        대시보드 응답이 느려지지 않는다. 크레덴셜 형태 문자열은 마스킹 후 내보낸다.
        """
        return JSONResponse(crypto.logs(name, lines, level or None, q or None))

    @app.get("/api/crypto/daily_review")
    def crypto_daily_review() -> JSONResponse:
        """일일 종합 복기 — 그날(KST) 성적·놓친 것·반복 패턴을 봇 데이터로 집계(표시 전용·읽기 전용).

        대표님 요구("매매 복기를 매일 종합 — 그날 뭐 걸렀는데 놓친 종목·타이밍까지 복기해 다음날
        보완"). 전부 봇이 남긴 값의 인용+산술이며(재판정·훈수 0), 파라미터를 바꾸지 않는다(자동조정은
        학습 루프 소관). 각 축 독립 fail-soft — 한 소스가 없어도 나머지는 살아서 온다.
        """
        return JSONResponse(crypto.daily_review())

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
