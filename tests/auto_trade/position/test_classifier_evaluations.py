from datetime import datetime, timezone
from pathlib import Path

import pytest

from auto_trade.position.evaluations import (
    PredicateState,
    build_producer_batch,
    replay_payload_json,
    replay_payload_value,
)
from auto_trade.position.models import ProposedGeometry, Situation


T0 = datetime(2026, 8, 9, 6, 0, tzinfo=timezone.utc)


def test_batch_projects_only_fired_and_preserves_three_states() -> None:
    batch = build_producer_batch(
        producer_id="hard",
        producer_version="hard.v1",
        observed_at=T0,
        input_payload={"mark": 100.0},
        rows=(
            ("kill", Situation.KILL_EXIT_REQUIRED, PredicateState.FIRED, "kill", ("kill:on",)),
            ("tp1", Situation.TP1_REACHED, PredicateState.NOT_FIRED, "below_boundary", ()),
            (
                "invalidation",
                Situation.STRUCTURAL_INVALIDATION,
                PredicateState.UNEVALUABLE,
                "missing_boundary",
                (),
            ),
        ),
    )
    assert [item.state for item in batch.evaluations] == [
        PredicateState.FIRED,
        PredicateState.NOT_FIRED,
        PredicateState.UNEVALUABLE,
    ]
    assert [item.situation for item in batch.facts] == [Situation.KILL_EXIT_REQUIRED]


def test_batch_rejects_duplicate_predicates() -> None:
    with pytest.raises(ValueError, match="duplicate predicate"):
        build_producer_batch(
            producer_id="hard",
            producer_version="hard.v1",
            observed_at=T0,
            input_payload={"mark": 100.0},
            rows=(
                ("kill", Situation.KILL_EXIT_REQUIRED, PredicateState.NOT_FIRED, "off", ()),
                ("kill", Situation.KILL_EXIT_REQUIRED, PredicateState.NOT_FIRED, "off", ()),
            ),
        )


def test_semantic_replay_codec_round_trips_typed_values_and_nonfinite_missingness() -> None:
    payload = {
        "geometry": ProposedGeometry(stop_price=99.0, add_band=(98.0, 101.0)),
        "situation": Situation.TREND_ALIVE,
        "observed_at": T0,
        "tuple": (1, "two"),
        "missing": float("nan"),
    }

    decoded = replay_payload_value(replay_payload_json(payload))

    assert decoded["geometry"] == payload["geometry"]
    assert decoded["situation"] is Situation.TREND_ALIVE
    assert decoded["observed_at"] == T0
    assert decoded["tuple"] == (1, "two")
    assert decoded["missing"] != decoded["missing"]


def test_semantic_replay_codec_rejects_non_allowlisted_types() -> None:
    forged = '{"$dataclass":"pathlib:Path","fields":{}}'

    with pytest.raises(ValueError, match="not allowlisted"):
        replay_payload_value(forged)


def test_manage_service_does_not_reconstruct_predicates_from_emitted_facts() -> None:
    """The live reducer must consume typed evaluators, never the migration projection adapter."""

    source = Path("00_auto_trade/src/auto_trade/position/service.py").read_text(encoding="utf-8")
    assert "build_fact_projection_batch" not in source
