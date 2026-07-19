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
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

# Binance USDⓈ-M futures **mainnet** public base (klines/ticker — 무인증). 2026-07-20 인라인:
# V2 cutover 로 은퇴하는 ``trade/`` 트리 의존을 끊기 위해 상수를 대시보드 자체 보유(단일 리터럴).
_MAINNET_TICKER_BASE = "https://fapi.binance.com"

CRYPTO_DASHBOARD_SCHEMA = "crypto_dashboard.v2"
_VALID_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")

# ── V3 결정 저널 직독 (learning.sqlite3 · read-only) ─────────────────────────
# V3 runtime 은 elected manage 결정을 durable append-only 저널에 기록한다
# (``auto_trade.infra.decision_journal.SqliteDecisionJournal`` → ``manage_decisions`` 테이블).
# 그 저널이 판정의 CONTENT SSOT 이므로, 대시보드는 봇 export(crypto_dashboard.v2)를 **경유하지 않고**
# 이 DB 를 read-only 로 직접 열어 원문을 인용한다(§C 계약: "V3 판정 레코드를 그대로 노출, 읽기만").
#
# 왜 직독인가(V2 export 루프에 넣지 않는 이유): V2 봇 export 는 V2 원장 파일을 읽어
# crypto_dashboard.v2 를 만드는 별개 plane 이다. 거기에 V3 learning.sqlite3 읽기를 넣으면 V2 봇의
# 스냅샷 생산이 V3 runtime 의 durable store 에 의존하게 되어 V2↔V3 가 결합된다. reader 직독은 두
# plane 을 분리한 채 유지한다. auto_trade 를 import 하지도 않는다(대시보드는 프로젝트 루트 경로에서
# 돌고 ``00_auto_trade/src`` 는 PYTHONPATH 에 없음 — record_json 을 stdlib 로만 파싱).
_V3_DECISIONS_TABLE = "manage_decisions"
_V3_CONNECT_TIMEOUT = 0.5


def _v3_learning_db_path() -> Path:
    """V3 결정 저널 DB 경로 — V3 runtime 과 동일한 경로 규칙으로 해석한다.

    규칙 = ``<data_dir>/learning.sqlite3``. data_dir 기본값은
    ``data/auto_trade_runtime`` (``auto_trade.app.__main__._DEFAULT_DATA_DIR``), 파일명은
    ``auto_trade.app.bootstrap._LEARNING_DB_FILENAME`` = ``learning.sqlite3``. 프로젝트 루트는
    V2 대시보드 경로 SSOT(``config.settings.PROJECT_ROOT``)와 동일 기준.
    env ``CRYPTO_V3_LEARNING_DB`` 로 절대경로 override(테스트·비표준 배치용).
    """
    env = os.environ.get("CRYPTO_V3_LEARNING_DB")
    if env:
        return Path(env)
    try:
        from config.settings import PROJECT_ROOT
        root = Path(PROJECT_ROOT)
    except Exception:  # noqa: BLE001 — settings 부재여도 상대 폴백
        root = Path(".")
    return root / "data" / "auto_trade_runtime" / "learning.sqlite3"


def _v3_decision_view(rec: dict[str, Any]) -> dict[str, Any]:
    """One ``ManageDecisionRecord`` (parsed ``record_json``) → flat display dict (원문 인용).

    필드는 저널 스키마(``auto_trade.manage.journal.ManageDecisionRecord``)를 그대로 옮긴다 —
    재계산·재판정 없음(봇 사고의 거울). 알 수 없는/누락 필드는 ``.get`` 으로 None.
    """
    return {
        "ts": rec.get("observed_at"),
        "position_id": rec.get("position_id"),
        "frame_id": rec.get("frame_id"),
        "position_version": rec.get("position_version"),
        "situation": rec.get("situation"),
        "action": rec.get("action"),
        "route": rec.get("route"),
        "reason": rec.get("reason"),
        "suppressed": list(rec.get("suppressed_situations") or []),
        "favorable_r": rec.get("favorable_r"),
        "max_favorable_r": rec.get("max_favorable_r"),
        "directive_action": rec.get("directive_action"),
        "directive_close_position": rec.get("directive_close_position"),
        "directive_stop_price": rec.get("directive_stop_price"),
        "directive_full_close": rec.get("directive_full_close"),
        "add_planned_leg_id": rec.get("add_planned_leg_id"),
        "add_band_low": rec.get("add_band_low"),
        "add_band_high": rec.get("add_band_high"),
    }


def _read_v3_decisions(
    db_path: Path, limit: int,
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Read the latest N manage decisions from learning.sqlite3 (read-only, fail-soft).

    Returns ``(ok, decisions, err)`` — ``ok`` True only when the DB opened AND the query ran; a
    connect/query error (corrupt / locked / missing table) → ``(False, [], msg)`` (never raises).
    ``decisions`` are newest-first (durable ``seq`` desc). Caller pre-checks file existence, so a
    missing file is reported as "runtime 대기" separately rather than as a read error here.
    """
    try:
        lim = max(1, min(int(limit or 50), 500))
    except (TypeError, ValueError):
        lim = 50
    # mode=ro: 절대 쓰지 않음(파일 잠금·WAL 미변경). as_uri() 로 경로 percent-encode(공백·특수문자 안전).
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return False, [], str(exc)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT record_json FROM {_V3_DECISIONS_TABLE} "
            "ORDER BY seq DESC, decision_id DESC LIMIT ?",
            (lim,),
        ).fetchall()
    except sqlite3.Error as exc:
        return False, [], str(exc)
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            rec = json.loads(row["record_json"])
        except (json.JSONDecodeError, TypeError, IndexError, KeyError):
            continue  # 손상 행은 건너뜀(표시 레이어 — 저널 무결 판정은 V3 소관)
        if isinstance(rec, dict):
            out.append(_v3_decision_view(rec))
    return True, out, None


# ── V3 shadow account 직독 (runtime.sqlite3 · effect store · read-only) ──────
# V3 runtime 은 paper-shadow 체결 진실을 effect store(runtime.sqlite3)에 durable 하게 적재한다
# (``auto_trade.infra.effect_store``). 대시보드는 이 store 를 mode=ro 로 직접 열어 V3 매매현황
# (열린 포지션·청산 내역·PnL 커브·계정 요약)을 인용한다 — V2 export(crypto_dashboard.v2)를 경유하지
# 않는다(v3_decisions 와 동일 계약: V2↔V3 plane 분리, auto_trade import 없음, 원문 인용·재판정 0).
# 스키마 SSOT = effect_store.py 를 **읽어서** 확정한 테이블/컬럼(추정 0):
#   * shadow_account_state       — seed_equity / cash_balance / realized_pnl / fees_paid / utc_day
#   * shadow_account_positions   — position_id / symbol / side / quantity / average_entry_price
#   * shadow_account_fills        — action / side / quantity / price / realized_pnl / net_pnl / net_r
#   * execution_order_facts + effect_outbox + execution_projections
#                                — 활성 CONTRACT_PRICE 보호 스탑/TP · leverage · style · strategy_id
_V3_RUNTIME_DB_FILENAME = "runtime.sqlite3"
# V2 봇 종료·V3 직독 전환일(대표님 지시 2026-07-20). PnL 커브의 V2|V3 경계 마커 기준일.
_V2_V3_CUTOVER_DATE = "2026-07-20"
# effect store enum 문자열 값 — auto_trade.execute.models(OrderAction/OrderKind/WorkingType) 및
# auto_trade.execute.lifecycle(ExecutionStatus)에서 직접 확인해 리터럴 고정(stdlib 직독이라 import 불가).
_OA_ENTRY, _OA_ADD, _OA_REDUCE, _OA_PROTECT = "entry", "add", "reduce", "protect"
_OK_STOP, _OK_TP = "stop_market", "take_profit_market"
_WT_CONTRACT = "CONTRACT_PRICE"
_ES_NEW, _ES_PARTIAL = "new", "partially_filled"


def _v3_runtime_db_path() -> Path:
    """V3 effect store DB 경로 — runtime 과 동일 규칙(``<data_dir>/runtime.sqlite3``).

    data_dir 기본값 = ``data/auto_trade_runtime`` (``auto_trade.app.__main__._DEFAULT_DATA_DIR``).
    env ``CRYPTO_V3_RUNTIME_DB`` 로 절대경로 override(테스트·비표준 배치용, v3_decisions 와 대칭).
    """
    env = os.environ.get("CRYPTO_V3_RUNTIME_DB")
    if env:
        return Path(env)
    try:
        from config.settings import PROJECT_ROOT
        root = Path(PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        root = Path(".")
    return root / "data" / "auto_trade_runtime" / _V3_RUNTIME_DB_FILENAME


def _pos_id(scenario_id: Any, leg_id: Any, symbol: Any, side: Any) -> str:
    """effect_store 의 position_id 규칙 = ``scenario:leg:symbol:side`` (effect_store.py:1922-1924)."""
    return f"{scenario_id}:{leg_id}:{symbol}:{side}"


def _symbol_from_pos(position_id: str) -> str:
    """position_id(``scenario:leg:SYMBOL:side``)에서 심볼 추출 — fills 에 symbol 컬럼이 없어 파생."""
    parts = str(position_id or "").split(":")
    return parts[-2] if len(parts) >= 2 else ""


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _minutes_since(observed_at: Any, now: datetime) -> float | None:
    dt = _parse_ts(observed_at)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return round((now - dt).total_seconds() / 60.0, 1)


def _minutes_between(start: Any, end: Any) -> float | None:
    a, b = _parse_ts(start), _parse_ts(end)
    if a is None or b is None:
        return None
    if a.tzinfo is None:
        a = a.replace(tzinfo=timezone.utc)
    if b.tzinfo is None:
        b = b.replace(tzinfo=timezone.utc)
    return round((b - a).total_seconds() / 60.0, 1)


def _load_v2_perf_daily(db_path: Path) -> list[dict[str, Any]]:
    """보존된 V2 성과 히스토리의 일별 곡선(``<data_dir>/v2_perf_history.json``)을 읽는다.

    V2 데이터는 cutover(2026-07-20)로 삭제됐으나, 성과 곡선 연속성을 위해 일별 요약만 이 파일로
    보존한다(대표님 지시). 파일 부재/손상 → ``[]``(graceful: V3 단독 곡선). read-only.
    """
    p = Path(db_path).parent / "v2_perf_history.json"
    raw = _read_json_or_none(p)
    if not isinstance(raw, dict):
        return []
    daily = raw.get("daily")
    return [d for d in daily if isinstance(d, dict)] if isinstance(daily, list) else []


def _read_v3_account(
    db_path: Path, limit: int,
) -> tuple[bool, dict[str, Any], str | None]:
    """Read the V3 paper-shadow account view from runtime.sqlite3 (read-only, fail-soft).

    Returns ``(ok, data, err)``. ``ok`` is True only when the DB opened AND all queries ran;
    a connect/query error (corrupt / locked / missing table) → ``(False, {}, msg)`` (never raises).
    Everything here is a verbatim quote of durable facts + read-only arithmetic (daily net_pnl
    sum, win_rate) — no re-judgment (봇 사고의 거울). mode=ro leaves the DB byte-identical.
    """
    try:
        lim = max(1, min(int(limit or 50), 500))
    except (TypeError, ValueError):
        lim = 50
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return False, {}, str(exc)
    now = datetime.now(timezone.utc)
    try:
        conn.row_factory = sqlite3.Row
        state_row = conn.execute(
            "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()

        # per-position meta = the ENTRY order's leverage/style/strategy (position-level facts).
        meta: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
            "SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side, "
            "f.leverage, f.style, f.strategy_id "
            "FROM execution_order_facts f "
            "JOIN effect_outbox o ON o.client_order_id = f.client_order_id "
            "WHERE o.action = ?",
            (_OA_ENTRY,),
        ):
            meta[_pos_id(r["scenario_id"], r["leg_id"], r["symbol"], r["position_side"])] = {
                "leverage": r["leverage"],
                "trade_style": r["style"],
                "signal_engine": r["strategy_id"],
            }

        # active CONTRACT_PRICE protective legs → live stop / take-profit per open position
        # (mirrors effect_store.read_open_protective_positions join, without auto_trade import).
        prot: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
            "SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side, "
            "f.order_kind, f.stop_price, f.take_profit_price "
            "FROM execution_order_facts f "
            "JOIN effect_outbox o ON o.client_order_id = f.client_order_id "
            "JOIN execution_projections p ON p.client_order_id = f.client_order_id "
            "WHERE o.action = ? AND f.working_type = ? AND p.status IN (?, ?)",
            (_OA_PROTECT, _WT_CONTRACT, _ES_NEW, _ES_PARTIAL),
        ):
            pid = _pos_id(r["scenario_id"], r["leg_id"], r["symbol"], r["position_side"])
            d = prot.setdefault(pid, {"stop_loss": None, "take_profit_1": None})
            if r["order_kind"] == _OK_STOP and r["stop_price"] is not None:
                d["stop_loss"] = r["stop_price"]
            elif r["order_kind"] == _OK_TP and r["take_profit_price"] is not None:
                d["take_profit_1"] = r["take_profit_price"]
            # some brackets carry both prices on one leg → fill whatever is still empty
            if d["stop_loss"] is None and r["stop_price"] is not None:
                d["stop_loss"] = r["stop_price"]
            if d["take_profit_1"] is None and r["take_profit_price"] is not None:
                d["take_profit_1"] = r["take_profit_price"]

        # entry/add fills → opening price + time per position (for hold time + exit entry_price)
        entry_by_pos: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
            "SELECT position_id, price, observed_at FROM shadow_account_fills "
            "WHERE action IN (?, ?) ORDER BY observed_at",
            (_OA_ENTRY, _OA_ADD),
        ):
            entry_by_pos.setdefault(
                r["position_id"], {"price": r["price"], "observed_at": r["observed_at"]}
            )

        # open positions (the live position rows are the SSOT for "open")
        opens: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM shadow_account_positions"):
            pid = r["position_id"]
            m = meta.get(pid, {})
            pr = prot.get(pid, {})
            e = entry_by_pos.get(pid, {})
            opens.append({
                "position_id": pid,
                "symbol": r["symbol"],
                "side": r["side"],
                "direction": str(r["side"] or "").upper(),
                "qty": r["quantity"],
                "entry_price": r["average_entry_price"],
                "position_version": r["position_version"],
                "peak_favorable_price": r["peak_favorable_price"],
                "stop_loss": pr.get("stop_loss"),
                "take_profit_1": pr.get("take_profit_1"),
                "take_profit_2": None,
                "leverage": m.get("leverage"),
                "trade_style": m.get("trade_style"),
                "signal_engine": m.get("signal_engine"),
                "hold_min": _minutes_since(e.get("observed_at"), now),
                # live mark/uPnL/ROE are not in the durable store — honest None (UI shows "—").
                "mark_price": None,
                "unrealized_pnl_usdt": None,
                "roe_pct": None,
            })

        # exits = closing fills (reduce/protect) newest-first. Opening fills (entry/add) realize
        # nothing, so excluding them isolates the 청산 내역.
        exits: list[dict[str, Any]] = []
        for r in conn.execute(
            "SELECT * FROM shadow_account_fills WHERE action NOT IN (?, ?) "
            "ORDER BY observed_at DESC LIMIT ?",
            (_OA_ENTRY, _OA_ADD, lim),
        ):
            pid = r["position_id"]
            m = meta.get(pid, {})
            e = entry_by_pos.get(pid, {})
            exits.append({
                "ts": r["observed_at"],
                "symbol": _symbol_from_pos(pid),
                "side": r["side"],
                "direction": str(r["side"] or "").upper(),
                "qty": r["quantity"],
                "entry_price": e.get("price"),
                "exit_price": r["price"],
                "pnl": r["realized_pnl"],
                "net_pnl": r["net_pnl"],
                "net_r": r["net_r"],
                "r_multiple": r["net_r"],
                "fee_quote": r["fee_quote"],
                "leverage": m.get("leverage"),
                "trade_style": m.get("trade_style"),
                "signal_engine": m.get("signal_engine"),
                "close_type": r["action"],
                "exit_reason": r["action"],
                "hold_min": _minutes_between(e.get("observed_at"), r["observed_at"]),
                "position_id": pid,
            })

        # all closing fills chronological → daily curve + summary (read-only arithmetic)
        closes = conn.execute(
            "SELECT observed_at, net_pnl, net_r FROM shadow_account_fills "
            "WHERE action NOT IN (?, ?) ORDER BY observed_at",
            (_OA_ENTRY, _OA_ADD),
        ).fetchall()
    except sqlite3.Error as exc:
        return False, {}, str(exc)
    finally:
        conn.close()

    daily_map: dict[str, list[float]] = {}  # date -> [net_pnl_sum, count]
    total_closed = 0
    win = 0
    r_vals: list[float] = []
    today = now.strftime("%Y-%m-%d")
    today_realized = 0.0
    for r in closes:
        day = str(r["observed_at"] or "")[:10]
        np_ = r["net_pnl"]
        total_closed += 1
        if np_ is not None and np_ > 0:
            win += 1
        if r["net_r"] is not None:
            r_vals.append(float(r["net_r"]))
        pnl = float(np_) if np_ is not None else 0.0
        bucket = daily_map.setdefault(day, [0.0, 0])
        bucket[0] += pnl
        bucket[1] += 1
        if day == today:
            today_realized += pnl

    daily: list[dict[str, Any]] = []
    cum = 0.0
    for day in sorted(daily_map):
        cum += daily_map[day][0]
        daily.append({
            "date": day,
            "pnl": round(daily_map[day][0], 6),
            "cumulative": round(cum, 6),
            "count": int(daily_map[day][1]),
        })
    total_realized_net = round(cum, 6)
    win_rate = (100.0 * win / total_closed) if total_closed else None
    avg_r = (sum(r_vals) / len(r_vals)) if r_vals else None

    # ── V2 성과 이음(대표님 2026-07-20): 보존된 V2 일별 곡선을 V3 앞에 prepend 해 누적곡선을
    # 연속 표시(성과 변화 시각화). KPI/summary 는 V3 만(현 시스템 성과) — 곡선만 전체 히스토리.
    # 파일 없으면 V3 단독(graceful). V3 누적은 V2 끝점에서 이어가도록 오프셋.
    v3_start_date = daily[0]["date"] if daily else None
    v2_daily = _load_v2_perf_daily(db_path)
    if v2_daily:
        v2_last_cum = float(v2_daily[-1].get("cumulative") or 0.0)
        for _d in daily:
            _d["cumulative"] = round(float(_d.get("cumulative") or 0.0) + v2_last_cum, 6)
            _d["segment"] = "v3"
        for _d in v2_daily:
            _d["segment"] = "v2"
        daily = v2_daily + daily

    account: dict[str, Any] = {}
    if state_row is not None:
        account = {
            "seed": state_row["seed_equity"],
            "balance": state_row["cash_balance"],
            "realized_pnl_gross": state_row["realized_pnl"],
            "fees_paid": state_row["fees_paid"],
            "total_realized_net": total_realized_net,
            "today_realized": round(today_realized, 6),
            "utc_day": state_row["utc_day"],
        }

    data = {
        "account": account,
        "open_positions": opens,
        "exits": exits,
        "daily": daily,
        "summary": {
            "total_closed": total_closed,
            "win_count": win,
            "win_rate": win_rate,
            "avg_r": avg_r,
            "total_realized_net": total_realized_net,
            "today_realized": round(today_realized, 6),
        },
        "curve_meta": {
            "boundary": "v2_v3",
            "cutover_date": _V2_V3_CUTOVER_DATE,
            "v3_start_date": v3_start_date,
            "v2_stitched": bool(v2_daily),
            "note": (
                f"V2({v2_daily[0]['date']}~) + V3 누적 실현손익 연속 · {_V2_V3_CUTOVER_DATE} cutover 경계"
                if v2_daily else "V3 실현손익(누적)"
            ),
        },
    }
    return True, data, None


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
                "V2 export 없음 — V2 봇 종료(2026-07-20 cutover) 후 아카이브 상태. "
                "핵심 매매 패널(열린 포지션·청산·PnL)은 V3 effect store 직독으로 표시됩니다.",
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

    def v3_decisions(self, limit: int = 50) -> dict[str, Any]:
        """V3 manage-decision journal (learning.sqlite3) — read-only direct read.

        봇 export(crypto_dashboard.v2)를 경유하지 않고 V3 runtime 의 durable 저널을 직접 연다
        (모듈 상단 주석 참조 — V2↔V3 결합 회피). 파일 부재/빈 DB/손상은 모두 정직하게 표시하고
        절대 raise 하지 않는다:

          * 파일 부재 → ``available=False`` + "V3 runtime 대기"(runtime 기동 승인 대기 상태와 정합).
          * 파일 존재·읽기 성공·0행 → ``available=True`` + "관리 판정 기록 없음"(tick 대기).
          * 파일 존재·읽기 실패(손상/잠금/테이블 없음) → ``available=False`` + fail-soft 사유.
        """
        path = _v3_learning_db_path()
        if not path.exists():
            return {
                "available": False,
                "reason": "V3 runtime 대기 — 결정 저널(learning.sqlite3) 미생성. "
                "runtime 기동 승인 후 관리 판정 기록이 시작됩니다.",
                "count": 0,
                "decisions": [],
                "db_path": str(path),
            }
        ok, decisions, err = _read_v3_decisions(path, limit)
        if not ok:
            return {
                "available": False,
                "reason": f"V3 저널 읽기 실패(fail-soft): {err}",
                "count": 0,
                "decisions": [],
                "db_path": str(path),
            }
        reason = None if decisions else "V3 저널 대기 — 관리 판정 기록 없음(보유 포지션 tick 대기)."
        return {
            "available": True,
            "reason": reason,
            "count": len(decisions),
            "decisions": decisions,
            "db_path": str(path),
        }

    def v3_account(self, limit: int = 50) -> dict[str, Any]:
        """V3 paper-shadow 매매현황(runtime.sqlite3 effect store) — read-only direct read.

        V2 봇 종료(2026-07-20 cutover) 후 대시보드 핵심 매매 패널(열린 포지션·청산 내역·PnL 커브·
        계정 요약)의 데이터 소스. V2 export(crypto_dashboard.v2)를 경유하지 않고 V3 runtime 의
        durable effect store 를 직접 연다(모듈 상단 주석 — V2↔V3 plane 분리, v3_decisions 와 동일
        계약). 파일 부재/빈 store/손상은 모두 정직하게 표시하고 절대 raise 하지 않는다:

          * 파일 부재 → ``available=False`` + "V3 runtime 대기".
          * 읽기 성공·매매 0건 → ``available=True`` + "V3 매매 기록 없음"(체결 대기).
          * 읽기 실패(손상/잠금/테이블 없음) → ``available=False`` + fail-soft 사유.
        """
        empty_meta = {"boundary": "v2_v3", "cutover_date": _V2_V3_CUTOVER_DATE}
        path = _v3_runtime_db_path()
        if not path.exists():
            return {
                "available": False,
                "reason": "V3 runtime 대기 — effect store(runtime.sqlite3) 미생성. "
                "runtime 기동 후 매매현황이 표시됩니다.",
                "account": {}, "open_positions": [], "exits": [], "daily": [],
                "summary": {}, "curve_meta": empty_meta, "db_path": str(path),
            }
        ok, data, err = _read_v3_account(path, limit)
        if not ok:
            return {
                "available": False,
                "reason": f"V3 effect store 읽기 실패(fail-soft): {err}",
                "account": {}, "open_positions": [], "exits": [], "daily": [],
                "summary": {}, "curve_meta": empty_meta, "db_path": str(path),
            }
        reason = None
        if not data["open_positions"] and not data["exits"]:
            reason = "V3 매매 기록 없음 — 진입/청산 체결 대기."
        out: dict[str, Any] = {"available": True, "reason": reason, "db_path": str(path)}
        out.update(data)
        return out
