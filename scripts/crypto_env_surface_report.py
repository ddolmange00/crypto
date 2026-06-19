#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.infra.ops.crypto_env_governance import (
    build_env_surface_report,
    collect_crypto_env_usages,
    load_env_key_values,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Classify CRYPTO_* env surface by entry-system stage.")
    parser.add_argument("--env", default=".env", help="env file path")
    parser.add_argument(
        "--paths",
        nargs="*",
        default=["bot.py", "engine", "config", "scripts"],
        help="paths to scan for literal CRYPTO_* env consumers",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--active-only", action="store_true", help="show only keys present in the env file")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    env = load_env_key_values(Path(args.env))
    usages = collect_crypto_env_usages(Path(path) for path in args.paths)
    report = build_env_surface_report(env, usages)
    if args.active_only:
        report = [entry for entry in report if entry.in_env]

    if args.json:
        print(json.dumps([asdict(entry) for entry in report], ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    for entry in report:
        print(
            "\t".join(
                (
                    entry.key,
                    f"stage={entry.stage}",
                    f"surface={entry.surface_kind}",
                    f"bucket={entry.bucket}",
                    f"action={entry.action}",
                    f"usages={entry.usage_count}",
                )
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
