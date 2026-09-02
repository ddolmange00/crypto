from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("args", "expected_returncode", "marker"),
    [
        (
            ["scripts/diagnostics/impact_scope.py", "증거—검증.md"],
            0,
            "증거—검증.md",
        ),
        (
            [
                "scripts/diagnostics/safety_invariant_check.py",
                "--paths",
                "증거—검증.py",
                "--skip-env-keys",
                "--json",
            ],
            1,
            "증거—검증.py",
        ),
        (
            [
                "scripts/diagnostics/prompt_drift_audit.py",
                "--paths",
                "증거—검증.md",
                "--json",
            ],
            1,
            "증거—검증.md",
        ),
        (
            ["scripts/research/session_briefing.py", "--short"],
            0,
            "✅ [crypto]",
        ),
    ],
)
def test_active_repository_clis_emit_utf8_under_cp949(
    args: list[str], expected_returncode: int, marker: str
) -> None:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp949"

    result = subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )

    assert result.returncode == expected_returncode, result.stderr.decode(
        "utf-8", errors="replace"
    )
    assert marker in result.stdout.decode("utf-8")
