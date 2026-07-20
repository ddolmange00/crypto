"""Read-only reader for the crypto dashboard's data sources.

**Source layout (2026-07-21 — post-V2-cutover reality).** There are two planes:

1. **V3 durable stores (live, primary).** ``data/auto_trade_runtime/*.sqlite3``, opened
   ``mode=ro`` and quoted verbatim — no re-judgment, no ``auto_trade`` import:

   * ``runtime.sqlite3``     — effect store: shadow account/fills/positions, ``authority_versions``
     (kill authority), ``binding_telemetry`` (entry-gate decisions).
   * ``learning.sqlite3``    — manage-decision journal (``manage_decisions``).
   * ``observations.sqlite3``— ``flow_observations`` (OI / mark / taker ratio / funding).
   * ``calibration.sqlite3`` — cell graduation ledger.

2. **V2 export (dead).** ``crypto_dashboard.v2`` (``data/crypto_dashboard.json``) was produced by
   ``trade.infra.ops.crypto_dashboard_state``, which the 2026-07-20 V2 purge deleted. The file is
   gone permanently, so ``state()`` now *always* returns the offline snapshot. Panels still bound
   to it must say so out loud (see ``_DEAD_SOURCE_NOTE``) rather than render a plausible blank.

**Safety invariant.** An unreadable source means "unknown", never "fine". ``_offline_system()``
used to hardcode ``kill_switch_active=False``, which painted a green "kill off" header while the
live authority sat at ``kill_entries=1`` — the exact failure this module now forbids. Safety-
bearing fields fall back to ``None`` (미확인) and the UI must render that as an alert, not an OK.

Absent / corrupt / wrong-schema -> an honest offline state (never raises, never fabricates).
V2 path comes from the caller (env ``CRYPTO_DASHBOARD_STATE``); V3 paths follow the runtime's own
``<data_dir>/<name>.sqlite3`` rule with per-DB env overrides for tests.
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

# V2 export(``data/crypto_dashboard.json``)를 소비하던 패널의 정직한 사유 문구(SSOT).
# "봇 export 없음"(구 문구)은 *일시적 지연*처럼 읽혀 영구 소멸과 구분되지 않았다 — cutover 로
# 생산자 자체가 purge 된 **영구 사망**임을 문구에서 못 박는다(대체 소스 유무까지 명시).
_DEAD_SOURCE_NOTE = (
    "데이터 소스 없음 — V2 export(crypto_dashboard.v2) 폐기(2026-07-20 cutover). "
    "생산자 코드가 삭제되어 복구되지 않습니다."
)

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


# ── 먼지(dust) 체결 분류 임계 — 봇 자신의 상수를 그대로 빌려온다(0-A: 직관 임계 금지) ─────
# SSOT = ``auto_trade.manage.intent.DUST_RESIDUAL_FRACTION`` (manage/intent.py:74) = 1e-4:
#   "Residual smaller than this fraction of the open is step-size-class dust: 42h could not place
#    a reduce that small."
# 즉 봇 자신이 "열린 수량의 1e-4 미만 = 거래소가 낼 수도 없는 step-size 급 먼지"로 정의한다.
# 대시보드는 같은 자를 **체결 수량**에 적용한다(잔량/열림 → 체결/열림 로 대상만 옮긴 것이며,
# 임계값 자체는 봇 상수 그대로 · 새 임계 발명 0). 2026-07-20 Zeno 사고(manage_execution.py:1428
# 주석 — 8분간 sub-1e-6 fill 47건)로 남은 과거 행이 이 분류에 걸린다.
#
# **숨기지 않는다.** 행은 전부 반환하고 ``is_dust`` 라벨만 붙여 화면이 접어서 보여줄 수 있게 한다
# (대시보드 = 봇 사고의 거울 — 실제 있었던 일을 안 보이게 하면 안 된다). 통계는 원본(raw)과
# 먼지 제외(real) **둘 다** 산출해 나란히 노출한다 — 어느 쪽도 몰래 대체하지 않는다.
_DUST_FILL_FRACTION = 1e-4
_DUST_SOURCE = "auto_trade.manage.intent.DUST_RESIDUAL_FRACTION (manage/intent.py:74)"

# ── 성장추세 패널 (2026-07-21 V3 재배선) ────────────────────────────────────────
# 롤링 net-R 창 = 20 청산(먼지 제외). 표본이 창보다 적으면 곡선을 만들지 않고
# "표본 N/20" 으로 정직 표시한다 — 짧은 창으로 몰래 대체하지 않는다.
_GROWTH_ROLL_WINDOW = 20
# ⚠️ 이 곡선은 **TWR(시간가중수익률)이 아니다.** TWR 은 외부 입출금 경계로 잘라낸 구간별
# 시가평가(mark-to-market) 수익률을 기하 연결해야 하는데, V3 durable store 에는 일별
# 시가평가 자본 시계열이 없다(청산 시점의 실현손익만 적재 · 미실현 제외). 있는 사실만으로
# 정직하게 낼 수 있는 것은 "고정 시드 대비 누적 실현손익 %" 뿐이므로 그 이름으로 낸다.
# (입출금 0 · 시드 불변이므로 이 값 자체는 잘 정의된다 — 다만 TWR 이라 부르지 않는다.)
_GROWTH_BASIS = "realized_pnl_on_seed"
_GROWTH_LABEL = "시드 대비 누적 실현손익"
_GROWTH_NOT_TWR_NOTE = (
    "TWR 아님 — V3 원장에 일별 시가평가(미실현 포함) 자본 시계열이 없어 시간가중수익률을 "
    "정의대로 계산할 수 없다. 표시값 = 누적 실현손익 ÷ 시드(입출금 0 · 시드 불변)."
)


def _read_v3_btc_daily_pct(
    db_path: Path, start_date: str | None, symbol: str = "BTCUSDT",
) -> tuple[list[dict[str, Any]], str | None]:
    """BTC buy&hold 벤치마크 — ``flow_observations`` 마크가 일별 종점의 누적 %(read-only).

    Returns ``(series, blank_reason)``. 값을 못 만들면 ``([], 사유)`` — 막연한 "대기" 대신
    **왜 없는지**를 한 줄로 돌려준다(대표님 2026-07-21 지적). 기준점 = 창 안에서 관측된
    **첫 마크가**이며, 그 시각을 meta 로 함께 내보내 "언제부터의 수익률인지"를 숨기지 않는다.
    """
    if not db_path.exists():
        return [], f"관측 원장 없음({db_path.name}) — BTC 마크가 미적재"
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        return [], f"관측 원장 열기 실패: {exc}"
    try:
        rows = conn.execute(
            "SELECT observed_at, mark_price FROM flow_observations "
            "WHERE symbol = ? AND mark_price IS NOT NULL ORDER BY observed_at",
            (symbol,),
        ).fetchall()
    except sqlite3.Error as exc:
        return [], f"관측 원장 조회 실패: {exc}"
    finally:
        conn.close()
    # 일별 마지막 마크가(종점)로 축약 — 곡선의 x축(날짜)을 성장곡선과 맞춘다.
    last_by_day: dict[str, float] = {}
    first_ts: float | None = None
    first_px: float | None = None
    for r in rows:
        try:
            ts = float(r["observed_at"])
            px = float(r["mark_price"])
        except (TypeError, ValueError):
            continue
        if px <= 0:
            continue
        try:
            day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            continue
        if start_date and day < start_date:
            continue
        if first_px is None:
            first_ts, first_px = ts, px
        last_by_day[day] = px
    if first_px is None:
        return [], (
            f"{symbol} 마크가 없음"
            + (f" (성장곡선 시작일 {start_date} 이후 구간)" if start_date else "")
        )
    series = [
        {"date": day, "btc_cum_pct": round((last_by_day[day] / first_px - 1.0) * 100.0, 4)}
        for day in sorted(last_by_day)
    ]
    try:
        first_iso = datetime.fromtimestamp(float(first_ts), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        first_iso = None
    if series:
        series[0]["basis_observed_at"] = first_iso
        series[0]["basis_price"] = first_px
    return series, None


def _build_growth(
    v3_daily: list[dict[str, Any]],
    seed: float | None,
    real_r_series: list[tuple[str, float]],
    btc_series: list[dict[str, Any]],
    btc_blank_reason: str | None,
) -> dict[str, Any]:
    """성장추세 3곡선 = 순수 산술(재판정 0). 소스는 전부 V3 durable store 의 확정 사실이다.

    - ``curve``     : 시드 대비 누적 실현손익 %(=TWR 아님, ``_GROWTH_NOT_TWR_NOTE`` 참조)
    - ``rolling_net_r``: 먼지 제외 청산의 net_r 20-창 이동평균(표본<창 이면 빈 배열 + 표본 표기)
    - ``underwater``: 위 자본곡선(시드+누적실현)의 고점 대비 낙폭 %
    - ``benchmark_btc``: 같은 창의 BTC buy&hold 누적 %(관측 마크가) — 없으면 사유 노출

    먼지 임계는 새로 만들지 않고 호출부가 이미 ``_DUST_FILL_FRACTION`` 으로 분류한 결과를 받는다.
    """
    curve: list[dict[str, Any]] = []
    underwater: list[dict[str, Any]] = []
    growth_final_pct: float | None = None
    max_dd_pct: float | None = None
    if seed and float(seed) > 0 and v3_daily:
        s = float(seed)
        peak = s
        for row in v3_daily:
            cum = float(row.get("cumulative") or 0.0)
            equity = s + cum
            pct_ = (cum / s) * 100.0
            curve.append({
                "date": row.get("date"),
                "realized_cum": round(cum, 6),
                "equity": round(equity, 6),
                "growth_pct": round(pct_, 4),
            })
            peak = max(peak, equity)
            dd = (equity / peak - 1.0) * 100.0 if peak > 0 else 0.0
            underwater.append({"date": row.get("date"), "drawdown_pct": round(dd, 4)})
            growth_final_pct = round(pct_, 4)
            max_dd_pct = round(dd, 4) if max_dd_pct is None else round(min(max_dd_pct, dd), 4)

    rolling: list[dict[str, Any]] = []
    n_r = len(real_r_series)
    if n_r >= _GROWTH_ROLL_WINDOW:
        vals = [v for _, v in real_r_series]
        run = sum(vals[:_GROWTH_ROLL_WINDOW])
        rolling.append({
            "idx": _GROWTH_ROLL_WINDOW,
            "ts": real_r_series[_GROWTH_ROLL_WINDOW - 1][0],
            "rolling_net_r": round(run / _GROWTH_ROLL_WINDOW, 6),
        })
        for i in range(_GROWTH_ROLL_WINDOW, n_r):
            run += vals[i] - vals[i - _GROWTH_ROLL_WINDOW]
            rolling.append({
                "idx": i + 1,
                "ts": real_r_series[i][0],
                "rolling_net_r": round(run / _GROWTH_ROLL_WINDOW, 6),
            })

    btc_final_pct = (
        float(btc_series[-1].get("btc_cum_pct")) if btc_series else None
    )
    alpha = None
    alpha_blank_reason = None
    if growth_final_pct is None:
        alpha_blank_reason = "성장곡선 미산출 — 시드 또는 V3 청산 데이터 없음"
    elif btc_final_pct is None:
        alpha_blank_reason = btc_blank_reason or "BTC 벤치마크 미산출"
    else:
        alpha = round(growth_final_pct - btc_final_pct, 4)

    return {
        "basis": _GROWTH_BASIS,
        "label": _GROWTH_LABEL,
        "curve": curve,
        "rolling_net_r": rolling,
        "underwater": underwater,
        "benchmark_btc": btc_series,
        "meta": {
            "label": _GROWTH_LABEL,
            "not_twr_note": _GROWTH_NOT_TWR_NOTE,
            "seed": seed,
            "growth_final_pct": growth_final_pct,
            "max_drawdown_pct": max_dd_pct,
            "btc_final_pct": btc_final_pct,
            "alpha_vs_btc_pct": alpha,
            "alpha_blank_reason": alpha_blank_reason,
            "n_trades_net_r": n_r,
            "rolling_window": _GROWTH_ROLL_WINDOW,
            "rolling_ready": bool(rolling),
            "dust_excluded": True,
            "dust_fraction": _DUST_FILL_FRACTION,
            "scope": "V3 구간만(V2 이음 제외) — KPI/summary 와 동일 기준",
        },
    }


def _read_v3_marks(db_path: Path) -> dict[str, dict[str, Any]]:
    """심볼별 최신 관측 마크가 — ``flow_observations`` 직독(read-only, fail-soft → ``{}``).

    열린 포지션의 미실현/ROE 를 화면에 띄우기 위한 **유일한 실시간 가격 소스**다. durable effect
    store 에는 현재가가 없어서(체결 시점 가격만 적재) 여태 "—" 로 비어 있었다. 여기서 오는 값은
    봇이 01 observe 레인에서 **실제로 수집해 기록한** 마크가이므로 외부 재조회가 아니다.
    실패/부재 → ``{}`` (미확인으로 남기고 지어내지 않는다).
    """
    out: dict[str, dict[str, Any]] = {}
    if not db_path.exists():
        return out
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error:
        return out
    now = datetime.now(timezone.utc)
    try:
        rows = conn.execute(
            "SELECT symbol, observed_at, mark_price FROM flow_observations "
            "WHERE (symbol, observed_at) IN "
            "(SELECT symbol, MAX(observed_at) FROM flow_observations GROUP BY symbol)"
        ).fetchall()
    except sqlite3.Error:
        return out
    finally:
        conn.close()
    for r in rows:
        if r["mark_price"] is None:
            continue
        try:
            dt = datetime.fromtimestamp(float(r["observed_at"]), timezone.utc)
            iso, age = dt.isoformat(), round((now - dt).total_seconds() / 60.0, 1)
        except (TypeError, ValueError, OSError):
            iso, age = None, None
        out[str(r["symbol"])] = {
            "mark_price": r["mark_price"], "observed_at": iso, "age_min": age,
        }
    return out


def _apply_observed_mark(pos: dict[str, Any], mark: dict[str, Any] | None) -> None:
    """관측 마크가로 미실현·ROE 를 **순수 산술**로 채운다(재판정 아님 — 표시 합성).

    허용 근거 = 도리("순수 산술 사실(현재가·평단 차이)만 허용, 봇 판정과 다른 임의 재판정 금지").
    여기서 계산하는 것은 봇의 어떤 판정도 대체하지 않는 산술뿐이다:

      미실현 = (마크가 − 평단) × 수량 × (롱 +1 / 숏 −1)      ← 부호 규약 = position side
      ROE    = 미실현 ÷ 증거금 × 100,  증거금 = 평단 × 수량 ÷ 레버리지

    레버리지는 진입 주문 사실(``execution_order_facts.leverage``)에서 온 값이며, 없으면 ROE 는
    ``None``(미확인)으로 남긴다 — 1배로 가정하지 않는다. 수수료·펀딩은 포함하지 않으므로
    ``basis`` 필드로 그 한계를 명시한다(화면이 그대로 인용한다).
    """
    pos["mark_source"] = None
    pos["mark_age_min"] = None
    pos["unrealized_basis"] = None
    if not mark:
        return
    mark_price = mark.get("mark_price")
    entry, qty, side = pos.get("entry_price"), pos.get("qty"), str(pos.get("side") or "").lower()
    pos["mark_price"] = mark_price
    pos["mark_source"] = "flow_observations (관측 마크 · 표시 합성)"
    pos["mark_age_min"] = mark.get("age_min")
    pos["mark_observed_at"] = mark.get("observed_at")
    if mark_price is None or entry is None or qty is None or side not in ("long", "short"):
        return
    try:
        sign = 1.0 if side == "long" else -1.0
        upnl = (float(mark_price) - float(entry)) * float(qty) * sign
    except (TypeError, ValueError):
        return
    pos["unrealized_pnl_usdt"] = round(upnl, 6)
    pos["unrealized_basis"] = (
        "관측 마크 기준 · (마크−평단)×수량 · 수수료·펀딩 미반영"
    )
    lev = pos.get("leverage")
    try:
        notional = float(entry) * float(qty)
        margin = notional / float(lev) if lev else None
    except (TypeError, ValueError, ZeroDivisionError):
        margin = None
    if margin:
        pos["roe_pct"] = round(100.0 * upnl / margin, 4)


def _read_v3_scenarios(db_path: Path, limit: int = 40) -> dict[str, Any]:
    """``scenarios`` + ``scenario_legs`` 직독 — **라이브 시나리오 큐**(봇이 지금 들고 있는 도면).

    스키마 실확인(runtime.sqlite3):
      * ``scenarios``     — scenario_id · candidate_json · created_at · expires_at · status
      * ``scenario_legs`` — scenario_id · leg_id · runtime_json(state: waiting/intent_emitted) · revision

    ``candidate_json`` 은 04 scenario 가 적재한 도면 원문이다. **키는 실제 라이브 행을 덤프해
    확정했다(추정 0)** — 최상위 = ``symbol · side · style · strategy_id · blueprint_id · legs ·
    invalidation · payoff · thesis_plan · market_overlays · allocation``:

      * 진입 좌표 = ``legs[i].band{low,high,reference}`` (+ ``trigger{event,confirmation,timeframe}``)
      * 손절 좌표 = ``invalidation.boundary`` (+ ``observation_rule``)
      * 익절 좌표 = ``payoff.targets[i].band.reference`` (+ ``exit_frac``)

    대시보드는 이 키들을 **꺼내 인용만** 한다 — 좌표를 다시 계산하거나 등급을 매기지 않는다
    (봇 사고의 거울). 키가 없으면 ``None``(미확인)으로 남긴다.
    """
    out: dict[str, Any] = {
        "available": False, "reason": None, "total": 0, "by_state": [],
        "scenarios": [], "db_path": str(db_path),
    }
    if not db_path.exists():
        out["reason"] = "V3 runtime 대기 — effect store(runtime.sqlite3) 미생성."
        return out
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    now = datetime.now(timezone.utc)
    try:
        legs: dict[str, list[dict[str, Any]]] = {}
        for r in conn.execute("SELECT scenario_id, leg_id, runtime_json, revision FROM scenario_legs"):
            try:
                rt = json.loads(r["runtime_json"])
            except (json.JSONDecodeError, TypeError):
                rt = {}
            legs.setdefault(r["scenario_id"], []).append({
                "leg_id": r["leg_id"],
                "state": rt.get("state") if isinstance(rt, dict) else None,
                "revision": r["revision"],
                "last_occurred_at": rt.get("last_occurred_at") if isinstance(rt, dict) else None,
            })
        out["total"] = conn.execute("SELECT COUNT(*) FROM scenarios").fetchone()[0]
        rows = conn.execute(
            "SELECT scenario_id, candidate_json, created_at, expires_at, status "
            "FROM scenarios ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit or 40), 200)),),
        ).fetchall()
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    finally:
        conn.close()

    state_counts: dict[str, int] = {}
    for r in rows:
        try:
            cand = json.loads(r["candidate_json"])
        except (json.JSONDecodeError, TypeError):
            cand = {}
        cand = cand if isinstance(cand, dict) else {}
        inval = cand.get("invalidation") if isinstance(cand.get("invalidation"), dict) else {}
        payoff = cand.get("payoff") if isinstance(cand.get("payoff"), dict) else {}
        thesis = cand.get("thesis_plan") if isinstance(cand.get("thesis_plan"), dict) else {}
        plan_legs = cand.get("legs") if isinstance(cand.get("legs"), list) else []

        def _band(obj: Any) -> dict[str, Any]:
            b = obj.get("band") if isinstance(obj, dict) else None
            return b if isinstance(b, dict) else {}

        # 진입 좌표 = 도면 leg 의 band(계획). 다중 leg 는 그대로 배열로 인용한다.
        plan_leg_view = []
        for lg in plan_legs:
            if not isinstance(lg, dict):
                continue
            band, trig = _band(lg), lg.get("trigger") if isinstance(lg.get("trigger"), dict) else {}
            plan_leg_view.append({
                "leg_id": lg.get("leg_id"),
                "allocation_frac": lg.get("allocation_frac"),
                "entry_low": band.get("low"),
                "entry_high": band.get("high"),
                "entry_ref": band.get("reference"),
                "trigger_event": trig.get("event"),
                "trigger_confirmation": trig.get("confirmation"),
                "trigger_timeframe": trig.get("timeframe"),
                "on_fail": lg.get("on_fail"),
            })
        targets = []
        for t in (payoff.get("targets") if isinstance(payoff.get("targets"), list) else []):
            if not isinstance(t, dict):
                continue
            tb = _band(t)
            targets.append({
                "target_id": t.get("target_id"),
                "price": tb.get("reference"),
                "low": tb.get("low"),
                "high": tb.get("high"),
                "exit_frac": t.get("exit_frac"),
            })
        my_legs = legs.get(r["scenario_id"], [])
        for lg in my_legs:
            state_counts[str(lg.get("state"))] = state_counts.get(str(lg.get("state")), 0) + 1
        ttl = None
        exp = _parse_ts(r["expires_at"])
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            ttl = round((exp - now).total_seconds() / 60.0, 1)
        out["scenarios"].append({
            "scenario_id": r["scenario_id"],
            "status": r["status"],
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "ttl_min": ttl,
            "symbol": cand.get("symbol"),
            "side": cand.get("side"),
            "style": cand.get("style"),
            "strategy_id": cand.get("strategy_id"),
            "blueprint_id": cand.get("blueprint_id"),
            "plan_legs": plan_leg_view,
            # 대표 진입 좌표 = 첫 leg 의 band(다중 leg 전체는 plan_legs 로 노출).
            "entry_low": plan_leg_view[0]["entry_low"] if plan_leg_view else None,
            "entry_high": plan_leg_view[0]["entry_high"] if plan_leg_view else None,
            "entry_ref": plan_leg_view[0]["entry_ref"] if plan_leg_view else None,
            "stop_price": inval.get("boundary"),
            "invalidation_rule": inval.get("observation_rule"),
            "targets": targets,
            "tp1": targets[0]["price"] if targets else None,
            "max_holding_seconds": payoff.get("max_holding_seconds"),
            "runner_policy": payoff.get("runner_policy"),
            "thesis_claim": thesis.get("claim"),
            "market_overlays": (
                cand.get("market_overlays")
                if isinstance(cand.get("market_overlays"), list) else []
            ),
            "legs": my_legs,
            # 도면 원문 전체(candidate_json)는 싣지 않는다 — 10초 폴링 payload 가 수백 KB 로
            # 불어난다(실측: 67건 × 원문 ≈ 165KB). 화면이 쓰는 좌표·근거는 위 필드로 이미 인용됐고,
            # 전문이 필요하면 runtime.sqlite3 를 직접 열어 보는 것이 정확하다.
        })
    out["by_state"] = [
        {"state": k, "count": v} for k, v in sorted(state_counts.items(), key=lambda kv: -kv[1])
    ]
    out["available"] = True
    if not out["total"]:
        out["reason"] = "시나리오 없음 — 04 scenario 적재 대기."
    return out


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

        # entry/add fills → opening price + time + **opened quantity** per position. opened_qty 는
        # 먼지 분류의 분모다(체결 수량 / 열린 수량 < DUST_RESIDUAL_FRACTION → step-size 급 먼지).
        entry_by_pos: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
            "SELECT position_id, price, quantity, observed_at FROM shadow_account_fills "
            "WHERE action IN (?, ?) ORDER BY observed_at",
            (_OA_ENTRY, _OA_ADD),
        ):
            slot = entry_by_pos.setdefault(
                r["position_id"],
                {"price": r["price"], "observed_at": r["observed_at"], "opened_qty": 0.0},
            )
            try:
                slot["opened_qty"] += float(r["quantity"] or 0.0)
            except (TypeError, ValueError):
                pass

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
                # 마크가는 durable effect store 에 없다 — 아래에서 V3 관측 원장(flow_observations)의
                # 실측 마크로 채운다(있을 때만; 없으면 None = 미확인 그대로).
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
            opened_qty = e.get("opened_qty") or None
            try:
                is_dust = bool(
                    opened_qty and float(r["quantity"]) < _DUST_FILL_FRACTION * float(opened_qty)
                )
            except (TypeError, ValueError):
                is_dust = False
            exits.append({
                "ts": r["observed_at"],
                # 먼지 라벨(표시 분류 · 숨김 아님) — 임계 SSOT = 봇 상수 _DUST_SOURCE.
                "is_dust": is_dust,
                "opened_qty": opened_qty,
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
            "SELECT observed_at, net_pnl, net_r, position_id, quantity FROM shadow_account_fills "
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
    # 먼지 제외(real) 통계는 원본(raw)과 **나란히** 낸다 — 어느 쪽도 몰래 대체하지 않는다.
    dust_closed = 0
    real_closed = 0
    real_win = 0
    real_r_vals: list[float] = []
    # 성장추세 롤링창 입력 — 먼지 제외 청산의 (시각, net_r) 시계열(전체 · limit 미적용).
    # exits 는 화면 표시용 limit 이 걸려 있어 롤링20 표본을 잘라먹는다 → 여기서 따로 모은다.
    real_r_series: list[tuple[str, float]] = []
    for r in closes:
        day = str(r["observed_at"] or "")[:10]
        np_ = r["net_pnl"]
        total_closed += 1
        opened_qty = (entry_by_pos.get(r["position_id"], {}) or {}).get("opened_qty") or None
        try:
            row_dust = bool(
                opened_qty and float(r["quantity"]) < _DUST_FILL_FRACTION * float(opened_qty)
            )
        except (TypeError, ValueError):
            row_dust = False
        if np_ is not None and np_ > 0:
            win += 1
        if r["net_r"] is not None:
            r_vals.append(float(r["net_r"]))
        if row_dust:
            dust_closed += 1
        else:
            real_closed += 1
            if np_ is not None and np_ > 0:
                real_win += 1
            if r["net_r"] is not None:
                real_r_vals.append(float(r["net_r"]))
                real_r_series.append((str(r["observed_at"] or ""), float(r["net_r"])))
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
    win_rate_real = (100.0 * real_win / real_closed) if real_closed else None
    avg_r_real = (sum(real_r_vals) / len(real_r_vals)) if real_r_vals else None

    # 열린 포지션에 V3 관측 마크가를 붙여 미실현·ROE 를 채운다(순수 산술 · 표시 합성 라벨 동반).
    marks = _read_v3_marks(_v3_observations_db_path())
    for _p in opens:
        _apply_observed_mark(_p, marks.get(str(_p.get("symbol") or "")))

    # ── V2 성과 이음(대표님 2026-07-20): 보존된 V2 일별 곡선을 V3 앞에 prepend 해 누적곡선을
    # 연속 표시(성과 변화 시각화). KPI/summary 는 V3 만(현 시스템 성과) — 곡선만 전체 히스토리.
    # 파일 없으면 V3 단독(graceful). V3 누적은 V2 끝점에서 이어가도록 오프셋.
    v3_start_date = daily[0]["date"] if daily else None

    # ── 성장추세(2026-07-21 재배선) — **반드시 V2 이음 前** 에 산출한다. 아래 stitch 는 daily 의
    # cumulative 를 V2 끝점만큼 오프셋해 덮어쓰므로, 그 뒤에 계산하면 V3 성장률에 V2 손익이
    # 섞여 들어간다(시드 계정이 다른 두 구간을 한 % 로 합치는 오류). KPI/summary 와 동일하게
    # 성장추세도 V3 구간만 본다 — 곡선 전체 히스토리는 아래 PnL 곡선(daily)이 담당한다.
    _seed_equity = state_row["seed_equity"] if state_row is not None else None
    _btc_series, _btc_blank = _read_v3_btc_daily_pct(
        _v3_observations_db_path(), v3_start_date,
    )
    growth = _build_growth(daily, _seed_equity, real_r_series, _btc_series, _btc_blank)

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
        "growth": growth,
        "summary": {
            "total_closed": total_closed,
            "win_count": win,
            "win_rate": win_rate,
            "avg_r": avg_r,
            "total_realized_net": total_realized_net,
            "today_realized": round(today_realized, 6),
            # ── 먼지 분리 통계(원본을 대체하지 않고 병기) ──
            "dust_closed": dust_closed,
            "real_closed": real_closed,
            "real_win_count": real_win,
            "win_rate_real": win_rate_real,
            "avg_r_real": avg_r_real,
        },
        "dust_meta": {
            "fraction": _DUST_FILL_FRACTION,
            "source": _DUST_SOURCE,
            "rule": (
                "체결 수량 < 포지션 개시 수량 × 1e-4 → 먼지(step-size 급). "
                "임계는 봇 상수 DUST_RESIDUAL_FRACTION 그대로."
            ),
            "note": (
                "2026-07-20 Zeno 사고(반복 부분청산이 기하급수적으로 줄며 매 tick 먼지 체결 생성)의 "
                "잔재 행. 원인은 수정됐고 과거 행은 원장에 남아 있다 — 숨기지 않고 접어서 표시한다."
            ),
            "dust_closed": dust_closed,
            "real_closed": real_closed,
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


# ── V3 진실 배선: kill authority · 생존신호 · 게이트 텔레메트리 · 관측 · 캘리브레이션 ──────
# 2026-07-21 배선 근거(실측): V2 export(``data/crypto_dashboard.json``)가 cutover purge 로 소멸해
# ``/api/crypto`` 가 영구 ``_offline_state()`` 를 반환하고, 그 안의 ``_offline_system()`` 이
# ``kill_switch_active=False`` 를 **고정 반환**했다. 그 결과 라이브 DB 가
# ``kill_entries=1 / kill_reason='reducer_unavailable'``(진입 전면 차단)인데도 헤더 killPill 이
# 초록 "kill off" 로 표시됐다 — 안전 표시가 offline 을 정상값으로 오독한 사고.
# 해법 = 아래 리더들이 V3 durable store 를 read-only 직독해 **진실을 그대로 인용**한다
# (v3_decisions / v3_account 와 동일 계약: mode=ro · auto_trade import 없음 · 재판정 0).
_V3_OBSERVATIONS_DB_FILENAME = "observations.sqlite3"
_V3_CALIBRATION_DB_FILENAME = "calibration.sqlite3"
_V3_AUTHORITY_TABLE = "authority_versions"


def _v3_sibling_db_path(filename: str, env_key: str) -> Path:
    """``<data_dir>/<filename>`` — runtime/learning DB 와 동일한 경로 규칙(대칭)."""
    env = os.environ.get(env_key)
    if env:
        return Path(env)
    try:
        from config.settings import PROJECT_ROOT
        root = Path(PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        root = Path(".")
    return root / "data" / "auto_trade_runtime" / filename


def _v3_observations_db_path() -> Path:
    return _v3_sibling_db_path(_V3_OBSERVATIONS_DB_FILENAME, "CRYPTO_V3_OBSERVATIONS_DB")


def _v3_calibration_db_path() -> Path:
    return _v3_sibling_db_path(_V3_CALIBRATION_DB_FILENAME, "CRYPTO_V3_CALIBRATION_DB")


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    """read-only sqlite 접속(mode=ro) — 라이브 DB 를 byte-identical 로 남긴다."""
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """실제 존재하는 컬럼 집합 — 추정 금지(0-A). 조회 실패 → 빈 집합."""
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _read_v3_kill(db_path: Path) -> tuple[bool, dict[str, Any], str | None]:
    """``authority_versions`` 직독 → kill authority 의 진실(read-only, fail-soft).

    **컬럼 적응형(column-adaptive)이다.** ``auto_trade.infra.kill`` 은 구성 시점에
    ``ALTER TABLE authority_versions ADD COLUMN`` 으로 ``manual_reason`` / ``kill_tripped_at`` /
    ``manual_tripped_at`` 축을 뒤늦게 추가한다(kill.py:235-250 마이그레이션). 따라서 **라이브 DB 의
    스키마는 실행 중인 프로세스가 언제 기동했는지에 따라 달라진다** — 2026-07-21 실측 시점의 라이브
    ``runtime.sqlite3`` 에는 세 컬럼이 아직 없었다(구동 중인 PID 가 마이그레이션 이전 코드). 그래서
    컬럼 목록을 ``PRAGMA table_info`` 로 먼저 확인하고 **존재하는 컬럼만** SELECT 한다(추정 0):
    마이그레이션 전에는 ``manual_*``/``*_tripped_at`` 이 ``None``(=미확인)으로, 후에는 실값으로
    나온다. 어느 쪽이든 리더는 깨지지 않고, 없는 값을 그럴듯하게 지어내지도 않는다.

    Returns ``(ok, data, err)``. ``ok`` False → 호출자가 "kill 상태 미확인"으로 정직 표시한다
    (**절대 "kill off" 로 폴백하지 않는다** — 이 폴백이 본 사고의 원인이었다).
    """
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        return False, {}, str(exc)
    try:
        cols = _table_columns(conn, _V3_AUTHORITY_TABLE)
        if not cols:
            return False, {}, f"{_V3_AUTHORITY_TABLE} 테이블 없음"
        row = conn.execute(
            f"SELECT * FROM {_V3_AUTHORITY_TABLE} WHERE singleton_id = 1"
        ).fetchone()
    except sqlite3.Error as exc:
        return False, {}, str(exc)
    finally:
        conn.close()
    if row is None:
        return False, {}, "authority row 없음(singleton_id=1 미존재)"

    def _col(name: str) -> Any:
        return row[name] if name in cols else None

    kill_entries = _col("kill_entries")
    kill_reason = str(_col("kill_reason") or "")
    manual_reason = str(_col("manual_reason") or "")
    # 축 구분 = kill.py 계약: kill_reason = 자동(metric/health) 축, manual_reason = 운영자 수동 축.
    # 마이그레이션 전 DB 는 manual_reason 컬럼이 없어 수동 트립이 kill_reason 에 'manual:' 접두로
    # 남아 있을 수 있다(kill.py:295 _migrate_manual_reason_axis 가 이후 분리) → 접두로도 판별.
    manual_prefixed = kill_reason.lower().startswith("manual:")
    is_manual = bool(manual_reason) or manual_prefixed
    active = bool(kill_entries)
    return True, {
        "active": active,
        "kill_entries": kill_entries,
        "kill_epoch": _col("kill_epoch"),
        "kill_reason": kill_reason or None,
        "manual_reason": manual_reason or None,
        "kill_tripped_at": _col("kill_tripped_at"),
        "manual_tripped_at": _col("manual_tripped_at"),
        "portfolio_version": _col("portfolio_version"),
        "bracket_version": _col("bracket_version"),
        "health_version": _col("health_version"),
        "trip_kind": ("manual" if is_manual else "auto") if active else None,
        # 마이그레이션 전 DB 에서 어떤 축이 "미확인"인지 화면이 알 수 있게 노출(추정 방지).
        "schema_has_manual_axis": "manual_reason" in cols,
        "schema_has_tripped_at": "kill_tripped_at" in cols,
        "effect": (
            "신규 진입 전면 차단(리스크-감소 청산·SL 타이트닝은 계속 허용)"
            if active else "신규 진입 허용"
        ),
    }, None


def _read_v3_liveness(
    runtime_db: Path, learning_db: Path, observations_db: Path,
) -> dict[str, Any]:
    """봇이 "살아 움직이는가"를 durable 흔적으로만 판정 — 각 레인의 마지막 활동 시각.

    각 신호는 **서로 다른 레인**의 심장박동이라 하나만 보면 오판한다(2026-07-21 실측: 관측 레인은
    분 단위로 신선한데 진입 게이트 텔레메트리는 6시간 정지 — "봇 켜짐/꺼짐" 이분법으로는 안 잡힘).
    재판정·추론 없이 ``MAX(관측시각)`` 과 그로부터의 경과 분만 인용한다(봇 사고의 거울).
    실패한 신호는 ``error`` 를 달고 ``last`` = None(미확인)으로 남긴다 — 0 으로 위장하지 않는다.
    """
    now = datetime.now(timezone.utc)

    def _sig(
        label: str, lane: str, db: Path, sql: str, *, epoch: bool = False,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "label": label, "lane": lane, "last": None, "age_min": None,
            "count": None, "error": None, "db": db.name,
        }
        if not db.exists():
            out["error"] = "DB 파일 없음"
            return out
        try:
            conn = _connect_ro(db)
        except sqlite3.Error as exc:
            out["error"] = str(exc)
            return out
        try:
            row = conn.execute(sql).fetchone()
        except sqlite3.Error as exc:
            out["error"] = str(exc)
            return out
        finally:
            conn.close()
        if row is None:
            return out
        raw, cnt = row[0], (row[1] if len(row) > 1 else None)
        out["count"] = cnt
        if raw is None:
            return out
        if epoch:
            # observations.flow_observations.observed_at 은 REAL epoch 초(스키마 실확인).
            try:
                dt = datetime.fromtimestamp(float(raw), timezone.utc)
            except (TypeError, ValueError, OSError):
                return out
            out["last"] = dt.isoformat()
            out["age_min"] = round((now - dt).total_seconds() / 60.0, 1)
        else:
            out["last"] = str(raw)
            out["age_min"] = _minutes_since(raw, now)
        return out

    signals = [
        _sig(
            "시장 관측", "01 observe", observations_db,
            "SELECT MAX(observed_at), COUNT(*) FROM flow_observations", epoch=True,
        ),
        _sig(
            "진입 게이트 판정", "06 risk", runtime_db,
            "SELECT MAX(observed_at), COUNT(*) FROM binding_telemetry",
        ),
        _sig(
            "체결(fill)", "07 execute", runtime_db,
            "SELECT MAX(observed_at), COUNT(*) FROM shadow_account_fills",
        ),
        _sig(
            "관리 판정", "08 manage", learning_db,
            "SELECT MAX(observed_at), COUNT(*) FROM manage_decisions",
        ),
        _sig(
            "계정 리듀서", "06 risk", runtime_db,
            "SELECT MAX(last_reduced_at), COUNT(*) FROM shadow_account_state",
        ),
    ]

    # 오늘(UTC) 산출량 — "오늘 판정 0건"이 화면에 드러나야 한다(대표님이 직접 발견하셔야 했던 갭).
    today = now.strftime("%Y-%m-%d")
    today_counts: dict[str, Any] = {"utc_date": today}
    for key, db, sql in (
        ("gate_decisions", runtime_db,
         "SELECT COUNT(*) FROM binding_telemetry WHERE substr(observed_at,1,10) = ?"),
        ("fills", runtime_db,
         "SELECT COUNT(*) FROM shadow_account_fills WHERE substr(observed_at,1,10) = ?"),
        ("manage_decisions", learning_db,
         "SELECT COUNT(*) FROM manage_decisions WHERE substr(observed_at,1,10) = ?"),
    ):
        today_counts[key] = None
        if not db.exists():
            continue
        try:
            conn = _connect_ro(db)
        except sqlite3.Error:
            continue
        try:
            today_counts[key] = conn.execute(sql, (today,)).fetchone()[0]
        except sqlite3.Error:
            today_counts[key] = None
        finally:
            conn.close()

    # 프로세스 하트비트 — runtime.lock 의 PID 존재 여부. ``os.kill(pid, 0)`` 은 **신호를 보내지 않고**
    # 존재/권한만 검사하는 표준 POSIX probe 다(라이브 프로세스 무영향). 락 파일이 없거나 PID 가
    # 정수가 아니면 "미확인"으로 남긴다 — 살아있다고 단정하지 않는다.
    process: dict[str, Any] = {"pid": None, "alive": None, "source": "runtime.lock", "error": None}
    lock_path = runtime_db.parent / "runtime.lock"
    try:
        pid_txt = lock_path.read_text(encoding="utf-8").strip()
        process["pid"] = int(pid_txt)
    except (OSError, ValueError) as exc:
        process["error"] = f"락 파일 미확인: {exc}"
    if process["pid"]:
        try:
            os.kill(int(process["pid"]), 0)  # 신호 0 = 존재 확인 전용(프로세스 무영향)
            process["alive"] = True
        except ProcessLookupError:
            process["alive"] = False
        except PermissionError:
            process["alive"] = True  # 존재하나 소유자 다름
        except OSError as exc:
            process["error"] = str(exc)

    return {
        "as_of": now.isoformat(),
        "signals": signals,
        "today": today_counts,
        "process": process,
    }


def _read_v3_gate_telemetry(db_path: Path, limit: int = 20) -> dict[str, Any]:
    """``binding_telemetry`` 직독 — 봇이 진입 후보를 승인/거부한 **자기 판정 원문**.

    V2 export 의 "게이트 차단 사유" 패널이 죽으면서 "왜 진입이 0인가"가 화면에서 사라졌다. 이 표는
    그 자리를 V3 원장으로 대체한다 — 사유 문자열은 봇이 기록한 원문 그대로 집계만 한다(재판정 0).
    """
    out: dict[str, Any] = {
        "available": False, "reason": None, "total": 0,
        "by_decision": [], "by_reason": [], "by_cell": [], "by_regime": [],
        "recent": [], "db_path": str(db_path),
    }
    if not db_path.exists():
        out["reason"] = "V3 runtime 대기 — effect store(runtime.sqlite3) 미생성."
        return out
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    try:
        out["total"] = conn.execute("SELECT COUNT(*) FROM binding_telemetry").fetchone()[0]
        out["by_decision"] = [
            {"decision": r[0], "count": r[1]}
            for r in conn.execute(
                "SELECT decision, COUNT(*) FROM binding_telemetry GROUP BY decision "
                "ORDER BY 2 DESC"
            )
        ]
        out["by_reason"] = [
            {"reasons": r[0], "count": r[1]}
            for r in conn.execute(
                "SELECT reasons, COUNT(*) FROM binding_telemetry GROUP BY reasons "
                "ORDER BY 2 DESC LIMIT 12"
            )
        ]
        # 레짐 = 봇이 셀 키에 **직접 기록한** regime 축(O5 MarketConditionSet 판정 결과의 원문).
        # 별도 regime 원장이 없으므로 이것이 "봇이 지금 어떤 국면으로 보고 있나"의 유일한 durable
        # 흔적이다. 재분류·재판정 없이 최근 판정의 regime 값을 세어 인용만 한다.
        for r in conn.execute(
            "SELECT cell_key, COUNT(*) AS n, MAX(observed_at) AS last_at "
            "FROM binding_telemetry GROUP BY cell_key ORDER BY 2 DESC LIMIT 200"
        ):
            try:
                ck = json.loads(r["cell_key"])
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(ck, dict):
                continue
            out["by_cell"].append({
                "strategy_id": ck.get("strategy_id"), "regime": ck.get("regime"),
                "side": ck.get("side"), "style": ck.get("style"),
                "count": r["n"], "last_at": r["last_at"],
            })
        reg: dict[str, dict[str, Any]] = {}
        for c_ in out["by_cell"]:
            key = str(c_.get("regime"))
            slot = reg.setdefault(key, {"regime": c_.get("regime"), "count": 0, "last_at": None})
            slot["count"] += int(c_.get("count") or 0)
            if slot["last_at"] is None or str(c_.get("last_at") or "") > str(slot["last_at"]):
                slot["last_at"] = c_.get("last_at")
        out["by_regime"] = sorted(reg.values(), key=lambda d: -d["count"])
        for r in conn.execute(
            "SELECT cell_key, decision, reasons, arming_state, observed_at "
            "FROM binding_telemetry ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit or 20), 200)),),
        ):
            cell = r["cell_key"]
            try:
                parsed = json.loads(cell)
            except (json.JSONDecodeError, TypeError):
                parsed = {}
            out["recent"].append({
                "ts": r["observed_at"],
                "decision": r["decision"],
                "reasons": r["reasons"],
                "arming_state": r["arming_state"],
                "strategy_id": parsed.get("strategy_id") if isinstance(parsed, dict) else None,
                "regime": parsed.get("regime") if isinstance(parsed, dict) else None,
                "side": parsed.get("side") if isinstance(parsed, dict) else None,
                "style": parsed.get("style") if isinstance(parsed, dict) else None,
            })
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    finally:
        conn.close()
    out["available"] = True
    if not out["total"]:
        out["reason"] = "게이트 판정 기록 없음 — 진입 후보 평가 대기."
    return out


def _read_v3_observations(db_path: Path) -> dict[str, Any]:
    """``flow_observations`` 직독 — 심볼별 **최신 파생 플로우 관측**(봇이 실제로 읽은 값).

    스키마 실확인(observations.sqlite3): ``symbol · observed_at(REAL epoch) · open_interest ·
    mark_price · taker_ratio · taker_event_time · funding_rate · funding_event_time``.
    관찰 탭의 죽은 V2 집중관찰 카드가 채우지 못하는 자리에, **봇이 실제로 수집한 값만** 붙인다.
    NULL 컬럼은 NULL 그대로 둔다(대체값 날조 금지 — 0-A).
    """
    out: dict[str, Any] = {
        "available": False, "reason": None, "symbols": [],
        "total_rows": 0, "db_path": str(db_path),
    }
    if not db_path.exists():
        out["reason"] = "V3 관측 원장(observations.sqlite3) 미생성."
        return out
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    now = datetime.now(timezone.utc)
    try:
        out["total_rows"] = conn.execute("SELECT COUNT(*) FROM flow_observations").fetchone()[0]
        # 심볼별 최신 1행 = MAX(observed_at) 기준 self-join 없이 GROUP BY 최대값 행 선택.
        for r in conn.execute(
            "SELECT symbol, observed_at, open_interest, mark_price, taker_ratio, "
            "taker_event_time, funding_rate, funding_event_time FROM flow_observations "
            "WHERE (symbol, observed_at) IN "
            "(SELECT symbol, MAX(observed_at) FROM flow_observations GROUP BY symbol) "
            "ORDER BY symbol"
        ):
            try:
                dt = datetime.fromtimestamp(float(r["observed_at"]), timezone.utc)
                iso, age = dt.isoformat(), round((now - dt).total_seconds() / 60.0, 1)
            except (TypeError, ValueError, OSError):
                iso, age = None, None
            out["symbols"].append({
                "symbol": r["symbol"],
                "observed_at": iso,
                "age_min": age,
                "mark_price": r["mark_price"],
                "open_interest": r["open_interest"],
                "taker_ratio": r["taker_ratio"],
                "funding_rate": r["funding_rate"],
            })
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    finally:
        conn.close()
    out["available"] = True
    if not out["symbols"]:
        out["reason"] = "관측 기록 없음 — observe 루프 대기."
    return out


def _read_v3_calibration(db_path: Path) -> dict[str, Any]:
    """``calibration.sqlite3`` 직독 — 셀(전략×레짐×방향×스타일) 졸업 현황.

    스키마 실확인: ``calibration_observations``(실현 표본) · ``calibration_transitions``(상태 전이) ·
    ``calibration_monotonicity``(단조성 PROOF) · ``calibration_metadata``(digest).
    2026-07-21 실측 = 표본 1행 · 전이 0 · PROOF 0 → **졸업 셀 0**. 이는 결함이 아니라
    ``ticks.py:_run_calibration_sync`` 주석대로 monotonicity PROOF 러너가 아직 미배선이라
    모든 셀이 fail-closed 로 미졸업 상태인 것이다. 화면은 이 사실을 그대로 인용한다(각색 금지).
    """
    out: dict[str, Any] = {
        "available": False, "reason": None, "observations": 0,
        "transitions": 0, "monotonicity_proofs": 0, "graduated_cells": [],
        "recent_observations": [], "db_path": str(db_path),
    }
    if not db_path.exists():
        out["reason"] = "V3 캘리브레이션 원장(calibration.sqlite3) 미생성."
        return out
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    try:
        out["observations"] = conn.execute(
            "SELECT COUNT(*) FROM calibration_observations").fetchone()[0]
        out["transitions"] = conn.execute(
            "SELECT COUNT(*) FROM calibration_transitions").fetchone()[0]
        out["monotonicity_proofs"] = conn.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity WHERE verified = 1").fetchone()[0]
        for r in conn.execute(
            "SELECT strategy_id, regime, side, style, state, observed_at "
            "FROM calibration_transitions ORDER BY id DESC LIMIT 20"
        ):
            out["graduated_cells"].append({
                "strategy_id": r["strategy_id"], "regime": r["regime"],
                "side": r["side"], "style": r["style"],
                "state": r["state"], "observed_at": r["observed_at"],
            })
        for r in conn.execute(
            "SELECT strategy_id, regime, side, style, net_r, cost_r, opened_at, observed_at "
            "FROM calibration_observations ORDER BY observed_at DESC LIMIT 20"
        ):
            out["recent_observations"].append({
                "strategy_id": r["strategy_id"], "regime": r["regime"],
                "side": r["side"], "style": r["style"],
                "net_r": r["net_r"], "cost_r": r["cost_r"],
                "opened_at": r["opened_at"], "observed_at": r["observed_at"],
            })
    except sqlite3.Error as exc:
        out["reason"] = f"읽기 실패(fail-soft): {exc}"
        return out
    finally:
        conn.close()
    out["available"] = True
    if not out["observations"]:
        out["reason"] = "캘리브레이션 표본 없음 — 청산 완료 포지션 누적 대기."
    elif not out["transitions"]:
        out["reason"] = (
            f"표본 {out['observations']}건 누적, 졸업 셀 0 — 단조성 PROOF 러너 미배선으로 "
            "모든 셀이 fail-closed(미졸업) 상태."
        )
    return out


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
    """소스 없음 상태의 system 블록 — **안전 표시는 절대 정상값으로 폴백하지 않는다.**

    2026-07-21 사고: 여기서 ``kill_switch_active=False`` 를 고정 반환한 탓에, 라이브 authority 가
    ``kill_entries=1``(진입 전면 차단)인데도 헤더가 초록 "kill off" 로 표시됐다. offline 은
    "kill 이 꺼져 있다"가 아니라 "**모른다**"이므로 ``None``(미확인)으로 되돌린다. 화면은 V3
    authority 직독(``/api/crypto/v3_status``)을 1차 소스로 쓰고, 그마저 실패하면 회색 "미확인"을
    띄운다 — 초록으로 안심시키지 않는다.
    """
    return {
        "loop_running": False,
        "pid": None,
        "cpu_pct": None,
        "etime": None,
        "state_age_min": None,
        # None = 미확인(≠ 비활성). 소비자는 truthiness 가 아니라 `is True/is False` 로 판정할 것.
        "kill_switch_active": None,
        "kill_switch_reason": None,
        "kill_switch_mode": None,
        "kill_switch_source": None,
        "trading_mode": "unknown",
        "active_preset": "unknown",
        "updated_at_utc": None,
        "data_source_available": False,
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

    # V2 은퇴(2026-07-20): symbol_base 로더(trade/)와 base 데이터(data/observe/symbol_base)가
    # 모두 삭제됨 → HTF base 강화는 소스가 없다(관측 패널은 V3 원장 직독으로 대체). 빈 dict 유지.
    bases: dict[str, dict[str, Any]] = {}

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
    # 구 문구("집중관찰=HTF 베이스(디스크 캐시 합성)+유력전략 오버레이")는 2026-07-21 기준 거짓이다:
    # V2 purge 로 symbol_base 로더와 data/observe/symbol_base 가 함께 삭제돼 ``bases`` 는 항상 빈
    # dict 이고 합성되는 베이스가 없다. 실제 대체 소스(V3 flow_observations)를 가리키게 정정한다.
    note = str(op.get("note") or "")
    if "flow_observations" not in note:
        op["note"] = (
            (note + " · " if note else "")
            + "HTF 베이스 합성 불가(V2 symbol_base 캐시 삭제) — 라이브 관측은 "
              "V3 flow_observations 직독(/api/crypto/v3_status)"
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
                "status": "소스 없음",
                "action": None,
                # "스캔 대기"/"WATCH" 는 봇이 관망 중이라는 *판정*처럼 읽힌다 — 실제로는 판정을
                # 실어나르던 소스가 없어진 것이므로 그 사실만 적는다(봇 사고의 거울 · 날조 금지).
                "thesis": [_DEAD_SOURCE_NOTE],
                "reason": [],
                "dead_source": True,
            }
            for s in focus
        ],
        "by_symbol_extra": [],
        "note": _DEAD_SOURCE_NOTE,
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
        # 화면이 "이 응답 전체가 죽은 소스"임을 한 곳에서 판정할 수 있게 명시 플래그를 싣는다.
        # (개별 패널의 blank_reason 만으로는 헤더·요약 위젯이 offline 을 정상으로 오독한다.)
        "data_source": {
            "available": False,
            "retired": "crypto_dashboard.v2 (V2 bot export)",
            "retired_at": _V2_V3_CUTOVER_DATE,
            "reason": reason,
            "note": _DEAD_SOURCE_NOTE,
            "live_alternatives": [
                "/api/crypto/v3_status (kill authority · 생존신호 · 게이트 텔레메트리 · 관측 · 캘리브레이션)",
                "/api/crypto/v3_account (잔고 · 열린 포지션 · 청산 · PnL)",
                "/api/crypto/v3_decisions (관리 판정 저널)",
            ],
        },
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
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "guards_state": {
            "duplicate": None, "correlation": None, "concurrent": None,
            "margin": None, "approx": True,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "daily_bias": {
            "verdict": None, "confidence": None, "score": None, "reasons": [],
            "caution_windows": [], "generated_at": None, "components": {},
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "news": {
            "items": [], "generated_at_utc": None,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "freq_kill": {
            "recent": None, "threshold": None, "window_min": None,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "market_brief": {
            "us_indices": None, "macro_events": [], "earnings_events": [],
            "social_events": [], "upcoming": [], "generated_at_utc": None,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "desk_brief": {
            "market_thesis": None, "us_impact_on_crypto": None, "event_watch": None,
            "news_notes": [], "caveats": None, "model": None, "generated_at_utc": None,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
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

    def v3_status(self) -> dict[str, Any]:
        """V3 runtime 의 **진실 상태** — kill authority · 생존신호 · 게이트 · 관측 · 캘리브레이션.

        V2 export 소멸로 영구 offline 이 된 안전·상태 표시를 대체하는 1차 소스다. 모든 값은 V3
        durable store 를 ``mode=ro`` 로 직독한 원문 인용이며, 재판정·보간·기본값 폴백이 없다
        (v3_decisions / v3_account 와 동일 계약 — auto_trade import 0).

        ``kill`` 은 특히 **실패해도 "비활성"으로 폴백하지 않는다** — 읽지 못하면
        ``available=False`` 로 "미확인"을 표시하게 두는 것이 유일하게 안전한 처리다.
        """
        runtime_db = _v3_runtime_db_path()
        learning_db = _v3_learning_db_path()
        obs_db = _v3_observations_db_path()
        cal_db = _v3_calibration_db_path()

        kill: dict[str, Any]
        if not runtime_db.exists():
            kill = {
                "available": False,
                "reason": "V3 runtime 대기 — effect store(runtime.sqlite3) 미생성. "
                          "kill 상태를 확인할 수 없습니다(비활성이라는 뜻이 아닙니다).",
            }
        else:
            ok, data, err = _read_v3_kill(runtime_db)
            kill = (
                {"available": True, "reason": None, **data} if ok
                else {
                    "available": False,
                    "reason": f"kill authority 읽기 실패(fail-soft): {err} — "
                              "상태 미확인(비활성이라는 뜻이 아닙니다).",
                }
            )
        kill["db_path"] = str(runtime_db)

        return {
            "kill": kill,
            "liveness": _read_v3_liveness(runtime_db, learning_db, obs_db),
            "gate_telemetry": _read_v3_gate_telemetry(runtime_db),
            "scenarios": _read_v3_scenarios(runtime_db),
            "observations": _read_v3_observations(obs_db),
            "calibration": _read_v3_calibration(cal_db),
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
