"""Typed parsers and reducers for Hyperliquid public wallet/market data.

The cohort is research-only evidence.  It never emits a strategy opinion, risk
approval or order.  Leaderboard names are self-chosen aliases, not identity
verification.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

COHORT_SCHEMA = "hyperliquid_wallet_cohort.v1"
CONSENSUS_SCHEMA = "hyperliquid_position_consensus.v1"
VERIFIED_IDENTITY_EVIDENCE_TYPES = frozenset(
    {"official_address_post", "address_signature", "official_onchain_relation"}
)


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _float(value: Any) -> float | None:
    parsed = _decimal(value)
    return float(parsed) if parsed is not None else None


def _address(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if len(text) != 42 or not text.startswith("0x"):
        return None
    try:
        int(text[2:], 16)
    except ValueError:
        return None
    return text


def _percentile_ranks(values: Sequence[float]) -> list[float]:
    if not values:
        return []
    order = sorted(range(len(values)), key=lambda i: (values[i], i))
    denominator = max(1, len(values) - 1)
    ranks = [0.0] * len(values)
    for rank, index in enumerate(order):
        ranks[index] = rank / denominator
    return ranks


@dataclass(frozen=True)
class WalletSelectionPolicy:
    """Stable first-pass screen; performance is not treated as identity proof."""

    version: str = "hl_wallet_selection.v1"
    min_whale_account_value: float = 1_000_000.0
    min_account_value: float = 250_000.0
    min_all_time_volume: float = 25_000_000.0
    min_month_volume: float = 5_000_000.0
    min_all_time_roi: float = 0.02
    max_all_time_roi: float = 5.0
    min_month_roi: float = -0.25
    min_positive_windows: int = 2
    min_month_turnover: float = 0.25
    max_month_turnover: float = 100.0
    max_whales: int = 30
    max_proven_traders: int = 60
    max_candidates: int = 80


@dataclass(frozen=True)
class WalletCandidate:
    address: str
    leaderboard_alias: str | None
    account_value: float
    all_time_pnl: float
    all_time_roi: float
    all_time_volume: float
    month_pnl: float
    month_roi: float
    month_volume: float
    week_pnl: float
    week_roi: float
    week_volume: float
    month_turnover: float
    positive_windows: int
    selection_score: float
    cohorts: tuple[str, ...]
    verified_entity_id: str | None = None
    verified_label: str | None = None
    identity_evidence_url: str | None = None
    identity_evidence_type: str | None = None
    identity_verified_at: str | None = None


@dataclass(frozen=True)
class VerifiedWalletIdentity:
    address: str
    entity_id: str
    label: str
    evidence_url: str
    evidence_type: str
    verified_at: str


def parse_verified_wallet_identities(payload: Any) -> dict[str, VerifiedWalletIdentity]:
    """Accept only explicit first-party/on-chain evidence; revoked rows are excluded."""
    if not isinstance(payload, Mapping) or payload.get("schema") != "verified_wallet_labels.v1":
        raise ValueError("verified wallet label schema mismatch")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise ValueError("verified wallet entries must be a list")
    output: dict[str, VerifiedWalletIdentity] = {}
    for row in entries:
        if not isinstance(row, Mapping) or row.get("revoked_at"):
            continue
        address = _address(row.get("address"))
        entity_id = str(row.get("entity_id") or "").strip()
        label = str(row.get("label") or "").strip()
        url = str(row.get("evidence_url") or "").strip()
        evidence_type = str(row.get("evidence_type") or "").strip()
        verified_at = str(row.get("verified_at") or "").strip()
        if (
            address is None
            or not entity_id
            or not label
            or not url.startswith("https://")
            or evidence_type not in VERIFIED_IDENTITY_EVIDENCE_TYPES
            or not verified_at
        ):
            raise ValueError("verified wallet entry lacks admissible identity evidence")
        if address in output:
            raise ValueError("duplicate verified wallet address")
        output[address] = VerifiedWalletIdentity(
            address=address,
            entity_id=entity_id,
            label=label,
            evidence_url=url,
            evidence_type=evidence_type,
            verified_at=verified_at,
        )
    return output


@dataclass(frozen=True)
class WalletPosition:
    wallet_id: str
    entity_id: str
    asset: str
    dex: str
    signed_size: float
    mark_price: float
    position_value: float
    entry_price: float | None
    unrealized_pnl: float | None
    liquidation_price: float | None
    leverage: float | None


@dataclass(frozen=True)
class WalletState:
    wallet_id: str
    entity_id: str
    address: str
    account_value: float | None
    positions: tuple[WalletPosition, ...]


@dataclass(frozen=True)
class AssetConsensus:
    asset: str
    wallet_count: int
    entity_count: int
    long_wallets: int
    short_wallets: int
    long_entities: int
    short_entities: int
    long_notional: float
    short_notional: float
    net_notional: float
    wallet_long_ratio: float | None
    entity_long_ratio: float | None
    notional_long_ratio: float | None
    top1_share: float | None
    top3_share: float | None
    hhi: float | None


def parse_leaderboard(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, Mapping):
        raise ValueError("leaderboard payload must be an object")
    rows = payload.get("leaderboardRows")
    if not isinstance(rows, list):
        raise ValueError("leaderboardRows must be a list")
    return [row for row in rows if isinstance(row, Mapping)]


def _windows(row: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    raw = row.get("windowPerformances")
    if not isinstance(raw, list):
        return result
    for item in raw:
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], Mapping)
        ):
            result[item[0]] = item[1]
    return result


def select_wallet_candidates(
    payload: Any, policy: WalletSelectionPolicy = WalletSelectionPolicy()
) -> tuple[list[WalletCandidate], str]:
    """Filter and percentile-rank leaderboard rows deterministically.

    The result is the union of large-account whales and persistent performers.
    It does not call them skilled until fill-level validation is performed later.
    """

    parsed: list[dict[str, Any]] = []
    for row in parse_leaderboard(payload):
        address = _address(row.get("ethAddress"))
        windows = _windows(row)
        if address is None or not {"week", "month", "allTime"} <= windows.keys():
            continue
        account_value = _float(row.get("accountValue"))
        metrics: dict[str, float] = {}
        invalid = account_value is None
        for window in ("week", "month", "allTime"):
            for field in ("pnl", "roi", "vlm"):
                value = _float(windows[window].get(field))
                if value is None:
                    invalid = True
                    break
                metrics[f"{window}_{field}"] = value
        if invalid or account_value is None or account_value <= 0:
            continue
        positive_windows = sum(
            metrics[f"{window}_pnl"] > 0 for window in ("week", "month", "allTime")
        )
        turnover = metrics["month_vlm"] / account_value
        parsed.append(
            {
                "address": address,
                "alias": str(row.get("displayName") or "").strip() or None,
                "account_value": account_value,
                "turnover": turnover,
                "positive_windows": positive_windows,
                **metrics,
            }
        )

    proven = [
        row
        for row in parsed
        if (
            row["account_value"] >= policy.min_account_value
            and row["allTime_pnl"] > 0
            and row["allTime_vlm"] >= policy.min_all_time_volume
            and row["month_vlm"] >= policy.min_month_volume
            and policy.min_all_time_roi
            <= row["allTime_roi"]
            <= policy.max_all_time_roi
            and row["month_roi"] >= policy.min_month_roi
            and row["positive_windows"] >= policy.min_positive_windows
            and policy.min_month_turnover
            <= row["turnover"]
            <= policy.max_month_turnover
        )
    ]
    dimensions = {
        "account_value": 0.20,
        "allTime_pnl": 0.25,
        "allTime_roi": 0.15,
        "month_pnl": 0.20,
        "month_roi": 0.10,
        "positive_windows": 0.10,
    }
    ranks = {
        name: _percentile_ranks([float(row[name]) for row in proven])
        for name in dimensions
    }
    proven_scores = {
        row["address"]: sum(
            weight * ranks[name][index] for name, weight in dimensions.items()
        )
        for index, row in enumerate(proven)
    }
    proven_shortlist = sorted(
        proven,
        key=lambda row: (-proven_scores[row["address"]], row["address"]),
    )[: policy.max_proven_traders]
    whale_shortlist = sorted(
        (
            row
            for row in parsed
            if row["account_value"] >= policy.min_whale_account_value
        ),
        key=lambda row: (-row["account_value"], row["address"]),
    )[: policy.max_whales]
    cohort_by_address: dict[str, set[str]] = {}
    row_by_address: dict[str, dict[str, Any]] = {}
    whale_score: dict[str, float] = {}
    for index, row in enumerate(whale_shortlist):
        row_by_address[row["address"]] = row
        cohort_by_address.setdefault(row["address"], set()).add("whale")
        whale_score[row["address"]] = 1.0 - index / max(1, len(whale_shortlist))
    for row in proven_shortlist:
        row_by_address[row["address"]] = row
        cohort_by_address.setdefault(row["address"], set()).add("proven_trader")

    candidates: list[WalletCandidate] = []
    for address, row in row_by_address.items():
        score = max(proven_scores.get(address, 0.0), whale_score.get(address, 0.0))
        candidates.append(
            WalletCandidate(
                address=row["address"],
                leaderboard_alias=row["alias"],
                account_value=row["account_value"],
                all_time_pnl=row["allTime_pnl"],
                all_time_roi=row["allTime_roi"],
                all_time_volume=row["allTime_vlm"],
                month_pnl=row["month_pnl"],
                month_roi=row["month_roi"],
                month_volume=row["month_vlm"],
                week_pnl=row["week_pnl"],
                week_roi=row["week_roi"],
                week_volume=row["week_vlm"],
                month_turnover=row["turnover"],
                positive_windows=row["positive_windows"],
                selection_score=score,
                cohorts=tuple(sorted(cohort_by_address[address])),
            )
        )
    candidates.sort(
        key=lambda row: (-len(row.cohorts), -row.selection_score, row.address)
    )
    selected = candidates[: policy.max_candidates]
    return selected, wallet_cohort_digest(selected, policy)


def wallet_cohort_digest(
    candidates: Sequence[WalletCandidate], policy: WalletSelectionPolicy
) -> str:
    digest_payload = {
        "schema": COHORT_SCHEMA,
        "policy": asdict(policy),
        "members": [
            {
                "address": candidate.address,
                "cohorts": candidate.cohorts,
                "verified_entity_id": candidate.verified_entity_id,
                "identity_evidence_url": candidate.identity_evidence_url,
            }
            for candidate in candidates
        ],
    }
    return hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def parse_clearinghouse_state(
    payload: Any, *, wallet_id: str, entity_id: str, address: str, dex: str
) -> WalletState:
    if not isinstance(payload, Mapping):
        raise ValueError("clearinghouseState must be an object")
    normalized_address = _address(address)
    if normalized_address is None:
        raise ValueError("invalid wallet address")
    summary = payload.get("marginSummary")
    account_value = _float(summary.get("accountValue")) if isinstance(summary, Mapping) else None
    positions: list[WalletPosition] = []
    raw_positions = payload.get("assetPositions")
    if not isinstance(raw_positions, list):
        raise ValueError("assetPositions must be a list")
    for wrapper in raw_positions:
        position = wrapper.get("position") if isinstance(wrapper, Mapping) else None
        if not isinstance(position, Mapping):
            continue
        asset = str(position.get("coin") or "").strip()
        size = _float(position.get("szi"))
        value = _float(position.get("positionValue"))
        mark = _float(position.get("markPx"))
        if not asset or size is None or size == 0 or value is None:
            continue
        if mark is None:
            mark = abs(value / size)
        leverage_raw = position.get("leverage")
        leverage = _float(leverage_raw.get("value")) if isinstance(leverage_raw, Mapping) else None
        positions.append(
            WalletPosition(
                wallet_id=wallet_id,
                entity_id=entity_id,
                asset=asset,
                dex=dex,
                signed_size=size,
                mark_price=mark,
                position_value=abs(value),
                entry_price=_float(position.get("entryPx")),
                unrealized_pnl=_float(position.get("unrealizedPnl")),
                liquidation_price=_float(position.get("liquidationPx")),
                leverage=leverage,
            )
        )
    return WalletState(
        wallet_id=wallet_id,
        entity_id=entity_id,
        address=normalized_address,
        account_value=account_value,
        positions=tuple(positions),
    )


def aggregate_consensus(states: Iterable[WalletState]) -> list[AssetConsensus]:
    by_asset: dict[str, list[WalletPosition]] = {}
    for state in states:
        for position in state.positions:
            by_asset.setdefault(position.asset, []).append(position)
    output: list[AssetConsensus] = []
    for asset, positions in sorted(by_asset.items()):
        wallets: dict[str, WalletPosition] = {}
        entity_sides: dict[str, float] = {}
        for position in positions:
            wallets[position.wallet_id] = position
            entity_sides[position.entity_id] = entity_sides.get(position.entity_id, 0.0) + (
                position.position_value if position.signed_size > 0 else -position.position_value
            )
        long_wallets = sum(position.signed_size > 0 for position in wallets.values())
        short_wallets = sum(position.signed_size < 0 for position in wallets.values())
        long_entities = sum(value > 0 for value in entity_sides.values())
        short_entities = sum(value < 0 for value in entity_sides.values())
        long_notional = sum(
            position.position_value for position in wallets.values() if position.signed_size > 0
        )
        short_notional = sum(
            position.position_value for position in wallets.values() if position.signed_size < 0
        )
        total = long_notional + short_notional
        notionals = sorted(
            (position.position_value for position in wallets.values()), reverse=True
        )
        shares = [value / total for value in notionals] if total > 0 else []
        wallet_votes = long_wallets + short_wallets
        entity_votes = long_entities + short_entities
        output.append(
            AssetConsensus(
                asset=asset,
                wallet_count=wallet_votes,
                entity_count=entity_votes,
                long_wallets=long_wallets,
                short_wallets=short_wallets,
                long_entities=long_entities,
                short_entities=short_entities,
                long_notional=long_notional,
                short_notional=short_notional,
                net_notional=long_notional - short_notional,
                wallet_long_ratio=long_wallets / wallet_votes if wallet_votes else None,
                entity_long_ratio=long_entities / entity_votes if entity_votes else None,
                notional_long_ratio=long_notional / total if total else None,
                top1_share=shares[0] if shares else None,
                top3_share=sum(shares[:3]) if shares else None,
                hhi=sum(share * share for share in shares) if shares else None,
            )
        )
    return output


def parse_perp_categories(payload: Any) -> dict[str, str]:
    if not isinstance(payload, list):
        raise ValueError("perpCategories must be a list")
    categories: dict[str, str] = {}
    aliases = {"stock": "stocks", "fx": "fx"}
    for item in payload:
        if not isinstance(item, list) or len(item) != 2:
            continue
        asset = str(item[0] or "").strip()
        category = str(item[1] or "").strip().lower()
        if asset and category:
            categories[asset] = aliases.get(category, category)
    return categories


__all__ = [
    "AssetConsensus",
    "COHORT_SCHEMA",
    "CONSENSUS_SCHEMA",
    "VERIFIED_IDENTITY_EVIDENCE_TYPES",
    "VerifiedWalletIdentity",
    "WalletCandidate",
    "WalletPosition",
    "WalletSelectionPolicy",
    "WalletState",
    "aggregate_consensus",
    "parse_clearinghouse_state",
    "parse_leaderboard",
    "parse_perp_categories",
    "parse_verified_wallet_identities",
    "select_wallet_candidates",
    "wallet_cohort_digest",
]
