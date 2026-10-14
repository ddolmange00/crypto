"""HOLDOUT hard lock. Default runs (run.py, run_alpha.py, pipeline screening)
can NEVER execute or print HOLDOUT — they only see TRAIN/VAL/TEST. HOLDOUT
runs exactly once, via run_final.py, and only after a manifest freezing
candidate id + params hash + code hash + dataset id is committed. Any second
attempt, missing manifest, or hash drift raises and runs nothing.

Paths are parameterisable so tests exercise the lock in tmp dirs; production
paths live next to this package (alpha/final_manifest.json, alpha/holdout.lock).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

LAB_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = LAB_ROOT / "alpha" / "final_manifest.json"
DEFAULT_LOCK = LAB_ROOT / "alpha" / "holdout.lock"

#: source hashed into the code freeze (result-generating code, not outputs).
CODE_DIRS = ("adapters", "alpha", "campaign", "data", "execution",
             "experiments", "management", "playbooks", "reporting",
             "state", "validation")
CODE_FILES = ("config.py", "run.py", "run_alpha.py", "run_final.py")
SKIP_NAMES = ("ledger.json", "holdout.lock", "final_manifest.json")


class HoldoutLockError(RuntimeError):
    pass


def code_hash(root: Path = LAB_ROOT) -> str:
    h = hashlib.sha256()
    files: list[Path] = []
    for d in CODE_DIRS:
        files += sorted((root / d).rglob("*.py"))
    for f in CODE_FILES:
        files.append(root / f)
    for p in files:
        if p.name in SKIP_NAMES or "__pycache__" in p.parts or not p.exists():
            continue
        h.update(p.relative_to(root).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def freeze_manifest(candidate_id: str, candidate_version: str, params_hash: str,
                    dataset_id: str, path: Path = DEFAULT_MANIFEST,
                    lock_path: Path = DEFAULT_LOCK,
                    root: Path = LAB_ROOT) -> dict:
    if lock_path.exists():
        raise HoldoutLockError("holdout already consumed — manifest is immutable")
    m = {"candidate_id": candidate_id, "candidate_version": candidate_version,
         "params_hash": params_hash, "code_hash": code_hash(root),
         "dataset_id": dataset_id, "created_at": int(time.time())}
    m["manifest_hash"] = hashlib.sha256(
        json.dumps(m, sort_keys=True).encode()).hexdigest()
    path.write_text(json.dumps(m, indent=2))
    return m


def _check_manifest(manifest_path: Path, params_hash: str,
                    dataset_id: str, root: Path) -> dict:
    if not manifest_path.exists():
        raise HoldoutLockError(
            "no frozen manifest — run final-validation --freeze first")
    m = json.loads(manifest_path.read_text())
    if m.get("code_hash") != code_hash(root):
        raise HoldoutLockError("code hash drifted since freeze — re-freeze required")
    if m.get("params_hash") != params_hash:
        raise HoldoutLockError("params drifted since freeze — re-freeze required")
    if m.get("dataset_id") != dataset_id:
        raise HoldoutLockError("dataset changed since freeze — re-freeze required")
    return m


def run_final_once(manifest_path: Path, lock_path: Path, params_hash: str,
                   dataset_id: str, fn, root: Path = LAB_ROOT) -> dict:
    """Execute fn() exactly once under the lock. Returns fn()'s result dict."""
    m = _check_manifest(manifest_path, params_hash, dataset_id, root)
    if lock_path.exists():
        raise HoldoutLockError("HOLDOUT already executed once — refusing second look")
    result = fn()
    lock = {"manifest_hash": m["manifest_hash"],
            "candidate_id": m["candidate_id"],
            "result_hash": hashlib.sha256(
                json.dumps(result, sort_keys=True, default=str).encode()).hexdigest(),
            "executed_at": int(time.time())}
    lock_path.write_text(json.dumps(lock, indent=2))
    return result
