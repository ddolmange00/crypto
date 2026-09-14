"""관리 알림 — 스톱이 리스크 경계를 넘을 때만 텔레그램으로 (2026-07-22).

대표님: "관리되는게 텔레그램으로 알림도 안오고" → "텔레그램 관리 알림도 붙여".

청산은 이미 보인다(체결 → ``on_fill``, 실측 발송 원장 fill 109건). 안 보이던 것은 **거래를
동반하지 않는 관리** = 스톱 래칫이다. 이 파일이 잠그는 것:

1. 진입가라는 **자연 경계**를 넘을 때만 알린다(본절 확보 / 이익 확정) — 임의 임계 0.
2. 같은 구간 안의 미세 조정은 **침묵**한다. 관리 결정은 수만 건이라 전부 쏘면 채널이 죽는다.
3. 알림 실패가 보호 경로를 절대 방해하지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.storage.notify import TelegramNotifier
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 22, 3, 0, tzinfo=timezone.utc)
ENTRY = 100.0


class _Notifier(TelegramNotifier):
    """실제 전송 대신 메시지를 모으는 대역 — 포맷/게이트 로직은 그대로 탄다."""

    def __init__(self) -> None:
        super().__init__(token="t", chat_id="c", background=False)
        self.sent: list[tuple[str, str]] = []

    @property
    def configured(self) -> bool:
        return True

    def _enqueue(self, dedup_key, message, *, durable=False):  # type: ignore[override]
        self.sent.append((dedup_key, message))


def _move(notifier, *, new_stop, previous_stop=None, side=Side.LONG, entry=ENTRY):
    notifier.on_stop_moved(
        position_id="scn-1:leg1",
        symbol="BTCUSDT",
        side=side,
        entry_price=entry,
        previous_stop=previous_stop,
        new_stop=new_stop,
        situation="trend_alive",
        observed_at=NOW,
    )


def test_crossing_into_breakeven_alerts() -> None:
    """더 이상 잃지 않게 된 순간 — 운영자가 폰으로 받고 싶은 두 순간 중 하나."""
    n = _Notifier()
    _move(n, previous_stop=98.0, new_stop=ENTRY)

    assert len(n.sent) == 1
    assert "본절 확보" in n.sent[0][1]


def test_crossing_into_profit_alerts() -> None:
    n = _Notifier()
    _move(n, previous_stop=ENTRY, new_stop=101.0)

    assert len(n.sent) == 1
    key, message = n.sent[0]
    assert "이익 확정" in message
    assert "profit_locked" in key
    # 확보 폭은 순수 산술(진입가 대비) — 봇 재판정이 아니다.
    assert "+1.00%" in message


def test_micro_moves_inside_the_same_band_are_silent() -> None:
    """THE SPAM LOCK: 트레일은 매 tick 스톱을 조금씩 옮긴다. 같은 구간이면 침묵해야 한다.

    이걸 안 지키면 대표님이 채널을 무시하게 되고, 그건 침묵보다 나쁘다.
    """
    n = _Notifier()
    for stop in (95.0, 96.0, 97.0, 98.5, 99.9):  # 전부 at_risk 구간
        _move(n, previous_stop=stop - 0.5, new_stop=stop)

    assert n.sent == []


def test_profit_band_ratchet_alerts_once_not_every_tick() -> None:
    """이익 구간에 들어간 뒤 계속 조여도 추가 알림은 없다(구간 전이가 없으므로)."""
    n = _Notifier()
    _move(n, previous_stop=ENTRY, new_stop=101.0)
    for stop in (101.5, 102.0, 103.0):
        _move(n, previous_stop=stop - 0.5, new_stop=stop)

    assert len(n.sent) == 1


@pytest.mark.parametrize(
    "side,at_risk,breakeven,profit",
    [
        (Side.LONG, 98.0, ENTRY, 102.0),
        (Side.SHORT, 102.0, ENTRY, 98.0),
    ],
)
def test_bands_are_side_correct(side, at_risk, breakeven, profit) -> None:
    """숏은 방향이 뒤집힌다 — 진입가 아래 스톱이 이익 확정이다."""
    assert TelegramNotifier._stop_band(side, ENTRY, at_risk) == "at_risk"
    assert TelegramNotifier._stop_band(side, ENTRY, breakeven) == "breakeven"
    assert TelegramNotifier._stop_band(side, ENTRY, profit) == "profit_locked"


def test_unknown_prices_produce_no_alert_and_no_guess() -> None:
    """진입가나 스톱을 못 구하면 구간을 지어내지 않는다 — 조용히 아무것도 안 보낸다."""
    assert TelegramNotifier._stop_band(Side.LONG, None, 100.0) is None
    assert TelegramNotifier._stop_band(Side.LONG, 100.0, None) is None
    assert TelegramNotifier._stop_band(Side.LONG, float("nan"), 100.0) is None

    n = _Notifier()
    _move(n, previous_stop=98.0, new_stop=101.0, entry=None)
    assert n.sent == []


def test_a_notifier_fault_never_escapes() -> None:
    """FAIL-SOFT LOCK: 알림은 보호 경로에 얹혀 있다 — 어떤 실패도 밖으로 새면 안 된다."""

    class _Boom(_Notifier):
        def _enqueue(self, *a, **kw):
            raise RuntimeError("telegram down")

    _move(_Boom(), previous_stop=98.0, new_stop=ENTRY)  # 예외가 새면 이 줄에서 실패


def test_an_unconfigured_notifier_is_silent() -> None:
    """크레덴셜 없는 배포에서는 완전히 무동작(기존 거동 불변)."""

    class _Inert(_Notifier):
        @property
        def configured(self) -> bool:
            return False

    n = _Inert()
    _move(n, previous_stop=98.0, new_stop=ENTRY)
    assert n.sent == []
