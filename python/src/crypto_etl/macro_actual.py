"""First-release actual values → ``data/lake/macro/macro_actual.v1.json`` (PLAN I38-f; STRATEGY §18-0 8 "actual =
초판"). Pure (module docs of ``macro_actual_fetch`` cover the network half).

**CPI · core PCE** (``CPIAUCSL`` · ``PCEPILFE``, index levels): the reported month-over-month percent change as
seen the day of release — both the reference month's and the prior month's index level *as vintage-known that
day* (a rare same-release revision of the prior month is then already included, matching what traders actually
read that morning), never a later vintage (:func:`mom_percent_e8`).

**NFP** (``PAYEMS``, thousands of persons, already the units news headlines quote): the level change, same vintage
rule (:func:`level_change_e8`).

**FOMC**: no FRED series is the decision itself; the actual is the Kalshi settlement of whichever
:data:`crypto_etl.macro_expectation.FOMC_BP_TABLE` outcome resolved ``yes`` — an observed fact (the exchange
publishing the Fed's own announcement), not a market estimate, so it is tagged ``KALSHI_SETTLEMENT`` rather than
``FRED_FIRST_RELEASE`` (module docs of ``macro_actual_fetch``).
"""

from __future__ import annotations

from typing import Any

E8 = 100_000_000
SCHEMA = "crypto.v3.macro_actual.v1"
ARTIFACT_NAME = "macro_actual.v1.json"
SERIES_FOR_KIND = {"CPI": "CPIAUCSL", "PCE": "PCEPILFE", "NFP": "PAYEMS"}


def mom_percent_e8(prior_e8: int, current_e8: int) -> int:
    """``(current/prior - 1) * 100`` as integer × E8 (module docs; floor division, a documented sub-``1e-8``
    truncation bias)."""
    if prior_e8 == 0:
        raise ZeroDivisionError("prior_e8 is 0")
    return (current_e8 - prior_e8) * 100 * E8 // prior_e8


def level_change_e8(prior_e8: int, current_e8: int) -> int:
    """``current - prior`` (module docs "NFP"); both already × E8 so the difference is too."""
    return current_e8 - prior_e8


def build_actual_row(
    kind: str, date_et: str, release_at_us: int, reference: str, value_e8: int | None, source: str,
    status: str = "MEASURED", exclusion_reason: str | None = None,
) -> dict[str, Any]:
    """One release's actual record (module docs); ``UNMEASURED`` rows carry ``value_e8=None``."""
    unit = "PERCENT_E8" if kind in ("CPI", "PCE") else ("THOUSANDS_JOBS_E8" if kind == "NFP" else "BASIS_POINTS")
    return {
        "kind": kind, "date_et": date_et, "release_at_us": release_at_us, "available_at_us": release_at_us,
        "reference": reference, "unit": unit, "source": source, "status": status,
        "exclusion_reason": exclusion_reason, "value_e8": value_e8,
    }


def build_actual_document(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The artifact document (rows sorted by release instant, then kind)."""
    return {
        "schema": SCHEMA,
        "rules": {
            "vintage": "value as known on the release day (ALFRED realtime_start=realtime_end=release date), never a later vintage",
            "cpi_pce": "month-over-month percent change of the index level, both months at the release-day vintage",
            "nfp": "level change (PAYEMS is already thousands of persons)",
            "fomc": "Kalshi settlement of the FOMC_BP_TABLE outcome that resolved yes (KALSHI_SETTLEMENT)",
        },
        "rows": sorted(rows, key=lambda row: (row["release_at_us"], row["kind"])),
    }
