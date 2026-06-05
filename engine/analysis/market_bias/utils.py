"""Market-bias helper utilities."""

from __future__ import annotations


def safe_float(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def confidence_from_score(score: int, stand_down: bool = False) -> str:
    if stand_down or abs(score) >= 45:
        return "high"
    if abs(score) >= 25:
        return "medium"
    return "low"
