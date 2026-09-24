"""Telegram command desk — read-only status + operator kill-clear for V3.

V3 push alerts live in :mod:`auto_trade.storage.notify` (entry/exit/kill/worker/startup).
This module is the **inbound** half: long-poll ``getUpdates``, answer 대표님 commands from
the allowlisted ``TELEGRAM_CHAT_ID`` only, and reply with durable paper-shadow facts.

Safety contract:
  * **chat allowlist** — ignore every update whose ``chat.id`` is not the configured chat.
  * **no order path** — never sizes, never submits, never signs. Reads sqlite RO + kill store.
  * **kill-clear is the only mutation** — and only through existing
    :func:`auto_trade.storage.kill.clear_manual` / :func:`clear_metric_reason` (financial
    breaches remain non-clearable; metric clear is namespace-allowlisted).
  * **fail-soft** — network/parse errors never raise into the trading loop.
  * **inert without credentials** — same env keys as the notifier; no new feature toggle.
  * **background thread** — long-poll off the event loop; start/stop owned by AppWorkerGroup.
"""

from __future__ import annotations

import html
import json
import logging
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from auto_trade.storage.kill import (
    OPERATOR_CLEARABLE_METRIC_PREFIXES,
    AuthorityVersionStore,
    OperatorInboxWriteError,
    clear_manual,
    clear_metric_reason,
    snapshot_demands_flatten,
    trip_manual,
)
from auto_trade.storage.notify import Transport, send_telegram_message
from auto_trade.storage.telegram_ssl import telegram_urlopen

logger = logging.getLogger(__name__)

_KST = timezone(timedelta(hours=9))
_ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
_ENV_CHAT_ID = "TELEGRAM_CHAT_ID"
_TELEGRAM_API_BASE_URL = "https://api.telegram.org"
# ── long-poll vs graceful-shutdown budget (2026-09-06 root cause) ──────────────────────
# The desk thread blocks inside ``getUpdates`` for up to the long-poll hold (server side) and
# the HTTP timeout (client side). ``app/worker_group.AppWorkerGroup.stop`` hands the desk the
# REMAINDER of one bounded shutdown deadline (15s) and ``stop()`` raises when the thread is
# still alive — so a 25s hold / 35s HTTP timeout could NEVER unwind in time and every graceful
# restart ended in ``RuntimeCleanupError: telegram command desk did not stop`` (실측 09-05
# 23:51: stopping → failed in exactly 15.0s). Both timeouts are therefore DERIVED from the
# shutdown budget: the HTTP timeout ends before the budget, the hold ends before the HTTP timeout
# (Telegram: the HTTP timeout must exceed the long-poll hold or the client cuts a valid poll).
DEFAULT_SHUTDOWN_BUDGET_SECONDS = 15.0  # drift-locked to worker_group._SHUTDOWN_DEADLINE_SECONDS
_STOP_BUDGET_MARGIN_SECONDS = 3.0  # HTTP timeout ends this long before the shutdown budget
_POLL_HOLD_MARGIN_SECONDS = 4.0  # long-poll hold ends this long before the HTTP timeout
_MIN_POLL_TIMEOUT_SECONDS = 1.0
_MIN_REQUEST_TIMEOUT_SECONDS = 2.0


def poll_timeouts_for_shutdown_budget(shutdown_budget_seconds: float) -> Tuple[float, float]:
    """``(poll_timeout_seconds, request_timeout_seconds)`` that unwind inside one shutdown budget.

    ``budget=15`` → ``(8.0, 12.0)``: a poll in flight when ``request_stop()`` fires returns within
    12s (client timeout) and the thread observes the stop flag with 3s of the budget to spare.
    """
    budget = float(shutdown_budget_seconds)
    if not math.isfinite(budget) or budget <= 0.0:
        raise ValueError("shutdown_budget_seconds must be finite and positive")
    request_timeout = max(_MIN_REQUEST_TIMEOUT_SECONDS, budget - _STOP_BUDGET_MARGIN_SECONDS)
    poll_timeout = max(_MIN_POLL_TIMEOUT_SECONDS, request_timeout - _POLL_HOLD_MARGIN_SECONDS)
    # The floors keep poll < request by construction; what a tiny budget CAN break is the outer
    # contract — an HTTP timeout that does not end inside the budget re-creates the very failure
    # this derivation exists to remove, so refuse it loudly instead of shipping a desk that can
    # never stop in time.
    if request_timeout >= budget:
        raise ValueError(
            f"shutdown budget {budget:.1f}s is too small for a long-poll desk "
            f"(HTTP timeout floor {request_timeout:.1f}s must end before the budget)"
        )
    return poll_timeout, request_timeout


_DEFAULT_POLL_TIMEOUT_SECONDS, _DEFAULT_REQUEST_TIMEOUT_SECONDS = poll_timeouts_for_shutdown_budget(
    DEFAULT_SHUTDOWN_BUDGET_SECONDS
)
_OFFSET_FILENAME = "telegram_desk_offset.json"
_MAIN_DB = "runtime.sqlite3"
_OBS_DB = "observations.sqlite3"
_SNAP_DB = "observation_snapshots.sqlite3"
_NEWS_DB = "news_observations.sqlite3"
_MACRO_DB = "macro_observations.sqlite3"
_LEARN_DB = "learning.sqlite3"
_LOCK_FILE = "runtime.lock"

# V2 bot.py IMP-294 고정 버튼판 복원(2026-07-25) — 라벨 탭 → 명령 정규화.
# killoff/killall 은 fat-finger 방지로 버튼 제외(타이핑만). 🚨 KILL 만 안전방향 노출.
_OPS_KEYBOARD: dict = {
    "keyboard": [
        [{"text": "📊 상태"}, {"text": "📍 포지션"}, {"text": "🔎 시장"}],
        [{"text": "🧭 매크로"}, {"text": "📰 뉴스"}, {"text": "📈 오늘"}],
        [{"text": "🩺 진단"}, {"text": "❓ 도움말"}, {"text": "🚨 KILL"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "one_time_keyboard": False,
    "selective": False,
    "input_field_placeholder": "버튼을 누르거나 명령을 입력하세요",
}
_OPS_LABEL_MAP = {
    "📊 상태": "/status",
    "📍 포지션": "/positions",
    "🔎 시장": "/market",
    "🔎 스캔": "/market",  # V2 스캔 버튼 호환 → V3 시장 요약
    "🧭 매크로": "/macro",
    "🧭 바이어스": "/macro",  # V2 바이어스 호환
    "📰 뉴스": "/news",
    "📈 오늘": "/today",
    "📈 통계": "/today",  # V2 통계 호환 → 당일 요약
    "🤖 AI": "/diagnose",
    "🩺 진단": "/diagnose",
    "❓ 도움말": "/help",
    "🚨 KILL": "/kill",
}
_OPS_MENU_COMMANDS = [
    {"command": "status", "description": "봇 상태 + 잔고"},
    {"command": "positions", "description": "오픈 포지션 + 미실현"},
    {"command": "market", "description": "마크·레짐·펀딩"},
    {"command": "today", "description": "오늘(KST) 손익·체결"},
    {"command": "news", "description": "최근 뉴스"},
    {"command": "macro", "description": "지수·FRED·ETF"},
    {"command": "diagnose", "description": "상태+킬+관측 한 장"},
    {"command": "keyboard", "description": "하단 버튼판 다시 표시"},
    {"command": "help", "description": "전체 명령어"},
    {"command": "kill", "description": "수동 킬 발동(진입차단+탈출예약)"},
    {"command": "killoff", "description": "수동 킬 해제"},
    {"command": "killall", "description": "수동 킬(전 포지션 탈출 예약)"},
]

_HELP = """━━━━━━━━━━━━━━━━
<b>📱 도움말 · V3 관제</b>
paper-shadow · <i>조회 + 킬만</i> (주문 없음)
시각·「오늘」기준 = <b>한국시간(KST)</b>
━━━━━━━━━━━━━━━━

키보드 <b>하단 버튼</b>을 누르면 바로 실행됩니다.
버튼이 안 보이면 <code>/keyboard</code>

<b>🔘 자주 쓰는 버튼</b>
📊 상태 — 가동 여부 · 오늘 실현 · 미실현 · 오픈 수
📍 포지션 — 종목별 미실현 손익 + 합계
📈 오늘 — 한국 자정 이후 실현·체결 요약
🔎 시장 — 마크 · 레짐 · 펀딩
🧭 매크로 — 지수 · FRED · ETF
📰 뉴스 — 최근 헤드라인
🩺 진단 — 상태+킬 한 장
🚨 KILL — 수동 킬 ON (진입 차단 · 탈출 예약)

<b>⌨️ 입력 명령</b>
<code>/status</code> <code>/s</code> · 상태
<code>/positions</code> <code>/p</code> · 포지션
<code>/today</code> <code>/stats</code> · 오늘
<code>/market</code> <code>/scan</code> · 시장
<code>/macro</code> <code>/bias</code> · 매크로
<code>/news</code> · 뉴스
<code>/diagnose</code> <code>/diag</code> <code>/ai</code> · 진단
<code>/help</code> · 이 화면
<code>/keyboard</code> · 버튼판 다시 켜기

<b>🚨 킬 (오탭 방지 · 타이핑만)</b>
<code>/kill</code> · <code>/killall</code> — 수동 킬 ON
<code>/killoff</code> — 수동 킬 OFF
<code>/killclear metric reducer</code> — 운영 메트릭 킬 해제

━━━━━━━━━━━━━━━━
⚠️ 일손실 등 financial kill 은 텔레그램으로 못 풉니다
⚠️ 봇 종료는 원격 불가 · 서버 <code>./ctl bot stop</code>
━━━━━━━━━━━━━━━━
"""


def _now_kst() -> datetime:
    return datetime.now(tz=_KST)


_WEEKDAY_KO = ("월", "화", "수", "목", "금", "토", "일")


def _fmt_ts(value: object, *, with_year: bool = False) -> str:
    """Format any timestamp as Korea time (always labeled KST)."""
    stamp: Optional[datetime] = None
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        try:
            stamp = datetime.fromtimestamp(float(value), tz=_KST)
        except (OverflowError, OSError, ValueError):
            return str(value)
    else:
        text = str(value).strip()
        if not text:
            return "—"
        try:
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            stamp = stamp.astimezone(_KST)
        except ValueError:
            return text[:19]
    assert stamp is not None
    wd = _WEEKDAY_KO[stamp.weekday()]
    if with_year:
        return stamp.strftime(f"%Y-%m-%d({wd}) %H:%M KST")
    return stamp.strftime(f"%m-%d({wd}) %H:%M KST")


def _fmt_money(value: Optional[float], *, signed: bool = True) -> str:
    if value is None:
        return "—"
    if signed:
        return f"{value:+,.2f}"
    return f"{value:,.2f}"


def _kst_day_start(now: Optional[datetime] = None) -> datetime:
    stamp = now or _now_kst()
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=_KST)
    else:
        stamp = stamp.astimezone(_KST)
    return stamp.replace(hour=0, minute=0, second=0, microsecond=0)


def _unrealized_usdt(*, side: str, qty: float, entry: float, mark: Optional[float]) -> Optional[float]:
    """Paper notional P&amp;L in USDT (linear). Short: (entry-mark)*qty · Long: (mark-entry)*qty."""
    if mark is None or qty <= 0 or entry <= 0:
        return None
    if side.lower() == "short":
        return (entry - mark) * qty
    return (mark - entry) * qty


def _esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def _ro(path: Path) -> Optional[sqlite3.Connection]:
    if not path.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _process_alive(lock_path: Path) -> Tuple[Optional[bool], Optional[int], str]:
    if not lock_path.is_file():
        return None, None, "lock 없음"
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
        pid = int(raw.split()[0])
    except (OSError, ValueError, IndexError):
        return None, None, "lock 파싱 실패"
    if os.name == "nt":
        # import 는 try 밖에서 판정한다: try 안에 두면 ImportError 가 except 절의 ``psutil``
        # 이름 평가에서 UnboundLocalError 로 둔갑해(미설치 기기 실측) 상태 조회 전체가 죽는다 —
        # 진단 계측은 강등하지 크래시하지 않는다.
        try:
            import psutil
        except ImportError:
            return None, pid, "PID 확인 실패(psutil 미설치)"
        try:
            process = psutil.Process(pid)
            alive = process.is_running() and process.status() != psutil.STATUS_ZOMBIE
            return alive, pid, "생존" if alive else "죽은 PID"
        except psutil.NoSuchProcess:
            return False, pid, "죽은 PID"
        except psutil.AccessDenied:
            return True, pid, "생존(권한상 확인 제한)"
        except (OSError, ValueError):
            return None, pid, "PID 확인 실패"
    try:
        os.kill(pid, 0)
        return True, pid, "생존"
    except ProcessLookupError:
        return False, pid, "죽은 PID"
    except PermissionError:
        return True, pid, "생존(권한상 확인 제한)"


@dataclass(frozen=True)
class DeskPaths:
    data_dir: Path

    @property
    def runtime_db(self) -> Path:
        return self.data_dir / _MAIN_DB

    @property
    def observations_db(self) -> Path:
        return self.data_dir / _OBS_DB

    @property
    def snapshots_db(self) -> Path:
        return self.data_dir / _SNAP_DB

    @property
    def news_db(self) -> Path:
        return self.data_dir / _NEWS_DB

    @property
    def macro_db(self) -> Path:
        return self.data_dir / _MACRO_DB

    @property
    def learning_db(self) -> Path:
        return self.data_dir / _LEARN_DB

    @property
    def lock_path(self) -> Path:
        return self.data_dir / _LOCK_FILE

    @property
    def offset_path(self) -> Path:
        return self.data_dir / _OFFSET_FILENAME


class RuntimeStatusFormatter:
    """Pure read-only formatters over the V3 data dir (no auto_trade runtime import cycles)."""

    def __init__(self, paths: DeskPaths, *, symbols: Sequence[str] = ()) -> None:
        self._paths = paths
        self._symbols = tuple(symbols)

    def help(self) -> str:
        return _HELP

    def status(self, authority: Optional[AuthorityVersionStore] = None) -> str:
        now = _now_kst()
        alive, pid, alive_note = _process_alive(self._paths.lock_path)
        kill_line = self._kill_line(authority)
        open_n = self._open_count()
        today_realized = self._today_realized_usdt()
        upnl_total, _ = self._unrealized_book()
        state = self._account_state()
        fresh = self._freshness_line()

        if alive is True:
            bot = (
                f"✅ <b>봇 정상 가동 중</b>\n"
                f"   프로세스 PID <code>{pid}</code> · paper-shadow 루프가 돌고 있습니다."
            )
        elif alive is False:
            bot = (
                f"⛔ <b>봇이 꺼져 있습니다</b>\n"
                f"   마지막 lock PID <code>{pid}</code> 은 죽었습니다. "
                f"서버에서 <code>./ctl bot start</code> 가 필요합니다."
            )
        else:
            bot = f"⚠️ <b>봇 상태 미확인</b> ({_esc(alive_note)})"

        # Plain-language money summary
        if today_realized is None:
            day_line = "오늘 실현손익: <b>미확인</b> (체결 원장 없음)"
        else:
            tone = "이익" if today_realized > 0 else ("손실" if today_realized < 0 else "보합")
            day_line = (
                f"오늘 실현손익 (한국시간 자정~지금): "
                f"<b>{_esc(_fmt_money(today_realized))} USDT</b> · {tone}\n"
                f"   ※ 부분/전량 청산·보호청산의 net 합 · 미실현은 별도"
            )

        if upnl_total is None:
            u_line = "미실현 손익: <b>미확인</b> (마크 없음)"
        else:
            u_tone = "플러스" if upnl_total > 0 else ("마이너스" if upnl_total < 0 else "보합")
            u_line = (
                f"미실현 손익 (열린 포지션 합): "
                f"<b>{_esc(_fmt_money(upnl_total))} USDT</b> · {u_tone}"
            )

        eq_line = ""
        if state is not None:
            last_eq = float(state["last_equity"])
            day_start_eq = float(state["daily_start_equity"])
            seed = float(state["seed_equity"])
            day_eq_delta = last_eq - day_start_eq
            eq_line = (
                f"\n💰 <b>계좌 스냅샷</b> (섀도우)\n"
                f"   현재 equity <b>{_esc(_fmt_money(last_eq, signed=False))} USDT</b>\n"
                f"   시드 {_esc(_fmt_money(seed, signed=False))} · "
                f"오늘 시작 equity {_esc(_fmt_money(day_start_eq, signed=False))}\n"
                f"   오늘 equity 변화 <b>{_esc(_fmt_money(day_eq_delta))} USDT</b>\n"
                f"   (실현+미실현+수수료 반영된 장부 잔액 변화)"
            )

        open_line = (
            f"📍 열린 포지션 <b>{open_n if open_n is not None else '미확인'}</b>개"
            + (" · 상세는 하단 <b>📍 포지션</b>" if open_n else "")
        )

        return (
            f"━━━━━━━━━━━━━━━━\n"
            f"<b>📊 봇 상태</b>\n"
            f"{_esc(_fmt_ts(now, with_year=True))}\n"
            f"<i>모든 시각·「오늘」기준 = 한국시간(KST)</i>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"{bot}\n\n"
            f"{kill_line}\n\n"
            f"{open_line}\n"
            f"{day_line}\n"
            f"{u_line}"
            f"{eq_line}\n"
            f"{fresh}"
            f"━━━━━━━━━━━━━━━━\n"
            f"버튼: 📍포지션 · 📈오늘 · 🔎시장"
        )

    def positions(self) -> str:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return "포지션: runtime.sqlite3 없음/불가"
        try:
            rows = con.execute(
                "SELECT position_id, symbol, side, quantity, average_entry_price, "
                "peak_favorable_price, position_version FROM shadow_account_positions "
                "ORDER BY symbol"
            ).fetchall()
        except sqlite3.Error as exc:
            return f"포지션 읽기 실패: {_esc(exc)}"
        finally:
            con.close()
        if not rows:
            return (
                "━━━━━━━━━━━━━━━━\n"
                f"<b>📍 열린 포지션</b>\n"
                f"{_esc(_fmt_ts(_now_kst(), with_year=True))}\n"
                "━━━━━━━━━━━━━━━━\n"
                "지금은 들고 있는 포지션이 없습니다.\n"
                "신규 진입이 나오면 여기에 나타납니다.\n"
                "━━━━━━━━━━━━━━━━"
            )
        marks = self._latest_marks()
        lines = [
            "━━━━━━━━━━━━━━━━",
            f"<b>📍 열린 포지션</b> · {len(rows)}개",
            f"{_esc(_fmt_ts(_now_kst(), with_year=True))}",
            "<i>미실현 = (현재가−평단)×수량 · 숏은 반대 부호 · 한국시간</i>",
            "━━━━━━━━━━━━━━━━",
        ]
        total_upnl = 0.0
        total_ok = True
        for row in rows:
            symbol = str(row["symbol"])
            side = str(row["side"])
            qty = float(row["quantity"])
            entry = float(row["average_entry_price"])
            peak = row["peak_favorable_price"]
            mark = marks.get(symbol)
            upnl = _unrealized_usdt(side=side, qty=qty, entry=entry, mark=mark)
            pct = None
            if mark is not None and entry > 0:
                if side.lower() == "short":
                    pct = (entry - mark) / entry * 100.0
                else:
                    pct = (mark - entry) / entry * 100.0
            risk = self._entry_risk_cash(str(row["position_id"]))
            r_mult = (upnl / risk) if (upnl is not None and risk and risk > 0) else None
            age = self._position_age(str(row["position_id"]))
            mark_s = f"{mark:.6g}" if mark is not None else "—"
            peak_s = f"{float(peak):.6g}" if peak is not None else "—"
            side_icon = "🔴 SHORT" if side.lower() == "short" else "🟢 LONG"
            if upnl is None:
                total_ok = False
                pnl_line = "미실현 <b>계산 불가</b> (마크 없음)"
            else:
                total_upnl += upnl
                face = "이익 중" if upnl > 0 else ("손실 중" if upnl < 0 else "본전")
                r_s = f" · 약 {_esc(_fmt_money(r_mult))}R" if r_mult is not None else ""
                pct_s = f" ({pct:+.2f}%)" if pct is not None else ""
                pnl_line = (
                    f"미실현 <b>{_esc(_fmt_money(upnl))} USDT</b>{pct_s}{r_s} · {face}"
                )
            lines.append(
                f"{side_icon} <b>{_esc(symbol)}</b>\n"
                f"   수량 <code>{qty:.6g}</code> · 보유 {_esc(age)}\n"
                f"   평단 <code>{entry:.6g}</code> → 현재 <code>{_esc(mark_s)}</code>\n"
                f"   {pnl_line}\n"
                f"   유리 고점/저점 peak <code>{_esc(peak_s)}</code>"
            )
        lines.append("────────")
        if total_ok:
            t_face = "전체 플러스" if total_upnl > 0 else ("전체 마이너스" if total_upnl < 0 else "보합")
            lines.append(
                f"Σ 미실현 합계 <b>{_esc(_fmt_money(total_upnl))} USDT</b> · {t_face}"
            )
        else:
            lines.append("Σ 미실현 합계: 일부 심볼 마크 없어 미확정")
        lines.append("━━━━━━━━━━━━━━━━")
        lines.append("실현 손익·오늘 요약은 📈 <b>오늘</b> 버튼")
        return "\n".join(lines)

    def today(self) -> str:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return "오늘 요약: runtime.sqlite3 없음"
        now = _now_kst()
        day_start = _kst_day_start(now)
        day_start_utc = day_start.astimezone(timezone.utc).isoformat()
        try:
            state = con.execute(
                "SELECT * FROM shadow_account_state WHERE singleton_id=1"
            ).fetchone()
            fills = con.execute(
                "SELECT action, position_id, quantity, price, net_pnl, net_r, observed_at "
                "FROM shadow_account_fills WHERE observed_at >= ? ORDER BY observed_at",
                (day_start_utc,),
            ).fetchall()
        except sqlite3.Error as exc:
            con.close()
            return f"오늘 요약 실패: {_esc(exc)}"
        con.close()

        realized = self._today_realized_usdt()
        upnl_total, open_n = self._unrealized_book()
        lines = [
            "━━━━━━━━━━━━━━━━",
            "<b>📈 오늘 요약</b>",
            f"{_esc(_fmt_ts(now, with_year=True))}",
            f"<i>「오늘」= 한국시간 자정({_esc(day_start.strftime('%m-%d %H:%M'))} KST) 이후</i>",
            "━━━━━━━━━━━━━━━━",
        ]
        if realized is None:
            lines.append("오늘 실현손익: <b>미확인</b>")
        else:
            face = "흑자 구간" if realized > 0 else ("적자 구간" if realized < 0 else "손익 없음")
            lines.append(
                f"💵 오늘 <b>실현</b> 손익: <b>{_esc(_fmt_money(realized))} USDT</b>\n"
                f"   {face} · 청산/부분청산 net 합"
            )
        if upnl_total is None:
            lines.append(f"📊 미실현 (열린 {open_n or 0}개): 미확인")
        else:
            lines.append(
                f"📊 미실현 (열린 {open_n or 0}개): "
                f"<b>{_esc(_fmt_money(upnl_total))} USDT</b>"
            )
        if realized is not None and upnl_total is not None:
            comb = realized + upnl_total
            lines.append(
                f"합산 감각(실현+미실현): <b>{_esc(_fmt_money(comb))} USDT</b>\n"
                f"   ※ 수수료·펀딩·마크 오차는 장부 equity와 다를 수 있음"
            )
        if state is not None:
            last_eq = float(state["last_equity"])
            day_start_eq = float(state["daily_start_equity"])
            lines.append(
                f"\n💰 equity 지금 <b>{_esc(_fmt_money(last_eq, signed=False))}</b> "
                f"(오늘 시작 {_esc(_fmt_money(day_start_eq, signed=False))})\n"
                f"   변화 {_esc(_fmt_money(last_eq - day_start_eq))} · "
                f"누적 실현 {_esc(_fmt_money(float(state['realized_pnl'])))} · "
                f"누적 수수료 {_esc(_fmt_money(float(state['fees_paid']), signed=False))}"
            )
        if not fills:
            lines.append("\n오늘 체결 기록 없음 (한국시간 자정 이후 0건)")
        else:
            entries = sum(1 for f in fills if str(f["action"]).lower() == "entry")
            reduces = sum(
                1
                for f in fills
                if str(f["action"]).lower() in ("reduce", "close", "exit", "protect")
            )
            lines.append(
                f"\n📝 오늘 체결 {len(fills)}건 · 진입 {entries} · 청산/축소 {reduces}"
            )
            lines.append("<i>최근 체결</i>")
            for f in fills[-8:]:
                pid = str(f["position_id"] or "")
                parts = pid.split(":")
                sym = parts[2] if len(parts) >= 3 else "?"
                nr = f["net_r"]
                np = f["net_pnl"]
                nr_s = f"{float(nr):+.2f}R" if nr is not None else "—"
                np_s = _fmt_money(float(np)) if np is not None else "—"
                act = str(f["action"])
                act_ko = {
                    "entry": "진입",
                    "reduce": "부분청산",
                    "protect": "보호청산",
                    "close": "청산",
                    "exit": "청산",
                }.get(act.lower(), act)
                lines.append(
                    f"• {_fmt_ts(f['observed_at'])}\n"
                    f"  {_esc(act_ko)} {_esc(sym)} "
                    f"q={float(f['quantity']):.4g} @{float(f['price']):.6g}\n"
                    f"  손익 {_esc(np_s)} USDT · {_esc(nr_s)}"
                )
        lines.append("━━━━━━━━━━━━━━━━")
        return "\n".join(lines)

    def market(self) -> str:
        con = _ro(self._paths.snapshots_db)
        if con is None:
            return "시장: observation_snapshots 없음"
        try:
            from auto_trade.storage.observation_snapshots import latest_observation_rows
            rows = latest_observation_rows(con)
        except sqlite3.Error as exc:
            con.close()
            return f"시장 읽기 실패: {_esc(exc)}"
        con.close()
        funding = self._latest_funding()
        if not rows:
            return "시장 스냅샷 없음"
        lines = [
            "━━━━━━━━━━━━━━━━",
            "<b>🔎 시장 요약</b>",
            f"{_esc(_fmt_ts(_now_kst(), with_year=True))}",
            "<i>코어 심볼 최신 관측 · 시각=한국시간</i>",
            "━━━━━━━━━━━━━━━━",
        ]
        for r in rows:
            fr = funding.get(str(r["symbol"]))
            fr_s = f"{fr:.6f}" if fr is not None else "—"
            mark = float(r["mark_price"]) if r["mark_price"] is not None else None
            mark_s = f"{mark:.6g}" if mark is not None else "—"
            lines.append(
                f"• <b>{_esc(r['symbol'])}</b>  가격 <code>{_esc(mark_s)}</code>\n"
                f"   레짐 {_esc(r['regime'] or '—')} · 건강 {_esc(r['data_health'] or '—')}\n"
                f"   펀딩 {_esc(fr_s)} · 관측 {_fmt_ts(r['observed_at'])}"
            )
        lines.append("━━━━━━━━━━━━━━━━")
        return "\n".join(lines)

    def news(self, *, limit: int = 8) -> str:
        con = _ro(self._paths.news_db)
        if con is None:
            return "뉴스 DB 없음 (매크로 키/수집 미가동 가능)"
        try:
            rows = con.execute(
                "SELECT observed_at, published_at, headline, source "
                "FROM news_observations ORDER BY seq DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            con.close()
            return f"뉴스 읽기 실패: {_esc(exc)}"
        con.close()
        if not rows:
            return "뉴스 0건"
        lines = [f"<b>NEWS</b> · 최근 {len(rows)}"]
        for r in rows:
            lines.append(
                f"• {_fmt_ts(r['published_at'] or r['observed_at'])} "
                f"[{_esc(r['source'] or '?')}] {_esc((r['headline'] or '')[:160])}"
            )
        return "\n".join(lines)

    def macro(self, *, limit: int = 12) -> str:
        con = _ro(self._paths.macro_db)
        if con is None:
            return "매크로 DB 없음 (Finnhub/FRED 미설정 가능)"
        try:
            # latest per symbol for interesting kinds
            rows = con.execute(
                """
                SELECT m.kind, m.symbol, m.value, m.change_pct, m.session_state,
                       m.freshness, m.observed_at, m.event_time
                FROM macro_observations m
                INNER JOIN (
                  SELECT kind, symbol, MAX(seq) AS max_seq
                  FROM macro_observations
                  WHERE kind IN ('index', 'fred', 'etf')
                  GROUP BY kind, symbol
                ) t ON m.kind = t.kind AND m.symbol = t.symbol AND m.seq = t.max_seq
                ORDER BY m.kind, m.symbol
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            con.close()
            return f"매크로 읽기 실패: {_esc(exc)}"
        con.close()
        if not rows:
            return "매크로 관측 0건"
        lines = ["<b>MACRO</b> · 최신 셀"]
        for r in rows:
            ch = r["change_pct"]
            ch_s = f"{float(ch):+.2f}%" if ch is not None else "—"
            lines.append(
                f"• [{_esc(r['kind'])}] <b>{_esc(r['symbol'])}</b> "
                f"{_esc(r['value'])} {ch_s} · {_esc(r['session_state'] or '—')} "
                f"/ {_esc(r['freshness'] or '—')}"
            )
        return "\n".join(lines)

    def kill_status(self, authority: Optional[AuthorityVersionStore]) -> str:
        return (
            "━━━━━━━━━━━━━━━━\n"
            f"<b>🚨 KILL</b>\n"
            "━━━━━━━━━━━━━━━━\n"
            f"{self._kill_line(authority, verbose=True)}\n"
            "━━━━━━━━━━━━━━━━\n"
            "해제: <code>/killoff</code>\n"
            "발동: <code>/kill</code> 또는 <code>/killall</code>"
        )

    def diagnose(self, authority: Optional[AuthorityVersionStore] = None) -> str:
        """V2 /diagnose · /ai 호환 — 상태 한 장."""
        return (
            f"{self.status(authority)}\n\n"
            f"{self.kill_status(authority)}\n\n"
            f"<i>스캔/관리는 자동 루프 · /market · /positions 로 상세</i>"
        )

    def _kill_line(
        self, authority: Optional[AuthorityVersionStore], *, verbose: bool = False
    ) -> str:
        if authority is None:
            return "kill: 스토어 미연결"
        try:
            snap = authority.read()
        except Exception as exc:  # noqa: BLE001
            return f"kill: 읽기 실패 ({_esc(type(exc).__name__)})"
        if not snap.kill_entries:
            base = "✅ kill OFF (entries 허용)"
        elif snapshot_demands_flatten(snap):
            # 이 사유는 진입만 막는 게 아니라 전 포지션을 청산한다 — 정책 SSOT 에 물어서 판정한다
            # (하드코딩 문장 금지, 2026-07-27). 구 문구는 "entries 차단" 하나뿐이라, 재무 축이 청산
            # 권한을 가진 뒤로는 /status 가 청산 중인 계좌를 "진입만 막힘"으로 보고했다.
            base = "⛔ kill ON (entries 차단 + 전 포지션 청산)"
        else:
            base = "⛔ kill ON (entries 차단 · 청산·손절 보호는 계속 동작)"
        if not verbose and not snap.kill_entries and not snap.manual_reason:
            return base
        return (
            f"{base}\n"
            f"  epoch={snap.kill_epoch} entries={int(bool(snap.kill_entries))}\n"
            f"  metric={_esc(snap.kill_reason or '—')}\n"
            f"  manual={_esc(snap.manual_reason or '—')}"
        )

    def _account_state(self) -> Optional[sqlite3.Row]:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return None
        try:
            return con.execute(
                "SELECT seed_equity, cash_balance, last_equity, daily_start_equity, "
                "realized_pnl, fees_paid, funding_pnl, utc_day FROM shadow_account_state "
                "WHERE singleton_id=1"
            ).fetchone()
        except sqlite3.Error:
            return None
        finally:
            con.close()

    def _today_realized_usdt(self) -> Optional[float]:
        """Sum net_pnl of reduce/protect/close fills since KST midnight."""
        con = _ro(self._paths.runtime_db)
        if con is None:
            return None
        day_start_utc = _kst_day_start().astimezone(timezone.utc).isoformat()
        try:
            row = con.execute(
                """
                SELECT SUM(net_pnl) AS s FROM shadow_account_fills
                WHERE observed_at >= ?
                  AND net_pnl IS NOT NULL
                  AND lower(action) IN ('reduce', 'protect', 'close', 'exit')
                """,
                (day_start_utc,),
            ).fetchone()
            if row is None or row["s"] is None:
                return 0.0
            return float(row["s"])
        except sqlite3.Error:
            return None
        finally:
            con.close()

    def _unrealized_book(self) -> Tuple[Optional[float], int]:
        """(total_upnl_usdt or None if any mark missing, open_count)."""
        con = _ro(self._paths.runtime_db)
        if con is None:
            return None, 0
        try:
            rows = con.execute(
                "SELECT position_id, symbol, side, quantity, average_entry_price "
                "FROM shadow_account_positions"
            ).fetchall()
        except sqlite3.Error:
            con.close()
            return None, 0
        con.close()
        if not rows:
            return 0.0, 0
        marks = self._latest_marks()
        total = 0.0
        for row in rows:
            upnl = _unrealized_usdt(
                side=str(row["side"]),
                qty=float(row["quantity"]),
                entry=float(row["average_entry_price"]),
                mark=marks.get(str(row["symbol"])),
            )
            if upnl is None:
                return None, len(rows)
            total += upnl
        return total, len(rows)

    def _entry_risk_cash(self, position_id: str) -> Optional[float]:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return None
        try:
            row = con.execute(
                "SELECT initial_risk_cash FROM shadow_account_fills "
                "WHERE position_id=? AND lower(action)='entry' "
                "ORDER BY observed_at ASC LIMIT 1",
                (position_id,),
            ).fetchone()
            if row is None or row["initial_risk_cash"] is None:
                return None
            risk = float(row["initial_risk_cash"])
            return risk if risk > 0 else None
        except sqlite3.Error:
            return None
        finally:
            con.close()

    def _open_count(self) -> Optional[int]:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return None
        try:
            n = con.execute("SELECT COUNT(*) FROM shadow_account_positions").fetchone()[0]
            return int(n)
        except sqlite3.Error:
            return None
        finally:
            con.close()

    def _freshness_line(self) -> str:
        con = _ro(self._paths.snapshots_db)
        if con is None:
            return "\n📡 시장 관측: 스냅샷 DB 없음\n"
        try:
            from auto_trade.storage.observation_snapshots import latest_observation_rows
            rows = latest_observation_rows(con)
            m = max((row["observed_at"] for row in rows), default=None)
        except sqlite3.Error:
            con.close()
            return "\n📡 시장 관측: 읽기 실패\n"
        con.close()
        if m is None:
            return "\n📡 시장 관측: 데이터 없음\n"
        try:
            age = time.time() - float(m)
            if age < 120:
                flag = "✅ 신선"
            elif age < 600:
                flag = "⚠️ 다소 늦음"
            else:
                flag = "⛔ 오래됨"
            return (
                f"\n📡 시장 관측 최신: {flag}\n"
                f"   {_fmt_ts(m)} · {age:.0f}초 전\n"
            )
        except (TypeError, ValueError):
            return f"\n📡 시장 관측 최신: {_fmt_ts(m)}\n"

    def _latest_marks(self) -> Mapping[str, float]:
        con = _ro(self._paths.snapshots_db)
        if con is None:
            return {}
        try:
            from auto_trade.storage.observation_snapshots import latest_observation_rows
            rows = latest_observation_rows(con)
            return {str(r["symbol"]): float(r["mark_price"]) for r in rows if r["mark_price"] is not None}
        except sqlite3.Error:
            return {}
        finally:
            con.close()

    def _latest_funding(self) -> Mapping[str, float]:
        con = _ro(self._paths.observations_db)
        if con is None:
            return {}
        try:
            rows = con.execute(
                """
                SELECT f.symbol, f.funding_rate FROM flow_observations f
                INNER JOIN (
                  SELECT symbol, MAX(seq) AS max_seq FROM flow_observations GROUP BY symbol
                ) t ON f.symbol=t.symbol AND f.seq=t.max_seq
                """
            ).fetchall()
            out = {}
            for r in rows:
                if r["funding_rate"] is not None:
                    out[str(r["symbol"])] = float(r["funding_rate"])
            return out
        except sqlite3.Error:
            return {}
        finally:
            con.close()

    def _position_age(self, position_id: str) -> str:
        con = _ro(self._paths.runtime_db)
        if con is None:
            return "—"
        try:
            row = con.execute(
                "SELECT MIN(observed_at) AS first_at FROM shadow_account_fills "
                "WHERE position_id=?",
                (position_id,),
            ).fetchone()
            first = row["first_at"] if row else None
        except sqlite3.Error:
            con.close()
            return "—"
        con.close()
        if not first:
            return "—"
        try:
            stamp = datetime.fromisoformat(str(first).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            hours = (_now_kst() - stamp.astimezone(_KST)).total_seconds() / 3600.0
            return f"{hours:.1f}h"
        except ValueError:
            return _fmt_ts(first)


class TelegramCommandDesk:
    """Long-poll getUpdates loop + command dispatch."""

    def __init__(
        self,
        *,
        token: str,
        chat_id: str,
        formatter: RuntimeStatusFormatter,
        authority_store: Optional[AuthorityVersionStore],
        transport: Optional[Transport] = None,
        base_url: str = _TELEGRAM_API_BASE_URL,
        poll_timeout_seconds: float = _DEFAULT_POLL_TIMEOUT_SECONDS,
        request_timeout_seconds: float = _DEFAULT_REQUEST_TIMEOUT_SECONDS,
        min_command_interval_seconds: float = 1.0,
        offset_path: Optional[Path] = None,
    ) -> None:
        # The HTTP timeout must exceed the long-poll hold (Telegram contract) — a hold that outlives
        # its own request is cut by the client on every quiet poll and looks like a dead feed.
        if not (math.isfinite(float(poll_timeout_seconds)) and float(poll_timeout_seconds) > 0.0):
            raise ValueError("poll_timeout_seconds must be finite and positive")
        if not float(request_timeout_seconds) > float(poll_timeout_seconds):
            raise ValueError(
                "request_timeout_seconds must exceed poll_timeout_seconds "
                f"({request_timeout_seconds!r} <= {poll_timeout_seconds!r})"
            )
        self._token = (token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._formatter = formatter
        self._authority = authority_store
        self._transport = transport or self._default_transport
        self._base_url = base_url.rstrip("/")
        self._poll_timeout = float(poll_timeout_seconds)
        self._request_timeout = float(request_timeout_seconds)
        self._min_interval = float(min_command_interval_seconds)
        self._offset_path = offset_path
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_cmd_at = 0.0
        self._offset = self._load_offset()

    @property
    def configured(self) -> bool:
        return bool(self._token and self._chat_id)

    def start(self) -> None:
        if not self.configured or self._thread is not None:
            return
        self._stop.clear()
        # V2 관례: webhook 잔존 시 getUpdates 409 예방 + 메뉴/버튼판 설치
        try:
            self._bootstrap_ui()
        except Exception:  # noqa: BLE001
            logger.warning("telegram desk UI bootstrap failed (non-fatal)", exc_info=True)
        self._thread = threading.Thread(
            target=self._run_loop,
            name="telegram-command-desk",
            daemon=True,
        )
        self._thread.start()
        logger.info("telegram command desk started (chat allowlist + reply keyboard)")

    def request_stop(self) -> None:
        """Deny further command handling without waiting for the polling thread."""

        self._stop.set()

    def stop(self, *, join_timeout: float = 2.0) -> None:
        """Stop within the caller-owned deadline or fail loudly while retaining the thread."""

        self.request_stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(join_timeout)))
        if thread is not None and thread.is_alive():
            raise TimeoutError("telegram command desk did not stop before the shutdown deadline")
        self._thread = None

    # ── dispatch (also used by tests without network) ───────────────────

    def normalize_text(self, text: str) -> str:
        """Map V2 button labels / aliases to slash commands."""
        raw = (text or "").strip()
        if not raw:
            return raw
        if raw in _OPS_LABEL_MAP:
            return _OPS_LABEL_MAP[raw]
        # bare words without slash
        low = raw.lower()
        bare = {
            "status": "/status",
            "positions": "/positions",
            "help": "/help",
            "start": "/start",
            "keyboard": "/keyboard",
            "killoff": "/killoff",
            "killall": "/killall",
            "kill": "/kill",
            "stats": "/stats",
            "bias": "/bias",
            "scan": "/scan",
            "diag": "/diag",
            "diagnose": "/diagnose",
            "ai": "/ai",
            "news": "/news",
            "macro": "/macro",
            "today": "/today",
            "market": "/market",
        }
        if low in bare:
            return bare[low]
        return raw

    def handle_text(self, text: str) -> str:
        raw = self.normalize_text(text)
        if not raw:
            return self._formatter.help()
        first = raw.split()[0]
        cmd = first.split("@", 1)[0].lower()
        args = raw.split()[1:]

        if cmd in ("/help", "/start", "help", "시작"):
            return self._formatter.help()
        if cmd in ("/keyboard", "keyboard", "버튼"):
            return (
                "⌨️ 하단 버튼판을 다시 켰습니다.\n"
                "안 보이면 입력창 옆 아이콘을 눌러 키보드를 펼치세요."
            )
        if cmd in ("/status", "/s", "status", "상태"):
            return self._formatter.status(self._authority)
        if cmd in ("/positions", "/p", "positions", "포지션"):
            return self._formatter.positions()
        if cmd in ("/today", "/day", "/stats", "today", "오늘", "stats", "통계"):
            return self._formatter.today()
        if cmd in ("/market", "/m", "/scan", "market", "시장", "scan", "스캔"):
            body = self._formatter.market()
            if cmd in ("/scan", "scan", "스캔"):
                body = (
                    "🔎 <b>SCAN</b> (V3는 자동 스캔 루프)\n"
                    "수동 1회 강제 스캔 명령은 없음 · 최신 관측 요약:\n\n"
                    + body
                )
            return body
        if cmd in ("/news", "news", "뉴스"):
            return self._formatter.news()
        if cmd in ("/macro", "/cal", "/bias", "macro", "매크로", "일정", "bias", "바이어스"):
            body = self._formatter.macro()
            if cmd in ("/bias", "bias", "바이어스"):
                body = "🧭 <b>BIAS / MACRO</b>\n" + body
            return body
        if cmd in (
            "/diagnose",
            "/diag",
            "/ai",
            "/ai_status",
            "diagnose",
            "diag",
            "ai",
            "진단",
        ):
            return self._formatter.diagnose(self._authority)
        if cmd in ("/kill", "kill"):
            # V2 버튼 🚨 KILL · 호환: 조회만이 아니라 수동 킬 발동
            return self._trip_manual("telegram:/kill")
        if cmd in ("/killall", "killall"):
            return self._trip_manual("telegram:/killall")
        if cmd in ("/killoff", "killoff"):
            return self._handle_killclear(["confirm"])
        if cmd in ("/killclear", "/kill_clear", "killclear"):
            return self._handle_killclear(args)
        if cmd in ("/stop", "stop"):
            return (
                "⛔ 원격 <code>/stop</code> 은 V3에서 막혀 있습니다.\n"
                "종료: 서버에서 <code>./ctl bot stop</code>"
            )
        return (
            f"❓ 모르는 명령: <code>{_esc(cmd)}</code>\n"
            f"하단 버튼을 쓰거나 <code>/help</code> · <code>/keyboard</code>"
        )

    def _trip_manual(self, note: str) -> str:
        if self._authority is None:
            return "kill 스토어 없음 — 발동 불가"
        try:
            snap = trip_manual(self._authority, note)
        except OperatorInboxWriteError as exc:
            # ARCH §4-3 실패 행: the Arm A latch IS on — only the v3 inbox record failed.
            return (
                "⚠️ <b>수동 킬: Arm A 적용 · v3 inbox 기록 실패</b>\n"
                f"<code>{_esc(exc)}</code>\n"
                f"원인: {_esc(type(exc.__cause__).__name__)} · 재시도 또는 서버 확인"
            )
        except Exception as exc:  # noqa: BLE001
            return f"수동 킬 발동 실패: {_esc(type(exc).__name__)}"
        return (
            "━━━━━━━━━━━━━━━━\n"
            "🚨 <b>수동 킬 ON</b>\n"
            "━━━━━━━━━━━━━━━━\n"
            f"reason=<code>{_esc(snap.manual_reason or note)}</code>\n"
            f"epoch={snap.kill_epoch}\n"
            "· 신규 진입 차단\n"
            "· 다음 manage tick에 전 포지션 탈출 예약\n"
            "해제: <code>/killoff</code>\n"
            "━━━━━━━━━━━━━━━━"
        )

    def _handle_killclear(self, args: Sequence[str]) -> str:
        if self._authority is None:
            return "kill 스토어 없음 — 해제 불가"
        if not args:
            return (
                "킬 해제:\n"
                "• <code>/killoff</code> 또는 <code>/killclear confirm</code> — 수동 축\n"
                "• <code>/killclear metric reducer</code> — 운영 메트릭\n"
                "financial(daily_loss 등)은 해제 불가"
            )
        head = args[0].lower()
        if head in ("confirm", "yes", "수동", "manual"):
            try:
                ok = clear_manual(self._authority, note="telegram:/killclear")
            except OperatorInboxWriteError as exc:
                # ARCH §4-3 실패 행: the Arm A clear stands — v3 got no KILL_CLEAR row (stays killed).
                return (
                    "⚠️ <b>킬 해제: Arm A 반영 · v3 inbox KILL_CLEAR 기록 실패</b>\n"
                    f"<code>{_esc(exc)}</code>\n"
                    f"원인: {_esc(type(exc.__cause__).__name__)} · 재시도 또는 서버 확인"
                )
            except Exception as exc:  # noqa: BLE001
                return f"수동 킬 해제 실패: {_esc(type(exc).__name__)}"
            if ok:
                return (
                    "✅ <b>수동 킬 해제</b> (killoff)\n"
                    "metric 축이 남아 있으면 entries는 계속 차단"
                )
            return "해제할 수동 킬 없음 · v3 inbox KILL_CLEAR는 기록됨 (metric-only 이면 /killclear metric …)"
        if head in ("metric", "m"):
            if len(args) < 2:
                allowed = ", ".join(sorted(OPERATOR_CLEARABLE_METRIC_PREFIXES))
                return f"用法: /killclear metric &lt;namespace&gt;\n허용: {_esc(allowed)}"
            ns = args[1]
            try:
                ok = clear_metric_reason(self._authority, ns)
            except ValueError as exc:
                return f"거부: {_esc(exc)}"
            except Exception as exc:  # noqa: BLE001
                return f"메트릭 킬 해제 실패: {_esc(type(exc).__name__)}"
            if ok:
                return f"✅ metric 킬 해제 (namespace={_esc(ns)}) — 조건 여전하면 재트립"
            return f"해당 namespace 활성 킬 없음: {_esc(ns)}"
        return "用法: /killoff | /killclear confirm | /killclear metric &lt;ns&gt;"

    # ── poll loop ───────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                updates = self._get_updates(self._offset)
            except Exception:  # noqa: BLE001
                logger.warning("telegram desk getUpdates failed", exc_info=True)
                self._stop.wait(3.0)
                continue
            if not updates:
                continue
            for update in updates:
                if self._stop.is_set():
                    break
                try:
                    self._consume_update(update)
                except Exception:  # noqa: BLE001
                    logger.warning("telegram desk update handle failed", exc_info=True)
                uid = update.get("update_id")
                if isinstance(uid, int):
                    self._offset = uid + 1
                    self._save_offset(self._offset)

    def _consume_update(self, update: Mapping[str, object]) -> None:
        message = update.get("message") or update.get("edited_message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat") or {}
        if not isinstance(chat, dict):
            return
        chat_id = str(chat.get("id", ""))
        if chat_id != self._chat_id:
            logger.info("telegram desk ignored foreign chat_id=%s", chat_id)
            return
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return
        now = time.monotonic()
        if now - self._last_cmd_at < self._min_interval:
            return
        self._last_cmd_at = now
        reply = self.handle_text(text)
        # always re-attach persistent keyboard so it doesn't disappear after a reply
        self._reply(reply, with_keyboard=True)

    def _reply(self, text: str, *, with_keyboard: bool = True) -> None:
        outcome = send_telegram_message(
            base_url=self._base_url,
            token=self._token,
            chat_id=self._chat_id,
            text=text,
            transport=self._transport,
            timeout_seconds=min(15.0, self._request_timeout),
            reply_markup=_OPS_KEYBOARD if with_keyboard else None,
        )
        if not outcome.ok:
            logger.warning("telegram desk reply failed: %s", outcome.reason)

    def _bootstrap_ui(self) -> None:
        """deleteWebhook + setMyCommands + optional keyboard ping (V2 parity)."""
        self._api_post(
            "deleteWebhook",
            {"drop_pending_updates": "false"},
            timeout=8.0,
        )
        self._api_post(
            "setMyCommands",
            {
                "commands": json.dumps(_OPS_MENU_COMMANDS, ensure_ascii=False),
                "scope": json.dumps({"type": "all_private_chats"}),
            },
            timeout=8.0,
        )
        # Drop a one-shot keyboard restore so 대표님 폰에 버튼이 바로 보이게
        self._reply(
            "⌨️ V3 관제 준비됨 · 하단 버튼을 쓰세요\n"
            "<code>/help</code> 전체 목록",
            with_keyboard=True,
        )

    def _api_post(
        self, method: str, fields: Mapping[str, str], *, timeout: float
    ) -> bool:
        url = f"{self._base_url}/bot{self._token}/{method}"
        payload = urlencode(dict(fields)).encode("utf-8")
        request = Request(url, data=payload, method="POST")
        try:
            raw = self._transport(request, timeout)
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return data.get("ok") is True
        except Exception:  # noqa: BLE001
            logger.debug("telegram desk API %s failed", method, exc_info=True)
            return False

    def _get_updates(self, offset: int) -> list:
        url = f"{self._base_url}/bot{self._token}/getUpdates"
        fields = {
            "timeout": str(int(self._poll_timeout)),
            "offset": str(int(offset)),
            "allowed_updates": json.dumps(["message", "edited_message"]),
        }
        payload = urlencode(fields).encode("utf-8")
        request = Request(url, data=payload, method="POST")
        try:
            raw = self._transport(request, self._request_timeout)
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            logger.debug("getUpdates transport error: %s", type(exc).__name__)
            return []
        if data.get("ok") is not True:
            return []
        result = data.get("result") or []
        return list(result) if isinstance(result, list) else []

    def _load_offset(self) -> int:
        path = self._offset_path
        if path is None or not path.is_file():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return int(data.get("offset", 0))
        except (OSError, ValueError, json.JSONDecodeError, TypeError):
            return 0

    def _save_offset(self, offset: int) -> None:
        path = self._offset_path
        if path is None:
            return
        try:
            path.write_text(json.dumps({"offset": int(offset)}), encoding="utf-8")
        except OSError:
            logger.debug("telegram desk offset save failed", exc_info=True)

    @staticmethod
    def _default_transport(request: Request, timeout_seconds: float) -> bytes:
        return telegram_urlopen(request, timeout_seconds)


def build_telegram_desk_from_env(
    *,
    data_dir: str | Path,
    authority_store: Optional[AuthorityVersionStore],
    symbols: Sequence[str] = (),
    transport: Optional[Transport] = None,
    shutdown_deadline_seconds: float = DEFAULT_SHUTDOWN_BUDGET_SECONDS,
) -> TelegramCommandDesk:
    """Build desk from TELEGRAM_* env. Inert (configured=False) when credentials missing.

    ``shutdown_deadline_seconds`` is the worker group's ONE bounded graceful-shutdown budget; the
    desk's long-poll hold and HTTP timeout are derived from it so a poll in flight always unwinds
    before ``stop()`` is asked to join (see ``poll_timeouts_for_shutdown_budget``).
    """
    paths = DeskPaths(Path(data_dir))
    formatter = RuntimeStatusFormatter(paths, symbols=symbols)
    poll_timeout, request_timeout = poll_timeouts_for_shutdown_budget(shutdown_deadline_seconds)
    return TelegramCommandDesk(
        token=os.getenv(_ENV_TOKEN, "") or "",
        chat_id=os.getenv(_ENV_CHAT_ID, "") or "",
        formatter=formatter,
        authority_store=authority_store,
        transport=transport,
        poll_timeout_seconds=poll_timeout,
        request_timeout_seconds=request_timeout,
        offset_path=paths.offset_path,
    )


__all__ = [
    "DEFAULT_SHUTDOWN_BUDGET_SECONDS",
    "DeskPaths",
    "RuntimeStatusFormatter",
    "TelegramCommandDesk",
    "build_telegram_desk_from_env",
    "poll_timeouts_for_shutdown_budget",
]
