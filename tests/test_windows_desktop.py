from __future__ import annotations

import builtins
import io
import importlib.util
import subprocess
import sys
import threading
import time
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "desktop" / "windows" / "crypto_trader.py"


def _load_shell():
    spec = importlib.util.spec_from_file_location("crypto_trader_windows_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_shell_resolves_current_project_root():
    shell = _load_shell()
    assert shell.ROOT == ROOT
    assert shell.DESK_SCRIPT == ROOT / "scripts" / "ops" / "crypto_desk.py"


def test_missing_webview_does_not_start_desk(monkeypatch):
    shell = _load_shell()
    calls = []
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "webview":
            raise ImportError("missing in test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(shell, "_run_desk_flag", lambda *args, **kwargs: calls.append(args) or 0)
    monkeypatch.setattr(shell, "_fail_dialog", lambda _message: None)

    assert shell.main([]) == 3
    assert calls == []


def test_window_starts_maximized_with_a_dpi_safe_restore_size(monkeypatch):
    shell = _load_shell()
    created = {}

    class ClosedEvent:
        def __iadd__(self, _callback):
            return self

    fake_window = types.SimpleNamespace(events=types.SimpleNamespace(closed=ClosedEvent()))

    def create_window(*args, **kwargs):
        created["args"] = args
        created["kwargs"] = kwargs
        return fake_window

    fake_webview = types.SimpleNamespace(create_window=create_window, start=lambda: None)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(shell, "_run_desk_flag", lambda *_args, **_kwargs: 0)

    assert shell.main([]) == 0
    assert created["kwargs"]["maximized"] is True
    assert created["kwargs"]["width"] == 1280
    assert created["kwargs"]["height"] == 800
    assert created["kwargs"]["min_size"] == (800, 560)


def test_pyinstaller_spec_does_not_bundle_repo_or_secrets():
    text = (ROOT / "desktop" / "windows" / "CryptoTrader.spec").read_text(encoding="utf-8")
    assert "datas=[]" in text
    assert "Tree(" not in text
    assert ".env" not in text
    assert "project_secrets" not in text


def test_windows_ctl_wrappers_force_utf8_python_output():
    powershell = (ROOT / "ctl.ps1").read_text(encoding="utf-8")
    batch = (ROOT / "ctl.bat").read_text(encoding="utf-8")

    assert '& $Py -X utf8' in powershell
    assert '"%PY%" -X utf8' in batch


def test_windowed_shell_persists_failures_for_diagnostics(tmp_path, monkeypatch):
    shell = _load_shell()
    log = tmp_path / "crypto_trader_windows.log"
    monkeypatch.setattr(shell, "ERROR_LOG", log)

    shell._write_error_log("desk ensure failed")

    assert "desk ensure failed" in log.read_text(encoding="utf-8")


def test_desk_ensure_timeout_is_controlled_logged_and_uses_console_python(tmp_path, monkeypatch):
    shell = _load_shell()
    log = tmp_path / "crypto_trader_windows.log"
    seen = {}

    def timeout_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["timeout"] = kwargs.get("timeout")
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(shell, "ERROR_LOG", log)
    monkeypatch.setattr(shell, "run_hidden", timeout_run)

    assert shell._run_desk_flag("--ensure", wait=True) == 124
    assert Path(seen["cmd"][0]).name.lower() == "python.exe"
    assert seen["cmd"][-2:] == ["--owner-token", shell._OWNER_TOKEN]
    assert seen["timeout"] == 75.0
    text = log.read_text(encoding="utf-8")
    assert "desk --ensure timed out after 75.0s" in text
    assert "TimeoutExpired" in text


def test_windowed_shell_logs_nonzero_ensure_when_stderr_stream_is_absent(tmp_path, monkeypatch):
    shell = _load_shell()
    log = tmp_path / "crypto_trader_windows.log"
    failed = subprocess.CompletedProcess(["fake"], 7, stdout="", stderr="ensure failed")
    monkeypatch.setattr(shell, "ERROR_LOG", log)
    monkeypatch.setattr(shell, "run_hidden", lambda *_args, **_kwargs: failed)
    monkeypatch.setattr(shell.sys, "stderr", None)

    assert shell._run_desk_flag("--ensure", wait=True) == 7
    assert "ensure failed" in log.read_text(encoding="utf-8")


def test_windowed_shell_legacy_stderr_cannot_mask_unicode_ensure_failure(tmp_path, monkeypatch):
    shell = _load_shell()
    log = tmp_path / "crypto_trader_windows.log"
    failed = subprocess.CompletedProcess(
        ["fake"], 7, stdout="", stderr="port occupied — retry → close",
    )
    raw = io.BytesIO()
    legacy_stderr = io.TextIOWrapper(raw, encoding="cp949", errors="strict")
    monkeypatch.setattr(shell, "ERROR_LOG", log)
    monkeypatch.setattr(shell, "run_hidden", lambda *_args, **_kwargs: failed)
    monkeypatch.setattr(shell.sys, "stderr", legacy_stderr)

    assert shell._run_desk_flag("--ensure", wait=True) == 7
    legacy_stderr.flush()
    rendered = raw.getvalue().decode("cp949")
    assert "UnicodeEncodeError" not in rendered
    assert r"\u2014" in rendered
    assert "→" in rendered or r"\u2192" in rendered
    assert "port occupied — retry → close" in log.read_text(encoding="utf-8")


def test_async_teardown_redirects_output_to_durable_shell_log(tmp_path, monkeypatch):
    shell = _load_shell()
    log = tmp_path / "crypto_trader_windows.log"
    seen = {}

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["stdout"] = kwargs["stdout"]
        seen["stderr"] = kwargs["stderr"]
        return object()

    monkeypatch.setattr(shell, "ERROR_LOG", log)
    monkeypatch.setattr(shell, "popen_hidden", fake_popen)

    assert shell._run_desk_flag("--teardown", wait=False) == 0
    assert seen["stdout"] is seen["stderr"]
    assert Path(seen["stdout"].name) == log
    assert seen["stdout"].closed is True


def test_windows_hidden_process_decodes_utf8_and_system_console_bytes(monkeypatch):
    from scripts.ops import win_process

    outputs = iter([
        subprocess.CompletedProcess(["fake"], 0, "정상".encode("utf-8"), b""),
        subprocess.CompletedProcess(["fake"], 0, "종료".encode("cp949"), b""),
    ])
    monkeypatch.setattr(win_process.subprocess, "run", lambda *_args, **_kwargs: next(outputs))

    assert win_process.run_hidden(["fake"]).stdout == "정상"
    assert win_process.run_hidden(["fake"]).stdout == "종료"


def test_windows_detached_process_closes_unrelated_inherited_handles(monkeypatch):
    from scripts.ops import win_process

    class FakeStartupInfo:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = None

    monkeypatch.setattr(win_process, "_IS_WINDOWS", True)
    monkeypatch.setattr(win_process, "_CREATE_NO_WINDOW", 0x08000000)
    monkeypatch.setattr(win_process.subprocess, "STARTUPINFO", FakeStartupInfo)
    monkeypatch.setattr(win_process.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    monkeypatch.setattr(win_process.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)

    kwargs = win_process.detached_popen_kwargs()

    assert kwargs["close_fds"] is True
    # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS (hot-fix 7,
    # 2026-09-13: detached desk children yield to the bot).
    assert kwargs["creationflags"] == 0x08004200
    assert kwargs["startupinfo"].dwFlags == 1
    assert kwargs["startupinfo"].wShowWindow == 0


def test_windows_detached_grandchild_does_not_hold_parent_capture_pipe():
    if sys.platform != "win32":
        return

    parent_code = (
        "import subprocess, sys; "
        "from scripts.ops.win_process import popen_hidden; "
        "popen_hidden([sys.executable, '-c', 'import time; time.sleep(1.5)'], "
        "detached=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "print('parent-done')"
    )
    started = time.monotonic()
    completed = subprocess.run(
        [sys.executable, "-c", parent_code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=1.0,
    )

    assert completed.returncode == 0
    assert completed.stdout.strip() == "parent-done"
    assert time.monotonic() - started < 1.0


def test_explicit_content_cycle_runs_only_the_source_interpreter(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append([str(part) for part in cmd])
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(crypto_desk, "_IS_WINDOWS", False)
    monkeypatch.setattr(crypto_desk, "_interpretation_db_path", lambda: tmp_path / "content.sqlite3")
    monkeypatch.setattr(
        crypto_desk,
        "_llm_status",
        lambda **_kwargs: {"connection": {"ready": True, "provider": "ollama-local"}},
    )
    monkeypatch.setattr(crypto_desk.subprocess, "run", fake_run)

    crypto_desk._content_interpretation_cycle()

    assert [Path(command[1]).name for command in calls] == ["ollama_desk_brief.py"]
    assert calls[0][2:4] == ["--content-only", "--content-store"]
    assert calls[0][4] == str(tmp_path / "content.sqlite3")
    assert all(command[0] == crypto_desk._python_bin(windowed=False) for command in calls)


def test_windows_desk_ctl_children_force_utf8(monkeypatch):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_IS_WINDOWS", True)
    monkeypatch.setattr(crypto_desk, "_python_bin", lambda **_kwargs: "python.exe")
    command = crypto_desk._ctl_cmd("bot", "status")
    assert command[1:3] == ["-X", "utf8"]
    assert Path(command[3]).resolve() == crypto_desk.CTL_PY.resolve()


def test_desk_ensure_schedules_observe_autostart_without_waiting(monkeypatch):
    from scripts.ops import crypto_desk

    scheduled = []
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: True)
    monkeypatch.setattr(
        crypto_desk, "_schedule_observe_mode_bot", lambda token=None: scheduled.append(token)
    )
    monkeypatch.setattr(
        crypto_desk,
        "_ensure_observe_mode_bot",
        lambda token=None: (_ for _ in ()).throw(AssertionError("ensure must not wait for bot autostart")),
    )

    assert crypto_desk._ensure() == 0
    assert scheduled == [None]


def test_ready_desk_survives_optional_observe_autostart_spawn_failure(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: True)
    monkeypatch.setattr(
        crypto_desk,
        "_schedule_observe_mode_bot",
        lambda token=None: (_ for _ in ()).throw(OSError("spawn denied")),
    )

    assert crypto_desk._ensure() == 0
    assert "autostart scheduling failed" in (tmp_path / "boot.log").read_text(encoding="utf-8")


def test_new_desktop_owner_supersedes_stale_teardown(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")

    crypto_desk._claim_owner("new-window")

    assert crypto_desk._teardown("old-window") == 0
    assert (tmp_path / "owner").read_text(encoding="ascii").strip() == "new-window"
    assert "owner was superseded" in (tmp_path / "boot.log").read_text(encoding="utf-8")


def test_teardown_serializes_desk_cleanup_before_next_owner_claim(monkeypatch, tmp_path):
    """lifecycle lease 직렬화 계약: teardown 이 lease 를 잡고 있는 동안 새 owner claim 은
    대기한다. (2026-09-03 봇-앱 분리 계약으로 teardown 은 봇을 건드리지 않으므로, 랑데부
    지점을 구 stop_bot 훅에서 데스크 정리 경로의 포트 프로브로 옮겼다 — 계약 자체는 동일.)"""
    from scripts.ops import crypto_ctl, crypto_desk

    monkeypatch.setitem(sys.modules, "crypto_ctl", crypto_ctl)
    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")

    probe_entered = threading.Event()
    allow_probe = threading.Event()
    claim_finished = threading.Event()
    failures = []

    def blocking_port_probe(_port):
        probe_entered.set()
        assert allow_probe.wait(2.0)
        return False

    def teardown_old():
        try:
            crypto_desk._teardown("old-window")
        except BaseException as exc:  # surfaced in the test thread below
            failures.append(exc)

    def claim_new():
        try:
            crypto_desk._claim_owner("new-window")
            claim_finished.set()
        except BaseException as exc:
            failures.append(exc)

    monkeypatch.setattr(crypto_desk, "_port_in_use", blocking_port_probe)
    crypto_desk._claim_owner("old-window")
    teardown_thread = threading.Thread(target=teardown_old)
    claim_thread = threading.Thread(target=claim_new)
    teardown_thread.start()
    assert probe_entered.wait(2.0)
    claim_thread.start()
    assert not claim_finished.wait(0.15)
    allow_probe.set()
    teardown_thread.join(2.0)
    claim_thread.join(2.0)

    assert failures == []
    assert claim_finished.is_set()
    assert (tmp_path / "owner").read_text(encoding="ascii").strip() == "new-window"


def test_failed_ensure_restores_previous_desktop_owner(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: False)
    monkeypatch.setattr(crypto_desk, "_FOREIGN_PORT_GRACE_SECONDS", 0.0)
    crypto_desk._claim_owner("old-window")

    import pytest

    with pytest.raises(SystemExit, match="NON-desk process"):
        crypto_desk._ensure("new-window")

    assert (tmp_path / "owner").read_text(encoding="ascii").strip() == "old-window"


def test_ensure_waits_for_a_booting_desk_to_become_signed(monkeypatch, tmp_path):
    """부팅-창 오판 봉합(2026-09-03): 소켓만 바인드된 우리 데스크는 grace 안에 서명된다."""
    from scripts.ops import crypto_desk

    clock = {"now": 0.0}
    probes = iter([False, False, True])
    spawned = []
    scheduled = []
    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: next(probes))
    monkeypatch.setattr(crypto_desk, "_spawn_logged_detached", lambda cmd: spawned.append(list(cmd)) or object())
    monkeypatch.setattr(crypto_desk, "_schedule_observe_mode_bot", lambda token=None: scheduled.append(token))
    monkeypatch.setattr(crypto_desk.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(crypto_desk.time, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))

    assert crypto_desk._ensure("new-window") == 0
    assert spawned == []  # 이미 떠 있는(부팅 중이던) 데스크를 제시 — 이중 기동 없음
    assert scheduled == ["new-window"]
    assert "became signed during the boot grace window" in (tmp_path / "boot.log").read_text(encoding="utf-8")


def test_ensure_still_refuses_a_listener_that_never_signs(monkeypatch, tmp_path):
    """grace 는 스푸핑 방어를 무르지 않는다 — 끝까지 무서명이면 종전과 같은 거부."""
    from scripts.ops import crypto_desk

    import pytest

    clock = {"now": 0.0}
    probe_calls = []

    def never_signs(_port):
        probe_calls.append(clock["now"])
        return False

    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", never_signs)
    monkeypatch.setattr(crypto_desk.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(crypto_desk.time, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))

    with pytest.raises(SystemExit, match="NON-desk process"):
        crypto_desk._ensure("new-window")

    assert len(probe_calls) > 1  # 한 발이 아니라 grace 창 동안 재시도했다
    assert clock["now"] <= crypto_desk._FOREIGN_PORT_GRACE_SECONDS + 1.0  # 유한 종료


def test_ensure_rechecks_port_after_signature_probe_race(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    port_states = iter([True, False])
    spawned = []
    scheduled = []
    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: next(port_states))
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: False)
    monkeypatch.setattr(
        crypto_desk,
        "_spawn_logged_detached",
        lambda cmd: spawned.append(list(cmd)) or object(),
    )
    monkeypatch.setattr(crypto_desk, "_wait_for_desk_ready", lambda _timeout: True)
    monkeypatch.setattr(
        crypto_desk,
        "_schedule_observe_mode_bot",
        lambda token=None: scheduled.append(token),
    )

    assert crypto_desk._ensure("new-window") == 0
    assert len(spawned) == 1
    assert Path(spawned[0][0]).name.lower() in {"python.exe", "pythonw.exe"}
    assert scheduled == ["new-window"]
    assert "released during ownership probe" in (tmp_path / "boot.log").read_text(encoding="utf-8")


def test_windows_taskkill_failure_preserves_owner_and_returns_failure(monkeypatch, tmp_path):
    from scripts.ops import crypto_ctl, crypto_desk

    class FailedTaskkill:
        returncode = 5
        stdout = ""
        stderr = "Access is denied"

    class WinHelpers:
        @staticmethod
        def run_hidden(*_args, **_kwargs):
            return FailedTaskkill()

    clock = {"now": 0.0}
    monkeypatch.setitem(sys.modules, "crypto_ctl", crypto_ctl)
    monkeypatch.setattr(crypto_desk, "_IS_WINDOWS", True)
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(crypto_desk, "_win_helpers", lambda: WinHelpers)
    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", lambda _port: True)
    monkeypatch.setattr(crypto_desk.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(
        crypto_desk.time,
        "sleep",
        lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
    )
    monkeypatch.setattr(crypto_ctl, "open_positions", lambda: 1)
    monkeypatch.setattr(crypto_ctl, "port_listener_pids", lambda _port: [424242])
    crypto_desk._claim_owner("current-window")

    assert crypto_desk._teardown("current-window") == 1
    assert (tmp_path / "owner").read_text(encoding="ascii").strip() == "current-window"


def test_observe_autostart_helper_is_a_detached_internal_cli(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    calls = []
    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(
        crypto_desk,
        "_detached_popen",
        lambda cmd, **kwargs: calls.append((list(cmd), kwargs)) or object(),
    )

    crypto_desk._schedule_observe_mode_bot("current-window")

    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert "--observe-autostart" in cmd
    assert cmd[-2:] == ["--owner-token", "current-window"]
    assert Path(cmd[0]).name.lower() == "python.exe"
    assert cmd[1:3] == ["-X", "utf8"]
    assert Path(cmd[3]).resolve() == Path(crypto_desk.__file__).resolve()
    assert Path(kwargs["cwd"]) == crypto_desk.PROJECT_ROOT


def test_stale_observe_autostart_helper_cannot_probe_or_start_bot(monkeypatch, tmp_path):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    monkeypatch.setattr(
        crypto_desk.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("stale helper probed desk")),
    )
    crypto_desk._claim_owner("new-window")

    crypto_desk._ensure_observe_mode_bot("old-window")

    assert "owner was superseded" in (tmp_path / "boot.log").read_text(encoding="utf-8")


def _autostart_fixture(monkeypatch, tmp_path, *, autotrade_on: bool, status: dict):
    from scripts.ops import crypto_desk

    monkeypatch.setattr(crypto_desk, "_DESK_BOOT_LOG", tmp_path / "boot.log")
    monkeypatch.setattr(crypto_desk, "_DESK_OWNER_FILE", tmp_path / "owner")
    monkeypatch.setattr(crypto_desk, "_DESK_LIFECYCLE_LOCK", tmp_path / "lifecycle.lock")
    flag = tmp_path / "autotrade_enabled"
    if autotrade_on:
        flag.write_text("on\n", encoding="utf-8")
    monkeypatch.setattr(crypto_desk, "_AUTOTRADE_FLAG", flag)

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(
        crypto_desk.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _Resp(crypto_desk.json.dumps(status).encode("utf-8")),
    )
    ctl_calls = []
    monkeypatch.setattr(crypto_desk, "_IS_WINDOWS", False)
    monkeypatch.setattr(
        crypto_desk.subprocess,
        "run",
        lambda cmd, **_kwargs: ctl_calls.append(list(cmd))
        or subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr=""),
    )
    crypto_desk._claim_owner("window")
    return crypto_desk, flag, ctl_calls


def test_manual_stop_is_not_revived_by_kill_latch_autostart(monkeypatch, tmp_path, capsys):
    # 2026-09-23 실사고: 토글 OFF(사람의 bot stop) + kill 래치 ON 에서 관측모드 자동기동이
    # `bot start` 를 불러 토글을 ON 으로 덮어쓰고 봇을 되살렸다.
    crypto_desk, flag, ctl_calls = _autostart_fixture(
        monkeypatch, tmp_path, autotrade_on=False, status={"bot_alive": False, "kill_active": True}
    )

    crypto_desk._ensure_observe_mode_bot("window")

    assert ctl_calls == []
    assert not flag.exists()
    assert "autotrade OFF (manual stop)" in capsys.readouterr().err


def test_autotrade_on_autostart_uses_keepalive_not_start(monkeypatch, tmp_path):
    crypto_desk, flag, ctl_calls = _autostart_fixture(
        monkeypatch, tmp_path, autotrade_on=True, status={"bot_alive": False, "kill_active": False}
    )

    crypto_desk._ensure_observe_mode_bot("window")

    assert len(ctl_calls) == 1
    assert ctl_calls[0][-2:] == ["bot", "keepalive"]
    assert "start" not in ctl_calls[0]


def test_desk_readiness_uses_absolute_deadline_including_http_probe(monkeypatch):
    from scripts.ops import crypto_desk

    clock = {"now": 0.0}
    probe_timeouts = []

    def ownership_probe(_port, *, timeout=3.0):
        probe_timeouts.append(timeout)
        clock["now"] += timeout  # upstream consumes its full timeout
        return False

    monkeypatch.setattr(crypto_desk, "_port_in_use", lambda _port: True)
    monkeypatch.setattr(crypto_desk, "_desk_owns_port", ownership_probe)
    monkeypatch.setattr(crypto_desk.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(crypto_desk.time, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))

    assert crypto_desk._wait_for_desk_ready(10.0) is False
    assert probe_timeouts
    assert max(probe_timeouts) <= 0.5
    assert clock["now"] <= 10.25


# ── priority yielding (hot-fix 7, 2026-09-13) ──────────────────────────────────────────────────

def _ops_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "scripts" / "ops"


def _load_win_process():
    spec = importlib.util.spec_from_file_location("win_process_under_test", _ops_dir() / "win_process.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_detached_children_start_below_normal_on_windows():
    import pytest
    wp = _load_win_process()
    if not wp._IS_WINDOWS:
        pytest.skip("Windows priority classes")
    flags = wp.detached_popen_kwargs()["creationflags"]
    assert flags & subprocess.BELOW_NORMAL_PRIORITY_CLASS
    assert flags & subprocess.CREATE_NEW_PROCESS_GROUP


def _spawn_yielding_child(kind: str) -> subprocess.Popen:
    code = (
        "import sys, time; sys.path.insert(0, %r); import win_process; "
        "print(win_process.yield_to_foreground(%r), flush=True); time.sleep(20)"
        % (str(_ops_dir()), kind)
    )
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)


def _real_interpreter(psutil, child: subprocess.Popen):
    """The venv ``python.exe`` is a launcher stub whose CHILD is the interpreter that ran the code
    (measured 2026-09-13: the stub stays at normal priority, the grandchild carries the change)."""
    proc = psutil.Process(child.pid)
    kids = proc.children(recursive=True)
    return kids[-1] if kids else proc


def test_yield_to_foreground_batch_puts_the_caller_in_background_mode():
    """The LLM brief job demotes ITSELF: whoever spawned it, the bot's disk lanes win."""
    import pytest
    psutil = pytest.importorskip("psutil")
    wp = _load_win_process()
    if not wp._IS_WINDOWS:
        pytest.skip("Windows priority classes")
    child = _spawn_yielding_child("batch")
    try:
        line = child.stdout.readline().strip()
        assert line.startswith("batch: background mode"), line
        # Background mode lowers the base CPU/I-O/memory priority but GetPriorityClass still
        # reports the class the process started with, so the observable contract is the I/O
        # priority: VERYLOW (measured 2026-09-13 on Windows 11 / psutil 7.2.2).
        proc = _real_interpreter(psutil, child)
        assert proc.ionice() == psutil.IOPRIO_VERYLOW
    finally:
        child.kill()
        child.wait(timeout=10)


def test_yield_to_foreground_desk_is_below_normal_with_low_io():
    import pytest
    psutil = pytest.importorskip("psutil")
    wp = _load_win_process()
    if not wp._IS_WINDOWS:
        pytest.skip("Windows priority classes")
    child = _spawn_yielding_child("desk")
    try:
        line = child.stdout.readline().strip()
        assert line == "desk: below-normal cpu + low io (psutil)", line
        proc = _real_interpreter(psutil, child)
        assert proc.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
        assert proc.ionice() == psutil.IOPRIO_LOW
    finally:
        child.kill()
        child.wait(timeout=10)


def test_yield_to_foreground_rejects_unknown_kinds():
    import pytest
    wp = _load_win_process()
    with pytest.raises(ValueError, match="unknown yield kind"):
        wp.yield_to_foreground("bot")


def test_yield_to_foreground_never_raises_when_the_io_priority_call_fails(monkeypatch):
    """astra A6b #7: serve() calls this before binding its port; a psutil failure must not abort."""
    import pytest
    wp = _load_win_process()
    if not wp._IS_WINDOWS:
        pytest.skip("Windows priority classes")

    class _Broken:
        BELOW_NORMAL_PRIORITY_CLASS = 16384
        IOPRIO_LOW = 1

        class Process:
            def nice(self, value):
                return None

            def ionice(self, value):
                raise OSError("access denied (simulated)")

    monkeypatch.setitem(sys.modules, "psutil", _Broken())
    line = wp.yield_to_foreground("desk")
    assert line.startswith("desk: priority not applied (OSError: access denied")
