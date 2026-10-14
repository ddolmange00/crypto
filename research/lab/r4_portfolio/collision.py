"""Exposure-collision summary (B0 admit/skip을 비율로만 서술)."""
from __future__ import annotations


def collision_summary(counts: dict) -> dict:
    admitted = int(counts.get("admitted", 0))
    se = int(counts.get("skipped_exposure", 0))
    sc = int(counts.get("skipped_conflict", 0))
    total = admitted + se + sc
    denom = total if total else 1
    return {"admitted": admitted, "skipped_exposure": se,
            "skipped_conflict": sc, "total_demands": total,
            "exposure_skip_rate": se / denom,
            "conflict_skip_rate": sc / denom,
            "collision_rate": (se + sc) / denom,
            "peak_open": int(counts.get("peak_open", 0))}
