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
    from auto_trade.storage.process_lock import ProcessLease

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
    monkeypatch.setattr(crypto_ctl.subprocess, "NORMAL_PRIORITY_CLASS", 0x20, raising=False)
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
        # astra A6b #1: a bot started via the (BELOW_NORMAL) Desk must not inherit that class.
        assert seen["kwargs"]["creationflags"] & 0x20
        assert seen["kwargs"]["creationflags"] == 0x08000200 | 0x20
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

    assert crypto_ctl.start_bot(dry_run=False) == 0
    assert spawned and spawned[0][-3:] == ["run", "--data-dir", "data/auto_trade_runtime"]


def test_the_retired_dashboard_targets_are_gone(monkeypatch, capsys) -> None:
    """U-i 은퇴 **완료**: `dash`/`all` 타깃도 `--with-dash` 도 더는 존재하지 않는다.

    구 테스트는 "동반 기동만 안 하면 된다"를 잠갔다 — 이제 그 표면 자체가 삭제됐으므로
    잠글 계약은 "부활 경로가 없다"이다(조용한 부활 금지).
    """
    import scripts.ops.crypto_ctl as crypto_ctl

    for name in ("start_dash", "stop_dash", "status_dash", "DASH_PORT", "DASH_MODULE"):
        assert not hasattr(crypto_ctl, name), f"은퇴한 대시보드 심볼이 남아 있습니다: {name}"
    for argv in (["dash", "start"], ["all", "restart"], ["bot", "start", "--with-dash"]):
        with pytest.raises(SystemExit):
            crypto_ctl.main(argv + ["--dry-run"])


def test_bot_start_points_at_the_desk_ui(monkeypatch, capsys) -> None:
    """라이브 UI 안내는 데스크(:9103) 하나다."""
    import scripts.ops.crypto_ctl as crypto_ctl

    monkeypatch.setattr(crypto_ctl, "find_processes", lambda _target: [])
    monkeypatch.setattr(crypto_ctl, "lock_is_held", lambda: False)
    monkeypatch.setattr(crypto_ctl, "load_env_file", lambda: {})
    monkeypatch.setattr(crypto_ctl, "env_report", lambda _env: "env ok")
    monkeypatch.setattr(crypto_ctl, "child_env", lambda **_kwargs: {})

    assert crypto_ctl.main(["bot", "start", "--dry-run", "--backend", "arm-a"]) == 0
    out = capsys.readouterr().out
    assert str(crypto_ctl.DESK_PORT) in out
    assert "9102" not in out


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


# ───────────── keepalive 의사(desired state) 계약 — 대표님 2026-09-05 ─────────────
# "keepalive 로 하는데, 내가 수동으로 봇을 종료시키면 다시 안 켜지고, 내가 다시 켰을 때부터 keepalive."


def _isolate_flag(monkeypatch, tmp_path: Path):
    import scripts.ops.crypto_ctl as crypto_ctl

    flag = tmp_path / "auto_trade_runtime" / "autotrade_enabled"
    monkeypatch.setattr(crypto_ctl, "AUTOTRADE_FLAG", flag)
    monkeypatch.setattr(crypto_ctl, "say", lambda *_a, **_k: None)
    return crypto_ctl, flag


def test_manual_stop_clears_the_desire_and_keepalive_stays_down(monkeypatch, tmp_path: Path) -> None:
    crypto_ctl, flag = _isolate_flag(monkeypatch, tmp_path)
    started: list[bool] = []
    monkeypatch.setattr(crypto_ctl, "find_processes", lambda _k: [])
    monkeypatch.setattr(crypto_ctl, "open_positions", lambda: 0)
    monkeypatch.setattr(crypto_ctl, "kill_state", lambda: None)
    monkeypatch.setattr(crypto_ctl, "_stop_procs", lambda *a, **k: 0)
    monkeypatch.setattr(
        crypto_ctl, "start_bot",
        lambda dry_run, record_desire=True: started.append(record_desire) or 0,
    )

    flag.parent.mkdir(parents=True)
    flag.write_text("on\n", encoding="utf-8")
    assert crypto_ctl.stop_bot(1.0, False) == 0          # 사람의 종료 의사
    assert not flag.exists()                              # OFF 가 durable 로 기록됐다
    assert crypto_ctl.keepalive_bot(False) == 0           # 스케줄러 잡은 …
    assert started == []                                  # … 부활시키지 않는다(rc=0, 거짓 failed 없음)


def test_manual_start_records_the_desire_and_keepalive_resumes(monkeypatch, tmp_path: Path) -> None:
    crypto_ctl, flag = _isolate_flag(monkeypatch, tmp_path)
    spawned: list[list[str]] = []
    monkeypatch.setattr(crypto_ctl, "find_processes", lambda _k: [])
    monkeypatch.setattr(crypto_ctl, "lock_pid", lambda: None)
    monkeypatch.setattr(crypto_ctl, "lock_is_held", lambda *_a: False)
    monkeypatch.setattr(crypto_ctl, "load_env_file", lambda: {})
    monkeypatch.setattr(crypto_ctl, "env_report", lambda _m: "")
    monkeypatch.setattr(crypto_ctl, "child_env", lambda **_k: {})
    monkeypatch.setattr(crypto_ctl, "_spawn", lambda cmd, *_a, **_k: spawned.append(cmd) or 4242)

    assert not flag.exists()
    assert crypto_ctl.keepalive_bot(False) == 0
    assert spawned == []                                  # OFF 면 keepalive 는 아무것도 안 한다
    assert crypto_ctl.start_bot(False) == 0               # 사람이 다시 켬
    assert flag.exists() and flag.read_text(encoding="utf-8").startswith("on")
    assert len(spawned) == 1
    assert crypto_ctl.keepalive_bot(False) == 0           # 이제부터 keepalive 가 살린다
    assert len(spawned) == 2
    assert flag.read_text(encoding="utf-8").startswith("on")   # keepalive 는 의사를 다시 쓰지 않는다


def test_restart_does_not_touch_the_desire(monkeypatch, tmp_path: Path) -> None:
    import argparse

    crypto_ctl, flag = _isolate_flag(monkeypatch, tmp_path)
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        crypto_ctl, "stop_bot",
        lambda grace, dry_run, record_desire=True: calls.append(("stop", record_desire)) or 0,
    )
    monkeypatch.setattr(
        crypto_ctl, "start_bot",
        lambda dry_run, record_desire=True: calls.append(("start", record_desire)) or 0,
    )
    args = argparse.Namespace(grace=1.0, dry_run=False, log_lines=5)
    assert crypto_ctl.dispatch("bot", "restart", args) == 0
    assert calls == [("stop", False), ("start", False)]
    assert crypto_ctl.dispatch("bot", "stop", args) == 0
    assert calls[-1] == ("stop", True)
    assert crypto_ctl.dispatch("bot", "start", args) == 0
    assert calls[-1] == ("start", True)


def test_windows_without_psutil_holds_judgment_instead_of_reporting_not_running(
    monkeypatch, capsys
) -> None:
    """2026-09-05 실사고 잠금: psutil 없는 인터프리터(시스템 python3)로 실행된 CLI 가 하트비트
    8초로 가동 중인 봇(PID 3112)을 "❌ 미가동 / 🚨 봇이 일하고 있지 않습니다" 로 찍었다.

    열람 불가는 **판정 보류(rc 2)** 여야 하고, stop/restart/start 는 자동매매 의사 플래그·
    spawn·terminate 어느 것도 건드리기 전에 멈춰야 한다(빈 목록 = 거짓 정상 금지).
    """
    import scripts.ops.crypto_ctl as crypto_ctl

    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setitem(sys.modules, "psutil", None)  # `import psutil` → ImportError
    desire_writes: list = []
    monkeypatch.setattr(
        crypto_ctl, "set_autotrade_desired", lambda *args, **kwargs: desire_writes.append(args)
    )
    spawned: list = []
    monkeypatch.setattr(crypto_ctl, "_spawn", lambda *args, **kwargs: spawned.append(args) or 1)
    terminated: list = []
    monkeypatch.setattr(
        crypto_ctl, "_terminate_pid", lambda pid, **kwargs: terminated.append(pid)
    )

    for action in ("status", "stop", "restart", "start", "keepalive"):
        capsys.readouterr()
        rc = crypto_ctl.main(["bot", action])
        captured = capsys.readouterr()
        text = captured.out + captured.err
        assert rc == 2, (action, text)
        assert "프로세스 열람 불가" in text, (action, text)
        assert "판정 보류" in text, (action, text)
        assert "❌ 미가동" not in text and "일하고 있지 않습니다" not in text, (action, text)
    assert desire_writes == [] and spawned == [] and terminated == []


def test_ps_lines_never_returns_an_empty_table_when_windows_enumeration_is_impossible(
    monkeypatch,
) -> None:
    """방어선 2: dispatch 를 거치지 않는 호출자도 빈 목록이 아니라 typed 예외를 받는다."""
    import scripts.ops.crypto_ctl as crypto_ctl

    monkeypatch.setattr(crypto_ctl, "_IS_WINDOWS", True)
    monkeypatch.setitem(sys.modules, "psutil", None)
    with pytest.raises(crypto_ctl.ProcessEnumerationUnavailable):
        crypto_ctl._ps_lines()
    with pytest.raises(crypto_ctl.ProcessEnumerationUnavailable):
        crypto_ctl.find_processes("bot")


def test_ctl_wrapper_prefers_the_project_venv_interpreter_over_system_python3() -> None:
    """드리프트락: `./ctl` 이 시스템 python3 보다 프로젝트 venv 를 먼저 고른다(실사고의 뿌리).

    sh 스크립트라 파이썬 단위 테스트로 실행 결과를 잠글 수 없어 텍스트 순서 + `sh -n` 문법으로
    잠근다. 실행 증명은 세션 결과 문서의 `./ctl bot status` 인용이다.
    """
    import shutil
    import subprocess

    wrapper = Path(__file__).resolve().parents[1] / "ctl"
    text = wrapper.read_text(encoding="utf-8")
    assert "\r" not in text, "sh 래퍼에 CRLF 가 들어가면 셸이 해석하지 못한다"
    venv_win_at = text.index(".venv-win/Scripts/python.exe")
    venv_posix_at = text.index(".venv/bin/python")
    fallback_at = text.index("exec python3")
    assert venv_win_at < fallback_at and venv_posix_at < fallback_at
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("sh 없음 — 문법 검사 생략")
    assert subprocess.run([sh, "-n", str(wrapper)], capture_output=True).returncode == 0
