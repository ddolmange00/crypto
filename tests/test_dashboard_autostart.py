"""Dashboard API autostart helper tests."""
from __future__ import annotations

from pathlib import Path

from engine.infra.ops.dashboard_autostart import maybe_start_dashboard_api


class _FakeProcess:
    pid = 12345

    def poll(self):
        return None


def test_dashboard_autostart_disabled():
    result = maybe_start_dashboard_api(
        env={"CRYPTO_DASHBOARD_AUTOSTART": "0"},
        port_open_fn=lambda host, port: False,
    )

    assert result.enabled is False
    assert result.reason == "disabled"


def test_dashboard_autostart_skips_when_port_already_open():
    calls = []

    def _popen(*args, **kwargs):  # pragma: no cover - should not be called
        calls.append((args, kwargs))
        return _FakeProcess()

    result = maybe_start_dashboard_api(
        env={"CRYPTO_DASHBOARD_AUTOSTART": "1"},
        port_open_fn=lambda host, port: True,
        popen_factory=_popen,
    )

    assert result.enabled is True
    assert result.already_running is True
    assert calls == []


def test_dashboard_autostart_launches_start_script(tmp_path):
    project_dir = tmp_path / "stockbot"
    script_dir = project_dir / "scripts"
    script_dir.mkdir(parents=True)
    script = script_dir / "start_dashboard.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    popen_calls = []
    checks = iter([False, True])

    def _port_open(host, port):
        return next(checks)

    def _popen(*args, **kwargs):
        popen_calls.append((args, kwargs))
        return _FakeProcess()

    result = maybe_start_dashboard_api(
        project_dir=project_dir,
        log_path=tmp_path / "dashboard.log",
        env={"CRYPTO_DASHBOARD_AUTOSTART": "1", "CRYPTO_DASHBOARD_START_WAIT_SEC": "0.5"},
        port_open_fn=_port_open,
        popen_factory=_popen,
    )

    assert result.started is True
    assert result.pid == 12345
    assert result.reason == "started"
    assert popen_calls
    cmd = popen_calls[0][0][0]
    assert Path(cmd[0]) == script
    assert "--host" in cmd
    assert "--port" in cmd

