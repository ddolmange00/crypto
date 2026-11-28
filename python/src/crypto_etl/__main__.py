"""``crypto_etl`` console entry: one argparse parser; each subcommand module adds itself with ``register(subparsers)``.

A module's ``register`` adds its parser(s) and sets ``func`` (``func(args) -> int`` = exit code) on every leaf
parser. To add a subcommand, import its module and append it to ``_SUBCOMMAND_MODULES``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from crypto_etl import (
    capability_matrix,
    catalog,
    cot_cli,
    cross_venue_cli,
    fixture_manifest,
    funding_rest,
    holdout,
    kraken_ohlcvt,
    lake_cli,
    legacy_export,
    macro_cli,
    options_cli,
    slow_context_cli,
    text_cli,
)

_SUBCOMMAND_MODULES = (
    holdout,
    legacy_export,
    lake_cli,
    capability_matrix,
    kraken_ohlcvt,
    fixture_manifest,
    catalog,
    macro_cli,
    text_cli,
    options_cli,
    cross_venue_cli,
    slow_context_cli,
    cot_cli,
    funding_rest,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crypto_etl", description="CRYPTO_PROJECT v3 offline ETL")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in _SUBCOMMAND_MODULES:
        module.register(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``crypto_etl`` console script; returns the exit code."""
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
