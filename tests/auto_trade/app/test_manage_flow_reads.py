"""42i-h wiring: the manage tick reads flow at the frame watermark, dormant/fail-soft otherwise.

Proves the seam that replaced ``flow_reads=None``: the reader is invoked with the position symbol and
the frame's coherent watermark (no lookahead — the decision instant is the ceiling), an unwired reader
keeps the pre-producer dormant behavior, and a reader fault is swallowed to ``None`` (abstain) so an
observation-plane error never interrupts protection of an open position.
"""

from __future__ import annotations

from datetime import datetime

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.position.flow_facts import FlowReads
from auto_trade.position.payoff import PayoffConfig
from auto_trade.risk.models import RiskLimits

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import _WATERMARK, _mark_snapshot


def _pipeline(assembled, *, flow_reads_source=None):
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        flow_reads_source=flow_reads_source,
    )


class _SpyReader:
    def __init__(self) -> None:
        self.calls = []

    def read(self, symbol: str, as_of: datetime) -> FlowReads:
        self.calls.append((symbol, as_of))
        return FlowReads()  # all-None -> detectors abstain (behavior unchanged)


class _BoomReader:
    def read(self, symbol: str, as_of: datetime) -> FlowReads:
        raise RuntimeError("observation db locked")


def test_manage_tick_reads_flow_at_symbol_and_frame_watermark(tmp_path) -> None:
    assembled, intent, _coid, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    spy = _SpyReader()

    report = _pipeline(assembled, flow_reads_source=spy).run_once(_WATERMARK)

    assert report.position_errors == ()
    # the reader was invoked with the position symbol and the frame's coherent watermark.
    assert spy.calls == [(intent.symbol, _WATERMARK)]


def test_flow_reads_dormant_without_a_reader(tmp_path) -> None:
    assembled, intent, _coid, _ = _open_bracketed_position(tmp_path)
    pipeline = _pipeline(assembled)  # no flow_reads_source
    reads = pipeline._flow_reads(intent.symbol, _WATERMARK)
    assert reads.source_status == "unwired"
    assert reads.source_reason == "flow_reads_source_unwired"


def test_flow_reads_is_fail_soft_on_reader_error(tmp_path) -> None:
    assembled, intent, _coid, _ = _open_bracketed_position(tmp_path)
    pipeline = _pipeline(assembled, flow_reads_source=_BoomReader())
    # A raising reader becomes an explicit unevaluable source state; protection is uninterrupted.
    reads = pipeline._flow_reads(intent.symbol, _WATERMARK)
    assert reads.source_status == "error"
    assert reads.source_reason == "RuntimeError:read_failed"
