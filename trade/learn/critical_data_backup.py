"""Critical data backup helpers for Phase 0-R.

The module only reads source evidence files and writes a gzipped tar archive
plus an embedded manifest. Restore support is intentionally dry-run: it verifies
hashes and reports what would be restored without mutating operational files.
"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import os
import tarfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Sequence

from trade.infra.common.time_utils import KST, iso_now_kst, now_kst
from config.settings import PROJECT_ROOT, Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D-2)


SCHEMA = "critical_backup_v1"
DEFAULT_RETENTION_DAYS = 30
ARCHIVE_PREFIX = "critical_backup_"
ARCHIVE_SUFFIX = ".tar.gz"
MANIFEST_NAME = "manifest.json"

PROJECT_ROOT = PROJECT_ROOT
DEFAULT_BACKUP_DIR = PROJECT_ROOT / "data" / "backups" / "critical"


def _rel(p: Any) -> str:
    # 경로 SSOT (DATA_LAYER §5-D-2): settings 절대경로 → PROJECT_ROOT 상대(_safe_relative_path 호환).
    # 백업 타깃이 D-2 폴더 mv 를 자동 추종(split-brain 방지).
    return Path(p).resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()


DEFAULT_TARGETS: tuple[str, ...] = (
    _rel(Settings.trade_log_path),
    _rel(Settings.kill_switch_path),
    _rel(Settings.freq_kill_path),
    _rel(Settings.binance_virtual_positions_path),
    "data/state/position_state.json",   # settings 필드 없음(제자리 — D-2 미이동)
    _rel(Settings.ai_native_actions_path),
    _rel(Settings.ai_native_entry_params_path),
    _rel(Settings.ai_native_entry_params_links_path),
    _rel(Settings.response_log_path),
    "data/archive",                     # 디렉터리(제자리)
    _rel(Settings.journal_path),
    _rel(Settings.binance_virtual_order_log),
    "reports/daily_review",             # 디렉터리(제자리)
)


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    sha256: str
    mtime_ns: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": "file",
            "size": self.size,
            "sha256": self.sha256,
            "mtime_ns": self.mtime_ns,
        }


@dataclass(frozen=True)
class SnapshotEntry:
    entry: FileEntry
    content: bytes


def _safe_relative_path(value: str) -> str:
    raw = str(value).replace("\\", "/").strip()
    pure = PurePosixPath(raw)
    if not raw or pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise ValueError(f"unsafe relative path: {value!r}")
    return pure.as_posix()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _iter_files_for_target(root: Path, rel_target: str) -> tuple[list[FileEntry], list[str]]:
    rel = _safe_relative_path(rel_target)
    target = root / rel
    if not target.exists():
        return [], [rel]
    if target.is_file():
        stat = target.stat()
        return [
            FileEntry(
                path=rel,
                size=stat.st_size,
                sha256=_sha256_file(target),
                mtime_ns=stat.st_mtime_ns,
            )
        ], []
    if not target.is_dir():
        return [], [rel]

    entries: list[FileEntry] = []
    for child in sorted(p for p in target.rglob("*") if p.is_file()):
        rel_child = child.relative_to(root).as_posix()
        stat = child.stat()
        entries.append(
            FileEntry(
                path=rel_child,
                size=stat.st_size,
                sha256=_sha256_file(child),
                mtime_ns=stat.st_mtime_ns,
            )
        )
    return entries, []


def _iter_snapshot_for_target(root: Path, rel_target: str) -> tuple[list[SnapshotEntry], list[str]]:
    rel = _safe_relative_path(rel_target)
    target = root / rel
    if not target.exists():
        return [], [rel]
    paths: list[Path]
    if target.is_file():
        paths = [target]
    elif target.is_dir():
        paths = sorted(p for p in target.rglob("*") if p.is_file())
    else:
        return [], [rel]

    snapshots: list[SnapshotEntry] = []
    for path in paths:
        rel_child = path.relative_to(root).as_posix()
        stat = path.stat()
        content = path.read_bytes()
        snapshots.append(
            SnapshotEntry(
                entry=FileEntry(
                    path=rel_child,
                    size=len(content),
                    sha256=_sha256_bytes(content),
                    mtime_ns=stat.st_mtime_ns,
                ),
                content=content,
            )
        )
    return snapshots, []


def collect_snapshot(
    *,
    root: Path = PROJECT_ROOT,
    targets: Sequence[str] = DEFAULT_TARGETS,
    created_at: str | None = None,
) -> tuple[dict[str, Any], list[SnapshotEntry]]:
    root = root.resolve()
    snapshots_by_path: dict[str, SnapshotEntry] = {}
    missing: list[str] = []
    safe_targets = [_safe_relative_path(t) for t in targets]

    for rel_target in safe_targets:
        snapshots, missing_paths = _iter_snapshot_for_target(root, rel_target)
        for snapshot in snapshots:
            snapshots_by_path[snapshot.entry.path] = snapshot
        missing.extend(missing_paths)

    snapshots_list = [snapshots_by_path[k] for k in sorted(snapshots_by_path)]
    entries_list = [snapshot.entry.as_dict() for snapshot in snapshots_list]
    manifest = {
        "schema": SCHEMA,
        "created_at_kst": created_at or iso_now_kst(),
        "root": str(root),
        "targets": safe_targets,
        "entries": entries_list,
        "missing": sorted(set(missing)),
        "entry_count": len(entries_list),
        "total_bytes": sum(int(e["size"]) for e in entries_list),
    }
    return manifest, snapshots_list


def build_manifest(
    *,
    root: Path = PROJECT_ROOT,
    targets: Sequence[str] = DEFAULT_TARGETS,
    created_at: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    entries_by_path: dict[str, FileEntry] = {}
    missing: list[str] = []
    safe_targets = [_safe_relative_path(t) for t in targets]

    for rel_target in safe_targets:
        entries, missing_paths = _iter_files_for_target(root, rel_target)
        for entry in entries:
            entries_by_path[entry.path] = entry
        missing.extend(missing_paths)

    entries_list = [entries_by_path[k].as_dict() for k in sorted(entries_by_path)]
    return {
        "schema": SCHEMA,
        "created_at_kst": created_at or iso_now_kst(),
        "root": str(root),
        "targets": safe_targets,
        "entries": entries_list,
        "missing": sorted(set(missing)),
        "entry_count": len(entries_list),
        "total_bytes": sum(int(e["size"]) for e in entries_list),
    }


def _archive_name(created_at: datetime | None = None) -> str:
    dt = created_at or now_kst()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    tag = dt.astimezone(KST).strftime("%Y%m%d_%H%M%S_KST")
    return f"{ARCHIVE_PREFIX}{tag}{ARCHIVE_SUFFIX}"


def prune_old_backups(
    *,
    backup_dir: Path = DEFAULT_BACKUP_DIR,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    now: datetime | None = None,
    dry_run: bool = False,
) -> list[str]:
    if retention_days < 0:
        raise ValueError("retention_days must be >= 0")
    if not backup_dir.exists():
        return []
    current = now or now_kst()
    if current.tzinfo is None:
        current = current.replace(tzinfo=KST)
    cutoff = current.timestamp() - (retention_days * 86400)
    deleted: list[str] = []
    for path in sorted(backup_dir.iterdir()):
        if not path.is_file():
            continue
        if not fnmatch.fnmatch(path.name, f"{ARCHIVE_PREFIX}*{ARCHIVE_SUFFIX}"):
            continue
        if path.stat().st_mtime >= cutoff:
            continue
        deleted.append(str(path))
        if not dry_run:
            path.unlink()
    return deleted


def create_backup(
    *,
    root: Path = PROJECT_ROOT,
    backup_dir: Path = DEFAULT_BACKUP_DIR,
    targets: Sequence[str] = DEFAULT_TARGETS,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    dry_run: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    created = now_kst()
    manifest, snapshots = collect_snapshot(
        root=root,
        targets=targets,
        created_at=created.isoformat(timespec="seconds"),
    )
    archive_path = backup_dir / _archive_name(created)
    deleted = prune_old_backups(
        backup_dir=backup_dir,
        retention_days=retention_days,
        now=created,
        dry_run=dry_run,
    )

    result = {
        "ok": True,
        "dry_run": dry_run,
        "archive": str(archive_path),
        "manifest": manifest,
        "retention": {
            "days": retention_days,
            "deleted": deleted,
        },
    }
    if dry_run:
        return result

    backup_dir.mkdir(parents=True, exist_ok=True)
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    with tarfile.open(archive_path, "w:gz") as tar:
        manifest_info = tarfile.TarInfo(MANIFEST_NAME)
        manifest_info.size = len(manifest_bytes)
        manifest_info.mtime = int(created.timestamp())
        tar.addfile(manifest_info, io.BytesIO(manifest_bytes))
        for snapshot in snapshots:
            rel = _safe_relative_path(snapshot.entry.path)
            info = tarfile.TarInfo(rel)
            info.size = len(snapshot.content)
            info.mtime = int(created.timestamp())
            tar.addfile(info, io.BytesIO(snapshot.content))

    archive_hash = _sha256_file(archive_path)
    result["archive_sha256"] = archive_hash
    result["archive_size"] = archive_path.stat().st_size
    return result


def _load_manifest_from_tar(tar: tarfile.TarFile) -> dict[str, Any]:
    try:
        member = tar.getmember(MANIFEST_NAME)
    except KeyError as exc:
        raise ValueError("backup archive missing manifest.json") from exc
    extracted = tar.extractfile(member)
    if extracted is None:
        raise ValueError("backup archive manifest is not readable")
    data = json.loads(extracted.read().decode("utf-8"))
    if data.get("schema") != SCHEMA:
        raise ValueError(f"unsupported backup schema: {data.get('schema')!r}")
    return data


def validate_backup_archive(*, archive: Path, target_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    archive = archive.resolve()
    target_root = target_root.resolve()
    if not archive.exists():
        raise FileNotFoundError(str(archive))

    with tarfile.open(archive, "r:gz") as tar:
        manifest = _load_manifest_from_tar(tar)
        members = {m.name: m for m in tar.getmembers()}
        problems: list[dict[str, Any]] = []
        plan: list[dict[str, Any]] = []

        for entry in manifest.get("entries", []):
            rel = _safe_relative_path(str(entry.get("path", "")))
            member = members.get(rel)
            if member is None or not member.isfile():
                problems.append({"path": rel, "issue": "missing_archive_member"})
                continue
            extracted = tar.extractfile(member)
            if extracted is None:
                problems.append({"path": rel, "issue": "unreadable_archive_member"})
                continue
            content = extracted.read()
            archive_sha = _sha256_bytes(content)
            expected_sha = str(entry.get("sha256", ""))
            if archive_sha != expected_sha:
                problems.append(
                    {
                        "path": rel,
                        "issue": "sha256_mismatch",
                        "expected": expected_sha,
                        "actual": archive_sha,
                    }
                )

            destination = target_root / rel
            exists = destination.exists()
            current_sha = _sha256_file(destination) if exists and destination.is_file() else None
            plan.append(
                {
                    "path": rel,
                    "would_restore": True,
                    "destination_exists": exists,
                    "would_overwrite": exists,
                    "destination_sha256": current_sha,
                    "archive_sha256": archive_sha,
                    "same_as_destination": bool(current_sha and current_sha == archive_sha),
                }
            )

    return {
        "ok": not problems,
        "dry_run": True,
        "archive": str(archive),
        "archive_sha256": _sha256_file(archive),
        "target_root": str(target_root),
        "manifest": manifest,
        "problems": problems,
        "plan": plan,
        "summary": {
            "entries": len(plan),
            "problems": len(problems),
            "would_overwrite": sum(1 for row in plan if row["would_overwrite"]),
            "same_as_destination": sum(1 for row in plan if row["same_as_destination"]),
        },
    }


def extract_to_directory(*, archive: Path, output_dir: Path) -> dict[str, Any]:
    """Extract a verified backup into a separate directory.

    This never writes to the project root. It is useful for manual inspection and
    ledger-audit smoke checks against restored copies.
    """
    plan = validate_backup_archive(archive=archive, target_root=output_dir)
    if not plan["ok"]:
        return plan
    output_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        for entry in plan["manifest"].get("entries", []):
            rel = _safe_relative_path(str(entry.get("path", "")))
            destination = output_dir / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            extracted = tar.extractfile(rel)
            if extracted is None:
                raise ValueError(f"archive member became unreadable: {rel}")
            destination.write_bytes(extracted.read())
    plan["extracted_to"] = str(output_dir)
    return plan
