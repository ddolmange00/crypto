"""Attribution formatting (incremental dEV per component)."""
from __future__ import annotations


def format_attr(attr: dict[str, float]) -> list[str]:
    return [f"{k} = {v:+.2f}" for k, v in attr.items()]
