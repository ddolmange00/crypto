"""Tests for kill_switch module — is_kill_active, set_kill, reset_kill,
should_block_entry, should_block_exit, check_freq_kill, prune_freq_kill,
disk persistence, and legacy KillSwitch dataclass."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import engine.risk.risk.kill_switch as ks_module
from engine.risk.risk.kill_switch import (
    KillMode,
    KillSwitch,
    check_freq_kill,
    get_kill_info,
    get_kill_mode,
    is_kill_active,
    prune_freq_kill,
    reset_kill,
    set_kill,
    should_block_entry,
    should_block_exit,
    _reset_freq_state,
)


# ── 픽스처: 임시 파일 경로 주입 ──────────────────────────────────────────────────


def _patch_paths(monkeypatch, tmp_path: Path):
    """_KILL_PATH 와 _FREQ_PATH 를 tmp_path 하위로 교체."""
    kill_file = tmp_path / "kill_switch.json"
    freq_dir = tmp_path / "cache"
    freq_file = freq_dir / "freq_kill_deque.json"
    monkeypatch.setattr(ks_module, "_KILL_PATH", str(kill_file))
    monkeypatch.setattr(ks_module, "_FREQ_PATH", str(freq_file))
    # 로드 플래그 초기화
    monkeypatch.setattr(ks_module, "_FREQ_LOADED", False)
    _reset_freq_state()
    return kill_file, freq_file


# ── is_kill_active / set_kill / reset_kill ────────────────────────────────────


def test_is_kill_active_returns_false_when_no_file(monkeypatch, tmp_path):
    """파일 없으면 is_kill_active() == False."""
    _patch_paths(monkeypatch, tmp_path)
    assert is_kill_active() is False


def test_set_kill_trip_activates(monkeypatch, tmp_path):
    """set_kill(True, ...) → is_kill_active() == True."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="manual stop")
    assert is_kill_active() is True


def test_reset_kill_deactivates(monkeypatch, tmp_path):
    """set_kill → reset_kill → is_kill_active() == False."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="manual stop")
    reset_kill()
    assert is_kill_active() is False


def test_set_kill_persists_reason(monkeypatch, tmp_path):
    """set_kill 이후 get_kill_info()에 reason이 기록된다."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="테스트 발동")
    info = get_kill_info()
    assert info["active"] is True
    assert info["reason"] == "테스트 발동"


def test_set_kill_mode_all_block(monkeypatch, tmp_path):
    """mode='all_block' 으로 발동하면 get_kill_mode() == ALL_BLOCK."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="emergency", mode="all_block")
    assert get_kill_mode() == KillMode.ALL_BLOCK


def test_set_kill_mode_entry_only(monkeypatch, tmp_path):
    """mode='entry_only' 으로 발동하면 get_kill_mode() == ENTRY_ONLY."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="freq", mode="entry_only")
    assert get_kill_mode() == KillMode.ENTRY_ONLY


# ── should_block_entry ────────────────────────────────────────────────────────


def test_should_block_entry_when_kill_active(monkeypatch, tmp_path):
    """킬스위치 활성 → should_block_entry() == True."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="manual stop")
    assert should_block_entry() is True


def test_should_block_entry_when_kill_inactive(monkeypatch, tmp_path):
    """킬스위치 비활성 → should_block_entry() == False."""
    _patch_paths(monkeypatch, tmp_path)
    assert should_block_entry() is False


# ── should_block_exit ─────────────────────────────────────────────────────────


def test_should_block_exit_entry_only_mode(monkeypatch, tmp_path):
    """entry_only 모드에서는 청산 허용 → should_block_exit() == False."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="entry only", mode="entry_only")
    assert should_block_exit() is False


def test_should_block_exit_all_block_mode(monkeypatch, tmp_path):
    """all_block 모드에서는 청산도 차단 → should_block_exit() == True."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="emergency", mode="all_block")
    assert should_block_exit() is True


def test_should_block_exit_when_kill_inactive(monkeypatch, tmp_path):
    """킬스위치 비활성 → should_block_exit() == False."""
    _patch_paths(monkeypatch, tmp_path)
    assert should_block_exit() is False


# ── check_freq_kill ───────────────────────────────────────────────────────────


def test_check_freq_kill_below_threshold(monkeypatch, tmp_path):
    """임계치(5회/10분) 미만 → False, 킬스위치 비활성."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(4):
        result = check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
        assert result is False
    assert is_kill_active() is False


def test_check_freq_kill_at_threshold_triggers(monkeypatch, tmp_path):
    """임계치(5회) 도달 → True + 킬스위치 자동 발동."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    triggered = False
    for i in range(5):
        result = check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
        if result:
            triggered = True
            break
    assert triggered is True
    assert is_kill_active() is True


def test_check_freq_kill_different_symbol_not_counted(monkeypatch, tmp_path):
    """다른 심볼 거래는 카운트에 미포함."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    # BTCUSDT 4회 + ETHUSDT 4회 → BTCUSDT 임계치 미달
    for i in range(4):
        check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
    for i in range(4):
        check_freq_kill("ETHUSDT", "BUY", now=now + timedelta(seconds=10 + i))

    assert is_kill_active() is False


# ── prune_freq_kill ───────────────────────────────────────────────────────────


def test_prune_freq_kill_disarms_after_cooldown(monkeypatch, tmp_path):
    """freq_kill 발동 후 만료 시간 지나 prune → 자동 해제 (disarmed=True)."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "3")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    # 31분 전 타임스탬프로 freq_kill 발동 (deque keep window=30분 초과)
    past = datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc)
    for i in range(3):
        check_freq_kill("BTCUSDT", "BUY", now=past + timedelta(seconds=i))
    assert is_kill_active() is True

    # prune: 현재 시각을 32분 후로 설정 → keep window(30분) 초과 → 데큐 비워짐
    future = past + timedelta(minutes=32)
    disarmed = prune_freq_kill(now=future)
    assert disarmed is True
    assert is_kill_active() is False


def test_prune_freq_kill_no_disarm_when_inactive(monkeypatch, tmp_path):
    """킬스위치 비활성 상태에서 prune → disarmed=False."""
    _patch_paths(monkeypatch, tmp_path)
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    disarmed = prune_freq_kill(now=now)
    assert disarmed is False


# ── 디스크 영속 테스트 ─────────────────────────────────────────────────────────


def test_disk_persistence(monkeypatch, tmp_path):
    """set_kill → 새 인스턴스(모듈 재로드 없이 함수 재호출) 에서도 상태 유지."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="persistence test")

    # 같은 _KILL_PATH를 읽는 is_kill_active()는 항상 디스크에서 읽음
    assert is_kill_active() is True

    # 파일 내용 직접 검증
    kill_file = tmp_path / "kill_switch.json"
    assert kill_file.exists()
    data = json.loads(kill_file.read_text(encoding="utf-8"))
    assert data["active"] is True
    assert data["reason"] == "persistence test"


def test_disk_persistence_after_reset(monkeypatch, tmp_path):
    """reset_kill 후 디스크 파일에 active=False 기록."""
    _patch_paths(monkeypatch, tmp_path)
    set_kill(True, reason="trip")
    reset_kill()

    kill_file = tmp_path / "kill_switch.json"
    data = json.loads(kill_file.read_text(encoding="utf-8"))
    assert data["active"] is False


# ── 레거시 KillSwitch 데이터클래스 ───────────────────────────────────────────


def test_legacy_kill_switch_trip():
    """KillSwitch().trip(reason) → tripped=True."""
    ks = KillSwitch()
    ks.trip("manual stop")
    assert ks.tripped is True
    assert ks.reason == "manual stop"
    assert ks.tripped_at is not None


def test_legacy_kill_switch_reset():
    """KillSwitch().trip() → reset() → tripped=False."""
    ks = KillSwitch()
    ks.trip("test")
    ks.reset()
    assert ks.tripped is False
    assert ks.reason is None
    assert ks.tripped_at is None


def test_legacy_kill_switch_initial_state():
    """KillSwitch() 초기 상태 — 비활성."""
    ks = KillSwitch()
    assert ks.tripped is False
    assert ks.reason is None
    assert ks.tripped_at is None
