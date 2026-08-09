from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    "module",
    ["auto_trade.replay.dataset", "auto_trade.replay.batch"],
)
def test_replay_help_is_utf8_even_when_windows_inherited_cp949(module: str) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "00_auto_trade" / "src")
    env["PYTHONIOENCODING"] = "cp949"

    result = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert "Replay" in result.stdout.decode("utf-8") or "scorecard" in result.stdout.decode("utf-8")
