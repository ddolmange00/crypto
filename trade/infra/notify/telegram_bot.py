"""Telegram bot engine: long polling + command dispatcher.

Handles incoming commands and dispatches responses. Intentionally uses
only the standard library (urllib) so no extra dependencies are needed.

Commands:
    /start      — welcome + current status
    /help       — command list
    /bias       — daily directional bias report (live data)
    /scan       — run market scan right now
    /positions  — open positions + unrealized P&L
    /status     — bot health: balance, session, last signal time
    /stop       — gracefully stop the bot loop
"""

from __future__ import annotations

import html
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from trade.infra.notify.telegram import send_telegram_message

logger = logging.getLogger(__name__)

CommandHandler = Callable[[dict], Optional[str]]

_DEFAULT_TIMEOUT = 30   # long-poll timeout seconds
_RETRY_SLEEP = 5        # seconds to wait after a polling error


class TelegramCommandBot:
    """Minimal Telegram Bot API long-polling client.

    Usage:
        bot = TelegramCommandBot(token, chat_id)
        bot.register("/help", handle_help)
        bot.start_polling()   # blocks current thread
    """

    def __init__(
        self,
        token: str,
        allowed_chat_id: str,
        api_base: str = "https://api.telegram.org",
    ) -> None:
        self._token = token
        # allowlist 는 strip 저장: 빈/공백이면 _dispatch 가 fail-CLOSED(전부 거부),
        # 또 env 의 우발적 양끝 공백으로 owner 가 잠기지 않게(#20).
        self._allowed_chat_id = str(allowed_chat_id).strip()
        self._api_base = api_base.rstrip("/")          # sendMessage SSOT 용 base(무 /bot 접미사)
        self._base = f"{self._api_base}/bot{token}"
        self._handlers: Dict[str, CommandHandler] = {}
        self._offset = 0
        self._running = False
        self._lock = threading.Lock()
        # IMP-294: persistent reply keyboard (고정 버튼판) + 라벨→명령 매핑.
        self._keyboard: Optional[dict] = None       # ReplyKeyboardMarkup dict
        self._label_map: Dict[str, str] = {}         # "📊 상태" → "/status"
        self._keyboard_cmds: set = set()             # 이 명령 응답엔 키보드 재첨부

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, command: str, handler: CommandHandler) -> None:
        self._handlers[command.lower().lstrip("/")] = handler

    def configure_ui(
        self,
        *,
        keyboard: Optional[dict] = None,
        label_map: Optional[Dict[str, str]] = None,
        keyboard_commands: Optional[List[str]] = None,
    ) -> None:
        """IMP-294: 고정 버튼판(ReplyKeyboardMarkup) + 버튼라벨→명령 매핑 설정.

        keyboard: ReplyKeyboardMarkup dict (is_persistent/resize_keyboard 권장).
        label_map: {버튼라벨: "/command"} — 버튼 탭은 라벨 텍스트로 오므로 명령으로 정규화.
        keyboard_commands: 이 명령들의 응답에 키보드를 재첨부(예: start/help/keyboard).
        """
        if keyboard is not None:
            self._keyboard = keyboard
        if label_map is not None:
            self._label_map = dict(label_map)
        if keyboard_commands is not None:
            self._keyboard_cmds = {c.lower().lstrip("/") for c in keyboard_commands}

    def set_my_commands(
        self,
        commands: List[Dict[str, str]],
        scope: Optional[dict] = None,
    ) -> bool:
        """IMP-294: '/' 메뉴(setMyCommands) 채우기. command 에 slash 넣지 않음."""
        url = f"{self._base}/setMyCommands"
        payload: Dict[str, str] = {"commands": json.dumps(commands, ensure_ascii=False)}
        if scope is not None:
            payload["scope"] = json.dumps(scope, ensure_ascii=False)
        try:
            req = Request(url, data=urlencode(payload).encode(), method="POST")
            with urlopen(req, timeout=10) as resp:
                return json.loads(resp.read()).get("ok") is True
        except Exception as exc:  # noqa: BLE001
            logger.warning("set_my_commands failed: %s", self._redact(exc))
            return False

    # ------------------------------------------------------------------
    # Polling loop
    # ------------------------------------------------------------------

    def start_polling(self) -> None:
        """Block the current thread and poll for updates."""
        self._delete_webhook()
        self._running = True
        logger.info("Telegram polling started")
        while self._running:
            try:
                updates = self._get_updates(timeout=_DEFAULT_TIMEOUT)
                for update in updates:
                    self._offset = update["update_id"] + 1
                    self._dispatch(update)
            except (URLError, HTTPError, OSError) as exc:
                logger.warning("Polling error: %s — retrying in %ds", self._redact(exc), _RETRY_SLEEP)
                time.sleep(_RETRY_SLEEP)
            except Exception as exc:  # noqa: BLE001
                logger.error("Unexpected polling error: %s", self._redact(exc))
                time.sleep(_RETRY_SLEEP)

    def stop(self) -> None:
        self._running = False

    def _redact(self, value: object) -> str:
        """token 이 예외 문자열로 로그에 새지 않게 마스킹(#20 Codex S1 재현).

        scheme 없는 api_base → ValueError('unknown url type: <full-url>'), malformed
        token(공백/제어문자) → http.client.InvalidURL 가 token-bearing URL/path 를
        str() 에 담는다 → 그 예외를 raw 로깅하면 token 누수. self._token 을 마스킹.
        """
        text = str(value)
        if self._token:
            text = text.replace(self._token, "***")
        return text

    # ------------------------------------------------------------------
    # Message sending
    # ------------------------------------------------------------------

    def _urlopen_transport(self, request: Request, timeout_seconds: float) -> bytes:
        """모듈-level ``urlopen`` 경유 전송(테스트 monkeypatch 가능). SSOT 가 호출."""
        with urlopen(request, timeout=timeout_seconds) as resp:  # nosec B310
            return resp.read()

    def send(
        self,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[dict] = None,
    ) -> bool:
        # 저수준 전송 SSOT 경유(429 backoff·4096 truncate·fail-soft 공유). 반환 계약(bool) 보존.
        target = chat_id or self._allowed_chat_id
        outcome = send_telegram_message(
            base_url=self._api_base,
            token=self._token,
            chat_id=target,
            text=text,
            transport=self._urlopen_transport,
            timeout_seconds=10.0,
            reply_markup=reply_markup,
            redact=self._redact,
        )
        if not outcome.ok:
            logger.warning("send() failed: %s", outcome.reason)
        return outcome.ok

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _delete_webhook(self) -> None:
        """Webhook 삭제 — getUpdates 폴링 시작 전 409 Conflict 예방."""
        url = f"{self._base}/deleteWebhook?drop_pending_updates=false"
        try:
            req = Request(url, headers={"User-Agent": "CryptoProject/1.0"})
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
            if data.get("ok"):
                logger.info("Webhook cleared (ready for getUpdates polling)")
        except Exception as exc:  # noqa: BLE001
            logger.warning("deleteWebhook failed (continuing anyway): %s", self._redact(exc))

    def _get_updates(self, timeout: int = 30) -> List[dict]:
        params = urlencode({"offset": self._offset, "timeout": timeout, "limit": 10})
        url = f"{self._base}/getUpdates?{params}"
        req = Request(url, headers={"User-Agent": "CryptoProject/1.0"})
        with urlopen(req, timeout=timeout + 5) as resp:
            data = json.loads(resp.read())
        if not data.get("ok"):
            return []
        return data.get("result", [])

    def _dispatch(self, update: dict) -> None:
        message = update.get("message") or update.get("edited_message")
        if not message:
            return

        chat_id = str(message.get("chat", {}).get("id", ""))
        text = (message.get("text") or "").strip()

        # Security: only respond to the configured chat. 빈 allowlist → fail-CLOSED
        # (전부 거부) — class 단독 재사용 시 빈 allowed_chat_id 의 fail-OPEN 차단(#20 Codex).
        if not self._allowed_chat_id or chat_id != self._allowed_chat_id:
            logger.debug("Ignored message from unauthorized chat %s", chat_id)
            return

        # IMP-294: 고정 버튼판 탭은 라벨 텍스트로 도착 → 명령으로 정규화.
        mapped = self._label_map.get(text)
        if mapped:
            text = mapped

        if not text.startswith("/"):
            return

        parts = text.split()
        command = parts[0].lstrip("/").lower()
        # Strip @botname suffix
        if "@" in command:
            command = command.split("@")[0]

        # 파싱된 인자를 메시지에 주입 (핸들러에서 재파싱 불필요)
        message["_args"] = [p for p in parts[1:] if not p.startswith("@")]

        handler = self._handlers.get(command)
        if handler is None:
            # IMP-294: 알 수 없는 명령 응답에도 키보드 재첨부(사라졌을 때 복구).
            self.send(
                f"❓ 알 수 없는 명령어: <code>/{html.escape(command)}</code>\n"
                "/help 로 명령어 목록 확인",
                chat_id=chat_id,
                reply_markup=self._keyboard,
            )
            return

        # IMP-294: start/help/keyboard 등 응답엔 고정 버튼판 재첨부.
        markup = self._keyboard if command in self._keyboard_cmds else None
        try:
            reply = handler(message)
            if reply:
                self.send(reply, chat_id=chat_id, reply_markup=markup)
        except Exception as exc:  # noqa: BLE001
            logger.error("Handler /%s error: %s", command, self._redact(exc))
            self.send(f"⚠️ 처리 중 오류 발생: {html.escape(self._redact(exc)[:200])}", chat_id=chat_id)
