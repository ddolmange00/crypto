from urllib.parse import parse_qs

from config.settings import Settings
from engine.execute.execution.executor import ExecutionReport
from engine.infra.notify.telegram import TelegramNotifier
from trade.strategy.engines.trend_pullback import TradeSignal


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
    from engine.execute.execution.position_monitor import PositionUpdate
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
    from engine.execute.execution.position_monitor import PositionUpdate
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
    from engine.execute.execution.position_monitor import PositionUpdate
    notifier = TelegramNotifier(Settings().validate())
    msg = notifier._format_position_update(PositionUpdate(
        symbol="ETHUSDT", side="SHORT", update_type="closed",
        old_sl=None, new_sl=None, old_tp1=None, new_tp1=None, old_tp2=None, new_tp2=None,
        entry_price=3000, current_price=2940, unrealized_pnl_pct=2.0, hold_minutes=15,
        reason_title="청산 (TP2_HIT)", reason_details=["TP2 도달"]))
    assert "🟢" in msg and "+2.00%" in msg and "TP2 도달" in msg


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
