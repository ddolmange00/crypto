"""Options lake artifacts under ``data/lake/options/`` (PLAN I38-e C90-22): pure document builders, no network
(see :mod:`crypto_etl.options_fetch` for the Deribit calls). Record-only context (STRATEGY D-19, OBS-03).

- ``dvol.v1.json`` (``crypto_etl options dvol``): DVOL OHLC history per currency (BTC/ETH). Backfillable from the
  venue's own DVOL launch (measured 2021-04-01, module docs of :mod:`crypto_etl.sources.deribit`).
- ``gamma.v1.json`` (``crypto_etl options gamma``): one row per fetch = one option-chain snapshot's
  :class:`~crypto_etl.options_gamma.GammaProfile`. **Forward-only, append-only**: Deribit publishes no free
  historical order book / open-interest snapshots, so this stream starts at first collection and never gets a
  backfill (unlike DVOL). Re-running at the same snapshot instant is idempotent (dedup by ``snapshot_at_us``).

**Numeric contract** (ARCHITECTURE §5-1 · §5-2, ``crypto_contracts.num``): every price/level/notional field is
written as an e8 fixed-point integer (``*_e8`` suffix), never a JSON float — Deribit's own API answers with native
JSON floats (no source decimal text to parse exactly, unlike Bybit/OKX/Coinbase's numeric strings), so these are
genuine statistics crossing into integers through :func:`crypto_contracts.num.stat_to_hash_e8` (round half to
even), the same boundary the rest of v3 uses. The Rust loader (`crypto-runtime/src/replay/context/options_ctx.rs`)
never re-parses a float.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from crypto_contracts.num import stat_to_hash_e8
from crypto_etl.options_gamma import GammaProfile

DVOL_SCHEMA = "crypto.v3.options_dvol.v1"
GAMMA_SCHEMA = "crypto.v3.options_gamma.v1"
DVOL_PATH = Path("options") / "dvol.v1.json"
GAMMA_PATH = Path("options") / "gamma.v1.json"


def write_canonical_json(path: Path, document: dict[str, Any]) -> tuple[Path, str]:
    """Canonical JSON bytes (sorted keys, ``,``/``:`` separators, one trailing LF) written via a temp file
    (byte-identical convention to :func:`crypto_etl.macro_calendar.write_canonical_json`)."""
    data = (json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)
    return path, hashlib.sha256(data).hexdigest()


def read_document(lake_root: Path, relative: Path) -> dict[str, Any] | None:
    path = lake_root / relative
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build_dvol_document(currency: str, rows: list[tuple[int, float, float, float, float]]) -> dict[str, Any]:
    """``rows`` = ``[(timestamp_ms, open, high, low, close), ...]`` (module docs); deduplicated by timestamp,
    ascending. OHLC values are annualized IV percent (Deribit's own DVOL units), e8-scaled (module docs
    "Numeric contract")."""
    by_ts: dict[int, tuple[int, float, float, float, float]] = {}
    for ts_ms, o, h, l, c in rows:
        by_ts[int(ts_ms)] = (int(ts_ms), float(o), float(h), float(l), float(c))
    ordered = sorted(by_ts.values(), key=lambda r: r[0])
    return {
        "schema": DVOL_SCHEMA,
        "currency": currency.upper(),
        "rows": [
            {
                "at_us": ts_ms * 1000, "open_e8": stat_to_hash_e8(o), "high_e8": stat_to_hash_e8(h),
                "low_e8": stat_to_hash_e8(l), "close_e8": stat_to_hash_e8(c),
            }
            for ts_ms, o, h, l, c in ordered
        ],
    }


def merge_dvol_documents(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """Union of ``existing`` and ``incoming`` rows by ``at_us`` (idempotent backfill re-runs)."""
    if existing is None:
        return incoming
    if existing.get("schema") != DVOL_SCHEMA or existing.get("currency") != incoming.get("currency"):
        raise ValueError("dvol merge: schema/currency mismatch")
    by_ts = {row["at_us"]: row for row in existing.get("rows", [])}
    by_ts.update({row["at_us"]: row for row in incoming.get("rows", [])})
    return {
        "schema": DVOL_SCHEMA,
        "currency": incoming["currency"],
        "rows": [by_ts[k] for k in sorted(by_ts)],
    }


def _wall(strike: float | None, call_oi: float, put_oi: float, gamma_notional: float) -> dict[str, Any] | None:
    if strike is None:
        return None
    return {
        "strike_e8": stat_to_hash_e8(strike), "call_open_interest_e8": stat_to_hash_e8(call_oi),
        "put_open_interest_e8": stat_to_hash_e8(put_oi), "gamma_notional_e8": stat_to_hash_e8(gamma_notional),
    }


def build_gamma_snapshot_row(snapshot_at_us: int, profile: GammaProfile) -> dict[str, Any]:
    """One `gamma.v1.json` row from a fetched :class:`GammaProfile` (module docs; every numeric field e8-scaled)."""
    return {
        "snapshot_at_us": snapshot_at_us,
        "currency": profile.currency,
        "spot_e8": stat_to_hash_e8(profile.spot),
        "gex_total_e8": stat_to_hash_e8(profile.gex_total),
        "gamma_notional_total_e8": stat_to_hash_e8(profile.gamma_notional_total),
        "sign_convention": profile.sign_convention,
        "gamma_flip_level_e8": None if profile.gamma_flip_level is None else stat_to_hash_e8(profile.gamma_flip_level),
        "max_pain_e8": None if profile.max_pain is None else stat_to_hash_e8(profile.max_pain),
        "max_pain_expiry_tenor_years_e8": (
            None if profile.max_pain_expiry_tenor_years is None else stat_to_hash_e8(profile.max_pain_expiry_tenor_years)
        ),
        "call_wall_e8": None if profile.call_wall is None else stat_to_hash_e8(profile.call_wall),
        "put_wall_e8": None if profile.put_wall is None else stat_to_hash_e8(profile.put_wall),
        "walls": [
            {
                "strike_e8": stat_to_hash_e8(w.strike), "call_open_interest_e8": stat_to_hash_e8(w.call_open_interest),
                "put_open_interest_e8": stat_to_hash_e8(w.put_open_interest),
                "gamma_notional_e8": stat_to_hash_e8(w.gamma_notional),
            }
            for w in profile.walls
        ],
        "instrument_count": profile.instrument_count,
        "expiry_count": profile.expiry_count,
    }


def append_gamma_snapshot(existing: dict[str, Any] | None, currency: str, row: dict[str, Any]) -> dict[str, Any]:
    """Appends ``row`` to the currency's ``gamma.v1.json`` document, deduplicated by ``snapshot_at_us``
    (module docs "idempotent")."""
    rows_by_currency: dict[str, dict[int, dict[str, Any]]] = {}
    if existing is not None:
        if existing.get("schema") != GAMMA_SCHEMA:
            raise ValueError(f"gamma document schema {existing.get('schema')!r}")
        for existing_row in existing.get("rows", []):
            rows_by_currency.setdefault(existing_row["currency"], {})[existing_row["snapshot_at_us"]] = existing_row
    rows_by_currency.setdefault(currency.upper(), {})[row["snapshot_at_us"]] = row
    all_rows = [r for by_ts in rows_by_currency.values() for r in by_ts.values()]
    all_rows.sort(key=lambda r: (r["currency"], r["snapshot_at_us"]))
    return {"schema": GAMMA_SCHEMA, "rows": all_rows}
