"""Console writer for ablation + splits + sides."""
from __future__ import annotations

import json


def write(obj: dict) -> str:
    return json.dumps(obj, indent=2, default=str)
