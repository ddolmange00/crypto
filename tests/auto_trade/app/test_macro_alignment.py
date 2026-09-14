"""N5 Route-A: one macro fact per tick reaches every strategy DetectionContext."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import FrozenSet

from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.macro_alignment import (
    REASON_COLLECTOR_UNWIRED,
    REASON_CONTEXT_UNAVAILABLE,
    REASON_OBSERVED,
)
from auto_trade.market_data.macro_relation import (
    REASON_READ_FAILED as RELATION_READ_FAILED,
    REASON_STORE_UNWIRED as RELATION_STORE_UNWIRED,
    abstain as relation_abstain,
)
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import EvidenceGroup
from tests.auto_trade.scan_fixtures import (
    BASE,
    _fake_assembly,
    _fake_spec,
    _unsatisfiable_blueprint,
    clock,
    fake_source,
)


@dataclass(frozen=True)
class _MacroProbe:
    seen: dict
    relation_seen: dict | None = None
    detector_id: str = "macro_probe"
    strategy_id: str = "macro_strat"
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE
    produced_anchor_kinds: FrozenSet[str] = frozenset()

    def evaluate(self, context: DetectionContext) -> None:
        self.seen[context.snapshot.symbol] = context.macro_alignment
        if self.relation_seen is not None:
            self.relation_seen[context.snapshot.symbol] = context.macro_relation
        return None


def _market_context(resolved_at=BASE) -> MarketContext:
    return MarketContext(
        resolved_at=resolved_at,
        us_market=UsMarketContext(
            resolved_at=resolved_at,
            session_state=UsSessionState.REGULAR,
            fields={
                "^VIX": MacroField(
                    name="^VIX",
                    kind="index",
                    value=15.2,
                    change_pct=-1.1,
                    prev_close=15.37,
                    event_time=resolved_at - timedelta(seconds=5),
                    freshness=MacroFreshness.FRESH,
                )
            },
        ),
        events=resolve_event_context(resolved_at),
    )


def _pipeline(seen, *, holder=None, relation_seen=None, relation_reader=None) -> ScanPipeline:
    spec = _fake_spec("macro_strat", "macro_probe", "MACRO_BP_V1", family="pilot_family")
    assembly = _fake_assembly(
        (spec,),
        (_MacroProbe(seen=seen, relation_seen=relation_seen),),
        [_unsatisfiable_blueprint("MACRO_BP_V1", "macro_strat")],
    )
    return ScanPipeline(
        source=fake_source(),
        assembly=assembly,
        config=RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"),
        ),
        clock=clock,
        monotonic=lambda: 0.0,
        market_context_holder=holder,
        macro_relation_reader=relation_reader,
    )


class _RelationReader:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = []

    def read(self, symbol, as_of):
        self.calls.append((symbol, as_of))
        if self.fail:
            raise RuntimeError("broken relation store")
        return relation_abstain(symbol, as_of, "probe")


def _tick() -> TickContext:
    return TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)


def test_scan_projects_one_shared_fact_for_every_symbol() -> None:
    holder = LatestMarketContextHolder()
    holder.publish(_market_context())
    seen = {}

    asyncio.run(_pipeline(seen, holder=holder).run_scan(_tick()))

    facts = tuple(seen.values())
    assert len(facts) == 3
    assert all(fact.reason == REASON_OBSERVED for fact in facts)
    assert all(fact is facts[0] for fact in facts)
    assert facts[0].components["^VIX"].value == 15.2


def test_unwired_and_stale_contexts_are_reasoned_not_fabricated_neutral() -> None:
    unwired_seen = {}
    asyncio.run(_pipeline(unwired_seen).run_scan(_tick()))
    assert {fact.reason for fact in unwired_seen.values()} == {REASON_COLLECTOR_UNWIRED}

    holder = LatestMarketContextHolder()
    holder.publish(_market_context(BASE - timedelta(hours=1)))
    stale_seen = {}
    asyncio.run(_pipeline(stale_seen, holder=holder).run_scan(_tick()))
    assert {fact.reason for fact in stale_seen.values()} == {REASON_CONTEXT_UNAVAILABLE}


def test_relation_reader_runs_once_per_symbol_at_one_pre_capture_as_of() -> None:
    seen = {}
    relation_seen = {}
    reader = _RelationReader()
    pipeline = _pipeline(seen, relation_seen=relation_seen, relation_reader=reader.read)

    asyncio.run(pipeline.run_scan(_tick()))

    assert reader.calls == [
        ("BTCUSDT", BASE),
        ("ETHUSDT", BASE),
        ("SOLUSDT", BASE),
    ]
    facts = [relation_seen[symbol] for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]
    assert all(fact.as_of == BASE for fact in facts)
    assert [fact.symbol for fact in facts] == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def test_relation_unwired_and_store_failure_are_reasoned_per_symbol() -> None:
    unwired_seen = {}
    unwired_relation_seen = {}
    asyncio.run(_pipeline(unwired_seen, relation_seen=unwired_relation_seen).run_scan(_tick()))
    assert {fact.reason for fact in unwired_relation_seen.values()} == {RELATION_STORE_UNWIRED}

    failed_seen = {}
    failed_relation_seen = {}
    reader = _RelationReader(fail=True)
    pipeline = _pipeline(
        failed_seen,
        relation_seen=failed_relation_seen,
        relation_reader=reader.read,
    )
    asyncio.run(pipeline.run_scan(_tick()))
    assert {fact.reason for fact in failed_relation_seen.values()} == {RELATION_READ_FAILED}
