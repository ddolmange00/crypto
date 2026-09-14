"""Composition-root gamma-pin reader + the scan-lane wiring that carries the fact to a detector.

Two things are locked here:

* the GRADE — a stored GEX row becomes a usable sign-free fact only when BOTH staleness axes pass
  (the row's age at the decision instant AND the producer's own chain-freshness grade), and every
  other outcome is a REASONED abstain rather than a fabricated "no pin";
* the WIRING — the fact actually reaches ``DetectionContext.gamma_pin`` for the option-chain
  symbols and is ``None`` for the perps that have no listed chain, with the whole path fail-soft.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import FrozenSet

import pytest

from auto_trade.app.bootstrap import _GEX_DB_FILENAME
from auto_trade.app.gamma_pin import (
    GAMMA_CURRENCIES,
    MAX_ROW_AGE_SECONDS,
    REASON_NO_PIN,
    REASON_NO_ROW,
    REASON_OBSERVED,
    REASON_READ_FAILED,
    REASON_ROW_CORRUPT,
    REASON_UNWIRED,
    GammaPinReader,
    blind_facts,
    currency_for_symbol,
)
from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.market_data.gamma_fact import PIN_SOURCE_MAX_PAIN, GammaPinFact, abstain
from auto_trade.market_data.macro_collector import _GEX_DB_FILENAME as COLLECTOR_GEX_DB_FILENAME
from auto_trade.market_data.models import MarketRegime
from auto_trade.market_data.option_gamma import _FRESH_BUDGET_SECONDS
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import EvidenceGroup
from tests.auto_trade.storage.test_gex_observations import NOW as RECORD_NOW, _record, _store
from tests.auto_trade.scan_fixtures import (
    BASE,
    _fake_assembly,
    _fake_spec,
    _unsatisfiable_blueprint,
    clock,
    fake_source,
)
from tests.auto_trade.strategies.test_pilot_detectors import (
    NOW as PILOT_NOW,
    _bars as pilot_bars,
    _book as pilot_book,
    _snapshot as pilot_snapshot,
)


# ── Contract locks: the two restated constants must equal their producers' ───


def test_the_reader_db_filename_matches_the_writers() -> None:
    assert _GEX_DB_FILENAME == COLLECTOR_GEX_DB_FILENAME


def test_the_row_age_budget_matches_the_producers_fresh_budget() -> None:
    assert MAX_ROW_AGE_SECONDS == _FRESH_BUDGET_SECONDS


def test_symbol_currency_map_covers_only_the_listed_option_chains() -> None:
    assert currency_for_symbol("BTCUSDT") == "BTC"
    assert currency_for_symbol("ethusdt") == "ETH"
    assert currency_for_symbol("SOLUSDT") is None


# ── Grading: FRESH row + FRESH chain = usable; everything else is reasoned ───


def test_a_fresh_row_becomes_a_usable_sign_free_fact(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store)
    now = _record_now()
    fact = GammaPinReader(store).read(now)["BTC"]

    assert fact.usable and fact.reason == REASON_OBSERVED
    assert fact.observed_at == now
    assert fact.snapshot_age_seconds == pytest.approx(0.0)
    assert fact.pin_coordinate == pytest.approx(64_000.0)
    assert fact.pin_source == PIN_SOURCE_MAX_PAIN
    assert fact.max_pain_expiry == now + timedelta(hours=20)
    assert fact.dominant_wall_strike == pytest.approx(70_000.0)
    assert fact.gamma_notional_total == pytest.approx(4.086e8)
    assert fact.gamma_flip_level == pytest.approx(62_216.5)


def test_every_configured_currency_gets_a_fact_even_with_no_row(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store)  # BTC only
    facts = GammaPinReader(store).read(_record_now())

    assert set(facts) == set(GAMMA_CURRENCIES)
    assert facts["ETH"].usable is False and facts["ETH"].reason == REASON_NO_ROW


def test_a_row_older_than_the_budget_is_stale_with_its_age(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store)
    late = _record_now() + timedelta(seconds=MAX_ROW_AGE_SECONDS + 1.0)
    fact = GammaPinReader(store).read(late)["BTC"]

    assert fact.usable is False
    assert fact.reason.startswith("stale:")
    assert fact.pin_coordinate is None  # an unusable fact publishes no coordinate to trade on


def test_exactly_at_the_budget_is_still_usable(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store)
    edge = _record_now() + timedelta(seconds=MAX_ROW_AGE_SECONDS)
    assert GammaPinReader(store).read(edge)["BTC"].usable is True


@pytest.mark.parametrize("grade", ("DEGRADED", "DEAD"))
def test_a_republished_stale_chain_is_refused_even_with_a_fresh_row(tmp_path, grade) -> None:
    """The row is seconds old but the producer graded the CHAIN behind it stale — refuse it.

    This is the exact failure the producer's own tests describe: a cached 9h-old chain is
    journalled with a fresh ``observed_at`` and a DEAD chain grade.
    """
    store = _store(tmp_path)
    _record(store, freshness=grade)
    fact = GammaPinReader(store).read(_record_now())["BTC"]

    assert fact.usable is False
    assert fact.reason == f"chain_{grade.lower()}"


def test_a_dead_cycle_row_with_no_coordinates_says_so(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, max_pain=None, max_pain_expiry=None, walls=[])
    fact = GammaPinReader(store).read(_record_now())["BTC"]

    assert fact.usable is False and fact.reason == REASON_NO_PIN


def test_the_dominant_wall_is_the_largest_gamma_notional_row(tmp_path) -> None:
    store = _store(tmp_path)
    _record(
        store,
        max_pain=None,
        max_pain_expiry=None,
        walls=[
            {"strike": 60_000.0, "call_oi": 1.0, "put_oi": 0.0, "gamma_notional": 5.0},
            {"strike": 70_000.0, "call_oi": 1.0, "put_oi": 0.0, "gamma_notional": 9.0},
            {"strike": 80_000.0, "call_oi": 1.0, "put_oi": 0.0, "gamma_notional": 2.0},
        ],
    )
    fact = GammaPinReader(store).read(_record_now())["BTC"]

    assert fact.usable is True
    assert fact.dominant_wall_strike == pytest.approx(70_000.0)
    assert fact.dominant_wall_notional == pytest.approx(9.0)


def test_malformed_wall_rows_are_skipped_not_defaulted(tmp_path) -> None:
    store = _store(tmp_path)
    _record(
        store,
        max_pain=None,
        max_pain_expiry=None,
        walls=[{"strike": "junk", "gamma_notional": 9.0}, {"put_oi": 3.0}],
    )
    fact = GammaPinReader(store).read(_record_now())["BTC"]

    assert fact.usable is False and fact.reason == REASON_NO_PIN


def test_the_venue_spot_is_carried_for_the_frame_basis_census(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store)
    fact = GammaPinReader(store).read(_record_now())["BTC"]
    # Carried so pin-vs-perp basis can be MEASURED; no normalisation is applied anywhere.
    assert fact.deribit_spot == pytest.approx(64_340.63)


def test_one_corrupt_row_does_not_blind_the_other_currency(tmp_path) -> None:
    """Per-currency isolation: a value the fact refuses must cost only its own currency."""
    store = _store(tmp_path)
    _record(store, currency="BTC")
    _record(store, currency="ETH")
    # A zero flip level is not a price coordinate — GammaPinFact refuses it (0 is "no crossing",
    # which the producer expresses as NULL). Write it straight into the row to simulate corruption.
    import sqlite3

    connection = sqlite3.connect(str(tmp_path / "gex.sqlite3"))
    try:
        connection.execute(
            "UPDATE gex_observations SET gamma_flip_level = 0.0 WHERE currency = 'ETH'"
        )
        connection.commit()
    finally:
        connection.close()

    facts = GammaPinReader(store).read(_record_now())
    assert facts["ETH"].usable is False and facts["ETH"].reason == REASON_ROW_CORRUPT
    assert facts["BTC"].usable is True  # untouched by its neighbour's bad row


class _RaisingStore:
    def latest_as_of(self, as_of, *, currencies=None):
        raise RuntimeError("injected store fault")


def test_a_store_fault_degrades_to_a_reasoned_abstain_for_every_currency() -> None:
    facts = GammaPinReader(_RaisingStore()).read(_record_now())
    assert set(facts) == set(GAMMA_CURRENCIES)
    assert all(not fact.usable and fact.reason == REASON_READ_FAILED for fact in facts.values())


def test_blind_facts_carry_the_callers_actual_cause() -> None:
    facts = blind_facts(REASON_UNWIRED)
    assert set(facts) == set(GAMMA_CURRENCIES)
    assert all(not fact.usable and fact.reason == REASON_UNWIRED for fact in facts.values())
    # The cause is the CALLER's, never a single collapsed string.
    assert blind_facts(REASON_READ_FAILED)["BTC"].reason == REASON_READ_FAILED


# ── Scan-lane wiring: the fact reaches DetectionContext ──────────────────────


@dataclass(frozen=True)
class _PinProbe:
    """Records the gamma fact the scan lane handed this symbol, then abstains."""

    seen: dict
    detector_id: str = "pin_probe"
    strategy_id: str = "pin_strat"
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE
    produced_anchor_kinds: FrozenSet[str] = frozenset()

    def evaluate(self, context: DetectionContext) -> None:
        self.seen[context.snapshot.symbol] = context.gamma_pin
        return None


def _probe_pipeline(seen, *, symbols, gamma_pin_reader=None):
    spec = _fake_spec("pin_strat", "pin_probe", "PIN_BP_V1", family="pilot_family")
    assembly = _fake_assembly(
        (spec,),
        (_PinProbe(seen=seen),),
        [_unsatisfiable_blueprint("PIN_BP_V1", "pin_strat")],
    )
    return ScanPipeline(
        source=fake_source(),
        assembly=assembly,
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=symbols),
        clock=clock,
        monotonic=lambda: 0.0,
        gamma_pin_reader=gamma_pin_reader,
    )


def _tick():
    return TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)


def test_scan_hands_each_option_chain_symbol_its_currency_fact() -> None:
    facts = {
        "BTC": GammaPinFact(
            currency="BTC",
            usable=True,
            reason=REASON_OBSERVED,
            observed_at=BASE,
            snapshot_age_seconds=12.0,
            max_pain=64_000.0,
            max_pain_expiry=BASE + timedelta(hours=6),
        ),
        "ETH": abstain("ETH", REASON_NO_ROW),
    }
    seen: dict = {}
    pipeline = _probe_pipeline(
        seen, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"), gamma_pin_reader=lambda now: facts
    )
    asyncio.run(pipeline.run_scan(_tick()))

    assert seen["BTCUSDT"] is facts["BTC"]
    assert seen["ETHUSDT"] is facts["ETH"]
    # A perp with no listed option chain gets None — a STRUCTURAL absence, not a reading.
    assert seen["SOLUSDT"] is None


def test_an_unwired_reader_still_delivers_a_reasoned_abstain() -> None:
    seen: dict = {}
    asyncio.run(_probe_pipeline(seen, symbols=("BTCUSDT",)).run_scan(_tick()))

    fact = seen["BTCUSDT"]
    assert fact is not None and fact.usable is False
    assert fact.reason == REASON_UNWIRED


def test_a_raising_reader_never_aborts_the_scan_tick() -> None:
    def _boom(now):
        raise RuntimeError("injected reader fault")

    seen: dict = {}
    pipeline = _probe_pipeline(seen, symbols=("BTCUSDT",), gamma_pin_reader=_boom)
    report = asyncio.run(pipeline.run_scan(_tick()))

    assert report.symbols_scanned == 1
    # A reader that RAISED is not "unwired" — the fact says what actually happened.
    assert seen["BTCUSDT"].reason == REASON_READ_FAILED


def test_the_reader_is_called_once_per_tick_not_once_per_symbol() -> None:
    calls: list = []

    def _reader(now):
        calls.append(now)
        return blind_facts(REASON_NO_ROW)

    seen: dict = {}
    pipeline = _probe_pipeline(
        seen, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"), gamma_pin_reader=_reader
    )
    asyncio.run(pipeline.run_scan(_tick()))

    assert len(calls) == 1  # one revision per frame (the EVENT_WINDOW discipline)


def _record_now():
    """The instant ``tests.auto_trade.storage.test_gex_observations._record`` stamps rows at."""
    return RECORD_NOW


def _pilot_context(**overrides) -> DetectionContext:
    payload = dict(
        snapshot=pilot_snapshot(regime=MarketRegime.RANGE, m15=pilot_bars([100.0] * 5, minutes=15)),
        level_book=pilot_book(),
        strategy=_fake_spec("pin_strat", "pin_probe", "PIN_BP_V1", family="pilot_family"),
        evaluated_at=PILOT_NOW,
    )
    payload.update(overrides)
    return DetectionContext(**payload)


def test_detection_context_defaults_to_no_fact_and_accepts_one() -> None:
    """Additive contract: every existing construction site keeps working untouched."""
    assert _pilot_context().gamma_pin is None
    fact = abstain("BTC", REASON_UNWIRED)
    assert _pilot_context(gamma_pin=fact).gamma_pin is fact


def test_detection_context_rejects_a_non_fact_gamma_pin() -> None:
    with pytest.raises(ValueError):
        _pilot_context(gamma_pin={"max_pain": 1.0})
