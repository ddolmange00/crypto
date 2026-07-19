"""Telegram entry notifications.

The notifier is safe by default: if credentials are absent or Telegram is
disabled, calls become explicit no-ops instead of raising inside execution.
"""

from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from config.settings import Settings
from trade.entry.executor import ExecutionReport
from trade.strategy.engines.trend_pullback import TradeSignal

if TYPE_CHECKING:
    from trade.manage.position_monitor import PositionUpdate


Transport = Callable[[Request, float], bytes]


@dataclass(frozen=True)
class NotificationResult:
    sent: bool
    skipped: bool = False
    reason: Optional[str] = None


# ---------------------------------------------------------------------------
# 저수준 sendMessage 전송 SSOT (TelegramNotifier + TelegramCommandBot 공유)
# ---------------------------------------------------------------------------
# 신뢰성 가드(429 backoff·4096 truncate·fail-soft)를 한 곳에 두어 두 클라이언트가
# 동일한 전송 규율을 공유한다. 각 클라이언트는 이 함수 결과를 자기 반환 계약으로
# 어댑트한다 (Notifier=NotificationResult, CommandBot=bool) — 계약은 호출부 회귀
# 방지를 위해 보존.
_TELEGRAM_MAX_UTF16 = 4096          # Telegram 메시지 길이 상한 (UTF-16 code unit)
_TRUNC_SUFFIX = "…(truncated)"
_MAX_SEND_ATTEMPTS = 2              # 최초 1회 + 429 재시도 1회 (무한 재시도 금지)
_MAX_RETRY_WAIT_SECONDS = 3.0       # 429 backoff 총 대기 상한 (매매 루프 블로킹 방지)
_DEFAULT_RETRY_BACKOFF = 1.0        # 429 인데 retry_after 헤더/본문 부재 시 기본 대기


@dataclass(frozen=True)
class _SendOutcome:
    ok: bool
    reason: Optional[str] = None


def _utf16_units(text: str) -> int:
    """Telegram 이 세는 길이 = UTF-16 code unit 수 (surrogate pair = 2 units)."""
    return len(text.encode("utf-16-le")) // 2


def _truncate_for_telegram(text: str) -> str:
    """4096 UTF-16 code unit 초과 시 codepoint 경계 안전 truncate + 표기.

    - Python str 슬라이싱은 codepoint(멀티바이트) 경계에서만 잘리므로 문자 깨짐 없음.
    - 예산을 UTF-16 기준으로 재므로 이모지(surrogate pair)가 많아도 상한 위반 없음.
    - HTML parse_mode 에서 잘린 조각이 미완성 태그(``<b …``)를 만들어 400(parse) 을
      유발하지 않도록 dangling ``<`` 제거.
    """
    if _utf16_units(text) <= _TELEGRAM_MAX_UTF16:
        return text
    budget = _TELEGRAM_MAX_UTF16 - _utf16_units(_TRUNC_SUFFIX)
    if budget <= 0:  # suffix < 4096 이라 실제 도달 불가 — 방어적.
        return _TRUNC_SUFFIX
    # UTF-16 예산에 맞는 최대 codepoint prefix 를 이분 탐색.
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _utf16_units(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    head = text[:lo]
    if head.rfind("<") > head.rfind(">"):
        head = head[: head.rfind("<")]
    return head + _TRUNC_SUFFIX


def _retry_after_seconds(exc: HTTPError) -> Optional[float]:
    """429 응답의 retry_after(초) 추출 — 헤더 우선, 없으면 JSON 본문 ``parameters``."""
    try:
        headers = getattr(exc, "headers", None)
        raw = headers.get("Retry-After") if headers is not None else None
        if raw is not None:
            return float(raw)
    except (TypeError, ValueError, AttributeError):
        pass
    try:
        body = exc.read()
        if body:
            parsed = json.loads(body.decode("utf-8"))
            retry_after = (parsed.get("parameters") or {}).get("retry_after")
            if retry_after is not None:
                return float(retry_after)
    except Exception:  # noqa: BLE001 — retry_after 추출 실패는 무시(기본 backoff 사용)
        pass
    return None


def send_telegram_message(
    *,
    base_url: str,
    token: str,
    chat_id: str,
    text: str,
    transport: "Transport",
    timeout_seconds: float,
    reply_markup: Optional[dict] = None,
    redact: Optional[Callable[[object], str]] = None,
) -> _SendOutcome:
    """저수준 sendMessage 전송 SSOT (POST + 신뢰성 가드 + fail-soft).

    - 429: retry_after 를 존중해 backoff 후 **1회만** 재시도(총 대기
      ``_MAX_RETRY_WAIT_SECONDS`` 상한 — 매매 루프 블로킹 방지).
    - 4096 초과: codepoint 경계 안전 truncate.
    - 어떤 실패도 예외를 전파하지 않음(알림 실패가 매매 루프를 죽이지 않도록).
    """
    _redact = redact or (lambda v: str(v))
    text = _truncate_for_telegram(text)
    url = f"{base_url.rstrip('/')}/bot{token}/sendMessage"
    fields = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if reply_markup is not None:
        fields["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    payload = urlencode(fields).encode("utf-8")

    for attempt in range(1, _MAX_SEND_ATTEMPTS + 1):
        try:
            # Request 생성도 try 안: malformed token → InvalidURL 가 여기서 raise 되면
            # no-raise 계약 위반 + caller 로 token-URL 전파. 잡아서 실패 결과로 반환.
            request = Request(url, data=payload, method="POST")
            raw = transport(request, timeout_seconds)
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except HTTPError as exc:
            if exc.code == 429 and attempt < _MAX_SEND_ATTEMPTS:
                wait = _retry_after_seconds(exc)
                wait = _DEFAULT_RETRY_BACKOFF if wait is None else wait
                time.sleep(max(0.0, min(wait, _MAX_RETRY_WAIT_SECONDS)))
                continue
            return _SendOutcome(ok=False, reason=f"Telegram HTTP {exc.code}")
        except (URLError, TimeoutError, OSError) as exc:
            return _SendOutcome(ok=False, reason=f"Telegram network error: {_redact(exc)}")
        except json.JSONDecodeError:
            return _SendOutcome(ok=False, reason="Telegram returned non-JSON response")
        except Exception as exc:  # noqa: BLE001 — Request 생성 ValueError/InvalidURL: no-raise 계약 유지 + token 마스킹
            return _SendOutcome(ok=False, reason=f"Telegram send error: {_redact(exc)}")

        if data.get("ok") is True:
            return _SendOutcome(ok=True)
        description = data.get("description") or "Telegram sendMessage failed"
        return _SendOutcome(ok=False, reason=str(description))

    # 모든 시도가 429 (재시도 후에도) — 마지막 사유 반환. (루프 구조상 위 else 로 이미 반환됨.)
    return _SendOutcome(ok=False, reason="Telegram HTTP 429")


class TelegramNotifier:
    def __init__(
        self,
        settings: Settings,
        transport: Optional[Transport] = None,
        timeout_seconds: float = 8.0,
    ) -> None:
        self._settings = settings
        self._transport = transport or self._default_transport
        self._timeout_seconds = timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(
            self._settings.telegram_enabled
            and self._settings.telegram_bot_token
            and self._settings.telegram_chat_id
        )

    def send_entry_alert(
        self,
        signal: TradeSignal,
        report: ExecutionReport,
        *,
        mode: str,
        position: object = None,
    ) -> NotificationResult:
        if not self.configured:
            return NotificationResult(
                sent=False,
                skipped=True,
                reason="Telegram disabled or credentials missing",
            )
        text = self._format_entry_message(signal, report, mode=mode, position=position)
        return self._send_message(text)

    def send_daily_bias(self, bias_report: object) -> NotificationResult:
        """Send the daily directional bias morning briefing."""
        if not self.configured:
            return NotificationResult(sent=False, skipped=True, reason="Telegram not configured")
        if hasattr(bias_report, "to_telegram_message"):
            text = bias_report.to_telegram_message()
        else:
            text = str(bias_report)
        return self._send_message(text)

    def send_position_update(self, update: "PositionUpdate") -> NotificationResult:
        """포지션 업데이트 알림 (TP1 도달/트레일링SL/승격/추매/SL재조정)."""
        if not self.configured:
            return NotificationResult(sent=False, skipped=True, reason="Telegram not configured")
        text = self._format_position_update(update)
        return self._send_message(text)

    def send_session_blocked(self, session_name: str, reason: str) -> NotificationResult:
        """Notify that current session blocks new entries."""
        if not self.configured:
            return NotificationResult(sent=False, skipped=True, reason="Telegram not configured")
        text = (
            f"🚫 <b>진입 차단</b>\n"
            f"세션: {html.escape(session_name)}\n"
            f"사유: {html.escape(reason)}"
        )
        return self._send_message(text)

    def send_message(self, text: str) -> NotificationResult:
        """공개 freeform 텍스트 알림 (orphan 편입·추매·AI 액션 등 도메인-비특화 통지).

        configured 게이트를 거쳐 저수준 전송 SSOT 로 위임한다 — 외부 호출부가 private
        ``_send_message`` 를 직접 부르던 계약 위반을 대체하는 공개 진입점.
        """
        if not self.configured:
            return NotificationResult(sent=False, skipped=True, reason="Telegram not configured")
        return self._send_message(text)

    def _send_message(self, text: str) -> NotificationResult:
        token = self._settings.telegram_bot_token or ""
        chat_id = self._settings.telegram_chat_id or ""

        def _redact(value: object) -> str:
            # token 이 예외 문자열로 새지 않게 마스킹(#20 Codex S1): malformed token→
            # http.client.InvalidURL, scheme 없는 base→ValueError 가 token-bearing URL 을
            # str() 에 담는다. 호출부(pipeline.py:345 logger.debug %s exc)가 이를 로깅함.
            t = str(value)
            return t.replace(token, "***") if token else t

        outcome = send_telegram_message(
            base_url=self._settings.telegram_api_base_url,
            token=token,
            chat_id=chat_id,
            text=text,
            transport=self._transport,
            timeout_seconds=self._timeout_seconds,
            redact=_redact,
        )
        if outcome.ok:
            return NotificationResult(sent=True)
        return NotificationResult(sent=False, reason=outcome.reason)

    def _format_entry_message(
        self,
        signal: TradeSignal,
        report: ExecutionReport,
        *,
        mode: str,
        position: object = None,
    ) -> str:
        side = signal.side.upper()
        entry = signal.entry_price
        sl = signal.stop_loss
        tp1 = signal.take_profit_1
        tp2 = signal.take_profit_2
        leverage = report.leverage or signal.leverage

        # Track C fix (2026-06-01): broker position SSOT 우선 표시.
        # executor 가 내부에서 structural_stop/stop_floor 로 SL/TP 를 변환(=신규
        # signal 객체로 재할당)하므로, 호출부가 들고 있는 원본 signal 은 변환 전
        # 값이다. 진입 직후 broker 저장값을 표시해야 알림이 /positions·trade_log 와
        # 일치한다. position 미제공 또는 필드 None 이면 signal 값으로 fallback.
        if position is not None:
            _p_entry = getattr(position, "entry_price", None)
            _p_sl = getattr(position, "stop_loss", None)
            _p_tp1 = getattr(position, "take_profit_1", None)
            _p_tp2 = getattr(position, "take_profit_2", None)
            # 숫자 타입만 채택 (비정상 position 으로 알림 path 가 깨지지 않게 fail-safe).
            if isinstance(_p_entry, (int, float)) and _p_entry > 0:
                entry = _p_entry
            if isinstance(_p_sl, (int, float)):
                sl = _p_sl
            if isinstance(_p_tp1, (int, float)):
                tp1 = _p_tp1
            if isinstance(_p_tp2, (int, float)):
                tp2 = _p_tp2

        # 방향 이모지 + 헤더
        side_emoji = "🟢" if signal.side == "long" else "🔴"
        side_label = "LONG 진입" if signal.side == "long" else "SHORT 진입"

        lines = [f"{side_emoji} <b>{side_label} — {html.escape(signal.symbol)}</b>"]

        # 모드 표시 (paper/virtual 구분용)
        lines.append(f"   <code>[{html.escape(mode)}]</code>")
        lines.append("")

        # 거래 스타일(trade_style) — /positions 표기와 일관. preset_name(보정 라벨)과
        # 혼동 방지(2026-06-03): 기존엔 preset_name 을 '스타일:'로 표기해 단타 신호가
        # persona/LLM 보정 라벨(PERSONA_SWING_TREND 등) 때문에 스윙처럼 보였다.
        _ts = str(getattr(signal, "trade_style", "") or "scalp").lower()
        _ts_label = {
            "scalp": "SCALP (단타)",
            "swing": "SWING (스윙)",
            "day": "DAY (데이)",
        }.get(_ts, _ts.upper())
        lines.append(f"⚡ <b>스타일: {_ts_label}</b>")

        # 보정 섹션 — preset_name 은 persona/LLM/structural 보정 경로 라벨이므로
        # 실제 거래 스타일과 분리해 '보정:'으로 표기.
        if signal.preset_name:
            lines.append(f"🔧 <b>보정: {html.escape(signal.preset_name.upper())}</b>")
        # fired_engines 또는 engine_name 표시
        if signal.fired_engines:
            for i, eng in enumerate(signal.fired_engines):
                prefix = "   ├" if i < len(signal.fired_engines) - 1 else "   └"
                lines.append(f"{prefix} ✅ {html.escape(eng)}")
        elif signal.engine_name:
            lines.append(f"   └ ✅ {html.escape(signal.engine_name)}")
        lines.append("")

        # 진입 근거 섹션
        factors = signal.entry_factors
        if not factors:
            # 폴백: analysis_reasons 또는 reason 사용
            if signal.analysis_reasons:
                factors = signal.analysis_reasons[:5]
            elif signal.reason:
                factors = (signal.reason[:80],)

        if factors:
            lines.append("📋 <b>진입 근거</b>")
            for f in factors:
                lines.append(f"   · {html.escape(str(f))}")
            lines.append("")

        # 컨텍스트 섹션
        if signal.context_summary:
            lines.append("🌍 <b>시장 컨텍스트</b>")
            lines.append(f"   {html.escape(' · '.join(signal.context_summary))}")
            lines.append("")

        # 가격 정보
        price_line = f"📍 <b>가격: ${entry:,.2f}</b>"
        if leverage and leverage > 0:
            price_line += f" | 레버리지: {leverage}x"
        if signal.grade:
            price_line += f" | 등급: <b>{html.escape(signal.grade)}</b>"
        lines.append(price_line)

        # SL 퍼센트 (방향 고려). tp2 는 None(TP2 레그 없음, W2-S9 S2 보조좌표)이면 표기 생략(display fail-safe).
        _has_tp2 = isinstance(tp2, (int, float)) and tp2 > 0
        if entry > 0:
            if signal.side == "long":
                sl_pct = (sl - entry) / entry * 100
                tp1_pct = (tp1 - entry) / entry * 100
                tp2_pct = (tp2 - entry) / entry * 100 if _has_tp2 else 0.0
            else:
                sl_pct = (entry - sl) / entry * 100
                tp1_pct = (entry - tp1) / entry * 100
                tp2_pct = (entry - tp2) / entry * 100 if _has_tp2 else 0.0
            if leverage and leverage > 0:
                lines.append(
                    f"🛑 SL: ${sl:,.2f} (가격 {sl_pct:+.1f}% | {leverage}x≈{sl_pct * leverage:+.1f}% ROE)"
                )
                _tp_line = f"🎯 TP1: ${tp1:,.2f} (가격 {tp1_pct:+.1f}% | {leverage}x≈{tp1_pct * leverage:+.1f}% ROE)"
                if _has_tp2:
                    _tp_line += (f" → TP2: ${tp2:,.2f} (가격 {tp2_pct:+.1f}% |"
                                 f" {leverage}x≈{tp2_pct * leverage:+.1f}% ROE)")
                lines.append(_tp_line)
            else:
                lines.append(f"🛑 SL: ${sl:,.2f} (가격 {sl_pct:+.1f}%)")
                _tp_line = f"🎯 TP1: ${tp1:,.2f} (가격 {tp1_pct:+.1f}%)"
                if _has_tp2:
                    _tp_line += f" → TP2: ${tp2:,.2f} (가격 {tp2_pct:+.1f}%)"
                lines.append(_tp_line)
        else:
            lines.append(f"🛑 SL: <code>{sl:.8f}</code>")
            _tp_line = f"🎯 TP1: <code>{tp1:.8f}</code>"
            if _has_tp2:
                _tp_line += f" → TP2: <code>{tp2:.8f}</code>"
            lines.append(_tp_line)

        lines.append(f"📊 스코어: {signal.analysis_score}/100")

        # 주문 상태 (비정상인 경우만 표시)
        if report.status != "filled":
            lines.append(f"⚠️ 상태: <code>{html.escape(report.status.upper())}</code>")
        if report.order_id:
            lines.append(f"🔖 주문ID: <code>{html.escape(report.order_id)}</code>")

        return "\n".join(lines)

    def _format_position_update(self, update: "PositionUpdate") -> str:  # noqa: C901
        """update_type별 포지션 업데이트 메시지 포맷."""
        sym = html.escape(update.symbol)
        side = html.escape(update.side)
        cur = update.current_price
        pnl = update.unrealized_pnl_pct
        hold = update.hold_minutes

        def _price(v: Optional[float]) -> str:
            if v is None:
                return "N/A"
            return f"${v:,.2f}"

        common_footer = (
            f"\n\n📊 현재가 <b>${cur:,.2f}</b> | 미실현 <b>{pnl:+.1f}%</b> | 보유 {hold}분"
        )

        if update.update_type == "tp1_hit":
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                "",
                "🔄 TP1 도달 → SL 손익분기점 이동",
                f"   SL  {_price(update.old_sl)} → <b>{_price(update.new_sl)}</b>  (진입가, 무손실 확보)",
                f"   TP2 {_price(update.new_tp2)}  유지",
                "",
                "📋 이유",
            ]
            for d in update.reason_details:
                lines.append(f"   · {html.escape(d)}")
            lines.append(common_footer)

        elif update.update_type == "trailing_sl":
            direction = "상향" if (update.new_sl or 0) > (update.old_sl or 0) else "하향"
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                "",
                f"🔄 트레일링 SL {direction}",
                f"   SL  {_price(update.old_sl)} → <b>{_price(update.new_sl)}</b>",
                "",
                "📋 이유",
            ]
            for d in update.reason_details:
                lines.append(f"   · {html.escape(d)}")
            lines.append(common_footer)

        elif update.update_type == "style_promoted":
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                "",
                "🔄 스캘프 → 스윙 승격",
                f"   TP1 {_price(update.old_tp1)} → <b>{_price(update.new_tp1)}</b>",
                f"   TP2 {_price(update.old_tp2)} → <b>{_price(update.new_tp2)}</b>",
                f"   SL  {_price(update.new_sl)}  유지",
                "",
                "📋 이유",
            ]
            for d in update.reason_details:
                lines.append(f"   · {html.escape(d)}")
            lines.append(common_footer)

        elif update.update_type == "pyramid_add":
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                "",
                "🔄 피라미드 추가 진입 (불타기)",
                f"   SL: {_price(update.new_sl)} 유지",
                "",
                "📋 이유",
            ]
            for d in update.reason_details:
                lines.append(f"   · {html.escape(d)}")
            lines.append(f"\n\n📊 현재가 <b>${cur:,.2f}</b> | 보유 {hold}분")

        elif update.update_type == "sl_adjusted":
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                "",
                "🔄 SL 재조정",
                f"   SL  {_price(update.old_sl)} → <b>{_price(update.new_sl)}</b>",
                "",
                "📋 이유",
            ]
            for d in update.reason_details:
                lines.append(f"   · {html.escape(d)}")
            lines.append(common_footer)

        elif update.update_type == "closed":
            # 완전 청산(SL/TP2/TIME_STOP 등). 실현손익 = 청산가 기준(미실현 footer 대신 자체 표기).
            emoji = "🟢" if pnl >= 0 else "🔴"
            # Codex S3(0-D): 외부/native 청산은 추정 청산가 기반 → '실현(추정)' 으로 정직 표기.
            _realized_label = "실현(추정)" if getattr(update, "pnl_is_estimate", False) else "실현"
            # S5: R-multiple(execution_r) 을 실현손익 라인에 병기 — 봇의 실제 성과 좌표(대시보드 R 과
            # 동일 execution_r). None(산출불가/legacy) 이면 % 만 표기(byte-identical fail-safe).
            _r_mult = getattr(update, "r_multiple", None)
            _r_suffix = f" (<b>{_r_mult:+.2f}R</b>)" if isinstance(_r_mult, (int, float)) else ""
            lines = [
                f"{emoji} <b>포지션 청산 — {sym} {side}</b>",
                "",
                f"🔚 {html.escape(update.reason_title)}",
                f"   진입 {_price(update.entry_price)} → 청산 <b>{_price(cur)}</b>",
                f"   <b>{_realized_label} {pnl:+.2f}%</b>{_r_suffix}  · 보유 {hold}분",
            ]
            # S5: MFE peak(관리층이 추적한 최대 도달 R) + 되돌림(giveback) 관리사실. peak_r 이 유효
            # 양수일 때만 표기 — 얼마나 먹을 수 있었나 vs 실제 실현(관리 품질 가시화, 대시보드 거울).
            _peak_r = getattr(update, "peak_r", None)
            if isinstance(_peak_r, (int, float)) and _peak_r > 0:
                _peak_line = f"   📈 최대 도달 <b>{_peak_r:+.2f}R</b>"
                # peak 대비 되돌림 = peak − 실현(동일 execution_r 좌표). 유의미(≥0.05R)할 때만 병기.
                if isinstance(_r_mult, (int, float)) and (_peak_r - _r_mult) >= 0.05:
                    _peak_line += f" (되돌림 {_peak_r - _r_mult:.2f}R)"
                lines.append(_peak_line)
            if update.reason_details:
                lines.append("")
                for d in update.reason_details:
                    lines.append(f"   · {html.escape(d)}")
            # 청산 메시지는 실현손익을 본문에 담아 common_footer(미실현) 미부착.

        else:
            lines = [
                f"📐 <b>포지션 업데이트 — {sym} {side}</b>",
                f"   {html.escape(update.reason_title)}",
            ]
            lines.append(common_footer)

        return "\n".join(lines)

    def _default_transport(self, request: Request, timeout_seconds: float) -> bytes:
        with urlopen(request, timeout=timeout_seconds) as response:  # nosec B310
            return response.read()
