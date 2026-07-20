"""Unit tests for the minimal V3 Telegram notifier (infra/notify.py).

Covers the four contract pillars — message FORMAT, DEDUP, FAIL-SOFT (HTTP mock, no real
network), silent NO-OP when credentials are unset — plus the kill-transition observer, the
worker-death alert, the low-level 429 retry / 4096 truncate guards, and the background
(fire-and-forget) delivery path.
"""

from __future__ import annotations

import email.message
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qs

import pytest

from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.infra.effect_store import RecordedFill
from auto_trade.infra.kill import AuthorityVersionSnapshot
from auto_trade.infra.notify import (
    TelegramNotifier,
    _truncate_for_telegram,
    send_telegram_message,
)
from auto_trade.strategy.models import Side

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
