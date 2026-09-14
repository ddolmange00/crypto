from __future__ import annotations

from auto_trade.market_data.sources.hyperliquid_source import (
    WalletSelectionPolicy,
    aggregate_consensus,
    parse_clearinghouse_state,
    parse_perp_categories,
    parse_verified_wallet_identities,
    select_wallet_candidates,
)


def _row(address: str, *, value=1_000_000, week=20_000, month=100_000, all_pnl=500_000):
    return {
        "ethAddress": address,
        "accountValue": str(value),
        "displayName": "self chosen",
        "windowPerformances": [
            ["week", {"pnl": str(week), "roi": "0.02", "vlm": "8000000"}],
            ["month", {"pnl": str(month), "roi": "0.1", "vlm": "12000000"}],
            ["allTime", {"pnl": str(all_pnl), "roi": "0.5", "vlm": "50000000"}],
        ],
    }


def test_wallet_selection_is_deterministic_and_alias_is_not_identity() -> None:
    payload = {
        "leaderboardRows": [
            _row("0x" + "11" * 20, all_pnl=900_000),
            _row("0x" + "22" * 20, all_pnl=700_000),
            _row("0x" + "33" * 20, value=10_000),
        ]
    }
    policy = WalletSelectionPolicy(max_candidates=2)
    selected, digest = select_wallet_candidates(payload, policy)
    selected_again, digest_again = select_wallet_candidates(payload, policy)

    assert [row.address for row in selected] == [row.address for row in selected_again]
    assert len(selected) == 2
    assert digest == digest_again
    assert len(digest) == 64
    assert selected[0].leaderboard_alias == "self chosen"


def test_large_losing_wallet_is_kept_as_whale_not_proven_trader() -> None:
    row = _row(
        "0x" + "44" * 20,
        value=5_000_000,
        week=-100_000,
        month=-500_000,
        all_pnl=-1_000_000,
    )
    selected, _ = select_wallet_candidates(
        {"leaderboardRows": [row]},
        WalletSelectionPolicy(max_candidates=5),
    )

    assert selected[0].cohorts == ("whale",)


def test_verified_identity_requires_admissible_evidence() -> None:
    identities = parse_verified_wallet_identities(
        {
            "schema": "verified_wallet_labels.v1",
            "entries": [
                {
                    "address": "0x" + "55" * 20,
                    "entity_id": "entity:example",
                    "label": "Example Fund",
                    "evidence_url": "https://example.com/official-wallets",
                    "evidence_type": "official_address_post",
                    "verified_at": "2026-08-20T00:00:00Z",
                }
            ],
        }
    )

    assert identities["0x" + "55" * 20].label == "Example Fund"


def test_claimed_identity_without_first_party_evidence_is_rejected() -> None:
    import pytest

    with pytest.raises(ValueError):
        parse_verified_wallet_identities(
            {
                "schema": "verified_wallet_labels.v1",
                "entries": [
                    {
                        "address": "0x" + "66" * 20,
                        "entity_id": "person:claimed",
                        "label": "Claimed Celebrity",
                        "evidence_url": "https://blog.example/claim",
                        "evidence_type": "analytics_vendor_claim",
                        "verified_at": "2026-08-20T00:00:00Z",
                    }
                ],
            }
        )


def _state(wallet_id: str, entity_id: str, side: float, value: float):
    return parse_clearinghouse_state(
        {
            "marginSummary": {"accountValue": "1000000"},
            "assetPositions": [
                {
                    "position": {
                        "coin": "xyz:SMSN",
                        "szi": str(side),
                        "positionValue": str(value),
                        "markPx": "150",
                        "entryPx": "145",
                        "unrealizedPnl": "100",
                        "liquidationPx": "90",
                        "leverage": {"type": "cross", "value": 5},
                    }
                }
            ],
        },
        wallet_id=wallet_id,
        entity_id=entity_id,
        address="0x" + wallet_id[-1] * 40,
        dex="xyz",
    )


def test_consensus_separates_people_money_entities_and_concentration() -> None:
    states = [
        _state("wallet1", "same-entity", 1, 900),
        _state("wallet2", "same-entity", -1, 100),
        _state("wallet3", "other-entity", -1, 500),
    ]
    row = aggregate_consensus(states)[0]

    assert row.wallet_count == 3
    assert row.long_wallets == 1
    assert row.short_wallets == 2
    assert row.wallet_long_ratio == 1 / 3
    assert row.long_notional == 900
    assert row.short_notional == 600
    assert row.notional_long_ratio == 0.6
    # Two addresses owned by the same entity net to long; the other entity is short.
    assert row.entity_count == 2
    assert row.long_entities == 1
    assert row.short_entities == 1
    assert row.top1_share == 0.6
    assert row.hhi is not None


def test_categories_normalize_official_singular_and_case_drift() -> None:
    assert parse_perp_categories(
        [["para:AAOI", "stock"], ["xyz:SMSN", "stocks"], ["km:EUR", "FX"]]
    ) == {
        "para:AAOI": "stocks",
        "xyz:SMSN": "stocks",
        "km:EUR": "fx",
    }


def test_position_mark_is_derived_when_api_omits_mark_px() -> None:
    state = parse_clearinghouse_state(
        {
            "marginSummary": {"accountValue": "5000"},
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "0.02",
                        "positionValue": "2000",
                        "entryPx": "95000",
                    }
                }
            ],
        },
        wallet_id="wallet",
        entity_id="wallet",
        address="0x" + "ab" * 20,
        dex="",
    )

    assert state.positions[0].mark_price == 100000.0


def test_invalid_and_zero_positions_are_not_laundered_into_consensus() -> None:
    state = parse_clearinghouse_state(
        {"marginSummary": {}, "assetPositions": [{"position": {"coin": "BTC", "szi": "0"}}]},
        wallet_id="wallet0",
        entity_id="wallet0",
        address="0x" + "ab" * 20,
        dex="",
    )
    assert state.positions == ()
    assert aggregate_consensus([state]) == []
