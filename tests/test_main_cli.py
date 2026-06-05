import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    # 테스트 환경 격리: SYMBOLS를 명시적으로 4개로 고정해 .env 변경에 무관하게 동작
    # (dotenv는 override=False이므로 환경변수가 이미 있으면 .env가 덮어쓰지 않음)
    # CRYPTO_UNIVERSE_TIER 도 비워야 build_universe 가 SYMBOLS 덮어쓰지 않음.
    env = dict(
        os.environ,
        SYMBOLS="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT",
        CRYPTO_UNIVERSE_TIER="",
    )
    return subprocess.run(
        [sys.executable, str(ROOT / "main.py")] + list(args),
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_health_command_exits_zero():
    result = run_cli("--health")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["mode"] == "binance_virtual"
    assert payload["binance_virtual_base_url"] == "https://demo-fapi.binance.com"
    assert isinstance(payload["telegram_configured"], bool)


def test_once_no_execute_exits_zero():
    """--once --no-execute: 시그널 스캔만, 주문 없음."""
    result = run_cli("--once", "--no-execute")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mode"] == "binance_virtual"
    assert payload["snapshots"] == 4
    assert payload["execution_enabled"] is False
    assert payload["open_positions"] == 0
    assert "executions" in payload


def test_once_no_execute_signals_within_snapshots():
    """감지된 시그널 수는 스냅샷 수 이하여야 한다."""
    result = run_cli("--once", "--no-execute")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["signals"] >= 0
    assert payload["signals"] <= payload["snapshots"]
