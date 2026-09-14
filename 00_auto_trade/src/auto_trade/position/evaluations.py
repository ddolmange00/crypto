"""Canonical three-state predicate evaluations for management producers.

Classifiers must not collapse an unavailable input into a negative observation.  A producer
therefore emits one deterministic evaluation for every predicate it owns and projects ``FIRED``
evaluations into the existing :class:`SituationFact` lattice.  The input digest binds the trace to
the exact resolved inputs used by that producer; replay consumers never substitute current defaults.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
from functools import lru_cache
from pathlib import Path
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping, Optional, Sequence, Tuple

from auto_trade.position.lifecycle import LifecycleState
from auto_trade.position.models import (
    ManageMode,
    ProposedGeometry,
    Situation,
    SituationFact,
)


class PredicateState(str, Enum):
    FIRED = "fired"
    NOT_FIRED = "not_fired"
    UNEVALUABLE = "unevaluable"


def _text(value: str, name: str) -> str:
    result = str(value).strip()
    if not result:
        raise ValueError(f"{name} must be non-empty")
    return result


def _normalize(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        # ``dataclasses.asdict`` deep-copies values and fails on immutable MappingProxy fields used
        # by market-context facts.  Walk fields directly; normalization is read-only.
        return {
            field.name: _normalize(getattr(value, field.name)) for field in fields(value)
        }
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("evaluation datetimes must be timezone-aware")
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _normalize(item) for key, item in sorted(value.items(), key=lambda x: str(x[0]))}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_normalize(item) for item in value), key=lambda item: repr(item))
    if isinstance(value, float) and not math.isfinite(value):
        # Missing/non-finite market reads are valid UNEVALUABLE inputs.  JSON's NaN tokens are
        # non-standard and ``allow_nan=False`` correctly rejects them, so bind them through an
        # explicit canonical sentinel instead of letting an advisory trace break the manage tick.
        label = "nan" if math.isnan(value) else ("pos_inf" if value > 0 else "neg_inf")
        return {"__nonfinite_float__": label}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise ValueError(f"unsupported evaluation input type: {type(value).__name__}")


def evaluation_input_digest(payload: object) -> str:
    encoded = json.dumps(
        _normalize(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


_REPLAY_TYPE_PREFIXES = (
    "auto_trade.structure.",
    "auto_trade.position.",
    "auto_trade.market_data.",
    "auto_trade.setup.",
    "auto_trade.strategies.",
    # R1 (2026-09-14) 이전에 기록된 durable 행은 옛 패키지 이름을 담고 있다. 옛 경로는
    # ``auto_trade/<옛>/__init__.py`` shim 이 **같은 클래스 객체**로 되돌려주므로
    # 디코드 결과가 동일하다 — 허용 목록에서 빼면 과거 replay 가 전부 거절된다.
    "auto_trade.levels.",
    "auto_trade.manage.",
    "auto_trade.observe.",
    "auto_trade.scenario.",
    "auto_trade.strategy.",
)


def _manage_semantic_source_paths() -> Tuple[Path, ...]:
    package_root = Path(__file__).resolve().parents[1]
    source_paths = tuple(sorted((package_root / "position").glob("*.py"))) + tuple(
        package_root / relative
        for relative in (
            "structure/book.py",
            "structure/models.py",
            "structure/query.py",
            "execution/models.py",
            "market_data/event_window.py",
            "market_data/indicators.py",
            "market_data/market_context.py",
            "market_data/models.py",
            "market_data/risk_score.py",
            "market_data/robust_stats.py",
            "setup/edge.py",
            "setup/models.py",
            "research/learn/semantic_replay.py",
            "research/learn/attribution.py",
            "strategies/models.py",
            "strategies/pattern_primitives.py",
        )
    )
    return tuple(sorted(set(source_paths), key=lambda path: path.as_posix()))


def manage_semantic_source_identities() -> Tuple[str, ...]:
    """Expose the exact source cohort bound into semantic replay identity."""

    package_root = Path(__file__).resolve().parents[1]
    return tuple(
        source_path.relative_to(package_root).as_posix()
        for source_path in _manage_semantic_source_paths()
    )


@lru_cache(maxsize=1)
def manage_semantic_code_digest() -> str:
    """Digest the conservative source closure used by full management replay.

    This function is intentionally called by bootstrap/replay orchestration, never by the pure
    manage reducer.  Reading a superset is preferable to declaring parity after a transitive helper
    changed; a harmless change may refuse an old replay, but a meaningful change cannot pass as the
    old implementation.
    """

    digest = hashlib.sha256()
    package_root = Path(__file__).resolve().parents[1]
    for source_path in _manage_semantic_source_paths():
        if not source_path.is_file():
            raise RuntimeError(f"semantic replay source unavailable: {source_path}")
        identity = source_path.relative_to(package_root).as_posix()
        digest.update(identity.encode("utf-8"))
        digest.update(b"\0")
        digest.update(source_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


@lru_cache(maxsize=None)
def _replay_dataclass_shape(cls: type) -> Tuple[str, Tuple[str, ...]]:
    """``(identity, field names)`` for one dataclass TYPE — a class fact, cached per class.

    Pure performance: ``dataclasses.fields()`` rebuilds a tuple and the f-string rebuilds the
    identity on EVERY encoded instance, and this encoder walks every nested dataclass of every
    digested payload (``replay_payload_json`` runs many times per manage tick). Both values are
    functions of the CLASS, never of the instance, so caching them cannot change a digest.
    """
    return (f"{cls.__module__}:{cls.__qualname__}",
            tuple(field.name for field in fields(cls)))


def _replay_encode(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        identity, names = _replay_dataclass_shape(type(value))
        return {
            "$dataclass": identity,
            "fields": {
                name: _replay_encode(getattr(value, name))
                for name in names
            },
        }
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("replay datetimes must be timezone-aware")
        return {"$datetime": value.isoformat()}
    if isinstance(value, Enum):
        cls = type(value)
        return {
            "$enum": f"{cls.__module__}:{cls.__qualname__}",
            "value": _replay_encode(value.value),
        }
    if isinstance(value, Mapping):
        return {
            "$mapping": [
                [_replay_encode(key), _replay_encode(item)]
                for key, item in sorted(value.items(), key=lambda pair: repr(pair[0]))
            ]
        }
    if isinstance(value, tuple):
        return {"$tuple": [_replay_encode(item) for item in value]}
    if isinstance(value, list):
        return {"$list": [_replay_encode(item) for item in value]}
    if isinstance(value, frozenset):
        return {
            "$frozenset": [
                _replay_encode(item) for item in sorted(value, key=repr)
            ]
        }
    if isinstance(value, set):
        return {"$set": [_replay_encode(item) for item in sorted(value, key=repr)]}
    if isinstance(value, float) and not math.isfinite(value):
        label = "nan" if math.isnan(value) else ("pos_inf" if value > 0 else "neg_inf")
        return {"$nonfinite": label}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise ValueError(f"unsupported semantic replay value: {type(value).__name__}")


def replay_payload_json(value: object) -> str:
    """Canonical, tagged JSON for exact pure-function replay inputs."""

    return json.dumps(
        _replay_encode(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _resolve_replay_type(identity: str) -> type:
    module_name, separator, qualname = str(identity).partition(":")
    if not separator or not module_name.startswith(_REPLAY_TYPE_PREFIXES):
        raise ValueError("semantic replay type is not allowlisted")
    module = importlib.import_module(module_name)
    value: object = module
    for part in qualname.split("."):
        if not part or part == "<locals>":
            raise ValueError("semantic replay type must be module-level")
        value = getattr(value, part)
    if not isinstance(value, type):
        raise ValueError("semantic replay identity is not a type")
    return value


def _replay_decode(value: object) -> object:
    if isinstance(value, list):
        raise ValueError("untagged replay list is forbidden")
    if not isinstance(value, dict):
        return value
    if set(value) == {"$datetime"}:
        result = datetime.fromisoformat(str(value["$datetime"]))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError("decoded replay datetime must be timezone-aware")
        return result
    if set(value) == {"$nonfinite"}:
        return {"nan": math.nan, "pos_inf": math.inf, "neg_inf": -math.inf}[
            str(value["$nonfinite"])
        ]
    if set(value) == {"$tuple"}:
        return tuple(_replay_decode(item) for item in value["$tuple"])
    if set(value) == {"$list"}:
        return [_replay_decode(item) for item in value["$list"]]
    if set(value) == {"$set"}:
        return set(_replay_decode(item) for item in value["$set"])
    if set(value) == {"$frozenset"}:
        return frozenset(_replay_decode(item) for item in value["$frozenset"])
    if set(value) == {"$mapping"}:
        return {
            _replay_decode(pair[0]): _replay_decode(pair[1])
            for pair in value["$mapping"]
        }
    if set(value) == {"$enum", "value"}:
        cls = _resolve_replay_type(str(value["$enum"]))
        if not issubclass(cls, Enum):
            raise ValueError("decoded replay enum tag is not an Enum")
        return cls(_replay_decode(value["value"]))
    if set(value) == {"$dataclass", "fields"}:
        cls = _resolve_replay_type(str(value["$dataclass"]))
        if not is_dataclass(cls):
            raise ValueError("decoded replay dataclass tag is not a dataclass")
        raw_fields = value["fields"]
        if not isinstance(raw_fields, dict):
            raise ValueError("decoded replay dataclass fields must be an object")
        expected = {field.name for field in fields(cls)}
        if set(raw_fields) != expected:
            raise ValueError("decoded replay dataclass fields differ from current schema")
        return cls(**{name: _replay_decode(item) for name, item in raw_fields.items()})
    raise ValueError("unknown semantic replay tag")


def replay_payload_value(payload_json: str) -> object:
    """Decode only allowlisted auto_trade dataclasses/enums from canonical JSON."""

    payload = json.loads(str(payload_json))
    return _replay_decode(payload)


def compose_producer_facts(
    batches: Sequence["ProducerEvaluationBatchV1"],
) -> Tuple[SituationFact, ...]:
    """Project raw producer facts through the service's fallback-composition rule.

    ``manage.hard`` truthfully records ``NO_MATERIAL_CHANGE`` before the other producers run.  The
    service drops that fallback when any material fact fires.  Replay and journal closure must apply
    the same explicit composition rule instead of mutating the hard classifier's raw evaluation.
    """
    facts = tuple(
        fact
        for batch in batches
        if batch.producer_id != "manage.resolver"
        for fact in batch.facts
    )
    if any(fact.situation is not Situation.NO_MATERIAL_CHANGE for fact in facts):
        facts = tuple(
            fact for fact in facts if fact.situation is not Situation.NO_MATERIAL_CHANGE
        )
    return facts


@dataclass(frozen=True)
class PredicateEvaluationV1:
    producer_id: str
    producer_version: str
    predicate_id: str
    situation: Optional[Situation]
    state: PredicateState
    observed_at: datetime
    input_digest: str
    reason: str
    evidence_refs: Tuple[str, ...] = ()
    schema_version: int = 1

    def __post_init__(self) -> None:
        for name in ("producer_id", "producer_version", "predicate_id", "input_digest", "reason"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.situation is not None and not isinstance(self.situation, Situation):
            raise ValueError("situation must be Situation or None")
        if not isinstance(self.state, PredicateState):
            raise ValueError("state must be PredicateState")
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        refs = tuple(_text(value, "evidence_ref") for value in self.evidence_refs)
        if self.state is PredicateState.FIRED and not refs:
            raise ValueError("fired predicate requires evidence_refs")
        if self.state is not PredicateState.FIRED and refs:
            raise ValueError("non-fired predicate cannot carry firing evidence_refs")
        object.__setattr__(self, "evidence_refs", refs)
        if self.schema_version != 1:
            raise ValueError("unsupported predicate evaluation schema")


@dataclass(frozen=True)
class ProducerEvaluationBatchV1:
    producer_id: str
    producer_version: str
    input_digest: str
    evaluations: Tuple[PredicateEvaluationV1, ...]
    facts: Tuple[SituationFact, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        for name in ("producer_id", "producer_version", "input_digest"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not self.evaluations:
            raise ValueError("producer batch requires evaluations")
        predicate_ids = tuple(item.predicate_id for item in self.evaluations)
        if len(set(predicate_ids)) != len(predicate_ids):
            raise ValueError("duplicate predicate_id in producer batch")
        for item in self.evaluations:
            if (
                item.producer_id != self.producer_id
                or item.producer_version != self.producer_version
                or item.input_digest != self.input_digest
            ):
                raise ValueError("predicate evaluation is not bound to its producer batch")
        projected = tuple(
            SituationFact(
                situation=item.situation,
                observed_at=item.observed_at,
                evidence_refs=item.evidence_refs,
            )
            for item in self.evaluations
            if item.state is PredicateState.FIRED and item.situation is not None
        )
        if projected != self.facts:
            raise ValueError("producer facts differ from fired predicate projection")
        if self.schema_version != 1:
            raise ValueError("unsupported producer evaluation schema")


@dataclass(frozen=True)
class ResolverReplayInputsV1:
    """The exact resolver inputs of one tick, stored so a decision can be re-derived offline.

    ``manage_mode`` (schema 2, 11_replay A4-b) is part of the INPUTS because the manual-only scoring
    mode changes the executed action after the election (``priority.is_manual_only_suppressed``).
    Without it the v2 (resolver-projection) replay re-runs a suppressed tick as a lattice tick and
    reports a phantom DIVERGED for every scored decision. Legacy rows carry no key and rehydrate as
    ``LATTICE`` + ``schema_version=1``, which is exactly what they were.
    """

    degree_permits_alternate: bool
    risk_increase_conviction_permits: bool
    time_axis_hold_permitted: bool
    realized_reduce_soften_permitted: bool
    p1_full_exit_overrides_protection_debt: bool
    manual_kill_overrides_degraded: bool
    proposed_geometry: Optional[ProposedGeometry]
    lifecycle_before: Optional[LifecycleState]
    lifecycle_after: Optional[LifecycleState]
    manage_mode: ManageMode = ManageMode.LATTICE
    schema_version: int = 2

    def __post_init__(self) -> None:
        for name in (
            "degree_permits_alternate",
            "risk_increase_conviction_permits",
            "time_axis_hold_permitted",
            "realized_reduce_soften_permitted",
            "p1_full_exit_overrides_protection_debt",
            "manual_kill_overrides_degraded",
        ):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be boolean")
        if self.proposed_geometry is not None and not isinstance(
            self.proposed_geometry, ProposedGeometry
        ):
            raise ValueError("proposed_geometry must be ProposedGeometry or None")
        for name in ("lifecycle_before", "lifecycle_after"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, LifecycleState):
                raise ValueError(f"{name} must be LifecycleState or None")
        if not isinstance(self.manage_mode, ManageMode):
            raise ValueError("manage_mode must be a ManageMode")
        # 판 1 = ``manage_mode`` 이전(항상 LATTICE), 판 2 = 모드를 싣는 판. 옛 행을 다시 쓰지 않으므로
        # 두 판을 모두 받되, 판 1 행이 LATTICE 가 아니라고 주장하는 것은 손상이다.
        if self.schema_version not in (1, 2):
            raise ValueError("unsupported resolver replay input schema")
        if self.schema_version == 1 and self.manage_mode is not ManageMode.LATTICE:
            raise ValueError("schema 1 resolver inputs predate manage_mode (lattice only)")


def build_producer_batch(
    *,
    producer_id: str,
    producer_version: str,
    observed_at: datetime,
    input_payload: object,
    rows: Sequence[tuple[str, Optional[Situation], PredicateState, str, Tuple[str, ...]]],
) -> ProducerEvaluationBatchV1:
    digest = evaluation_input_digest(input_payload)
    evaluations = tuple(
        PredicateEvaluationV1(
            producer_id=producer_id,
            producer_version=producer_version,
            predicate_id=predicate_id,
            situation=situation,
            state=state,
            observed_at=observed_at,
            input_digest=digest,
            reason=reason,
            evidence_refs=evidence_refs,
        )
        for predicate_id, situation, state, reason, evidence_refs in rows
    )
    facts = tuple(
        SituationFact(item.situation, item.observed_at, item.evidence_refs)
        for item in evaluations
        if item.state is PredicateState.FIRED and item.situation is not None
    )
    return ProducerEvaluationBatchV1(
        producer_id=producer_id,
        producer_version=producer_version,
        input_digest=digest,
        evaluations=evaluations,
        facts=facts,
    )


def build_fact_projection_batch(
    *,
    producer_id: str,
    producer_version: str,
    observed_at: datetime,
    input_payload: object,
    predicates: Sequence[tuple[str, Situation, bool, str]],
    facts: Sequence[SituationFact],
) -> ProducerEvaluationBatchV1:
    """Bind an existing single-pass classifier result to explicit three-state predicates.

    ``bool`` is true only when that predicate's required inputs were unavailable; an evaluated
    false condition must pass false.  This adapter does not recompute classification logic.
    """
    by_situation = {fact.situation: fact for fact in facts}
    if len(by_situation) != len(tuple(facts)):
        raise ValueError("producer emitted duplicate situations")
    rows = []
    owned = {situation for _, situation, _, _ in predicates}
    if not set(by_situation).issubset(owned):
        raise ValueError("producer emitted an unowned situation")
    for predicate_id, situation, unavailable, unavailable_reason in predicates:
        fact = by_situation.get(situation)
        if fact is not None:
            rows.append(
                (
                    predicate_id,
                    situation,
                    PredicateState.FIRED,
                    "predicate_true",
                    fact.evidence_refs,
                )
            )
        elif unavailable:
            rows.append(
                (
                    predicate_id,
                    situation,
                    PredicateState.UNEVALUABLE,
                    unavailable_reason,
                    (),
                )
            )
        else:
            rows.append(
                (
                    predicate_id,
                    situation,
                    PredicateState.NOT_FIRED,
                    "predicate_false",
                    (),
                )
            )
    return build_producer_batch(
        producer_id=producer_id,
        producer_version=producer_version,
        observed_at=observed_at,
        input_payload=input_payload,
        rows=rows,
    )


__all__ = [
    "compose_producer_facts",
    "PredicateEvaluationV1",
    "PredicateState",
    "ProducerEvaluationBatchV1",
    "ResolverReplayInputsV1",
    "build_producer_batch",
    "build_fact_projection_batch",
    "evaluation_input_digest",
    "manage_semantic_code_digest",
    "replay_payload_json",
    "replay_payload_value",
]
