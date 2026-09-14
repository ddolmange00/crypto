"""Non-critical Hyperliquid cohort discovery and 15-minute capture service."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Mapping, Sequence

from auto_trade.storage.hyperliquid_observations import (
    HyperliquidCaptureReceipt,
    SqliteHyperliquidObservationStore,
)
from auto_trade.market_data.sources.hyperliquid_source import (
    WalletCandidate,
    WalletSelectionPolicy,
    WalletState,
    VerifiedWalletIdentity,
    aggregate_consensus,
    parse_clearinghouse_state,
    select_wallet_candidates,
    wallet_cohort_digest,
)
from auto_trade.market_data.sources.hyperliquid_transport import (
    HyperliquidInfoRequest,
    HyperliquidPublicTransport,
)


@dataclass(frozen=True)
class HyperliquidCaptureResult:
    capture_id: str
    cohort_digest: str
    attempted_wallets: int
    successful_wallets: int
    capture_span_seconds: float
    inserted: bool


class HyperliquidCohortCollector:
    """Build a reproducible leaderboard cohort and capture base + XYZ positions.

    The loop is intentionally not wired to strategy/risk/execution.  A caller may
    schedule :meth:`capture` every 900 seconds in a non-critical worker.
    """

    def __init__(
        self,
        transport: HyperliquidPublicTransport,
        store: SqliteHyperliquidObservationStore,
        *,
        policy: WalletSelectionPolicy = WalletSelectionPolicy(),
        dexes: Sequence[str] = ("", "xyz"),
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        verified_identities: Mapping[str, VerifiedWalletIdentity] | None = None,
    ) -> None:
        self._transport = transport
        self._store = store
        self._policy = policy
        self._dexes = tuple(dict.fromkeys(str(dex) for dex in dexes))
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic
        self._verified_identities = dict(verified_identities or {})

    def discover(self) -> tuple[list[WalletCandidate], str]:
        response = self._transport.fetch_leaderboard()
        payload = self._json_response(response.status_code, response.body, "leaderboard")
        return select_wallet_candidates(payload, self._policy)

    def capture(self) -> HyperliquidCaptureResult:
        candidates, cohort_digest = self.discover()
        candidates = [self._attach_identity(candidate) for candidate in candidates]
        cohort_digest = wallet_cohort_digest(candidates, self._policy)
        started_at = self._clock()
        started_monotonic = self._monotonic()
        states: list[WalletState] = []
        receipts: list[HyperliquidCaptureReceipt] = []
        capture_id = f"{started_at.isoformat()}:{cohort_digest[:16]}"
        for candidate in candidates:
            try:
                states.append(self._wallet_state(candidate))
            except Exception as exc:
                receipts.append(
                    HyperliquidCaptureReceipt(
                        capture_id,
                        candidate.address,
                        False,
                        type(exc).__name__,
                    )
                )
            else:
                receipts.append(
                    HyperliquidCaptureReceipt(
                        capture_id, candidate.address, True, None
                    )
                )
        span = max(0.0, self._monotonic() - started_monotonic)
        inserted = self._store.record_capture(
            capture_id=capture_id,
            captured_at=started_at,
            cohort_digest=cohort_digest,
            attempted_wallets=len(candidates),
            capture_span_seconds=span,
            receipts=receipts,
            members=candidates,
            states=states,
            consensus=aggregate_consensus(states),
        )
        return HyperliquidCaptureResult(
            capture_id=capture_id,
            cohort_digest=cohort_digest,
            attempted_wallets=len(candidates),
            successful_wallets=len(states),
            capture_span_seconds=span,
            inserted=inserted,
        )

    def _attach_identity(self, candidate: WalletCandidate) -> WalletCandidate:
        identity = self._verified_identities.get(candidate.address)
        if identity is None:
            return candidate
        return replace(
            candidate,
            cohorts=tuple(sorted({*candidate.cohorts, "public_entity"})),
            verified_entity_id=identity.entity_id,
            verified_label=identity.label,
            identity_evidence_url=identity.evidence_url,
            identity_evidence_type=identity.evidence_type,
            identity_verified_at=identity.verified_at,
        )

    def _wallet_state(self, candidate: WalletCandidate) -> WalletState:
        address = candidate.address
        positions = []
        account_value = None
        for dex in self._dexes:
            response = self._transport.fetch_info(
                HyperliquidInfoRequest(
                    "clearinghouseState", {"user": address, "dex": dex}
                )
            )
            payload = self._json_response(
                response.status_code, response.body, f"clearinghouseState:{dex}"
            )
            state = parse_clearinghouse_state(
                payload,
                wallet_id=address,
                entity_id=candidate.verified_entity_id or address,
                address=address,
                dex=dex,
            )
            if dex == "" or account_value is None:
                account_value = state.account_value
            positions.extend(state.positions)
        return WalletState(
            wallet_id=address,
            entity_id=candidate.verified_entity_id or address,
            address=address,
            account_value=account_value,
            positions=tuple(positions),
        )

    @staticmethod
    def _json_response(status: int, body: str, source: str) -> Mapping:
        if status != 200:
            raise RuntimeError(f"{source} returned HTTP {status}")
        try:
            payload = json.loads(body)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{source} returned invalid JSON") from exc
        if not isinstance(payload, Mapping):
            raise ValueError(f"{source} response must be an object")
        return payload


__all__ = ["HyperliquidCaptureResult", "HyperliquidCohortCollector"]
