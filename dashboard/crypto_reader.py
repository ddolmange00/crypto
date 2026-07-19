"""Reads the crypto bot's exported ``crypto_dashboard.v2`` snapshot -- read-only.

This is the crypto bot's OWN dashboard (it produces the snapshot in-repo via
``trade.infra.ops.crypto_dashboard_state``). This reader merely reads that single
self-describing JSON (``crypto_dashboard.v2``) and never touches order/matching/bot logic.
Decoupled by a versioned contract; this reader hardcodes no data.

Absent / corrupt / wrong-schema -> an honest offline state (never raises, never fabricates).
Path comes from the caller (env ``CRYPTO_DASHBOARD_STATE``); this file hardcodes nothing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

# 캔들·포지션 PnL 소스 단일화: mainnet base 는 fetcher SSOT 재사용(URL 하드코딩 이원화 금지).
from trade.infra.ops.crypto_dashboard_fetch import _MAINNET_TICKER_BASE

CRYPTO_DASHBOARD_SCHEMA = "crypto_dashboard.v2"
_VALID_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")


def _read_json_or_none(path: str | Path) -> Any:
    """Read+parse a JSON file. Missing/unreadable/corrupt -> None (never raises).

    Inlined local helper (crypto repo has no ``trade.shared.utils.atomic_json``); the
    caller treats None as "offline" so missing and corrupt both fall back honestly.
    """
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def _fetch_mainnet_klines(symbol: str, interval: str, limit: int) -> list[dict[str, Any]]:
    """Binance futures **mainnet** public klines (no auth) — V3 venue=paper 섀도우 @ mainnet.

    캔들 소스를 포지션 PnL(mainnet lastPrice)과 단일화(이원화 제거) — mainnet base 는 fetcher SSOT
    ``crypto_dashboard_fetch._MAINNET_TICKER_BASE`` 재사용(하드코딩 URL 이원화 금지).
    symbol/interval/limit are sanitized by the caller; host is fixed → no SSRF surface.
    Returns Lightweight-Charts-shaped rows (time in seconds, ascending). [] on any failure.
    """
    url = (
        f"{_MAINNET_TICKER_BASE}/fapi/v1/klines"
        f"?symbol={symbol}&interval={interval}&limit={limit}"
    )
    try:
        with urlopen(url, timeout=6) as resp:  # fixed host, sanitized query
            raw = json.loads(resp.read().decode("utf-8"))
    except (URLError, HTTPError, TimeoutError, OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for k in raw:
        try:
            out.append({
                "time": int(k[0]) // 1000,
                "open": float(k[1]), "high": float(k[2]),
                "low": float(k[3]), "close": float(k[4]),
            })
        except (IndexError, TypeError, ValueError):
            continue
    return out


def _offline_status() -> dict[str, Any]:
    return {
        "today_usdt": 0.0,
        "total_usdt": 0.0,
        "starting_balance": None,
        "current_balance": None,
        "balance_source": None,
        "total_trade_count": 0,
        "win_trade_count": 0,
        "win_rate": None,
        "daily": [],
        "entry_algorithms": [],
        "entry_algorithm_meta": {
            "implemented_count": 0,
            "active_count": 0,
            "observed_count": 0,
            "presets": [],
            "performance_basis": None,
        },
        "recent_trades": [],
        "open_positions": [],
    }


def _offline_system() -> dict[str, Any]:
    return {
        "loop_running": False,
        "pid": None,
        "cpu_pct": None,
        "etime": None,
        "state_age_min": None,
        "kill_switch_active": False,
        "kill_switch_reason": None,
        "kill_switch_mode": None,
        "trading_mode": "unknown",
        "active_preset": "unknown",
        "updated_at_utc": None,
        # UI focus board fallback (matches Settings.symbols default)
        "focus_symbols": [
            "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT",
        ],
    }


def _default_focus() -> list[str]:
    return [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT",
    ]


def _data_dir_from_state_path(state_path: Path) -> Path:
    """crypto_dashboard.json 은 보통 data/ 아래 — parent = data 루트."""
    p = Path(state_path)
    # .../data/crypto_dashboard.json → data
    if p.parent.name == "data" or (p.parent / "observe").is_dir():
        return p.parent
    # fallback project data/
    try:
        from config.settings import PROJECT_ROOT
        return Path(PROJECT_ROOT) / "data"
    except Exception:  # noqa: BLE001
        return Path("data")


def _enrich_observe_panel_bases(
    observe_panel: dict[str, Any] | None,
    data_dir: Path,
) -> dict[str, Any]:
    """디스크 HTF 베이스 캐시를 카드에 합성 — export 시각과 무관하게 최신 베이스 표시.

    집중관찰 본체 = base · 유력 전략 = strategy_overlay(기존 엔진 필드).
    """
    focus = list(_default_focus())
    op: dict[str, Any]
    if isinstance(observe_panel, dict):
        op = dict(observe_panel)
        fs = op.get("focus_symbols")
        if isinstance(fs, list) and fs:
            focus = [str(s).upper() for s in fs if str(s).strip()]
    else:
        op = {
            "n": 0,
            "scenario": {},
            "scenario_pct": {},
            "eqs_grade": {},
            "eqs_good_count": 0,
            "liq_trap_in_path_rate": None,
            "mss_aligned_rate": None,
            "focus_symbols": focus,
            "by_symbol": [],
            "by_symbol_extra": [],
            "note": "",
        }

    bases: dict[str, dict[str, Any]] = {}
    try:
        from trade.observe.analysis.symbol_base_context import load_all_bases
        bases = load_all_bases(focus, data_dir)
    except Exception:  # noqa: BLE001 — reader fail-soft
        bases = {}

    by_map: dict[str, dict[str, Any]] = {}
    for card in op.get("by_symbol") or []:
        if not isinstance(card, dict):
            continue
        sym = str(card.get("symbol") or "").upper()
        if sym:
            by_map[sym] = dict(card)

    ordered: list[dict[str, Any]] = []
    for sym in focus:
        card = by_map.get(sym) or {
            "symbol": sym,
            "empty_slot": True,
            "status": "스캔 대기",
            "action": "WATCH",
            "thesis": [],
            "reason": [],
        }
        base = bases.get(sym)
        if base:
            card["base"] = base
            card["empty_slot"] = False
            if card.get("current") is None and base.get("mark_price"):
                card["current"] = base.get("mark_price")
            if card.get("major_support") is None:
                card["major_support"] = base.get("strong_support")
            if card.get("major_resistance") is None:
                card["major_resistance"] = base.get("strong_resistance")
            if not card.get("vpvr") and base.get("vpvr"):
                card["vpvr"] = base.get("vpvr")
        elif "base" not in card:
            card["base"] = None
        # strategy overlay always derived for UI
        card["strategy_overlay"] = {
            "engine": card.get("engine") or card.get("source_engine"),
            "side": card.get("side"),
            "trade_style": card.get("trade_style"),
            "status": card.get("status"),
            "action": card.get("action"),
            "route_type": card.get("route_type") or card.get("scenario_type"),
            "enter1": card.get("enter1"),
            "sl": card.get("sl"),
            "tp1": card.get("tp1"),
            "tp2": card.get("tp2"),
            "plan_brief": card.get("plan_brief"),
            "plan_source": card.get("plan_source"),
            "has_signal": bool(
                card.get("engine") or card.get("enter1") or card.get("from_open_position")
            ),
            "has_plan": bool(
                card.get("enter1") is not None and card.get("sl") is not None
            ),
        }
        ordered.append(card)

    op["focus_symbols"] = focus
    op["by_symbol"] = ordered
    note = str(op.get("note") or "")
    if "HTF 베이스" not in note:
        op["note"] = (
            (note + " · " if note else "")
            + "집중관찰=HTF 베이스(디스크 캐시 합성)+유력전략 오버레이"
        )
    return op


def _offline_observe_panel(data_dir: Path | None = None) -> dict[str, Any]:
    focus = _default_focus()
    dd = data_dir if data_dir is not None else Path("data")
    raw = {
        "n": 0,
        "scenario": {},
        "scenario_pct": {},
        "eqs_grade": {},
        "eqs_good_count": 0,
        "liq_trap_in_path_rate": None,
        "mss_aligned_rate": None,
        "focus_symbols": focus,
        "by_symbol": [
            {
                "symbol": s,
                "empty_slot": True,
                "status": "스캔 대기",
                "action": "WATCH",
                "thesis": ["offline — export 대기"],
                "reason": [],
            }
            for s in focus
        ],
        "by_symbol_extra": [],
        "note": "crypto export offline",
    }
    return _enrich_observe_panel_bases(raw, dd)


def _offline_diagnostics() -> dict[str, Any]:
    return {
        "block_counts": {},
        "top_block_reasons": [],
        "shadow_block_by_source": {},
        "ghosted_pnl_pct": None,
        "ghosted_count": 0,
        "rs_leaders": [],
        "mtf_skip_reasons": {},
        "regime_by_symbol": {},
    }


def _offline_analysis() -> dict[str, Any]:
    return {
        "gates": {
            "counts": [],
            "recent": [],
            "top_reasons": [],
            "top_symbols": [],
            "by_tier": [],
            "total_blocks": 0,
        },
        "ai": {
            "by_action": [],
            "recent": [],
            "dry_run": {},
            "success": {},
            "fallback": {},
            "by_tier": [],
            "total": 0,
        },
        "queue": {"recent": [], "status_counts": [], "pending_count": 0},
        "shadow": {
            "recent": [],
            "total": 0,
            "open": 0,
            "closed": 0,
            "win_rate": None,
            "avg_pnl_pct": None,
            "by_source": [],
            "by_tier": [],
        },
        "policy_lab": {
            "candidates": [],
            "keep_blocks": [],
            "criteria": {},
            "next_actions": [],
        },
        "reviews": {"reviews": [], "signal_aggregate": []},
    }


def _offline_state(reason: str, data_dir: Path | None = None) -> dict[str, Any]:
    """Honest offline crypto snapshot — bot export 없음. HTF 베이스 디스크는 합성 가능."""
    dd = data_dir if data_dir is not None else Path("data")
    return {
        "schema_version": CRYPTO_DASHBOARD_SCHEMA,
        "generated_at_utc": None,
        "status": _offline_status(),
        "system": _offline_system(),
        "pnl": {
            "today_usdt": 0.0,
            "total_usdt": 0.0,
            "total_closed": 0,
            "win_rate": None,
            "avg_r": None,
            "avg_r_basis": None,
        },
        "engines": [],
        "diagnostics": _offline_diagnostics(),
        "alerts": [
            {"severity": "warning", "code": "crypto_offline", "message": reason},
        ],
        "analysis": _offline_analysis(),
        "chart_markers": {},
        "observe_panel": _offline_observe_panel(dd),
        "review_queue": [],
        # P0 운영 상황판 — 오프라인 honest-blank(봇 export 없음).
        "session": {
            "session": None, "entry_permission": None, "liquidity_score": None,
            "reason": None, "kst_hour": None, "size_multiplier": None,
            "has_fomc_today": None, "has_econ_release": None,
            "blank_reason": "봇 export 없음", "error": None,
        },
        "guards_state": {
            "duplicate": None, "correlation": None, "concurrent": None,
            "margin": None, "approx": True,
            "blank_reason": "봇 export 없음", "error": None,
        },
        "daily_bias": {
            "verdict": None, "confidence": None, "score": None, "reasons": [],
            "caution_windows": [], "generated_at": None, "components": {},
            "blank_reason": "봇 export 없음", "error": None,
        },
        "news": {
            "items": [], "generated_at_utc": None,
            "blank_reason": "봇 export 없음", "error": None,
        },
        "freq_kill": {
            "recent": None, "threshold": None, "window_min": None,
            "blank_reason": "봇 export 없음", "error": None,
        },
        "market_brief": {
            "us_indices": None, "macro_events": [], "earnings_events": [],
            "social_events": [], "upcoming": [], "generated_at_utc": None,
            "blank_reason": "봇 export 없음", "error": None,
        },
        "desk_brief": {
            "market_thesis": None, "us_impact_on_crypto": None, "event_watch": None,
            "news_notes": [], "caveats": None, "model": None, "generated_at_utc": None,
            "blank_reason": "봇 export 없음", "error": None,
        },
    }


class CryptoReader:
    """Reads the crypto export JSON; offline fallback on any failure."""

    def __init__(self, state_path: str | Path) -> None:
        self._path = Path(state_path)
        self._data_dir = _data_dir_from_state_path(self._path)

    def state(self) -> dict[str, Any]:
        try:
            raw = _read_json_or_none(self._path)
        except (json.JSONDecodeError, OSError):
            return _offline_state("export 파일 손상", self._data_dir)
        if raw is None:
            return _offline_state(
                "export 파일 없음 — 크립토 봇 export 미실행/경로 확인",
                self._data_dir,
            )
        if raw.get("schema_version") != CRYPTO_DASHBOARD_SCHEMA:
            return _offline_state(
                f"스키마 불일치: {raw.get('schema_version')}",
                self._data_dir,
            )
        # HTF 베이스 디스크 합성 (export 시점 무관 · 집중관찰 본체)
        out = dict(raw)
        op = out.get("observe_panel")
        out["observe_panel"] = _enrich_observe_panel_bases(
            op if isinstance(op, dict) else None,
            self._data_dir,
        )
        sys = out.get("system")
        if isinstance(sys, dict):
            sys = dict(sys)
            if not sys.get("focus_symbols"):
                sys["focus_symbols"] = list(
                    out["observe_panel"].get("focus_symbols") or _default_focus()
                )
            out["system"] = sys
        return out

    def alerts(self) -> list[dict[str, Any]]:
        st = self.state()
        alerts = st.get("alerts")
        return alerts if isinstance(alerts, list) else []

    def analysis(self) -> dict[str, Any]:
        st = self.state()
        analysis = st.get("analysis")
        return analysis if isinstance(analysis, dict) else _offline_analysis()

    def chart(self, symbol: str, interval: str, limit: int) -> dict[str, Any]:
        """Candles (live mainnet klines) + entry/exit markers (from the snapshot).

        캔들 소스 = mainnet(포지션 PnL 좌표와 단일화) — 헤더 라벨 'paper(메인넷 가격)' 정합.
        """
        sym = re.sub(r"[^A-Z0-9]", "", str(symbol or "").upper())[:20] or "BTCUSDT"
        iv = interval if interval in _VALID_INTERVALS else "4h"
        try:
            lim = max(50, min(int(limit or 300), 1000))
        except (TypeError, ValueError):
            lim = 300
        candles = _fetch_mainnet_klines(sym, iv, lim)
        cm = self.state().get("chart_markers")
        cm = cm if isinstance(cm, dict) else {}
        markers = cm.get(sym, [])
        return {
            "symbol": sym,
            "interval": iv,
            "candles": candles,
            "markers": markers if isinstance(markers, list) else [],
            "symbols": sorted(cm.keys()),
            "source": "mainnet" if candles else "unavailable",
        }
