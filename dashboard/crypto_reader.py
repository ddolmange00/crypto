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

import bisect
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

# 봇의 순수-계산 모듈(observe/macro_calendar·level_regime)을 SSOT 로 import 하기 위해
# ``00_auto_trade/src`` 를 경로에 얹는다. 이 리더의 소비자(데스크 :9103·LLM 스크립트)는 프로젝트
# 루트에서 뜨는데 그 경로엔 auto_trade 가 없어, 이 삽입이 없으면 _build_upcoming_macro_events /
# _build_macro_calendar / _level_regime_cell 의 ``from auto_trade... import`` 가 전부 조용히 실패
# (fail-soft [])해 **주요 일정·달력이 항상 빈칸**이었다(2026-07-23 실측 — 조용한 폴백=거짓 정상).
# V3 durable STORE 는 여전히 sqlite 직독(이 경로와 무관 — 결합 아님). 순수-계산만 봇 모듈 재사용.
_AUTO_TRADE_SRC = Path(__file__).resolve().parents[1] / "00_auto_trade" / "src"
if _AUTO_TRADE_SRC.is_dir() and str(_AUTO_TRADE_SRC) not in sys.path:
    sys.path.insert(0, str(_AUTO_TRADE_SRC))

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
# (``auto_trade.storage.decision_journal.SqliteDecisionJournal`` → ``manage_decisions`` 테이블).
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

    필드는 저널 스키마(``auto_trade.position.journal.ManageDecisionRecord``)를 그대로 옮긴다 —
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
    corrupt = 0
    for row in rows:
        try:
            rec = json.loads(row["record_json"])
        except (json.JSONDecodeError, TypeError, IndexError, KeyError):
            corrupt += 1  # 손상 행은 건너뜀(표시 레이어 — 저널 무결 판정은 V3 소관)
            continue
        if isinstance(rec, dict):
            out.append(_v3_decision_view(rec))
        else:
            corrupt += 1
    # codex T2 S2: 손상을 조용히 삼키면 "관리 판정 기록 없음"과 "전 행 손상"이 같은 화면이
    # 된다 — 손상이 있으면 err 에 개수를 실어 표면화한다(ok 는 유지: 읽기 자체는 성공).
    err = f"손상 record_json {corrupt}건 건너뜀 (조회 {len(rows)}행 중)" if corrupt else None
    return True, out, err


# ── V3 shadow account 직독 (runtime.sqlite3 · effect store · read-only) ──────
# V3 runtime 은 paper-shadow 체결 진실을 effect store(runtime.sqlite3)에 durable 하게 적재한다
# (``auto_trade.storage.effect_store``). 대시보드는 이 store 를 mode=ro 로 직접 열어 V3 매매현황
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
# effect store enum 문자열 값 — auto_trade.execution.models(OrderAction/OrderKind/WorkingType) 및
# auto_trade.execution.lifecycle(ExecutionStatus)에서 직접 확인해 리터럴 고정(stdlib 직독이라 import 불가).
_OA_ENTRY, _OA_ADD, _OA_REDUCE, _OA_PROTECT = "entry", "add", "reduce", "protect"
_OK_STOP, _OK_TP = "stop_market", "take_profit_market"
_WT_CONTRACT = "CONTRACT_PRICE"
_ES_NEW, _ES_PARTIAL = "new", "partially_filled"


def _v3_risk_decisions_db_path() -> Path:
    """V3 06 리스크 판정 원장 DB 경로 — 동일 규칙(``<data_dir>/risk_decisions.sqlite3``)."""
    override = os.environ.get("CRYPTO_V3_RISK_DECISIONS_DB")
    if override:
        return Path(override)
    return _v3_runtime_db_path().parent / "risk_decisions.sqlite3"


def _v3_scan_dispositions_db_path() -> Path:
    """V3 scan 분모 원장 DB 경로 — 동일 규칙(``<data_dir>/scan_dispositions.sqlite3``)."""
    override = os.environ.get("CRYPTO_V3_SCAN_DISPOSITIONS_DB")
    if override:
        return Path(override)
    return _v3_runtime_db_path().parent / "scan_dispositions.sqlite3"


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
# SSOT = ``auto_trade.position.intent.DUST_RESIDUAL_FRACTION`` (manage/intent.py:74) = 1e-4:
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
_DUST_SOURCE = "auto_trade.position.intent.DUST_RESIDUAL_FRACTION (manage/intent.py:74)"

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
# 2026-07-21 갱신(대표님 지적 "이름만 바꾸고 넘어간 것 아니냐"): 이 곡선은 여전히 **실현손익만**
# 세므로 TWR 이 아니다 — 그 사실은 유지한다. 다만 "미실현 시계열이 없어서 불가"는 더 이상 참이
# 아니다: 체결 원장 재생 + 관측 마크로 시가평가 곡선을 만들었고(``_build_mtm_equity``), 입출금이
# 실측 0 이라 그 곡선의 수익률이 곧 TWR 이다. 즉 **결함은 라벨이 아니라 곡선이었고, 곡선을 채웠다.**
# 이 곡선은 "청산된 것만 본 성과"라는 별개 정보로 남겨 시가평가 곡선과 나란히 비교한다.
_GROWTH_NOT_TWR_NOTE = (
    "TWR 아님 — 이 곡선은 **실현손익만** 셉니다(미실현 제외)라 포지션 보유 중 평평합니다. "
    "미실현을 포함한 실제 자산 경로와 TWR 은 '시가평가 자산곡선'을 보십시오."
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


# ══ 시가평가(mark-to-market) 자산곡선 ═══════════════════════════════════════════════
# 대표님 2026-07-21 지적: "문제를 채우려는게 아니라 이름 바꿔서 넘어갔다? 둘중 뭐가 더 성과그래프로
# 좋은지 비교 후에 한거 맞아?" — 직전 슬라이스는 TWR 을 계산 못 한다며 라벨만 "누적 실현손익"으로
# 바꿨다. 거짓 라벨을 걷은 것은 맞으나 **문제(미실현이 곡선에 없다)는 그대로 남았다**. 실현손익만
# 세는 곡선은 봇이 winner 를 며칠 들고 있는 동안 평평하고, 지금도 열린 포지션 2개의 손익이 곡선
# 밖에 있다. 그래서 여기서 곡선 자체를 채운다.
#
# **이 곡선은 대시보드가 발명한 지표가 아니다 — 봇 자신의 자산 정의를 그대로 재생한 것이다.**
#   SSOT = ``auto_trade.risk.portfolio_reducer.PortfolioReducer._reduce_account``
#          (risk/portfolio_reducer.py:206-209)
#            unrealized = Σ quantity × (mark − entry) × (LONG +1 / SHORT −1)   ← :409-411
#            equity     = cash_balance + funding_pnl + unrealized              ← :209
#            drawdown   = (peak − equity) / peak                               ← :268
#   봇은 이 equity 를 ``shadow_account_state.last_equity`` 로 적재하지만 **최신 1점만** 남긴다
#   (시계열 없음). 곡선을 그리려면 과거 시점의 equity 가 필요하므로, 체결 원장으로 시점별 포지션을
#   재구성하고 같은 시점의 관측 마크로 평가한다 — 공식·부호·항목은 위 SSOT 그대로다(재판정 0).
#
# **재구성이 맞다는 증거를 화면에 낸다(믿어달라 금지).** 마지막 시점의 재구성 결과를 봇의 durable
# 사실과 대조해 잔차를 그대로 노출한다(``reconstruction_check``):
#   ① 재구성 수량·평단 vs ``shadow_account_positions``  ② 재구성 현금 vs ``cash_balance``
#   ③ 재구성 equity   vs ``last_equity``
# 잔차가 부동소수 오차(1e-6)를 넘으면 화면이 "검증 실패"로 표시한다 — 곡선을 조용히 그리지 않는다.
_MTM_GRID_MIN_STEP_SEC = 300.0   # 마크 관측 간격 ~30초 → 5분 격자면 정보 손실 없이 충분(과표집 방지)
_MTM_MAX_POINTS = 600            # 페이로드·렌더 상한. 구간이 길어지면 격자를 넓혀 이 상한을 지킨다
_MTM_RECON_TOL = 1e-6            # 재구성 잔차 허용치(부동소수 누적 오차 수준)
_MTM_OPEN_QTY_EPS = 1e-12        # 이 수량 이하는 청산 완료로 본다(먼지 잔량 부동소수)
_MTM_MARK_LOOKBACK_SEC = 7200.0  # 첫 체결 이 초 전부터 마크를 읽는다(구간 밖 무한 스캔 방지 +
                                 # 체결 직전 마크로 covers_all_fills 를 정직 판정할 여유)
_MTM_EQUITY_SOURCE = (
    "auto_trade.risk.portfolio_reducer:206-209 (equity = cash + funding + unrealized) · "
    "동:409-411 (unrealized = qty × (mark − entry) × side)"
)
_MTM_OPEN_ACTIONS = ("entry", "add")


def _row_get(row: sqlite3.Row | None, key: str, default: Any = None) -> Any:
    """``sqlite3.Row`` 안전 접근 — 컬럼이 없으면 ``default``(스키마 세대차 fail-soft).

    ``row[key]`` 는 없는 컬럼에서 ``IndexError`` 를 던진다. 리더가 새 컬럼(``last_equity`` 등)을
    읽기 시작해도 구 스키마 DB 에서 죽지 않게 한다 — 없는 값은 "미확인"으로 남긴다.
    """
    if row is None:
        return default
    try:
        return row[key] if key in row.keys() else default
    except (IndexError, sqlite3.Error):
        return default


def _json_list(raw: Any) -> list[Any]:
    """JSON 배열 컬럼 → 파이썬 list(손상/NULL → 빈 리스트). 표시 레이어 fail-soft."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _per_unit_risk(
    initial_risk_cash: Any, initial_quantity: Any, columns_present: bool = True,
) -> tuple[float | None, str | None]:
    """진입 1단위당 위험(= R 한 칸의 가격 폭) — 봇의 favorable_R 분모와 **같은 식**.

    SSOT = ``auto_trade.app.manage_execution._favorable_r`` (manage_execution.py:315-318):
    ``stop_distance = initial_risk_cash / initial_quantity``, 둘 다 ENTRY order fact 의 불변값
    (effect_store.py:6292-6307). 분모를 못 만들면 **0 을 지어내지 않고** ``(None, 사유)`` 로 낸다 —
    호출부는 R 환산 칸을 비우고 그 사유를 그대로 표시한다(빈칸에 사유 없는 침묵 금지).
    """
    if not columns_present:
        return None, "구 스키마 — execution_order_facts 에 initial_risk_cash/order_quantity 없음"
    if initial_risk_cash is None or initial_quantity is None:
        return None, "진입 주문 사실에 위험분모(initial_risk_cash/order_quantity) 미기록"
    try:
        risk = float(initial_risk_cash)
        qty = float(initial_quantity)
    except (TypeError, ValueError):
        return None, "위험분모가 숫자가 아님(원장 값 손상)"
    if not (math.isfinite(risk) and math.isfinite(qty)) or risk <= 0 or qty <= 0:
        return None, "위험분모 비양수 — 봇도 이 포지션의 R 을 산출하지 않습니다"
    return risk / qty, None


def _mtm_symbol_of(position_id: str) -> str:
    """``scenario-<id>:leg1:<SYMBOL>:<side>`` → ``<SYMBOL>``(형식 불일치 → 빈 문자열)."""
    parts = str(position_id or "").split(":")
    return parts[2] if len(parts) >= 4 else ""


def _mtm_iso_to_epoch(value: Any) -> float | None:
    dt = _parse_ts(value)
    return dt.timestamp() if dt is not None else None


def _read_mark_series(
    db_path: Path, symbols: set[str], since_ts: float | None = None,
) -> tuple[dict[str, tuple[list[float], list[float]]], str | None]:
    """심볼별 마크가 **시계열** — ``flow_observations`` 직독(read-only, fail-soft).

    ``_read_v3_marks`` 는 최신 1점만 본다(열린 포지션 표시용). 곡선은 과거 시점 평가가 필요하므로
    구간을 시간순으로 읽는다. 필요한 심볼만(``symbols``) + 거래 구간 이후만(``since_ts``) 조회해,
    관측 원장이 수개월치로 커져도 스캔 비용이 **곡선 구간에 비례**하도록 묶는다(무한 성장 방지).
    반환 = ``({symbol: (ts[], price[])}, 실패사유|None)``.
    """
    out: dict[str, tuple[list[float], list[float]]] = {}
    if not symbols:
        return out, None
    if not db_path.exists():
        return out, f"관측 원장 없음({db_path.name}) — 마크 시계열 미적재"
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        return out, f"관측 원장 열기 실패: {exc}"
    placeholders = ",".join("?" for _ in symbols)
    params: list[Any] = sorted(symbols)
    floor_clause = ""
    if since_ts is not None:
        floor_clause = "AND observed_at >= ? "
        params.append(float(since_ts))
    try:
        rows = conn.execute(
            f"SELECT symbol, observed_at, mark_price FROM flow_observations "  # noqa: S608 - 자리표시자만 보간
            f"WHERE mark_price IS NOT NULL AND symbol IN ({placeholders}) {floor_clause}"
            "ORDER BY observed_at",
            tuple(params),
        ).fetchall()
    except sqlite3.Error as exc:
        return out, f"관측 원장 조회 실패: {exc}"
    finally:
        conn.close()
    for r in rows:
        try:
            ts, px = float(r["observed_at"]), float(r["mark_price"])
        except (TypeError, ValueError):
            continue
        if px <= 0:
            continue
        slot = out.setdefault(str(r["symbol"]), ([], []))
        slot[0].append(ts)
        slot[1].append(px)
    return out, None


def _mark_at(series: tuple[list[float], list[float]] | None, t: float) -> float | None:
    """시각 ``t`` **이하**의 마지막 마크가 — 미래 마크를 끌어오지 않는다(lookahead 금지).

    ``t`` 이전 마크가 하나도 없으면 ``None``(미확인) — 가장 가까운 미래값으로 메우지 않는다.
    """
    if not series or not series[0]:
        return None
    i = bisect.bisect_right(series[0], t) - 1
    return series[1][i] if i >= 0 else None


def _build_mtm_equity(
    conn: sqlite3.Connection,
    obs_db: Path,
    seed: float | None,
    live_positions: list[dict[str, Any]],
    durable_cash: float | None,
    durable_last_equity: float | None,
) -> dict[str, Any]:
    """미실현 포함 **시가평가 자산곡선** + 시가평가 기준 최대낙폭 + TWR 판정.

    절차(전부 봇 원장의 확정 사실 + 산술):
      1. ``shadow_account_fills`` 전건을 시간순으로 재생해 **시점별 포지션 상태**(수량·평단)와
         현금(= seed + Σrealized_pnl − Σfee_quote — 봇의 ``cash_balance`` 분해와 동일)을 만든다.
      2. 격자 시각마다 그 시점 **이하**의 마지막 관측 마크로 미실현을 평가한다(lookahead 없음).
      3. equity = 현금 + 미실현. 고점 대비 낙폭을 같은 격자에서 산출한다.

    한계는 숨기지 않고 ``meta`` 로 낸다: 곡선은 **마크 시계열이 시작된 시각부터만** 존재한다.
    그 이전 체결이 있으면 그 구간은 재구성 불가이므로 ``covers_all_fills=False`` 와 사유를 낸다.
    """
    meta: dict[str, Any] = {
        "available": False,
        "reason": None,
        "equity_formula_source": _MTM_EQUITY_SOURCE,
        "grid_step_sec": None,
        "starts_at": None,
        "ends_at": None,
        "first_fill_at": None,
        "covers_all_fills": None,
        "coverage_note": None,
    }
    empty = {"curve": [], "meta": meta, "reconstruction_check": {}, "twr": {}}
    if not seed or float(seed) <= 0:
        meta["reason"] = "시드(seed_equity) 미확인 — 자산곡선을 만들 수 없습니다."
        return empty
    seed_f = float(seed)

    try:
        fills = conn.execute(
            "SELECT position_id, action, side, quantity, price, realized_pnl, fee_quote, "
            "observed_at FROM shadow_account_fills ORDER BY observed_at"
        ).fetchall()
    except sqlite3.Error as exc:
        meta["reason"] = f"체결 원장 조회 실패(fail-soft): {exc}"
        return empty
    if not fills:
        meta["reason"] = "체결 기록 없음 — 자산곡선은 첫 체결 이후 생성됩니다."
        return empty

    events: list[dict[str, Any]] = []
    symbols: set[str] = set()
    for f in fills:
        ts = _mtm_iso_to_epoch(f["observed_at"])
        if ts is None:
            continue
        sym = _mtm_symbol_of(f["position_id"])
        if sym:
            symbols.add(sym)
        events.append({
            "ts": ts, "position_id": f["position_id"], "action": str(f["action"] or ""),
            "side": str(f["side"] or "").lower(), "symbol": sym,
            "qty": float(f["quantity"] or 0.0), "price": float(f["price"] or 0.0),
            "realized": float(f["realized_pnl"] or 0.0), "fee": float(f["fee_quote"] or 0.0),
        })
    if not events:
        meta["reason"] = "체결 시각을 해석할 수 없습니다(observed_at 형식 불일치)."
        return empty
    events.sort(key=lambda e: e["ts"])
    meta["first_fill_at"] = datetime.fromtimestamp(
        events[0]["ts"], timezone.utc
    ).isoformat()

    series, mark_err = _read_mark_series(
        obs_db, symbols, since_ts=events[0]["ts"] - _MTM_MARK_LOOKBACK_SEC,
    )
    if not series:
        meta["reason"] = mark_err or (
            "보유 심볼의 마크 시계열이 없습니다 — 시가평가 불가(미실현을 지어내지 않습니다)."
        )
        return empty

    mark_start = min(s[0][0] for s in series.values() if s[0])
    mark_end = max(s[0][-1] for s in series.values() if s[0])
    start = mark_start
    end = max(mark_end, events[-1]["ts"])
    if end <= start:
        meta["reason"] = "마크 관측 구간이 비어 있습니다(시작≥끝)."
        return empty

    span = end - start
    step = max(_MTM_GRID_MIN_STEP_SEC, span / _MTM_MAX_POINTS)
    grid = [start + i * step for i in range(int(span // step) + 1)]
    if grid[-1] < end:
        grid.append(end)

    covers = mark_start <= events[0]["ts"]
    meta.update({
        "grid_step_sec": round(step, 1),
        "starts_at": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "ends_at": datetime.fromtimestamp(end, timezone.utc).isoformat(),
        "mark_series_start": datetime.fromtimestamp(mark_start, timezone.utc).isoformat(),
        "covers_all_fills": covers,
        "coverage_note": (
            "마크 시계열이 첫 체결보다 먼저 시작 — 전 체결 구간 재구성 완료."
            if covers else
            "⚠️ 마크 시계열이 첫 체결보다 늦게 시작 — 그 이전 구간은 재구성 불가라 곡선에 없습니다."
        ),
        "symbols": sorted(symbols),
    })

    positions: dict[str, dict[str, Any]] = {}
    realized_sum = fee_sum = 0.0
    curve: list[dict[str, Any]] = []
    idx = 0
    peak = None
    max_dd = 0.0
    cash_peak = None
    cash_max_dd = 0.0
    gap_points = 0
    for t in grid:
        while idx < len(events) and events[idx]["ts"] <= t:
            e = events[idx]
            idx += 1
            realized_sum += e["realized"]
            fee_sum += e["fee"]
            slot = positions.setdefault(
                e["position_id"],
                {"qty": 0.0, "avg": 0.0, "side": e["side"], "symbol": e["symbol"]},
            )
            if e["action"] in _MTM_OPEN_ACTIONS:
                new_qty = slot["qty"] + e["qty"]
                slot["avg"] = (
                    (slot["avg"] * slot["qty"] + e["price"] * e["qty"]) / new_qty
                    if new_qty > 0 else e["price"]
                )
                slot["qty"] = new_qty
            else:
                # 축소·보호청산은 평단을 바꾸지 않는다(실현손익은 위에서 이미 반영).
                slot["qty"] = max(0.0, slot["qty"] - e["qty"])
        cash = seed_f + realized_sum - fee_sum
        unrealized = 0.0
        missing = False
        for slot in positions.values():
            if slot["qty"] <= _MTM_OPEN_QTY_EPS:
                continue
            mark = _mark_at(series.get(slot["symbol"]), t)
            if mark is None:
                missing = True
                continue
            move = mark - slot["avg"]
            unrealized += slot["qty"] * (move if slot["side"] == "long" else -move)
        if missing:
            gap_points += 1
        equity = cash + unrealized
        peak = equity if peak is None else max(peak, equity)
        dd = (equity / peak - 1.0) * 100.0 if peak > 0 else 0.0
        max_dd = min(max_dd, dd)
        cash_peak = cash if cash_peak is None else max(cash_peak, cash)
        cash_dd = (cash / cash_peak - 1.0) * 100.0 if cash_peak > 0 else 0.0
        cash_max_dd = min(cash_max_dd, cash_dd)
        curve.append({
            "ts": datetime.fromtimestamp(t, timezone.utc).isoformat(),
            "equity": round(equity, 6),
            "realized_equity": round(cash, 6),
            "unrealized": round(unrealized, 6),
            "equity_pct": round((equity / seed_f - 1.0) * 100.0, 4),
            "realized_pct": round((cash / seed_f - 1.0) * 100.0, 4),
            "drawdown_pct": round(dd, 4),
            "mark_gap": missing,
        })

    # ── 재구성 검증 — 봇의 durable 사실과 대조한 **잔차를 그대로 노출**한다 ──
    recon_rows: list[dict[str, Any]] = []
    live_by_id = {str(p.get("position_id")): p for p in live_positions}
    open_recon = {
        pid: s for pid, s in positions.items() if s["qty"] > _MTM_OPEN_QTY_EPS
    }
    for pid in sorted(set(live_by_id) | set(open_recon)):
        live = live_by_id.get(pid) or {}
        rec = open_recon.get(pid) or {}
        try:
            dq = abs(float(rec.get("qty") or 0.0) - float(live.get("qty") or 0.0))
        except (TypeError, ValueError):
            dq = None
        try:
            de = abs(float(rec.get("avg") or 0.0) - float(live.get("entry_price") or 0.0))
        except (TypeError, ValueError):
            de = None
        recon_rows.append({
            "position_id": pid,
            "recon_qty": rec.get("qty"), "live_qty": live.get("qty"), "qty_residual": dq,
            "recon_entry": rec.get("avg"), "live_entry": live.get("entry_price"),
            "entry_residual": de,
            "match": bool(dq is not None and de is not None and dq <= _MTM_RECON_TOL
                          and de <= _MTM_RECON_TOL),
        })
    final_cash = seed_f + realized_sum - fee_sum
    final_equity = curve[-1]["equity"] if curve else None
    cash_residual = (
        abs(final_cash - float(durable_cash)) if durable_cash is not None else None
    )
    equity_residual = (
        abs(float(final_equity) - float(durable_last_equity))
        if final_equity is not None and durable_last_equity is not None else None
    )
    positions_ok = all(r["match"] for r in recon_rows) if recon_rows else True
    cash_ok = cash_residual is not None and cash_residual <= _MTM_RECON_TOL
    verified = bool(positions_ok and cash_ok)
    reconstruction_check = {
        "verified": verified,
        "tolerance": _MTM_RECON_TOL,
        "positions": recon_rows,
        "cash": {
            "reconstructed": round(final_cash, 8),
            "durable": durable_cash,
            "residual": cash_residual,
            "ok": cash_ok,
            "durable_source": "shadow_account_state.cash_balance",
        },
        "equity": {
            "reconstructed": final_equity,
            "durable": durable_last_equity,
            "residual": equity_residual,
            # last_equity 는 봇이 **마지막 리듀서 tick 시점**에 적은 값이고 곡선 끝점은 **마지막 마크
            # 시각**이라 두 시점이 다를 수 있다 → 잔차는 참고용이며 verified 판정에 넣지 않는다.
            "note": "봇 last_equity 는 마지막 리듀서 tick 시점 · 곡선 끝점은 마지막 마크 시점 "
                    "(시점 차이만큼 정상적으로 다를 수 있어 판정에서 제외)",
            "durable_source": "shadow_account_state.last_equity",
        },
        "note": (
            "체결 원장만으로 재생한 수량·평단·현금이 봇의 durable 값과 일치하면 곡선의 입력이 옳다는 뜻."
            if verified else
            "⚠️ 재구성이 봇 durable 값과 어긋납니다 — 곡선을 성과 판단에 쓰지 마십시오."
        ),
    }

    # ── TWR 판정 재검토 (대표님 2026-07-21 지시) ──
    # TWR 의 목적은 **외부 입출금 효과 제거**다. 이 계정은 입출금이 없으므로 그 효과 자체가 없고,
    # TWR 은 단일 구간 수익률로 붕괴한다: 구간을 어떻게 쪼개도 (1+r1)(1+r2)…= E_end/E_start.
    # "입출금 0"은 주장이 아니라 **측정**이다 — 현금을 체결(realized−fee)만으로 재생했을 때
    # durable cash_balance 와 잔차 0 이면, 체결 외 현금 유입·유출이 존재하지 않았다는 뜻이다.
    equity_start = curve[0]["equity"] if curve else None
    twr_pct = None
    if curve and equity_start and float(equity_start) > 0 and final_equity is not None:
        twr_pct = round((float(final_equity) / float(equity_start) - 1.0) * 100.0, 4)
    twr = {
        "computable": bool(cash_ok and twr_pct is not None),
        "value_pct": twr_pct if cash_ok else None,
        "external_flow_residual": cash_residual,
        "verdict": (
            "계산 가능 — 입출금이 실측 0(체결만으로 현금 전액 재생, 잔차 "
            f"{cash_residual:.2e})이므로 TWR ≡ 시가평가 수익률(구간 분할과 무관하게 "
            "(1+r₁)(1+r₂)…= E_end/E_start)."
            if cash_ok and twr_pct is not None else
            "계산 불가 — 체결만으로 현금이 재생되지 않아 외부 입출금 유무를 확정할 수 없습니다"
            f"(잔차 {cash_residual})." if cash_residual is not None else
            "계산 불가 — durable 현금 잔고를 읽지 못해 입출금 0 을 확인할 수 없습니다."
        ),
        "basis": "TWR = E_end/E_start − 1 (입출금 0 구간에서 정의와 일치)",
        "window_start": meta["starts_at"],
        "window_end": meta["ends_at"],
    }

    meta.update({
        "available": True,
        "points": len(curve),
        "seed": seed_f,
        "final_equity": final_equity,
        "final_equity_pct": curve[-1]["equity_pct"] if curve else None,
        "final_realized_pct": curve[-1]["realized_pct"] if curve else None,
        "unrealized_now": curve[-1]["unrealized"] if curve else None,
        "max_drawdown_pct": round(max_dd, 4),
        "realized_basis_max_drawdown_pct": round(cash_max_dd, 4),
        "drawdown_gap_pp": round(cash_max_dd - max_dd, 4),
        "mark_gap_points": gap_points,
        "labels": {
            "equity": "시가평가 자산 (실현+미실현)",
            "realized_equity": "실현손익만 (미실현 제외)",
            "unrealized": "미실현 = 두 곡선의 차이",
        },
        "drawdown_note": (
            "두 낙폭은 기준이 다르다 — 시가평가는 미실현을 포함한 **실제 자산 경로**의 낙폭이고, "
            "실현 기준은 청산된 것만 센다(포지션을 들고 있는 동안 평평해 실제 낙폭을 놓친다). "
            "리스크 판단은 시가평가 쪽을 본다."
        ),
    })
    return {
        "curve": curve,
        "meta": meta,
        "reconstruction_check": reconstruction_check,
        "twr": twr,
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
        # 2차 진입 계획(정직 3분류) — 포지션 카드와 동일 SSOT(_classify_add_plan). legs_view 는
        # low/high/reference/role 키를 요구하므로 도면 leg 를 그 형태로 변환해 넘긴다.
        add_plan = _classify_add_plan(
            cand.get("allocation") if isinstance(cand.get("allocation"), dict) else {},
            [{"leg_id": lg.get("leg_id"), "role": lg.get("role"),
              "low": _band(lg).get("low"), "high": _band(lg).get("high"),
              "reference": _band(lg).get("reference")}
             for lg in plan_legs if isinstance(lg, dict)],
        )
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
            "add_plan": add_plan,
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


def _g(v: Any) -> str:
    """도면 브리핑용 숫자 포맷(불필요 자리수 제거). None/비수치 → ``—``."""
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return "—"


def _pct(frac: Any) -> str | None:
    """소수 비율(0.1) → 사람이 읽는 퍼센트 문자열('10%'). 비수치 → None."""
    try:
        return f"{float(frac) * 100:g}%"
    except (TypeError, ValueError):
        return None


def _classify_add_plan(
    alloc: dict[str, Any], legs_view: list[dict[str, Any]],
) -> dict[str, Any]:
    """2차 진입(ladder/ADD) 계획을 봇의 도면 그대로 **정직하게 3분류**한다(재판정 0).

    대표님 2026-07-21 지적: enter2 를 조용히 "—" 로만 두면 "단일이라 없음" 과 "계획인데 미정"을
    구분할 수 없다(§3-N⑤-전제 숨김≠해결). 세 분기 모두 봇이 candidate_json.allocation·legs 에
    **실제로 담은 값만** 인용한다:

    * ``planned_band``  — 도면에 2차 진입 leg(role ``leg2``/``add``)가 **구체 밴드와 함께** 존재.
      LADDER(구간 도달+되돌림-유지-재개 확인봉, adds.py) 또는 05 분할진입(leg2)의 계획 구간.
    * ``reserve_only``  — ``add_reserve_frac>0`` 이나 도면에 2차 leg 밴드가 없음. 자본만 예약되고
      진입 구간은 도면에 없다 — 발화 시 관리 tick 에서 동적 산출(현재 라이브 L1_fvg 형태).
    * ``single``        — ``add_reserve_frac==0`` 이고 2차 leg 도 없음 → 설계상 단일 진입.

    ``reason`` 은 ``allocation.reason`` 원문 인용(왜 단일/예약인지 봇 자신의 근거).
    """
    alloc = alloc if isinstance(alloc, dict) else {}
    reason = alloc.get("reason")
    try:
        rf = float(alloc["add_reserve_frac"]) if alloc.get("add_reserve_frac") is not None else None
    except (TypeError, ValueError):
        rf = None
    # 첫 leg 를 넘어선 계획 진입 leg 중 **구체 밴드를 가진** 첫 leg = 2차 진입 좌표.
    second: dict[str, Any] | None = None
    for lg in legs_view[1:]:
        if not isinstance(lg, dict):
            continue
        if lg.get("low") is not None or lg.get("high") is not None or lg.get("reference") is not None:
            second = lg
            break

    base = {
        "reserve_frac": rf,
        "reserve_pct": _pct(rf),
        "reason": reason,
        "leg_id": None,
        "role": None,
        "band_low": None,
        "band_high": None,
        "band_ref": None,
    }
    if second is not None:
        role = second.get("role")
        # role 별 발화 계약(봇 계층 서술) — leg2=05 분할진입 사전 체결, add=08 사후 불타기 rung.
        cond = (
            "구간 도달 + 되돌림·유지·재개 확인봉"
            if role == "add" else "진입 구간 도달 시 분할 체결"
        )
        note = (
            f"2차 진입 구간 {_g(second.get('low'))}~{_g(second.get('high'))} "
            f"(기준 {_g(second.get('reference'))})"
        )
        if rf:
            note += f" · 예약 {_pct(rf)}"
        note += f" · 조건: {cond}"
        base.update({
            "kind": "planned_band", "leg_id": second.get("leg_id"), "role": role,
            "band_low": second.get("low"), "band_high": second.get("high"),
            "band_ref": second.get("reference"), "note": note,
        })
        return base
    if rf is not None and rf > 0:
        base.update({
            "kind": "reserve_only",
            "note": (
                f"2차 진입 예약 {_pct(rf)} · 계획 구간 미확정 — 도면에 2차(ADD) leg 없음. "
                "발화 시 진입 구간은 관리 tick 에서 동적 산출"
            ),
        })
        return base
    base.update({
        "kind": "single",
        "note": (
            "2차 진입 없음 — 단일 진입"
            + (f" ({reason})" if reason else "")
        ),
    })
    return base


def _tp_plan_note(targets: list[dict[str, Any]]) -> str | None:
    """도면 TP2 정직 표기 — 계획 청산 타깃이 하나뿐이면 그 사실과 청산 비율을 명시.

    2차 진입과 같은 원리(§3-N): TP2 를 조용히 "—" 로 두지 않고 "단일 청산"인지 밝힌다.
    타깃이 2개 이상이면 ``plan_brief`` 가 이미 좌표를 전부 인용하므로 별도 note 없음(None).
    """
    if not targets:
        return "도면 TP 없음 — 04 payoff 타깃 미적재"
    if len(targets) == 1:
        frac = targets[0].get("exit_frac")
        pct = _pct(frac)
        return "도면 TP2 없음 — 단일 청산" + (f" {pct}" if pct else "")
    return None


def _design_plan_from_candidate(cand: dict[str, Any]) -> dict[str, Any]:
    """candidate_json(04 scenario 도면 원문) → 포지션 카드 '도면(설계 좌표)' 인용.

    좌표는 봇이 04 scenario 에서 적재한 값 **그대로 인용**한다(재계산·재판정 0 · 봇 사고의 거울).
    반환 키 = 템플릿 pos-card 계약(``enter1/enter2/avg_entry/sl/plan_source``) + 도면 SL 앵커·규칙,
    도면 TP targets(band·exit_frac·anchor_id). 없는 좌표는 ``None``(미확인)으로 남긴다.

    스키마 실확인(runtime.sqlite3 candidate_json 라이브 덤프):
      진입 = ``legs[i].band{low,high,reference}`` · 손절 = ``invalidation{boundary,observation_rule,
      anchor_id}`` · 익절 = ``payoff.targets[i]{band{low,high,reference},exit_frac,anchor_id}``.
    """
    cand = cand if isinstance(cand, dict) else {}
    inval = cand.get("invalidation") if isinstance(cand.get("invalidation"), dict) else {}
    payoff = cand.get("payoff") if isinstance(cand.get("payoff"), dict) else {}
    plan_legs = cand.get("legs") if isinstance(cand.get("legs"), list) else []

    def _band(obj: Any) -> dict[str, Any]:
        b = obj.get("band") if isinstance(obj, dict) else None
        return b if isinstance(b, dict) else {}

    legs_view: list[dict[str, Any]] = []
    for lg in plan_legs:
        if not isinstance(lg, dict):
            continue
        b = _band(lg)
        legs_view.append({
            "leg_id": lg.get("leg_id"),
            "role": lg.get("role"),
            "allocation_frac": lg.get("allocation_frac"),
            "low": b.get("low"), "high": b.get("high"), "reference": b.get("reference"),
        })
    targets: list[dict[str, Any]] = []
    for t in (payoff.get("targets") if isinstance(payoff.get("targets"), list) else []):
        if not isinstance(t, dict):
            continue
        tb = _band(t)
        targets.append({
            "target_id": t.get("target_id"),
            "price": tb.get("reference"), "low": tb.get("low"), "high": tb.get("high"),
            "exit_frac": t.get("exit_frac"), "anchor_id": t.get("anchor_id"),
        })
    sl_rule = inval.get("observation_rule")
    alloc = cand.get("allocation") if isinstance(cand.get("allocation"), dict) else {}
    add_plan = _classify_add_plan(alloc, legs_view)
    return {
        "enter1": legs_view[0]["reference"] if legs_view else None,
        "enter1_low": legs_view[0]["low"] if legs_view else None,
        "enter1_high": legs_view[0]["high"] if legs_view else None,
        "enter2": legs_view[1]["reference"] if len(legs_view) > 1 else None,
        "enter2_low": legs_view[1]["low"] if len(legs_view) > 1 else None,
        "enter2_high": legs_view[1]["high"] if len(legs_view) > 1 else None,
        # 계획 평단은 봇이 candidate 에 별도 인용하지 않는다 → 추정 없이 None(미표기).
        "avg_entry": None,
        "sl": inval.get("boundary"),                 # 도면 SL(설계 무효화 경계) — live SL 과 별도
        "sl_rule": sl_rule,
        "sl_anchor": inval.get("anchor_id"),
        # 도면 SL '소스' = 무효화 규칙(우선) → 없으면 전략/도면 식별자.
        "plan_source": sl_rule or cand.get("strategy_id") or cand.get("blueprint_id"),
        "targets": targets,
        # 2차 진입 계획(정직 3분류) + 도면 TP2 정직 표기 — enter2 를 조용히 "—" 로 두지 않는다.
        "add_plan": add_plan,
        "tp_plan_note": _tp_plan_note(targets),
        "legs": legs_view,
        "market_overlays": (
            cand.get("market_overlays") if isinstance(cand.get("market_overlays"), list) else []
        ),
        "strategy_id": cand.get("strategy_id"),
        "blueprint_id": cand.get("blueprint_id"),
    }


def _plan_brief_text(
    plan: dict[str, Any], live_sl: Any, live_tp: Any, live_tp_note: str | None,
) -> str:
    """도면 전문(fold) 텍스트 — 진입 밴드·도면 SL(+앵커/규칙)·도면 TP(+exit_frac/앵커)·live 대조.

    도면(설계 좌표)과 live(현재 걸린 실주문)를 나란히 놓아, 둘이 다르면 그 차이가 08 manage
    no-retreat 트레일의 결과임을 명시한다(봇 사고의 거울 — 재판정 아님, 인용·산술 대조).
    """
    lines: list[str] = []
    e1r, e1l, e1h = plan.get("enter1"), plan.get("enter1_low"), plan.get("enter1_high")
    if e1r is not None or e1l is not None or e1h is not None:
        lines.append(f"도면 진입 밴드: {_g(e1l)}~{_g(e1h)} (기준 {_g(e1r)})")
    add_plan = plan.get("add_plan") if isinstance(plan.get("add_plan"), dict) else {}
    if add_plan.get("note"):
        lines.append(add_plan["note"])
    dsl = plan.get("sl")
    sl_line = f"도면 SL: {_g(dsl)}"
    if plan.get("sl_rule"):
        sl_line += f" · 규칙 {plan['sl_rule']}"
    if plan.get("sl_anchor"):
        sl_line += f" · 앵커 {plan['sl_anchor']}"
    lines.append(sl_line)
    try:
        if live_sl is not None and dsl is not None and abs(float(live_sl) - float(dsl)) > (
            1e-9 * max(1.0, abs(float(dsl)))
        ):
            lines.append(
                f"live SL {_g(live_sl)} ≠ 도면 SL {_g(dsl)} → 08 no-retreat 트레일 반영"
            )
    except (TypeError, ValueError):
        pass
    for t in plan.get("targets", []):
        seg = f"도면 {t.get('target_id') or 'TP'}: {_g(t.get('price'))}"
        if t.get("low") is not None or t.get("high") is not None:
            seg += f" ({_g(t.get('low'))}~{_g(t.get('high'))})"
        if t.get("exit_frac") is not None:
            try:
                seg += f" · 청산 {round(float(t['exit_frac']) * 100)}%"
            except (TypeError, ValueError):
                pass
        if t.get("anchor_id"):
            seg += f" · 앵커 {t['anchor_id']}"
        lines.append(seg)
    if plan.get("tp_plan_note"):
        lines.append(plan["tp_plan_note"])
    if live_tp is not None:
        lines.append(f"live TP: {_g(live_tp)}")
    elif live_tp_note:
        lines.append(f"live TP: {live_tp_note}")
    if plan.get("market_overlays"):
        lines.append("오버레이: " + ", ".join(str(x) for x in plan["market_overlays"]))
    return "\n".join(lines)


def _attach_position_plans(conn: sqlite3.Connection, opens: list[dict[str, Any]]) -> None:
    """열린 포지션 카드에 **도면(설계 좌표)** 을 read-only 조인한다(in-place mutation).

    모든 포지션은 시나리오에서 나온다: ``position_id`` 첫 세그먼트 = scenario_id(effect_store 규칙,
    effect_store.py:1922 — ``scenario:leg:symbol:side``). ``scenarios.candidate_json``(04 scenario
    도면 원문)을 조인해 진입 밴드·도면 SL(+앵커/규칙)·도면 TP(+exit_frac/앵커)를 카드에 인용한다.

    - **도면 SL vs live SL 구분:** 도면 SL(``plan.sl``)은 설계 무효화 경계, live SL(``stop_loss``)은
      현재 걸린 실주문 stop. 둘이 다르면 08 no-retreat 트레일의 결과다(브리핑에 대조 명시).
    - **live TP 사유:** 활성 protective TP leg 가 없으면 조용한 빈칸 대신 사유를 라벨링한다
      (과거 취소됨 vs 애초에 없음 구분).
    - **조용한 빈칸 금지:** 시나리오 테이블 부재·파싱 실패·시나리오 만료(정리) 시 ``plan_reason`` 명시.
    """
    if not opens:
        return
    want: dict[str, str] = {}
    for p in opens:
        pid = str(p.get("position_id") or "")
        sid = pid.split(":")[0] if pid else ""
        if sid:
            want[pid] = sid
    sids = sorted(set(want.values()))
    if not sids:
        return
    ph = ",".join("?" * len(sids))

    # ── 도면 원문(candidate_json) 조인 — scenarios 테이블 부재 시 전체 fail-soft ──
    cand_by_sid: dict[str, dict[str, Any]] = {}
    scenario_present: set[str] = set()
    table_ok = True
    try:
        for r in conn.execute(
            f"SELECT scenario_id, candidate_json FROM scenarios WHERE scenario_id IN ({ph})",
            sids,
        ):
            scenario_present.add(r["scenario_id"])
            try:
                c = json.loads(r["candidate_json"])
            except (json.JSONDecodeError, TypeError):
                c = None
            if isinstance(c, dict):
                cand_by_sid[r["scenario_id"]] = c
    except sqlite3.Error:
        table_ok = False

    # ── leg 상태(queue_state) = scenario_legs.runtime_json.state ──
    leg_state_by: dict[tuple[str, str], Any] = {}
    if table_ok:
        try:
            for r in conn.execute(
                f"SELECT scenario_id, leg_id, runtime_json FROM scenario_legs "
                f"WHERE scenario_id IN ({ph})",
                sids,
            ):
                try:
                    rt = json.loads(r["runtime_json"])
                except (json.JSONDecodeError, TypeError):
                    rt = {}
                leg_state_by[(r["scenario_id"], r["leg_id"])] = (
                    rt.get("state") if isinstance(rt, dict) else None
                )
        except sqlite3.Error:
            pass

    # ── 캠페인 귀속 disposition (U3) — 레거시(캠페인 원장 이전) 부모의 durable 영수증 ──
    # ``exposure_legacy_parents_v1`` 는 manage 레인이 "이 부모는 캠페인 레인이 소유하지 않는다"를
    # 한 번만 durable 하게 적는 표다(``infra/exposure_targets.record_legacy_parent``). 생산자만
    # 있고 소비자가 없으면 그 사실은 화면에서 사라진다(§3-O①) — 여기가 그 소비자다.
    # 표 부재(구 스키마)·읽기 실패는 조용히 넘어가되, 그때 라벨은 붙지 않는다(추정 금지).
    campaign_reason_by: dict[str, str] = {}
    # 읽기 실패는 사유 문자열로 드러낸다(§3-O② · astra A7 ⑦). 조용한 pass 는 "귀속 정보 없음"과
    # "표를 못 읽었음"을 한 화면에서 구분 불가능하게 만든다 — 후자는 데스크가 알아야 할 결함이다.
    campaign_reason_fault: str | None = None
    try:
        for r in conn.execute(
            "SELECT parent_position_id, provenance FROM exposure_legacy_parents_v1"
        ):
            campaign_reason_by[str(r["parent_position_id"])] = (
                "캠페인 원장 이전 부모(legacy_unattributed) — 캠페인 계획·ADD 대상 아님; "
                "일반 축소·보호·청산은 pre-campaign 실행 레인이 그대로 수행"
                if str(r["provenance"]) == "legacy_unattributed"
                else f"캠페인 귀속 없음({r['provenance']})"
            )
    except sqlite3.Error as error:
        message = str(error)
        campaign_reason_fault = (
            "캠페인 귀속 표 없음(구 스키마) — 판정 불가"
            if "no such table" in message
            else f"캠페인 귀속 조회 실패 — 판정 불가({type(error).__name__})"
        )

    # ── protective TP leg 상태(live TP 사유 판정) — 이 포지션들의 scenario 로만 스코프 ──
    # NEW/PARTIAL = 활성(이미 take_profit_1 에 반영). 그 외(canceled/filled) = 과거엔 있었으나
    # 지금은 없음. row 자체 부재 = 애초에 TP 주문 없음.
    tp_states_by: dict[str, set[str]] = {}
    try:
        for r in conn.execute(
            "SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side, p.status "
            "FROM execution_order_facts f "
            "JOIN effect_outbox o ON o.client_order_id = f.client_order_id "
            "JOIN execution_projections p ON p.client_order_id = f.client_order_id "
            f"WHERE o.action = ? AND f.order_kind = ? AND f.scenario_id IN ({ph})",
            (_OA_PROTECT, _OK_TP, *sids),
        ):
            k = _pos_id(r["scenario_id"], r["leg_id"], r["symbol"], r["position_side"])
            tp_states_by.setdefault(k, set()).add(str(r["status"] or ""))
    except sqlite3.Error:
        pass

    for p in opens:
        pid = str(p.get("position_id") or "")
        parts = pid.split(":")
        sid = want.get(pid)

        # live TP 사유(활성 TP 값이 없을 때만 라벨) — 조용한 빈칸 금지.
        live_tp = p.get("take_profit_1")
        if live_tp is not None:
            p["live_tp_note"] = None
        else:
            states = tp_states_by.get(pid, set())
            if states:
                p["live_tp_note"] = "TP 주문 취소됨 — 도면 TP만 유효(08 트레일 전환 결과일 수 있음)"
            else:
                p["live_tp_note"] = "TP 주문 없음 — 도면 TP만 존재"

        # 캠페인 귀속 사유(U3) — 이 부모가 캠페인 레인 밖이면 그 사실을 카드에 적는다.
        # 조용한 빈칸 금지: 데스크에서 "왜 이 포지션만 캠페인 카드가 없나"가 미궁이 되면
        # 레거시 부모의 처분(일반 축소는 pre-campaign 레인 실행, 캠페인 계획은 미수립)이
        # 눈에 보이지 않는다.
        p["campaign_reason"] = campaign_reason_by.get(pid, campaign_reason_fault)

        # 도면 조인
        p.setdefault("plan", None)
        p.setdefault("plan_source", None)
        p.setdefault("queue_state", None)
        p.setdefault("plan_brief", None)
        p.setdefault("design_sl", None)
        if sid is None:
            p["plan_reason"] = "position_id 형식 불일치 — 시나리오 참조 파싱 불가"
            continue
        if not table_ok:
            p["plan_reason"] = "시나리오 테이블 없음(runtime 스키마 이전) — 도면 조회 불가"
            continue
        cand = cand_by_sid.get(sid)
        if cand is None:
            p["plan_reason"] = (
                f"도면 원문 파싱 실패({sid})" if sid in scenario_present
                else f"시나리오 만료·정리로 도면 조회 불가({sid})"
            )
            continue
        plan = _design_plan_from_candidate(cand)
        leg_id = parts[1] if len(parts) > 1 else None
        p["plan"] = plan
        p["plan_source"] = plan.get("plan_source")
        p["design_sl"] = plan.get("sl")
        p["queue_state"] = leg_state_by.get((sid, leg_id)) if leg_id else None
        p["plan_reason"] = None
        p["plan_brief"] = _plan_brief_text(
            plan, p.get("stop_loss"), live_tp, p.get("live_tp_note"),
        )


# ── 매매 복기(청산 사후분석) — 봇 기록 인용 + 산술만(재판정 0 · 봇 사고의 거울) ──────────────
# 대표님 요구(2026-07-20): 청산 내역 각 거래에 사후 복기(잘한/아쉬운/보완). 재료는 봇이 이미
# durable 하게 남긴 값이다 — 관리 판정 저널(learning.sqlite3 manage_decisions: 종결 situation·
# reason·route·MFE·억눌린 대안)과 effect store(runtime.sqlite3 shadow_account_fills: 실현 net-R·
# 청산가). 이 두 소스를 position_id 로 조인해 복기 카드를 만든다.
#
# ⚠️ 봇 사고의 거울(feedback_dashboard_mirror_of_bot): 봇이 실제 기록·계산한 값만 인용하고, 대시보드
# 가 임의 재판정하지 않는다. exit-regret 자동분류(CAPTURED/CORRECT_INVALIDATION/MISSED_RUNNER/
# PREMATURE_STOP)는 이제 봇 런타임이 라이브 배선돼 있다(M9-c ``auto_trade.research.learn.exit_review.
# SqliteExitReviewStore.review_matured_positions`` → ``exit_reviews`` 테이블에 durable verdict 영속,
# 2026-07-21 점화). 대시보드는 그 verdict 를 read-only 로 **그대로 인용**한다 — good/regret/unevaluable
# 의 판정도, markout_final_r 도 봇이 계산한 값이다(재판정 0). 아직 markout 이 성숙하지 않은 청산은
# 봇이 verdict 를 안 남긴 상태이므로 "판정 대기(성숙 중)"으로 정직 표기한다(조용한 폴백 금지).
_REGRET_PENDING = (
    "판정 대기 — 청산 후 markout(사후 가격흐름)이 성숙하는 대로 봇이 exit_reviews 에 verdict 를 "
    "남긴다(정상). 봇이 아직 안 남긴 청산은 대시보드가 대신 판정하지 않는다."
)

# 봇 exit_reviews 테이블(``learn/exit_review.py`` — 스키마 실측) 직독 상수.
_V3_EXIT_REVIEWS_TABLE = "exit_reviews"
# markout 완전-지평(bar 수). 봇 SSOT = ``auto_trade.research.learn.attribution.DEFAULT_MARKOUT_HORIZON_BARS``
# = 6 (SqliteExitReviewStore 는 override 없이 이 기본값으로 구성됨 — bootstrap.py:285 실확인). verdict 의
# ``markout_horizon_bars`` 가 이 값 미만이면 wait-deadline 이 먼저 발화한 저표본(잠정) verdict 다.
# 봇 DEFAULT_MARKOUT_HORIZON_BARS 와 같은 값(240 ≈ 30s 마크 x 2시간). 2026-07-22 이전엔 6 이었고,
# 그래서 "확정(6-bar)" = 청산 후 약 3분 관측을 확정 판정으로 표시했다 — 대표님 지적의 핵심.
_MARKOUT_FULL_HORIZON_BARS = 240

# regret_kind(봇 RegretKind enum 소문자 값 — exit_review.py 실측) → 한글 의미 gloss(표시 번역일 뿐
# 재판정 아님. verdict 자체는 봇 verdict_for() 가 이미 good/regret/unevaluable 로 확정한 것).
_REGRET_KIND_LABEL = {
    "captured": "거의 다 먹음 — 청산 후 추가 여지 작음",
    "correct_invalidation": "옳은 손절 — 청산 후 계속 불리",
    # 손실 청산인데 청산 후 움직임이 노이즈(±임계 이내) → 손절이 옳았다는 증거가 없다.
    # 이전엔 이것도 correct_invalidation("잘한 매매")으로 나갔다(2026-07-22 교정).
    "indecisive": "판정 보류 — 청산 후 유의미한 움직임 없음(손절 정당성 미입증)",
    "missed_runner": "더 갈 수 있었음 — 청산 후 유리하게 더 진행",
    "premature_stop": "너무 이른 손절 — 청산 후 되돌아옴",
    "unevaluable": "판정 불가 — markout/net-R 부족",
}
# verdict(봇 verdict_for() 값) → 한글 라벨 + 배지 클래스(good=녹/regret=주의/보류=muted).
_VERDICT_LABEL = {
    "good": "잘한 매매",
    "regret": "아쉬운 부분",
    "inconclusive": "판정 보류(노이즈)",
    "unevaluable": "판정 보류",
}
_VERDICT_CLASS = {
    "good": "good",
    "regret": "warn",
    "inconclusive": "muted",
    "unevaluable": "muted",
}


def _mins(seconds: Any) -> str:
    """초 → 사람이 읽는 경과("3분" / "1.5시간"). 값이 없으면 물음표가 아니라 명시적 미상."""
    if not _finite_num(seconds):
        return "관측구간 미상"
    total = float(seconds)
    if total < 90:
        return f"{total:.0f}초"
    if total < 5400:
        return f"{total / 60:.0f}분"
    return f"{total / 3600:.1f}시간"


def _exit_verdict_card(
    verdict: Any, regret_kind: Any, markout_final_r: Any,
    markout_horizon_bars: Any, markout_evaluable: Any, reason: Any, reviewed_at: Any,
    markout_peak_r: Any = None, markout_peak_offset_seconds: Any = None,
    markout_trough_r: Any = None, markout_span_seconds: Any = None,
) -> dict[str, Any]:
    """봇 exit_reviews 행 한 개 → 표시용 verdict 카드(봇 값 인용 + 표시 라벨만).

    verdict/regret_kind/markout_final_r/markout_horizon_bars 는 봇이 durable 하게 남긴 값 그대로,
    _label/_class/confidence_label 은 표시 번역(재판정 0). 저표본(horizon<6, wait-deadline 조기발화)은
    ``markout_full=False`` + "잠정(N-bar)" 으로 정직 구분 — 완전 6-bar 와 동일 취급하지 않는다(quant S2).
    """
    v = str(verdict or "unevaluable")
    try:
        hb = int(markout_horizon_bars)
    except (TypeError, ValueError):
        hb = 0
    evaluable = bool(markout_evaluable)
    full = evaluable and hb >= _MARKOUT_FULL_HORIZON_BARS
    if not evaluable or hb <= 0:
        conf = "markout 부족"
    elif full:
        conf = f"확정({hb}-bar)"
    else:
        conf = f"잠정({hb}-bar)"
    mfr = float(markout_final_r) if _finite_num(markout_final_r) else None
    peak = float(markout_peak_r) if _finite_num(markout_peak_r) else None
    trough = float(markout_trough_r) if _finite_num(markout_trough_r) else None
    span = float(markout_span_seconds) if _finite_num(markout_span_seconds) else None
    peak_at = (
        float(markout_peak_offset_seconds)
        if _finite_num(markout_peak_offset_seconds)
        else None
    )
    # 대표님이 실제로 묻는 것: "몇 분 더 들고 있었으면 최대 얼마?" — 봇이 기록한 peak 와 그
    # 도달 시각을 그대로 인용한다(재판정 0). 관측 구간 길이도 같이 적어 짧은 관측을 확정처럼
    # 보이지 않게 한다.
    if peak is not None and peak_at is not None:
        held_more = f"청산 후 {_mins(span)} 내 최대 {peak:+.2f}R ({_mins(peak_at)} 뒤 도달)"
    elif peak is not None:
        held_more = f"청산 후 최대 {peak:+.2f}R"
    else:
        held_more = None
    return {
        "verdict": v,
        "verdict_label": _VERDICT_LABEL.get(v, v),
        "verdict_class": _VERDICT_CLASS.get(v, "muted"),
        "regret_kind": str(regret_kind or "unevaluable"),
        "regret_label": _REGRET_KIND_LABEL.get(str(regret_kind or ""), str(regret_kind or "—")),
        "markout_final_r": mfr,
        "markout_peak_r": peak,
        "markout_peak_offset_seconds": peak_at,
        "markout_trough_r": trough,
        "markout_span_seconds": span,
        "held_longer_label": held_more,
        "markout_horizon_bars": hb,
        "markout_evaluable": evaluable,
        "markout_full": full,
        "confidence_label": conf,
        "reason": str(reason) if reason is not None else None,
        "reviewed_at": reviewed_at,
    }


def _read_exit_verdicts_by_position(
    learning_db_path: Path, position_ids: set[str],
) -> tuple[dict[str, dict[str, Any]], bool, str | None]:
    """position_id → 봇 exit-regret verdict 카드(learning.sqlite3 ``exit_reviews`` 직독, ro·fail-soft).

    ``_read_position_reviews`` 와 동일 계약: ``mode=ro`` · auto_trade import 없음 · 원문 인용. 스키마
    (exit_review.py 실측) = 컬럼 verdict/regret_kind/realized_net_r/markout_final_r + payload_json(그 안에
    markout_horizon_bars·markout_evaluable·reason). 파일 부재 → ``({}, False, 사유)``, exit_reviews 테이블
    부재(구 DB·미점화) → ``({}, False, 사유)``(정상 상태 · raise 안 함). 반환 dict 는 verdict 가 있는
    포지션만(없는 청산은 상위에서 "판정 대기"로 정직 표기).
    """
    out: dict[str, dict[str, Any]] = {}
    if not position_ids:
        return out, True, None
    if not Path(learning_db_path).exists():
        return out, False, "learning.sqlite3 미생성 — exit-regret verdict 대기"
    uri = f"{Path(learning_db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return out, False, str(exc)
    try:
        conn.row_factory = sqlite3.Row
        pids = sorted(position_ids)
        for i in range(0, len(pids), 400):  # SQLite 변수 상한 여유(999)
            chunk = pids[i:i + 400]
            ph = ",".join("?" * len(chunk))
            for r in conn.execute(
                f"SELECT position_id, verdict, regret_kind, markout_final_r, reviewed_at, "
                f"payload_json FROM {_V3_EXIT_REVIEWS_TABLE} WHERE position_id IN ({ph})",  # noqa: S608 - 자리표시자만
                chunk,
            ):
                try:
                    payload = json.loads(r["payload_json"])
                except (json.JSONDecodeError, TypeError):
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                # markout_horizon_bars·markout_evaluable·reason 는 payload_json 안에만, reviewed_at 은
                # 전용 컬럼에만 있다(exit_review._payload_json 이 reviewed_at 을 conflict 키에서 제외).
                out[r["position_id"]] = _exit_verdict_card(
                    verdict=r["verdict"],
                    regret_kind=r["regret_kind"],
                    markout_final_r=r["markout_final_r"],
                    markout_horizon_bars=payload.get("markout_horizon_bars"),
                    markout_evaluable=payload.get("markout_evaluable"),
                    reason=payload.get("reason"),
                    reviewed_at=r["reviewed_at"],
                    markout_peak_r=payload.get("markout_peak_r"),
                    markout_peak_offset_seconds=payload.get("markout_peak_offset_seconds"),
                    markout_trough_r=payload.get("markout_trough_r"),
                    markout_span_seconds=payload.get("markout_span_seconds"),
                )
    except sqlite3.Error as exc:
        return out, False, str(exc)
    finally:
        conn.close()
    return out, True, None


def _review_core_from_records(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """한 포지션의 관리결정 레코드열(오래된→최신) → 복기 코어(봇 값 인용).

    - 종결(terminal) 결정 = 마지막 elected 결정의 situation/reason/route/action(봇이 최종적으로
      택한 관리 판정 — 보호주문 수동청산이면 "맥락"이지 "원인"이 아님을 상위에서 라벨링).
    - MFE(최대 유리이동) = 레코드들의 ``max_favorable_r`` 중 유한 최대(EntryR 단위).
    - MAE(최대 불리이동) = 레코드들의 ``favorable_r`` 중 유한 **최소**(같은 EntryR 단위). 봇은 MFE 와
      달리 불리 극단을 durable 필드로 적재하지 않으므로(``peak_favorable_price`` 의 짝이 없다) 이
      값은 **저널에 남은 tick 표본의 최소**다 — 진짜 tick-간 최저가 아니라 표집된 하한이다
      (``mae_r_basis`` 로 소비자에게 그 사실을 그대로 전달한다). ``shadow_account_positions.
      conformance_trough`` 는 outlook conformance([-1,1] 서사 정합도, ``manage/outlook.py``)이지
      R 배수가 아니라서 MAE 로 쓰지 않는다.
    - 현재 R = **마지막** 레코드의 ``favorable_r``(그 tick 시각과 함께) — 열린 포지션 카드의 '지금'.
    - 억눌린 대안 = ``suppressed_situations`` distinct(dwell-불변 · 첫등장 순서).
    """
    terminal = recs[-1] if recs else {}
    mfe: float | None = None
    mae: float | None = None
    fav_n = 0
    fav_last: float | None = None
    fav_last_at: Any = None
    for rec in recs:
        v = rec.get("max_favorable_r")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            mfe = float(v) if mfe is None else max(mfe, float(v))
        f = rec.get("favorable_r")
        if isinstance(f, (int, float)) and not isinstance(f, bool) and math.isfinite(f):
            fav_n += 1
            mae = float(f) if mae is None else min(mae, float(f))
            fav_last = float(f)
            fav_last_at = rec.get("observed_at")
    suppressed_unique: list[str] = []
    seen: set[str] = set()
    for rec in recs:
        for s in (rec.get("suppressed_situations") or []):
            if s not in seen:
                seen.add(s)
                suppressed_unique.append(str(s))
    return {
        "decision_count": len(recs),
        "terminal_situation": terminal.get("situation"),
        "terminal_reason": terminal.get("reason"),
        "terminal_route": terminal.get("route"),
        "terminal_action": terminal.get("action"),
        "mfe_r": mfe,
        # 열린 포지션 카드용(청산 복기는 mfe_r 만 쓴다 — 기존 소비자 계약 불변, 추가만).
        "favorable_r_last": fav_last,
        "favorable_r_last_at": fav_last_at,
        "favorable_r_min": mae,
        "favorable_r_n": fav_n,
        "suppressed_unique": suppressed_unique,
    }


def _read_position_reviews(
    learning_db_path: Path, position_ids: set[str],
) -> tuple[dict[str, dict[str, Any]], bool, str | None]:
    """position_id → 복기 코어(learning.sqlite3 manage_decisions 직독, read-only · fail-soft).

    ``v3_decisions`` 와 동일 계약: ``mode=ro`` · auto_trade import 없음 · 원문 인용. 파일 부재/손상/
    테이블 없음 → ``({}, False, 사유)``(절대 raise 안 함). 반환 dict 는 관리결정이 존재한 포지션만.
    """
    reviews: dict[str, dict[str, Any]] = {}
    if not position_ids:
        return reviews, True, None
    if not Path(learning_db_path).exists():
        return reviews, False, "learning.sqlite3 미생성 — 관리 판정 기록 대기"
    uri = f"{Path(learning_db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return reviews, False, str(exc)
    rows_by: dict[str, list[dict[str, Any]]] = {}
    try:
        conn.row_factory = sqlite3.Row
        pids = sorted(position_ids)
        for i in range(0, len(pids), 400):  # SQLite 변수 상한 여유(999)
            chunk = pids[i:i + 400]
            ph = ",".join("?" * len(chunk))
            for r in conn.execute(
                f"SELECT position_id, record_json FROM {_V3_DECISIONS_TABLE} "
                f"WHERE position_id IN ({ph}) ORDER BY seq ASC",
                chunk,
            ):
                try:
                    rec = json.loads(r["record_json"])
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(rec, dict):
                    rows_by.setdefault(r["position_id"], []).append(rec)
    except sqlite3.Error as exc:
        return reviews, False, str(exc)
    finally:
        conn.close()
    for pid, recs in rows_by.items():
        reviews[pid] = _review_core_from_records(recs)
    return reviews, True, None


def read_graduation_proposals(
    learning_db_path: Path,
) -> tuple[list[Any], bool, str | None]:
    """졸업 제안 큐를 **조회 전용**으로 읽는다 — 저장소 생성자를 부르지 않는다.

    A2 검수 S1 #12 봉합: 이 경로를 ``SqliteGraduationProposalStore``/``SqliteCalibrationStore``
    생성자로 읽으면 **GET 한 번이 스키마 설치와 calibration v2 metadata 재결속을 일으킨다**
    (``SqliteCalibrationStore.__init__`` 은 ``CREATE TABLE`` 을 실행하고, 증거 0행인 v1 저장소의
    digest 를 UPDATE 로 rebind 한다 — 실코드 확인). 조회가 저장 계약을 바꾸면 그것은 더 이상
    조회가 아니다.

    그래서 ``mode=ro`` 로 행만 읽고, **현행 계약 digest 는 코드에서 순수 계산**한다 —
    ``_config_digest(CalibrationConfig())`` / ``_CODE_DIGEST`` 는 쓰기 저장소가 ``__init__`` 에서
    쓰는 것과 같은 SSOT 이고 DB 를 만지지 않는다(이름이 바뀌면 ImportError 로 시끄럽게 깨진다 —
    조용히 빈 큐로 위장하지 않는다). 행 → 후보 변환도 기존 ``_candidate_from_row`` 를 그대로 쓴다.

    반환 = ``(candidates, ok, reason)``. 파일 부재·테이블 없음·손상은 사유 문자열이며 raise 하지
    않는다(다른 read-only 리더들과 같은 fail-soft 계약).
    """
    if not Path(learning_db_path).exists():
        return [], False, "learning.sqlite3 미생성(봇 미가동)"
    try:
        from auto_trade.research.learn.calibration import (
            _CODE_DIGEST,
            CalibrationConfig,
            _config_digest,
        )
        from auto_trade.research.learn.graduation_proposals import _candidate_from_row, _row_contract
    except ImportError as exc:
        return [], False, f"졸업 계약 SSOT import 실패: {exc}"
    contract = (_config_digest(CalibrationConfig()), _CODE_DIGEST)
    uri = f"{Path(learning_db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return [], False, str(exc)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT payload_json, as_of FROM graduation_proposals "
            "ORDER BY recorded_at DESC, rowid DESC"
        ).fetchall()
    except sqlite3.Error as exc:
        return [], False, str(exc)
    finally:
        conn.close()
    candidates: list[Any] = []
    superseded = 0
    for row in rows:
        try:
            if _row_contract(row) != contract:
                superseded += 1
                continue
            candidates.append(_candidate_from_row(row))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            superseded += 1
    # 폐기된 계약으로 걸러낸 건수를 숨기지 않는다 — "제안 0건"과 "전부 구계약"은 다른 화면이다.
    reason = (
        f"현행 계약과 다른 제안 {superseded}건 제외 (조회 {len(rows)}행 중)" if superseded else None
    )
    return candidates, True, reason


def _exit_realized_by_position(
    conn: sqlite3.Connection, position_ids: set[str],
) -> dict[str, dict[str, Any]]:
    """청산 fill 을 포지션별로 집계 → 실현 net-R(봇 net-R 공식) + ADD 유무(runtime.sqlite3).

    실현 net-R = Σ(청산 net_pnl) / Σ(청산 initial_risk_cash) — 이는 봇의 SSOT 공식을 그대로 적용한
    산술이다(``learn/calibration.refresh_from_shadow_fills`` · ``learn/attribution.
    aggregate_realized_economics`` 동일식, 재계산·재판정 아님). 표시 R배수(per-fill ``net_r``)는 각
    체결이 자기 위험분모로 나눈 값이라 다분할 청산을 합산할 수 없어, 포지션-수준 실현은 이 공식으로만
    낸다. ``initial_risk_cash``/``net_pnl`` 컬럼이 없거나(구 스키마) 일부 청산 fill 의 ``net_pnl`` 이
    None 이면 실현 net-R = None(정직 · 0 위조 금지).
    """
    out: dict[str, dict[str, Any]] = {}
    if not position_ids:
        return out
    cols = _table_columns(conn, "shadow_account_fills")
    has_risk = "initial_risk_cash" in cols and "net_pnl" in cols
    select = "position_id, action"
    if has_risk:
        select += ", net_pnl, initial_risk_cash"
    acc: dict[str, dict[str, Any]] = {}
    pids = sorted(position_ids)
    for i in range(0, len(pids), 400):
        chunk = pids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        for r in conn.execute(
            f"SELECT {select} FROM shadow_account_fills WHERE position_id IN ({ph})",  # noqa: S608 - 자리표시자만
            chunk,
        ):
            pid = r["position_id"]
            a = acc.setdefault(
                pid, {"has_add": False, "np_sum": 0.0, "ric_sum": 0.0,
                      "missing": 0, "exit_n": 0},
            )
            action = r["action"]
            if action == _OA_ADD:
                a["has_add"] = True
            if action in (_OA_REDUCE, _OA_PROTECT):
                a["exit_n"] += 1
                if has_risk:
                    np_ = r["net_pnl"]
                    ric = r["initial_risk_cash"]
                    if np_ is None:
                        a["missing"] += 1
                    else:
                        try:
                            a["np_sum"] += float(np_)
                        except (TypeError, ValueError):
                            a["missing"] += 1
                    try:
                        a["ric_sum"] += float(ric or 0.0)
                    except (TypeError, ValueError):
                        pass
    for pid, a in acc.items():
        realized = None
        if (
            has_risk and a["exit_n"] > 0 and a["missing"] == 0
            and _finite_num(a["ric_sum"]) and a["ric_sum"] > 0
        ):
            realized = a["np_sum"] / a["ric_sum"]
        out[pid] = {"realized_net_r": realized, "has_add": a["has_add"]}
    return out


def _design_targets_by_sid(
    conn: sqlite3.Connection, sids: set[str],
) -> dict[str, dict[str, Any]]:
    """scenario_id → 도면 익절 targets + 도면 SL(candidate_json 원문 인용 · scenarios 테이블)."""
    out: dict[str, dict[str, Any]] = {}
    if not sids:
        return out
    ids = sorted(sids)
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        try:
            for r in conn.execute(
                f"SELECT scenario_id, candidate_json FROM scenarios WHERE scenario_id IN ({ph})",  # noqa: S608
                chunk,
            ):
                try:
                    c = json.loads(r["candidate_json"])
                except (json.JSONDecodeError, TypeError):
                    c = None
                if isinstance(c, dict):
                    plan = _design_plan_from_candidate(c)
                    out[r["scenario_id"]] = {
                        "targets": plan.get("targets") or [],
                        "sl": plan.get("sl"),
                    }
        except sqlite3.Error:
            break  # scenarios 테이블 부재 → 도면 조인 생략(복기의 나머지는 유지)
    return out


def _finite_num(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _reached_tp(direction: Any, exit_price: Any, targets: list[dict[str, Any]]) -> bool | None:
    """청산가가 도면 익절 좌표에 도달했나 — 순수 산술(부호·좌표 비교, 봇 값만).

    LONG = 청산가 ≥ 최근접(최저) 도면 TP · SHORT = 청산가 ≤ 최근접(최고) 도면 TP. 도면 TP 가 없거나
    방향/가격이 불명확하면 None(판정 불가 — 조용한 False 로 위조하지 않는다).
    """
    try:
        ep = float(exit_price)
    except (TypeError, ValueError):
        return None
    prices: list[float] = []
    for t in targets:
        p = t.get("price")
        try:
            if p is not None:
                prices.append(float(p))
        except (TypeError, ValueError):
            pass
    if not prices:
        return None
    d = str(direction or "").upper()
    if d == "LONG":
        return ep >= min(prices)
    if d == "SHORT":
        return ep <= max(prices)
    return None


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
        # 42i-a R 분모(per-unit risk)도 같은 ENTRY order fact 에서 온다 — 봇이 favorable_r 을
        # 계산할 때 쓰는 그 값(effect_store.py:6292-6307 → app/manage_execution._favorable_r:315-318,
        # ``stop_distance = initial_risk_cash / initial_quantity``). 구 스키마에 컬럼이 없을 수
        # 있어 존재 확인 후에만 SELECT 한다(없으면 R 환산은 사유와 함께 미산출).
        fact_cols = _table_columns(conn, "execution_order_facts")
        has_risk_denom = "initial_risk_cash" in fact_cols and "order_quantity" in fact_cols
        denom_select = (
            ", f.initial_risk_cash, f.order_quantity" if has_risk_denom else ""
        )
        for r in conn.execute(
            "SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side, "
            f"f.leverage, f.style, f.strategy_id{denom_select} "  # noqa: S608 - 리터럴만 분기
            "FROM execution_order_facts f "
            "JOIN effect_outbox o ON o.client_order_id = f.client_order_id "
            "WHERE o.action = ?",
            (_OA_ENTRY,),
        ):
            risk_cash = _row_get(r, "initial_risk_cash")
            qty0 = _row_get(r, "order_quantity")
            per_unit_risk, denom_reason = _per_unit_risk(risk_cash, qty0, has_risk_denom)
            meta[_pos_id(r["scenario_id"], r["leg_id"], r["symbol"], r["position_side"])] = {
                "leverage": r["leverage"],
                "trade_style": r["style"],
                "signal_engine": r["strategy_id"],
                "initial_risk_cash": risk_cash,
                "initial_quantity": qty0,
                "per_unit_risk": per_unit_risk,
                "per_unit_risk_reason": denom_reason,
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
                # R 환산 재료(SL/TP 거리를 R 로 읽기 위한 분모 — 봇의 favorable_r 분모와 동일식).
                "initial_risk_cash": m.get("initial_risk_cash"),
                "initial_quantity": m.get("initial_quantity"),
                "per_unit_risk": m.get("per_unit_risk"),
                "per_unit_risk_reason": m.get(
                    "per_unit_risk_reason",
                    "이 포지션의 ENTRY order fact 를 찾지 못함(원장 조인 실패)",
                ),
                # outlook 서사 정합도의 최저점([-1,1] · manage/outlook.py) — **R 배수가 아니다**.
                # MAE 와 혼동하지 않도록 이름 그대로 싣는다(구 스키마면 None).
                "conformance_trough": _row_get(r, "conformance_trough"),
                "hold_min": _minutes_since(e.get("observed_at"), now),
                # 마크가는 durable effect store 에 없다 — 아래에서 V3 관측 원장(flow_observations)의
                # 실측 마크로 채운다(있을 때만; 없으면 None = 미확인 그대로).
                "mark_price": None,
                "unrealized_pnl_usdt": None,
                "roe_pct": None,
            })

        # 도면(설계 좌표) 조인 — 모든 포지션은 시나리오에서 나온다(position_id 첫 세그먼트 =
        # scenario_id). scenarios.candidate_json 을 read-only 조인해 진입 밴드·도면 SL·도면 TP 를
        # 카드에 인용하고, live SL/TP 와 구분·대조한다(빈칸 사유 명시). 같은 열린 conn 사용.
        _attach_position_plans(conn, opens)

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

        # 복기 재료(청산 사후분석) — 표시된 청산 fill 의 포지션별 실현 net-R·ADD 유무(runtime.sqlite3)
        # 와 도면 익절/SL(scenarios). 같은 열린 conn 사용(추가 연결 없음). 관리결정 저널(learning.
        # sqlite3)은 별 DB 라 conn 닫은 뒤 아래에서 읽는다.
        exit_pids = {str(e["position_id"]) for e in exits if e.get("position_id")}
        exit_realized = _exit_realized_by_position(conn, exit_pids)
        exit_sids = {pid.split(":")[0] for pid in exit_pids if pid}
        design_by_sid = _design_targets_by_sid(conn, exit_sids)

        # all closing fills chronological → daily curve + summary (read-only arithmetic)
        closes = conn.execute(
            "SELECT observed_at, net_pnl, net_r, position_id, quantity FROM shadow_account_fills "
            "WHERE action NOT IN (?, ?) ORDER BY observed_at",
            (_OA_ENTRY, _OA_ADD),
        ).fetchall()

        # 펀딩 정산 원장(``shadow_funding_settlements``) — 봇이 grid 별 정산액을 불변 provenance 로
        # 남긴다(effect_store.py:9379-9384). 계정 state 의 누적 ``funding_pnl`` 과 짝이며, 비용 축의
        # "몇 번 정산돼 얼마"를 화면이 말할 수 있게 한다. 테이블은 스키마 세대차로 없을 수 있으므로
        # **자체 fail-soft** — 여기서 예외를 흘리면 계정 패널 전체가 죽는다(사유만 남기고 계속).
        funding_settlements: dict[str, Any] = {}
        try:
            fr = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(funding_amount), 0.0) AS total, "
                "MAX(settlement_at) AS last_at FROM shadow_funding_settlements"
            ).fetchone()
            funding_settlements = {
                "count": int(fr["n"] or 0),
                "total": float(fr["total"] or 0.0),
                "last_at": fr["last_at"],
                "reason": None,
            }
        except sqlite3.Error as exc:
            funding_settlements = {
                "count": None, "total": None, "last_at": None,
                "reason": f"shadow_funding_settlements 읽기 실패: {exc}",
            }

        # 시가평가 자산곡선 — 같은 열린 커넥션에서 체결 원장을 재생한다(추가 연결 없음).
        # 실패해도 계정 패널 전체를 죽이지 않도록 자체 fail-soft(available=False + 사유)로 돌아온다.
        mtm = _build_mtm_equity(
            conn,
            _v3_observations_db_path(),
            _row_get(state_row, "seed_equity"),
            opens,
            _row_get(state_row, "cash_balance"),
            _row_get(state_row, "last_equity"),
        )
    except sqlite3.Error as exc:
        return False, {}, str(exc)
    finally:
        conn.close()

    # ── 복기 조립 — 관리결정 저널(learning.sqlite3) 직독 후 청산 fill 에 복기 카드 병합 ──
    # 봇이 실제 기록한 값만 인용(재판정 0). exit-regret verdict 는 이제 봇이 exit_reviews 에 durable
    # 하게 남기므로(M9-c 라이브 배선) 그 값을 그대로 인용한다. 두 소스는 별 테이블이라 독립 fail-soft:
    # manage_decisions(종결 판정·MFE) 는 있고 verdict 는 아직 성숙 전일 수 있다(그 반대도).
    _learning_db = _v3_learning_db_path()
    reviews_by_pid, reviews_ok, reviews_reason = _read_position_reviews(
        _learning_db, exit_pids,
    )
    verdicts_by_pid, verdicts_ok, verdicts_reason = _read_exit_verdicts_by_position(
        _learning_db, exit_pids,
    )
    # Pure read-only reader: its visibility cutoff and source digest authorize only
    # the capture fields. Historical verdicts and the sampled-R diagnostics stay intact.
    from auto_trade.research.learn.attribution import CASH_CAPTURE_KEYS
    from auto_trade.research.learn.exit_review import ExitReviewConflict, read_reviews_with_cash_capture
    captures_by_pid: dict[str, dict] = {}
    capture_read_error = None
    if exit_pids and Path(_learning_db).exists():
        try:
            captures_by_pid = {
                p["position_id"]: p for p in read_reviews_with_cash_capture(_learning_db, as_of=now)
                if p.get("capture_metric_version") == "cash_capture.v2"
                and p.get("position_id") in exit_pids
            }
        except (sqlite3.Error, ValueError, KeyError, TypeError, IndexError, ExitReviewConflict) as exc:
            capture_read_error = f"{type(exc).__name__}: {exc}"

    # ── 열린 포지션의 진행 R(현재·MFE·MAE) — 같은 저널을 열린 pid 로 한 번 더 읽는다.
    # 봇은 이 셋 중 MFE 만 durable 필드(``peak_favorable_price``)로 갖고, 현재 R·MAE 는 관리 tick
    # 저널에만 남는다. 그래서 화면의 "지금 몇 R"은 마지막 관리 tick 기준이며(그 시각을 함께 싣는다),
    # MAE 는 저널 표본의 최소다 — 두 사실 모두 라벨로 전달한다(추정으로 메우지 않는다).
    open_pids = {str(p.get("position_id")) for p in opens if p.get("position_id")}
    open_reviews, open_reviews_ok, open_reviews_reason = _read_position_reviews(
        _learning_db, open_pids,
    )
    for p in opens:
        core = open_reviews.get(str(p.get("position_id") or "")) or {}
        missing = (
            open_reviews_reason if not open_reviews_ok
            else "이 포지션의 관리 판정 기록 없음(진입 직후 — 다음 관리 tick 에 채워집니다)"
        )
        has_denominator = p.get("per_unit_risk") is not None
        denom_note = None if has_denominator else p.get("per_unit_risk_reason")
        p["current_r"] = core.get("favorable_r_last")
        p["current_r_at"] = core.get("favorable_r_last_at")
        p["current_r_reason"] = None if p["current_r"] is not None else (
            denom_note or (missing if not core else "마지막 관리 tick 이 favorable_r 을 남기지 않음")
        )
        p["mfe_r"] = core.get("mfe_r")
        p["mfe_r_reason"] = None if p["mfe_r"] is not None else (
            denom_note or (missing if not core else "관리 tick 이 max_favorable_r 을 남기지 않음")
        )
        p["mae_r"] = core.get("favorable_r_min")
        p["mae_r_reason"] = None if p["mae_r"] is not None else (
            denom_note or (missing if not core else "관리 tick 이 favorable_r 을 남기지 않음")
        )
        p["mae_r_basis"] = (
            "관리 저널 tick 표본의 favorable_r 최소 "
            f"(표본 {core.get('favorable_r_n') or 0}틱) — 봇은 불리 극단을 durable 로 적재하지 "
            "않으므로 tick 사이의 진짜 최저는 아닙니다."
        )
        p["manage_decision_count"] = core.get("decision_count") or 0
    for e in exits:
        pid = str(e.get("position_id") or "")
        core = reviews_by_pid.get(pid) or {}
        agg = exit_realized.get(pid) or {}
        dz = design_by_sid.get(pid.split(":")[0]) or {}
        targets = dz.get("targets") or []
        mfe = core.get("mfe_r")
        realized = agg.get("realized_net_r")
        has_add = bool(agg.get("has_add"))
        capture: float | None = None
        cap_note = ""
        if realized is not None and _finite_num(mfe) and mfe > 0:
            if has_add:
                cap_note = "ADD 포함 — MFE(진입R)와 실현(블렌드R) 단위 상이, 캡처율 미산출"
            else:
                capture = realized / mfe
        elif mfe is None:
            cap_note = "MFE 미기록(관리 tick 위험분모 부재)"
        elif realized is None:
            cap_note = "실현 net-R 미집계(net_pnl/initial_risk_cash 컬럼 없음 또는 일부 None)"
        elif not (_finite_num(mfe) and mfe > 0):
            cap_note = "MFE ≤ 0 — 유리 이동 없음(캡처율 정의 불가)"
        has_core = bool(core)
        e["review"] = {
            "available": has_core,
            "reason": None if has_core else (
                reviews_reason or "이 포지션의 관리 판정 기록 없음(진입 직후 청산 등)"
            ),
            # 보호주문(STOP/TP) 수동청산은 같은 tick 관리결정이 없을 수 있다 → terminal 은 맥락(원인 아님).
            "exit_channel": (
                "protective_leg" if e.get("close_type") == _OA_PROTECT else "manage_reduce"
            ),
            "terminal_situation": core.get("terminal_situation"),
            "terminal_reason": core.get("terminal_reason"),
            "terminal_route": core.get("terminal_route"),
            "terminal_action": core.get("terminal_action"),
            "decision_count": core.get("decision_count") or 0,
            "mfe_r": mfe,
            "realized_net_r": realized,
            "fill_net_r": e.get("net_r"),
            # This read-model has sampled EntryR extrema, not an executable cash
            # path. Preserve its old diagnostic separately; do not resurrect a
            # ratio the versioned exit-review producer intentionally leaves null.
            "capture_ratio": None,
            "capture_note": cap_note or "현금 청산 경로 미기록 — 포획률 미측정",
            "capture_status": "unavailable",
            "capture_coverage": "decision_sampled_r_only",
            "legacy_capture_ratio": capture,
            "legacy_capture_basis": "realized R / decision-sampled price MFE R",
            "has_add": has_add,
            "suppressed_unique": core.get("suppressed_unique") or [],
            "design_targets": targets,
            "design_sl": dz.get("sl"),
            "reached_tp": _reached_tp(e.get("direction"), e.get("exit_price"), targets),
            # 봇 exit-regret verdict(exit_reviews 직독). 없으면 None → 템플릿이 "판정 대기(성숙 중)".
            "verdict": verdicts_by_pid.get(pid),
            "regret_status": _REGRET_PENDING,
        }
        cash_capture = captures_by_pid.get(pid)
        if cash_capture is not None:
            e["review"].update({k: cash_capture[k] for k in CASH_CAPTURE_KEYS if k in cash_capture})
            e["review"]["capture_note"] = (
                "관측 호가 청산 표본과 종결 현금 비교 — 관측 사이 최대값은 미확인"
                if cash_capture["capture_status"] == "available"
                else f"현금 포획률 미측정: {cash_capture['capture_reason']}"
            )
        e["review"]["capture_read_error"] = capture_read_error

    daily_map: dict[str, list[float]] = {}  # date -> [net_pnl_sum, count]
    total_closed = 0
    win = 0
    r_vals: list[float] = []
    today = now.astimezone(_KST).strftime("%Y-%m-%d")  # KST 일 경계(텔레그램·대표님 시간대와 일치)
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
        day = _kst_day_of(r["observed_at"]) or str(r["observed_at"] or "")[:10]  # KST 일 버킷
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
            # 펀딩 손익 — 계정 state 에 실존하는 컬럼인데 리더가 한 번도 읽지 않아 화면에 도달하지
            # 못했다(2026-09-03 §3-O① 소비자 단절). 봇 equity 정의의 3항 중 하나다
            # (risk/portfolio_reducer.py:209 — equity = cash + funding + unrealized).
            # 구 스키마 DB 에는 컬럼이 없을 수 있어 _row_get 으로 fail-soft(None = 미확인).
            "funding_pnl": _row_get(state_row, "funding_pnl"),
            "funding_settlements": funding_settlements,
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
        "mtm": mtm,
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
        "review_meta": {
            "reviews_available": reviews_ok,
            "reviews_reason": reviews_reason,
            "verdicts_available": verdicts_ok,
            "verdicts_reason": verdicts_reason,
            "verdict_count": len(verdicts_by_pid),
            "regret_status": _REGRET_PENDING,
            "source": (
                "learning.sqlite3 manage_decisions(종결 판정·MFE·억눌린 대안) + exit_reviews"
                "(봇 exit-regret verdict good/regret/보류·markout) + runtime.sqlite3 "
                "shadow_account_fills(실현 net-R·청산가) 직독 조인 — 봇 값 인용·산술만(재판정 0)"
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
_V3_HYPERLIQUID_DB_FILENAME = "hyperliquid_observations.sqlite3"
_V3_MACRO_RELEASE_DB_FILENAME = "macro_releases.sqlite3"
_V3_PUBLIC_FIGURE_DB_FILENAME = "public_figure_posts.sqlite3"
# 관찰 서술 원장(모든 심볼 · 매 스캔 tick). 봇이 실제로 관찰·판정한 시장 상태(현재가·regime 2축·
# 변동성·VPVR 매물대·데이터 건강)의 durable 요약 — 대시보드 관찰 카드의 1차 소스(봇 사고의 거울).
_V3_OBS_SNAPSHOTS_DB_FILENAME = "observation_snapshots.sqlite3"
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


def _v3_hyperliquid_db_path() -> Path:
    return _v3_sibling_db_path(
        _V3_HYPERLIQUID_DB_FILENAME, "CRYPTO_V3_HYPERLIQUID_DB"
    )


def _v3_macro_release_db_path() -> Path:
    return _v3_sibling_db_path(
        _V3_MACRO_RELEASE_DB_FILENAME, "CRYPTO_V3_MACRO_RELEASE_DB"
    )


def _v3_public_figure_db_path() -> Path:
    return _v3_sibling_db_path(
        _V3_PUBLIC_FIGURE_DB_FILENAME, "CRYPTO_V3_PUBLIC_FIGURE_DB"
    )


def _briefing_source_health(
    connection: sqlite3.Connection,
    *,
    now: datetime,
    stale_after_seconds: float,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT source, status, last_attempt_at, last_success_at, row_count, "
        "error_code, next_retry_at FROM briefing_source_health "
        "WHERE last_attempt_at <= ? ORDER BY source",
        (now.isoformat(),),
    ).fetchall()
    health: list[dict[str, Any]] = []
    for source in rows:
        item = dict(source)
        attempt = _parse_ts(item.get("last_attempt_at"))
        success = _parse_ts(item.get("last_success_at"))
        item["attempt_age_seconds"] = (
            round(max(0.0, (now - attempt.astimezone(timezone.utc)).total_seconds()), 3)
            if attempt is not None
            else None
        )
        item["age_seconds"] = (
            round(max(0.0, (now - success.astimezone(timezone.utc)).total_seconds()), 3)
            if success is not None
            else None
        )
        item["age_s"] = item["age_seconds"]
        item["stale"] = bool(
            item["age_seconds"] is None
            or item["age_seconds"] > stale_after_seconds
        )
        health.append(item)
    return health


def _read_briefing_section(
    path: Path,
    *,
    section: str,
    now: datetime,
) -> dict[str, Any]:
    """Read a macro/public observation DB at one PIT cutoff, fail-soft and read-only."""
    is_macro = section == "macro"
    schema = "macro_release_collection.v1" if is_macro else "public_figure_collection.v1"
    result: dict[str, Any] = {
        "schema": schema,
        "status": "EMPTY",
        "as_of": now.isoformat(),
        "rows": [],
        "source_health": [],
        "stale": None,
        "blank_reason": None,
        "error": None,
    }
    if not path.exists():
        result["blank_reason"] = (
            "매크로 발표 관측 원장 미생성 — 수집기 첫 실행 대기."
            if is_macro
            else "검증된 인물·기관 관측 원장 미생성 — 수집기 첫 실행 대기."
        )
        return result
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro",
            uri=True,
            timeout=_V3_CONNECT_TIMEOUT,
        )
        connection.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        result.update(
            status="UNAVAILABLE",
            error=f"{type(exc).__name__}",
            blank_reason="브리핑 관측 원장 열기 실패.",
        )
        return result
    cutoff = now.isoformat()
    try:
        if is_macro:
            raw_rows = connection.execute(
                """
                SELECT payload_json FROM macro_release_snapshots AS outer_row
                WHERE captured_at_utc <= ?
                  AND captured_at_utc = (
                    SELECT MAX(inner_row.captured_at_utc)
                    FROM macro_release_snapshots AS inner_row
                    WHERE inner_row.event_id = outer_row.event_id
                      AND inner_row.captured_at_utc <= ?
                  )
                """,
                (cutoff, cutoff),
            ).fetchall()
            stale_after = 90000.0
        else:
            raw_rows = connection.execute(
                "SELECT payload_json FROM public_figure_posts "
                "WHERE collected_at_utc <= ? "
                "ORDER BY published_at_utc DESC, post_id ASC LIMIT 100",
                (cutoff,),
            ).fetchall()
            stale_after = 1800.0
        result["source_health"] = _briefing_source_health(
            connection, now=now, stale_after_seconds=stale_after
        )
    except sqlite3.Error as exc:
        result.update(
            status="UNAVAILABLE",
            error=f"{type(exc).__name__}",
            blank_reason="브리핑 관측 스키마 읽기 실패.",
        )
        return result
    finally:
        connection.close()

    expected_schema = "macro_release.v1" if is_macro else "public_figure_post.v1"
    rows: list[dict[str, Any]] = []
    invalid_rows = 0
    for raw_row in raw_rows:
        try:
            payload = json.loads(str(raw_row["payload_json"]))
        except (TypeError, json.JSONDecodeError):
            invalid_rows += 1
            continue
        if not isinstance(payload, dict) or payload.get("schema") != expected_schema:
            invalid_rows += 1
            continue
        if not is_macro:
            assets = {
                str(asset).upper() for asset in payload.get("mapped_assets") or []
            }
            if not assets.intersection({"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "CRYPTO"}):
                continue
            if not str(payload.get("url") or "").startswith("https://"):
                invalid_rows += 1
                continue
        rows.append(payload)
    if is_macro:
        rows.sort(
            key=lambda row: str(
                row.get("released_at_utc") or row.get("scheduled_at_utc") or ""
            ),
            reverse=True,
        )
    result["rows"] = rows[:100]
    result["stale"] = bool(result["source_health"]) and all(
        bool(row.get("stale")) or row.get("status") != "OK"
        for row in result["source_health"]
    )
    if rows:
        result["status"] = "DEGRADED" if invalid_rows else "OBSERVED"
    elif invalid_rows:
        result.update(
            status="UNAVAILABLE",
            error="INVALID_ROWS",
            blank_reason="유효한 브리핑 관측 행이 없음.",
        )
    else:
        result["blank_reason"] = "관측 원장은 있으나 현재 시점 이전 행이 없음."
    return result


def _read_briefing_observations(now: datetime | None = None) -> dict[str, Any]:
    cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    macro = _read_briefing_section(
        _v3_macro_release_db_path(), section="macro", now=cutoff
    )
    people = _read_briefing_section(
        _v3_public_figure_db_path(), section="people", now=cutoff
    )
    return {
        "schema": "briefing_observations.v1",
        "as_of": cutoff.isoformat(),
        "macro_releases": macro,
        "public_figures": people,
        "source_health": [
            *macro.get("source_health", []),
            *people.get("source_health", []),
        ],
        "observational_only": True,
    }


def _read_macro_history(path: Path | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """Read current-vintage monthly references without claiming release-time knowledge."""
    target = path or Path(__file__).resolve().parents[1] / "data" / "reference" / "macro_monthly_history.sqlite3"
    cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    result = {"schema":"macro_monthly_history.v1", "available":False, "series":[],
              "reason":None, "as_of":cutoff, "observational_only":True,
              "note":"최신 수집 vintage의 월별 참고자료. 과거 발표시각에 알려졌던 값이 아니며 예상치를 추정하지 않습니다."}
    if not target.exists():
        result["reason"] = "월별 역사자료 미확보"
        return result
    connection = None
    try:
        connection = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        rows = connection.execute("SELECT payload_json FROM macro_monthly_history o WHERE received_at_utc<=? AND received_at_utc=(SELECT MAX(i.received_at_utc) FROM macro_monthly_history i WHERE i.kind=o.kind AND i.received_at_utc<=?) ORDER BY kind", (cutoff,cutoff)).fetchall()
        series = [json.loads(row[0]) for row in rows]
        if any(s.get("schema") != "macro_monthly_series.v1" for s in series):
            raise ValueError("monthly schema mismatch")
        for s in series:
            points = s.get("points") or []
            s["coverage"] = {"start":points[0]["period"] if points else None,
                             "end":points[-1]["period"] if points else None,"months":len(points),
                             "actual_months":sum(p.get("actual") is not None for p in points)}
        result.update(available=bool(series), series=series, reason=None if series else "조회 시각 이전 월별 수집자료 없음")
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result["reason"] = f"월별 참고자료 읽기 실패: {type(exc).__name__}"
    finally:
        if connection is not None:
            connection.close()
    return result


def _read_hyperliquid_history(path: Path | None = None, *, now: datetime | None = None,
                              asset: str | None = None, limit: int | None = None) -> dict[str, Any]:
    """All saved captures, with population/coverage changes visible; never infer flows.

    ``asset`` 는 **SQL 로** 좁힌다. 이 조인은 capture 924회 × 자산 155종 = 143,780행이고, 전량을
    직렬화한 ``/api/hyperliquid/cohort`` 응답이 실측 41.37 MB · 7.8 s 였다(2026-09-14). 화면은
    한 번에 한 자산만 그리므로 그 자산만 읽는다. ``limit`` 은 **가장 최근 N점**만 남긴다 —
    ``same_cohort_as_previous`` 는 전체 순회 뒤에 자르므로 값이 바뀌지 않는다.
    """
    target = path or _v3_hyperliquid_db_path()
    cutoff = (now or datetime.now(timezone.utc)).timestamp()
    asset_filter = str(asset).strip() if asset not in (None, "") else None
    try:
        row_limit = None if limit is None else max(0, int(limit))
    except (TypeError, ValueError):
        row_limit = None
    result = {"schema":"hyperliquid_history.v1","available":False,"history":[],"reason":None,
              "asset":asset_filter,"history_limit":row_limit,"history_total":None,"history_truncated":False,
              "observational_only":True,"note":"명목 변화는 가격·모집단·수집범위 변화도 포함하며 자금 유입/매수량이 아닙니다. 저장된 capture부터 표시합니다."}
    if not target.exists():
        result["reason"] = "공개 지갑 capture 이력 미생성"
        return result
    connection = None
    try:
        connection = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        connection.row_factory = sqlite3.Row
        if row_limit == 0:
            # 이력 0점을 요청했으면 조인 자체를 돌리지 않는다. 이 조인은 143,780행이고 실측
            # 2.09 s 인데, 그 결과를 한 줄도 쓰지 않으면서 치르는 비용이다(첫 브리핑 페인트 경로).
            capture_total = connection.execute(
                "SELECT COUNT(*) FROM hl_capture_runs WHERE captured_at+capture_span_seconds<=?",
                (cutoff,)).fetchone()[0]
            result.update(available=False, history=[], capture_count=int(capture_total),
                          history_total=None, history_truncated=bool(capture_total),
                          reason="이력 0점 요청(history_limit=0) — 자산을 선택하면 그 자산만 불러옵니다.")
            return result
        query = ("SELECT r.*,c.asset,c.payload_json FROM hl_capture_runs r "
                 "LEFT JOIN hl_consensus c ON c.capture_id=r.capture_id "
                 "WHERE r.captured_at+r.capture_span_seconds<=?")
        params: list[Any] = [cutoff]
        if asset_filter is not None:
            query += " AND c.asset=?"
            params.append(asset_filter)
        rows = connection.execute(query + " ORDER BY r.captured_at,r.capture_id,c.asset", params).fetchall()
        previous = {}
        capture_count = set()
        history = []
        for row in rows:
            capture_count.add(row["capture_id"])
            asset = row["asset"]
            if not asset or str(asset).lower().startswith("xyz:"):
                continue
            payload = json.loads(row["payload_json"])
            attempted, successful = row["attempted_wallets"], row["successful_wallets"]
            prior = previous.get(asset)
            point = {"asset":asset,"capture_id":row["capture_id"],
                     "captured_at":datetime.fromtimestamp(row["captured_at"],timezone.utc).isoformat(),
                     "capture_span_seconds":row["capture_span_seconds"],
                     "cohort_digest":row["cohort_digest"], "coverage_ratio":successful/attempted if attempted else None,
                     "attempted_wallets":attempted,"successful_wallets":successful,
                     "same_cohort_as_previous":None if prior is None else prior["cohort_digest"]==row["cohort_digest"],
                     **{key:payload.get(key) for key in ("long_notional","short_notional","net_notional","notional_long_ratio","wallet_count")}}
            previous[asset] = point
            history.append(point)
        total = len(history)
        if row_limit is not None and total > row_limit:
            # 자르는 것은 **직렬화 대상**이지 계산이 아니다 — same_cohort_as_previous 는 위에서
            # 전체를 순회하며 이미 정해졌다. 자른 사실은 숨기지 않고 표기한다.
            history = history[total - row_limit:] if row_limit else []
            result["history_truncated"] = True
        result.update(available=bool(history),history=history,capture_count=len(capture_count),
                      history_total=total,
                      reason=None if history else (
                          f"{asset_filter} 자산의 저장 capture 없음" if asset_filter and not total
                          else "요청한 이력 점수 0" if row_limit == 0 and total
                          else "조회 시각 이전 크립토 포지션 capture 없음"))
    except (sqlite3.Error,ValueError,TypeError,KeyError) as exc:
        result["reason"] = f"공개 지갑 이력 읽기 실패: {type(exc).__name__}"
    finally:
        if connection is not None:
            connection.close()
    return result


def _read_hyperliquid_cohort(now: datetime | None = None) -> dict[str, Any]:
    """Read the latest public-wallet consensus without importing bot code.

    This is an observation surface, never an account/position authority. Leaderboard
    aliases are deliberately absent because they are not verified identities.
    """
    current = now or datetime.now(timezone.utc)
    path = _v3_hyperliquid_db_path()
    empty = {
        "schema": "hyperliquid_wallet_consensus.v1",
        "status": "EMPTY",
        "source": "Hyperliquid public leaderboard + clearinghouseState",
        "observational_only": True,
        "identity_policy": "verified labels only; leaderboard aliases are not identities",
        "captured_at": None,
        "age_seconds": None,
        "stale": None,
        "attempted_wallets": 0,
        "successful_wallets": 0,
        "coverage_ratio": None,
        "cohort_digest": None,
        "cohort_counts": {},
        "members": [],
        "rows": [],
        "reason": None,
    }
    if not path.exists():
        empty["reason"] = "Hyperliquid 지갑 관측 원장 미생성 — 공개 수집기 첫 실행 대기."
        return empty
    try:
        conn = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT
        )
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        empty["status"] = "UNAVAILABLE"
        empty["reason"] = f"Hyperliquid 관측 원장 열기 실패: {type(exc).__name__}"
        return empty
    try:
        run = conn.execute(
            "SELECT capture_id, captured_at, cohort_digest, attempted_wallets, "
            "successful_wallets, capture_span_seconds FROM hl_capture_runs "
            "ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
        if run is None:
            empty["reason"] = "Hyperliquid 관측 원장은 있으나 완료된 capture가 없음."
            return empty
        rows = conn.execute(
            "SELECT asset, payload_json FROM hl_consensus WHERE capture_id = ? ORDER BY asset",
            (run["capture_id"],),
        ).fetchall()
        member_rows = conn.execute(
            "SELECT wallet_id, cohorts_json, metrics_json FROM hl_cohort_members "
            "WHERE capture_id = ? ORDER BY wallet_id",
            (run["capture_id"],),
        ).fetchall()
    except sqlite3.Error as exc:
        empty["status"] = "UNAVAILABLE"
        empty["reason"] = f"Hyperliquid 관측 스키마 읽기 실패: {type(exc).__name__}"
        return empty
    finally:
        conn.close()
    captured = datetime.fromtimestamp(float(run["captured_at"]), timezone.utc)
    age = max(0.0, (current.astimezone(timezone.utc) - captured).total_seconds())
    attempted = int(run["attempted_wallets"])
    successful = int(run["successful_wallets"])
    parsed_rows: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            parsed_rows.append(payload)
    members: list[dict[str, Any]] = []
    cohort_counts: dict[str, int] = {}
    for row in member_rows:
        try:
            cohorts = json.loads(row["cohorts_json"])
            metrics = json.loads(row["metrics_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(cohorts, list) or not isinstance(metrics, dict):
            continue
        member = {**metrics, "address": row["wallet_id"], "cohorts": cohorts}
        members.append(member)
        for cohort in cohorts:
            name = str(cohort)
            cohort_counts[name] = cohort_counts.get(name, 0) + 1
    return {
        **empty,
        "status": "OBSERVED" if parsed_rows else "NO_POSITIONS",
        "captured_at": captured.isoformat(),
        "age_seconds": round(age, 3),
        "stale": age > 1800.0,
        "attempted_wallets": attempted,
        "successful_wallets": successful,
        "coverage_ratio": round(successful / attempted, 4) if attempted else None,
        "capture_span_seconds": float(run["capture_span_seconds"]),
        "cohort_digest": run["cohort_digest"],
        "cohort_counts": cohort_counts,
        "members": members,
        # HIP-3 ``xyz:*`` markets are equity proxies, not crypto.  Preserve them as an explicit
        # secondary collection while keeping the default whale lens asset-pure.
        "rows": [
            row for row in parsed_rows
            if not str(row.get("asset") or "").lower().startswith("xyz:")
        ],
        "equity_proxy_rows": [
            row for row in parsed_rows
            if str(row.get("asset") or "").lower().startswith("xyz:")
        ],
        "reason": None if parsed_rows else "선정 지갑의 공개 미결제 포지션이 없음.",
    }


def _v3_obs_snapshots_db_path() -> Path:
    return _v3_sibling_db_path(_V3_OBS_SNAPSHOTS_DB_FILENAME, "CRYPTO_V3_OBS_SNAPSHOTS_DB")


# ── 관찰 스냅샷 직독 (observation_snapshots.sqlite3 · read-only · 봇 사고의 거울) ──────────
# 봇은 매 스캔 tick 전 심볼(degraded 포함)의 관찰 요약을 이 durable store 에 적재한다
# (``auto_trade.storage.observation_snapshots.SqliteObservationSnapshotStore``). 대시보드는 이 store 를
# mode=ro 로 직독해 **시나리오 유무와 무관하게** 각 심볼의 시장 스토리(현재가·regime·변동성·매물대)를
# 인용한다 — 재계산·재판정 0(모든 값이 봇이 이미 계산해 적재한 것). auto_trade import 없음.
#
# KO 라벨 = 봇 enum 값(스키마 실확인)의 한글 표기일 뿐 판정 변형이 아니다:
#   regime = auto_trade.market_data.models.MarketRegime {trend/range/transition/unknown}
#   overlay = MarketOverlay {vol_shock/liquidity_drought/liquidation_cascade/derivative_dislocation/
#             contagion/event_window/data_degraded/exchange_degraded}
#   level_book_quality = auto_trade.structure.models.LevelBookQuality {valid/degraded/unusable}
#   level kind = LevelKind {vpvr_hvn/vpvr_poc/vpvr_lvn/swing/session/round/avwap/projected_liquidation}
_OBS_REGIME_KO = {
    "trend": "추세", "range": "횡보", "transition": "전환", "unknown": "미상",
}
_OBS_OVERLAY_KO = {
    "vol_shock": "변동성 급등", "liquidity_drought": "유동성 고갈",
    "liquidation_cascade": "청산 캐스케이드", "derivative_dislocation": "파생 괴리(펀딩)",
    "contagion": "전이", "event_window": "이벤트 구간",
    "data_degraded": "데이터 저하", "exchange_degraded": "거래소 저하",
}
_OBS_LEVEL_QUALITY_KO = {"valid": "정상", "degraded": "저하", "unusable": "사용불가"}
_OBS_LEVEL_KIND_KO = {
    "vpvr_hvn": "HVN(고물량)", "vpvr_poc": "POC(최대물량)", "vpvr_lvn": "LVN(저물량)",
    "swing": "스윙", "session": "세션", "round": "라운드", "avwap": "AVWAP",
    "projected_liquidation": "청산예상선",
}
# evidence 문자열 verbatim 포맷(auto_trade.market_data.conditions.py:462-490 실확인) 파서 —
#   "regime=trend adx=27.30 hurst=0.610 bars=200"
#   "vol_shock off transition=held atr_pct_percentile=42.5 in_band(exit50,enter85]"
#   "derivative_dislocation abs_funding=0.00012<enter0.003"
# adx/hurst 는 표본 부족 시 "none" 문자열(정직히 None 으로 남긴다).
_OBS_ATR_PCT_RE = re.compile(r"atr_pct_percentile=([\d.]+)")
_OBS_ADX_RE = re.compile(r"\badx=([\d.]+|none)\b")
_OBS_HURST_RE = re.compile(r"\bhurst=([\d.]+|none)\b")
_OBS_VOL_SHOCK_RE = re.compile(r"vol_shock (on|off) transition=(\w+)")
_OBS_FUNDING_RE = re.compile(r"abs_funding=([\d.]+)")


_OBS_LEVEL_ROLE_KO = {"support": "지지", "resistance": "저항", "node": "매물대"}


def _obs_near_levels(levels: dict[str, Any]) -> dict[str, Any]:
    """levels_json 의 U14 ``near_levels`` 파티션 — **'없음'과 '미기록'을 절대 섞지 않는다**.

    셋을 가른다(순서가 곧 계약이다):

      1. ``error`` 가 있으면 그 프레임은 레벨북을 **만들지 못했다** — 빈 목록은 관측이 아니라
         관측 실패다(생산자 ``app/scan.py`` 의 level_book=None 분기가 어떤 파티션도 싣지 않는다).
      2. ``near_levels`` 키가 **없으면** 이 행은 U14 이전이라 근거리 계보가 애초에 기록되지
         않았다 — 화면이 "근거리 구조 없음"이라고 말하면 그건 거짓말이다.
      3. 키가 있고 목록이 비었으면 그것은 **진짜 판독**이다("그 프레임엔 다중-터치 수평선이 없었다").

    값은 전부 봇이 적재한 것의 인용이다(재계산 0). ``rejection_count`` 의 ``None`` 은 "그 계보가
    세지 않는 사실", ``0`` 은 "닿았지만 한 번도 되돌려지지 않았다" — 생산자가 구분해 실은 두 상태를
    여기서 합치지 않는다.
    """
    out: dict[str, Any] = {
        "recorded": False, "reason": None, "levels": [], "truncated": None,
    }
    error = levels.get("error")
    if error:
        out["reason"] = f"레벨북 생성 실패({error}) — 이 프레임은 근거리 구조를 판정하지 못했습니다."
        return out
    if "near_levels" not in levels:
        out["reason"] = "이 관찰 행에는 근거리 레벨이 기록되지 않았습니다(U14 이전 적재분)."
        return out
    out["recorded"] = True
    raw = levels.get("near_levels")
    arr = raw if isinstance(raw, list) else []
    # 절단 건수가 없으면 **미확인(None)**이다 — 0 은 "안 잘렸다"는 주장이라 섞으면 안 된다.
    truncated = levels.get("near_levels_truncated")
    out["truncated"] = (
        truncated if isinstance(truncated, int) and not isinstance(truncated, bool) else None
    )
    for it in arr:
        if not isinstance(it, dict):
            continue
        role = it.get("role")
        out["levels"].append({
            "id": it.get("id"),
            "low": it.get("lo"),
            "price": it.get("mid"),
            "high": it.get("hi"),
            "role": role,
            "role_ko": _OBS_LEVEL_ROLE_KO.get(str(role), role),
            "timeframe": it.get("timeframe"),
            "touch_count": it.get("touch_count"),
            "rejection_count": it.get("rejection_count"),
            "newest_touch_at": it.get("newest_touch_at"),
            "confirmed_at": it.get("confirmed_at"),
            "strength": it.get("base_strength"),
        })
    if not out["levels"]:
        out["reason"] = "이 프레임에 다중-터치 근거리 수평선이 없었습니다(관측됨 · 실제 0건)."
    return out


def _obs_levels(levels: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """levels_json 의 한 파티션(supports/resistances/nodes)을 표시 dict 리스트로 — 좌표 인용만."""
    arr = levels.get(key) if isinstance(levels.get(key), list) else []
    out: list[dict[str, Any]] = []
    for it in arr:
        if not isinstance(it, dict):
            continue
        kind = it.get("kind")
        out.append({
            "price": it.get("price"),
            "kind": kind,
            "kind_ko": _OBS_LEVEL_KIND_KO.get(str(kind), kind),
            "role": it.get("role"),
            "strength": it.get("strength"),
            "timeframe": it.get("timeframe"),
        })
    return out


def _observation_story(row: sqlite3.Row, now: datetime) -> dict[str, Any]:
    """한 관찰 스냅샷 행 → 화면 표시 dict(봇이 적재한 값 verbatim 인용 + 나이는 산술).

    evidence 문자열에 봇이 이미 박아둔 ADX/Hurst/ATR% 백분위/vol_shock 상태를 정규식으로 **꺼내기만**
    한다(재계산 없음). ``mark_price`` 는 nullable — degraded 심볼도 행이 있으므로 관찰면은 비지 않는다.
    """
    try:
        evidence = json.loads(row["condition_evidence"]) if row["condition_evidence"] else []
    except (json.JSONDecodeError, TypeError):
        evidence = []
    evidence = [str(e) for e in evidence] if isinstance(evidence, list) else []
    blob = " ".join(evidence)

    def _num(rx: "re.Pattern[str]") -> float | None:
        m = rx.search(blob)
        if not m:
            return None
        raw = m.group(1)
        if raw == "none":
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    vs = _OBS_VOL_SHOCK_RE.search(blob)
    obs_at_iso: str | None = None
    age_min: float | None = None
    try:
        dt = datetime.fromtimestamp(float(row["observed_at"]), timezone.utc)
        obs_at_iso = dt.isoformat()
        age_min = round((now - dt).total_seconds() / 60.0, 1)
    except (TypeError, ValueError, OSError, OverflowError):
        pass

    overlays = [o for o in str(row["overlays"] or "").split(",") if o]
    regime = str(row["regime"] or "")
    try:
        levels = json.loads(row["levels_json"]) if row["levels_json"] else {}
    except (json.JSONDecodeError, TypeError):
        levels = {}
    levels = levels if isinstance(levels, dict) else {}
    supports = _obs_levels(levels, "supports")
    resistances = _obs_levels(levels, "resistances")
    nodes = _obs_levels(levels, "nodes")
    near_levels = _obs_near_levels(levels)
    poc = next((n.get("price") for n in nodes if n.get("kind") == "vpvr_poc"), None)
    quality = str(row["level_book_quality"] or "")
    try:
        revision = int(row["condition_revision"])
    except (TypeError, ValueError):
        revision = None

    return {
        "mark_price": row["mark_price"],
        "data_health": str(row["data_health"] or ""),
        "regime": regime,
        "regime_ko": _OBS_REGIME_KO.get(regime, regime or None),
        "overlays": overlays,
        "overlays_ko": [_OBS_OVERLAY_KO.get(o, o) for o in overlays],
        "atr_pct_percentile": _num(_OBS_ATR_PCT_RE),
        "adx": _num(_OBS_ADX_RE),
        "hurst": _num(_OBS_HURST_RE),
        "vol_shock_on": (vs.group(1) == "on") if vs else None,
        "abs_funding": _num(_OBS_FUNDING_RE),
        "evidence": evidence,
        "condition_revision": revision,
        "level_book_quality": quality,
        "level_book_quality_ko": _OBS_LEVEL_QUALITY_KO.get(quality, quality or None),
        "supports": supports,
        "resistances": resistances,
        "nodes": nodes,
        "near_levels": near_levels,
        "poc": poc,
        "observed_at": obs_at_iso,
        "age_min": age_min,
    }


def _read_v3_observation_snapshots(
    db_path: Path,
) -> tuple[dict[str, dict[str, Any]], str | None]:
    """심볼별 최신 관찰 스냅샷 → ``({SYMBOL: story}, blank_reason)`` (read-only, fail-soft).

    저장소의 동일한 관측·개정 시각 순서와 가시성 규칙으로 심볼별 최신 1행을
    읽는다. 파일 부재/비어있음/읽기 실패는 **조용한 폴백이 아니라** 사유 문자열로 돌려준다 —
    화면이 "관찰 데이터 축적 중" 을 정직하게 표기하도록(숨김≠해결 §3-N⑤-전제).
    """
    out: dict[str, dict[str, Any]] = {}
    if not db_path.exists():
        return out, f"관찰 원장 없음({db_path.name}) — 관찰 데이터 축적 중(스캔 tick 대기)."
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        return out, f"관찰 원장 열기 실패: {exc}"
    now = datetime.now(timezone.utc)
    try:
        from auto_trade.storage.observation_snapshots import latest_observation_rows
        rows = latest_observation_rows(conn)
    except sqlite3.Error as exc:
        conn.close()
        return out, f"관찰 원장 조회 실패: {exc}"
    conn.close()
    for r in rows:
        sym = str(r["symbol"] or "").upper()
        if not sym:
            continue
        out[sym] = _observation_story(r, now)
    if not out:
        return out, "관찰 원장 비어 있음 — 아직 기록된 관찰 tick 없음(스캔 대기)."
    return out, None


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

    **컬럼 적응형(column-adaptive)이다.** ``auto_trade.storage.kill`` 은 구성 시점에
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
        "effect": _kill_effect_text(active, kill_reason, manual_reason),
    }, None


def _kill_effect_text(active: bool, kill_reason: str, manual_reason: str) -> str:
    """이 킬이 실제로 무엇을 하는지 — 봇의 정책 SSOT 에 물어서 인용(하드코딩 문장 금지).

    2026-07-27 이전에는 활성 킬이면 무조건 "신규 진입 전면 차단(리스크-감소 청산·SL 타이트닝은 계속
    허용)" 한 문장이었다. ``manual:`` 만 청산하던 시절엔 맞았지만 재무 축이 청산 권한을 갖는 순간
    거짓말이 된다 — 화면은 "포지션 유지 중"이라 읽히는데 manage tick 은 전량 청산 중일 수 있다.
    ``auto_trade.storage.kill`` 의 처분 정책을 그대로 물어보므로 allowlist 가 바뀌면 이 문장도 따라온다
    (봇 사고의 거울 — 대시보드가 독자 재판정하지 않는다).

    봇 모듈을 못 읽으면 **아는 것만** 말한다(진입 차단은 kill_entries 로 확정, 청산 여부는 미확인).
    """
    if not active:
        return "신규 진입 허용"
    try:
        from auto_trade.storage.kill import reason_demands_flatten
    except Exception:  # noqa: BLE001 — 봇 모듈 미가용: 모르는 것을 지어내지 않는다
        return "신규 진입 전면 차단(청산 여부는 미확인 — 봇 kill 정책 모듈 미가용)"
    flattens = reason_demands_flatten(manual_reason) or reason_demands_flatten(kill_reason)
    if flattens:
        return "신규 진입 전면 차단 + 전 포지션 청산(다음 manage tick)"
    return "신규 진입 전면 차단(리스크-감소 청산·SL 타이트닝은 계속 허용)"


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

    # 오늘(KST) 산출량 — "오늘 판정 0건"이 화면에 드러나야 한다(대표님이 직접 발견하셔야 했던 갭).
    # 텔레그램·대표님과 같은 KST 일 경계로 통일(observed_at 은 UTC ISO → +9h 로 KST 일 버킷).
    today = now.astimezone(_KST).strftime("%Y-%m-%d")
    today_counts: dict[str, Any] = {"kst_date": today}
    for key, db, sql in (
        ("gate_decisions", runtime_db,
         "SELECT COUNT(*) FROM binding_telemetry WHERE substr(datetime(observed_at,'+9 hours'),1,10) = ?"),
        ("fills", runtime_db,
         "SELECT COUNT(*) FROM shadow_account_fills WHERE substr(datetime(observed_at,'+9 hours'),1,10) = ?"),
        ("manage_decisions", learning_db,
         "SELECT COUNT(*) FROM manage_decisions WHERE substr(datetime(observed_at,'+9 hours'),1,10) = ?"),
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


# ══ 관리자 패널 (대표님 2026-07-21 요청) ═══════════════════════════════════════════
# *"대시보드만 봐도 내가 제대로 설계가 되었는지 잘 되었는지 현재 상태는 뭔지 그런 탭이 있으면
#   좋겠네. 약간 관리자 패널 느낌으로 터미널 실시간 로그 보이기도 하면서"*
#
# 4구획: ①실시간 로그 ②시스템 건강 ③재발 감사 ④구현 상태. 전부 read-only 이며 프로세스에
# 어떤 신호도 보내지 않는다(``os.kill(pid, 0)`` = 존재 확인 전용 · ``ps`` = 조회 전용).
# 제어(start/stop/restart)는 이 화면에 **없다** — 그건 ``scripts/ops/crypto_ctl.py`` 의 몫이고,
# 읽기 전용 뷰어에 프로세스 제어를 배선하면 브라우저 요청 하나가 라이브 봇을 죽일 수 있다.

_LOG_TAIL_MAX_LINES = 2000        # 응답 1건이 가져갈 수 있는 최대 줄수(메모리 보호)
_LOG_TAIL_DEFAULT_LINES = 200
_LOG_TAIL_MAX_BYTES = 512 * 1024  # 파일 끝에서 이만큼만 읽는다 — 로그가 GB 라도 응답시간 일정
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
#: 로그 한 줄에서 레벨을 읽는다 — **두 포맷을 모두** 받는다. 봇은 2026-09-03 부터
#: ``2026-09-03T00:49:51.986Z WARNING auto_trade.app.x: msg`` 로 찍지만(시각 축 신설),
#: ``v3_runtime.log`` 는 append 라 같은 파일에 구 포맷(``WARNING:auto_trade.app.x:msg``)
#: 줄이 함께 남아 있다. 구 판정은 ``line.startswith("WARNING:")`` 라 새 줄을 **전부 탈락**
#: 시켰다 — 오류가 쏟아지는 중에도 "경고+/오류만" 화면이 빈 채로 정상처럼 보이는
#: 조용한 폴백(§3-O②, safety REFUTE 2026-09-03 채택).
_LOG_LEVEL_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s+)?"
    r"(DEBUG|INFO|WARNING|ERROR|CRITICAL)[\s:]"
)


def _log_line_level(line: str) -> Optional[str]:
    """줄의 로깅 레벨(없으면 None) — 포맷 무관."""

    match = _LOG_LEVEL_RE.match(line)
    return match.group(1) if match is not None else None


_LOG_FILES = {"runtime": "v3_runtime.log", "dashboard": "dashboard.log"}

# 크레덴셜 마스킹 — 2026-07-21 실측으로 현재 v3_runtime.log 에 토큰은 **없다**(텔레그램 발신은
# 값을 로깅하지 않음). 그래도 마스킹을 두는 이유는 로그가 미래에 무엇을 담을지 보장할 수 없고,
# 이 뷰어가 그 내용을 브라우저로 내보내기 때문이다. 반대로 **과잉 마스킹도 금지** — 봇이 찍는
# config/bracket 버전 해시(64자 hex)는 크레덴셜이 아니라 진단 정보라 가린다면 화면이 못 쓰게 된다.
# 따라서 "크레덴셜 형태"만 정확히 겨냥한다.
_SECRET_PATTERNS = (
    re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}"),                       # 텔레그램 봇 토큰
    re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key)"
               r"(\s*[=:]\s*)(['\"]?)([^\s'\"]{6,})"),                  # key=value 형태
    re.compile(r"(?i)authorization:\s*\S+"),
)


def _mask_secrets(line: str) -> str:
    """크레덴셜 형태만 마스킹(진단 정보는 보존)."""
    out = _SECRET_PATTERNS[0].sub("bot***:***", line)
    out = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}***", out)
    return _SECRET_PATTERNS[2].sub("Authorization: ***", out)


def _log_path(name: str) -> Path:
    """로그 파일 경로 — **allowlist 로만** 결정한다(경로 순회 차단).

    쿼리 문자열을 경로에 붙이지 않는다: 알려진 키(``runtime``/``dashboard``)를 고정 파일명에
    매핑할 뿐이라 ``?file=../../.env`` 류가 성립하지 않는다.
    """
    filename = _LOG_FILES.get(str(name or "").strip().lower(), _LOG_FILES["runtime"])
    return Path(__file__).resolve().parents[1] / "logs" / filename


def _read_log_tail(
    path: Path, lines: int, level: str | None, query: str | None,
) -> dict[str, Any]:
    """로그 **끝부분만** 읽어 반환(전체 로드 금지 · 마스킹 후 반환).

    큰 파일에서도 응답시간이 일정하도록 끝에서 ``_LOG_TAIL_MAX_BYTES`` 만 seek 해서 읽는다.
    필터(``level``/``query``)는 그 창 안에서 적용한다 — 창 밖의 오래된 일치는 잡히지 않으므로
    ``truncated`` 로 그 사실을 알린다(다 봤다고 착각시키지 않는다).
    """
    try:
        n = max(1, min(int(lines or _LOG_TAIL_DEFAULT_LINES), _LOG_TAIL_MAX_LINES))
    except (TypeError, ValueError):
        n = _LOG_TAIL_DEFAULT_LINES
    out: dict[str, Any] = {
        "available": False, "reason": None, "path": str(path), "lines": [],
        "returned": 0, "window_bytes": _LOG_TAIL_MAX_BYTES, "truncated": None,
        "file_size": None, "modified_at": None,
        "filter": {"level": level or None, "query": query or None},
        "masking": "크레덴셜 형태(토큰·key=value·Authorization)만 마스킹 · 진단 해시는 원문 보존",
    }
    if not path.exists():
        out["reason"] = f"로그 파일 없음: {path.name}"
        return out
    try:
        size = path.stat().st_size
        out["file_size"] = size
        out["modified_at"] = datetime.fromtimestamp(
            path.stat().st_mtime, timezone.utc
        ).isoformat()
        with path.open("rb") as fh:
            start = max(0, size - _LOG_TAIL_MAX_BYTES)
            fh.seek(start)
            chunk = fh.read()
        out["truncated"] = start > 0
    except OSError as exc:
        out["reason"] = f"로그 읽기 실패(fail-soft): {exc}"
        return out
    text = chunk.decode("utf-8", errors="replace")
    raw = text.splitlines()
    if out["truncated"] and raw:
        raw = raw[1:]  # 창 경계에서 잘린 첫 줄은 버린다(반쪽 줄 표시 금지)
    lvl = str(level or "").strip().upper()
    q = str(query or "").strip()
    picked = []
    for line in raw:
        if lvl and lvl in _LOG_LEVELS and _log_line_level(line) != lvl:
            continue
        if q and q.lower() not in line.lower():
            continue
        picked.append(_mask_secrets(line))
    out["available"] = True
    out["lines"] = picked[-n:]
    out["returned"] = len(out["lines"])
    out["matched"] = len(picked)
    out["scanned"] = len(raw)
    if not picked:
        out["reason"] = "창 안에 일치하는 줄이 없습니다(필터를 넓히거나 줄수를 늘리십시오)."
    return out


def _proc_uptime(pid: int) -> dict[str, Any]:
    """PID 의 기동 시각·경과 — ``ps`` 조회 전용(신호 없음 · 셸 없음 · 고정 argv)."""
    out: dict[str, Any] = {"etime": None, "started_at": None, "error": None}
    try:
        res = subprocess.run(  # noqa: S603 - 고정 argv · shell=False · 사용자 입력 없음
            ["/bin/ps", "-p", str(int(pid)), "-o", "etime=,lstart="],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        out["error"] = str(exc)
        return out
    line = (res.stdout or "").strip()
    if not line:
        out["error"] = "ps 출력 없음(프로세스 없음)"
        return out
    parts = line.split(None, 1)
    out["etime"] = parts[0] if parts else None
    out["started_at"] = parts[1].strip() if len(parts) > 1 else None
    return out


# ── crypto_ctl 재사용: 프로세스 소유 판정 SSOT(이원화 금지) ────────────────────
# "이 프로세스가 이 프로젝트 것인가" 판정(cwd==ROOT + runtime.lock PID)은
# ``scripts/ops/crypto_ctl.py`` 가 이미 갖고 있다. 이 리더가 같은 판정을 새로 짜면
# 두 곳이 어긋난다(2026-07-20 사고: 타 프로젝트의 동명 모듈 프로세스를 우리 것으로 오귀속).
# 그래서 crypto_ctl 을 로드해 그 함수(``find_processes``/``lock_pid``/
# ``proc_cwd``/``ROOT``)를 **그대로 호출**한다. ``scripts/ops`` 에 ``__init__.py`` 가 없어 패키지
# import 가 안 되므로 파일 경로로 로드하고(모듈명 ``crypto_ctl_ops`` · ``__main__`` 이 아니라
# CLI ``main()`` 미실행 · 모듈 상단은 부작용 없는 상수·함수 정의뿐), 로드 실패는 fail-soft 다
# (프로세스 구획만 사유와 함께 비고 나머지 관리자 패널은 살아서 온다).
_CTL_PATH = Path(__file__).resolve().parent.parent / "scripts" / "ops" / "crypto_ctl.py"
_CTL_CACHE: dict[str, Any] = {"mod": None, "error": None, "loaded": False}


def _load_ctl() -> Any:
    """``crypto_ctl.py`` 를 로드해 반환(1회 캐시). 실패 시 ``None`` + ``_CTL_CACHE['error']``."""
    if _CTL_CACHE["loaded"]:
        return _CTL_CACHE["mod"]
    _CTL_CACHE["loaded"] = True
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("crypto_ctl_ops", _CTL_PATH)
        if spec is None or spec.loader is None:
            _CTL_CACHE["error"] = f"crypto_ctl 스펙 생성 실패: {_CTL_PATH}"
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CTL_CACHE["mod"] = mod
    except Exception as exc:  # noqa: BLE001 — 운영 CLI 부재/문법오류에도 대시보드는 살아야 한다
        _CTL_CACHE["error"] = f"crypto_ctl 로드 실패: {exc}"
    return _CTL_CACHE["mod"]


def _ctl_match_view(ctl: Any, m: Any) -> dict[str, Any]:
    """``crypto_ctl.ProcessMatch`` → 표시 dict(+ ``ps -o lstart`` 기동시각). ``os.kill(pid,0)`` 존재확인."""
    alive = ctl.pid_alive(m.pid)
    up = _proc_uptime(m.pid)
    return {
        "pid": m.pid,
        "alive": alive,
        "etime": m.etime,
        "started_at": up.get("started_at"),
        "cwd": m.cwd,
        "proofs": list(m.proofs),
    }


def _find_claude_sessions(ctl: Any) -> list[dict[str, Any]]:
    """이 프로젝트를 대상으로 도는 ``claude`` 세션(잊힌 세션 재발 감지의 핵심).

    오탐 방지 = crypto_ctl 과 **동일한 cwd 소유 증명**을 재사용한다(``ctl.proc_cwd``/``ctl.ROOT``).
    argv0 basename 이 정확히 ``claude`` 인 프로세스만 후보로 삼아(``webapp.py`` 등 배제) 그중 cwd 가
    이 프로젝트(루트 또는 그 하위 worktree)인 것만 남긴다 — 타 프로젝트(STOCKBOT·물류 등) 세션은
    cwd 로 hard-exclude 한다. cwd 미확인은 소유 불명이라 제외(fail-closed — 남의 것을 우리 것으로
    표시하지 않는다). 이 함수는 조회만 한다(어떤 세션에도 신호를 보내지 않음).
    """
    out: list[dict[str, Any]] = []
    root = ctl.ROOT
    self_pid = os.getpid()
    root_prefix = str(root) + os.sep
    for pid, etime, command in ctl._ps_lines():
        if pid == self_pid:
            continue
        first = command.split(None, 1)[0] if command else ""
        if os.path.basename(first) != "claude":
            continue
        cwd = ctl.proc_cwd(pid)
        if cwd is None:
            continue  # cwd 미확인 → 소유 불명. 오탐 방지 위해 제외.
        try:
            cwd_res = Path(cwd).resolve()
        except (OSError, ValueError):
            continue
        is_root = cwd_res == root
        is_worktree = str(cwd_res).startswith(root_prefix)
        if not (is_root or is_worktree):
            continue
        up = _proc_uptime(pid)
        out.append({
            "pid": pid,
            "etime": etime,
            "started_at": up.get("started_at"),
            "cwd": str(cwd_res),
            "worktree": bool(is_worktree and not is_root),
        })
    out.sort(key=lambda c: c["pid"])
    return out


def _classify_processes(
    bots: list[dict[str, Any]],
    claudes: list[dict[str, Any]],
    lock_pid: int | None,
    self_pid: int,
) -> dict[str, Any]:
    """수집된 프로세스 목록 → 정본/좀비/유령 판정(순수 함수 · OS 호출 없음 · 테스트 대상).

    - **봇**: ``runtime.lock`` 의 PID 가 정본(flock 소유자). 그와 다른 봇 프로세스는 좀비/유령
      (중복 기동). 봇이 1개인데 lock 과 불일치하면 stale lock 또는 정본 아님 → 주의.
    - **claude**: 이 프로젝트 대상 세션이 2개 이상이면 잊힌 세션 가능성(주의) — 하나는 현재 활성.

    구 대시보드(:9102) 구획은 2026-08-17 U-i 은퇴 집행으로 제거했다 — 그 프로세스도 ``ctl``
    타깃도 더는 존재하지 않으므로, 있지도 않은 표면을 "미가동"으로 세는 행은 화면을 오염시킨다.
    """
    for b in bots:
        b["is_canonical"] = lock_pid is not None and b["pid"] == lock_pid
        b["is_zombie"] = lock_pid is not None and b["pid"] != lock_pid
    zombie_pids = [b["pid"] for b in bots if b["is_zombie"]]

    if not bots:
        bot_verdict = "미가동"
        bot_detail = "auto_trade.app run 프로세스 없음 — 봇 정지 상태(꺼진 게 정상일 수도 있음)."
    elif zombie_pids:
        bot_verdict = "좀비"
        bot_detail = (
            f"봇 {len(bots)}개 감지 — lock PID {lock_pid} 가 정본, "
            f"PID {', '.join(str(p) for p in zombie_pids)} 는 좀비/유령(중복 기동). "
            f"`crypto_ctl.py bot restart` 로 정리하십시오."
        )
    elif lock_pid is None:
        bot_verdict = "주의"
        bot_detail = f"봇 {len(bots)}개 있으나 runtime.lock PID 미확인 — 정본 표식 없음."
    else:
        bot_verdict = "정상"
        bot_detail = f"정본 1개(PID {bots[0]['pid']} · runtime.lock 일치)."

    n_claude = len(claudes)
    if n_claude >= 2:
        claude_verdict = "주의"
        claude_detail = (
            f"⚠️ 이 프로젝트 claude 세션 {n_claude}개 감지 — 잊힌 세션 확인 필요"
            f"(PID {', '.join(str(c['pid']) for c in claudes)}). 동시 편집은 파일 충돌을 일으킵니다."
        )
    elif n_claude == 1:
        claude_verdict = "정상"
        claude_detail = f"claude 세션 1개(PID {claudes[0]['pid']}) — 현재 활성 세션."
    else:
        claude_verdict = "정상"
        claude_detail = "이 프로젝트 대상 claude 세션 없음."

    warnings: list[str] = []
    if bot_verdict in ("좀비", "주의"):
        warnings.append(bot_detail)
    if claude_verdict == "주의":
        warnings.append(claude_detail)
    consistency_line = f"봇 {len(bots)} · claude 세션 {n_claude}"
    consistency = {
        "verdict": "경고" if warnings else "정상",
        "line": consistency_line + ("" if warnings else " = 정상"),
        "warnings": warnings,
    }
    return {
        "available": True,
        "self_pid": self_pid,
        "counts": {"bot": len(bots), "claude": n_claude},
        "bot": {
            "role": "V3 봇(auto_trade.app run)",
            "lock_pid": lock_pid,
            "processes": bots,
            "zombie_pids": zombie_pids,
            "verdict": bot_verdict,
            "detail": bot_detail,
            "source": "crypto_ctl.find_processes('bot') + runtime.lock",
        },
        "claude": {
            "role": "claude 세션(이 프로젝트 cwd)",
            "processes": claudes,
            "verdict": claude_verdict,
            "detail": claude_detail,
            "source": "crypto_ctl.proc_cwd == ROOT (cwd 소유 증명 재사용)",
        },
        "consistency": consistency,
    }


#: OS 프로세스 열거 TTL. 프로세스 정체(봇 PID·lock 소유자·이 프로젝트 claude 세션)는 초 단위로
#: 바뀌지 않는데, Windows 에서 이 열거는 psutil 이 프로세스마다 ``cmdline()``·``cwd()`` 를 따로
#: 물어보는 비싼 작업이다 — 콜드 ``/api/observe`` py-spy 프로파일에서 ``_process_probe``/
#: ``_find_claude_sessions`` 가 15 % 였다(v3_admin 5초 TTL × 알림 폴러 10초 = 분당 6회 스캔).
#: 15초는 데스크 상태 화면의 자체 갱신 주기(15초)와 같으므로 화면이 보는 신선도는 그대로다.
_PROCESS_ENUM_TTL_SECONDS = 15.0
_PROCESS_ENUM_LOCK = threading.RLock()
#: (monotonic 시각, (bots, lock_pid, claudes)) — 단일 항목.
_PROCESS_ENUM_CACHE: tuple[float, tuple[list[dict[str, Any]], int | None, list[dict[str, Any]]]] | None = None


def _enumerate_processes(
    ctl: Any,
) -> tuple[list[dict[str, Any]], int | None, list[dict[str, Any]]]:
    """봇 프로세스 · lock 소유 PID · 이 프로젝트 claude 세션을 한 번 열거한다(TTL 캐시).

    판정(``_classify_processes``)은 캐시하지 않는다 — 여기서 캐시하는 것은 **OS 열거 비용**뿐이고
    분류·표시는 매번 그 결과로 다시 만든다. 실패는 캐시하지 않는다(다음 호출이 바로 재시도).
    """
    global _PROCESS_ENUM_CACHE

    now = time.monotonic()
    with _PROCESS_ENUM_LOCK:
        hit = _PROCESS_ENUM_CACHE
        if hit is not None and now - hit[0] < _PROCESS_ENUM_TTL_SECONDS:
            return hit[1]
        collected = (
            [_ctl_match_view(ctl, m) for m in ctl.find_processes("bot")],
            ctl.lock_pid(),
            _find_claude_sessions(ctl),
        )
        _PROCESS_ENUM_CACHE = (time.monotonic(), collected)
        return collected


def _process_probe(runtime_db: Path) -> dict[str, Any]:
    """봇·claude 세션 전수 가시성 — 전량 read-only(신호 발송 0).

    2026-07-20 사고 재발 방지: 봇을 밤새 5회 재기동하며 "몇 개가 켜졌는지" 감을 잃었고, 잊힌
    claude 세션(PID 8935)이 40분간 살아 파일을 동시 편집했다. 이 구획이 (1)봇 전수 + 정본/좀비
    (2)이 프로젝트 대상 claude 세션을 한눈에 보여준다.

    소유 판정은 ``crypto_ctl.py`` 의 함수를 재사용한다(cwd==ROOT + lock PID — 이원화 금지).
    조회 수단은 ``ps``·``lsof``·``os.kill(pid,0)`` 뿐이라 어떤 프로세스에도 신호가 가지 않는다.
    crypto_ctl 로드 실패 시 이 구획만 fail-soft(사유 + 자기 PID)로 비고 나머지 패널은 산다.
    """
    self_pid = os.getpid()
    ctl = _load_ctl()
    if ctl is None:
        return {
            "available": False,
            "reason": _CTL_CACHE.get("error") or f"crypto_ctl 로드 불가: {_CTL_PATH}",
            "ctl_source": str(_CTL_PATH),
            "self_pid": self_pid,
            "counts": {"bot": None, "claude": None},
        }
    if getattr(ctl, "_IS_WINDOWS", False):
        try:
            import psutil  # noqa: F401 — 존재 확인만 (ctl._ps_lines 가 쓰는 유일한 Windows 열거 수단)
        except Exception:
            # Windows 에서 psutil 이 없으면 ctl._ps_lines() 는 빈 목록을 돌려준다 — 그걸 그대로
            # 쓰면 "봇 0개"가 되어 가동 중인 봇이 '정지'로 위장된다(2026-09-03 실사고: 시스템
            # 파이썬으로 뜬 데스크가 봇 가동 중에 bot_alive=False 를 방송 — 조용한 폴백 §3-O②).
            # 열거 불가는 불가로 보고하고, psutil 없이도 참인 flock 점유 신호를 함께 싣는다
            # (runtime.lock 은 봇 프로세스가 살아있는 동안만 점유 — crypto_ctl.lock_is_held).
            lock_held: bool | None = None
            try:
                lock_held = bool(ctl.lock_is_held())
            except Exception:
                lock_held = None
            return {
                "available": False,
                "reason": "프로세스 열거 불가 — Windows + psutil 미설치 (개수 0 위장 금지)",
                "ctl_source": str(_CTL_PATH),
                "self_pid": self_pid,
                "counts": {"bot": None, "claude": None},
                "lock_held": lock_held,
            }
    try:
        bots, lock, claudes = _enumerate_processes(ctl)
    except Exception as exc:  # noqa: BLE001 — ps/lsof 실패에도 패널은 살아야 한다
        return {
            "available": False,
            "reason": f"프로세스 조회 실패(fail-soft): {exc}",
            "ctl_source": str(_CTL_PATH),
            "self_pid": self_pid,
            "counts": {"bot": None, "claude": None},
        }
    out = _classify_processes(bots, claudes, lock, self_pid)
    out["ctl_source"] = str(_CTL_PATH)
    return out


# ── 재발 감사(recurrence audit) ──────────────────────────────────────────────
# 대표님 지적: "고쳤다는 주장을 검증할 수단이 없다." → 봉합한 결함이 **다시 켜지면 드러나는
# 신호**를 화면에 상시 띄운다. 판정 기준을 함께 노출한다(블랙박스 금지 — 무엇을 세는지, 임계가
# 무엇인지, 어느 소스를 보는지를 각 항목이 문장으로 들고 다닌다).
#
# 수정 시각 = 실제 커밋 시각(``git show -s --format=%cI`` 실행 확인, UTC 환산):
_FIX_DUST_ZENO_UTC = "2026-07-20T18:14:51+00:00"    # 9a6341a 먼지 축소 루프(Zeno) 근본수정
_FIX_BOOT_KILL_UTC = "2026-07-20T19:22:42+00:00"    # 59102f3 콜드 레지스트리 경합 → 헛 kill 제거
_FIX_KILL_RELEASE_UTC = "2026-07-20T15:58:58+00:00"  # de939e9 kill 래치 자동해제
_KILL_LATCH_STUCK_MIN = 30.0   # kill 이 이 분수 넘게 걸려 있으면 "고착"으로 본다
_BOOT_MARKER = "runtime phase -> reconciling"
_REDUCER_KILL_MARKER = "kill tick: portfolio reduction unavailable"
_SCAN_HEALTH_RE = re.compile(r"health=\[([^\]]*)\]")


def _audit_dust_fills(runtime_db: Path) -> dict[str, Any]:
    """먼지 체결(Zeno 루프) 재발 — **DB 기반**이라 실제 시각으로 판정한다.

    세는 것: 청산 체결 중 ``quantity < 개시수량 × DUST_RESIDUAL_FRACTION(1e-4)`` 인 행.
    판정: 수정 커밋(9a6341a) **이후 시각**에 그런 행이 1건이라도 있으면 재발.
    """
    out: dict[str, Any] = {
        "key": "dust_fills",
        "label": "먼지 체결(Zeno 축소 루프)",
        "criterion": (
            f"청산 체결의 수량 < 개시수량 × {_DUST_FILL_FRACTION:g}(봇 상수 DUST_RESIDUAL_FRACTION) "
            f"인 행을 세고, 수정 시각({_FIX_DUST_ZENO_UTC}) 이후 발생분이 0 이어야 정상"
        ),
        "source": "runtime.sqlite3 · shadow_account_fills (실제 체결 시각 보유)",
        "fixed_at": _FIX_DUST_ZENO_UTC,
        "count_after_fix": None, "count_before_fix": None,
        "last_seen": None, "verdict": "미확인", "detail": None,
    }
    if not runtime_db.exists():
        out["detail"] = "runtime.sqlite3 없음"
        return out
    try:
        conn = _connect_ro(runtime_db)
    except sqlite3.Error as exc:
        out["detail"] = f"열기 실패: {exc}"
        return out
    try:
        opened: dict[str, float] = {}
        for r in conn.execute(
            "SELECT position_id, SUM(quantity) q FROM shadow_account_fills "
            "WHERE action IN (?, ?) GROUP BY position_id", (_OA_ENTRY, _OA_ADD),
        ):
            try:
                opened[str(r["position_id"])] = float(r["q"] or 0.0)
            except (TypeError, ValueError):
                continue
        rows = conn.execute(
            "SELECT position_id, quantity, observed_at FROM shadow_account_fills "
            "WHERE action NOT IN (?, ?) ORDER BY observed_at", (_OA_ENTRY, _OA_ADD),
        ).fetchall()
    except sqlite3.Error as exc:
        out["detail"] = f"조회 실패: {exc}"
        return out
    finally:
        conn.close()
    before = after = 0
    last = None
    for r in rows:
        base = opened.get(str(r["position_id"]))
        try:
            if not base or float(r["quantity"]) >= _DUST_FILL_FRACTION * base:
                continue
        except (TypeError, ValueError):
            continue
        ts = str(r["observed_at"] or "")
        if ts > _FIX_DUST_ZENO_UTC:
            after += 1
        else:
            before += 1
        last = ts if last is None or ts > last else last
    out.update({
        "count_before_fix": before, "count_after_fix": after, "last_seen": last,
        "verdict": "정상" if after == 0 else "재발",
        "detail": (
            f"수정 전 {before}건(원장에 남은 과거 사고 흔적) · 수정 후 {after}건"
            if after == 0 else
            f"⚠️ 수정({_FIX_DUST_ZENO_UTC}) 이후 {after}건 발생 — 마지막 {last}"
        ),
    })
    return out


def _audit_log_signals(log_path: Path) -> list[dict[str, Any]]:
    """로그 기반 재발 신호 2종 — reducer 헛 kill · 전 심볼 unusable.

    **한계를 먼저 밝힌다:** ``v3_runtime.log`` 는 append 라 **시각 축 신설(2026-09-03) 이전에
    찍힌 줄에는 시각이 없다**. 따라서 파일 전체를 "언제"로 자를 수는 없고, 대신 **"현재
    프로세스의 부팅 이후 구간"**으로 자른다 — 부팅 마커(``runtime phase -> reconciling``)의
    마지막 출현 이후 줄들이 곧 현재 실행분. 이 기준을 화면에도 그대로 적는다(시각을 지어내지
    않는다). 신 포맷 줄만 남는 시점에는 시간 슬라이스로 승격 가능하다(이월).
    """
    reducer: dict[str, Any] = {
        "key": "reducer_kill_trip",
        "label": "reducer 실패로 인한 진입 kill 트립",
        "criterion": (
            f"현재 프로세스 부팅 이후 구간에서 '{_REDUCER_KILL_MARKER}' 줄을 세고 0 이어야 정상 "
            f"(부팅 경계 = 마지막 '{_BOOT_MARKER}' 줄)"
        ),
        "source": "logs/v3_runtime.log (줄 단위 · 부팅 마커 기준 구간 — 구 포맷 줄은 무시각)",
        "fixed_at": _FIX_BOOT_KILL_UTC,
        "count_current_boot": None, "verdict": "미확인", "detail": None, "sample": None,
    }
    unusable: dict[str, Any] = {
        "key": "all_symbols_unusable",
        "label": "전 심볼 관측 unusable(시계 오차 계열)",
        "criterion": (
            "현재 프로세스 부팅 이후 scan 줄 중 health=[...] 의 **모든** 심볼이 unusable 인 "
            "줄을 세고 0 이어야 정상"
        ),
        "source": "logs/v3_runtime.log · scan[...] health=[...]",
        "fixed_at": None,
        "count_current_boot": None, "scan_lines": None,
        "verdict": "미확인", "detail": None, "sample": None,
    }
    if not log_path.exists():
        for c in (reducer, unusable):
            c["detail"] = f"로그 파일 없음: {log_path.name}"
        return [reducer, unusable]
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            fh.seek(max(0, size - _LOG_TAIL_MAX_BYTES))
            text = fh.read().decode("utf-8", errors="replace")
    except OSError as exc:
        for c in (reducer, unusable):
            c["detail"] = f"로그 읽기 실패: {exc}"
        return [reducer, unusable]
    lines = text.splitlines()
    boots = [i for i, ln in enumerate(lines) if _BOOT_MARKER in ln]
    seg = lines[boots[-1]:] if boots else lines
    boot_note = (
        "부팅 마커 기준 현재 실행 구간" if boots else
        "⚠️ 읽은 창 안에 부팅 마커가 없어 창 전체를 검사(더 오래된 실행분이 섞였을 수 있음)"
    )

    red_hits = [ln for ln in seg if _REDUCER_KILL_MARKER in ln]
    # kill 이 왜 났는지는 다음 줄들의 예외 메시지에 있다 — 원문을 그대로 인용한다(요약·각색 금지).
    causes: dict[str, int] = {}
    for i, ln in enumerate(seg):
        if ln.startswith(("ValueError:", "RuntimeError:", "KeyError:")):
            causes[ln.strip()[:160]] = causes.get(ln.strip()[:160], 0) + 1
    reducer.update({
        "count_current_boot": len(red_hits),
        "verdict": "정상" if not red_hits else "재발",
        "boot_scope": boot_note,
        "detail": (
            "현재 실행 구간에서 발생 0건"
            if not red_hits else
            f"⚠️ 현재 실행 구간에서 {len(red_hits)}건 — 진입이 그때마다 차단됩니다"
        ),
        "sample": _mask_secrets(red_hits[-1])[:300] if red_hits else None,
        "exception_causes": [
            {"message": k, "count": v}
            for k, v in sorted(causes.items(), key=lambda kv: -kv[1])[:5]
        ],
    })

    scan_lines = 0
    all_un = 0
    last_un = None
    for ln in seg:
        m = _SCAN_HEALTH_RE.search(ln)
        if not m:
            continue
        scan_lines += 1
        states = m.group(1).split()
        if states and all(s.endswith("=unusable") for s in states):
            all_un += 1
            last_un = ln
    unusable.update({
        "count_current_boot": all_un, "scan_lines": scan_lines,
        "verdict": "정상" if all_un == 0 else "재발",
        "boot_scope": boot_note,
        "detail": (
            f"scan {scan_lines}회 중 전 심볼 unusable 0회"
            if all_un == 0 else
            f"⚠️ scan {scan_lines}회 중 {all_un}회가 전 심볼 unusable — 그 tick 은 진입 후보가 0"
        ),
        "sample": _mask_secrets(last_un)[:300] if last_un else None,
    })
    return [reducer, unusable]


def _audit_kill_latch(runtime_db: Path) -> dict[str, Any]:
    """kill 래치 고착 — 현재 kill 이 켜진 채 임계 시간을 넘겼는지.

    **한계 명시:** ``authority_versions`` 는 singleton(1행)이라 **kill 이력이 durable 하지 않다**
    (실측: 1행). 따라서 "과거에 몇 분 걸려 있었나"는 이 소스로 답할 수 없고, 답할 수 있는 것은
    **지금 걸려 있는지와 얼마나 오래인지**뿐이다. 과거 트립 빈도는 위 로그 기반 항목이 담당한다.
    """
    out: dict[str, Any] = {
        "key": "kill_latch_stuck",
        "label": "kill 래치 고착(자동해제 실패)",
        "criterion": (
            f"kill_entries=1 이면서 트립 시각으로부터 {_KILL_LATCH_STUCK_MIN:.0f}분 초과 경과면 고착"
        ),
        "source": "runtime.sqlite3 · authority_versions (singleton — 이력 없음, 현재 상태만)",
        "fixed_at": _FIX_KILL_RELEASE_UTC,
        "kill_entries": None, "kill_reason": None, "tripped_at": None,
        "held_min": None, "verdict": "미확인", "detail": None,
        "history_limit": "이 표는 **현재 래치 상태**만 판정합니다 — 과거 트립 이력은 원장에 없습니다"
                         "(트립 빈도는 'reducer kill 트립' 항목의 로그 집계를 보십시오).",
    }
    if not runtime_db.exists():
        out["detail"] = "runtime.sqlite3 없음"
        return out
    ok, kill, err = _read_v3_kill(runtime_db)
    if not ok:
        out["detail"] = f"kill authority 읽기 실패: {err}"
        return out
    active = bool(kill.get("kill_entries"))
    tripped = kill.get("kill_tripped_at") or kill.get("manual_tripped_at")
    held = _minutes_since(tripped, datetime.now(timezone.utc)) if tripped else None
    out.update({
        "kill_entries": kill.get("kill_entries"),
        "kill_reason": kill.get("kill_reason") or kill.get("manual_reason") or "",
        "kill_epoch": kill.get("kill_epoch"),
        "tripped_at": tripped, "held_min": held,
    })
    if not active:
        out["verdict"] = "정상"
        out["detail"] = "kill 비활성 — 신규 진입 허용 상태"
    elif held is not None and held > _KILL_LATCH_STUCK_MIN:
        out["verdict"] = "재발"
        out["detail"] = (
            f"⚠️ kill 활성 {held:.1f}분 경과(임계 {_KILL_LATCH_STUCK_MIN:.0f}분 초과) — "
            f"사유 '{out['kill_reason']}'. 자동해제가 동작하지 않았을 수 있습니다."
        )
    else:
        out["verdict"] = "주의"
        out["detail"] = (
            f"kill 활성(경과 {held if held is not None else '미확인'}분, 임계 미만) — "
            f"사유 '{out['kill_reason']}'. 자동해제 대기 중일 수 있습니다."
        )
    return out


def _implementation_status(runtime_db: Path, obs_db: Path, learning_db: Path) -> dict[str, Any]:
    """구현 상태 — **주장이 아니라 존재 검사**로 채운다(요청 시점에 실제로 확인).

    각 축은 파일/디렉터리/테이블의 **실존 여부**로 판정한다. 미구현 축은 감추지 않는다 — 특히
    프로젝트 목적서(``CLAUDE.md`` §1 "미국 지수 관계성 + 이벤트 기반")의 두 축은 V3 에 없다
    (건의사항 2026-07-21-07 로 대표님께 보고된 설계 공백).
    """
    src = Path(__file__).resolve().parents[1] / "00_auto_trade" / "src" / "auto_trade"
    # R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹으로 산다.
    weapons_root = src / "strategies"
    try:
        weapons = sorted(
            weapon.name
            for family in weapons_root.iterdir()
            if family.is_dir() and not family.name.startswith("__")
            for weapon in family.iterdir()
            if weapon.is_dir() and not weapon.name.startswith("__")
        ) if weapons_root.exists() else []
    except OSError:
        weapons = []

    def _axis(
        label: str, present: bool, evidence: str, note: str = "",
    ) -> dict[str, Any]:
        return {
            "label": label,
            "status": "구현" if present else "미구현",
            "evidence": evidence,
            "note": note,
        }

    axes = [
        _axis("01 관측 — 마크·OI·테이커·펀딩", obs_db.exists(),
              f"{obs_db.name} · flow_observations"),
        _axis("03 전략 무기(수직 플러그인)", bool(weapons),
              f"strategies/ 하위 {len(weapons)}종: {', '.join(weapons)}" if weapons
              else "weapons/ 미발견"),
        _axis("06 리스크·사이징 + kill authority", (src / "risk" / "engine.py").exists(),
              "risk/engine.py · infra/kill.py"),
        _axis("07 집행(paper 섀도우)", (src / "execute" / "shadow.py").exists(),
              "execute/shadow.py — 실주문 코드 0"),
        _axis("08 포지션 관리", (src / "manage" / "service.py").exists(),
              "manage/service.py"),
        _axis("09 학습 원장·귀인", learning_db.exists(),
              f"{learning_db.name} · manage_decisions"),
        _axis("미국 지수(미장) 관계성 축",
              (src / "observe" / "sources" / "equity_index.py").exists(),
              "observe/sources/ 에 지수 소스 없음 — 실측",
              "프로젝트 목적서(CLAUDE.md §1)의 절반. V2 에 있었으나 V3 로 미이식 = 설계 공백. "
              "건의사항 2026-07-21-07 로 보고됨(대표님 착수 순서 결정 대기)."),
        _axis("이벤트(뉴스·FOMC) 기반 방향성 축",
              (src / "observe" / "sources" / "events.py").exists(),
              "observe/sources/ 에 이벤트 소스 없음 — 실측",
              "위와 동일한 설계 공백(건의사항 2026-07-21-07)."),
        _axis("실거래 발주 경로", False,
              "endpoints allowlist = 공개 GET 전용",
              "**의도된 미구현** — CLAUDE.md §2 정책 1(실거래 절대 차단). 구현 대상이 아닙니다."),
    ]
    built = sum(1 for a in axes if a["status"] == "구현")
    return {
        "axes": axes,
        "built": built,
        "total": len(axes),
        "note": "각 항목은 요청 시점에 파일·테이블 실존을 확인한 결과입니다(정적 주장 아님).",
    }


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
            "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
        ],
    }


def _default_focus() -> list[str]:
    return [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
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
    data_dir: Path,  # noqa: ARG001 — V3 직독 전환 후 미사용(호출부 대칭 위해 유지)
) -> dict[str, Any]:
    """관찰 탭 focus 카드 = **V3 시나리오 직독**(단일 SSOT ``_v3_observe_panel``).

    export 유무와 무관하게 카드는 같은 소스(V3 runtime scenarios/scenario_legs)로 그린다 —
    valid-export 경로(``state``)와 offline 경로(``_offline_observe_panel``)가 **동일 빌더**를
    공유해 이원화를 막는다(§3-J). V3 런타임 DB 가 아예 없을 때만(기동 전) 넘어온 ``observe_panel``
    을 그대로(strategy_overlay 파생) 폴백한다 — 이 폴백은 죽은-소스 카드를 정직하게 표시한다.
    """
    focus = list(_default_focus())
    if isinstance(observe_panel, dict):
        fs = observe_panel.get("focus_symbols")
        if isinstance(fs, list) and fs:
            focus = [str(s).upper() for s in fs if str(s).strip()]

    v3 = _v3_observe_panel(focus)
    if v3 is not None:
        return v3

    # ── 폴백: V3 런타임 DB 부재(기동 전) → 넘어온 op 를 overlay 파생해 반환 ──
    op: dict[str, Any]
    if isinstance(observe_panel, dict):
        op = dict(observe_panel)
    else:
        op = {
            "n": 0, "scenario": {}, "scenario_pct": {}, "eqs_grade": {},
            "eqs_good_count": 0, "liq_trap_in_path_rate": None, "mss_aligned_rate": None,
            "focus_symbols": focus, "by_symbol": [], "by_symbol_extra": [], "note": "",
        }
    by_map: dict[str, dict[str, Any]] = {}
    for card in op.get("by_symbol") or []:
        if isinstance(card, dict) and card.get("symbol"):
            by_map[str(card["symbol"]).upper()] = dict(card)
    ordered: list[dict[str, Any]] = []
    for sym in focus:
        card = by_map.get(sym) or {
            "symbol": sym, "empty_slot": True, "status": "소스 없음",
            "action": None, "thesis": [], "reason": [],
        }
        card.setdefault("base", None)
        card["strategy_overlay"] = {
            "engine": card.get("engine") or card.get("source_engine"),
            "side": card.get("side"),
            "trade_style": card.get("trade_style"),
            "status": card.get("status"),
            "action": card.get("action"),
            "route_type": card.get("route_type") or card.get("scenario_type"),
            "enter1": card.get("enter1"), "sl": card.get("sl"),
            "tp1": card.get("tp1"), "tp2": card.get("tp2"),
            "plan_brief": card.get("plan_brief"),
            "plan_source": (card.get("plan") or {}).get("plan_source"),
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
    return op


# ── V3 집중관찰 카드(runtime.sqlite3 라이브 시나리오 직독) ────────────────────────
# 카드가 빈칸이던 근본 원인 = 소스가 '죽은 V2 by_symbol' 이었다(V2 export purge). 봇은 실제로 심볼마다
# 활성 시나리오를 들고 있으므로, 카드를 V3 원장(scenarios/scenario_legs)에서 직접 조립한다.
# 좌표·판정은 전부 봇 원문 인용(재계산 0 · 봇 사고의 거울) — RR 만 인용 좌표에 대한 순수 산술이다.
_LEG_STATE_KO = {
    "waiting": "트리거 대기", "approaching": "존 근접", "triggered": "트리거",
    "intent_emitted": "진입 의도 발화", "invalidated": "무효화", "expired": "만료",
}
# 대표 leg 상태 = 가장 진행된 단계(intent_emitted > 근접/트리거 > 대기). 무효/만료는 진행 0.
_LEG_STATE_RANK = {
    "waiting": 0, "approaching": 1, "triggered": 1, "intent_emitted": 2,
    "invalidated": 0, "expired": 0,
}


def _plan_rr(entry: Any, sl: Any, tp: Any, side: str) -> float | None:
    """도면 RR = |보상|/|위험| — 인용된 진입/손절/TP 좌표에 대한 **순수 산술**(재판정 아님).

    long: 위험 = entry−sl · 보상 = tp−entry.  short: 부호 반대.  분모≤0/보상≤0/비수치 → None.
    """
    try:
        e, s, t = float(entry), float(sl), float(tp)
    except (TypeError, ValueError):
        return None
    sd = str(side or "").lower()
    if sd == "long":
        risk, reward = e - s, t - e
    elif sd == "short":
        risk, reward = s - e, e - t
    else:
        return None
    if risk <= 0 or reward <= 0:
        return None
    return round(reward / risk, 2)


def _v3_gate_cells(conn: sqlite3.Connection) -> dict[tuple[str, str], dict[str, Any]]:
    """``binding_telemetry`` 최신 셀 판정 — (strategy_id, side) → {regime, decision, reasons}.

    ``cell_key`` 에 symbol 이 없다(스키마 실확인 2026-07-21: regime/side/strategy_id/style 뿐) →
    게이트는 심볼 단위가 아니라 **전략×방향 셀** 단위다. 화면도 '전략 셀 레짐'으로만 인용한다
    (심볼 게이트로 오표기 금지 · §3-J latent-coupling 회피). 테이블 부재/읽기 실패 → ``{}``.
    """
    out: dict[tuple[str, str], dict[str, Any]] = {}
    try:
        rows = conn.execute(
            "SELECT cell_key, decision, reasons FROM binding_telemetry ORDER BY id DESC LIMIT 500"
        ).fetchall()
    except sqlite3.Error:
        return out
    for r in rows:
        try:
            ck = json.loads(r["cell_key"])
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(ck, dict):
            continue
        key = (str(ck.get("strategy_id") or ""), str(ck.get("side") or ""))
        if key in out:
            continue
        try:
            reasons = json.loads(r["reasons"]) if r["reasons"] else []
        except (json.JSONDecodeError, TypeError):
            reasons = []
        out[key] = {
            "regime": ck.get("regime"),
            "decision": r["decision"],
            "reasons": reasons if isinstance(reasons, list) else [],
        }
    return out


def _v3_observe_panel(focus: list[str] | None = None) -> dict[str, Any] | None:
    """관찰 카드를 V3 라이브 원장에서 직접 조립 — **모든 관찰 심볼**(focus 6종 + 봇이 본 나머지
    알트)을 1카드씩 그린다(대표님 "모든 심볼마다 스토리는 다 있다").

    각 카드 = ⓪관찰(observation_snapshots 직독: 현재가·regime 2축·ADX/Hurst·ATR% 백분위·VPVR
    매물대 POC/지지/저항·데이터 건강 — 시나리오 없어도 채워지는 시장 스토리 SSOT) + 시나리오가 있으면
    ①전략(strategy_id·side·style·leg 상태) ②thesis·트리거·오버레이 ③진입 도면(밴드·SL·TP —
    ``_design_plan_from_candidate`` 재사용) ④RR 산술(EQS 는 V3 candidate 에 edge/feasibility 부재라
    미산출, 스키마 실확인) ⑤근거(eligibility·disqualifier·전략 셀 게이트). 전부 봇 원문 인용(재판정 0).
    관찰·시나리오 둘 다 없으면(기동 전) ``None`` → 호출측이 죽은-소스로 폴백.
    """
    focus_syms = [str(s).upper() for s in (focus or _default_focus())]

    # 관찰 서술의 SSOT = observation_snapshots 원장(모든 심볼 · degraded 포함). 시나리오 유무와
    # 무관하게 봇이 매 스캔 tick 기록한 시장 관찰(현재가·regime 2축·변동성·VPVR 매물대·데이터 건강)을
    # 직독한다 — 카드가 focus 6종을 넘어 봇이 실제로 본 모든 심볼로 확장되는 근거(§7-8③ 단일 SSOT).
    obs_by_symbol, obs_reason = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())

    runtime_db = _v3_runtime_db_path()
    runtime_available = runtime_db.exists()
    # 관찰·시나리오 둘 다 없으면(기동 전) None → 호출측이 죽은-소스 카드로 폴백.
    if not runtime_available and not obs_by_symbol:
        return None

    leg_state: dict[str, str] = {}
    rows: list[Any] = []
    gate: dict[tuple[str, str], dict[str, Any]] = {}
    open_symbols: set[str] = set()
    if runtime_available:
        try:
            conn: sqlite3.Connection | None = _connect_ro(runtime_db)
        except sqlite3.Error:
            conn = None
        if conn is not None:
            try:
                leg_rank: dict[str, int] = {}
                for r in conn.execute("SELECT scenario_id, runtime_json FROM scenario_legs"):
                    try:
                        rt = json.loads(r["runtime_json"])
                    except (json.JSONDecodeError, TypeError):
                        rt = {}
                    st = rt.get("state") if isinstance(rt, dict) else None
                    if not st:
                        continue
                    rank = _LEG_STATE_RANK.get(st, 0)
                    if rank >= leg_rank.get(r["scenario_id"], -1):
                        leg_rank[r["scenario_id"]] = rank
                        leg_state[r["scenario_id"]] = st
                rows = conn.execute(
                    "SELECT scenario_id, candidate_json, created_at, expires_at, status "
                    "FROM scenarios WHERE status='active' ORDER BY created_at DESC"
                ).fetchall()
                gate = _v3_gate_cells(conn)
                # 보유 억제는 shadow_account_positions 로 심볼 단위 확정(게이트 cell_key 에 symbol 이
                # 없어 셀 사유를 심볼에 붙이면 오귀속 — §3-J latent coupling).
                try:
                    for pr in conn.execute("SELECT symbol FROM shadow_account_positions"):
                        open_symbols.add(str(pr["symbol"] or "").upper())
                except sqlite3.Error:
                    open_symbols = set()
            except sqlite3.Error:
                rows = []
            finally:
                conn.close()

    now = datetime.now(timezone.utc)
    marks = _read_v3_marks(_v3_observations_db_path())

    # 카드 유니버스 = focus 6종 우선 + 봇이 관찰한 나머지 심볼(개잡코인 포함)을 심볼순으로 이어붙인다.
    extra_syms = sorted(set(obs_by_symbol) - set(focus_syms))
    universe = focus_syms + extra_syms
    universe_set = set(universe)

    picked: dict[str, dict[str, Any]] = {}
    for r in rows:
        try:
            cand = json.loads(r["candidate_json"])
        except (json.JSONDecodeError, TypeError):
            cand = {}
        cand = cand if isinstance(cand, dict) else {}
        sym = str(cand.get("symbol") or "").upper()
        if sym in universe_set and sym not in picked:
            picked[sym] = {"row": r, "cand": cand}

    by_symbol: list[dict[str, Any]] = []
    n_live = 0
    for sym in universe:
        info = picked.get(sym)
        mk = marks.get(sym) or {}
        obs = obs_by_symbol.get(sym)
        # 현재가 = 플로우 관측 마크 우선, 없으면 관찰 스냅샷의 마크(둘 다 봇이 01 observe 에서 기록).
        cur_px = mk.get("mark_price")
        cur_age = mk.get("age_min")
        if cur_px is None and obs is not None:
            cur_px = obs.get("mark_price")
            cur_age = obs.get("age_min")
        if not info:
            by_symbol.append({
                "symbol": sym, "v3_source": True, "empty_slot": True,
                "status": "활성 시나리오 없음", "action": "WATCH", "action_synthetic": True,
                "current": cur_px, "mark_age_min": cur_age,
                "thesis": (
                    ["관찰 전용 — 활성 시나리오는 없지만 시장 관찰(현재가·국면·변동성·매물대)은 "
                     "계속 기록됩니다."]
                    if obs is not None else
                    ["이 심볼의 활성 시나리오가 04 scenario 원장에 없습니다(스캔 대기)."]
                ),
                "reason": [], "strategy_overlay": None,
                "observation": obs,
                "observation_blank_reason": None if obs is not None else obs_reason,
            })
            continue
        n_live += 1
        r, cand = info["row"], info["cand"]
        side = str(cand.get("side") or "")
        style = str(cand.get("style") or "")
        strat = cand.get("strategy_id")
        state = leg_state.get(r["scenario_id"])
        plan_raw = _design_plan_from_candidate(cand)
        targets = plan_raw.get("targets") or []
        legs_view = plan_raw.get("legs") or []
        tp1 = targets[0].get("price") if targets else None
        tp2 = targets[1].get("price") if len(targets) > 1 else None
        rr = _plan_rr(plan_raw.get("enter1"), plan_raw.get("sl"), tp1, side)

        def _band(lv: dict[str, Any]) -> dict[str, Any] | None:
            lo, hi = lv.get("low"), lv.get("high")
            return None if (lo is None and hi is None) else {"best": lo, "worst": hi}

        plan = {
            "enter1": plan_raw.get("enter1"),
            "enter2": plan_raw.get("enter2"),
            "entry_band1": _band(legs_view[0]) if legs_view else None,
            "entry_band2": _band(legs_view[1]) if len(legs_view) > 1 else None,
            "sl": plan_raw.get("sl"),
            "tp1": tp1,
            "tp2": tp2,
            "invalidation": (
                {"kind": plan_raw.get("sl_rule") or "struct"}
                if plan_raw.get("sl") is not None else None
            ),
            "plan_rr": rr,
            "leg_policy": "scale_in" if plan_raw.get("enter2") is not None else "single",
            "has_plan": plan_raw.get("enter1") is not None and plan_raw.get("sl") is not None,
            "plan_source": plan_raw.get("plan_source"),
        }

        tpl = cand.get("thesis_plan") if isinstance(cand.get("thesis_plan"), dict) else {}
        claim = tpl.get("claim")
        expected = tpl.get("expected_path")
        eligib = tpl.get("eligibility_conditions") if isinstance(tpl.get("eligibility_conditions"), list) else []
        disq = tpl.get("disqualifiers") if isinstance(tpl.get("disqualifiers"), list) else []
        overlays = cand.get("market_overlays") if isinstance(cand.get("market_overlays"), list) else []
        cand_legs = cand.get("legs") if isinstance(cand.get("legs"), list) else []
        first_leg = cand_legs[0] if cand_legs and isinstance(cand_legs[0], dict) else {}
        trig = first_leg.get("trigger") if isinstance(first_leg.get("trigger"), dict) else {}
        gate_cell = gate.get((str(strat or ""), side)) or {}

        reason: list[dict[str, Any]] = []
        for cnd in eligib:
            reason.append({"label": str(cnd), "ok": True})
        for cnd in disq:
            reason.append({"label": "무효조건: " + str(cnd), "ok": False})
        for ov in overlays:
            reason.append({"label": "오버레이: " + str(ov), "ok": False})
        held = sym in open_symbols
        if held:
            # 심볼 단위로 확정한 사실(오귀속 없음): 이미 보유 → 봇이 신규 진입을 억제(중복 방지).
            reason.append({"label": "이미 보유 — 신규 진입 억제(중복 방지)", "ok": False})

        # 도면 TTL = expires_at(ISO) − now. expires_at 은 ISO 문자열(스키마 실확인:
        # ``2026-07-20T20:15:06.111642+00:00``)이라 `_parse_ts`(fromisoformat)로 파싱한다
        # (epoch 파싱 금지 — ISO 를 unixepoch 로 읽으면 조용히 실패해 만료를 놓친다).
        # 파싱 실패(None) → ttl=None → 프론트는 "만료"가 아니라 "미상"으로 표기(조용한 만료 금지).
        # 만료된 도면(ttl<0)은 활성처럼 숨기지 않고 `scenario_expired` 로 정직하게 신고한다 —
        # 진입 근거(도면)는 이미 소멸했고, 포지션을 보유 중이면 관리 계층이 trail-and-hold 로 처리한다.
        ttl = None
        exp = _parse_ts(r["expires_at"])
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            ttl = round((exp - now).total_seconds() / 60.0, 1)
        scenario_expired = ttl is not None and ttl < 0.0

        by_symbol.append({
            "symbol": sym, "v3_source": True, "empty_slot": False,
            "status": _LEG_STATE_KO.get(state, state or "대기"),
            "action": "WATCH", "action_synthetic": True,
            "side": side, "trade_style": style, "engine": strat,
            "strategy_id": strat, "scenario_id": r["scenario_id"], "route_type": strat,
            "queue_state": state, "from_queue": True,
            "current": cur_px, "mark_age_min": cur_age,
            "ttl_min": ttl,
            "scenario_expired": scenario_expired,
            # top-level 좌표 미러 — 미니 ladder 차트(entry/SL/TP vs 현재가)가 읽는 계약.
            "enter1": plan["enter1"], "enter2": plan["enter2"],
            "sl": plan["sl"], "tp1": plan["tp1"], "tp2": plan["tp2"],
            "strategy_overlay": {
                "has_signal": True, "side": side, "trade_style": style,
                "engine": strat, "has_plan": plan["has_plan"],
            },
            "plan": plan,
            "thesis": [t for t in (claim, expected) if t],
            "reason": reason,
            # V3 컨텍스트(프론트 v3 브랜치 소비) — 전부 봇 원문 인용.
            # 레짐은 (strategy_id, side) 전략 셀 속성이라 '전략 셀 레짐'으로만 인용한다(심볼 게이트
            # 아님). 보유 억제는 symbol 단위로 확정한 held_position 으로만 표기(오귀속 방지 §3-J).
            "v3_regime": gate_cell.get("regime"),
            "held_position": held,
            "trigger": {
                "event": trig.get("event"), "confirmation": trig.get("confirmation"),
                "timeframe": trig.get("timeframe"),
            },
            "market_overlays": overlays,
            "invalidation_rule": (
                cand.get("invalidation").get("observation_rule")
                if isinstance(cand.get("invalidation"), dict) else None
            ),
            "thesis_claim": claim, "expected_path": expected,
            "observation": obs,
            "observation_blank_reason": None if obs is not None else obs_reason,
        })

    return {
        "n": n_live,
        "v3_source": True,
        "scenario": {}, "scenario_pct": {}, "eqs_grade": {}, "eqs_good_count": 0,
        "liq_trap_in_path_rate": None, "mss_aligned_rate": None,
        "focus_symbols": focus_syms,
        # 관찰 카드 렌더 순서 = 유니버스 전체(focus + 관찰된 나머지 심볼). focus_symbols 는 다른 탭
        # (차트·시스템)이 쓰는 6종 그대로 유지하고, 카드 그리드만 card_order 로 전 심볼을 그린다.
        "card_order": universe,
        "observed_symbols": sorted(obs_by_symbol),
        "observation_blank_reason": obs_reason,
        "by_symbol": by_symbol,
        "by_symbol_extra": [],
        "note": (
            "집중관찰 = 심볼별 최신 활성 시나리오 직독(runtime.sqlite3 scenarios/scenario_legs · "
            f"라이브 {n_live}/{len(focus_syms)}). 관찰 카드는 봇이 매 tick 기록한 시장 관찰"
            f"(observation_snapshots · {len(obs_by_symbol)}심볼)로 시나리오 없는 심볼도 채웁니다. "
            "EQS·A/B/C 확률·HTF 베이스는 V2 전용 산출물로 V3 미산출 — 전략·thesis·도면좌표·RR·"
            "전략 셀 게이트를 인용합니다."
        ),
    }


def _offline_observe_panel(data_dir: Path | None = None) -> dict[str, Any]:
    # V2 export 는 purge 됐지만 봇은 V3 원장에 심볼별 활성 시나리오를 계속 적재한다 — 먼저 그것을
    # 직독해 카드를 채운다(카드가 빈칸이던 근본 원인 = 이 V3 소스를 안 쓰고 죽은 V2 shell 로 폴백).
    v3 = _v3_observe_panel()
    if v3 is not None:
        return v3
    # V3 런타임 DB 조차 없으면(기동 전) 정직한 죽은-소스 카드로 폴백한다.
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


def _read_ollama_reviews() -> dict[str, Any]:
    """Ollama 매매 복기 store(``ollama_reviews.sqlite3``) 직독 → ⑥ 패널 shape (ro·fail-soft).

    생산자 = ``scripts/llm/ollama_trade_review.py`` (로컬 Ollama 모델 — 기본 gemma4:12b, `ollama_client.DEFAULT_MODEL` — 이 청산 사실을 사후 채점).
    LLM 해석은 봇 매매에 **미사용**(표시 전용·재판정 0) — 대시보드=봇 거울 원칙. 파일/테이블 부재나
    어떤 오류도 빈 shape 로 폴백(패널이 "Ollama 분석 대기" 표기). 봇 값(net_r)은 인용, 점수/소견은 LLM.
    경로 = V3 store 와 동일 규칙(_v3_sibling_db_path — self._data_dir 은 V2 state 경로라 부적합).
    """
    path = _v3_sibling_db_path("ollama_reviews.sqlite3", "CRYPTO_V3_OLLAMA_REVIEWS_DB")
    empty = {"reviews": [], "signal_aggregate": []}
    if not path.exists():
        return empty
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        conn.row_factory = sqlite3.Row
        rows = list(
            conn.execute(
                "SELECT symbol, side, engine, net_r, signal_quality_score, exit_timing_score, "
                "note, reviewed_at FROM ollama_reviews ORDER BY reviewed_at"
            )
        )
        conn.close()
    except sqlite3.Error:
        return empty
    reviews: list[dict[str, Any]] = []
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        eng = r["engine"] or "?"
        pnl = float(r["net_r"]) if r["net_r"] is not None else None
        sq, et = r["signal_quality_score"], r["exit_timing_score"]
        reviews.append(
            {
                "symbol": r["symbol"],
                "direction": str(r["side"] or "").upper(),
                "signal": eng,
                "holding_minutes": None,
                "close_type": None,
                "pnl": pnl,
                "review": {
                    "signal_quality_score": sq,
                    "exit_timing_score": et,
                    "lesson": r["note"],
                },
            }
        )
        a = agg.setdefault(eng, {"signal": eng, "n": 0, "total_pnl": 0.0, "_sq": [], "_et": []})
        a["n"] += 1
        if pnl is not None:
            a["total_pnl"] += pnl
        if sq is not None:
            a["_sq"].append(sq)
        if et is not None:
            a["_et"].append(et)
    signal_aggregate: list[dict[str, Any]] = []
    for a in agg.values():
        sq_l, et_l = a.pop("_sq"), a.pop("_et")
        a["avg_signal_quality"] = round(sum(sq_l) / len(sq_l), 1) if sq_l else None
        a["avg_exit_timing"] = round(sum(et_l) / len(et_l), 1) if et_l else None
        a["total_pnl"] = round(a["total_pnl"], 2)
        signal_aggregate.append(a)
    return {"reviews": reviews, "signal_aggregate": signal_aggregate}


def _read_ollama_manage_shadow() -> dict[str, Any]:
    """AI-native 관리 섀도우 store(``ollama_manage_shadow.sqlite3``) 직독 → ② 패널 ``ai`` shape.

    생산자 = ``scripts/llm/ollama_manage_shadow.py`` (Ollama 가 봇의 결정론적 관리 판정을 사후
    논평 — 봇 관리 LLM 은 런타임 미배선(휴면)이라 이 섀도우가 유일한 AI 관리 관측원). 제안은
    **봇 매매에 미반영**(표시 전용·재판정 0·섀도우) — 대시보드=봇 거울. renderAi 계약에 맞춰
    total/by_action/dry_run/success/fallback/by_tier/recent 로 성형. 파일/테이블 부재·오류는 빈
    shape(total=0 → 패널 "AI Native 액션 로그 없음"). agrees=봇 동의, clamp_source=안전 clamp 근사.
    """
    path = _v3_sibling_db_path("ollama_manage_shadow.sqlite3", "CRYPTO_V3_OLLAMA_SHADOW_DB")
    empty = {"total": 0, "by_action": [], "recent": [], "dry_run": {"true": 0, "false": 0},
             "success": {"true": 0}, "fallback": {"true": 0}, "by_tier": []}
    if not path.exists():
        return empty
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        conn.row_factory = sqlite3.Row
        rows = list(
            conn.execute(
                "SELECT symbol, side, engine, situation, bot_action, llm_action, confidence, "
                "agrees, clamp_source, favorable_r, rationale, reviewed_at "
                "FROM manage_shadow ORDER BY reviewed_at DESC"
            )
        )
        conn.close()
    except sqlite3.Error:
        return empty
    if not rows:
        return empty

    total = len(rows)
    agree_total = sum(1 for r in rows if r["agrees"])
    fallback_total = sum(1 for r in rows if r["clamp_source"] == "DETERMINISTIC_FALLBACK")
    # by_action: LLM 제안 액션별 집계 (건수·평균확신·봇동의율·clamp차단율)
    by_act: dict[str, dict[str, Any]] = {}
    for r in rows:
        a = by_act.setdefault(
            r["llm_action"] or "?", {"action": r["llm_action"] or "?", "count": 0, "_c": [],
                                     "_agree": 0, "_fb": 0}
        )
        a["count"] += 1
        if r["confidence"] is not None:
            a["_c"].append(float(r["confidence"]))
        if r["agrees"]:
            a["_agree"] += 1
        if r["clamp_source"] == "DETERMINISTIC_FALLBACK":
            a["_fb"] += 1
    by_action: list[dict[str, Any]] = []
    for a in sorted(by_act.values(), key=lambda x: -x["count"]):
        c, agr, fb, n = a.pop("_c"), a.pop("_agree"), a.pop("_fb"), a["count"]
        a["avg_confidence"] = round(sum(c) / len(c), 3) if c else None
        a["success_rate"] = round(100.0 * agr / n, 1) if n else 0.0
        a["fallback_rate"] = round(100.0 * fb / n, 1) if n else 0.0
        by_action.append(a)
    # by_tier: clamp 결과별(통과/차단/하드) — 봇 안전선이 AI 제안을 얼마나 눌렀나
    tiers: dict[str, int] = {}
    for r in rows:
        tiers[r["clamp_source"] or "?"] = tiers.get(r["clamp_source"] or "?", 0) + 1
    by_tier = [{"tier": k, "count": v} for k, v in sorted(tiers.items(), key=lambda x: -x[1])]
    # recent: 최신 12건 (봇 액션 대비 AI 제안 + 근거)
    recent = [
        {
            "ts": r["reviewed_at"],
            "symbol": r["symbol"],
            "tier": r["clamp_source"],
            "action": r["llm_action"],
            "dry_run": True,  # 섀도우 — 항상 관측(실행 0)
            "success": bool(r["agrees"]),  # 봇 동의 여부
            "confidence": r["confidence"],
            "reason": f"{r['rationale'] or ''} (봇:{r['bot_action']})",
        }
        for r in rows[:12]
    ]
    return {
        "total": total,
        "by_action": by_action,
        "recent": recent,
        "dry_run": {"true": total, "false": 0},  # 섀도우: 전부 관측, 실집행 0
        "success": {"true": agree_total},  # 봇과 일치 건수
        "fallback": {"true": fallback_total},  # 안전 clamp 가 AI 제안 거부한 건수
        "by_tier": by_tier,
    }


# ── V3 미장(macro) 관측 직독 (macro_observations.sqlite3 · O6 Stage 1 · read-only) ──────
# V3 runtime 의 O6 매크로 수집기(``auto_trade.market_data.macro_collector``)는 미장 ETF 프록시
# (SPY/QQQ/UUP/TLT/VIXY)와 FRED 일별 시리즈(DGS10/VIXCLS)를 슬로우 케이던스로 DEDICATED 스토어
# ``macro_observations.sqlite3`` 에 append-only 로 적재한다. 대시보드는 이 스토어를 mode=ro 로
# 직접 열어 **봇이 관측한 값 그대로**를 인용한다 — v3_decisions/v3_account 와 동일 계약:
#   * V2 export(crypto_dashboard.v2)를 경유하지 않는다(죽은 소스 참조 0).
#   * auto_trade 를 import 하지 않는다(대시보드는 프로젝트 루트에서 돌고 00_auto_trade/src 는
#     PYTHONPATH 에 없음). 스키마는 ``infra/macro_observations.py`` 를 **읽어서** 확정한 컬럼:
#       observed_at REAL · kind('etf'|'fred') · symbol · value · change_pct · prev_close ·
#       event_time · session_state · freshness.
#   * 재판정·재계산 0(봇 사고의 거울). risk_score(observe/risk_score.py)는 봇이 관리 tick 마다
#     즉석 산출·미영속이므로 대시보드가 재계산하지 않는다(수치 표시 없음 — 없는 값을 만들지 않음).
_V3_MACRO_DB_FILENAME = "macro_observations.sqlite3"
_V3_MACRO_TABLE = "macro_observations"


def _v3_macro_db_path() -> Path:
    """V3 매크로 관측 DB 경로 — runtime 과 동일 규칙(``<data_dir>/macro_observations.sqlite3``).

    data_dir 기본값 = ``data/auto_trade_runtime``. env ``CRYPTO_V3_MACRO_DB`` 로 절대경로
    override(테스트·비표준 배치용 — v3_decisions/v3_runtime 과 대칭).
    """
    env = os.environ.get("CRYPTO_V3_MACRO_DB")
    if env:
        return Path(env)
    try:
        from config.settings import PROJECT_ROOT
        root = Path(PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        root = Path(".")
    return root / "data" / "auto_trade_runtime" / _V3_MACRO_DB_FILENAME


def _read_v3_macro(
    db_path: Path,
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Latest row per ``(kind, symbol)`` from macro_observations (read-only, fail-soft).

    Returns ``(ok, rows, err)`` — ``ok`` True only when the DB opened AND the query ran; a
    connect/query error (corrupt / locked / missing table) → ``(False, [], msg)`` (never
    raises). ``rows`` are plain dicts (one per field), the newest observation of each field.
    Caller pre-checks file existence.
    """
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        return False, [], str(exc)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT observed_at, kind, symbol, value, change_pct, prev_close, "
            f"event_time, session_state, freshness FROM {_V3_MACRO_TABLE} AS m "
            f"WHERE observed_at = ("
            f"  SELECT MAX(observed_at) FROM {_V3_MACRO_TABLE} "
            f"  WHERE kind = m.kind AND symbol = m.symbol)"
        ).fetchall()
    except sqlite3.Error as exc:
        return False, [], str(exc)
    finally:
        conn.close()
    return True, [dict(r) for r in rows], None


def _v3_news_db_path() -> Path:
    """V3 뉴스 관측 DB 경로 — 매크로와 동일 규칙(``<data_dir>/news_observations.sqlite3``).

    env ``CRYPTO_V3_NEWS_DB`` 로 절대경로 override(테스트·비표준 배치용 — 매크로와 대칭).
    """
    env = os.environ.get("CRYPTO_V3_NEWS_DB")
    if env:
        return Path(env)
    return _v3_macro_db_path().with_name("news_observations.sqlite3")


def _build_news_panel(limit: int = 10) -> dict[str, Any]:
    """주요 뉴스 — 봇의 news_observations 스토어 직독 (2026-07-22 생산자 배선 후).

    거울 원칙: 봇이 기록한 헤드라인을 그대로 싣는다(재판정·요약 생성 0). 헤드라인은 외부 문자열이라
    UNTRUSTED — 템플릿이 전부 escape 하고 링크는 tooltip 표시만 한다(자동 이동 없음).
    스토어 부재/빈 상태는 "죽은 소스"가 아니라 **축적 대기**로 표기한다(수집기는 매크로 사이클마다 돈다).
    """
    base: dict[str, Any] = {"items": [], "generated_at_utc": None, "blank_reason": None, "error": None}
    path = _v3_news_db_path()
    if not path.exists():
        base["blank_reason"] = (
            "뉴스 관측 스토어 미생성 — 매크로 수집기 첫 사이클에서 생성됩니다(FINNHUB_API_KEY 필요)."
        )
        return base
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        base["error"] = str(exc)
        base["blank_reason"] = f"뉴스 스토어 읽기 실패(fail-soft): {exc}"
        return base
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT seq, observed_at, published_at, headline, source, url "
            "FROM news_observations ORDER BY published_at DESC, seq DESC LIMIT ?",
            (int(max(1, limit)),),
        ).fetchall()
    except sqlite3.Error as exc:
        base["error"] = str(exc)
        base["blank_reason"] = f"뉴스 스토어 질의 실패(fail-soft): {exc}"
        return base
    finally:
        conn.close()
    if not rows:
        base["blank_reason"] = "뉴스 기록 없음 — 수집기 첫 사이클 대기(스토어는 준비됨)."
        return base
    items = []
    newest_observed = 0.0
    for r in rows:
        newest_observed = max(newest_observed, float(r["observed_at"] or 0.0))
        items.append({
            "seq": r["seq"],
            "observed_at": r["observed_at"],
            "published_at": r["published_at"],
            "headline": r["headline"],
            "provider": r["source"],
            "url": r["url"],
            "ts": datetime.fromtimestamp(float(r["published_at"]), tz=timezone.utc).isoformat(),
            "symbols": [],
        })
    base["items"] = items
    if newest_observed:
        base["generated_at_utc"] = datetime.fromtimestamp(newest_observed, tz=timezone.utc).isoformat()
    return base


def _build_upcoming_macro_events(now: datetime, *, limit: int = 6) -> list[dict[str, Any]]:
    """다가오는 FOMC/CPI/NFP — 봇의 매크로 캘린더 SSOT 직독 (2026-07-22).

    이 패널은 "봇이 tick 마다 계산하나 미영속이라 표시 소스 없음" 으로 비어 있었다. 그러나 일정은
    피드가 아니라 ``observe/macro_calendar`` 의 **하드코딩 스케줄에서 나오는 순수 계산**이다 — 저장이
    필요 없고, 같은 모듈을 호출하면 봇이 보는 것과 정확히 같은 값이 나온다(재판정 0, 거울 원칙).
    영속화를 기다릴 이유가 없었던 항목이다.

    ``runway_days`` 가 바닥나면(스케줄 소진) 빈 목록이 정상이므로, 호출부가 그 사유를 구분해 표기한다.
    """
    try:
        from auto_trade.market_data.macro_calendar import all_events
    except Exception:  # noqa: BLE001 — 대시보드는 봇 import 실패에 절대 죽지 않는다
        return []
    out: list[dict[str, Any]] = []
    for event in all_events():
        delta_days = (event.scheduled_at - now).total_seconds() / 86400.0
        if delta_days < -0.5:  # 이미 지난 발표는 제외(당일은 D-0 로 남긴다)
            continue
        out.append(
            {
                "kind": event.kind.value.upper(),
                "label": event.label,
                # KST 표기 — 달력 위젯(KST 셀)·대시보드 전체 KST 경계와 정합(UTC 표기면 FOMC 가
                # 달력의 익일 셀과 하루 어긋나 보인다).
                "date": event.scheduled_at.astimezone(_KST).strftime("%m-%d %H:%M KST"),
                "d_days": max(0, int(delta_days) + (1 if delta_days > 0 else 0)),
            }
        )
        if len(out) >= limit:
            break
    return out


def _build_macro_calendar(now: datetime) -> dict[str, Any]:
    """봇 매크로 캘린더(FOMC/CPI/NFP) → KST 달력 위젯 데이터 (mirror·순수계산·fail-soft).

    ``_build_upcoming_macro_events`` 와 같은 SSOT(``observe/macro_calendar.all_events``)를 쓰되,
    달력 그리드가 필요한 **KST 기준 날짜/시각**(iso·time)과 전 미래 이벤트를 낸다. 시각 변환이
    핵심: FOMC 는 UTC 18:00(=KST 익일 03:00)이라 UTC 날짜로 셀을 찍으면 하루 어긋난다 — 대시보드
    전체 KST 경계(텔레그램·대표님 시간대)와 정합시킨다. import/계산 실패는 빈 shape(fail-soft).
    """
    try:
        from auto_trade.market_data.macro_calendar import all_events, calendar_runway_days
    except Exception:  # noqa: BLE001 — 대시보드는 봇 import 실패에 죽지 않는다
        return {"events": [], "runway_days": None, "months": [], "today_kst": None}
    events: list[dict[str, Any]] = []
    for event in all_events():
        delta_days = (event.scheduled_at - now).total_seconds() / 86400.0
        if delta_days < -0.5:
            continue
        local = event.scheduled_at.astimezone(_KST)
        events.append(
            {
                "kind": event.kind.value.upper(),
                "label": event.label,
                "iso": local.strftime("%Y-%m-%d"),  # KST 날짜 = 달력 셀 배치 기준
                "time": local.strftime("%H:%M"),     # KST 시각
                "d_days": max(0, int(delta_days) + (1 if delta_days > 0 else 0)),
            }
        )
    now_kst = now.astimezone(_KST)
    months: list[str] = []
    y, m = now_kst.year, now_kst.month
    for _ in range(2):  # 그리드 = 이번 달 + 다음 달(KST); 그 이후는 JS 가 "이후 일정" 리스트로
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    try:
        runway = round(calendar_runway_days(now), 1)
    except Exception:  # noqa: BLE001
        runway = None
    return {
        "events": events,
        "runway_days": runway,
        "months": months,
        "today_kst": now_kst.strftime("%Y-%m-%d"),
    }


def _level_regime_cell(
    path: Path, symbol: str, level: Any
) -> dict[str, Any] | None:
    """봇이 사이징에 쓰는 분위수를 **그대로 재현**해 싣는다 (mirror — 재판정 아님).

    대시보드가 자체 임계로 "VIX 20 이상은 위험" 같은 판정을 내리면 봇과 어긋난다 — 과거에 화면이
    15/20/28 을, 봇이 20/30 을 쓰던 사고가 정확히 그것이었다. 그래서 봇과 **동일한 함수**
    (``classify_level_regime``)를 **동일한 창**(``_LEVEL_HISTORY_DAYS``)으로 호출하고, 두 상수를
    봇 모듈에서 import 한다(하드코딩하면 그 순간 이원화가 다시 열린다).

    표본이 모자라면 값이 아니라 **사유**를 싣는다: 봇도 그 구간엔 무반응이므로, 화면이 임의의
    중립값을 보여주면 "측정된 중립"으로 오독된다. import/읽기 실패는 fail-soft(None).
    """
    if not isinstance(level, (int, float)):
        return None
    try:
        from auto_trade.market_data.level_regime import (
            DEFAULT_MIN_SAMPLES,
            classify_level_regime,
        )
        from auto_trade.market_data.macro_collector import _LEVEL_HISTORY_DAYS
    except Exception:  # noqa: BLE001 — 봇 모듈 미가용 시 패널만 비운다
        return None
    try:
        since = (datetime.now(timezone.utc) - timedelta(days=_LEVEL_HISTORY_DAYS)).timestamp()
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT observed_at, value FROM {_V3_MACRO_TABLE} "
                "WHERE kind='index' AND symbol=? AND observed_at >= ? ORDER BY observed_at ASC",
                (symbol, since),
            ).fetchall()
    except sqlite3.Error:
        return None
    # 봇과 동일하게 (observed_at, value) 쌍을 넘긴다 — 일별 접기가 봇 함수 안에서 일어나므로
    # 화면이 폴링 주기를 표본 수로 착각하는 일이 없다.
    history = [(r["observed_at"], r["value"]) for r in rows]
    regime = classify_level_regime(symbol, float(level), history)
    if regime is None:
        from auto_trade.market_data.level_regime import daily_levels

        usable = len(daily_levels(history))
        return {
            "percentile": None,
            "score": None,
            "sample_count": usable,
            "min_samples": DEFAULT_MIN_SAMPLES,
            "blank_reason": (
                f"이력 {usable}/{DEFAULT_MIN_SAMPLES}일 — 분위수 판정 대기"
                "(봇도 이 구간에는 사이징에 반영하지 않습니다)."
            ),
        }
    return {
        "percentile": regime.percentile,
        "score": regime.score,
        "sample_count": regime.sample_count,
        "min_samples": DEFAULT_MIN_SAMPLES,
        "blank_reason": None,
    }


def _read_social_feed() -> dict[str, Any] | None:
    """소셜·센티멘트 store(``social_observations.sqlite3``) 직독 → 소셜 패널 shape (ro·fail-soft).

    생산자 = ``scripts/social/fetch_social_feed.py`` (무키 공개 소스 — Fear&Greed + CoinGecko 트렌딩).
    봇은 아직 소셜을 관측하지 않는다 — **매매 미사용**(관측 참고 · 품질 테스트용, 대표님 observe-first).
    store/행 부재나 오류는 None(호출부가 '미배선' 폴백). 봇 밖 관측이라 대시보드에 '매매 미사용' 격리.
    """
    path = _v3_sibling_db_path("social_observations.sqlite3", "CRYPTO_V3_SOCIAL_DB")
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        conn.row_factory = sqlite3.Row
        s = conn.execute(
            "SELECT fng_value, fng_class, fng_prev, fetched_at FROM social_sentiment WHERE id = 1"
        ).fetchone()
        tr = conn.execute(
            "SELECT rank, symbol, name, market_cap_rank FROM social_trending ORDER BY rank"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return None
    sentiment = None
    if s is not None and s["fng_value"] is not None:
        prev = s["fng_prev"]
        sentiment = {
            "fng_value": s["fng_value"],
            "fng_class": s["fng_class"],
            "fng_prev": prev,
            "fng_change": (s["fng_value"] - prev) if prev is not None else None,
        }
    trending = [
        {"rank": r["rank"], "symbol": r["symbol"], "name": r["name"],
         "market_cap_rank": r["market_cap_rank"]}
        for r in tr
    ]
    if sentiment is None and not trending:
        return None
    return {
        "sentiment": sentiment,
        "trending": trending,
        "generated_at_utc": (s["fetched_at"] if s is not None else None),
        "blank_reason": None,
    }


def _build_market_brief(data_dir: Path | None) -> dict[str, Any]:
    """미장 스냅샷 패널(market_brief) — V3 macro 스토어 직독(mirror, fail-soft).

    부재/빈 스토어는 "축적 중" 사유(죽은 V2 문구가 아니라 능동 상태)로, 읽기 실패는 fail-soft
    사유로 표기한다. 값이 있으면 각 필드 최신값 + 변화율(change_pct) + session_state + 필드별
    freshness 를 봇이 관측한 그대로 싣는다. 재판정 없음.
    """
    briefing = _read_briefing_observations()
    base: dict[str, Any] = {
        "us_indices": None, "macro_events": [], "earnings_events": [],
        "macro_releases": briefing["macro_releases"],
        "public_figures": briefing["public_figures"],
        "briefing_source_health": briefing["source_health"],
        "briefing_as_of": briefing["as_of"],
        "social_events": [],
        # 봇의 매크로 캘린더 SSOT 직독(순수 계산 — 저장 불필요). 아래 조기 return 경로에서도
        # 채워진 채로 나가야 한다: 미장 관측 스토어가 없어도 일정은 계산 가능하기 때문이다.
        "upcoming": _build_upcoming_macro_events(datetime.now(timezone.utc)),
        # 달력 위젯(KST 월 그리드) — upcoming 과 같은 SSOT, 조기 return 경로에서도 채워 나간다.
        "calendar": _build_macro_calendar(datetime.now(timezone.utc)),
        # 소셜·센티멘트(무키 관측 피드 — 매매 미사용). 조기 return 경로에서도 채워 나간다(외부 store 직독).
        "social": _read_social_feed(),
        "generated_at_utc": None,
        "blank_reason": None, "error": None,
    }
    path = _v3_macro_db_path()
    if not path.exists():
        base["blank_reason"] = (
            "미장 관측 스토어(macro_observations.sqlite3) 미생성 — O6 매크로 수집기 가동 후 "
            "SPY/QQQ/VIX/달러/10Y 관측이 축적됩니다."
        )
        return base
    ok, rows, err = _read_v3_macro(path)
    if not ok:
        base["error"] = err
        base["blank_reason"] = f"미장 관측 스토어 읽기 실패(fail-soft): {err}"
        return base
    if not rows:
        base["blank_reason"] = "미장 관측 기록 없음 — 수집기 첫 사이클 대기(스토어는 준비됨)."
        return base

    by: dict[tuple[str, str], dict[str, Any]] = {}
    latest_obs: float | None = None
    for r in rows:
        by[(str(r.get("kind")), str(r.get("symbol")))] = r
        oa = r.get("observed_at")
        if isinstance(oa, (int, float)) and (latest_obs is None or oa > latest_obs):
            latest_obs = float(oa)

    def _cell(kind: str, sym: str) -> dict[str, Any] | None:
        return by.get((kind, sym))

    def _gv(row: dict[str, Any] | None, key: str) -> Any:
        return row.get(key) if row else None

    spy, qqq, uup = _cell("etf", "SPY"), _cell("etf", "QQQ"), _cell("etf", "UUP")
    tlt, vixy = _cell("etf", "TLT"), _cell("etf", "VIXY")
    vixcls, dgs10 = _cell("fred", "VIXCLS"), _cell("fred", "DGS10")
    # 실시간 인덱스 레벨(Yahoo, kind="index"). FRED 는 일간 발표라 데이터 시각이 이틀 전인데
    # freshness 만 보면 FRESH 로 읽혀 현재값으로 오독된다(대표님 2026-07-22 지적) — 둘을 분리해
    # 싣고, 프론트가 "실시간 vs 일간"을 구분해 보여줄 수 있게 한다.
    vix_idx, tnx_idx = _cell("index", "^VIX"), _cell("index", "^TNX")
    vix_regime = _level_regime_cell(path, "^VIX", _gv(vix_idx, "value"))
    tnx_regime = _level_regime_cell(path, "^TNX", _gv(tnx_idx, "value"))
    # session_state 는 프레임 단위 공통값 — 아무 etf 행에서든 동일하게 실린다.
    sess_row = spy or qqq or uup or tlt or vixy or vixcls or dgs10
    base["us_indices"] = {
        # 봇이 관측한 ETF 프록시/FRED 레벨을 그대로. QQQ=나스닥100 추종 ETF, SPY=S&P500 ETF.
        "nasdaq_price": _gv(qqq, "value"), "nasdaq_change_pct": _gv(qqq, "change_pct"),
        "sp500_price": _gv(spy, "value"), "sp500_change_pct": _gv(spy, "change_pct"),
        # VIX 레벨 = 실시간 ^VIX(Yahoo). 없으면 FRED VIXCLS 로 폴백하되 어느 쪽인지 라벨로 밝힌다.
        "vix_level": _gv(vix_idx, "value") if vix_idx else _gv(vixcls, "value"),
        "vix_level_source": "realtime" if vix_idx else ("fred_daily" if vixcls else None),
        "vix_change_pct": _gv(vix_idx, "change_pct") if vix_idx else _gv(vixy, "change_pct"),
        # 봇이 사이징에 쓰는 것과 동일한 분위수(같은 함수·같은 90일 창). 표본 부족이면 None +
        # 사유 — 대시보드가 자체 임계로 재판정하지 않는다(과거 15/20/28 vs 봇 20/30 사고 방지).
        "vix_regime": vix_regime,
        "ten_year_regime": tnx_regime,
        # FRED 일간 값은 별도로 — 실시간과 섞이면 "FRESH=지금값"으로 오독된다.
        "vix_level_fred_daily": _gv(vixcls, "value"),
        "ten_year_yield_fred_daily": _gv(dgs10, "value"),
        "dollar_index_change_pct": _gv(uup, "change_pct"), "dollar_index_price": _gv(uup, "value"),
        # FRED 레벨 시리즈(DGS10/VIXCLS)는 일별 change_pct 를 스토어에 담지 않는다 — 레벨만 인용.
        "ten_year_yield_change_bps": None,
        "ten_year_yield_level": _gv(tnx_idx, "value") if tnx_idx else _gv(dgs10, "value"),
        "ten_year_yield_source": "realtime" if tnx_idx else ("fred_daily" if dgs10 else None),
        "tlt_change_pct": _gv(tlt, "change_pct"), "tlt_price": _gv(tlt, "value"),
        "market_session": _gv(sess_row, "session_state"),  # raw UsSessionState — 프론트가 라벨 매핑
        "freshness": {
            "SPY": _gv(spy, "freshness"), "QQQ": _gv(qqq, "freshness"),
            "UUP": _gv(uup, "freshness"), "TLT": _gv(tlt, "freshness"),
            "VIXY": _gv(vixy, "freshness"), "VIXCLS": _gv(vixcls, "freshness"),
            "DGS10": _gv(dgs10, "freshness"),
            "^VIX": _gv(vix_idx, "freshness"), "^TNX": _gv(tnx_idx, "freshness"),
        },
        "fields_present": sorted(f"{k}:{s}" for (k, s) in by.keys()),
    }
    if latest_obs is not None:
        base["generated_at_utc"] = datetime.fromtimestamp(
            latest_obs, timezone.utc
        ).isoformat()
    return base


def _build_desk_brief() -> dict[str, Any]:
    """Crypto-first AI desk brief; read-only, lineage-aware, and honest when absent.

    생산자 = ``scripts/llm/ollama_desk_brief.py`` (Ollama 가 crypto-first evidence와 미장 맥락을 서사로 해석).
    봇 밖 LLM 해석이라 **매매 미사용**(표시 전용·재판정 0 — 대시보드=봇 거울, caveats 에 자기 라벨).
    store 부재/미생성이면 능동 "미관측 — 생산자 대기" 표기(죽은 V2 문구 아님).
    """
    brief = _read_ollama_desk_brief()
    if brief is not None:
        return brief
    return {
        "schema": "crypto_desk_brief.v2",
        "market_thesis": None, "crypto_state": None, "structure_read": None,
        "tactical_plan": None, "catalyst_watch": None, "risk_watch": None,
        "us_impact_on_crypto": None, "event_watch": None,
        "news_notes": [], "caveats": None, "model": None, "generated_at_utc": None,
        "input_digest": None, "evidence_as_of": None, "evidence_ids": [],
        "age_seconds": None, "evidence_age_seconds": None, "stale": None,
        "last_error": None,
        "blank_reason": (
            "AI 데스크 해석 미생성 — 로컬 LLM 데스크 해석 생산자(ollama_desk_brief) 실행 대기. "
            "크립토·미장 관측은 위에 실데이터로 표시됩니다. (관측 해석 전용 · 봇 매매 미사용)"
        ),
        "error": None,
    }


def _read_ollama_desk_brief() -> dict[str, Any] | None:
    """Ollama 데스크 해석 store(``ollama_desk_brief.sqlite3``) 직독 → desk_brief shape (ro·fail-soft).

    호환용 최신행(id=1). market_thesis 없으면 None(호출부가 미관측 폴백). append-only 이력은
    producer 소유이며 봇 매매에는 사용하지 않는다.
    """
    path = _v3_sibling_db_path("ollama_desk_brief.sqlite3", "CRYPTO_V3_OLLAMA_DESK_DB")
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_V3_CONNECT_TIMEOUT)
        conn.row_factory = sqlite3.Row
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(desk_brief)")}
        optional = [
            name for name in ("brief_json", "input_digest", "input_as_of", "schema_version")
            if name in columns
        ]
        row = conn.execute(
            "SELECT market_thesis, us_impact_on_crypto, event_watch, caveats, model, generated_at"
            + (", " + ", ".join(optional) if optional else "") + " "
            "FROM desk_brief WHERE id = 1"
        ).fetchone()
        tables = {
            str(item[0]) for item in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        attempt = None
        if "desk_brief_attempts" in tables:
            attempt = conn.execute(
                "SELECT attempted_at, status, error_code, error_detail "
                "FROM desk_brief_attempts ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    if row is None or not (row["market_thesis"] or row["us_impact_on_crypto"]):
        return None
    rich: dict[str, Any] = {}
    if "brief_json" in columns and row["brief_json"]:
        try:
            parsed = json.loads(row["brief_json"])
            if isinstance(parsed, dict):
                rich = parsed
        except (TypeError, json.JSONDecodeError):
            rich = {}

    def _age(value: Any) -> float | None:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                return None
            return round(max(0.0, (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()), 3)
        except (TypeError, ValueError):
            return None

    generated_age = _age(row["generated_at"])
    evidence_as_of = row["input_as_of"] if "input_as_of" in columns else None
    evidence_age = _age(evidence_as_of)
    stale = (
        generated_age is None or generated_age > 3600.0
        or (evidence_age is not None and evidence_age > 3600.0)
    )
    last_error = None
    if attempt is not None and attempt["status"] == "ERROR":
        last_error = {
            "attempted_at": attempt["attempted_at"],
            "code": attempt["error_code"],
            "detail": attempt["error_detail"],
        }
    return {
        "schema": rich.get("schema") or (
            row["schema_version"] if "schema_version" in columns else "crypto_desk_brief.v1"
        ),
        "market_thesis": rich.get("market_thesis") or row["market_thesis"],
        "crypto_state": rich.get("crypto_state"),
        "structure_read": rich.get("structure_read"),
        "tactical_plan": rich.get("tactical_plan"),
        "catalyst_watch": rich.get("catalyst_watch") or row["event_watch"],
        "risk_watch": rich.get("risk_watch"),
        "us_impact_on_crypto": rich.get("us_impact_on_crypto") or row["us_impact_on_crypto"],
        "event_watch": rich.get("catalyst_watch") or row["event_watch"],
        "news_notes": [],
        "caveats": rich.get("caveats") or row["caveats"],
        "evidence_ids": list(rich.get("evidence_ids") or []),
        "model": row["model"],
        "generated_at_utc": row["generated_at"],
        "input_digest": row["input_digest"] if "input_digest" in columns else None,
        "evidence_as_of": evidence_as_of,
        "age_seconds": generated_age,
        "evidence_age_seconds": evidence_age,
        "stale": stale,
        "last_error": last_error,
        "blank_reason": None,
        "error": None,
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
            # V3 설계상 사전 방향성 판독 생산자가 없다(2026-06-15 파이프라인 방향 veto 3종 폐기 —
            # 방향은 setup 주도). 죽은 V2 문구가 아니라 그 설계 사실을 정직하게 싣는다.
            "blank_reason": (
                "V3 는 사전 '오늘의 방향성' 판독을 하지 않습니다(방향 = setup 주도, "
                "파이프라인 방향 veto 폐기). 미장은 소프트 risk_score prior 로만 관리 tick 에 반영됩니다."
            ),
            "error": None,
        },
        "news": _build_news_panel(),
        "freq_kill": {
            "recent": None, "threshold": None, "window_min": None,
            "blank_reason": _DEAD_SOURCE_NOTE, "error": None,
        },
        "market_brief": _build_market_brief(dd),
        "desk_brief": _build_desk_brief(),
    }


# ── 일일 종합 복기 (daily review) — 봇 데이터 집계·산술만, 재판정 0 ─────────────────────────
# 대표님 요구: "매매 복기를 매일 종합 — 그날 뭐 걸렀는데 놓친 종목·타이밍까지 복기해 다음날 보완."
# 이 패널은 **표시/집계**다. 파라미터 자동조정(calibration graduation)은 학습 루프 소관이지 여기가 아니다
# — 여기서 임계를 바꾸지 않는다(§3-N: 종합 복기 = 사람이 읽는 복기 + 학습 입력).
#
# 실소스 backward-trace(2026-07-21 실측 — file:line 근거):
#   · 그날 청산 성적/regret = learning.sqlite3 ``exit_reviews`` (closed_at ISO+tz → KST 일 슬라이스 가능).
#     스키마 = auto_trade.research.learn.exit_review.SqliteExitReviewStore._initialize.
#   · 그날 진입 성사        = runtime.sqlite3 ``shadow_account_fills`` action='entry' (observed_at ISO+tz).
#   · 놓친 진입 사유(abstain/reject) = ``logs/v3_runtime.log`` scan 라인이 **유일** 소스. 어떤 DB(observations/
#     runtime/learning)에도 funnel 사유 집계 저장이 없다 — infra/flow_observations.py 는 가격/OI/taker/
#     funding 시계열이지 funnel 사유가 아니며(실측), scan.py 는 ScanReport 를 **로그로만** 내보내고 어떤
#     store 에도 persist 하지 않는다(app/scan.py:308 `logger.info("scan[...")` — .record() 없음). 게다가
#     이 로그는 2026-09-03 이전 줄에 타임스탬프가 없다(구 포맷 `INFO:name:message` — 실측) → 과거분을
#     섞으면 사유를 KST 일로 못 자른다.
#     따라서 funnel 사유는 '현재 실행 구간(부팅 이후)'으로만 정직하게 집계하고(_audit_log_signals 선례),
#     '오늘 0진입 종목'은 fills 로 일 슬라이스가 되므로 그것만 일 단위로 낸다(지어낸 일 슬라이스 0).

_KST = timezone(timedelta(hours=9))
_DAILY_REVIEW_RECENT_DAYS = 7
_DAILY_REVIEW_ROW_CAP = 4000  # exit_reviews 는 소규모지만 상한으로 응답시간 방어
_DAILY_FUNNEL_TOP = 8
# scan 라인의 `| abstain=[('reason', N), ...]` 리스트(오피니언 단위 abstain 사유) — opinions(...abstain=NN)
# 의 스칼라와 구분하려 대괄호 형태만 잡는다. materialization=[('reject:..'|'materialized:..', N)] 동일.

# 진입 funnel 사유 표시 라벨(원문 코드는 항상 보존 — 아는 코드에만 친절한 설명을 덧댄다, 재판정 아님).
_FUNNEL_REASON_LABEL = {
    "missing_required_evidence": "필수 근거 부족(관측 미충족)",
    "no_usable_detection": "유효 감지 없음(패턴 미형성)",
    "regime_not_allowed": "레짐이 해당 전략 불허",
    "unsupported_side": "해당 방향 미지원",
    # U12 진입 위치 × 구조 정합 게이트(``scenario/structure_location``)의 네 사유. 코드 문자열
    # SSOT 는 그 모듈이고(``STRUCTURE_CONFLICT_PREFIX``), 여기 있는 것은 한글 표기뿐이다.
    # 물질화 단계의 DEFER 라 원장 키는 ``defer:`` 접두가 붙은 형태로도 나타난다(아래 참조).
    "structure_conflict:degenerate_stop": "스톱이 손익분기 거리보다 짧음(좌표 미성립)",
    "structure_conflict:held_counter_structure": "되돌린 수평선에 붙어 역방향 진입",
    "structure_conflict:no_room": "가려는 방향 앞에 구조가 너무 가까움",
    "structure_conflict:no_backing_structure": "진입을 받치는 구조가 레벨북에 없음",
}
#: 위 네 사유를 묶어 보는 접두사 — 원장에는 ``defer:`` 가 앞에 붙어 저장된다
#: (``_daily_funnel_from_store`` 가 disposition 을 키에 실는다).
_STRUCTURE_CONFLICT_PREFIX = "structure_conflict:"
#: 구조 충돌 셀 표의 행 상한 — 화면 한 표가 감당할 수 있는 만큼만. 넘치면 잘린 수를 함께 낸다.
_STRUCTURE_CONFLICT_MAX_CELLS = 60
_VERDICT_KO = {"good": "잘함", "regret": "아쉬움", "unevaluable": "판정 보류"}


def _kst_day_of(iso_ts: Any) -> str | None:
    """ISO(tz-aware) 타임스탬프 → KST 달력일 'YYYY-MM-DD' (파싱 실패 시 None). naive 는 UTC 가정."""
    dt = _parse_ts(iso_ts)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_KST).date().isoformat()


def _finite_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _daily_review_graded(
    learning_db_path: Path, now_utc: datetime, recent_days: int = _DAILY_REVIEW_RECENT_DAYS,
) -> dict[str, Any]:
    """그날(KST) 청산 성적 — learning.sqlite3 ``exit_reviews`` 를 closed_at KST 일로 버킷(ro·fail-soft).

    봇이 durable 하게 남긴 verdict/regret_kind/realized_net_r/markout_final_r 를 **그대로 집계**한다
    (재판정 0). closed_at 이 실제 '그날 트레이딩'의 시각이므로 그것으로 일을 가른다(reviewed_at 은 봇이
    나중에 판정한 시각이라 일 슬라이스 기준이 아니다). 파일/테이블 부재는 정직 표기(raise 안 함).
    """
    empty = {"available": False, "reason": None, "today": None, "recent_days": []}
    if not Path(learning_db_path).exists():
        empty["reason"] = "learning.sqlite3 미생성 — exit-regret verdict 대기(runtime 기동 후 누적)."
        return empty
    uri = f"{Path(learning_db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        empty["reason"] = f"learning.sqlite3 열기 실패(fail-soft): {exc}"
        return empty
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT position_id, symbol, closed_at, verdict, regret_kind, realized_net_r, "
            f"markout_final_r, payload_json FROM {_V3_EXIT_REVIEWS_TABLE} "
            f"ORDER BY closed_at DESC LIMIT {_DAILY_REVIEW_ROW_CAP}"
        ).fetchall()
    except sqlite3.Error as exc:
        empty["reason"] = f"exit_reviews 읽기 실패(fail-soft): {exc}"
        return empty
    finally:
        conn.close()

    today = now_utc.astimezone(_KST).date().isoformat()
    keep_from = (now_utc - timedelta(days=recent_days)).astimezone(_KST).date().isoformat()

    def _blank_day() -> dict[str, Any]:
        return {"count": 0, "good": 0, "regret": 0, "unevaluable": 0,
                "regret_kinds": {}, "net_r_sum": 0.0, "net_r_n": 0}

    per_day: dict[str, dict[str, Any]] = {}
    by_symbol_today: dict[str, dict[str, Any]] = {}
    regret_items_today: list[dict[str, Any]] = []
    for r in rows:
        day = _kst_day_of(r["closed_at"])
        if day is None or day < keep_from:
            continue
        bucket = per_day.setdefault(day, _blank_day())
        bucket["count"] += 1
        verdict = str(r["verdict"] or "unevaluable")
        bucket[verdict if verdict in ("good", "regret", "unevaluable") else "unevaluable"] += 1
        rk = str(r["regret_kind"] or "unevaluable")
        nr = _finite_or_none(r["realized_net_r"])
        if nr is not None:
            bucket["net_r_sum"] += nr
            bucket["net_r_n"] += 1
        if verdict == "regret":
            bucket["regret_kinds"][rk] = bucket["regret_kinds"].get(rk, 0) + 1
        if day == today:
            sym = str(r["symbol"] or _symbol_from_pos(r["position_id"]) or "—").upper()
            sb = by_symbol_today.setdefault(
                sym, {"count": 0, "good": 0, "regret": 0, "unevaluable": 0, "net_r_sum": 0.0, "net_r_n": 0})
            sb["count"] += 1
            sb[verdict if verdict in ("good", "regret", "unevaluable") else "unevaluable"] += 1
            if nr is not None:
                sb["net_r_sum"] += nr
                sb["net_r_n"] += 1
            if verdict == "regret":
                try:
                    payload = json.loads(r["payload_json"])
                except (json.JSONDecodeError, TypeError):
                    payload = {}
                regret_items_today.append({
                    "symbol": sym,
                    "regret_kind": rk,
                    "regret_label": _REGRET_KIND_LABEL.get(rk, rk),
                    "realized_net_r": nr,
                    "markout_final_r": _finite_or_none(r["markout_final_r"]),
                    "reason": payload.get("reason") if isinstance(payload, dict) else None,
                    "closed_at": r["closed_at"],
                })

    def _round_day(d: dict[str, Any]) -> dict[str, Any]:
        out = dict(d)
        out["net_r_sum"] = round(d["net_r_sum"], 4) if d["net_r_n"] else None
        return out

    recent = [{"date": day, **_round_day(per_day[day])} for day in sorted(per_day, reverse=True)]
    today_detail = _round_day(per_day.get(today, _blank_day()))
    today_detail["by_symbol"] = {
        s: {**{k: v for k, v in b.items() if k != "net_r_n"},
            "net_r_sum": round(b["net_r_sum"], 4) if b["net_r_n"] else None}
        for s, b in sorted(by_symbol_today.items())
    }
    today_detail["regret_items"] = regret_items_today
    return {
        "available": True,
        "reason": None if per_day else f"최근 {recent_days}일 KST 내 청산 복기 기록 없음(체결 대기).",
        "kst_day": today,
        "today": today_detail,
        "recent_days": recent,
    }


def _daily_review_entries(
    runtime_db_path: Path, now_utc: datetime, recent_days: int = _DAILY_REVIEW_RECENT_DAYS,
) -> dict[str, Any]:
    """그날(KST) 진입 성사 — runtime.sqlite3 ``shadow_account_fills`` action='entry' 를 일로 버킷(ro·fail-soft)."""
    empty: dict[str, Any] = {"available": False, "reason": None,
                             "today": {"count": 0, "symbols": {}}, "recent_days": []}
    if not Path(runtime_db_path).exists():
        empty["reason"] = "runtime.sqlite3 미생성 — 진입 체결 대기."
        return empty
    uri = f"{Path(runtime_db_path).resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_V3_CONNECT_TIMEOUT)
    except sqlite3.Error as exc:
        empty["reason"] = f"runtime.sqlite3 열기 실패(fail-soft): {exc}"
        return empty
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT position_id, observed_at FROM shadow_account_fills WHERE action = 'entry' "
            f"ORDER BY observed_at DESC LIMIT {_DAILY_REVIEW_ROW_CAP}"
        ).fetchall()
    except sqlite3.Error as exc:
        empty["reason"] = f"shadow_account_fills 읽기 실패(fail-soft): {exc}"
        return empty
    finally:
        conn.close()

    today = now_utc.astimezone(_KST).date().isoformat()
    keep_from = (now_utc - timedelta(days=recent_days)).astimezone(_KST).date().isoformat()
    per_day: dict[str, int] = {}
    symbols_today: dict[str, int] = {}
    for r in rows:
        day = _kst_day_of(r["observed_at"])
        if day is None or day < keep_from:
            continue
        per_day[day] = per_day.get(day, 0) + 1
        if day == today:
            sym = str(_symbol_from_pos(r["position_id"]) or "—").upper()
            symbols_today[sym] = symbols_today.get(sym, 0) + 1
    recent = [{"date": d, "count": per_day[d]} for d in sorted(per_day, reverse=True)]
    return {
        "available": True,
        "reason": None if per_day else f"최근 {recent_days}일 KST 내 진입 체결 없음.",
        "kst_day": today,
        "today": {"count": per_day.get(today, 0), "symbols": dict(sorted(symbols_today.items()))},
        "recent_days": recent,
    }


def _daily_funnel_from_store(db_path: Path, now: datetime) -> dict[str, Any]:
    """놓친-진입 사유 — scan_dispositions.sqlite3(durable 분모 원장)의 **KST 오늘 슬라이스**.

    2026-08-04 durable 전환(구 v3_runtime.log 파싱 대체): 로그는 줄 타임스탬프가 없어 '오늘'로
    자를 수 없었다(최근 scan 1회 스냅샷이 한계). 원장은 run(스팬) 압축 append-only 라 오늘 창과
    겹치는 run 에서 **셀(symbol×전략×side)별 최신 상태**를 집계한다 — 단위가 '지금 그 사유에 서
    있는 자리 수'라 scan 반복 횟수로 부풀지 않고, 재시작·다중 부팅에도 일 슬라이스가 유지된다.

    U14 추가(``structure_conflict``): 위 ``reject_top`` 은 사유를 **전 심볼 합계**로만 세므로,
    "왜 이 심볼에서 저 무기가 안 들어갔나"를 화면에서 물을 수가 없었다. 같은 GROUP BY 결과를
    한 번 더 훑어 U12 구조 게이트 사유만 **심볼 × 무기 × 방향** 행으로 남긴다 — 새 질의도 새
    원장도 추가하지 않는다(이미 읽은 행의 다른 절단면).
    """
    out: dict[str, Any] = {
        "available": False, "reason": None,
        "scope_note": "durable 원장 KST 오늘 슬라이스 — 단위는 scan 횟수가 아니라 셀(심볼×전략×방향) 수.",
        "universe": [], "abstain_top": [], "reject_top": [], "abstain_total": None,
        "cells_today": 0, "source": "scan_dispositions.sqlite3 (KST 오늘)",
        "structure_conflict": {
            "available": False, "reason": None, "codes": [], "cells": [],
            "cells_total": 0, "cells_truncated": 0,
        },
    }
    if not Path(db_path).exists():
        out["reason"] = f"분모 원장 없음: {Path(db_path).name}"
        out["structure_conflict"]["reason"] = out["reason"]
        return out
    day_start = now.astimezone(_KST).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            # bare ``last_event_time`` 은 SQLite 의 문서화된 규칙대로 ``MAX(seq)`` 를 만든 그 행에서
            # 온다 — 즉 이 셀의 **최신** 상태가 언제 찍혔는지다(집계 부작용이 아니라 계약).
            rows = con.execute(
                """
                SELECT symbol, strategy_id, side, disposition, reason, MAX(seq), last_event_time
                FROM scan_dispositions
                WHERE last_event_time >= ? AND first_event_time <= ?
                GROUP BY symbol, strategy_id, side
                """,
                (day_start.timestamp(), now.timestamp()),
            ).fetchall()
        finally:
            con.close()
    except (sqlite3.Error, OSError) as exc:
        out["reason"] = f"분모 원장 읽기 실패: {exc}"
        out["structure_conflict"]["reason"] = out["reason"]
        return out
    if not rows:
        out["reason"] = "오늘(KST) 창과 겹치는 run 없음 — 봇이 오늘 스캔하지 않았습니다."
        out["structure_conflict"]["reason"] = out["reason"]
        return out

    universe: set[str] = set()
    abstain: dict[str, int] = {}
    rejects: dict[str, int] = {}
    conflict_cells: list[dict[str, Any]] = []
    conflict_codes: dict[str, int] = {}
    for symbol, strategy, side, disposition, reason, _seq, last_event_time in rows:
        universe.add(str(symbol).upper())
        code = str(reason or "")
        if disposition == "abstain":
            abstain[code] = abstain.get(code, 0) + 1
        elif disposition in ("defer", "reject", "error"):
            key = code if disposition == "reject" else f"{disposition}:{code}"
            rejects[key] = rejects.get(key, 0) + 1
        if code.startswith(_STRUCTURE_CONFLICT_PREFIX):
            conflict_codes[code] = conflict_codes.get(code, 0) + 1
            conflict_cells.append({
                "symbol": str(symbol).upper(),
                "strategy_id": str(strategy or "unattributed"),
                "side": str(side or ""),
                "disposition": str(disposition or ""),
                "reason": code,
                "label": _FUNNEL_REASON_LABEL.get(code, code),
                "last_event_time": last_event_time,
            })

    def _card(code: str, n: int) -> dict[str, Any]:
        # 라벨은 원문 코드 우선, 없으면 disposition 접두(``defer:``/``error:``)를 벗겨 한 번 더
        # 찾는다 — 원장 키는 보존하되 아는 코드에는 설명을 붙인다(기존 규율 그대로).
        label = _FUNNEL_REASON_LABEL.get(code)
        if label is None and ":" in code:
            label = _FUNNEL_REASON_LABEL.get(code.split(":", 1)[1])
        return {"reason": code, "label": label or code, "count": n}

    conflict_cells.sort(
        key=lambda cell: (
            -(cell["last_event_time"] if isinstance(cell["last_event_time"], (int, float)) else 0.0),
            cell["symbol"], cell["strategy_id"], cell["side"],
        )
    )
    out["structure_conflict"] = {
        "available": True,
        # 0 건은 "못 읽었다"가 아니라 **읽었고 0 이었다** — 사유로 그렇게 말한다(숨김 금지).
        "reason": (
            None if conflict_cells
            else "오늘(KST) 구조 충돌로 미성사된 셀 없음 — 게이트가 오늘은 아무 후보도 걸지 않았습니다."
        ),
        "codes": [
            _card(c, n) for c, n in sorted(conflict_codes.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "cells": conflict_cells[:_STRUCTURE_CONFLICT_MAX_CELLS],
        "cells_total": len(conflict_cells),
        "cells_truncated": max(0, len(conflict_cells) - _STRUCTURE_CONFLICT_MAX_CELLS),
        "source": "scan_dispositions.sqlite3 (KST 오늘) · 사유 SSOT = scenario/structure_location.py",
    }

    out.update({
        "available": True,
        "reason": None,
        "universe": sorted(universe),
        "cells_today": len(rows),
        "abstain_total": sum(abstain.values()),
        "abstain_top": [_card(c, n) for c, n in sorted(abstain.items(), key=lambda kv: -kv[1])[:_DAILY_FUNNEL_TOP]],
        "reject_top": [_card(c, n) for c, n in sorted(rejects.items(), key=lambda kv: -kv[1])[:_DAILY_FUNNEL_TOP]],
    })
    return out


def _daily_repeat_patterns(
    graded_today: dict[str, Any] | None, funnel: dict[str, Any],
) -> list[dict[str, Any]]:
    """반복 패턴 — 봇 데이터가 말하는 것만(regret_kind 반복 + 최다 abstain 사유). 임의 훈수 0.

    count>=2 = '반복'(보완 신호), count==1 = '관측'. 각 항목은 source 를 들고 다닌다(거울 도리).
    """
    out: list[dict[str, Any]] = []
    kinds = (graded_today or {}).get("regret_kinds") or {}
    for rk, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
        out.append({
            "kind": "regret_habit",
            "code": rk,
            "label": _REGRET_KIND_LABEL.get(rk, rk),
            "count": n,
            "repeat": n >= 2,
            "detail": f"오늘 아쉬운 청산 '{_REGRET_KIND_LABEL.get(rk, rk)}' {n}건"
                      + ("  — 반복(보완 신호)" if n >= 2 else "  — 관측"),
            "source": "learning.sqlite3 exit_reviews (closed_at=오늘 KST)",
        })
    if funnel.get("available") and funnel.get("abstain_top"):
        top = funnel["abstain_top"][0]
        out.append({
            "kind": "abstain_reason",
            "code": top["reason"],
            "label": top["label"],
            "count": top["count"],
            "repeat": True,
            "detail": f"진입 미성사 최다 사유 = '{top['label']}' ({top['count']}셀 — KST 오늘)",
            "source": funnel.get("source") or "scan_dispositions.sqlite3 (KST 오늘)",
        })
    return out


class CryptoReader:
    """Reads the crypto export JSON; offline fallback on any failure."""

    def __init__(self, state_path: str | Path) -> None:
        self._path = Path(state_path)
        self._data_dir = _data_dir_from_state_path(self._path)

    def state(self) -> dict[str, Any]:
        """Full crypto snapshot with the Ollama 복기 store injected into ``analysis``.

        SSOT 주입 지점: ``/api/crypto`` 번들(자연 갱신 tickRefresh 소비)과 ``/api/crypto/analysis``
        (standalone) 둘 다 이 한 곳을 통과하므로 두 소비자가 동일한 reviews 를 본다(소비자 이원화 방지,
        [[feedback_wiring_to_consumer_and_live_over_review]] §1). 표시 전용·재판정 0.
        """
        out = self._state_snapshot()
        analysis_sub = out.get("analysis")
        merged = dict(analysis_sub if isinstance(analysis_sub, dict) else _offline_analysis())
        merged["reviews"] = _read_ollama_reviews()
        # ② AI Native 관리 섀도우(휴면 봇 LLM 대신 프로세스-밖 관측자) — reviews 와 동일 SSOT 주입.
        merged["ai"] = _read_ollama_manage_shadow()
        out["analysis"] = merged
        return out

    def _state_snapshot(self) -> dict[str, Any]:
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

    def hyperliquid_cohort(self) -> dict[str, Any]:
        """Public whale/proven-trader consensus; display-only and fail-soft."""
        return _read_hyperliquid_cohort()

    def macro_history(self) -> dict[str, Any]:
        """Full monthly reference history, separate from real-time macro releases."""
        return _read_macro_history()

    def hyperliquid_history(self, asset: str | None = None,
                            limit: int | None = None) -> dict[str, Any]:
        """Read-only historical public-wallet notionals and cohort coverage.

        ``asset``/``limit`` 없이 부르면 종전과 같은 전량이다(기존 소비자 계약 불변).
        """
        return _read_hyperliquid_history(asset=asset, limit=limit)

    def briefing_observations(self) -> dict[str, Any]:
        """Macro/public facts at one cutoff; display-only, PIT, and fail-soft."""
        return _read_briefing_observations()

    def analysis(self) -> dict[str, Any]:
        # reviews 는 state() 가 analysis 서브트리에 이미 단일 주입(위 SSOT 주석) — 그대로 반환.
        st = self.state()
        analysis = st.get("analysis")
        return dict(analysis) if isinstance(analysis, dict) else _offline_analysis()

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
        reason = err or (
            None if decisions else "V3 저널 대기 — 관리 판정 기록 없음(보유 포지션 tick 대기)."
        )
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

    def v3_admin(self) -> dict[str, Any]:
        """관리자 패널 — 프로세스 생존 · 레인 하트비트 · kill · **재발 감사** · 구현 상태.

        (대표님 2026-07-21 요청 "관리자 패널 느낌"의 데이터면.) 전부 read-only 이고, 이 화면에는
        제어 동작이 없다 — 프로세스 조작은 ``scripts/ops/crypto_ctl.py`` 소관이다.

        재발 감사의 존재 이유: *"고쳤다는 주장을 검증할 수단이 없다"*. 각 항목은 **판정 기준
        문장**을 함께 들고 다니며(무엇을 세는지·임계·소스), 기준을 못 적용하면 "정상"이 아니라
        "미확인"으로 남는다. 어떤 섹션이 실패해도 나머지는 살아서 온다(구획별 fail-soft).
        """
        runtime_db = _v3_runtime_db_path()
        learning_db = _v3_learning_db_path()
        obs_db = _v3_observations_db_path()
        log_path = _log_path("runtime")

        checks = [_audit_dust_fills(runtime_db)]
        checks.extend(_audit_log_signals(log_path))
        checks.append(_audit_kill_latch(runtime_db))
        counts = {"재발": 0, "정상": 0, "주의": 0, "미확인": 0}
        for c in checks:
            counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1

        open_positions: int | None = None
        if runtime_db.exists():
            try:
                conn = _connect_ro(runtime_db)
            except sqlite3.Error:
                conn = None
            if conn is not None:
                try:
                    open_positions = conn.execute(
                        "SELECT COUNT(*) FROM shadow_account_positions"
                    ).fetchone()[0]
                except sqlite3.Error:
                    open_positions = None
                finally:
                    conn.close()

        kill = self.v3_status()["kill"]
        return {
            "as_of": datetime.now(timezone.utc).isoformat(),
            "processes": _process_probe(runtime_db),
            "liveness": _read_v3_liveness(runtime_db, learning_db, obs_db),
            "kill": kill,
            "open_positions": open_positions,
            "recurrence": {
                "checks": checks,
                "summary": counts,
                "verdict": "재발 있음" if counts.get("재발") else (
                    "미확인 포함" if counts.get("미확인") else "전 항목 정상"
                ),
                "note": "각 항목의 '판정 기준'이 무엇을 세는지를 그대로 적습니다(블랙박스 금지).",
            },
            "implementation": _implementation_status(runtime_db, obs_db, learning_db),
            "log_files": {
                k: str(_log_path(k)) for k in _LOG_FILES
            },
        }

    def logs(
        self, name: str = "runtime", lines: int = _LOG_TAIL_DEFAULT_LINES,
        level: str | None = None, query: str | None = None,
    ) -> dict[str, Any]:
        """로그 tail — 파일 끝 창만 읽어 마스킹 후 반환(읽기 전용 · 응답시간 일정)."""
        return _read_log_tail(_log_path(name), lines, level, query)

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
                "growth": {}, "mtm": {}, "summary": {}, "curve_meta": empty_meta,
                "db_path": str(path),
            }
        ok, data, err = _read_v3_account(path, limit)
        if not ok:
            return {
                "available": False,
                "reason": f"V3 effect store 읽기 실패(fail-soft): {err}",
                "account": {}, "open_positions": [], "exits": [], "daily": [],
                "growth": {}, "mtm": {}, "summary": {}, "curve_meta": empty_meta,
                "db_path": str(path),
            }
        reason = None
        if not data["open_positions"] and not data["exits"]:
            reason = "V3 매매 기록 없음 — 진입/청산 체결 대기."
        out: dict[str, Any] = {"available": True, "reason": reason, "db_path": str(path)}
        out.update(data)
        return out

    def trade_journal(self, *, limit: int = 50, as_of: datetime | None = None) -> dict[str, Any]:
        """Position-grouped immutable fill history; partial exits remain open."""
        from dashboard.trade_journal import trade_journal
        return trade_journal(_v3_runtime_db_path(), learning_path=_v3_learning_db_path(),
                             limit=limit, as_of=as_of)

    def trade_journal_page(self, *, page: int = 0, page_size: int = 10,
                           as_of: datetime | None = None) -> dict[str, Any]:
        """Closed trades only; reuse returned as_of for stable previous/next pages."""
        from dashboard.trade_journal import trade_journal_page
        return trade_journal_page(_v3_runtime_db_path(), learning_path=_v3_learning_db_path(),
                                  page=page, page_size=page_size, as_of=as_of)

    def position_journal(self, position_id: str, *, as_of: datetime | None = None) -> dict[str, Any]:
        """Original entry, causal execution/management events and separate review."""
        from dashboard.trade_journal import position_journal
        return position_journal(_v3_runtime_db_path(), _v3_learning_db_path(),
                                _v3_risk_decisions_db_path(), position_id, as_of=as_of)

    def risk_decisions_summary(self, recent_limit: int = 12) -> dict[str, Any]:
        """06 리스크 판정(risk_decisions.sqlite3) 표면화 — 사이징 인과의 거울(표시 전용).

        2026-08-04 미표시 이월 해소: 진입/ADD 레인의 allowed/deny 와 그 사유·사이징 산출
        (quantity·risk_cash·notional·leverage)을 KST 오늘 집계 + 최근 N 건으로 인용한다.
        재판정 0 — 저장된 verdict 의 인용+산술뿐이다.
        """
        out: dict[str, Any] = {
            "available": False, "reason": None, "kst_day": None,
            "today": {}, "deny_reasons_top": [], "recent": [],
            # 전 기간 census — '오늘' 슬라이스만 보면 하루 0건인 날 06 이 통째로 안 보인다
            # (2026-09-03: 오늘 판정 0건인데 원장에는 121건이 쌓여 있었다). 두 창을 나란히 낸다.
            "all_time": {}, "deny_reasons_top_all_time": [], "first_decision_at": None,
            "last_decision_at": None,
            "source": "risk_decisions.sqlite3",
        }
        db = _v3_risk_decisions_db_path()
        if not db.exists():
            out["reason"] = "risk_decisions.sqlite3 없음 — 06 판정이 아직 기록되지 않았습니다."
            return out
        now = datetime.now(timezone.utc)
        day_start = now.astimezone(_KST).replace(hour=0, minute=0, second=0, microsecond=0)
        out["kst_day"] = day_start.date().isoformat()
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
            try:
                today_rows = con.execute(
                    "SELECT lane, verdict, COUNT(*) FROM risk_decisions "
                    "WHERE evaluated_at >= ? GROUP BY lane, verdict",
                    (day_start.timestamp(),),
                ).fetchall()
                reason_rows = con.execute(
                    "SELECT reasons_json, COUNT(*) FROM risk_decisions "
                    "WHERE evaluated_at >= ? AND verdict = 'deny' GROUP BY reasons_json "
                    "ORDER BY COUNT(*) DESC LIMIT 12",
                    (day_start.timestamp(),),
                ).fetchall()
                all_rows = con.execute(
                    "SELECT lane, verdict, COUNT(*) FROM risk_decisions GROUP BY lane, verdict"
                ).fetchall()
                all_reason_rows = con.execute(
                    "SELECT reasons_json, COUNT(*) FROM risk_decisions "
                    "WHERE verdict = 'deny' GROUP BY reasons_json "
                    "ORDER BY COUNT(*) DESC LIMIT 40"
                ).fetchall()
                span_row = con.execute(
                    "SELECT MIN(evaluated_at), MAX(evaluated_at) FROM risk_decisions"
                ).fetchone()
                recent = con.execute(
                    "SELECT lane, verdict, symbol, strategy_id, evaluated_at, reasons_json, "
                    "sizing_outcome, quantity, notional, risk_cash, leverage, bindings_json "
                    "FROM risk_decisions ORDER BY seq DESC LIMIT ?",
                    (int(recent_limit),),
                ).fetchall()
            finally:
                con.close()
        except (sqlite3.Error, OSError) as exc:
            out["reason"] = f"risk_decisions 읽기 실패: {exc}"
            return out

        def _lane_counts(rows) -> dict[str, int]:
            return {f"{lane}_{verdict}": int(n) for lane, verdict, n in rows}

        # deny 사유는 reasons_json(정렬된 JSON 배열)을 코드 단위로 풀어 합산한다.
        def _reason_counts(rows) -> dict[str, int]:
            counts: dict[str, int] = {}
            for rj, n in rows:
                try:
                    codes = json.loads(rj) if rj else []
                except (TypeError, ValueError):
                    codes = []
                for code in codes:
                    counts[str(code)] = counts.get(str(code), 0) + int(n)
            return counts

        def _iso(ts) -> str | None:
            try:
                return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()
            except (TypeError, ValueError, OSError, OverflowError):
                return None

        today = _lane_counts(today_rows)
        all_time = _lane_counts(all_rows)
        reason_counts = _reason_counts(reason_rows)
        all_reason_counts = _reason_counts(all_reason_rows)
        out.update({
            "available": True,
            "today": today,
            "deny_reasons_top": sorted(reason_counts.items(), key=lambda kv: -kv[1])[:5],
            "all_time": all_time,
            "deny_reasons_top_all_time": sorted(
                all_reason_counts.items(), key=lambda kv: -kv[1],
            )[:5],
            "first_decision_at": _iso(span_row[0]) if span_row else None,
            "last_decision_at": _iso(span_row[1]) if span_row else None,
            "recent": [
                {
                    "lane": lane, "verdict": verdict, "symbol": symbol, "strategy": strategy,
                    "ts": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
                    "reasons": (json.loads(rj) if rj else []),
                    "sizing_outcome": sizing_outcome,
                    "quantity": qty, "notional": notional,
                    "risk_cash": risk_cash, "leverage": leverage,
                    # 어떤 예산이 사이즈를 묶었는지(승인 행의 인과) — 리더가 컬럼을 읽고도
                    # 투영하지 않아 화면에 도달하지 못하던 축.
                    "bindings": _json_list(bindings_json),
                }
                for lane, verdict, symbol, strategy, ts, rj, sizing_outcome, qty, notional,
                risk_cash, leverage, bindings_json in recent
            ],
        })
        return out

    def daily_review(self) -> dict[str, Any]:
        """일일 종합 복기 — 그날(KST) 성적·놓친 것·반복 패턴을 봇 데이터로 집계(표시 전용).

        대표님 요구("매매 복기를 매일 종합 — 그날 뭐 걸렀는데 놓친 종목·타이밍까지 복기해 다음날 보완").
        전부 봇이 남긴 값의 **인용 + 산술**이다(재판정·훈수 0 — feedback_dashboard_mirror_of_bot). 이 패널은
        파라미터를 바꾸지 않는다(자동조정은 학습 루프 소관 — §3-N). 각 축은 독립 fail-soft 이다:

          * graded(성적)  = learning.sqlite3 exit_reviews closed_at 을 KST 일로 버킷(진짜 일 슬라이스).
          * entries(진입) = runtime.sqlite3 shadow_account_fills action='entry' 를 KST 일로 버킷.
          * missed(놓친것)= v3_runtime.log scan 라인 funnel(구 포맷 줄은 무시각 → '현재 실행 구간'
                            정직 표기) + 오늘 0진입 종목(universe − 오늘 진입 심볼, 일 슬라이스 가능).
        """
        now = datetime.now(timezone.utc)
        learning_db = _v3_learning_db_path()
        runtime_db = _v3_runtime_db_path()

        graded = _daily_review_graded(learning_db, now)
        entries = _daily_review_entries(runtime_db, now)
        funnel = _daily_funnel_from_store(_v3_scan_dispositions_db_path(), now)

        # 오늘 0진입 종목 = 스캔 유니버스 − 오늘 진입 심볼(일 슬라이스 가능한 유일한 '놓친 종목' 축).
        universe = list(funnel.get("universe") or [])
        entered_today = set((entries.get("today") or {}).get("symbols", {}).keys())
        zero_entry = [s for s in universe if s not in entered_today]
        missed = dict(funnel)
        missed["zero_entry_symbols"] = zero_entry
        missed["entered_symbols_today"] = sorted(entered_today)

        patterns = _daily_repeat_patterns(graded.get("today"), funnel)
        return {
            "as_of": now.isoformat(),
            "kst_day": now.astimezone(_KST).date().isoformat(),
            "graded": graded,
            "entries": entries,
            "missed": missed,
            "repeat_patterns": patterns,
            "note": "표시/집계 전용 — 봇 값 인용+산술(재판정 0). 파라미터 자동조정은 학습 루프 소관.",
        }


# ── U4 관측 kinetics 읽기 모델 (observation_snapshots.kinetics_json 직독 · 표시 전용) ──────────
#
# 봇이 계산한 값을 **그대로 인용**한다 — 여기서 미분·정규화를 다시 하지 않는다(거울 규율). 데스크는
# 이 dict 를 숫자 그대로 렌더하고, 해석 문장은 화면/발표자 몫이다(그림 안에는 데이터와 데이터 이름만).


def kinetics_read_model(symbol: str, reader: Any = None, tf: str = "15m") -> dict[str, Any]:
    """심볼의 최신 kinetics 블록(시리즈 x 지평선) — 없으면 **사유**를 담아 돌려준다.

    반환 형상::

        {"schema": "desk_kinetics.v1", "available": bool, "reason": str|None,
         "symbol": ..., "tf": ..., "observed_at": epoch|None, "frame_id": ...,
         "timeframes": [...],                      # 봇이 실제로 측정한 TF 목록
         "horizon_seconds": [...], "z_window_seconds": int|None,
         "series": {name: {"level":…, "level_z":…, "unit":…, "basis":…,
                           "velocity": {"3600": …}, "velocity_z": {...},
                           "acceleration": {...}, "independent_samples": int,
                           "max_gap_seconds": …, "span_seconds": …,
                           "z_baseline_samples": int,
                           "velocity_baseline_samples": {"3600": int},
                           "insufficient_history": [...]}}}

    ``available=False`` 일 때도 ``reason`` 을 반드시 싣는다: 빈 패널을 정상처럼 보이게 하지 않는다
    (조용한 폴백 금지). ``tf`` 가 기록에 없으면 봇이 측정한 TF 중 하나로 떨어지지 않고, 어떤 TF 들이
    있는지 ``timeframes`` 로 알려준 뒤 사유를 남긴다 — 화면이 다른 TF 값을 이 TF 인 양 그리는 것이
    이 리더가 막아야 할 단 하나의 사고다.
    """
    empty: dict[str, Any] = {
        "schema": "desk_kinetics.v1", "available": False, "reason": None,
        "symbol": str(symbol or "").upper(), "tf": tf, "observed_at": None, "frame_id": None,
        "timeframes": [], "horizon_seconds": [], "z_window_seconds": None, "series": {},
    }
    db_path = _v3_obs_snapshots_db_path()
    if not db_path.exists():
        empty["reason"] = f"관찰 원장 없음({db_path.name}) — 관찰 데이터 축적 중(스캔 tick 대기)."
        return empty
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error as exc:
        empty["reason"] = f"관찰 원장 열기 실패: {exc}"
        return empty
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(observation_snapshots)")}
        if "kinetics_json" not in columns:
            empty["reason"] = "관찰 원장이 kinetics 열을 아직 갖고 있지 않음 — 봇 재기동 후 기록됨."
            return empty
        row = conn.execute(
            """
            SELECT observed_at, frame_id, kinetics_json
            FROM observation_snapshots
            WHERE symbol=? AND kinetics_json IS NOT NULL
            ORDER BY observed_at DESC, captured_at DESC, seq DESC LIMIT 1
            """,
            (empty["symbol"],),
        ).fetchone()
    except sqlite3.Error as exc:
        empty["reason"] = f"관찰 원장 조회 실패: {exc}"
        return empty
    finally:
        conn.close()
    if row is None:
        empty["reason"] = "이 심볼의 kinetics 기록 없음 — 봇이 아직 변화율을 남기지 않았음."
        return empty
    try:
        blocks = json.loads(row["kinetics_json"])
    except (ValueError, TypeError) as exc:
        empty["reason"] = f"kinetics 기록 해석 실패: {exc}"
        return empty
    if not isinstance(blocks, dict) or not blocks:
        empty["reason"] = "kinetics 기록이 비어 있음."
        return empty
    empty["observed_at"] = float(row["observed_at"])
    empty["frame_id"] = row["frame_id"]
    empty["timeframes"] = sorted(blocks)
    block = blocks.get(tf)
    if not isinstance(block, dict):
        empty["reason"] = (
            f"봇이 {tf} 지평선을 측정하지 않음 — 측정 TF: {', '.join(sorted(blocks)) or '없음'}."
        )
        return empty
    series: dict[str, Any] = {}
    for name, reading in sorted((block.get("readings") or {}).items()):
        if not isinstance(reading, dict):
            continue
        series[name] = {
            "level": reading.get("level"),
            "level_z": reading.get("level_z"),
            "unit": reading.get("unit"),
            "basis": reading.get("basis"),
            "velocity": reading.get("velocity") or {},
            "velocity_z": reading.get("velocity_z") or {},
            "acceleration": reading.get("acceleration") or {},
            "independent_samples": reading.get("independent_samples"),
            "max_gap_seconds": reading.get("max_gap_seconds"),
            "span_seconds": reading.get("span_seconds"),
            # 정규화가 실제로 몇 표본에 대고 선 것인지 — level 과 지평선별로 따로. 화면이 z 를
            # 보여주면서 이 수를 숨기면 "표본 30개짜리 z"와 "표본 300개짜리 z"가 같은 숫자로
            # 보인다(A3 #7). 값과 함께 항상 싣는다.
            "z_baseline_samples": reading.get("z_baseline_samples"),
            "velocity_baseline_samples": reading.get("velocity_baseline_samples") or {},
            "bars_available": reading.get("bars_available"),
            "bars_required": reading.get("bars_required"),
            "insufficient_history": list(reading.get("insufficient_history") or []),
        }
    return {
        "schema": "desk_kinetics.v1",
        "available": bool(series),
        "reason": None if series else "이 TF 의 kinetics 시리즈가 비어 있음.",
        "symbol": empty["symbol"],
        "tf": tf,
        "observed_at": empty["observed_at"],
        "frame_id": empty["frame_id"],
        "timeframes": empty["timeframes"],
        "horizon_seconds": list(block.get("horizon_seconds") or []),
        "z_window_seconds": block.get("z_window_seconds"),
        "formula_version": block.get("formula_version"),
        "series": series,
    }
