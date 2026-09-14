#!/usr/bin/env python3
"""One-shot O6 macro-collection probe — real fetch, isolated store, keys redacted.

Runs ONE :meth:`MacroContextCollector.collect_and_record` cycle against the LIVE Finnhub /
FRED feeds and writes to an ISOLATED temp store (never the live runtime data-dir), then
prints a redacted summary. This is:

  * the Stage-1 "real collection" proof (FRED correct-host + Finnhub ETF values land in a
    durable row), and
  * the operator's manual smoke for the macro feeds.

It touches NO trading state (no runtime.sqlite3, no kill authority, no order path). API keys
are read from the environment via ``os.getenv`` only and are NEVER printed.

Usage (source .env first so the keys are present):

    set -a; source .env; set +a
    PYTHONPATH=00_auto_trade/src python3 scripts/diagnostics/macro_collect_probe.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "00_auto_trade" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from auto_trade.market_data.macro_collector import (  # noqa: E402
    build_macro_collector,
    env_macro_credentials,
)


def main() -> int:
    # Fail loudly (secret-free) if keys are absent, so the operator knows to source .env.
    missing = [
        name
        for name, key in (("finnhub", "finnhub"), ("fred", "fred"))
        if not env_macro_credentials(key)
    ]
    if missing:
        print(f"[macro-probe] MISSING KEYS for: {', '.join(missing)} — source .env first", flush=True)
        return 2

    with tempfile.TemporaryDirectory(prefix="macro_probe_") as tmp:
        collector = build_macro_collector(tmp)
        context = collector.collect_and_record()

        print(f"[macro-probe] resolved_at    = {context.resolved_at.isoformat()}")
        print(f"[macro-probe] session_state  = {context.us_market.session_state.value}")
        print(
            f"[macro-probe] event_window   = {context.events.window.value} "
            f"next={context.events.next_event.label if context.events.next_event else None} "
            f"runway_days={context.events.runway_days} exhausting={context.events.exhausting}"
        )
        for name, field in context.us_market.fields.items():
            event = field.event_time.isoformat() if field.event_time else "—"
            change = f"{field.change_pct:+.2f}%" if field.change_pct is not None else "—"
            print(
                f"[macro-probe]   {field.kind:<4} {name:<7} value={field.value!s:<10} "
                f"chg={change:<8} freshness={field.freshness.value:<14} event_time={event}"
            )

        # Prove durability: read the rows back out of the isolated store.
        store = collector._store  # noqa: SLF001 - probe introspection
        rows = store.latest_as_of(context.resolved_at)
        print(f"[macro-probe] durable rows recorded = {len(rows)}")
        dead = context.us_market.dead_fields
        healthy = [n for n, f in context.us_market.fields.items() if f.is_healthy]
        print(f"[macro-probe] healthy fields = {healthy}")
        print(f"[macro-probe] DEAD fields    = {list(dead)}")

    # Success = at least one field came back healthy with a durable row (real collection).
    return 0 if healthy and rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
