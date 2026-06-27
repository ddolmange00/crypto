#!/usr/bin/env python3
"""Create a Phase 0-R critical-data backup archive."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from engine.learn.review.critical_data_backup import (
    DEFAULT_BACKUP_DIR,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_TARGETS,
    PROJECT_ROOT,
    create_backup,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Back up CRYPTO_PROJECT critical evidence/state files into a gzip archive."
    )
    parser.add_argument("--root", default=str(PROJECT_ROOT), help="project root")
    parser.add_argument(
        "--backup-dir",
        default=str(DEFAULT_BACKUP_DIR),
        help="directory where critical_backup_*.tar.gz is written",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=DEFAULT_RETENTION_DAYS,
        help="delete matching backup archives older than this many days",
    )
    parser.add_argument(
        "--target",
        action="append",
        dest="targets",
        help="relative file/dir target to include; repeatable. Defaults to Phase 0-R target set",
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would be backed up")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()

    result = create_backup(
        root=Path(args.root),
        backup_dir=Path(args.backup_dir),
        targets=tuple(args.targets) if args.targets else DEFAULT_TARGETS,
        retention_days=args.retention_days,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        manifest = result["manifest"]
        mode = "DRY-RUN" if result["dry_run"] else "CREATED"
        print(f"{mode}: {result['archive']}")
        print(f"entries={manifest['entry_count']} bytes={manifest['total_bytes']} missing={len(manifest['missing'])}")
        if manifest["missing"]:
            print("missing:")
            for path in manifest["missing"]:
                print(f"- {path}")
        if "archive_sha256" in result:
            print(f"sha256={result['archive_sha256']}")
        deleted = result["retention"]["deleted"]
        if deleted:
            print("retention deleted:")
            for path in deleted:
                print(f"- {path}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
