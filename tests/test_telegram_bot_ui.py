"""IMP-294: Telegram 고정 버튼판(persistent reply keyboard) + 라벨매핑 + setMyCommands.

네트워크 없이 _dispatch / send 동작 검증 (send 캡처로 reply_markup 확인).
"""
from __future__ import annotations

import json

import pytest

from engine.infra.notify.telegram_bot import TelegramCommandBot


_KEYBOARD = {"keyboard": [[{"text": "📊 상태"}]], "is_persistent": True, "resize_keyboard": True}
_LABEL_MAP = {"📊 상태": "/status", "🚨 KILL": "/kill"}


def _make_bot():
    bot = TelegramCommandBot(token="T", allowed_chat_id="999")
    bot.configure_ui(
        keyboard=_KEYBOARD,
        label_map=_LABEL_MAP,
        keyboard_commands=["start", "help", "keyboard"],
    )
    return bot


def _capture_send(bot):
    sent = []

    def fake_send(text, chat_id=None, reply_markup=None):
        sent.append({"text": text, "chat_id": chat_id, "reply_markup": reply_markup})
        return True

    bot.send = fake_send  # type: ignore[assignment]
    return sent


def _msg(text):
    return {"update_id": 1, "message": {"chat": {"id": 999}, "text": text}}


def test_button_label_maps_to_command():
    """버튼 라벨 '📊 상태' 탭 → /status 핸들러 디스패치."""
    bot = _make_bot()
    called = {}

    def _status(m):
        called["hit"] = True
        return "상태 OK"

    bot.register("status", _status)
    sent = _capture_send(bot)
    bot._dispatch(_msg("📊 상태"))
    assert called.get("hit") is True
    assert sent and sent[0]["text"] == "상태 OK"


def test_unmapped_nonslash_text_ignored():
    """매핑 안 된 일반 텍스트는 무시(명령 아님)."""
    bot = _make_bot()
    sent = _capture_send(bot)
    bot._dispatch(_msg("그냥 잡담"))
    assert sent == []


def test_keyboard_attached_on_configured_command():
    """start/help/keyboard 응답엔 키보드 재첨부."""
    bot = _make_bot()
    bot.register("help", lambda m: "도움말")
    sent = _capture_send(bot)
    bot._dispatch(_msg("/help"))
    assert sent[0]["reply_markup"] == _KEYBOARD


def test_keyboard_not_attached_on_regular_command():
    """일반 명령(status) 응답엔 키보드 미첨부(스팸 방지)."""
    bot = _make_bot()
    bot.register("status", lambda m: "상태")
    sent = _capture_send(bot)
    bot._dispatch(_msg("/status"))
    assert sent[0]["reply_markup"] is None


def test_keyboard_attached_on_unknown_command_recovery():
    """알 수 없는 명령 응답엔 키보드 재첨부(복구)."""
    bot = _make_bot()
    sent = _capture_send(bot)
    bot._dispatch(_msg("/nonexistent"))
    assert sent[0]["reply_markup"] == _KEYBOARD


def test_label_map_command_passes_through_dispatcher_args():
    """라벨→/kill 매핑 후 정상 핸들러로 (인자 파싱 정상)."""
    bot = _make_bot()
    seen = {}

    def _kill(m):
        seen["args"] = m.get("_args")
        return "kill OK"

    bot.register("kill", _kill)
    sent = _capture_send(bot)
    bot._dispatch(_msg("🚨 KILL"))
    assert sent[0]["text"] == "kill OK"
    assert seen.get("args") == []


def test_unauthorized_chat_ignored_even_with_label():
    """허용 chat 외 메시지는 라벨이어도 무시."""
    bot = _make_bot()
    sent = _capture_send(bot)
    bot._dispatch({"update_id": 1, "message": {"chat": {"id": 111}, "text": "📊 상태"}})
    assert sent == []


# ─── #20 미러 스윕: 보안 게이트 fail-CLOSED + token redaction (Codex S1) ───

@pytest.mark.parametrize("allowed", ["", "   "])
def test_empty_allowlist_fails_closed(allowed):
    """빈/공백 allowed_chat_id → 어떤 chat 도 명령 미실행(fail-CLOSED).

    chat_id allowlist 는 kill-switch 토글(/kill,/killoff,/killall)·/stop 의 *유일* 게이트.
    class 단독 재사용(테스트·리팩터)에서 빈 allowlist 가 fail-OPEN 되면 안 됨(#20 Codex).
    """
    bot = TelegramCommandBot(token="T", allowed_chat_id=allowed)
    _capture_send(bot)
    called = []
    bot.register("kill", lambda m: called.append(1) or "killed")
    # ① 임의 chat ② chat.id 누락(→"") 둘 다 거부돼야 함(과거엔 ② 가 ""==""로 fail-OPEN)
    bot._dispatch({"update_id": 1, "message": {"chat": {"id": 999}, "text": "/kill"}})
    bot._dispatch({"update_id": 2, "message": {"chat": {}, "text": "/kill"}})
    assert called == [], f"빈 allowlist({allowed!r})에서 명령 실행 = fail-OPEN"


def test_allowlist_strips_whitespace_no_owner_lockout():
    """env 의 우발적 양끝 공백이 owner 를 잠그지 않게 strip 매칭(#20)."""
    bot = TelegramCommandBot(token="T", allowed_chat_id="  123456  ")
    _capture_send(bot)
    called = []
    bot.register("status", lambda m: called.append(1) or "ok")
    bot._dispatch({"update_id": 1, "message": {"chat": {"id": 123456}, "text": "/status"}})
    assert called == [1], "공백 패딩 allowed_chat_id 가 실 chat id 와 매칭돼야(owner lockout 방지)"


def test_token_redacted_in_logs(caplog, monkeypatch):
    """malformed token/api_base 예외가 raw 로깅될 때 token 마스킹(#20 Codex S1 재현).

    scheme 없는 base→ValueError('unknown url type: <full-url>') / malformed token→
    http.client.InvalidURL 가 token-bearing URL 을 str() 에 담는다 → 그 예외를 그대로
    logger.warning 하면 token 누수. _redact 가 self._token 을 '***' 로 치환해야 함.
    """
    import engine.infra.notify.telegram_bot as tb

    TOKEN = "123456:SECRET_TOKEN_VALUE"
    bot = tb.TelegramCommandBot(token=TOKEN, allowed_chat_id="999")

    def _boom(*a, **k):
        raise ValueError(f"unknown url type: 'api.telegram.org/bot{TOKEN}/sendMessage'")

    monkeypatch.setattr(tb, "urlopen", _boom)
    with caplog.at_level("WARNING"):
        ok = bot.send("hi")
    assert ok is False
    blob = " ".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in blob, f"token 이 로그로 누수됨: {blob}"
    assert "***" in blob
