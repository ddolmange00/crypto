"""검토 타이밍 push 알림 (bot._maybe_alert_review_readiness) 단위 테스트.

데이터가 임계 누적되면 대시보드 박스 ready 배지만 떴고 텔레그램 push 가 없어 enforce 채점
타이밍을 놓치던 빈틈 보강(2026-06-10). fire-once(디스크 영속 seen-set)·notification-only·
fail-soft 를 검증한다. 텔레그램 전송은 fake bot 으로 가로채 send 호출만 본다.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import bot_app.background_admin as bot  # P8 Tier4: admin 함수가 bot_background_admin 로 이동(monkeypatch 정합)


class _FakeBot:
    def __init__(self):
        self.sent: list[str] = []

    def send(self, msg: str) -> None:
        self.sent.append(msg)


def _write_dashboard(tmp_path, review_queue):
    p = tmp_path / "crypto_dashboard.json"
    p.write_text(json.dumps({"review_queue": review_queue}, ensure_ascii=False),
                 encoding="utf-8")
    return p


def _ready_item(code, current=66, threshold=50, topic="검토주제", hint="hint"):
    return {"code": code, "topic": topic, "current": current,
            "threshold": threshold, "ready": current >= threshold, "hint": hint}


@pytest.fixture(autouse=True)
def _reset_throttle(monkeypatch):
    # 스로틀 비활성(0s) + 매 테스트 ts 리셋 → 호출이 throttle 에 막히지 않음.
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC", "0")
    monkeypatch.setattr(bot, "_last_readiness_check_ts", 0.0, raising=False)
    yield


# ── seen-set round-trip ───────────────────────────────────────────────────

def test_load_alerted_codes_missing_file_returns_empty(tmp_path):
    assert bot._load_alerted_review_codes(str(tmp_path / "nope.json")) == set()


def test_persist_then_load_roundtrip(tmp_path):
    path = str(tmp_path / "alerted.json")
    bot._persist_alerted_review_codes(path, {"a", "b"})
    assert bot._load_alerted_review_codes(path) == {"a", "b"}


def test_format_alert_has_topic_and_hint():
    msg = bot._format_review_ready_alert(_ready_item("x", topic="SEQ 문턱", hint="스크립트 X"))
    assert "검토 타이밍 도달" in msg
    assert "SEQ 문턱" in msg
    assert "스크립트 X" in msg
    assert "66/50" in msg


# ── fire-once end-to-end ──────────────────────────────────────────────────

def test_alert_fires_once_and_persists(tmp_path, monkeypatch):
    dash = _write_dashboard(tmp_path, [
        _ready_item("seq_rr_dynamic_phase2"),
        _ready_item("mfe_enforce_ready", current=10, threshold=30),  # not ready
        _ready_item("postexit_drift_enforce", current=83, threshold=30),
    ])
    alert_path = str(tmp_path / "alerted.json")
    monkeypatch.setenv("CRYPTO_DASHBOARD_OUT", str(dash))
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_PATH", alert_path)
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "1")
    fake = _FakeBot()
    monkeypatch.setattr(bot._state, "bot", fake)

    bot._maybe_alert_review_readiness()
    # ready 2개만 발송 (mfe 제외).
    assert len(fake.sent) == 2
    assert bot._load_alerted_review_codes(alert_path) == {
        "seq_rr_dynamic_phase2", "postexit_drift_enforce"}

    # 2회차: 이미 알림됨 → 추가 발송 0 (fire-once).
    monkeypatch.setattr(bot, "_last_readiness_check_ts", 0.0, raising=False)
    bot._maybe_alert_review_readiness()
    assert len(fake.sent) == 2


def test_alert_disabled_flag_noop(tmp_path, monkeypatch):
    dash = _write_dashboard(tmp_path, [_ready_item("seq_rr_dynamic_phase2")])
    monkeypatch.setenv("CRYPTO_DASHBOARD_OUT", str(dash))
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_PATH", str(tmp_path / "a.json"))
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "0")
    fake = _FakeBot()
    monkeypatch.setattr(bot._state, "bot", fake)
    bot._maybe_alert_review_readiness()
    assert fake.sent == []


def test_alert_no_bot_does_not_persist(tmp_path, monkeypatch):
    # bot ref 없음 → 전송 불가 → seen-set 미기록(다음 주기 재시도 보장).
    dash = _write_dashboard(tmp_path, [_ready_item("seq_rr_dynamic_phase2")])
    alert_path = str(tmp_path / "alerted.json")
    monkeypatch.setenv("CRYPTO_DASHBOARD_OUT", str(dash))
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_PATH", alert_path)
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "1")
    monkeypatch.setattr(bot._state, "bot", None)
    bot._maybe_alert_review_readiness()
    assert bot._load_alerted_review_codes(alert_path) == set()


def test_alert_throttle_blocks_rapid_recheck(tmp_path, monkeypatch):
    dash = _write_dashboard(tmp_path, [_ready_item("seq_rr_dynamic_phase2")])
    alert_path = str(tmp_path / "alerted.json")
    monkeypatch.setenv("CRYPTO_DASHBOARD_OUT", str(dash))
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_PATH", alert_path)
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC", "9999")
    monkeypatch.setattr(bot, "_last_readiness_check_ts", 0.0, raising=False)
    fake = _FakeBot()
    monkeypatch.setattr(bot._state, "bot", fake)

    bot._maybe_alert_review_readiness()   # 1회차 통과
    assert len(fake.sent) == 1
    # 같은 코드라도 throttle 창 안 → 재파싱/재발송 없음.
    # 새 트리거를 추가해도 throttle 이 막아야 함.
    _write_dashboard(tmp_path, [
        _ready_item("seq_rr_dynamic_phase2"),
        _ready_item("postexit_drift_enforce", current=83, threshold=30),
    ])
    bot._maybe_alert_review_readiness()
    assert len(fake.sent) == 1            # throttle 로 차단
