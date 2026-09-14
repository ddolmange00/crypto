"""Expectation-first capture accounting around durable shadow execution writes."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from auto_trade.execution.lifecycle import ExecutionEvent
from auto_trade.storage.capture_receipts import CapturePlane, CaptureReceiptIntent, read_capture_receipt
from auto_trade.market_data.models import FundingSettlementFact
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CaptureExpectation,
    SqliteCaptureCompletenessManifest,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExecutionCaptureBatch:
    expectations: tuple[CaptureExpectation, ...] = ()

    @property
    def intents(self) -> tuple[CaptureReceiptIntent, ...]:
        return tuple(item.receipt_intent for item in self.expectations)


class ExecutionCapture:
    """Bind effect/fill manifest expectations to receipts in the effect-store WAL."""

    def __init__(
        self,
        manifest: Optional[SqliteCaptureCompletenessManifest],
        *,
        source_path: str,
        source_store: str,
        worker: str,
        filled_quantity_reader: Callable[[str], float],
        fill_event_exists_reader: Callable[[str], bool] = lambda _event_id: False,
    ) -> None:
        self._source_path = str(source_path)
        self._coordinator = (
            None
            if manifest is None
            else CaptureCoordinator(manifest, worker=worker)
        )
        self._source_store = str(source_store).strip()
        self._filled_quantity_reader = filled_quantity_reader
        self._fill_event_exists_reader = fill_event_exists_reader
        if manifest is not None and not self._source_store:
            raise ValueError("source_store must be non-empty")

    def begin(self, events: Iterable[ExecutionEvent]) -> ExecutionCaptureBatch:
        coordinator = self._coordinator
        if coordinator is None:
            return ExecutionCaptureBatch()
        opened: list[CaptureExpectation] = []
        try:
            for event in tuple(events):
                available_at = event.available_at or event.observed_at
                prior_filled = float(self._filled_quantity_reader(event.client_order_id))
                has_new_fill = (
                    event.cumulative_filled_quantity > prior_filled
                    or self._fill_event_exists_reader(event.event_id)
                )
                for plane in (
                    (CapturePlane.EFFECT, CapturePlane.FILL)
                    if has_new_fill
                    else (CapturePlane.EFFECT,)
                ):
                    expected_digest = hashlib.sha256(
                        f"{plane.value}:{event.digest}".encode("utf-8")
                    ).hexdigest()
                    opened.append(
                        coordinator.begin(
                            tick_id=f"execution:{event.event_id}",
                            plane=plane,
                            source_store=self._source_store,
                            scope_key=event.event_id,
                            expected=1,
                            expected_digest=expected_digest,
                            opened_at=available_at,
                            settle_after=available_at,
                        )
                    )
        except Exception:
            recorded_at = datetime.now(timezone.utc)
            for expectation in opened:
                try:
                    coordinator.fail(
                        expectation.attempt_id,
                        error_stage="execution_capture_expectation_open_failed",
                        recorded_at=max(recorded_at, expectation.opened_at),
                    )
                except Exception:  # noqa: BLE001 - observability never blocks execution
                    logger.warning("execution capture expectation failure could not be recorded", exc_info=True)
            logger.warning("execution capture expectation open failed; source write continues", exc_info=True)
            return ExecutionCaptureBatch()
        return ExecutionCaptureBatch(tuple(opened))

    def reconcile(self, batch: ExecutionCaptureBatch) -> None:
        coordinator = self._coordinator
        if coordinator is None:
            return
        for expectation in batch.expectations:
            try:
                receipt = read_capture_receipt(self._source_path, expectation.attempt_id)
                if receipt is not None:
                    coordinator.reconcile(receipt)
            except Exception:  # noqa: BLE001 - durable source receipt is restart-reconcilable
                logger.warning("execution capture reconcile deferred", exc_info=True)

    def begin_funding(
        self,
        position_id: str,
        settlements: Iterable[FundingSettlementFact],
        *,
        as_of: datetime,
    ) -> ExecutionCaptureBatch:
        coordinator = self._coordinator
        if coordinator is None:
            return ExecutionCaptureBatch()
        opened: list[CaptureExpectation] = []
        try:
            for fact in tuple(settlements):
                if fact.settlement_at > as_of or fact.available_at > as_of:
                    continue
                scope_key = f"{position_id}:{fact.digest}"
                opened.append(
                    coordinator.begin(
                        tick_id=f"funding:{scope_key}",
                        plane=CapturePlane.FUNDING_SETTLEMENT,
                        source_store=self._source_store,
                        scope_key=scope_key,
                        expected=1,
                        expected_digest=hashlib.sha256(
                            f"funding_settlement:{fact.digest}".encode("utf-8")
                        ).hexdigest(),
                        opened_at=fact.available_at,
                        settle_after=fact.available_at,
                    )
                )
        except Exception:
            recorded_at = datetime.now(timezone.utc)
            for expectation in opened:
                try:
                    coordinator.fail(
                        expectation.attempt_id,
                        error_stage="funding_capture_expectation_open_failed",
                        recorded_at=max(recorded_at, expectation.opened_at),
                    )
                except Exception:  # noqa: BLE001
                    logger.warning("funding capture expectation failure could not be recorded", exc_info=True)
            logger.warning("funding capture expectation open failed; accounting continues", exc_info=True)
            return ExecutionCaptureBatch()
        return ExecutionCaptureBatch(tuple(opened))

    def fail(self, batch: ExecutionCaptureBatch, *, stage: str) -> None:
        coordinator = self._coordinator
        if coordinator is None:
            return
        recorded_at = datetime.now(timezone.utc)
        for expectation in batch.expectations:
            try:
                coordinator.fail(
                    expectation.attempt_id,
                    error_stage=stage,
                    recorded_at=max(recorded_at, expectation.opened_at),
                )
            except Exception:  # noqa: BLE001 - never mask the source write failure
                logger.warning("execution capture source failure could not be recorded", exc_info=True)


__all__ = ["ExecutionCapture", "ExecutionCaptureBatch"]
