#!/usr/bin/env python3
"""Print Phase completion checklists from PHASE_GATE_CHECKLISTS.md."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[1]
CHECKLIST_PATH = ROOT / "pipeline" / "improvements" / "PHASE_GATE_CHECKLISTS.md"


def parse_checklists(text: str) -> Dict[str, List[str]]:
    current = ""
    result: Dict[str, List[str]] = {}
    for line in text.splitlines():
        heading = re.match(r"^##\s+(.+)$", line)
        if heading:
            current = heading.group(1).strip()
            result[current] = []
            continue
        if current and line.startswith("- "):
            result[current].append(line[2:].strip())
    return result


def load_checklists(path: Path = CHECKLIST_PATH) -> Dict[str, List[str]]:
    return parse_checklists(path.read_text(encoding="utf-8"))


def find_checklist(name: str, checklists: Dict[str, List[str]]) -> Dict[str, List[str]]:
    needle = name.strip().lower()
    matches = {
        key: value
        for key, value in checklists.items()
        if needle in key.lower() or key.lower().startswith(needle)
    }
    return matches


def format_markdown(matches: Dict[str, List[str]]) -> str:
    lines: List[str] = []
    for title, items in matches.items():
        lines.append(f"## {title}")
        lines.append("")
        for item in items:
            lines.append(f"- [ ] {item}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Print CRYPTO_PROJECT Phase gate checklist")
    parser.add_argument("--phase", default="", help="Phase/task name substring, e.g. 2-D")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    checklists = load_checklists()
    matches = find_checklist(args.phase, checklists) if args.phase else checklists
    if not matches:
        print(f"no checklist matched: {args.phase}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(matches, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(matches), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
