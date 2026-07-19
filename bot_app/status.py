"""bot_status.py — /status·heartbeat 상태/손익 메시지 빌더 (bot.py 에서 추출).

[2026-06-19 P8 Tier2] bot.py(orchestrator) 에서 텔레그램 상태/손익 요약 빌더 2종을 분리.
공유 상태(_state/_state_lock)는 bot_state(leaf), valuation 가격은 bot_valuation 에서 import
→ bot.py 와 순환 없음. behavior-preserving: 함수 본문 byte-identical(이동만), logger 채널 "bot" 보존.

- _build_pnl_summary: realized(오늘)/unrealized/total 손익(position_reconstructor SSOT, fail-soft).
- _build_status_message: 모드/잔고/포지션/세션/킬스위치/스캔카운트 종합 상태(+pnl block).
"""

from __future__ import annotations

import html
import logging
import os

from bot_app.state import _state, _state_lock
from bot_app.valuation import _get_valuation_price

logger = logging.getLogger("bot")


def _build_pnl_summary(broker, trade_logger) -> str:
    """Track B (2026-06-01): /status 누적 손익 — realized(오늘)/unrealized/total.

    position_reconstructor SSOT(reconstruct_positions→clean_stats) 경유 — trade_log
    직접 PnL 계산 금지(IMP-229). 실패해도 /status 가 깨지지 않게 fail-soft("" 반환).
    """
    try:
        from trade.learn.position_reconstructor import (
            clean_stats, reconstruct_positions,
        )
        from trade.learn.ledger_venue import resolve_active_venue
        from trade.infra.common.time_utils import today_kst

        realized_today = 0.0
        n_today = 0
        if trade_logger is not None:
            trades = trade_logger.get_trades()
            # IMP-354: /status 손익도 active venue 만(paper 활성 시 과거 binance_virtual 표시 제외).
            positions = reconstruct_positions(trades, venue=resolve_active_venue()).positions
            today = today_kst()
            # close_ts = ISO8601 KST → [:10] 은 KST 날짜. today_kst() 와 동일 기준.
            today_closed = [
                p for p in positions
                if str(getattr(p, "close_ts", "") or "")[:10] == today
            ]
            if today_closed:
                st = clean_stats(today_closed)
                realized_today = float(st.get("total_net_pnl", 0.0) or 0.0)
                n_today = int(st.get("n_closed", 0) or 0)

        unrealized = 0.0
        if broker is not None:
            for sym, pos in broker.positions.items():
                mark = _get_valuation_price(sym)
                if mark:
                    try:
                        unrealized += pos.unrealized_pnl(mark)
                    except Exception:  # noqa: BLE001
                        pass

        total = realized_today + unrealized
        _e = lambda v: "📈" if v >= 0 else "📉"  # noqa: E731
        return (
            f"\n💵 <b>손익</b>\n"
            f"  {_e(realized_today)} 실현(오늘): <b>{realized_today:+,.2f} USDT</b> ({n_today}건)\n"
            f"  {_e(unrealized)} 미실현(오픈): <b>{unrealized:+,.2f} USDT</b>\n"
            f"  {_e(total)} 합계: <b>{total:+,.2f} USDT</b>\n"
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("status pnl summary failed: %s", exc)
        return ""


def _build_daily_digest(broker, trade_logger, target_date: str) -> str:
    """S5(2026-07-19): 일일 결산 다이제스트 — target_date(KST YYYY-MM-DD) 청산 코호트 요약.

    _build_pnl_summary 와 동일 SSOT(reconstruct_positions→clean_stats, active venue). 집계는
    clean_stats 에 위임(신규 집계 로직 없음) — 여기선 표시 포맷만. cohort 성과 = net R(reconstructor).
    당일 체결 수·승/패/승률·합계 net R·실현 P&L·활성 포지션 수·거래소 직접청산·킬스위치 상태.
    fail-soft: 실패 시 "" 반환(발송 skip — 봇 무중단). broker None 이면 활성 포지션 0 으로 표기.
    """
    try:
        from trade.learn.position_reconstructor import (
            clean_stats, reconstruct_positions,
        )
        from trade.learn.ledger_venue import resolve_active_venue
        from trade.risk.kill_switch import is_kill_active, format_kill_status

        st = None
        n_ext = 0
        if trade_logger is not None:
            trades = trade_logger.get_trades()
            # active venue 만(paper 활성 시 과거 binance_virtual 제외) — _build_pnl_summary 동일 SSOT.
            positions = reconstruct_positions(trades, venue=resolve_active_venue()).positions
            # close_ts[:10] = KST 날짜(ISO8601 KST). target_date 와 동일 기준.
            day_closed = [
                p for p in positions
                if str(getattr(p, "close_ts", "") or "")[:10] == target_date
            ]
            if day_closed:
                st = clean_stats(day_closed)
                # 거래소 직접청산(외부/native 추정 청산) 건수 — 기존 CleanPosition 필드 재사용.
                n_ext = sum(
                    1 for p in day_closed
                    if getattr(p, "external_close_estimate", False)
                )

        n_active = len(broker.positions) if broker is not None else 0

        kill_active = is_kill_active()
        kill_line = (
            f"🚨 킬스위치: <b>ON</b> — {html.escape(format_kill_status(short=True) or '')}"
            if kill_active else "✅ 킬스위치: <b>OFF</b>"
        )

        title = f"🌙 <b>일일 결산 — {html.escape(target_date)} (KST)</b>"
        if not st or int(st.get("n_closed", 0) or 0) == 0:
            return "\n".join([
                title, "",
                "체결·청산된 매매가 없습니다.",
                f"📦 활성 포지션: {n_active}개",
                kill_line,
            ])

        n_closed = int(st.get("n_closed", 0) or 0)
        n_wins = int(st.get("n_wins", 0) or 0)
        n_losses = int(st.get("n_losses", 0) or 0)
        win_rate = float(st.get("win_rate", 0.0) or 0.0)
        net_pnl = float(st.get("total_net_pnl", 0.0) or 0.0)
        avg_net_r = st.get("avg_net_r", None)
        n_net_r = int(st.get("n_net_r", 0) or 0)
        _pe = "📈" if net_pnl >= 0 else "📉"

        lines = [
            title, "",
            f"📊 청산 완료: <b>{n_closed}건</b> "
            f"(승 {n_wins} · 패 {n_losses}, 승률 {win_rate:.1f}%)",
            f"  {_pe} 실현 P&L: <b>{net_pnl:+,.2f} USDT</b>",
        ]
        # 합계 net R = 평균 net R × 표본수 (clean_stats 출력 재사용 — 신규 합산 아님).
        if isinstance(avg_net_r, (int, float)) and n_net_r > 0:
            total_net_r = avg_net_r * n_net_r
            lines.append(
                f"  📐 합계 net R: <b>{total_net_r:+.2f}R</b> "
                f"(평균 {avg_net_r:+.2f}R · 표본 {n_net_r})"
            )
        lines.append(f"📦 활성 포지션: {n_active}개")
        if n_ext > 0:
            lines.append(f"⚠️ 거래소 직접청산: {n_ext}건")
        lines.append(kill_line)
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        logger.debug("daily digest build failed: %s", exc)
        return ""


def _build_status_message() -> str:
    with _state_lock:
        broker = _state.broker
        settings = _state.settings
        trade_logger = _state.trade_logger
        scan_count = _state.scan_count
        signal_count = _state.signal_count
        exec_count = _state.execution_count
        last_scan_at = _state.last_scan_at
        last_signal_at = _state.last_signal_at
        last_signal_symbol = _state.last_signal_symbol
        last_signal_side = _state.last_signal_side
        started_at = _state.started_at

    mode = settings.mode if settings else "unknown"
    balance = f"{broker.cash_balance:,.2f}" if broker else "—"
    positions = len(broker.positions) if broker else 0
    last_scan = (last_scan_at or "아직 없음")[:16].replace("T", " ")
    last_sig_str = f"{last_signal_symbol} {last_signal_side}" if last_signal_at else "없음"

    # IMP-074: 운영 가시성 보강 — 봇 가동시간 / 마지막 스캔 stale 시간 / 모드
    from datetime import datetime as _dt, timezone as _tz
    _now = _dt.now(_tz.utc)
    uptime_str = "—"
    if started_at:
        try:
            up = (_now - _dt.fromisoformat(started_at.replace("Z", "+00:00"))).total_seconds()
            h, rem = divmod(int(up), 3600)
            m = rem // 60
            uptime_str = f"{h}h{m:02d}m"
        except Exception:  # noqa: BLE001
            pass
    stale_min = -1
    if last_scan_at:
        try:
            stale_min = int(
                (_now - _dt.fromisoformat(last_scan_at.replace("Z", "+00:00"))).total_seconds() / 60
            )
        except Exception:  # noqa: BLE001
            pass
    stale_warn = "⚠️ STALE" if stale_min > 5 else ""
    sym_count = len(settings.symbols) if settings else 0
    trading_mode = os.getenv("CRYPTO_TRADING_MODE", "unset")

    from trade.observe.analysis.session_risk_schedule import get_session_context
    from trade.risk.kill_switch import is_kill_active, format_kill_status
    session = get_session_context(resolve_events=True)
    session_emoji = {"ALLOWED": "✅", "CAUTIOUS": "⚠️", "BLOCKED": "🚫"}.get(
        session.entry_permission, "❓"
    )
    kill_active = is_kill_active()
    kill_line = (
        f"🚨 킬스위치: <b>ON</b> — {html.escape(format_kill_status(short=False) or '')}"
        if kill_active
        else "✅ 킬스위치: <b>OFF</b>"
    )

    pnl_block = _build_pnl_summary(broker, trade_logger)

    return (
        f"<b>🤖 CRYPTO PROJECT 상태</b>\n\n"
        f"모드: <code>{html.escape(mode)}</code>  ⚙️ <code>{html.escape(trading_mode)}</code>\n"
        f"⏱️ 가동시간: <b>{uptime_str}</b>\n"
        f"💰 잔고: <b>{balance} USDT</b>\n"
        f"📊 오픈 포지션: {positions}개 / 심볼 {sym_count}종\n"
        f"{pnl_block}"
        f"{kill_line}\n\n"
        f"세션: {session_emoji} {session.session} ({session.entry_permission})\n"
        f"유동성: {session.liquidity_score}/100\n\n"
        f"📈 스캔 횟수: {scan_count}회\n"
        f"🎯 시그널: {signal_count}회\n"
        f"✅ 체결: {exec_count}회\n"
        f"마지막 스캔: {last_scan}  ({stale_min}분 전){' ' + stale_warn if stale_warn else ''}\n"
        f"마지막 시그널: {last_sig_str}"
    )


# [P8 2026-06-19 Tier4] 상태 표시 명령 handler(=_build_status_message 래퍼) 합류.
def handle_start(_msg: dict) -> str:
    return _build_status_message()

def handle_status(_msg: dict) -> str:
    return _build_status_message()
