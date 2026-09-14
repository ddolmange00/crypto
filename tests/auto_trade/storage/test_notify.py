"""Unit tests for the minimal V3 Telegram notifier (infra/notify.py).

Covers the four contract pillars — message FORMAT, DEDUP, FAIL-SOFT (HTTP mock, no real
network), silent NO-OP when credentials are unset — plus the kill-transition observer, the
worker-death alert, the low-level 429 retry / 4096 truncate guards, and the background
(fire-and-forget) delivery path.
"""

from __future__ import annotations

import email.message
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qs

import pytest

from auto_trade.execution.models import OrderAction, OrderKind
from auto_trade.storage.effect_store import RecordedFill
from auto_trade.storage.kill import AuthorityVersionSnapshot
from auto_trade.storage.notify import (
    TelegramNotifier,
    _truncate_for_telegram,
    send_telegram_message,
)
from auto_trade.strategies.models import Side

_NOW = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)


class RecordingTransport:
    """Deterministic fake transport: records each POST, replays scripted responses."""

    def __init__(self, responses=None) -> None:
        self.requests: list = []
        self._responses = list(responses or [])

    def __call__(self, request, timeout):
        self.requests.append(request)
        if self._responses:
            response = self._responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return b'{"ok": true}'

    @property
    def texts(self) -> list:
        out = []
        for request in self.requests:
            fields = parse_qs(request.data.decode("utf-8"))
            out.append(fields["text"][0])
        return out


def _notifier(transport, *, token="tkn", chat_id="chat", background=False) -> TelegramNotifier:
    return TelegramNotifier(
        token=token,
        chat_id=chat_id,
        transport=transport,
        background=background,
    )


def _fill(**overrides) -> RecordedFill:
    base = dict(
        event_id="ev-1",
        client_order_id="co-1",
        position_id="sc:leg:BTCUSDT:long",
        symbol="BTCUSDT",
        action=OrderAction.ENTRY,
        position_side=Side.LONG,
        order_kind=OrderKind.MARKET,
        quantity=0.01,
        price=50_000.0,
        realized_pnl=0.0,
        net_pnl=None,
        net_r=None,
        is_close=False,
        is_full_close=False,
        scenario_id="scenario-7",
        strategy_id="strat-x",
        observed_at=_NOW,
    )
    base.update(overrides)
    return RecordedFill(**base)


def _snapshot(
    *, killed: bool, reason: str, epoch: int = 1, manual_reason: str = ""
) -> AuthorityVersionSnapshot:
    return AuthorityVersionSnapshot(
        kill_entries=killed,
        kill_epoch=epoch,
        portfolio_version=0,
        bracket_version="v1",
        health_version="h1",
        kill_reason=reason,
        manual_reason=manual_reason,
    )


def _http_error(code: int, *, retry_after=None) -> HTTPError:
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return HTTPError("https://api.telegram.org", code, "err", headers, None)


# ── no-op when unconfigured ────────────────────────────────────────────────


def test_feed_gap_alerts_on_edges_only_never_per_tick() -> None:
    """대표님 visibility into a feed 순단 WITHOUT the old per-tick kill spam: one down, one back."""
    transport = RecordingTransport()
    notifier = _notifier(transport)

    # Feed goes down and stays down for many ticks -> exactly ONE "down" message.
    notifier.notify_feed_gap(active=True, detail="every scanned symbol failed")
    notifier.notify_feed_gap(active=True)
    notifier.notify_feed_gap(active=True)
    assert len(transport.texts) == 1
    assert "데이터 피드 순단" in transport.texts[0]

    # Feed recovers and stays up -> exactly ONE more "back" message.
    notifier.notify_feed_gap(active=False)
    notifier.notify_feed_gap(active=False)
    assert len(transport.texts) == 2
    assert "데이터 피드 복구" in transport.texts[1]

    # A new down edge alerts again (a later gap is a new event).
    notifier.notify_feed_gap(active=True)
    assert len(transport.texts) == 3


def test_unconfigured_feed_gap_is_silent() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport, token="", chat_id="")
    notifier.notify_feed_gap(active=True)
    notifier.notify_feed_gap(active=False)
    assert transport.requests == []


def test_unconfigured_notifier_is_silent_noop() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport, token=None, chat_id=None)
    assert notifier.configured is False
    notifier.on_fill(_fill())
    notifier.on_fill(_fill(action=OrderAction.PROTECT, is_close=True, net_r=-1.0, event_id="ev-x"))
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    notifier.observe_kill_state(_snapshot(killed=True, reason="daily_loss:2026-07-20", epoch=2))
    notifier.notify_worker_death("manage")
    assert transport.requests == []  # nothing ever sent


def test_missing_chat_id_disables() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport, token="tkn", chat_id=None)
    assert notifier.configured is False
    notifier.on_fill(_fill())
    assert transport.requests == []


# ── entry / exit fill formatting ───────────────────────────────────────────


def test_entry_fill_message_format() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill())
    assert len(transport.texts) == 1
    text = transport.texts[0]
    assert "진입 체결" in text
    assert "BTCUSDT" in text
    assert "LONG" in text
    assert "0.01" in text
    assert "50,000.00" in text
    assert "scenario-7" in text
    assert "strat-x" in text


def test_add_fill_labelled_as_scale_in() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-add", action=OrderAction.ADD))
    text = transport.texts[0]
    assert "추가 진입" in text  # a scale-in ADD, not a fresh entry
    assert "진입 체결" not in text


def test_exit_fill_full_stop_loss_format() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-close",
            action=OrderAction.PROTECT,
            order_kind=OrderKind.STOP_MARKET,
            price=49_500.0,
            net_pnl=-25.0,
            net_r=-1.0,
            is_close=True,
            is_full_close=True,
        )
    )
    text = transport.texts[0]
    assert "청산 체결" in text
    assert "전량" in text
    assert "손절(SL)" in text
    assert "-1.00R" in text
    assert "-25.00 USDT" in text


def test_exit_fill_none_net_r_negative_pnl_reads_as_loss() -> None:
    # Legacy/incomplete-risk close: net_r is None but net_pnl is a real (negative) number.
    # The win/loss emoji must fall back to the P&L sign — a money-losing close is NOT a green win.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-legacy",
            action=OrderAction.PROTECT,
            order_kind=OrderKind.STOP_MARKET,
            price=49_000.0,
            net_pnl=-40.0,
            net_r=None,
            is_close=True,
            is_full_close=True,
        )
    )
    text = transport.texts[0]
    assert "🔴" in text  # loss, keyed off net_pnl since net_r is unavailable
    assert "🟢" not in text
    assert "-40.00 USDT" in text
    assert "R" not in text.split("net")[-1]  # no R shown when net_r is None


def test_exit_fill_partial_reduce_win_format() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-reduce",
            action=OrderAction.REDUCE,
            order_kind=OrderKind.MARKET,
            position_side=Side.SHORT,
            price=48_000.0,
            net_pnl=12.0,
            net_r=0.5,
            is_close=True,
            is_full_close=False,
        )
    )
    text = transport.texts[0]
    assert "청산 체결" in text
    assert "부분" in text
    assert "축소(REDUCE)" in text
    assert "SHORT" in text
    assert "+0.50R" in text


# ── enriched entry / exit content ──────────────────────────────────────────


def test_entry_shows_sl_tp_rr_risk_leverage_notional() -> None:
    # 폰에서 한눈에 판단하려면 좌표(SL/TP)·리스크·레버리지가 있어야 한다. Entry 50,000 / SL 49,000
    # (risk 1,000) / TP 53,000 (reward 3,000) -> RR 3.00; notional = 0.01 * 50,000 = 500.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-rich",
            stop_price=49_000.0,
            take_profit_price=53_000.0,
            leverage=5,
            initial_risk_cash=10.0,
        )
    )
    text = transport.texts[0]
    assert "손절 $49,000.00 (-2.00%)" in text
    assert "익절 $53,000.00 (+6.00%)" in text
    assert "RR 3.00" in text
    assert "1R = 10.00 USDT" in text
    assert "레버리지 5x" in text
    assert "명목 $500.00" in text


def test_entry_omits_lines_whose_facts_are_missing() -> None:
    # 0-A: a fact that is not available is OMITTED — never defaulted, guessed, or shown as 0.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-bare"))
    text = transport.texts[0]
    assert "손절" not in text
    assert "익절" not in text
    assert "RR" not in text
    assert "레버리지" not in text
    assert "1R" not in text
    assert "BTCUSDT" in text  # the known facts still render


def test_exit_shows_entry_price_hold_time_and_daily_total() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-rich-close",
            action=OrderAction.PROTECT,
            order_kind=OrderKind.STOP_MARKET,
            price=49_500.0,
            net_pnl=-25.0,
            net_r=-1.0,
            is_close=True,
            is_full_close=True,
            average_entry_price=50_000.0,
            opened_at=_NOW - timedelta(hours=3, minutes=12),
            daily_realized_pnl=-42.5,
        )
    )
    text = transport.texts[0]
    assert "진입 $50,000.00 → 청산 $49,500.00 (-1.00%)" in text
    assert "보유 3h 12m" in text
    assert "net -1.00R · -25.00 USDT" in text
    assert "당일 누적 -42.50 USDT" in text


def test_exit_zero_entry_price_does_not_divide_by_zero() -> None:
    # div0 guard: a zero/absent reference price omits the percentage instead of raising.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-zero",
            action=OrderAction.REDUCE,
            is_close=True,
            average_entry_price=0.0,
            net_pnl=1.0,
            net_r=0.1,
        )
    )
    text = transport.texts[0]
    assert "%" not in text  # no percentage rendered
    assert "청산 체결" in text


def test_nan_fields_never_reach_the_message() -> None:
    # NaN/inf must be filtered out entirely rather than printed as "nan"/"inf".
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-nan",
            stop_price=float("nan"),
            take_profit_price=float("inf"),
            initial_risk_cash=float("nan"),
        )
    )
    text = transport.texts[0]
    assert "nan" not in text.lower()
    assert "inf" not in text.lower()
    assert "손절" not in text
    assert "익절" not in text


def test_entry_stop_above_price_still_renders_without_raising() -> None:
    # A SHORT's stop sits ABOVE the fill; the percent is signed, and RR stays positive.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-short",
            position_side=Side.SHORT,
            stop_price=51_000.0,
            take_profit_price=47_000.0,
        )
    )
    text = transport.texts[0]
    assert "손절 $51,000.00 (+2.00%)" in text
    assert "익절 $47,000.00 (-6.00%)" in text
    assert "RR 3.00" in text


# ── event-time (KST) stamping ──────────────────────────────────────────────


def test_every_message_carries_the_event_time_in_kst() -> None:
    # _NOW = 2026-07-20 12:00 UTC -> 21:00 KST. A queued/retried alert must still say WHEN.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-clock"))
    assert "07-20 21:00:00 KST" in transport.texts[0]


def test_naive_observed_at_is_read_as_utc_not_dropped() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-naive", observed_at=datetime(2026, 7, 20, 12, 0)))
    assert "07-20 21:00:00 KST" in transport.texts[0]


def test_backdated_close_reports_no_hold_time_rather_than_negative() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(
        _fill(
            event_id="ev-skew",
            action=OrderAction.PROTECT,
            is_close=True,
            opened_at=_NOW + timedelta(hours=1),  # clock skew: "opened" after it closed
        )
    )
    assert "보유" not in transport.texts[0]


# ── lifecycle: startup / shutdown ──────────────────────────────────────────


def _startup(notifier, **kwargs) -> None:
    """Call notify_startup, then UNREGISTER its real atexit hook.

    A configured notifier arms a process-exit hook by design; leaving test-local notifiers armed
    would fire stray sends during interpreter teardown (harmless with a fake transport, but it
    pollutes the suite's exit). Tests that assert on the hook itself do not use this helper.
    """
    import atexit as _atexit

    notifier.notify_startup(**kwargs)
    _atexit.unregister(notifier._on_process_exit)


def test_startup_message_format() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    _startup(
        notifier,
        mode="shadow",
        symbols=("BTCUSDT", "ETHUSDT"),
        strategy_count=33,
        kill_snapshot=_snapshot(killed=False, reason=""),
        at=_NOW,
    )
    text = transport.texts[0]
    assert "봇 기동 — shadow" in text
    assert "07-20 21:00:00 KST" in text
    assert "심볼 2종 · BTCUSDT, ETHUSDT" in text
    assert "전략 33개" in text
    assert "킬스위치 정상" in text


def test_startup_reports_an_already_active_kill() -> None:
    # 재시작했는데 이미 잠긴 상태 — 기동 알림이 그 사실을 즉시 알려야 한다.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    _startup(
        notifier,
        mode="shadow",
        symbols=("BTCUSDT",),
        strategy_count=1,
        kill_snapshot=_snapshot(killed=True, reason="reducer_unavailable", epoch=3),
        at=_NOW,
    )
    text = transport.texts[0]
    assert "킬스위치 활성" in text
    assert "reducer_unavailable" in text
    assert "신규 진입 차단" in text


def test_shutdown_graceful_and_once_only() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.notify_shutdown("operator stop", graceful=True)
    notifier.notify_shutdown("second call", graceful=True)  # once-only
    assert len(transport.texts) == 1
    text = transport.texts[0]
    assert "봇 종료 (정상)" in text
    assert "operator stop" in text


def test_shutdown_abnormal_is_labelled() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.notify_shutdown("process exit", graceful=False)
    assert "봇 종료 (비정상)" in transport.texts[0]


def test_startup_arms_the_process_exit_hook_once() -> None:
    import atexit as _atexit

    registered = []
    original = _atexit.register
    _atexit.register = lambda fn, *a, **k: registered.append(fn) or fn
    try:
        transport = RecordingTransport()
        notifier = _notifier(transport)
        notifier.notify_startup(mode="shadow", at=_NOW)
        notifier.notify_startup(mode="shadow", at=_NOW)  # re-arm is idempotent
    finally:
        _atexit.register = original
    assert len(registered) == 1
    # The hook itself must report an UNANNOUNCED exit as abnormal.
    registered[0]()
    assert "봇 종료 (비정상)" in transport.texts[-1]


def test_unconfigured_notifier_skips_lifecycle_alerts() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport, token=None, chat_id=None)
    notifier.notify_startup(mode="shadow", at=_NOW)
    notifier.notify_shutdown("stop")
    assert transport.requests == []


# ── delivery-health visibility ─────────────────────────────────────────────


def test_send_failure_is_counted_and_logged_at_warning(caplog) -> None:
    transport = RecordingTransport(responses=[_http_error(500)])
    notifier = _notifier(transport)
    with caplog.at_level("WARNING", logger="auto_trade.storage.notify"):
        notifier.on_fill(_fill(event_id="ev-warn"))
    assert "telegram send FAILED" in caplog.text
    status = notifier.status()
    assert status.send_failures == 1
    assert status.consecutive_failures == 1
    assert status.sent_ok == 0
    assert status.last_failure_reason is not None


def test_consecutive_failures_escalate_to_error(caplog) -> None:
    transport = RecordingTransport(responses=[_http_error(500)] * 3)
    notifier = _notifier(transport)
    with caplog.at_level("WARNING", logger="auto_trade.storage.notify"):
        for index in range(3):
            notifier.on_fill(_fill(event_id=f"ev-down-{index}"))
    assert "telegram delivery is DOWN" in caplog.text
    assert notifier.status().consecutive_failures == 3


def test_success_resets_the_consecutive_failure_run() -> None:
    transport = RecordingTransport(responses=[_http_error(500), b'{"ok": true}'])
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-a"))
    notifier.on_fill(_fill(event_id="ev-b"))
    status = notifier.status()
    assert status.send_failures == 1
    assert status.sent_ok == 1
    assert status.consecutive_failures == 0


def test_queue_drop_is_logged_and_counted(caplog) -> None:
    # Saturate a capacity-1 queue with the worker never draining (no credentials-free stub needed:
    # the drain thread is blocked on a transport that never returns until we release it).
    release = threading.Event()

    def _blocking(request, timeout):
        release.wait(timeout=5.0)
        return b'{"ok": true}'

    notifier = TelegramNotifier(
        token="tkn", chat_id="chat", transport=_blocking, background=True, queue_capacity=1
    )
    try:
        with caplog.at_level("WARNING", logger="auto_trade.storage.notify"):
            for index in range(6):
                notifier.on_fill(_fill(event_id=f"ev-flood-{index}"))
            deadline = time.monotonic() + 3.0
            while notifier.status().dropped == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
        assert notifier.status().dropped > 0
        assert "ALERT DROPPED" in caplog.text
    finally:
        release.set()
        notifier.close()


def test_status_reports_unconfigured_layer() -> None:
    notifier = _notifier(RecordingTransport(), token=None, chat_id=None)
    status = notifier.status()
    assert status.configured is False
    assert status.sent_ok == 0
    assert status.dropped == 0


def test_no_credential_appears_in_status_or_messages() -> None:
    # 크레덴셜 비노출: neither the bot token nor the chat id may surface in any observable output.
    transport = RecordingTransport(responses=[OSError("boom super-secret-token oops")])
    notifier = _notifier(transport, token="super-secret-token", chat_id="secret-chat-id")
    notifier.on_fill(_fill(event_id="ev-secret"))
    status = notifier.status()
    assert "super-secret-token" not in (status.last_failure_reason or "")
    assert "secret-chat-id" not in (status.last_failure_reason or "")
    assert "***" in (status.last_failure_reason or "")
    for text in transport.texts:
        assert "super-secret-token" not in text
        assert "secret-chat-id" not in text


# ── dedup ──────────────────────────────────────────────────────────────────


def test_same_fill_event_dedups_to_one_send() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="dup"))
    notifier.on_fill(_fill(event_id="dup"))  # replay -> deduped
    assert len(transport.requests) == 1


# ── fail-soft (HTTP mock, no real network) ─────────────────────────────────


def test_failsoft_http_error_does_not_raise() -> None:
    transport = RecordingTransport(responses=[_http_error(500)])
    notifier = _notifier(transport)
    # Must not raise despite the transport error.
    notifier.on_fill(_fill(event_id="ev-fail"))
    assert len(transport.requests) == 1


def test_failsoft_telegram_not_ok_body() -> None:
    transport = RecordingTransport(responses=[b'{"ok": false, "description": "bad"}'])
    notifier = _notifier(transport)
    notifier.on_fill(_fill(event_id="ev-notok"))  # no raise
    assert len(transport.requests) == 1


# ── kill transition observation ────────────────────────────────────────────


def test_kill_transition_baseline_then_trip_then_clear() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    # First observation = baseline (no boot-state alert).
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    assert transport.requests == []
    # Trip -> one alert.
    notifier.observe_kill_state(_snapshot(killed=True, reason="daily_loss:2026-07-20", epoch=2))
    assert len(transport.texts) == 1
    assert "킬스위치 발동" in transport.texts[0]
    assert "daily_loss:2026-07-20" in transport.texts[0]
    # Clear -> a second alert.
    notifier.observe_kill_state(_snapshot(killed=False, reason="", epoch=2))
    assert len(transport.texts) == 2
    assert "킬스위치 해제" in transport.texts[1]


@pytest.mark.parametrize("reason", ("entry_rate:6/10m", "add_rate:24/10m"))
def test_both_freq_kill_axes_are_alerted_verbatim(reason) -> None:
    """KILL-1 소비자 회귀: 새 ``add_rate:`` 사유도 기존 축과 똑같이 알림에 실린다.

    알림 계층은 사유 문자열을 파싱하지 않고 그대로 싣는다(유일한 접두사 분기는 중복 방지용
    ``worker_critical:``). 새 네임스페이스가 조용히 삼켜지면 대표님이 차단 원인을 못 본다.
    """
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    notifier.observe_kill_state(_snapshot(killed=True, reason=reason, epoch=3))

    assert len(transport.texts) == 1
    assert reason in transport.texts[0]
    assert "신규 진입 차단" in transport.texts[0]
    assert "청산·손절 보호는 계속 동작" in transport.texts[0]


@pytest.mark.parametrize(
    "reason,manual_reason",
    (
        ("daily_loss:2026-07-27", ""),  # a promoted financial axis — it DOES liquidate
        ("", "manual:operator drill"),  # the operator full-exit channel
    ),
)
def test_a_flattening_kill_says_so_instead_of_entry_block_only(reason, manual_reason) -> None:
    """S2 (2026-07-27): 문구가 실제 거동과 반대면 대표님이 상황을 오판한다.

    Every kill alert used to end with the single sentence "신규 진입 차단 (청산·손절 보호는 계속 동작)".
    That was true when ``manual:`` was the only flattening reason and became a LIE the moment a
    financial axis could liquidate the book: 대표님 would read "진입만 막힘" on the phone while the
    manage tick was closing every position. The sentence is now derived from the kill policy itself.
    """
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    notifier.observe_kill_state(
        _snapshot(killed=True, reason=reason, epoch=4, manual_reason=manual_reason)
    )

    text = transport.texts[0]
    assert "전 포지션 청산" in text
    assert "청산·손절 보호는 계속 동작" not in text  # the entry-block-only sentence must be gone


def test_the_wording_tracks_the_policy_not_a_hardcoded_sentence() -> None:
    # §3-O consumer wiring: the alert asks the kill policy SSOT, so a reason that does NOT flatten
    # keeps the old sentence and one that does gets the liquidation sentence — from ONE source.
    from auto_trade.storage.kill import snapshot_demands_flatten
    from auto_trade.storage.notify import _kill_effect_line

    for reason, manual_reason in (
        ("drawdown:limit", ""),  # observed-only: no flatten authority
        ("entry_rate:9/10m", ""),  # code-hard vetoed
        ("reducer:unavailable", ""),  # system degradation
        ("daily_loss:2026-07-27", ""),  # flattens
        ("", "manual:panic"),  # flattens
    ):
        snapshot = _snapshot(
            killed=True, reason=reason, epoch=1, manual_reason=manual_reason
        )
        line = _kill_effect_line(snapshot)
        assert ("전 포지션 청산" in line) is snapshot_demands_flatten(snapshot)
        assert "신규 진입 차단" in line  # every active kill blocks entries, always


def test_boot_time_active_kill_alerts_on_first_observation() -> None:
    """REGRESSION (2026-07-20 outage): a kill ACTIVE on the very first observation must alert.

    That day the runtime tripped ``reducer_unavailable`` on its first kill tick, so the trip WAS
    the first observation. The old rule absorbed any first observation as the baseline, the alert
    was never sent, and the bot sat entry-blocked for a full day with 대표님 never notified.
    """
    transport = RecordingTransport()
    notifier = _notifier(transport)
    # No prior observation — the process starts (or trips) already blocked.
    notifier.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    assert len(transport.texts) == 1, "boot-time active kill must not be swallowed as baseline"
    text = transport.texts[0]
    assert "킬스위치 발동" in text
    assert "reducer_unavailable" in text
    assert "기동 시점 잠김 상태" in text  # labelled as a boot state, not a fresh trip


def test_boot_time_clear_kill_stays_silent() -> None:
    # The other half of the asymmetry: a healthy boot must NOT spam an all-clear message.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    assert transport.requests == []


def test_boot_time_active_kill_then_repeat_is_not_resent() -> None:
    # Spam guard survives the fix: the boot alert fires once, the unchanged state stays quiet.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    notifier.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    assert len(transport.requests) == 1


def test_boot_time_worker_critical_kill_alerts() -> None:
    # A worker_critical kill seen at boot has no matching notify_worker_death in THIS process
    # (the worker died before the restart), so nothing else would report it -> it must alert.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=True, reason="worker_critical:manage", epoch=9))
    assert len(transport.texts) == 1
    assert "worker_critical:manage" in transport.texts[0]


def test_kill_no_change_no_repeat() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    notifier.observe_kill_state(_snapshot(killed=True, reason="drawdown:limit", epoch=3))
    notifier.observe_kill_state(_snapshot(killed=True, reason="drawdown:limit", epoch=3))
    assert len(transport.requests) == 1  # the repeat is not re-sent


def test_worker_critical_kill_transition_skipped() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    # A worker_critical trip is the worker-death event (#4) — not a duplicate kill alert.
    notifier.observe_kill_state(_snapshot(killed=True, reason="worker_critical:manage", epoch=4))
    assert transport.requests == []


def test_manual_kill_labelled() -> None:
    # #1 axis split: a manual kill carries its reason on the ``manual_reason`` axis (kill_reason is
    # the metric axis). The notifier labels it as a manual kill and shows the manual reason.
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.observe_kill_state(_snapshot(killed=False, reason=""))
    notifier.observe_kill_state(
        _snapshot(killed=True, reason="", manual_reason="manual:by 대표님", epoch=5)
    )
    assert "수동 킬 발동" in transport.texts[0]
    assert "manual:by 대표님" in transport.texts[0]


# ── worker death ───────────────────────────────────────────────────────────


def test_worker_death_message_format() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.notify_worker_death("manage")
    text = transport.texts[0]
    assert "워커 사망" in text
    assert "manage" in text


def test_worker_death_dedups() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport)
    notifier.notify_worker_death("scan")
    notifier.notify_worker_death("scan")
    assert len(transport.requests) == 1


# ── low-level transport guards ─────────────────────────────────────────────


def test_send_429_retries_once_then_succeeds() -> None:
    transport = RecordingTransport(responses=[_http_error(429, retry_after=0), b'{"ok": true}'])
    outcome = send_telegram_message(
        base_url="https://api.telegram.org",
        token="t",
        chat_id="c",
        text="hi",
        transport=transport,
        timeout_seconds=1.0,
    )
    assert outcome.ok is True
    assert len(transport.requests) == 2  # original + one retry


def test_send_truncates_over_4096() -> None:
    long_text = "a" * 5000
    truncated = _truncate_for_telegram(long_text)
    assert len(truncated.encode("utf-16-le")) // 2 <= 4096
    assert truncated.endswith("…(truncated)")


def test_send_malformed_token_is_failsoft_and_redacted() -> None:
    def _raises(request, timeout):
        raise OSError("boom secret-tkn leaked")

    outcome = send_telegram_message(
        base_url="https://api.telegram.org",
        token="secret-tkn",
        chat_id="c",
        text="hi",
        transport=_raises,
        timeout_seconds=1.0,
        redact=lambda v: str(v).replace("secret-tkn", "***"),
    )
    assert outcome.ok is False
    assert "secret-tkn" not in (outcome.reason or "")
    assert "***" in (outcome.reason or "")


# ── background (fire-and-forget) delivery ──────────────────────────────────


def test_background_delivery_flushes() -> None:
    transport = RecordingTransport()
    notifier = _notifier(transport, background=True)
    assert notifier._background is True
    notifier.on_fill(_fill(event_id="bg-1"))
    notifier.flush(timeout=2.0)
    assert len(transport.requests) == 1
    assert "진입 체결" in transport.texts[0]
    notifier.close()


# ── durable sent-once ledger (cross-restart de-duplication) ────────────────
#
# The 2026-07-20 flood: 5 overnight restarts each re-announced the still-locked kill (the in-process
# ``_last_kill_key`` is None at boot, so every fresh process treated the same kill as a first
# observation). The durable ledger makes an alert send-once for the LIFE OF THE FACT, not the life of
# the process. Each test simulates a RESTART by constructing a NEW notifier against the SAME ledger
# file (a fresh process = empty in-memory dedup, shared durable state).


def _ledger_notifier(transport, ledger_path, *, background=False) -> TelegramNotifier:
    return TelegramNotifier(
        token="tkn",
        chat_id="chat",
        transport=transport,
        background=background,
        ledger_path=ledger_path,
    )


def test_same_kill_epoch_not_resent_across_restart(tmp_path) -> None:
    # REGRESSION (2026-07-20 flood): the SAME locked kill epoch, seen by 5 fresh processes, alerts
    # ONCE — not once per restart. This is the exact overnight bomb vector.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    for _restart in range(5):
        notifier = _ledger_notifier(transport, ledger)
        notifier.observe_kill_state(
            _snapshot(killed=True, reason="reducer_unavailable", epoch=7)
        )
    assert len(transport.requests) == 1, "a delivered kill must not re-send on every restart"
    assert "기동 시점 잠김 상태" in transport.texts[0]


def test_new_kill_epoch_still_alerts_after_restart(tmp_path) -> None:
    # The ledger suppresses only the SAME fact — a genuinely new kill (new epoch) must still fire.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    first = _ledger_notifier(transport, ledger)
    first.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    restarted = _ledger_notifier(transport, ledger)
    restarted.observe_kill_state(_snapshot(killed=True, reason="daily_loss", epoch=8))
    assert len(transport.requests) == 2  # epoch 7 once, epoch 8 once


def test_unsent_kill_refires_on_restart_outage_guard(tmp_path) -> None:
    # The claim is written only AFTER a successful send. A kill whose send FAILED was never
    # delivered, so it is NOT in the ledger and MUST fire again on the next boot — the 2026-07-20
    # silent-kill outage must never be re-introduced by the flood fix.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    failing = RecordingTransport(responses=[_http_error(500)])
    down = _ledger_notifier(failing, ledger)
    down.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=3))
    assert down.status().sent_ok == 0  # nothing delivered

    delivering = RecordingTransport()
    recovered = _ledger_notifier(delivering, ledger)
    recovered.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=3))
    assert len(delivering.requests) == 1, "an undelivered kill must re-fire after restart"


def test_delivered_fill_not_resent_but_new_fill_fires_across_restart(tmp_path) -> None:
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    first = _ledger_notifier(transport, ledger)
    first.on_fill(_fill(event_id="ev-1"))
    restarted = _ledger_notifier(transport, ledger)
    restarted.on_fill(_fill(event_id="ev-1"))  # replay across restart -> suppressed
    restarted.on_fill(_fill(event_id="ev-2"))  # a genuinely new fill -> fires
    assert len(transport.requests) == 2


def test_cross_restart_suppression_is_counted_and_logged(caplog) -> None:
    # 억제 흔적: a cross-restart suppression is a quiet drop (logger.info) + a status() counter,
    # never a silent one.
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        ledger = f"{tmp}/notify_sent_once.sqlite3"
        transport = RecordingTransport()
        first = _ledger_notifier(transport, ledger)
        first.on_fill(_fill(event_id="ev-dup"))
        with caplog.at_level("INFO", logger="auto_trade.storage.notify"):
            restarted = _ledger_notifier(transport, ledger)
            restarted.on_fill(_fill(event_id="ev-dup"))
        assert restarted.status().suppressed == 1
        assert "already delivered by a prior process" in caplog.text


def test_worker_death_always_fires_across_restart(tmp_path) -> None:
    # A worker death is a per-process event, NOT a durable fact: it must fire in every process it
    # occurs in. Suppressing it across restarts would be the silent-failure class this layer prevents.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    first = _ledger_notifier(transport, ledger)
    first.notify_worker_death("manage")
    restarted = _ledger_notifier(transport, ledger)
    restarted.notify_worker_death("manage")
    assert len(transport.requests) == 2


def test_rapid_restart_startup_rate_limited_but_later_window_alerts(tmp_path, monkeypatch) -> None:
    # Repeated boots inside one rate-limit window collapse to a single startup alert (the overnight
    # 5-restart storm); a boot in a later window announces normally.
    import atexit as _atexit

    from auto_trade.storage import notify as notify_mod

    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    window = notify_mod._STARTUP_RATE_LIMIT_WINDOW_SECONDS

    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(notify_mod.time, "time", lambda: clock["t"])
    # Three boots inside the SAME window.
    for _ in range(3):
        notifier = _ledger_notifier(transport, ledger)
        notifier.notify_startup(mode="shadow", at=_NOW)
        _atexit.unregister(notifier._on_process_exit)
    assert len(transport.requests) == 1, "rapid restarts share one startup alert"
    # A boot one window later.
    clock["t"] += window + 1.0
    notifier = _ledger_notifier(transport, ledger)
    notifier.notify_startup(mode="shadow", at=_NOW)
    _atexit.unregister(notifier._on_process_exit)
    assert len(transport.requests) == 2


def test_ledger_read_fault_degrades_to_send(tmp_path, monkeypatch) -> None:
    # fail-soft: if the ledger read raises, the layer SENDS (a duplicate is safer than a silent loss).
    import sqlite3 as _sqlite3

    from auto_trade.storage import notify as notify_mod

    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    first = _ledger_notifier(transport, ledger)
    first.on_fill(_fill(event_id="ev-1"))  # delivered + claimed

    def _boom(*_a, **_k):
        raise _sqlite3.OperationalError("db locked")

    restarted = _ledger_notifier(transport, ledger)
    # Force a read fault on the cross-restart suppression check.
    monkeypatch.setattr(restarted._ledger, "_connect", _boom)
    restarted.on_fill(_fill(event_id="ev-1"))
    assert len(transport.requests) == 2, "a ledger read fault must not suppress the alert"


def test_ledger_stores_no_credentials(tmp_path) -> None:
    # 크레덴셜 비노출: the durable file holds only alert KEYS + a timestamp — never the token/chat id.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    notifier = TelegramNotifier(
        token="super-secret-token",
        chat_id="secret-chat-id",
        transport=transport,
        background=False,
        ledger_path=ledger,
    )
    notifier.on_fill(_fill(event_id="ev-secret"))
    notifier.observe_kill_state(_snapshot(killed=True, reason="daily_loss", epoch=2))
    raw = ledger.read_bytes()
    assert b"super-secret-token" not in raw
    assert b"secret-chat-id" not in raw


def test_ledger_prune_bounds_growth(tmp_path, monkeypatch) -> None:
    # Retention keeps the ledger from growing without bound: rows older than the retention window are
    # pruned at each process boot. A key claimed 40 days ago (> 30d retention) is gone after reopen;
    # a fresh one survives. Age-pruning is safe because a kill epoch / fill event_id is monotonic —
    # a pruned old key can never recur, so pruning never makes an already-sent alert re-send.
    from auto_trade.storage import notify as notify_mod
    from auto_trade.storage.notify import _SentOnceLedger

    path = tmp_path / "l.sqlite3"
    ledger = _SentOnceLedger(path)  # default 30-day retention
    monkeypatch.setattr(notify_mod.time, "time", lambda: 1_000_000.0)  # 40 days ago-ish
    ledger.mark_claimed("kill:ancient")
    monkeypatch.setattr(notify_mod.time, "time", lambda: 1_000_000.0 + 40 * 86400.0)
    ledger.mark_claimed("kill:recent")
    assert ledger.already_claimed("kill:ancient") is True  # both present before reopen
    assert ledger.already_claimed("kill:recent") is True
    # A fresh construction over the same file prunes on start (each process boot bounds it).
    reopened = _SentOnceLedger(path)
    assert reopened.already_claimed("kill:ancient") is False  # > 30d old -> pruned (bounded)
    assert reopened.already_claimed("kill:recent") is True  # within window -> kept


def test_background_ledger_marks_on_drain_and_dedups_across_restart(tmp_path) -> None:
    # Locks the THREADED claim path: durable_key must survive the queue tuple and mark_claimed must
    # fire from the drain worker AFTER a successful send, so a restart (fresh notifier, same file)
    # then suppresses the re-observed kill.
    ledger = tmp_path / "notify_sent_once.sqlite3"
    transport = RecordingTransport()
    first = _ledger_notifier(transport, ledger, background=True)
    first.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    first.flush(timeout=2.0)
    first.close()
    assert len(transport.requests) == 1
    restarted = _ledger_notifier(transport, ledger, background=True)
    restarted.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    restarted.flush(timeout=2.0)
    restarted.close()
    assert len(transport.requests) == 1, "background path must mark on drain -> restart suppresses"
    assert restarted.status().suppressed == 1


def test_notifier_without_ledger_keeps_in_process_dedup_only(tmp_path) -> None:
    # Backward compatibility: no ledger_path -> the historical in-process-only behaviour. A "restart"
    # (fresh notifier, no shared durable state) re-sends, since there is nothing durable to consult.
    transport = RecordingTransport()
    first = _notifier(transport)  # no ledger_path
    first.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    second = _notifier(transport)
    second.observe_kill_state(_snapshot(killed=True, reason="reducer_unavailable", epoch=7))
    assert len(transport.requests) == 2  # no durable memory -> each fresh process re-announces
