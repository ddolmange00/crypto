"""Slow macro context source commands: stablecoin supply and Fear & Greed lake artifacts."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from crypto_etl import fear_greed, options, stablecoin_liquidity
from crypto_etl.sources import alternative_me, defillama


def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _now_us() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1_000_000)


def run_stablecoin_supply(args: argparse.Namespace) -> int:
    try:
        observed_at_us = _now_us()
        incoming = stablecoin_liquidity.build_rows(defillama.fetch_stablecoin_charts(), observed_at_us=observed_at_us)
        relative = Path("liquidity") / "stablecoin_supply.v1.json"
        existing = options.read_document(Path(args.lake_root), relative)
        document, new_rows, revised_rows = stablecoin_liquidity.merge_document(existing, incoming)
        path, sha = options.write_canonical_json(Path(args.lake_root) / relative, document)
    except (defillama.DefiLlamaError, OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"stablecoin-supply: {error}\n")
        return 2
    _print({"artifact": str(path), "sha256": sha, "rows": len(document["rows"]), "new_rows": new_rows,
            "revised_rows": revised_rows})
    return 0


def run_fear_greed(args: argparse.Namespace) -> int:
    try:
        observed_at_us = _now_us()
        incoming = fear_greed.build_rows(alternative_me.fetch_fear_greed(), observed_at_us=observed_at_us)
        relative = Path("sentiment") / "fear_greed.v1.json"
        existing = options.read_document(Path(args.lake_root), relative)
        document, new_rows, revised_rows = fear_greed.merge_document(existing, incoming)
        path, sha = options.write_canonical_json(Path(args.lake_root) / relative, document)
    except (alternative_me.AlternativeMeError, OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"fear-greed: {error}\n")
        return 2
    _print({"artifact": str(path), "sha256": sha, "rows": len(document["rows"]), "new_rows": new_rows,
            "revised_rows": revised_rows})
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    supply = subparsers.add_parser("stablecoin-supply", help="DefiLlama stablecoin supply -> liquidity artifact")
    supply.add_argument("--lake-root", required=True)
    supply.set_defaults(func=run_stablecoin_supply)
    sentiment = subparsers.add_parser("fear-greed", help="Alternative.me Fear & Greed Index -> sentiment artifact")
    sentiment.add_argument("--lake-root", required=True)
    sentiment.set_defaults(func=run_fear_greed)
