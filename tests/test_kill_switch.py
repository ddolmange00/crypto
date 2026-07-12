"""Tests for kill_switch module — is_kill_active, set_kill, reset_kill,
should_block_entry, should_block_exit, check_freq_kill, prune_freq_kill,
disk persistence, and legacy KillSwitch dataclass."""
from __future__ import annotations

import json
import os
import threading
import time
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


# ── W4 배치A pin: freq-kill 상태기계 원자화·병합·격리 (deep-review S1/S2, 2026-07-12) ──────


def test_freq_disarm_atomic_preserves_concurrent_foreign_kill(monkeypatch, tmp_path):
    """S1(a) ks-freq-disarm-races pin: disarm(read→check→clear)이 _KILL_LOCK 하 원자
    (reset_kill_if_reason match_prefix) — 판정 도중 끼어드는 타 주체 킬(/killall)은 락에
    직렬화되어 clear *뒤에* 반영된다(소실 불가). 구 무락 get_kill_info→set_kill(False) 경로는
    read 직후 주입된 fresh /killall 이 clear 에 휩쓸려 소거됐다(레이스 주입식 결정론 재현)."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    past = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(5):
        check_freq_kill("BTCUSDT", "BUY", now=past + timedelta(seconds=i))
    assert is_kill_active() is True                      # freq 킬 활성(매매빈도 reason)

    # disarm 판정의 read 직후, 타 주체(/killall) set_kill 을 병행 스레드로 주입.
    # 신 경로는 read+clear 가 _KILL_LOCK 안이라 injector 가 블록 → clear 후 직렬 반영.
    # 구 무락 경로였다면 sleep 동안 injector 가 완료되고 이어진 set_kill(False)이 이를 소거.
    injector = threading.Thread(
        target=lambda: set_kill(True, reason="Telegram /killall", mode="all_block")
    )
    orig_get_kill_info = ks_module.get_kill_info

    def read_then_inject():
        info = orig_get_kill_info()
        if injector.ident is None:                       # 최초 read 에서 1회만 주입
            injector.start()
            time.sleep(0.3)
        return info

    monkeypatch.setattr(ks_module, "get_kill_info", read_then_inject)
    prune_freq_kill(now=past + timedelta(minutes=31))    # deque 만료 → disarm 경로 진입
    injector.join(timeout=5)
    monkeypatch.setattr(ks_module, "get_kill_info", orig_get_kill_info)

    info = get_kill_info()
    assert info["active"] is True                        # 타 주체 킬 생존(소실 금지)
    assert info["reason"] == "Telegram /killall"
    assert get_kill_mode() == KillMode.ALL_BLOCK


def test_freq_disarm_prefix_clears_only_freq_kill(monkeypatch, tmp_path):
    """S1(a) pin 보조: prefix 원자 clear 는 동적 카운트가 붙은 freq reason 만 해제하고,
    비-freq reason 킬은 deque 가 비어도 절대 해제하지 않는다."""
    _patch_paths(monkeypatch, tmp_path)
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    # freq reason(동적 카운트 포함) → prefix 매치로 해제
    set_kill(True, reason="매매빈도 cap 도달: BTCUSDT 7회/10분", mode="entry_only")
    assert prune_freq_kill(now=now) is True
    assert is_kill_active() is False

    # 비-freq reason → deque 비어도 불가침
    set_kill(True, reason="live_dd_kill: -3.2%", mode="all_block")
    assert prune_freq_kill(now=now) is False
    assert is_kill_active() is True
    assert get_kill_mode() == KillMode.ALL_BLOCK


def test_check_freq_kill_merge_preserves_foreign_all_block(monkeypatch, tmp_path):
    """S1(b) pin: 임계 도달 시 기존 비-freq all_block 킬을 강등(entry_only)·세탁(reason 교체)
    하지 않는다 — 병합 의미론. 이후 deque 만료 auto-disarm 도 prefix 불일치로 못 지운다
    ('수동 /killoff 필요' 킬이 30분 자동소멸로 변질되는 체인 원천 차단)."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    set_kill(True, reason="Telegram /killall", mode="all_block")
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    fired = False
    for i in range(5):
        fired = check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
    assert fired is True                                 # 임계 도달 자체는 보고(기록/알림용)

    info = get_kill_info()
    assert info["reason"] == "Telegram /killall"         # reason 세탁 금지
    assert get_kill_mode() == KillMode.ALL_BLOCK         # all_block 강등 금지
    assert should_block_exit() is True                   # 청산차단 계약 유지

    disarmed = prune_freq_kill(now=now + timedelta(minutes=31))
    assert disarmed is False                             # prefix 불일치 → auto-disarm 불가
    assert is_kill_active() is True


def test_check_freq_kill_merge_existing_freq_kill_noop(monkeypatch, tmp_path):
    """S1(b) pin: 이미 freq 킬 활성이면 재도달해도 no-op(reason 재작성 없음) — 병합 3분기 중
    'active freq 킬 존재' 분기. '무킬 → entry_only 신규 발동' 분기는
    test_check_freq_kill_at_threshold_triggers 가 커버."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(5):
        check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
    first_reason = get_kill_info()["reason"]
    assert first_reason.startswith("매매빈도")

    check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=10))   # 6회째(재도달)
    assert get_kill_info()["reason"] == first_reason     # no-op — reason 불변
    assert get_kill_mode() == KillMode.ENTRY_ONLY


def test_isolated_thread_freq_state_does_not_touch_live(monkeypatch, tmp_path):
    """S2 sl-freq-deque-shared-across-isolation pin: isolated_state_paths 스레드의 시뮬 체결은
    자기 thread-local deque/tmp kill 경로에만 기록 — 라이브 전역 deque(_TRADE_FREQ)·라이브 kill
    파일은 무접촉(백테 시뮬이 라이브 freq-kill 카운트에 합산되던 교차 오염 차단). with 종료 후
    같은 스레드의 freq 상태 소스가 전역으로 원복되는 것까지 pin."""
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(2):                                   # 라이브(메인) 스레드 2회 기록
        check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=i))
    assert len(ks_module._TRADE_FREQ) == 2

    iso_kill = tmp_path / "iso_kill.json"
    iso_freq = tmp_path / "iso" / "freq_deque.json"
    out = {}

    def run_isolated():
        with ks_module.isolated_state_paths(str(iso_kill), str(iso_freq)):
            fired = False
            for i in range(5):                           # 격리 스레드 5회 → 자체 임계 도달
                fired = check_freq_kill("BTCUSDT", "BUY", now=now + timedelta(seconds=30 + i))
            out["fired"] = fired
            out["iso_len"] = len(ks_module._freq_deque())
        # with 종료 후 원복: 이 스레드의 freq 소스도 라이브 전역으로 복귀
        out["restored_is_global"] = ks_module._freq_deque() is ks_module._TRADE_FREQ

    t = threading.Thread(target=run_isolated)
    t.start()
    t.join(timeout=10)
    assert out["fired"] is True                          # 격리 컨텍스트 자체 판정은 정상 작동
    assert out["iso_len"] == 5
    assert out["restored_is_global"] is True             # 원복 pin
    assert len(ks_module._TRADE_FREQ) == 2               # 라이브 deque 불변(시뮬 미합산)
    assert is_kill_active() is False                     # 라이브 kill 파일 무접촉
    assert json.loads(iso_kill.read_text())["active"] is True   # 격리 킬은 자기 tmp 경로에만
