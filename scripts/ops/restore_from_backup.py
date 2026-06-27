#!/usr/bin/env python3
"""Validate or extract a Phase 0-R critical-data backup.

Default mode is a dry-run restore plan. Use --extract-to to unpack into a
separate inspection directory; this script never overwrites the project root.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from engine.learn.review.critical_data_backup import PROJECT_ROOT, extract_to_directory, validate_backup_archive


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dry-run restore validation for CRYPTO_PROJECT critical-data backups."
    )
    parser.add_argument("--archive", required=True, help="critical_backup_*.tar.gz path")
    parser.add_argument(
        "--target-root",
        default=str(PROJECT_ROOT),
        help="root used only for dry-run overwrite comparison",
    )
    parser.add_argument(
        "--extract-to",
        default=None,
        help="optional separate directory for verified extraction; never use project root",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()

    archive = Path(args.archive)
    if args.extract_to:
        result = extract_to_directory(archive=archive, output_dir=Path(args.extract_to))
    else:
        result = validate_backup_archive(archive=archive, target_root=Path(args.target_root))

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        verdict = "PASS" if result["ok"] else "FAIL"
        summary = result["summary"]
        print(f"{verdict}: {result['archive']}")
        print(
            f"entries={summary['entries']} problems={summary['problems']} "
            f"would_overwrite={summary['would_overwrite']} same_as_destination={summary['same_as_destination']}"
        )
        if result.get("extracted_to"):
            print(f"extracted_to={result['extracted_to']}")
        if result["problems"]:
            print("problems:")
            for problem in result["problems"]:
                print(f"- {problem}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
