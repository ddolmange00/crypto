from __future__ import annotations

import io
import json
import os
import tarfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from trade.learn.critical_data_backup import (
    ARCHIVE_PREFIX,
    ARCHIVE_SUFFIX,
    DEFAULT_TARGETS,
    MANIFEST_NAME,
    build_manifest,
    create_backup,
    prune_old_backups,
    validate_backup_archive,
)
from trade.infra.common.time_utils import KST


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_build_manifest_includes_files_and_missing_targets(tmp_path: Path):
    _write(tmp_path / "data" / "trade_log.json", "[]\n")
    _write(tmp_path / "reports" / "daily_review" / "2026-05-26.json", "{}\n")

    manifest = build_manifest(
        root=tmp_path,
        targets=("data/trade_log.json", "reports/daily_review", "data/missing.json"),
        created_at="2026-05-27T22:00:00+09:00",
    )

    paths = [entry["path"] for entry in manifest["entries"]]
    assert paths == [
        "data/trade_log.json",
        "reports/daily_review/2026-05-26.json",
    ]
    assert manifest["missing"] == ["data/missing.json"]
    assert manifest["entry_count"] == 2
    assert all(len(entry["sha256"]) == 64 for entry in manifest["entries"])


def test_default_targets_include_data_archive_history(tmp_path: Path):
    """AB-0017: critical backups must include pruned learning-history archives."""
    assert "data/archive" in DEFAULT_TARGETS
    _write(tmp_path / "data" / "archive" / "response_log.pruned_20260617.jsonl.gz", "gz-bytes\n")

    manifest = build_manifest(
        root=tmp_path,
        targets=DEFAULT_TARGETS,
        created_at="2026-06-17T02:00:00+09:00",
    )

    paths = [entry["path"] for entry in manifest["entries"]]
    assert "data/archive/response_log.pruned_20260617.jsonl.gz" in paths


def test_create_backup_and_validate_dry_run(tmp_path: Path):
    _write(tmp_path / "data" / "trade_log.json", '[{"id":"t1"}]\n')
    _write(tmp_path / "data" / "kill_switch.json", '{"all_block": false}\n')
    _write(tmp_path / "reports" / "daily_review" / "2026-05-26.md", "# review\n")

    result = create_backup(
        root=tmp_path,
        backup_dir=tmp_path / "backups",
        targets=("data/trade_log.json", "data/kill_switch.json", "reports/daily_review"),
        retention_days=30,
    )

    archive = Path(result["archive"])
    assert archive.exists()
    assert result["archive_sha256"]
    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
    assert MANIFEST_NAME in names
    assert "data/trade_log.json" in names
    assert "reports/daily_review/2026-05-26.md" in names

    plan = validate_backup_archive(archive=archive, target_root=tmp_path)
    assert plan["ok"] is True
    assert plan["summary"]["entries"] == 3
    assert plan["summary"]["problems"] == 0
    assert plan["summary"]["same_as_destination"] == 3


def test_validate_backup_detects_hash_mismatch(tmp_path: Path):
    archive = tmp_path / "bad.tar.gz"
    manifest = {
        "schema": "critical_backup_v1",
        "created_at_kst": "2026-05-27T22:00:00+09:00",
        "root": str(tmp_path),
        "targets": ["data/trade_log.json"],
        "entries": [
            {
                "path": "data/trade_log.json",
                "kind": "file",
                "size": 2,
                "sha256": "0" * 64,
                "mtime_ns": 1,
            }
        ],
        "missing": [],
        "entry_count": 1,
        "total_bytes": 2,
    }
    with tarfile.open(archive, "w:gz") as tar:
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        info = tarfile.TarInfo(MANIFEST_NAME)
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))
        data = b"[]"
        file_info = tarfile.TarInfo("data/trade_log.json")
        file_info.size = len(data)
        tar.addfile(file_info, io.BytesIO(data))

    plan = validate_backup_archive(archive=archive, target_root=tmp_path)

    assert plan["ok"] is False
    assert plan["problems"][0]["issue"] == "sha256_mismatch"


def test_unsafe_targets_are_rejected(tmp_path: Path):
    with pytest.raises(ValueError):
        build_manifest(root=tmp_path, targets=("../secret",))


def test_prune_old_backups_only_deletes_matching_archives(tmp_path: Path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    old_archive = backup_dir / f"{ARCHIVE_PREFIX}20260401_000000_KST{ARCHIVE_SUFFIX}"
    new_archive = backup_dir / f"{ARCHIVE_PREFIX}20260527_000000_KST{ARCHIVE_SUFFIX}"
    unrelated = backup_dir / "notes.tar.gz"
    for path in (old_archive, new_archive, unrelated):
        path.write_text("x", encoding="utf-8")

    now = datetime(2026, 5, 27, 22, 0, tzinfo=KST)
    old_ts = (now - timedelta(days=40)).timestamp()
    new_ts = (now - timedelta(days=2)).timestamp()
    os.utime(old_archive, (old_ts, old_ts))
    os.utime(new_archive, (new_ts, new_ts))
    os.utime(unrelated, (old_ts, old_ts))

    deleted = prune_old_backups(backup_dir=backup_dir, retention_days=30, now=now)

    assert deleted == [str(old_archive)]
    assert not old_archive.exists()
    assert new_archive.exists()
    assert unrelated.exists()
