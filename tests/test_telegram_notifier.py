from urllib.error import HTTPError
from urllib.parse import parse_qs

from config.settings import Settings
from trade.entry.executor import ExecutionReport
from trade.infra.notify.telegram import (
    TelegramNotifier,
    _truncate_for_telegram,
    _utf16_units,
    _TELEGRAM_MAX_UTF16,
    _TRUNC_SUFFIX,
)
from trade.strategy.engines.trend_pullback import TradeSignal


def _configured_notifier(transport):
    settings = Settings(telegram_bot_token="TOKEN", telegram_chat_id="CHAT").validate()
    return TelegramNotifier(settings, transport=transport)


def make_signal():
    return TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=65000,
        stop_loss=64000,
        take_profit_1=66000,
        take_profit_2=67000,
        reason="test",
        analysis_score=72,
        analysis_verdict="ALLOW_LONG",
        analysis_reasons=("Nasdaq/S&P risk-on impulse",),
    )


def test_full_close_alert_renders_realized_pnl():
    # QA(2026-06-07) S1: _close_full 청산 알림(update_type="closed") — 실현손익·사유 가독.
    from trade.manage.position_monitor import PositionUpdate
    settings = Settings().validate()
    notifier = TelegramNotifier(settings)
    msg = notifier._format_position_update(PositionUpdate(
        symbol="BTCUSDT", side="LONG", update_type="closed",
        old_sl=59000, new_sl=59000, old_tp1=61000, new_tp1=61000, old_tp2=62000, new_tp2=62000,
        entry_price=60000, current_price=59000, unrealized_pnl_pct=-1.67, hold_minutes=42,
        reason_title="청산 (HARD_SL_HIT)", reason_details=[]))
    assert "포지션 청산" in msg and "BTCUSDT LONG" in msg
    assert "HARD_SL_HIT" in msg and "실현" in msg and "-1.67%" in msg
    assert "실현(추정)" not in msg  # 실 fill 경로(default) 는 추정 마커 없음 (byte-identical)
    assert "🔴" in msg  # 손실 → 빨강


def test_external_close_alert_marks_pnl_estimate():
    # Codex S3(0-D): 외부/native(disaster_stop) 청산은 추정 청산가 기반 → '실현(추정)' 표기.
    from trade.manage.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="BTCUSDT", side="LONG", update_type="closed",
        old_sl=64000, new_sl=64000, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=65000, current_price=63950, unrealized_pnl_pct=-1.62, hold_minutes=12,
        reason_title="청산 (거래소 직접청산)",
        reason_details=["청산가·실현손익은 추정치(마지막 mark 기준)"],
        pnl_is_estimate=True))
    assert "실현(추정)" in msg and "-1.62%" in msg
    assert "거래소 직접청산" in msg and "추정치" in msg


def test_full_close_alert_profit_green():
    from trade.manage.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="ETHUSDT", side="SHORT", update_type="closed",
        old_sl=None, new_sl=None, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=3000, current_price=2940, unrealized_pnl_pct=2.0, hold_minutes=15,
        reason_title="청산 (TP2_HIT)", reason_details=["TP2 도달"]))
    assert "🟢" in msg and "+2.00%" in msg and "TP2 도달" in msg


def test_close_alert_renders_r_multiple_and_peak_giveback():
    # S5(2026-07-19): closed 알림에 R-multiple(실현손익 병기) + MFE peak/되돌림 관리사실.
    from trade.manage.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="BTCUSDT", side="LONG", update_type="closed",
        old_sl=61000, new_sl=61000, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=60000, current_price=61200, unrealized_pnl_pct=2.0, hold_minutes=30,
        reason_title="청산 (TRAILING_SL_HIT)", reason_details=[],
        r_multiple=1.2, peak_r=2.1))
    assert "+2.00%" in msg
    assert "+1.20R" in msg                     # 실현손익 라인에 R 병기
    assert "최대 도달" in msg and "+2.10R" in msg  # MFE peak
    assert "되돌림 0.90R" in msg                # peak(2.1) − 실현(1.2)


def test_close_alert_omits_r_when_none_and_no_peak_line_when_nonpositive():
    # r_multiple None(산출불가) → % 만, peak_r ≤ 0 → peak 줄 생략 (display fail-safe, byte-identical).
    from trade.manage.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="BTCUSDT", side="LONG", update_type="closed",
        old_sl=59000, new_sl=59000, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=60000, current_price=59000, unrealized_pnl_pct=-1.67, hold_minutes=42,
        reason_title="청산 (HARD_SL_HIT)", reason_details=[],
        r_multiple=None, peak_r=-0.3))
    assert "-1.67%" in msg
    assert "R)" not in msg          # R 병기 없음
    assert "최대 도달" not in msg    # 비양수 peak → peak 줄 생략


def test_close_alert_peak_without_giveback_when_realized_at_peak():
    # peak ≈ 실현(되돌림 <0.05R) → 되돌림 문구 생략, peak 줄만.
    from trade.manage.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="ETHUSDT", side="SHORT", update_type="closed",
        old_sl=None, new_sl=None, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=3000, current_price=2940, unrealized_pnl_pct=2.0, hold_minutes=15,
        reason_title="청산 (TP2_HIT)", reason_details=[],
        r_multiple=2.0, peak_r=2.02))
    assert "최대 도달" in msg and "+2.02R" in msg
    assert "되돌림" not in msg


def test_telegram_notifier_skips_without_credentials():
    settings = Settings().validate()
    notifier = TelegramNotifier(settings)

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1"),
        mode="paper",
    )

    assert not result.sent
    assert result.skipped
    assert "credentials" in result.reason


def test_telegram_notifier_posts_entry_message_with_html_payload():
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["url"] = request.full_url
        captured["data"] = request.data.decode("utf-8")
        captured["timeout"] = timeout_seconds
        return b'{"ok": true, "result": {"message_id": 1}}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1"),
        mode="binance_virtual",
    )

    payload = parse_qs(captured["data"])
    assert result.sent
    assert captured["url"].endswith("/botTOKEN/sendMessage")
    assert payload["chat_id"] == ["CHAT"]
    assert payload["parse_mode"] == ["HTML"]
    assert "LONG 진입" in payload["text"][0]
    assert "BTCUSDT" in payload["text"][0]
    assert "order-1" in payload["text"][0]


def test_telegram_notifier_shows_report_leverage_and_roe_estimate():
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1", leverage=10),
        mode="binance_virtual",
    )

    text = parse_qs(captured["data"])["text"][0]
    assert result.sent
    assert "레버리지: 10x" in text
    assert "가격 +1.5%" in text
    assert "10x≈+15.4% ROE" in text


def test_entry_alert_prefers_broker_position_ssot():
    """Track C: position 전달 시 변환 후 broker SL/TP/entry 를 표시 (signal fallback X)."""
    from types import SimpleNamespace

    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    # broker position 은 structural_stop/stop_floor 로 변환된 SL/TP 를 가짐.
    broker_pos = SimpleNamespace(
        entry_price=65010.0,   # 실제 체결가 (signal=65000 과 다름)
        stop_loss=63500.0,     # 확장된 SL (signal=64000 과 다름)
        take_profit_1=66500.0, # 스케일된 TP1 (signal=66000 과 다름)
        take_profit_2=67500.0, # 스케일된 TP2 (signal=67000 과 다름)
    )

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1"),
        mode="binance_virtual",
        position=broker_pos,
    )

    text = parse_qs(captured["data"])["text"][0]
    assert result.sent
    # broker 값 표시
    assert "63,500" in text   # SL
    assert "66,500" in text   # TP1
    assert "67,500" in text   # TP2
    assert "65,010" in text   # entry
    # stale signal 값 미표시
    assert "64,000" not in text
    assert "66,000" not in text


def test_entry_alert_falls_back_to_signal_without_position():
    """Track C: position 미제공 시 기존 동작(signal 값) 유지 — 하위호환."""
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1"),
        mode="binance_virtual",
    )

    text = parse_qs(captured["data"])["text"][0]
    assert result.sent
    assert "64,000" in text   # signal SL
    assert "66,000" in text   # signal TP1


def test_entry_alert_separates_trade_style_from_correction_label():
    """2026-06-03: '스타일:'은 실제 trade_style 을, preset_name(persona/LLM 보정
    경로 라벨)은 '보정:'으로 분리 표시. scalp 신호가 PERSONA_SWING_TREND 보정 라벨
    때문에 스윙처럼 보이던 혼동(대표님 BNB 사례) 방지."""
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    signal = TradeSignal(
        symbol="BNBUSDT",
        side="short",
        entry_price=669.59,
        stop_loss=679.42,
        take_profit_1=655.10,
        take_profit_2=640.50,
        reason="LSR=2.66; ADX 26",
        trade_style="scalp",
        engine_name="LongShortRatioExtreme",
        preset_name="PERSONA_SWING_TREND+LLM_ENTRY_PARAMS",
    )

    result = notifier.send_entry_alert(
        signal,
        ExecutionReport(status="filled", symbol="BNBUSDT", order_id="order-1"),
        mode="binance_virtual",
    )

    text = parse_qs(captured["data"])["text"][0]
    assert result.sent
    # 실제 거래 스타일이 '스타일:'에 표시됨 (/positions 의 'SCALP (단타)' 와 일관)
    assert "스타일: SCALP (단타)" in text
    # preset_name 은 '보정:'으로 분리 표시
    assert "보정: PERSONA_SWING_TREND+LLM_ENTRY_PARAMS" in text
    # 회귀 방지: 옛 버그(보정 라벨을 '스타일:'로 노출)가 재발하지 않아야 함
    assert "스타일: PERSONA_SWING_TREND" not in text
    # 엔진명은 여전히 노출
    assert "LongShortRatioExtreme" in text


def test_telegram_notifier_reports_api_failure():
    def fake_transport(request, timeout_seconds):
        return b'{"ok": false, "description": "chat not found"}'

    settings = Settings(
        telegram_bot_token="TOKEN",
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=fake_transport)

    result = notifier.send_entry_alert(
        make_signal(),
        ExecutionReport(status="filled", symbol="BTCUSDT", order_id="order-1"),
        mode="paper",
    )

    assert not result.sent
    assert result.reason == "chat not found"


def test_notifier_redacts_token_in_reason():
    """전송 예외가 token 을 reason 으로 흘리지 않게 마스킹(#20 Codex S1).

    malformed token→http.client.InvalidURL / scheme 없는 base→ValueError 가 token-bearing
    URL 을 str() 에 담는다. 호출부 pipeline.py:345 가 이 reason/exc 를 logger.debug 로 찍으므로
    notifier 단에서 self._token 을 '***' 로 치환해야 token 이 로그/반환값으로 새지 않음.
    """
    TOKEN = "123456:SECRET_TOKEN_VALUE"

    def boom_transport(request, timeout):
        raise ValueError(f"unknown url type: 'api.telegram.org/bot{TOKEN}/sendMessage'")

    settings = Settings(
        telegram_bot_token=TOKEN,
        telegram_chat_id="CHAT",
    ).validate()
    notifier = TelegramNotifier(settings, transport=boom_transport)
    result = notifier.send_daily_bias("morning bias")
    assert result.sent is False
    assert TOKEN not in (result.reason or ""), f"token 이 reason 으로 누수: {result.reason}"
    assert "***" in (result.reason or "")


# ─── 신뢰성 가드: 429 backoff · 4096 truncate · public send_message ───

def _make_429(retry_after: str = "0") -> HTTPError:
    """retry_after 헤더를 실은 HTTP 429 (실 네트워크 없이 재현)."""
    return HTTPError(
        url="https://api.telegram.org/botTOKEN/sendMessage",
        code=429,
        msg="Too Many Requests",
        hdrs={"Retry-After": retry_after},
        fp=None,
    )


def test_send_retries_once_on_429_then_succeeds():
    """429 → retry_after backoff 후 1회 재시도, 2번째 성공 시 sent=True."""
    calls = {"n": 0}

    def flaky_transport(request, timeout_seconds):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _make_429("0")   # retry_after 0 → 즉시 재시도(테스트 지연 없음)
        return b'{"ok": true, "result": {"message_id": 1}}'

    notifier = _configured_notifier(flaky_transport)
    result = notifier.send_message("hi")

    assert result.sent is True
    assert calls["n"] == 2, "정확히 1회만 재시도해야 함(최초 1 + 재시도 1)"


def test_send_gives_up_after_single_429_retry():
    """연속 429 → 무한 재시도 금지: 정확히 2회(최초+재시도 1) 후 포기."""
    calls = {"n": 0}

    def always_429(request, timeout_seconds):
        calls["n"] += 1
        raise _make_429("0")

    notifier = _configured_notifier(always_429)
    result = notifier.send_message("hi")

    assert result.sent is False
    assert calls["n"] == 2, f"재시도는 1회로 제한돼야 함(총 2회), got {calls['n']}"
    assert result.reason == "Telegram HTTP 429"


def test_long_message_truncated_within_limit():
    """4096 초과 메시지는 codepoint 경계 안전 truncate + '…(truncated)' 표기."""
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    notifier = _configured_notifier(fake_transport)
    long_text = "A" * 5000
    result = notifier.send_message(long_text)

    text = parse_qs(captured["data"])["text"][0]
    assert result.sent is True
    assert _utf16_units(text) <= _TELEGRAM_MAX_UTF16, "UTF-16 상한 위반"
    assert text.endswith(_TRUNC_SUFFIX)
    assert len(text) < 5000, "원문이 실제로 잘려야 함"


def test_truncate_helper_multibyte_and_emoji_safe():
    """멀티바이트/이모지(surrogate pair) 경계에서 문자가 깨지지 않고 상한 이하."""
    # 각 이모지는 UTF-16 2 units → 3000개면 6000 units (상한 초과).
    emoji_text = "🚀" * 3000
    out = _truncate_for_telegram(emoji_text)
    assert _utf16_units(out) <= _TELEGRAM_MAX_UTF16
    assert out.endswith(_TRUNC_SUFFIX)
    # codepoint 경계 보존: suffix 제거한 본문은 온전한 🚀 의 반복(surrogate 반쪽 없음).
    body = out[: -len(_TRUNC_SUFFIX)]
    assert body == "🚀" * (len(body))  # 모든 문자가 온전한 🚀
    # 정상 길이 메시지는 무변경.
    assert _truncate_for_telegram("짧은 메시지") == "짧은 메시지"


def test_truncate_drops_dangling_html_tag():
    """잘린 조각이 미완성 HTML 태그(<b …)를 남기지 않음(parse 400 방지)."""
    # '<' 가 절단 지점 근처(4080)에 있고 뒤에 닫는 '>' 가 없다 → 절단이 태그 안에서 발생.
    text = "x" * 4080 + "<" + "y" * 200
    out = _truncate_for_telegram(text)
    body = out[: -len(_TRUNC_SUFFIX)]
    assert "<" not in body, "미완성 태그의 dangling '<' 가 남으면 안 됨"
    assert out.endswith(_TRUNC_SUFFIX)


def test_public_send_message_skips_without_credentials():
    """공개 send_message 도 credentials 없으면 no-op(skipped)."""
    notifier = TelegramNotifier(Settings().validate())
    result = notifier.send_message("hello")
    assert result.sent is False
    assert result.skipped is True


def test_public_send_message_posts_when_configured():
    """공개 send_message 는 configured 시 저수준 SSOT 로 실제 전송."""
    captured = {}

    def fake_transport(request, timeout_seconds):
        captured["data"] = request.data.decode("utf-8")
        return b'{"ok": true, "result": {"message_id": 1}}'

    notifier = _configured_notifier(fake_transport)
    result = notifier.send_message("편입 알림")

    assert result.sent is True
    assert "편입 알림" in parse_qs(captured["data"])["text"][0]
