"""Kaggle 배치 커널 — 전략 청크를 외부 CPU에서 재생하고 성적표 JSON만 남긴다.

launch.py 가 {{DATA_SLUG}}/{{DATA_TAR}}/{{CHUNK}}/{{STEP}} 를 치환해 커널별 사본을 만든다.
출력 = /kaggle/working/batches/<dataset_id>__<step>.json (+ 런별 report.json 요약).
무거운 run store(sqlite)는 커널 안에서 삭제 — 회수 대상은 성적표뿐이다.
"""
import sys
import tarfile
from pathlib import Path

WORK = Path("/kaggle/working")


def _input(name: str) -> Path:
    """마운트 레이아웃 무관 입력 탐색 (표준 /kaggle/input/<slug>/ 와
    /kaggle/input/datasets/<user>/<slug>/ 둘 다 — 2026-08 실측)."""
    try:
        return next(Path("/kaggle/input").rglob(name))
    except StopIteration:
        raise FileNotFoundError(f"{name} not found under /kaggle/input")


CODE = _input("auto_trade_src.bin")
DATA = _input("{{DATA_TAR}}")

with tarfile.open(CODE, mode="r:gz") as tf:
    tf.extractall(WORK / "src")
with tarfile.open(DATA, mode="r:gz") as tf:
    tf.extractall(WORK / "datasets")
sys.path.insert(0, str(WORK / "src"))

from auto_trade.replay.batch import run_batch  # noqa: E402

dataset_dir = next((WORK / "datasets").iterdir())
chunk = "{{CHUNK}}".split(",")

out = run_batch(
    dataset_dir,
    strategy_ids=chunk,
    runs_root=WORK / "runs",
    batches_root=WORK / "batches",
    step_interval="{{STEP}}",
)
print("batch output:", out)

# 성적표만 남긴다 — run store 는 GB 급이라 output 에서 제외
import shutil  # noqa: E402

shutil.rmtree(WORK / "runs", ignore_errors=True)
shutil.rmtree(WORK / "src", ignore_errors=True)
shutil.rmtree(WORK / "datasets", ignore_errors=True)
