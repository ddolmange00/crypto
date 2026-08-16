"""runtime.lock status reports the real lock, not persistent PID text."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scripts.ops.crypto_ctl import lock_is_held

_IS_WINDOWS = sys.platform == "win32"


def test_persistent_unlocked_lock_file_is_not_reported_as_held(tmp_path: Path) -> None:
    path = tmp_path / "runtime.lock"
    path.write_text("87913", encoding="ascii")

    assert lock_is_held(path) is False


def test_actively_held_lock_is_reported_as_held(tmp_path: Path) -> None:
    path = tmp_path / "runtime.lock"
    # Use the production lease implementation so POSIX/Windows stay in lockstep.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "00_auto_trade" / "src"))
    from auto_trade.infra.process_lock import ProcessLease

    lease = ProcessLease.acquire(path)
    try:
        assert lock_is_held(path) is True
    finally:
        lease.release()
    assert lock_is_held(path) is False


@pytest.mark.skipif(_IS_WINDOWS, reason="POSIX fcntl stress is covered by ProcessLease tests")
def test_posix_fcntl_held_probe_compat(tmp_path: Path) -> None:
    import fcntl
    import os

    path = tmp_path / "runtime.lock"
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert lock_is_held(path) is True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_windows_taskkill_failure_is_not_reported_as_success(monkeypatch) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    class _Result:
        returncode = 5
        stdout = ""
        stderr = "Access is denied"

    class _WinHelpers:
        @staticmethod
        def run_hidden(*_args, **_kwargs):
            return _Result()

    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setitem(sys.modules, "win_process", _WinHelpers)

    with pytest.raises(OSError, match="taskkill failed"):
        crypto_ctl._terminate_pid(424242, force=True)


def test_windows_python_bin_prefers_dedicated_venv(monkeypatch, tmp_path: Path) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    dedicated = tmp_path / ".venv-win" / "Scripts" / "python.exe"
    legacy = tmp_path / ".venv" / "Scripts" / "python.exe"
    dedicated.parent.mkdir(parents=True)
    legacy.parent.mkdir(parents=True)
    dedicated.write_bytes(b"")
    legacy.write_bytes(b"")

    monkeypatch.delenv("CRYPTO_OPS_PYTHON", raising=False)
    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setattr(crypto_ctl, "ROOT", tmp_path)

    assert crypto_ctl.python_bin() == str(dedicated)


def test_windows_bot_spawn_closes_unrelated_handles_but_keeps_log_as_stdout(
    monkeypatch, tmp_path: Path
) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    class FakeStartupInfo:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = None

    seen = {}

    class FakeProcess:
        pid = 424242

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["kwargs"] = kwargs
        return FakeProcess()

    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setattr(crypto_ctl.subprocess, "STARTUPINFO", FakeStartupInfo)
    monkeypatch.setattr(crypto_ctl.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    monkeypatch.setattr(crypto_ctl.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(crypto_ctl.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(crypto_ctl.subprocess, "Popen", fake_popen)

    before = len(crypto_ctl._SPAWN_LOG_HANDLES)
    try:
        pid = crypto_ctl._spawn(
            ["python.exe", "-m", "auto_trade.app", "run"],
            tmp_path / "bot.log",
            {},
            dry_run=False,
        )
        assert pid == 424242
        assert seen["kwargs"]["close_fds"] is True
        assert seen["kwargs"]["stdout"].name == str(tmp_path / "bot.log")
        assert seen["kwargs"]["stderr"] is crypto_ctl.subprocess.STDOUT
    finally:
        for handle in crypto_ctl._SPAWN_LOG_HANDLES[before:]:
            handle.close()
        del crypto_ctl._SPAWN_LOG_HANDLES[before:]


def test_console_output_degrades_unencodable_glyphs_without_crashing() -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    rendered = crypto_ctl._console_safe("bot stopped ❌", "cp949")

    assert rendered == "bot stopped ?"


@pytest.mark.parametrize(
    "command, expected",
    [
        (
            r'C:\Python312\python.exe -m auto_trade.app run --data-dir data/auto_trade_runtime',
            True,
        ),
        (
            r'C:\Python312\python.exe -m auto_trade.app run --data-dir=C:\other\runtime',
            False,
        ),
        (r'C:\Python312\python.exe -m auto_trade.app scan-once --data-dir scratch', False),
        (r'C:\Python312\python.exe -m auto_trade.app --help', False),
        (r'C:\Python312\python.exe -m auto_trade.app kill-manual --reason probe', False),
    ],
)
def test_bot_process_match_requires_the_exact_long_lived_runner(command, expected) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    assert crypto_ctl._command_has_bot_runtime(command) is expected


def test_start_checks_the_actual_lock_not_a_reused_forensic_pid(monkeypatch) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    spawned = []
    monkeypatch.setattr(crypto_ctl, "find_processes", lambda _target: [])
    monkeypatch.setattr(crypto_ctl, "lock_pid", lambda: 424242)
    monkeypatch.setattr(crypto_ctl, "pid_alive", lambda _pid: True)
    monkeypatch.setattr(crypto_ctl, "lock_is_held", lambda: False)
    monkeypatch.setattr(crypto_ctl, "load_env_file", lambda: {})
    monkeypatch.setattr(crypto_ctl, "env_report", lambda _env: "env ok")
    monkeypatch.setattr(crypto_ctl, "child_env", lambda **_kwargs: {})
    monkeypatch.setattr(
        crypto_ctl,
        "_spawn",
        lambda cmd, *_args, **_kwargs: spawned.append(cmd) or 123,
    )

    assert crypto_ctl.start_bot(dry_run=False, with_dash=False) == 0
    assert spawned and spawned[0][-3:] == ["run", "--data-dir", "data/auto_trade_runtime"]


def _capture_start_calls(monkeypatch):
    """Replace both start lanes so dispatch decisions are observable without spawning."""
    import scripts.ops.crypto_ctl as crypto_ctl

    seen: dict = {"bot_with_dash": None, "dash_started": False}

    def fake_start_bot(dry_run, with_dash):
        seen["bot_with_dash"] = with_dash
        if with_dash:
            return crypto_ctl.start_dash(dry_run)
        return 0

    def fake_start_dash(dry_run):
        seen["dash_started"] = True
        return 0

    monkeypatch.setattr(crypto_ctl, "start_bot", fake_start_bot)
    monkeypatch.setattr(crypto_ctl, "start_dash", fake_start_dash)
    return seen


def test_bot_start_does_not_start_the_retired_dashboard(monkeypatch) -> None:
    """U-i: `:9102` 는 은퇴 표면이다 — `bot start` 가 그것을 동반 기동하면 안 된다."""
    import scripts.ops.crypto_ctl as crypto_ctl

    seen = _capture_start_calls(monkeypatch)
    assert crypto_ctl.main(["bot", "start", "--dry-run"]) == 0
    assert seen["bot_with_dash"] is False
    assert seen["dash_started"] is False


def test_bot_start_with_dash_is_explicit_opt_in(monkeypatch) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    seen = _capture_start_calls(monkeypatch)
    assert crypto_ctl.main(["bot", "start", "--with-dash", "--dry-run"]) == 0
    assert seen["bot_with_dash"] is True
    assert seen["dash_started"] is True


def test_all_start_still_covers_the_dash_target(monkeypatch) -> None:
    """`all` 은 대시보드를 명시적으로 지목한 타깃이므로 여전히 함께 기동한다."""
    import scripts.ops.crypto_ctl as crypto_ctl

    seen = _capture_start_calls(monkeypatch)
    assert crypto_ctl.main(["all", "start", "--dry-run"]) == 0
    assert seen["bot_with_dash"] is True
    assert seen["dash_started"] is True


def test_dash_start_announces_retirement(monkeypatch, capsys) -> None:
    """수동 기동은 남기되 은퇴 사실을 말한다(조용한 부활 금지)."""
    import scripts.ops.crypto_ctl as crypto_ctl

    monkeypatch.setattr(crypto_ctl, "find_processes", lambda _target: [])
    monkeypatch.setattr(crypto_ctl, "port_listener_pids", lambda: [])
    assert crypto_ctl.start_dash(dry_run=True) == 0
    out = capsys.readouterr().out
    assert "은퇴" in out and str(crypto_ctl.DASH_PORT) in out
    assert str(crypto_ctl.DESK_PORT) in out  # 라이브 UI 로 안내


def test_stop_returns_failure_when_process_survives_force(monkeypatch) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    proc = crypto_ctl.ProcessMatch(424242, "00:01", "python -m auto_trade.app", None, ["lock"])
    monkeypatch.setattr(crypto_ctl, "_terminate_pid", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(crypto_ctl, "pid_alive", lambda _pid: True)
    monkeypatch.setattr(crypto_ctl.time, "sleep", lambda _seconds: None)

    assert crypto_ctl._stop_procs("bot", [proc], grace=0.0, dry_run=False) == 1


def test_windows_bot_stop_uses_named_event_before_taskkill(monkeypatch) -> None:
    import scripts.ops.crypto_ctl as crypto_ctl

    proc = crypto_ctl.ProcessMatch(424242, "00:01", "python -m auto_trade.app", None, ["lock"])
    terminated = []
    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setattr(crypto_ctl, "pid_alive", lambda _pid: False)
    monkeypatch.setattr(
        crypto_ctl,
        "_terminate_pid",
        lambda pid, *, force: terminated.append((pid, force)),
    )

    assert crypto_ctl._stop_procs(
        "bot",
        [proc],
        grace=0.0,
        dry_run=False,
        windows_graceful_request=lambda: True,
    ) == 0
    assert terminated == []
