from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "replay" / "run_batch_pipeline.ps1"


def _pwsh() -> str:
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell 7 is not installed")
    return executable


def _dataset(tmp_path: Path) -> Path:
    dataset = tmp_path / "dataset with spaces"
    dataset.mkdir()
    (dataset / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "BTCUSDT_test_deadbeef",
                "digest": "a" * 64,
                "intervals": ["1m", "5m", "1h"],
            }
        ),
        encoding="utf-8",
    )
    return dataset


def test_runner_parses_and_safe_dry_run_exposes_four_bounded_chunks(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    completed = subprocess.run(
        [
            _pwsh(),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(RUNNER),
            "-DryRun",
            "-Dataset",
            str(dataset),
        ],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "DRY RUN" in completed.stdout
    assert "DRY RUN COMPLETE" in completed.stdout
    assert completed.stdout.count("DRY RUN chunk") == 4
    assert completed.stdout.count("--strategies") == 4
    assert completed.stdout.count("--batches-root") == 5
    assert completed.stdout.count("chunk-output-") == 4
    assert "DRY RUN aggregate" in completed.stdout
    assert "-X' 'utf8" in completed.stdout
    assert str(dataset) in completed.stdout
    assert "PIPELINE COMPLETE" not in completed.stdout.replace("DRY RUN COMPLETE", "")


def test_runner_honors_an_isolated_batch_output_root(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    unsupported_output = tmp_path / "unsupported-output"
    completed = subprocess.run(
        [
            _pwsh(),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(RUNNER),
            "-DryRun",
            "-Dataset",
            str(dataset),
            "-BatchOutputRoot",
            str(unsupported_output),
        ],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert str(unsupported_output) in completed.stdout
    assert completed.stdout.count("--batches-root") == 5
    assert not unsupported_output.exists()


def test_runner_prefers_windows_venv_and_forces_utf8_for_every_batch_call() -> None:
    text = RUNNER.read_text(encoding="utf-8")

    assert text.index('.venv-win\\Scripts\\python.exe') < text.index('.venv\\Scripts\\python.exe')
    assert '"-X", "utf8", "-m", "auto_trade.research.replay.batch"' in text
    assert '"--runs-root", $ResolvedRunsRoot' in text
    assert '"--batches-root", $BatchesRoot' in text
    assert 'chunk-output-{0:D2}' in text
    assert '$chunks.Count -ne 4' in text
    assert 'Assert-FinalBatch' in text
