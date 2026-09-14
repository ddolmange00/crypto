"""Kaggle 벤치 커널 — 캐글 CPU의 replay 틱 비용(ms/tick) 실측.

입력 dataset: crypto-replay-code(소스 tar), crypto-replay-data-btc-jul(BTC 7월 30d).
출력: bench.json (ms/tick, 커널당 안전 전략 수 계산의 입력).
"""
import json
import sys
import tarfile
import time
from pathlib import Path

WORK = Path("/kaggle/working")


def _input(name: str) -> Path:
    """마운트 레이아웃 무관 입력 탐색 — /kaggle/input/<slug>/ 와
    /kaggle/input/datasets/<user>/<slug>/ (2026-08 실측 레이아웃) 둘 다 커버."""
    try:
        return next(Path("/kaggle/input").rglob(name))
    except StopIteration:
        raise FileNotFoundError(f"{name} not found under /kaggle/input")


CODE = _input("auto_trade_src.bin")
DATA = _input("dataset_btc_jul.bin")

with tarfile.open(CODE, mode="r:gz") as tf:
    tf.extractall(WORK / "src")
with tarfile.open(DATA, mode="r:gz") as tf:
    tf.extractall(WORK / "datasets")
sys.path.insert(0, str(WORK / "src"))

from auto_trade.position.playbook import ManagementPlaybook  # noqa: E402
from auto_trade.research.replay.bundle import StrategyBundle  # noqa: E402
from auto_trade.research.replay.driver import run_replay  # noqa: E402

dataset_dir = next((WORK / "datasets").iterdir())
bundle = StrategyBundle(
    bundle_id="kaggle-bench-L1",
    strategy_id="L1_fvg_reclaim_day",
    # 배치·데스크·번들 로더와 같은 기준 매뉴얼(identity 통일 — 즉석 ``playbook_id="none"`` 금지).
    playbook=ManagementPlaybook.hold_to_scenario(),
)
t0 = time.monotonic()
report = run_replay(
    dataset_dir,
    bundle=bundle,
    runs_root=WORK / "runs",
    step_interval="5m",
    max_ticks=1500,
)
elapsed = time.monotonic() - t0
doc = report.as_document()
ticks = doc["funnel"]["ticks"]
out = {
    "elapsed_seconds": round(elapsed, 1),
    "ticks": ticks,
    "ms_per_tick": round(elapsed * 1000 / max(ticks, 1), 1),
    "candidates": doc["funnel"]["scan_candidates"],
    "entry_fills": doc["funnel"]["entry_fills"],
}
(WORK / "bench.json").write_text(json.dumps(out, indent=2))
print("BENCH:", json.dumps(out))

# 커널 output 은 batches/report 만 필요 — 무거운 run store 는 남기지 않는다
import shutil  # noqa: E402

shutil.rmtree(WORK / "runs", ignore_errors=True)
shutil.rmtree(WORK / "src", ignore_errors=True)
shutil.rmtree(WORK / "datasets", ignore_errors=True)
