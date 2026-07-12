"""tests/test_boot_audit_hook.py — Phase C boot path audit hook 검증."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from trade.learn.boot_audit_hook import run_boot_audit


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_boot_audit_disabled_skips(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})
    result = run_boot_audit(
        enabled_override=False,
        log_path=log,
        position_state_path=state,
    )
    assert result is None


def test_boot_audit_no_issues_alerts_false_by_default(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})
    sent_messages = []

    def fake_send(msg):
        sent_messages.append(msg)

    result = run_boot_audit(
        enabled_override=True,
        log_path=log,
        position_state_path=state,
        telegram_send=fake_send,
    )
    assert result is not None
    # 데이터 없음 case — error 메시지지만 alert 전송됨
    assert len(sent_messages) == 1
    assert "Boot Audit" in sent_messages[0]


def test_boot_audit_detects_issues_and_sends_alert(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    # state_without_trade orphan 생성
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "ETHUSDT": {
                "symbol": "ETHUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 3000.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    sent_messages = []

    def fake_send(msg):
        sent_messages.append(msg)

    result = run_boot_audit(
        enabled_override=True,
        log_path=log,
        position_state_path=state,
        telegram_send=fake_send,
    )
    assert result is not None
    assert result["alert_sent"] is True
    assert result["issues"]["orphan_position"] >= 1
    assert len(sent_messages) == 2
    assert "확인중" in sent_messages[0]
    assert "사실 확인중" in sent_messages[0]
    assert "에러발생" in sent_messages[1]


def test_boot_audit_autofix_when_enabled(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "STALEUSDT": {
                "symbol": "STALEUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 100.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    sent_messages = []
    result = run_boot_audit(
        enabled_override=True,
        autofix_override=True,
        log_path=log,
        position_state_path=state,
        telegram_send=sent_messages.append,
    )
    assert result is not None
    assert result["applied"] is True
    assert result["fixed"]["state_without_trade_removed"] == 1
    assert len(sent_messages) == 2
    assert "확인중" in sent_messages[0]
    assert "해결완료" in sent_messages[1]
    assert result["post_fix_summary"]["issues"]["orphan_position"] == 0


def test_boot_audit_server_current_position_confirmed(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})
    sent_messages = []

    result = run_boot_audit(
        enabled_override=True,
        log_path=log,
        position_state_path=state,
        broker_positions={"BTCUSDT": {"quantity": 0.01}},
        telegram_send=sent_messages.append,
    )

    assert result is not None
    assert result["issues"]["orphan_position"] >= 1
    assert len(sent_messages) == 2
    assert "확인중" in sent_messages[0]
    assert "확인완료" in sent_messages[1]
    # 문구 정직화(2026-07-12): 감사는 로컬 원장 대조 전용 — "거래소 서버 실보유 확인"처럼 읽히던
    # 구 문구가 paper 모드에서 합성 orphan 을 실보유로 오인시킨 실사고 → 로컬 대조임을 명시.
    assert "trade_log 이력이 없는 포지션" in sent_messages[1]
    assert "거래소 서버 조회 아님" in sent_messages[1]
    assert "추정으로 덮어쓰지 않습니다" in sent_messages[1]


def test_boot_audit_uses_notifier_send_method(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})

    class FakeNotifier:
        def __init__(self):
            self.calls = []

        def send(self, msg):
            self.calls.append(msg)

    n = FakeNotifier()
    result = run_boot_audit(
        enabled_override=True,
        notifier=n,
        log_path=log,
        position_state_path=state,
    )
    assert result is not None
    assert result["alert_sent"] is True
    assert len(n.calls) == 1


def test_boot_audit_no_notifier_logs_only(tmp_path, caplog):
    import logging
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "BADUSDT": {
                "symbol": "BADUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 100.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    with caplog.at_level(logging.WARNING, logger="trade.learn.boot_audit_hook"):
        result = run_boot_audit(
            enabled_override=True,
            log_path=log,
            position_state_path=state,
        )
    assert result is not None
    assert result["alert_sent"] is False
    # logger.warning 한 번 이상 발생
    warning_records = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warning_records) >= 1


def test_boot_audit_env_disable(tmp_path, monkeypatch):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})
    monkeypatch.setenv("CRYPTO_BOOT_AUDIT_ENABLED", "0")
    result = run_boot_audit(log_path=log, position_state_path=state)
    assert result is None
