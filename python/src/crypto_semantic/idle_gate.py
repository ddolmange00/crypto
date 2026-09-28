"""Idle rule for the Ollama generative pass (STRATEGY §19 2026-09-27 note: "컴퓨터 부하가 없을 때만"). A measurable
rule, never a guess: CPU and GPU utilisation below thresholds, and no heavy local build/test process running. No
new dependency: uses ``psutil`` if the interpreter already has it (`.venv-win` does; the v3 `python/.venv` does
not as of 2026-09-28), else falls back to Windows-native tools (`Get-CimInstance`/`nvidia-smi`, both already on
this host, no pip install). Unknown always reads NOT IDLE (fail closed, like every other capability gap in this
project, I13) — this function never starts or stops anything, it only reads.
"""

from __future__ import annotations

import subprocess

#: `# unverified initial` — conservative thresholds, tune after observing real idle/busy readings.
CPU_BUSY_PERCENT = 60.0
GPU_BUSY_PERCENT = 60.0
#: Process name substrings that mean "the host is doing heavy local work" (cargo build/test, pytest, the Arm A
#: bot). Matched case-insensitively against the process image name only (no cmdline inspection needed).
BUSY_PROCESS_NAMES = ("cargo.exe", "rustc.exe", "pytest")


def _read_cpu_percent() -> float | None:
    try:
        import psutil  # noqa: PLC0415 (optional, see module doc)

        return float(psutil.cpu_percent(interval=0.5))
    except ImportError:
        pass
    try:
        out = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average",
            ],
            capture_output=True, timeout=10, check=False,
        )
        return float(out.stdout.decode("utf-8", errors="replace").strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _read_gpu_percent() -> float | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if out.returncode != 0:
            return None
        values = [float(line.strip()) for line in out.stdout.splitlines() if line.strip()]
        return max(values) if values else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _busy_process_running() -> bool | None:
    try:
        import psutil  # noqa: PLC0415

        names = {proc.name().lower() for proc in psutil.process_iter(["name"])}
    except ImportError:
        try:
            out = subprocess.run(
                ["tasklist"], capture_output=True, timeout=10, check=False,
            )
            stdout = out.stdout.decode("utf-8", errors="replace")
            names = {line.split()[0].lower() for line in stdout.splitlines() if line.strip()}
        except (OSError, subprocess.TimeoutExpired, IndexError):
            return None
    return any(busy.lower() in names for busy in BUSY_PROCESS_NAMES)


class IdleReading:
    def __init__(self, cpu_percent: float | None, gpu_percent: float | None, busy_process: bool | None) -> None:
        self.cpu_percent = cpu_percent
        self.gpu_percent = gpu_percent
        self.busy_process = busy_process

    @property
    def is_idle(self) -> bool:
        """Idle iff every reading is known and below threshold (module doc: unknown = not idle)."""
        if self.cpu_percent is None or self.gpu_percent is None or self.busy_process is None:
            return False
        return self.cpu_percent < CPU_BUSY_PERCENT and self.gpu_percent < GPU_BUSY_PERCENT and not self.busy_process

    def reason(self) -> str:
        if self.is_idle:
            return "idle"
        if self.cpu_percent is None or self.gpu_percent is None or self.busy_process is None:
            return "UNKNOWN (fail closed)"
        if self.busy_process:
            return "busy process running"
        if self.cpu_percent >= CPU_BUSY_PERCENT:
            return f"cpu {self.cpu_percent:.0f}% >= {CPU_BUSY_PERCENT:.0f}%"
        return f"gpu {self.gpu_percent:.0f}% >= {GPU_BUSY_PERCENT:.0f}%"


def read_idle() -> IdleReading:
    return IdleReading(_read_cpu_percent(), _read_gpu_percent(), _busy_process_running())


__all__ = ["CPU_BUSY_PERCENT", "GPU_BUSY_PERCENT", "IdleReading", "read_idle"]
