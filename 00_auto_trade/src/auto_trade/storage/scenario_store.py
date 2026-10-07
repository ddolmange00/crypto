"""Durable ScenarioStore — scenario persistence + leg-runtime CAS + TTL reaper.

Mirrors the ``effect_store`` durability discipline (``BEGIN IMMEDIATE`` write
transactions, ``rowcount == 1`` compare-and-swap, a TTL reaper) for the
scenario/watch mutation lane (I-3). Two tables:

  * ``scenarios``      — one row per materialized :class:`ScenarioCandidate`
    (frozen contract serialized verbatim + created_at/expires_at/status).

    NOTE on the ``expires_at`` COLUMN (2026-07-22). A scenario whose ``expires_at`` is ``None``
    does not die of old age — only invalidation kills it (see ``ScenarioCandidate.expires_at``).
    The column is NOT NULL and is used ONLY as a reap/active-filter INDEX ("after which instant may
    this row be swept"), so a no-expiry setup stores ``_NO_CLOCK_EXPIRY_SENTINEL`` there: far enough
    out that the clock never sweeps it, which is exactly the intended semantics. ``candidate_json``
    remains the single source of truth for the setup's own expiry — the column is derived from it,
    never consulted for a trading judgment.
  * ``scenario_legs``  — one row per leg, ``(scenario_id, leg_id)`` UNIQUE, carrying
    the serialized :class:`LegRuntime` and a ``revision`` column used for the
    monotonic +1 CAS (``reduce_leg`` advances the runtime revision by exactly one,
    entry/lifecycle.py:143). A concurrent frame that lost the CAS re-reads next tick
    (at-least-once safe) rather than forcing a second, divergent payload.

The reaper *deletes* expired rows (scenario + its legs). Deletion — not a status
flip — is what caps the otherwise unbounded ``seen_event_ids`` set carried inside
each leg runtime: once a scenario's TTL lapses its legs leave the table entirely.

Boundary (I-3b): this store persists and advances scenario/leg state only. It does
not call ``prepare``/06 risk/07 execution — emitting an ``EntryIntent`` is where the
watch tick stops (:mod:`auto_trade.app.loops.watch_loop`); the order lane is I-3c.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Tuple

from auto_trade.entry.idempotency import (
    build_entry_intent,
    expected_entry_intent_payload_digest,
)

from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    reduce_leg,
)
from auto_trade.entry.models import (
    EntryIntent,
    PlannedAddRef,
    PremiseSet,
    TriggerEvidence,
    ValidationCursor,
)
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.storage.visibility_clock import (
    CLOCK_TIEBREAK_TOLERANCE_SECONDS,
    attest_visibility_clock,
)

#: The sub-tick tie-break in the microsecond unit this store stamps in. Only the synthetic +1us
#: bump of ``app/ticks._monotonic_now`` may be absorbed; a larger gap is a real clock fault.
_CLOCK_TIEBREAK_TOLERANCE_US = CLOCK_TIEBREAK_TOLERANCE_SECONDS * 1e6
from auto_trade.setup.edge import CellKey
from auto_trade.setup.models import (
    EntryExecutionPreference,
    ExitPolicy,
    ExitStyle,
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    ManagementCharterSpec,
    PayoffPlan,
    ThesisKind,
    PriceBand,
    ScenarioCandidate,
    ScenarioHypothesis,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategies.models import Side

_LOG = logging.getLogger(__name__)


#: The seal-only invariant for ``scenario_leg_runtime_receipts_v1``, as ONE definition applied
#: to fresh and migrated databases alike (astra A7 S2). The receipt is permanent evidence: after
#: it exists, the ONLY legal UPDATE is its first visibility seal, and every other column —
#: including the U3 ``disposition_reason`` that carries the durable WHY — must be unchanged by
#: that statement. It is (re)created from here in ``_migrate_setup_columns`` rather than with
#: ``CREATE TRIGGER IF NOT EXISTS`` in the schema script, because that form silently keeps an
#: OLDER trigger on an existing database and would leave live DBs with a weaker invariant than
#: freshly created ones.
_LEG_RUNTIME_RECEIPT_SEAL_ONLY_SQL = """
CREATE TRIGGER leg_runtime_receipt_seal_only
BEFORE UPDATE ON scenario_leg_runtime_receipts_v1
WHEN OLD.visible_at_us IS NOT NULL OR NEW.visible_at_us IS NULL
    OR NEW.scenario_id IS NOT OLD.scenario_id OR NEW.leg_id IS NOT OLD.leg_id
    OR NEW.revision IS NOT OLD.revision OR NEW.runtime_json IS NOT OLD.runtime_json
    OR NEW.runtime_digest IS NOT OLD.runtime_digest OR NEW.written_at_us IS NOT OLD.written_at_us
    OR NEW.schema_version IS NOT OLD.schema_version
    OR NEW.disposition_reason IS NOT OLD.disposition_reason
BEGIN SELECT RAISE(ABORT, 'leg runtime receipt permits only its first seal'); END;
"""


STATUS_ACTIVE = "active"
INTENT_READY = "ready"
INTENT_CONSUMED = "consumed"
INTENT_QUARANTINED = "quarantined"


# ── frozen-contract codec (JSON, deterministic ordering for byte-stable round-trip) ──


# Reap-index sentinel for a setup that does NOT die of old age (``ScenarioCandidate.expires_at is
# None``). The ``scenarios.expires_at`` column is NOT NULL and is consulted ONLY by the
# active-filter / sweep queries, so "never swept by the clock" is expressed as an instant the clock
# does not reach. It is storage plumbing, NOT a trading horizon: no judgment path reads it, and the
# candidate's own ``expires_at`` (None) stays the source of truth.
_NO_CLOCK_EXPIRY_SENTINEL = datetime(9999, 12, 31, tzinfo=timezone.utc)


# ── Layer-0 dead-scenario reaper (state-based, complements the clock reaper) ──
#
# The clock reaper (``reap_expired``) sweeps rows whose ``expires_at <= now``. It CANNOT touch
# a no-clock-expiry setup: single_leg scenarios store ``_NO_CLOCK_EXPIRY_SENTINEL`` (year 9999),
# so ``expires_at`` is never ``<= now`` and the clock never sweeps them. Meanwhile a leg that has
# done its job — emitted its intent (``INTENT_EMITTED``), expired, or invalidated — freezes in a
# non-watchable state (the watcher NOOPs it forever, watcher.py:116) while the ``scenarios`` row
# stays ``status='active'`` indefinitely. Nothing deletes those rows, so they accumulate without
# bound (26k live-measured, all sentinel/active). This reaper is the STATE-based sweep they need.
#
# ``_WATCHABLE_LEG_STATE_VALUES`` — the leg states the WATCH lane still acts on (it can still arm a
# NEW entry from them). Deliberately EXCLUDES ``INTENT_EMITTED``: a leg past ARMED never re-arms, so
# an intent-emitted scenario is reapable ONCE its intent's fate is resolved (guarded separately by
# the READY-intent and open-position checks in ``reap_dead_scenarios``), not kept alive forever by
# a frozen leg state. Stored as string VALUES to compare directly against the serialized runtime.
_WATCHABLE_LEG_STATE_VALUES = frozenset(
    {LegState.WAITING.value, LegState.APPROACHING.value, LegState.ARMED.value}
)
# Resolved zero-exposure states that cannot produce a fill once no READY intent references the
# scenario. They must not block a fresh same-setup candidate until the maintenance reaper's grace
# elapses. CANCELLED/REJECTED are deliberately absent because the lifecycle still admits LATE_FILL
# from those states; pruning them requires effect-store proof this transaction does not own.
_REPLACEABLE_TERMINAL_LEG_STATES = frozenset(
    {
        LegState.RISK_DENIED,
        LegState.INVALIDATED,
        LegState.EXPIRED,
    }
)
# An ADD-role rung sits WAITING until the 08 manage lane fires it and is only reachable while the
# parent position is open (protected). A WAITING ADD on an otherwise-dead scenario must therefore
# NOT count as watchable, or a scenario whose entry legs are all terminal would never be reaped.
_ADD_ROLE_VALUE = LegRole.ADD.value
# Freshness backstop: never reap a scenario whose last leg activity is within this window. Its value
# outlives the 15-minute intent TTL (``entry/idempotency._INTENT_FRESHNESS``) with margin.
#
# ⚠️ SAFETY DEPENDS ON THE FILL REGIME, NOT ON THIS MAGNITUDE (§3-J latent coupling). Today a
# scenario's order fate resolves at most ~15 min after its INTENT_EMITTED activity because entry
# fills are SINGLE-SHOT SYNCHRONOUS shadow fills and a resume fill past the reservation window is
# forbidden (``app/entry_execution`` / ``effect_store`` "a late fill is forbidden") — so by the time
# grace lapses either a position exists (protected by A) or none ever will. The (A)+(C) checks are
# the real invariant; this grace is only a coarse backstop over that same window.
#
# ⚠️ FUTURE ADAPTER: ``_LATE_FILL_STATES`` / ``PROTECTIVE_RECONCILE_REQUIRED`` (entry/lifecycle.py)
# are unwired scaffolding for a real-venue RESTING-ORDER adapter. If such an adapter can fill a
# resting order MORE than ``grace`` after the intent's activity (its intent row reaped at 15 min, no
# position yet), a late fill could then open a position whose scenario this reaper already deleted →
# an unprotected stranded position. When that adapter lands, protect must key on non-terminal
# order/reservation liveness (not just a READY intent + this grace) — do NOT rely on enlarging grace.
_DEAD_SCENARIO_REAP_GRACE_SECONDS = 1800.0

#: How long a SUPERSEDED ``hypothesis_sets`` row is kept (``reap_hypothesis_sets``). The newest row
#: per symbol is never reaped at any age — it is the runtime's live episode state — so this bounds
#: HISTORY only, and history has exactly one consumer: the Desk's decision timeline
#: (``desk_data.market_decision_read_model``, 100 rows). The 30-day initial guess bounded this
#: journal in TIME while ignoring its PHYSICAL size: one row carries the whole hypothesis-set
#: payload (2.6~3.6MB measured), i.e. ~6.2GB/day of history that retention refused to trim. That
#: grew runtime.sqlite3 to 42.5GB and starved every other writer on the same file with
#: ``database is locked`` — manage/exit ticks timed out, marks went stale past the 90s bound, and
#: the kill latched on ``worker_critical:manage``. 2 days still covers the Desk's 100-row timeline
#: many times over at a fraction of the cost.  # measured 2026-09-20
_HYPOTHESIS_SET_RETENTION_SECONDS = 2.0 * 86400.0

#: Per-call delete cap, mirroring ``reap_dead_scenarios``: a first sweep over an already-large table
#: must not hold ``BEGIN IMMEDIATE`` long enough to starve a concurrent ``record_hypotheses``. A
#: backlog drains over the following ticks.
_HYPOTHESIS_SET_REAP_MAX_PER_TICK = 2000


def _band_payload(band: PriceBand) -> dict:
    return {"low": band.low, "high": band.high, "reference": band.reference}


def _band_from(payload: dict) -> PriceBand:
    return PriceBand(low=payload["low"], high=payload["high"], reference=payload["reference"])


def _trigger_payload(trigger: TriggerSpec) -> dict:
    return {
        "event": trigger.event,
        "confirmation": trigger.confirmation,
        "max_wait_seconds": trigger.max_wait_seconds,
        "timeframe": trigger.timeframe,
        "not_before": (
            None if trigger.not_before is None else trigger.not_before.isoformat()
        ),
    }


def _trigger_from(payload: dict) -> TriggerSpec:
    not_before = payload["not_before"]
    return TriggerSpec(
        event=payload["event"],
        confirmation=payload["confirmation"],
        max_wait_seconds=payload["max_wait_seconds"],
        timeframe=payload["timeframe"],
        not_before=None if not_before is None else datetime.fromisoformat(not_before),
    )


def _leg_payload(leg: LegSpec) -> dict:
    return {
        "leg_id": leg.leg_id,
        "role": leg.role.value,
        "anchor_id": leg.anchor_id,
        "band": _band_payload(leg.band),
        "trigger": _trigger_payload(leg.trigger),
        "allocation_frac": leg.allocation_frac,
        "on_fail": leg.on_fail,
        "execution_preference": leg.execution_preference.value,
    }


def _leg_from(payload: dict) -> LegSpec:
    return LegSpec(
        leg_id=payload["leg_id"],
        role=LegRole(payload["role"]),
        anchor_id=payload["anchor_id"],
        band=_band_from(payload["band"]),
        trigger=_trigger_from(payload["trigger"]),
        allocation_frac=payload["allocation_frac"],
        on_fail=payload["on_fail"],
        # 구 payload 에는 키가 없다 → 기본값(현행 taker 거동) — 저장된 시나리오는
        # 업그레이드를 가로질러 그대로 읽혀야 한다.
        execution_preference=EntryExecutionPreference(
            payload.get("execution_preference", EntryExecutionPreference.AGGRESSIVE_REQUIRED.value)
        ),
    )


def _invalidation_payload(invalidation: InvalidationSpec) -> dict:
    return {
        "anchor_id": invalidation.anchor_id,
        "boundary": invalidation.boundary,
        "observation_rule": invalidation.observation_rule,
        "noise_buffer": invalidation.noise_buffer,
    }


def _invalidation_from(payload: dict) -> InvalidationSpec:
    return InvalidationSpec(
        anchor_id=payload["anchor_id"],
        boundary=payload["boundary"],
        observation_rule=payload["observation_rule"],
        noise_buffer=payload["noise_buffer"],
    )


def _target_payload(target: TargetSpec) -> dict:
    return {
        "target_id": target.target_id,
        "anchor_id": target.anchor_id,
        "band": _band_payload(target.band),
        "exit_frac": target.exit_frac,
    }


def _target_from(payload: dict) -> TargetSpec:
    return TargetSpec(
        target_id=payload["target_id"],
        anchor_id=payload["anchor_id"],
        band=_band_from(payload["band"]),
        exit_frac=payload["exit_frac"],
    )


def _exit_policy_payload(policy) -> Optional[dict]:
    if policy is None:
        return None
    return {
        "thesis_kind": policy.thesis_kind.value,
        "style": policy.style.value,
        "runner_fraction": policy.runner_fraction,
        "structural_ceiling": (
            None
            if policy.structural_ceiling is None
            else _band_payload(policy.structural_ceiling)
        ),
        # The weapon's external event clock. It MUST survive the round trip: the manage lane reads
        # the REHYDRATED candidate, so a deadline dropped here would leave the enforcement a paper
        # tiger that only ever works in-process.
        "external_deadline_at": (
            None
            if policy.external_deadline_at is None
            else policy.external_deadline_at.isoformat()
        ),
    }


def _exit_policy_from(payload) -> Optional[ExitPolicy]:
    if payload is None:
        return None
    ceiling = payload.get("structural_ceiling")
    # 구 payload 에는 키가 없다 → None(외부 시계 없음, 기존 거동).
    deadline = payload.get("external_deadline_at")
    return ExitPolicy(
        thesis_kind=ThesisKind(payload["thesis_kind"]),
        style=ExitStyle(payload["style"]),
        runner_fraction=payload["runner_fraction"],
        structural_ceiling=None if ceiling is None else _band_from(ceiling),
        external_deadline_at=None if deadline is None else datetime.fromisoformat(deadline),
    )


def _payoff_payload(payoff: PayoffPlan) -> dict:
    return {
        "targets": [_target_payload(target) for target in payoff.targets],
        "runner_policy": payoff.runner_policy,
        "max_holding_seconds": payoff.max_holding_seconds,
        "exit_policy": _exit_policy_payload(payoff.exit_policy),
    }


def _payoff_from(payload: dict) -> PayoffPlan:
    return PayoffPlan(
        targets=tuple(_target_from(item) for item in payload["targets"]),
        runner_policy=payload["runner_policy"],
        max_holding_seconds=payload["max_holding_seconds"],
        # 구 payload 에는 키가 없다 → None(신호 정책 없음, 기존 거동).
        exit_policy=_exit_policy_from(payload.get("exit_policy")),
    )


def _allocation_payload(allocation: AllocationPlan) -> dict:
    return {
        "leg_fractions": {
            role.value: frac for role, frac in allocation.leg_fractions.items()
        },
        "add_reserve_frac": allocation.add_reserve_frac,
        "reason": allocation.reason,
    }


def _allocation_from(payload: dict) -> AllocationPlan:
    return AllocationPlan(
        leg_fractions={
            LegRole(role): frac for role, frac in payload["leg_fractions"].items()
        },
        add_reserve_frac=payload["add_reserve_frac"],
        reason=payload["reason"],
    )


def _thesis_payload(thesis: ThesisPlan) -> dict:
    return {
        "thesis_id": thesis.thesis_id,
        "claim": thesis.claim,
        "evidence_refs": list(thesis.evidence_refs),
        "disqualifiers": list(thesis.disqualifiers),
        "eligibility_conditions": list(thesis.eligibility_conditions),
        "geometry_refs": list(thesis.geometry_refs),
        "expected_path": thesis.expected_path,
        "invalidation_ref": thesis.invalidation_ref,
    }


def _thesis_from(payload: dict) -> ThesisPlan:
    return ThesisPlan(
        thesis_id=payload["thesis_id"],
        claim=payload["claim"],
        evidence_refs=tuple(payload["evidence_refs"]),
        disqualifiers=tuple(payload["disqualifiers"]),
        eligibility_conditions=tuple(payload["eligibility_conditions"]),
        geometry_refs=tuple(payload["geometry_refs"]),
        expected_path=payload["expected_path"],
        invalidation_ref=payload["invalidation_ref"],
    )


def _charter_spec_payload(spec: Optional[ManagementCharterSpec]) -> Optional[dict]:
    if spec is None:
        return None
    return {
        "thesis_kind": spec.thesis_kind.value,
        "exit_style": spec.exit_style.value,
        "kind_giveback_mult": spec.kind_giveback_mult,
        "add_units": spec.add_units,
        "add_size_ratios": list(spec.add_size_ratios),
        "thesis_timeframe": spec.thesis_timeframe,
        "thesis_atr": spec.thesis_atr,
        "atr_period": spec.atr_period,
        "birth_regime": spec.birth_regime,
        "max_holding_seconds": spec.max_holding_seconds,
        **({"second_entry": spec.second_entry} if spec.second_entry != "NONE" else {}),
        # Omit defaults so pre-S1' specs retain their byte-identical payload.
        **({"tp1_target": _target_payload(spec.tp1_target)} if spec.tp1_target is not None else {}),
        **({"breakeven_min_r": spec.breakeven_min_r} if spec.breakeven_min_r != 1.0 else {}),
        **({"runner_policy": spec.runner_policy} if spec.runner_policy != "structure_trail" else {}),
    }


def _charter_spec_from(payload) -> Optional[ManagementCharterSpec]:
    if payload is None:
        return None
    return ManagementCharterSpec(
        thesis_kind=ThesisKind(payload["thesis_kind"]),
        exit_style=ExitStyle(payload["exit_style"]),
        kind_giveback_mult=payload["kind_giveback_mult"],
        add_units=payload["add_units"],
        add_size_ratios=tuple(payload["add_size_ratios"]),
        thesis_timeframe=payload["thesis_timeframe"],
        thesis_atr=payload["thesis_atr"],
        atr_period=payload["atr_period"],
        birth_regime=payload["birth_regime"],
        max_holding_seconds=payload["max_holding_seconds"],
        second_entry=payload.get("second_entry", "NONE"),
        tp1_target=(_target_from(payload["tp1_target"]) if payload.get("tp1_target") is not None else None),
        breakeven_min_r=payload.get("breakeven_min_r", 1.0),
        runner_policy=payload.get("runner_policy", "structure_trail"),
    )


def _candidate_payload(candidate: ScenarioCandidate) -> dict:
    return {
        "scenario_id": candidate.scenario_id,
        "input_digest": candidate.input_digest,
        "strategy_id": candidate.strategy_id,
        "blueprint_id": candidate.blueprint_id,
        "blueprint_version": candidate.blueprint_version,
        "opinion_id": candidate.opinion_id,
        "frame_id": candidate.frame_id,
        "symbol": candidate.symbol,
        "side": candidate.side.value,
        "style": candidate.style,
        "created_at": candidate.created_at.isoformat(),
        "expires_at": (
            None if candidate.expires_at is None else candidate.expires_at.isoformat()
        ),
        "legs": [_leg_payload(leg) for leg in candidate.legs],
        "invalidation": _invalidation_payload(candidate.invalidation),
        "payoff": _payoff_payload(candidate.payoff),
        "allocation": _allocation_payload(candidate.allocation),
        "thesis_plan": _thesis_payload(candidate.thesis_plan),
        "market_overlays": list(candidate.market_overlays),
        "charter_spec": _charter_spec_payload(candidate.charter_spec),
        **({"second_entry": candidate.second_entry} if candidate.second_entry is not None else {}),
        **({"closed_setup_source_digest": candidate.closed_setup_source_digest}
           if candidate.closed_setup_source_digest is not None else {}),
        **({"closed_setup_at": candidate.closed_setup_at.isoformat()}
           if candidate.closed_setup_at is not None else {}),
    }


def serialize_candidate(candidate: ScenarioCandidate) -> str:
    """Serialize a candidate to a deterministic JSON string (byte-stable round-trip)."""
    return json.dumps(
        _candidate_payload(candidate), sort_keys=True, separators=(",", ":")
    )


# ── setup dedup (04-6 봉합, 2026-08-05 — codex 설계조사 전이 규칙) ────────────────────────
#: ``write_candidate`` 의 typed 결과. bool 이 아니라 문자열인 이유: "저장 안 됨"에 서로 다른
#: 세 가지 사실(동일 재생 no-op / 진행 보존 skip / 교체)이 있고, 계측·테스트가 구분해야 한다.
WRITE_INSERTED = "inserted"
WRITE_REPLAY_NOOP = "replay_noop"
WRITE_SUPERSEDED = "superseded_waiting"
WRITE_SKIPPED_PROGRESS = "skipped_progress"

#: 백필이 파싱하지 못한 손상 row 의 ``symbol`` 마커 — 실제 심볼과 절대 충돌하지 않아
#: setup 조회·재백필 어디에도 걸리지 않는다. reap 의 unreadable 보존 도리는 그대로 적용.
_UNREADABLE_SETUP_SENTINEL = "__unreadable__"

#: geometry_digest 포맷 버전 (sqlite ``PRAGMA user_version`` 로 스탬프). 지문에 들어가는
#: 필드 집합이 바뀌면 여기를 올린다 — 마이그레이션이 기존 전 row 의 digest 를 in-place
#: 재계산해(delete/insert 아님 — created_at·레그·대기창 전부 보존) 구 포맷 digest 와 신
#: 지문의 불일치가 "기하 드리프트"로 오판돼 업그레이드 직후 전 setup 이 한 번씩
#: SUPERSEDE·대기창 리셋되는 웨이브를 차단한다(grok 검수 S2, 2026-08-05).
#: v1=좌표-only(ea733d29) · v2=실행 의미 편입(3ac56cb5) · v3=프레임 파생 exit_policy
#: 필드 제거(69965f58) · v4=집행 성격(execution_preference) 편입(maker 슬라이스 D).
_GEOMETRY_DIGEST_VERSION = 4


def geometry_digest_from_payload(payload: dict) -> str:
    """후보의 BOUND 기하 + 실행 의미 지문 — setup 안에서 "같은 트레이드인가"의 판정 키.

    materializer 의 bound_geometry(scenario_id 편입분)와 같은 좌표 집합(side·전 레그
    밴드/배분·무효화 boundary·전 타깃 밴드/비율)을 canonical JSON 으로 접는다. scenario_id
    자체는 blueprint digest(프레임 가변 입력)를 물려받아 프레임마다 달라지므로, 프레임 무관
    "기하 동일성"은 이 지문이 소유한다.

    좌표 외에 **실행 의미 정체성**도 편입한다(codex 검수 S2, 2026-08-05 — 좌표만 보면
    트리거/정책이 달라진 후보가 false NOOP 로 버려진다):

    * 레그별 trigger ``event``+``confirmation`` — 05 evaluator 레지스트리의 선택 키 그 자체
      (`entry/trigger.py` registry key). 같은 밴드라도 발화 술어가 다르면 다른 트레이드다.
    * ``invalidation.observation_rule`` — 무효화 관측 술어(close_below vs touch 등).
    * ``payoff.runner_policy`` + ``exit_policy`` 중 **무기 선언분만**(thesis_kind·
      runner_fraction) — 08 관리가 소비하는 청산 정책 정체성.
    * ``style`` — 무기 manifest 의 스타일 축(weapon 상수 — 리스크 사이징 style_base_r).

    **의도적 제외**(넣으면 프레임 가변으로 dedup 자체가 무력화되는 좌표): ``not_before``/
    ``max_wait_seconds``/``expires_at``/``max_holding_seconds``/``external_deadline_at``
    (시간 좌표 — 대기창 재시작 정책은 "created_at 미갱신"이 소유), ``noise_buffer``(ATR
    계열 프레임 가변 허용치), thesis ``evidence_refs``/``disqualifiers``(프레임 증거 가변),
    **``exit_policy.style``·``structural_ceiling``**(grok 검수 S1, 2026-08-05 — materializer
    가 birth-frame 맥락(VOL_SHOCK overlay·HTF 정렬)에서 파생하므로 지문에 넣으면 swing/day
    setup 이 쇼크 경계마다 SUPERSEDE 폭주·대기창 리셋; ceiling 은 targets[0].band 복제라
    정보 0), ``charter_spec``/``leg.on_fail``/``add_reserve_frac``(안정성 미검증 — 과소
    편입은 false NOOP=보수적 고정, 과잉 편입은 dedup 파괴라 비대칭적으로 안전한 쪽).
    이 제외 목록은 v4 geometry 지문의 역사적 계약이다. 실행 선언의 변경은 별도의
    ``semantic_digest_from_payload``가 비교하며 geometry 컬럼/버전은 그대로 유지한다.
    """
    exit_policy = payload["payoff"].get("exit_policy")
    doc = {
        "side": payload["side"],
        "style": payload.get("style"),
        "legs": [
            {
                "role": leg["role"],
                "band": leg["band"],
                "allocation_frac": leg["allocation_frac"],
                "trigger_event": leg["trigger"]["event"],
                "trigger_confirmation": leg["trigger"]["confirmation"],
                "trigger_timeframe": leg["trigger"].get("timeframe"),
                # 슬라이스 D: 집행 성격은 무기 상수(프레임 불변) — maker/taker 선언이
                # 달라지면 같은 좌표라도 다른 트레이드다(실행 의미 축).
                "execution_preference": leg.get("execution_preference"),
            }
            for leg in payload["legs"]
        ],
        "invalidation_boundary": payload["invalidation"]["boundary"],
        "invalidation_rule": payload["invalidation"].get("observation_rule"),
        "targets": [
            {"band": target["band"], "exit_frac": target["exit_frac"]}
            for target in payload["payoff"]["targets"]
        ],
        "runner_policy": payload["payoff"].get("runner_policy"),
        "exit_policy": (
            None
            if exit_policy is None
            else {
                # 무기 선언분만 — style/structural_ceiling 은 birth-frame 파생이라 제외
                # (docstring 의 grok S1 절).
                "thesis_kind": exit_policy.get("thesis_kind"),
                "runner_fraction": exit_policy.get("runner_fraction"),
            }
        ),
    }
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def semantic_digest_from_payload(payload: dict) -> str:
    """Fingerprint declared execution premises, independently of the v4 geometry.

    Thesis condition labels are contract keys (including not-yet-evaluable labels),
    not prose or observed truth values. Their order/duplicates do not change the
    declared set. Blueprint identity/version, leg failure policy and allocation
    declarations must also survive a same-geometry rescan.

    Claim/path wording, frame/evidence/anchor IDs, overlays, clocks/durations, ATR
    noise and birth-derived exit/charter context retain their original-row semantics.
    Changing those policies requires a blueprint version change, not hashing every
    observation. This is a dedup key, NOT an intent/approval revision token.

    Derive both sides from candidate_json inside the write transaction: no stored
    column, migration or restart backfill can drift from this contract.
    """
    thesis = payload["thesis_plan"]
    doc = {
        "schema": 1,
        "blueprint_id": payload["blueprint_id"],
        "blueprint_version": payload["blueprint_version"],
        "disqualifiers": sorted(set(thesis["disqualifiers"])),
        "eligibility_conditions": sorted(set(thesis["eligibility_conditions"])),
        "leg_failure_policies": [
            {"role": leg["role"], "on_fail": leg["on_fail"]}
            for leg in payload["legs"]
        ],
        "leg_fractions": payload["allocation"]["leg_fractions"],
        "add_reserve_frac": payload["allocation"]["add_reserve_frac"],
        **({"second_entry": payload["second_entry"]} if payload.get("second_entry") is not None else {}),
    }
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def deserialize_candidate(encoded: str) -> ScenarioCandidate:
    payload = json.loads(encoded)
    return ScenarioCandidate(
        scenario_id=payload["scenario_id"],
        input_digest=payload["input_digest"],
        strategy_id=payload["strategy_id"],
        blueprint_id=payload["blueprint_id"],
        blueprint_version=payload["blueprint_version"],
        opinion_id=payload["opinion_id"],
        frame_id=payload["frame_id"],
        symbol=payload["symbol"],
        side=Side(payload["side"]),
        style=payload["style"],
        created_at=datetime.fromisoformat(payload["created_at"]),
        expires_at=(
            None
            if payload.get("expires_at") is None
            else datetime.fromisoformat(payload["expires_at"])
        ),
        legs=tuple(_leg_from(item) for item in payload["legs"]),
        invalidation=_invalidation_from(payload["invalidation"]),
        payoff=_payoff_from(payload["payoff"]),
        allocation=_allocation_from(payload["allocation"]),
        thesis_plan=_thesis_from(payload["thesis_plan"]),
        # ``.get`` (not ``[]``): rows written before the field existed are legitimately absent,
        # and an already-persisted scenario must stay readable across the upgrade. Those rows
        # decode to the empty tuple — indistinguishable from "no overlay was active", which is
        # the honest reading, since the pre-upgrade gate DEFERRED every overlay-active frame:
        # a stored pre-upgrade scenario provably had no gating overlay on.
        market_overlays=tuple(payload.get("market_overlays", ())),
        # ``.get`` for the same reason as ``market_overlays``: a scenario row written before the
        # charter existed is legitimately absent and must stay readable. Absent -> no charter, which
        # is exactly the legacy state (no threshold depends on it).
        charter_spec=_charter_spec_from(payload.get("charter_spec")),
        second_entry=payload.get("second_entry"),
        closed_setup_source_digest=payload.get("closed_setup_source_digest"),
        closed_setup_at=(None if payload.get("closed_setup_at") is None
                         else datetime.fromisoformat(payload["closed_setup_at"])),
    )


def serialize_runtime(runtime: LegRuntime) -> str:
    """Serialize a leg runtime; ``seen_event_ids`` is sorted so re-serialize is stable."""
    payload = {
        "scenario_id": runtime.scenario_id,
        "leg_id": runtime.leg_id,
        "state": runtime.state.value,
        "revision": runtime.revision,
        "last_occurred_at": runtime.last_occurred_at.isoformat(),
        "seen_event_ids": sorted(runtime.seen_event_ids),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def deserialize_runtime(encoded: str) -> LegRuntime:
    payload = json.loads(encoded)
    return LegRuntime(
        scenario_id=payload["scenario_id"],
        leg_id=payload["leg_id"],
        state=LegState(payload["state"]),
        revision=payload["revision"],
        last_occurred_at=datetime.fromisoformat(payload["last_occurred_at"]),
        seen_event_ids=frozenset(payload["seen_event_ids"]),
    )


def serialize_validation(validation: ValidationCursor) -> str:
    """Encode an explicit validation proof; this store does not evaluate market history."""
    if not isinstance(validation, ValidationCursor):
        raise ValueError("validation must be a ValidationCursor")
    return json.dumps({
        "contract_digest": validation.contract_digest,
        "timeframe": validation.timeframe,
        "evaluated_through": validation.evaluated_through.isoformat(),
        "available_at": validation.available_at.isoformat(),
    }, sort_keys=True, separators=(",", ":"))


def deserialize_validation(encoded: Optional[str]) -> Optional[ValidationCursor]:
    """NULL/corrupt proof means unknown, without discarding its leg or READY intent."""
    if encoded is None:
        return None
    try:
        payload = json.loads(encoded)
        return ValidationCursor(
            contract_digest=payload["contract_digest"],
            timeframe=payload["timeframe"],
            evaluated_through=datetime.fromisoformat(payload["evaluated_through"]),
            available_at=datetime.fromisoformat(payload["available_at"]),
        )
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        _LOG.warning("scenario_store: unreadable validation cursor; history unknown (%s)", error)
        return None


def _leg_validation_matches(
    connection: sqlite3.Connection, scenario_id: str, leg_id: str,
    validation: ValidationCursor, *, expected_revision: int,
    expected_validation: Optional[ValidationCursor],
) -> bool:
    """Read/compare under the caller's BEGIN IMMEDIATE lock, including corrupt-as-unknown."""
    row = connection.execute(
        "SELECT revision, validation_json FROM scenario_legs WHERE scenario_id = ? AND leg_id = ?",
        (scenario_id, leg_id),
    ).fetchone()
    if row is None or row["revision"] != expected_revision:
        return False
    current = deserialize_validation(row["validation_json"])
    if current != expected_validation:
        return False
    if current is not None:
        if validation.available_at < current.available_at:
            raise ValueError("validation available_at must not retreat")
        if (validation.contract_digest, validation.timeframe) == (current.contract_digest, current.timeframe):
            if validation.evaluated_through < current.evaluated_through:
                raise ValueError("validation evaluated_through must not retreat for the same contract/timeframe")
    return True


# ── EntryIntent codec (durable intent outbox — byte-stable round-trip) ──


def _cell_key_payload(cell_key: CellKey) -> dict:
    return {
        "strategy_id": cell_key.strategy_id,
        "regime": cell_key.regime,
        "side": cell_key.side.value,
        "style": cell_key.style,
    }


def _cell_key_from(payload: dict) -> CellKey:
    return CellKey(
        strategy_id=payload["strategy_id"],
        regime=payload["regime"],
        side=Side(payload["side"]),
        style=payload["style"],
    )


def _trigger_evidence_payload(evidence: TriggerEvidence) -> dict:
    return {
        "frame_id": evidence.frame_id,
        "observed_at": evidence.observed_at.isoformat(),
        "evidence_refs": list(evidence.evidence_refs),
        "facts": dict(evidence.facts),
        "confirmed_beyond_band": evidence.confirmed_beyond_band,
    }


def _trigger_evidence_from(payload: dict) -> TriggerEvidence:
    return TriggerEvidence(
        frame_id=payload["frame_id"],
        observed_at=datetime.fromisoformat(payload["observed_at"]),
        evidence_refs=tuple(payload["evidence_refs"]),
        facts=payload["facts"],
        # 구 저장 intent 에는 키가 없다 → 보수적 inside-band 기본값. durable outbox 는
        # 업그레이드를 가로질러 읽혀야 하고, 없던 사실을 넓은 쪽으로 추정하지 않는다.
        confirmed_beyond_band=payload.get("confirmed_beyond_band", False),
    )


def _intent_payload(intent: EntryIntent) -> dict:
    premise = _premise_payload(intent.premise)
    return {
        "intent_id": intent.intent_id,
        "payload_digest": intent.payload_digest,
        "decision_id": intent.decision_id,
        "scenario_id": intent.scenario_id,
        "scenario_digest": intent.scenario_digest,
        "thesis_id": intent.thesis_id,
        "strategy_id": intent.strategy_id,
        "blueprint_id": intent.blueprint_id,
        "blueprint_version": intent.blueprint_version,
        "scenario_frame_id": intent.scenario_frame_id,
        "frame_id": intent.frame_id,
        "symbol": intent.symbol,
        "side": intent.side.value,
        "style": intent.style,
        "cell_key": _cell_key_payload(intent.cell_key),
        "leg_id": intent.leg_id,
        "leg_role": intent.leg_role.value,
        "entry_band": _band_payload(intent.entry_band),
        "trigger_evidence": _trigger_evidence_payload(intent.trigger_evidence),
        "allocation_frac": intent.allocation_frac,
        "reservation_group_id": intent.reservation_group_id,
        "invalidation": _invalidation_payload(intent.invalidation),
        "payoff": _payoff_payload(intent.payoff),
        "created_at": intent.created_at.isoformat(),
        "expires_at": intent.expires_at.isoformat(),
        "execution_preference": intent.execution_preference.value,
        # U3 premise binding, emitted ONLY when present (safety REFUTE S2-5, 2026-09-13).
        # ``serialize_intent`` output is compared BYTE-FOR-BYTE against stored rows in three
        # places (``_entry_evidence_pair``, the archived-payload equality and the outbox conflict
        # check), so unconditionally adding ``"premise": null`` would make every PRE-U3 stored
        # intent fail its own re-derivation after the upgrade — a permanent rollback for that
        # intent id. Omitting the key keeps a premise-less intent byte-identical to what it was.
        **({"premise": premise} if premise is not None else {}),
        **({"planned_add": {
            "band": _band_payload(intent.planned_add.band),
            "allocation_frac": intent.planned_add.allocation_frac,
            "policy": intent.planned_add.policy,
        }} if intent.planned_add is not None else {}),
    }


def _premise_payload(premise: Optional[PremiseSet]) -> Optional[dict]:
    if premise is None:
        return None
    return {
        "birth_digest": premise.birth_digest,
        "persistent_digest": premise.persistent_digest,
        "trigger_digest": premise.trigger_digest,
        "validated_through": premise.validated_through.isoformat(),
        "semantic_revision": premise.semantic_revision,
        "primary_regime": premise.primary_regime,
        "gating_overlays": sorted(premise.gating_overlays),
        "confirmed_beyond_band_claim": premise.confirmed_beyond_band_claim,
        "validation_contract": premise.validation_contract,
    }


def _premise_from(payload: Optional[dict]) -> Optional[PremiseSet]:
    if payload is None:
        return None
    return PremiseSet(
        birth_digest=payload["birth_digest"],
        persistent_digest=payload["persistent_digest"],
        trigger_digest=payload["trigger_digest"],
        validated_through=datetime.fromisoformat(payload["validated_through"]),
        semantic_revision=payload["semantic_revision"],
        primary_regime=payload["primary_regime"],
        gating_overlays=frozenset(payload["gating_overlays"]),
        confirmed_beyond_band_claim=bool(payload.get("confirmed_beyond_band_claim", False)),
        validation_contract=payload.get("validation_contract"),
    )


def serialize_intent(intent: EntryIntent) -> str:
    """Serialize an EntryIntent to deterministic JSON (byte-stable round-trip)."""
    return json.dumps(_intent_payload(intent), sort_keys=True, separators=(",", ":"))


def deserialize_intent(encoded: str) -> EntryIntent:
    payload = json.loads(encoded)
    return EntryIntent(
        intent_id=payload["intent_id"],
        payload_digest=payload["payload_digest"],
        decision_id=payload["decision_id"],
        scenario_id=payload["scenario_id"],
        scenario_digest=payload["scenario_digest"],
        thesis_id=payload["thesis_id"],
        strategy_id=payload["strategy_id"],
        blueprint_id=payload["blueprint_id"],
        blueprint_version=payload["blueprint_version"],
        scenario_frame_id=payload["scenario_frame_id"],
        frame_id=payload["frame_id"],
        symbol=payload["symbol"],
        side=Side(payload["side"]),
        style=payload["style"],
        cell_key=_cell_key_from(payload["cell_key"]),
        leg_id=payload["leg_id"],
        leg_role=LegRole(payload["leg_role"]),
        entry_band=_band_from(payload["entry_band"]),
        trigger_evidence=_trigger_evidence_from(payload["trigger_evidence"]),
        allocation_frac=payload["allocation_frac"],
        reservation_group_id=payload["reservation_group_id"],
        invalidation=_invalidation_from(payload["invalidation"]),
        payoff=_payoff_from(payload["payoff"]),
        created_at=datetime.fromisoformat(payload["created_at"]),
        expires_at=datetime.fromisoformat(payload["expires_at"]),
        # 구 저장 intent 에는 키가 없다 → 기본값(현행 taker 거동) — durable outbox 는
        # 업그레이드를 가로질러 그대로 읽혀야 한다.
        execution_preference=EntryExecutionPreference(
            payload.get(
                "execution_preference",
                EntryExecutionPreference.AGGRESSIVE_REQUIRED.value,
            )
        ),
        # 구 저장 intent 에는 키가 없다 → premise 없음 → 진입 레인은 그 행에 대해 U3 이전과
        # 동일하게 동작한다(업그레이드 경계가 살아 있는 intent 를 은퇴시키지 않는다).
        premise=_premise_from(payload.get("premise")),
        planned_add=(None if payload.get("planned_add") is None else PlannedAddRef(
            band=_band_from(payload["planned_add"]["band"]),
            allocation_frac=payload["planned_add"]["allocation_frac"],
            policy=payload["planned_add"]["policy"],
        )),
    )


# ── read-model rows ──


@dataclass(frozen=True)
class StoredLeg:
    leg_id: str
    runtime: LegRuntime
    revision: int
    validation: Optional[ValidationCursor] = None


@dataclass(frozen=True)
class StoredScenario:
    candidate: ScenarioCandidate
    legs: Tuple[StoredLeg, ...]


@dataclass(frozen=True)
class EntryPremiseContext:
    """The CURRENT durable declaration an intent's premise is re-checked against (U3).

    One primary-key read per lookup, the same shape as :meth:`read_charter_spec`. Every field
    is ``Optional`` because "absent" is a legitimate answer the entry lane reads as UNOBSERVED
    (never as a breach) — see ``entry/premise`` for why absence must not cancel an intent.
    """

    candidate: Optional[ScenarioCandidate]
    leg: Optional[LegSpec]
    validation_contract_digest: Optional[str]
    #: Whether the validation contract was actually OBSERVABLE. ``False`` = the row exists but
    #: could not be read (malformed JSON / decode failure), which is a fact about our storage and
    #: NOT evidence that the strategy changed its question (astra A7 S2). ``True`` with a ``None``
    #: digest = the leg genuinely carries no closed-bar proof.
    validation_observed: bool = True
    #: Why the contract could not be observed, for the log. ``None`` when it was.
    validation_unobserved_reason: Optional[str] = None
    #: The validation cursor's KNOWLEDGE clock — when that proof became available to us, never
    #: bar time (``entry/models.ValidationCursor``: "Availability is a knowledge clock"). The
    #: digest alone is not PIT: a writer may CAS a new contract whose ``available_at`` is in the
    #: decision's future, and judging the trigger axis against it cancels an entry on knowledge
    #: the lane could not have had (astra A7b S0). ``None`` = no cursor to bound.
    validation_available_at: Optional[datetime] = None


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


_EVIDENCE_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _evidence_time_us(value: datetime, name: str) -> int:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a timezone-aware datetime")
    _require_aware(value, name)
    delta = value.astimezone(timezone.utc) - _EVIDENCE_EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


@dataclass(frozen=True)
class ScenarioLegRuntimeReceiptV1:
    """The original physical write of one runtime revision; not a market receipt."""

    scenario_id: str
    leg_id: str
    revision: int
    runtime: LegRuntime
    runtime_json: str
    runtime_digest: str
    written_at: datetime
    visible_at: Optional[datetime]
    schema_version: int = 1


class LegRuntimeReceiptUnavailable(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"leg runtime receipt unavailable: {reason}")


def _leg_runtime_receipt(row: Mapping[str, object]) -> ScenarioLegRuntimeReceiptV1:
    """Validate stored original bytes, including pending rows during seal recovery."""
    runtime = deserialize_runtime(row["runtime_json"])
    if (type(row["schema_version"]) is not int or row["schema_version"] != 1
            or type(row["revision"]) is not int or type(runtime.revision) is not int
            or (runtime.scenario_id, runtime.leg_id, runtime.revision) != (
                row["scenario_id"], row["leg_id"], row["revision"])
            or serialize_runtime(runtime) != row["runtime_json"]
            or hashlib.sha256(row["runtime_json"].encode("utf-8")).hexdigest() != row["runtime_digest"]):
        raise ValueError("leg runtime receipt identity or raw digest differs")
    written, visible = row["written_at_us"], row["visible_at_us"]
    if (type(written) is not int
            or written < _evidence_time_us(runtime.last_occurred_at, "runtime.last_occurred_at")
            or (visible is not None and (type(visible) is not int or visible < written))):
        raise ValueError("leg runtime receipt physical clocks differ")
    return ScenarioLegRuntimeReceiptV1(
        scenario_id=runtime.scenario_id, leg_id=runtime.leg_id, revision=runtime.revision,
        runtime=runtime, runtime_json=row["runtime_json"], runtime_digest=row["runtime_digest"],
        written_at=_EVIDENCE_EPOCH + timedelta(microseconds=written),
        visible_at=None if visible is None else _EVIDENCE_EPOCH + timedelta(microseconds=visible),
    )


def read_leg_runtime_receipt(
    connection: sqlite3.Connection, scenario_id: str, leg_id: str, *, as_of: datetime,
) -> ScenarioLegRuntimeReceiptV1:
    """Verify the exact current leg in the caller's transaction, without any writes.

    A single join reads runtime + receipt together. A newer/unsealed current head
    cannot fall back to an older historical revision. No BEGIN/COMMIT, row-factory
    change, migration, clock observation or legacy backfill belongs to this read.
    SQLite/IO errors propagate; unavailable source evidence has an explicit reason.
    """
    _evidence_time_us(as_of, "as_of")
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' "
        "AND name IN ('scenario_legs','scenario_leg_runtime_receipts_v1')")}
    if len(tables) != 2:
        raise LegRuntimeReceiptUnavailable("legacy_schema")
    cursor = connection.execute("""SELECT l.runtime_json AS current_runtime_json,
        l.revision AS current_revision, r.* FROM scenario_legs l
        LEFT JOIN scenario_leg_runtime_receipts_v1 r ON r.scenario_id=l.scenario_id
            AND r.leg_id=l.leg_id AND r.revision=l.revision
        WHERE l.scenario_id=? AND l.leg_id=?""", (scenario_id, leg_id))
    row = cursor.fetchone()
    if row is None:
        raise LegRuntimeReceiptUnavailable("missing_leg")
    values = dict(zip((item[0] for item in cursor.description), row))
    if values["revision"] is None:
        raise LegRuntimeReceiptUnavailable("missing_receipt")
    try:
        receipt = _leg_runtime_receipt(values)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise LegRuntimeReceiptUnavailable("invalid_receipt") from exc
    if (receipt.scenario_id != scenario_id or receipt.leg_id != leg_id
            or receipt.revision != values["current_revision"]
            or receipt.runtime_json != values["current_runtime_json"]):
        raise LegRuntimeReceiptUnavailable("current_runtime_mismatch")
    if receipt.visible_at is None:
        raise LegRuntimeReceiptUnavailable("unsealed")
    if receipt.written_at > as_of or receipt.visible_at > as_of:
        raise LegRuntimeReceiptUnavailable("future")
    return receipt


def _entry_evidence_pair(candidate_json: str, intent_json: str) -> tuple[ScenarioCandidate, EntryIntent]:
    """Validate carried source identity using the existing intent producer contract.

    candidate.input_digest is an upstream input identity, NOT a hash of candidate_json.
    Preserve that raw JSON separately; never substitute the lossy geometry dedup digest.
    """
    candidate = deserialize_candidate(candidate_json)
    intent = deserialize_intent(intent_json)
    if expected_entry_intent_payload_digest(intent) != intent.payload_digest:
        raise ValueError("entry evidence payload digest conflict")
    leg = next((item for item in candidate.legs if item.leg_id == intent.leg_id), None)
    if leg is None:
        raise ValueError("entry evidence candidate/intent leg identity mismatch")
    expected = build_entry_intent(
        candidate, leg, intent.trigger_evidence,
        decision_id=intent.decision_id, cell_key=intent.cell_key,
        # CARRIED, like ``trigger_evidence`` / ``cell_key`` above: all three are point-in-time
        # OBSERVATIONS the watcher made on the trigger frame, and that frame is long gone by the
        # time this row is validated — none of them can be re-derived from the candidate. The
        # identity this check owns is "the candidate and the intent describe the same leg of the
        # same setup"; the premise's own integrity is owned by the re-check that consumes it
        # (``entry/premise``), which compares it against the CURRENT declaration and observation.
        premise=intent.premise,
    )
    if serialize_intent(expected) != intent_json:
        raise ValueError("entry evidence candidate/intent payload digest conflict")
    if intent.created_at < candidate.created_at:
        raise ValueError("entry evidence intent precedes candidate creation")
    return candidate, intent


def _entry_evidence_record(row: Mapping[str, object]) -> dict[str, object]:
    """Validate a source snapshot, including unsealed rows used by seal recovery."""
    try:
        result = dict(row)
        if type(result["schema_version"]) is not int or result["schema_version"] != 1:
            raise ValueError("unsupported entry evidence schema_version")
        candidate, intent = _entry_evidence_pair(result["candidate_json"], result["intent_json"])
        for key, expected in (
            ("intent_id", intent.intent_id), ("decision_id", intent.decision_id),
            ("scenario_id", candidate.scenario_id),
            ("intent_payload_digest", intent.payload_digest),
            ("scenario_digest", candidate.input_digest),
        ):
            if result[key] != expected:
                raise ValueError(f"entry evidence {key} mismatch")
        recorded = result["recorded_at_us"]
        if type(recorded) is not int:
            raise ValueError("entry evidence recorded_at_us must be INTEGER")
        _EVIDENCE_EPOCH + timedelta(microseconds=recorded)
        source_time = max(
            _evidence_time_us(candidate.created_at, "candidate.created_at"),
            _evidence_time_us(intent.created_at, "intent.created_at"),
            _evidence_time_us(intent.trigger_evidence.observed_at, "trigger.observed_at"),
        )
        if recorded < source_time:
            raise ValueError("entry evidence recorded clock precedes source timestamps")
        visible = result["visible_at_us"]
        if visible is not None:
            if type(visible) is not int:
                raise ValueError("entry evidence visible_at_us must be INTEGER")
            _EVIDENCE_EPOCH + timedelta(microseconds=visible)
            if visible < recorded:
                raise ValueError("entry evidence visible clock precedes recorded clock")
        return result
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid entry evidence: {exc}") from exc


def validate_entry_evidence(
    row: Mapping[str, object], *, as_of: datetime,
) -> dict[str, object]:
    """Return a validated schema-v1 row, or raise ValueError explaining invisibility.

    Neither carried source time nor pre-commit recorded_at grants historical visibility.
    Only the subsequent one-time seal does. This validates stored contracts, not the
    truth of market facts or cryptographic integrity of every candidate JSON field.
    """
    cutoff = _evidence_time_us(as_of, "as_of")
    result = _entry_evidence_record(row)
    if result["visible_at_us"] is None:
        raise ValueError("entry evidence is unsealed")
    if result["visible_at_us"] > cutoff:
        raise ValueError("entry evidence is not yet visible at as_of")
    return result


def read_entry_evidence(
    path: str | Path, intent_id: str, *, as_of: datetime,
) -> Optional[dict[str, object]]:
    """Read without constructing a store, migrations, seal recovery, or legacy backfill.

    None means absent OR unverifiable. Projections needing that distinction should query
    the raw row read-only and call validate_entry_evidence; never silently verify fallback.
    Database/IO failures propagate; a missing database or legacy table simply has no record.
    """
    _evidence_time_us(as_of, "as_of")
    source = Path(path)
    if not source.is_file():
        return None
    connection = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entry_evidence'"
        ).fetchone() is None:
            return None
        row = connection.execute(
            "SELECT * FROM entry_evidence WHERE intent_id = ?", (intent_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            return validate_entry_evidence(row, as_of=as_of)
        except ValueError:
            return None
    finally:
        connection.close()


def _declaration_candidate(encoded: str) -> tuple[ScenarioCandidate, dict]:
    """Decode a carried declaration without rewriting its original JSON bytes."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("entry declaration duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"entry declaration nonfinite JSON constant: {value}")

    payload = json.loads(encoded, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if type(payload["blueprint_version"]) is not int:
        raise ValueError("entry declaration blueprint_version must be INTEGER")
    candidate = deserialize_candidate(encoded)
    for key in ("scenario_id", "strategy_id", "symbol", "blueprint_id"):
        if payload[key] != getattr(candidate, key):
            raise ValueError(f"entry declaration {key} is not normalized")
    return candidate, payload


def _entry_declaration_record(row: Mapping[str, object]) -> dict[str, object]:
    """Validate the immutable first withdrawal, including an unfinished seal.

    Raw SHA256 binds the complete carried JSON; the two existing digests prove the
    narrower same-geometry/different-declaration relation. No legacy row is rehashed
    or given a withdrawal merely by reading it.
    """
    try:
        result = dict(row)
        if type(result["schema_version"]) is not int or result["schema_version"] != 1:
            raise ValueError("unsupported entry declaration schema_version")
        if type(result["geometry_version"]) is not int or result["geometry_version"] != 4:
            raise ValueError("unsupported entry declaration geometry_version")
        originals = []
        for prefix in ("original", "proposed"):
            raw = result[f"{prefix}_candidate_json"]
            candidate, payload = _declaration_candidate(raw)
            for suffix, expected in (
                ("candidate_sha256", hashlib.sha256(raw.encode("utf-8")).hexdigest()),
                ("semantic_digest", semantic_digest_from_payload(payload)),
                ("geometry_digest", geometry_digest_from_payload(payload)),
            ):
                if result[f"{prefix}_{suffix}"] != expected:
                    raise ValueError(f"entry declaration {prefix}_{suffix} mismatch")
            originals.append(candidate)
        original, proposed = originals
        if result["scenario_id"] != original.scenario_id:
            raise ValueError("entry declaration original scenario_id mismatch")
        if result["proposed_scenario_id"] != proposed.scenario_id:
            raise ValueError("entry declaration proposed scenario_id mismatch")
        if original.scenario_id == proposed.scenario_id:
            raise ValueError("entry declaration must preserve distinct candidate identities")
        if (original.symbol, original.strategy_id, original.side) != (
            proposed.symbol, proposed.strategy_id, proposed.side
        ):
            raise ValueError("entry declaration owner mismatch")
        if result["original_geometry_digest"] != result["proposed_geometry_digest"]:
            raise ValueError("entry declaration geometry mismatch")
        if result["original_semantic_digest"] == result["proposed_semantic_digest"]:
            raise ValueError("entry declaration semantics did not change")
        if proposed.created_at < original.created_at:
            raise ValueError("entry declaration proposal precedes original")
        if (original.blueprint_id == proposed.blueprint_id
                and proposed.blueprint_version < original.blueprint_version):
            raise ValueError("entry declaration blueprint version regressed")
        recorded = result["recorded_at_us"]
        if type(recorded) is not int:
            raise ValueError("entry declaration recorded_at_us must be INTEGER")
        _EVIDENCE_EPOCH + timedelta(microseconds=recorded)
        if recorded < max(
            _evidence_time_us(original.created_at, "original.created_at"),
            _evidence_time_us(proposed.created_at, "proposed.created_at"),
        ):
            raise ValueError("entry declaration recorded clock precedes source timestamps")
        visible = result["visible_at_us"]
        if visible is not None:
            if type(visible) is not int:
                raise ValueError("entry declaration visible_at_us must be INTEGER")
            _EVIDENCE_EPOCH + timedelta(microseconds=visible)
            if visible < recorded:
                raise ValueError("entry declaration visible clock precedes recorded clock")
        return result
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid entry declaration: {exc}") from exc


class EntryDeclarationInvalid(ValueError):
    """An explicit declaration record cannot be trusted; it grants no new permission."""


def entry_declaration_denial(
    connection: sqlite3.Connection, scenario_id: str, *, decision_as_of: datetime,
) -> str | None:
    """Current ENTRY execution guard on the caller's transaction, not a PIT query.

    A future/unsealed withdrawal requires reevaluation; it must not disappear behind
    a historical cutoff. Missing legacy/standalone tables carry no explicit withdrawal.
    Callers own the write fence and restrict this guard to ENTRY, excluding ADD and
    reconciliation of already accepted maker fills. Corruption is never permission.
    """
    cutoff = _evidence_time_us(decision_as_of, "decision_as_of")
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    try:
        if cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entry_declaration_withdrawals'"
        ).fetchone() is None:
            return None
        try:
            row = cursor.execute(
                "SELECT * FROM entry_declaration_withdrawals WHERE scenario_id = ?", (scenario_id,),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such column" in str(exc):
                raise EntryDeclarationInvalid("invalid entry declaration table schema") from exc
            raise
        if row is None:
            return None
        try:
            record = _entry_declaration_record(row)
        except ValueError as exc:
            raise EntryDeclarationInvalid(str(exc)) from exc
        if record["scenario_id"] != scenario_id:
            raise EntryDeclarationInvalid("entry declaration requested identity mismatch")
        if record["visible_at_us"] is None:
            return "entry_declaration_unsealed"
        if cutoff < record["recorded_at_us"] or cutoff < record["visible_at_us"]:
            return "entry_declaration_clock_stale"
        return "intent_semantic_stale"
    finally:
        cursor.close()


class LegRevisionMismatch(ValueError):
    """CAS 무결성 위반 — per-row 격리로 삼키지 않고 read 전체를 죽이는 유일한 read 오류.

    손상 payload(파싱 불가)는 "그 row 만 못 읽는" 국소 결함이라 active_scenarios 가 건너뛰지만,
    revision 칼럼과 runtime 의 불일치는 CAS 계약 자체가 깨졌다는 신호다 — 이 위에서 계속
    거래하면 stuck leg 위에 mutation 이 쌓인다. fail-loud 유지(기존 tripwire 계약)."""


def _stored_leg_from_row(
    leg_id: str, runtime_json: str, revision: int, validation_json: Optional[str] = None,
) -> StoredLeg:
    """Build a StoredLeg, asserting the revision column agrees with the serialized runtime.

    The ``revision`` column and ``runtime.revision`` are written together under one CAS, so
    a mismatch means the row was corrupted or partially written out-of-band. Raising on read
    surfaces that break early instead of returning a leg whose stale column would jam every
    future CAS (a silently stuck leg).
    """
    runtime = deserialize_runtime(runtime_json)
    if runtime.revision != revision:
        raise LegRevisionMismatch(
            f"leg revision mismatch: column={revision} runtime={runtime.revision} "
            f"(scenario={runtime.scenario_id} leg={leg_id})"
        )
    return StoredLeg(
        leg_id=leg_id, runtime=runtime, revision=revision,
        validation=deserialize_validation(validation_json),
    )


def _hypothesis_set_digest(hypotheses: Tuple[ScenarioHypothesis, ...]) -> str:
    return hashlib.sha256(json.dumps(sorted((item.hypothesis_id, item.digest) for item in hypotheses),
                                    separators=(",", ":")).encode()).hexdigest()


def _stored_set_revision_matches(prior: sqlite3.Row, expected: str) -> bool:
    """Content CAS: the writer's ``previous`` must equal the LATEST row's content — not its stored string.

    ``set_digest`` is stored as computed by the schema of the code that WROTE the row. A later
    schema change to ``ScenarioHypothesis.digest`` (U6 added believed fields: status / dwell /
    evidence ledger / ...) makes every stored digest stale: the reader reconstructs the same row,
    re-digests it under the new schema, and the string no longer matches — so the CAS refused every
    write for every symbol holding a non-empty set, forever (실사고 2026-09-13 10:45~ BNBUSDT:
    30 conflicts per boot, hypotheses frozen while the other four symbols only escaped because an
    EMPTY set digests the same under any schema). The stored string is still compared first (fast
    path); when it differs, the latest row is re-digested under the CURRENT schema — exactly what
    the writer's ``previous`` went through — and only a writer whose ``previous`` matches neither
    is stale. The first write after a schema bump re-stores the row under the new digest.
    """
    if prior["set_digest"] == expected:
        return True
    try:
        # strict: re-digesting a newer writer's row WITHOUT its unknown state could match and
        # license overwriting it, so this caller keeps A3's loud downgrade fault while general
        # reads degrade to a warning (astra A4 item 4).
        latest = tuple(ScenarioHypothesis.from_payload(item, strict=True)
                       for item in json.loads(prior["payload_json"]))
    except TypeError as exc:
        # A row written by a NEWER schema (unknown fields) cannot be re-digested here — a schema
        # downgrade is a deployment fault, not a CAS conflict; say so instead of a bare TypeError.
        raise ValueError("hypothesis set row was written by a newer schema") from exc
    return _hypothesis_set_digest(latest) == expected


def hypothesis_set_history(
    connection: sqlite3.Connection, *, symbol: str, as_of: datetime, limit: int = 100,
) -> list[dict]:
    """Read existing sealed sets without constructing a writer or migrating the DB."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("hypothesis history limit must be in [1,1000]")
    cutoff = _evidence_time_us(as_of, "as_of")
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    try:
        if cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hypothesis_sets'").fetchone() is None:
            return []
        rows = cursor.execute("""SELECT * FROM hypothesis_sets WHERE symbol=?
            AND as_of_us<=? AND written_at_us<=? AND visible_at_us<=? ORDER BY seq DESC LIMIT ?""",
            (symbol, cutoff, cutoff, cutoff, limit)).fetchall()
        return [{"set_digest": row["set_digest"], "as_of_us": row["as_of_us"],
                 "available_at_us": row["visible_at_us"],
                 "hypotheses": json.loads(row["payload_json"])} for row in rows]
    finally:
        cursor.close()


class SqliteScenarioStore:
    """Durable scenario/leg state with monotonic +1 revision CAS and a TTL reaper."""

    def __init__(
        self, path: str | Path, *, knowledge_clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._path = str(path)
        self._knowledge_clock = knowledge_clock if knowledge_clock is not None else lambda: datetime.now(timezone.utc)
        self._pool = SqliteConnectionPool(self._path, timeout=10, name="scenario_store")
        self._initialize()
        self._seal_campaign_archives()
        self._seal_leg_runtime_receipts()

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

    def _record_leg_runtime_receipt(
        self, connection: sqlite3.Connection, runtime: LegRuntime, *,
        written_at: Optional[datetime] = None, disposition_reason: Optional[str] = None,
    ) -> Tuple[Optional[int], Optional[int]]:
        """Append only after the original runtime INSERT/CAS wins, in that same TX.

        Returns the physical clock this write actually observed, or ``None`` when the exact
        same revision bytes are already recorded: an identical replay is a no-op that samples
        no clock and rewrites nothing, and only a DIFFERENT payload under the same identity is
        a conflict. That is the shape the sibling ``scenario_candidate_receipts_v1`` write uses
        (``write_candidate``); the BEFORE INSERT trigger stays as the raw-SQL fence behind it.

        The stored ``written_at_us`` floors that observation at the event it records, so a
        receipt is never dated before its own runtime event (``_leg_runtime_receipt`` enforces
        that invariant on read), while the visibility fence keeps seeing only the physical
        clock — the event floor never becomes the clock.
        """
        if not connection.in_transaction:
            raise RuntimeError("leg runtime receipt requires its source write transaction")
        encoded = serialize_runtime(runtime)
        # consumer: none yet — the intended consumer is the U1 terminal-rung resume gate in the
        # campaign ADD-origin lane, which must refuse to resume a terminal rung (and preserve its
        # origin) when this receipt is legacy/missing/unsealed (01_flow_V3/04_scenario/plan.md
        # "2026-09-11 DX03": "U1 reader는 이 경우 terminal rung 재개를 거부하고 origin을 보존한다",
        # ownership split "W가 source/tests, B가 U1 소비자를 소유한다"). Until that lane reads it
        # through ``read_leg_runtime_receipt``, this table is producer-only by design — do not wire
        # a substitute consumer, which would fix the reader's contract to the wrong call site.
        prior = connection.execute(
            "SELECT runtime_json FROM scenario_leg_runtime_receipts_v1 "
            "WHERE scenario_id=? AND leg_id=? AND revision=?",
            (runtime.scenario_id, runtime.leg_id, runtime.revision)).fetchone()
        if prior is not None:
            if prior["runtime_json"] != encoded:
                raise ValueError("leg runtime receipt immutable identity conflict")
            return None, None  # exact replay: no new clock observation, no rewrite
        actual = self._knowledge_clock() if written_at is None else written_at
        observed = _evidence_time_us(actual, "knowledge_clock")
        written = max(observed, _evidence_time_us(runtime.last_occurred_at, "runtime.last_occurred_at"))
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        attest_visibility_clock(connection, "scenario_leg_runtime", observed / 1e6)  # RAW
        connection.execute("""INSERT INTO scenario_leg_runtime_receipts_v1
            (scenario_id,leg_id,revision,runtime_json,runtime_digest,written_at_us,visible_at_us,
             schema_version,disposition_reason)
            VALUES (?,?,?,?,?,?,NULL,1,?)""",
            (runtime.scenario_id, runtime.leg_id, runtime.revision, encoded, digest, written,
             None if disposition_reason is None else str(disposition_reason)[:256]))
        # (stored stamp, raw observation). The caller records its own evidence alongside this
        # receipt, so it needs the SAME floored stamp — returning the raw observation made
        # ``apply_leg_event`` refuse its own write for predating the event it had just floored past
        # (astra REFUTE residual, 2026-09-13) — and the raw one for its physical fence.
        return written, observed

    def _seal_leg_runtime_receipts(self) -> None:
        """Publish committed pending revisions at actual recovery time, never reconstruct them."""
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute("SELECT * FROM scenario_leg_runtime_receipts_v1 "
                                      "WHERE visible_at_us IS NULL").fetchall()
            if not rows:
                connection.execute("COMMIT")
                return  # A sealed retry observes no clock and changes no row.
            for row in rows:
                _leg_runtime_receipt(row)  # stored bytes must still parse before they become visible
            visible = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, "scenario_leg_runtime", visible / 1e6)
            # A receipt whose event floor is still ahead of the actual clock becomes visible at
            # that floor — the same MAX(written_at, ?) seal the candidate archive uses — so the
            # fence above records the physical observation and the row never predates its event.
            connection.execute("UPDATE scenario_leg_runtime_receipts_v1 "
                               "SET visible_at_us=MAX(written_at_us,?) WHERE visible_at_us IS NULL",
                               (visible,))
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _seal_leg_runtime_receipts_soft(self) -> None:
        try:
            self._seal_leg_runtime_receipts()
        except Exception:
            try:
                _LOG.warning("leg runtime source CAS committed; receipt seal remains pending", exc_info=True)
            except Exception:
                pass  # A logger failure cannot misreport a durable CAS result.

    def _seal_campaign_archives(self) -> None:
        """Recovery fence for candidate receipts and pruned campaign lifecycles."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for table, scope in (("scenario_candidate_receipts_v1", "scenario_candidates"),
                                 ("campaign_episode_archives_v1", "campaign_episodes")):
                if (connection.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is None
                        or connection.execute(f"SELECT 1 FROM {table} WHERE visible_at IS NULL LIMIT 1").fetchone() is None):
                    continue
                actual = self._knowledge_clock()
                _require_aware(actual, "campaign source clock")
                attest_visibility_clock(connection, scope, actual.timestamp())
                connection.execute(f"UPDATE {table} SET visible_at=MAX(written_at,?) WHERE visible_at IS NULL",
                                   (actual.timestamp(),))

    def _seal_campaign_archives_soft(self) -> None:
        try:
            self._seal_campaign_archives()
        except Exception:
            _LOG.warning("campaign source COMMIT may have succeeded; receipt/archive seal remains pending", exc_info=True)

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS scenarios (
                    scenario_id TEXT PRIMARY KEY,
                    candidate_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenario_legs (
                    scenario_id TEXT NOT NULL,
                    leg_id TEXT NOT NULL,
                    runtime_json TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    validation_json TEXT,
                    UNIQUE (scenario_id, leg_id),
                    FOREIGN KEY (scenario_id) REFERENCES scenarios(scenario_id)
                );
                -- Runtime history survives source pruning. Legacy rows are not backfilled.
                CREATE TABLE IF NOT EXISTS scenario_leg_runtime_receipts_v1 (
                    scenario_id TEXT NOT NULL, leg_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK(typeof(revision)='integer' AND revision>=0),
                    runtime_json TEXT NOT NULL, runtime_digest TEXT NOT NULL,
                    written_at_us INTEGER NOT NULL CHECK(typeof(written_at_us)='integer'),
                    visible_at_us INTEGER CHECK(visible_at_us IS NULL OR
                        (typeof(visible_at_us)='integer' AND visible_at_us>=written_at_us)),
                    schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version=1),
                    -- U3: WHY this revision happened, when the writer knows it (today: the
                    -- premise axis that cancelled an intent — ``premise_invalidated:<axis>:<detail>``).
                    -- NULL on every other transition and on every pre-U3 row. Additive and
                    -- nullable on purpose: the receipt's IDENTITY stays ``runtime_json``, so a
                    -- replay of the same revision is still the exact no-op it was.
                    disposition_reason TEXT,
                    PRIMARY KEY (scenario_id,leg_id,revision)
                );
                CREATE INDEX IF NOT EXISTS idx_leg_runtime_receipts_pending
                    ON scenario_leg_runtime_receipts_v1(visible_at_us) WHERE visible_at_us IS NULL;
                CREATE TRIGGER IF NOT EXISTS leg_runtime_receipt_no_replace
                BEFORE INSERT ON scenario_leg_runtime_receipts_v1
                WHEN EXISTS(SELECT 1 FROM scenario_leg_runtime_receipts_v1
                    WHERE scenario_id=NEW.scenario_id AND leg_id=NEW.leg_id AND revision=NEW.revision)
                BEGIN SELECT RAISE(ABORT, 'leg runtime receipt immutable identity'); END;
                CREATE TRIGGER IF NOT EXISTS leg_runtime_receipt_no_delete
                BEFORE DELETE ON scenario_leg_runtime_receipts_v1
                BEGIN SELECT RAISE(ABORT, 'leg runtime receipts are permanent'); END;
                CREATE TABLE IF NOT EXISTS intents (
                    intent_id TEXT PRIMARY KEY,
                    intent_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    -- S07 (R4 §2-c): the joint allocation THIS candidate was admitted under, and
                    -- the R that solve granted it. Written in the SAME transaction as the leg CAS,
                    -- so a landed CAS means the size ceiling is durable too; read back by the entry
                    -- lane to bound 06's sizing. NULL = admitted with no allocation context.
                    allocation_version TEXT,
                    distribution_digest TEXT,
                    allocated_r REAL,
                    -- U3: the last instant every premise axis was RE-VERIFIED against live
                    -- sources (never the publication time). Deliberately not inside
                    -- ``intent_json``: that payload is digest-compared by the entry evidence
                    -- pair and must stay byte-stable for the life of the intent.
                    premise_validated_through TEXT
                );
                -- Independent retention: no foreign key/cascade to the reapable source tables.
                CREATE TABLE IF NOT EXISTS entry_evidence (
                    intent_id TEXT PRIMARY KEY NOT NULL,
                    decision_id TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    intent_payload_digest TEXT NOT NULL,
                    scenario_digest TEXT NOT NULL,
                    candidate_json TEXT NOT NULL,
                    intent_json TEXT NOT NULL,
                    recorded_at_us INTEGER NOT NULL CHECK(typeof(recorded_at_us) = 'integer'),
                    visible_at_us INTEGER CHECK(visible_at_us IS NULL OR
                        (typeof(visible_at_us) = 'integer' AND visible_at_us >= recorded_at_us)),
                    schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version = 1)
                );
                CREATE TRIGGER IF NOT EXISTS entry_evidence_no_replace
                BEFORE INSERT ON entry_evidence
                WHEN EXISTS(SELECT 1 FROM entry_evidence WHERE intent_id = NEW.intent_id)
                BEGIN SELECT RAISE(ABORT, 'entry evidence immutable identity'); END;
                CREATE TRIGGER IF NOT EXISTS entry_evidence_no_delete
                BEFORE DELETE ON entry_evidence
                BEGIN SELECT RAISE(ABORT, 'entry evidence is permanent'); END;
                CREATE TRIGGER IF NOT EXISTS entry_evidence_seal_only
                BEFORE UPDATE ON entry_evidence
                WHEN OLD.visible_at_us IS NOT NULL OR NEW.visible_at_us IS NULL
                    OR NEW.intent_id IS NOT OLD.intent_id
                    OR NEW.decision_id IS NOT OLD.decision_id
                    OR NEW.scenario_id IS NOT OLD.scenario_id
                    OR NEW.intent_payload_digest IS NOT OLD.intent_payload_digest
                    OR NEW.scenario_digest IS NOT OLD.scenario_digest
                    OR NEW.candidate_json IS NOT OLD.candidate_json
                    OR NEW.intent_json IS NOT OLD.intent_json
                    OR NEW.recorded_at_us IS NOT OLD.recorded_at_us
                    OR NEW.schema_version IS NOT OLD.schema_version
                BEGIN SELECT RAISE(ABORT, 'entry evidence permits only its first seal'); END;
                -- One irreversible withdrawal per immutable episode. Reaping source rows
                -- cannot erase it; an A -> B -> A proposal cannot restore ENTRY authority.
                CREATE TABLE IF NOT EXISTS entry_declaration_withdrawals (
                    scenario_id TEXT PRIMARY KEY NOT NULL,
                    proposed_scenario_id TEXT NOT NULL,
                    original_candidate_json TEXT NOT NULL,
                    proposed_candidate_json TEXT NOT NULL,
                    original_candidate_sha256 TEXT NOT NULL,
                    proposed_candidate_sha256 TEXT NOT NULL,
                    original_semantic_digest TEXT NOT NULL,
                    proposed_semantic_digest TEXT NOT NULL,
                    original_geometry_digest TEXT NOT NULL,
                    proposed_geometry_digest TEXT NOT NULL,
                    recorded_at_us INTEGER NOT NULL CHECK(typeof(recorded_at_us) = 'integer'),
                    visible_at_us INTEGER CHECK(visible_at_us IS NULL OR
                        (typeof(visible_at_us) = 'integer' AND visible_at_us >= recorded_at_us)),
                    schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version = 1),
                    geometry_version INTEGER NOT NULL DEFAULT 4 CHECK(geometry_version = 4)
                );
                CREATE TRIGGER IF NOT EXISTS entry_declaration_no_replace
                BEFORE INSERT ON entry_declaration_withdrawals
                WHEN EXISTS(SELECT 1 FROM entry_declaration_withdrawals WHERE scenario_id = NEW.scenario_id)
                BEGIN SELECT RAISE(ABORT, 'entry declaration immutable identity'); END;
                CREATE TRIGGER IF NOT EXISTS entry_declaration_no_delete
                BEFORE DELETE ON entry_declaration_withdrawals
                BEGIN SELECT RAISE(ABORT, 'entry declaration is permanent'); END;
                CREATE TRIGGER IF NOT EXISTS entry_declaration_seal_only
                BEFORE UPDATE ON entry_declaration_withdrawals
                WHEN OLD.visible_at_us IS NOT NULL OR NEW.visible_at_us IS NULL
                    OR NEW.scenario_id IS NOT OLD.scenario_id
                    OR NEW.proposed_scenario_id IS NOT OLD.proposed_scenario_id
                    OR NEW.original_candidate_json IS NOT OLD.original_candidate_json
                    OR NEW.proposed_candidate_json IS NOT OLD.proposed_candidate_json
                    OR NEW.original_candidate_sha256 IS NOT OLD.original_candidate_sha256
                    OR NEW.proposed_candidate_sha256 IS NOT OLD.proposed_candidate_sha256
                    OR NEW.original_semantic_digest IS NOT OLD.original_semantic_digest
                    OR NEW.proposed_semantic_digest IS NOT OLD.proposed_semantic_digest
                    OR NEW.original_geometry_digest IS NOT OLD.original_geometry_digest
                    OR NEW.proposed_geometry_digest IS NOT OLD.proposed_geometry_digest
                    OR NEW.recorded_at_us IS NOT OLD.recorded_at_us
                    OR NEW.schema_version IS NOT OLD.schema_version
                    OR NEW.geometry_version IS NOT OLD.geometry_version
                BEGIN SELECT RAISE(ABORT, 'entry declaration permits only its first seal'); END;
                -- Reap-path index: ``reap_expired`` filters ``WHERE expires_at <= now`` every
                -- watch tick. Without this, that filter is a full table scan; with the unbounded
                -- accumulation of no-clock-expiry (sentinel) scenarios the scan grew large enough
                -- to hold the write lock past ``timeout`` and starve concurrent ``write_candidate``.
                CREATE INDEX IF NOT EXISTS idx_scenarios_expires_at
                    ON scenarios(expires_at);
                -- L2 (2026-08-17): ``runtime_json.state`` is the one leg field every operator
                -- projection filters on (desk_data._active_plans_from_store: waiting/approaching/
                -- armed), and it lived only inside the blob — so that read parsed every leg row,
                -- terminal ones included, and the terminal set grows without bound between reaps.
                -- Additive expression index (idempotent DDL, no row rewrite): the filter becomes
                -- an index lookup.
                --
                -- The ``iif(json_valid(...))`` wrapper is NOT decoration. Measured on this
                -- interpreter (sqlite 3.49.1): a bare ``json_extract`` over a table holding ONE
                -- malformed blob raises "malformed JSON" — which would abort CREATE INDEX and
                -- therefore this store's construction, i.e. one corrupt leg row would stop the bot
                -- from booting. Wrapped, a corrupt row indexes as NULL (excluded), exactly matching
                -- the per-row isolation the projection already promises. Readers MUST use this same
                -- expression (same reason + so the index is usable).
                -- Requires expression indexes (SQLite >= 3.9), JSON1 (>= 3.38), iif() (>= 3.32).
                CREATE INDEX IF NOT EXISTS idx_scenario_legs_state
                    ON scenario_legs(
                        json_extract(iif(json_valid(runtime_json), runtime_json, '{}'),'$.state')
                    );
                """
            )
            self._migrate_setup_columns(connection)
            connection.execute("""CREATE TABLE IF NOT EXISTS scenario_candidate_receipts_v1 (
                scenario_id TEXT PRIMARY KEY, candidate_json TEXT NOT NULL,
                written_at REAL NOT NULL, visible_at REAL)""")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_candidate_receipts_unsealed "
                               "ON scenario_candidate_receipts_v1(visible_at) WHERE visible_at IS NULL")
            connection.execute("""CREATE TABLE IF NOT EXISTS hypothesis_sets (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                as_of_us INTEGER NOT NULL,
                set_digest TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                written_at_us INTEGER NOT NULL,
                visible_at_us INTEGER
            )""")
            connection.execute("""CREATE INDEX IF NOT EXISTS idx_hypothesis_sets_symbol
                ON hypothesis_sets(symbol, seq DESC)""")
            pending = [row[0] for row in connection.execute(
                "SELECT scenario_id FROM entry_declaration_withdrawals WHERE visible_at_us IS NULL"
            ).fetchall()]
        for scenario_id in pending:
            self._seal_entry_declaration_soft(scenario_id)
        self._seal_hypotheses()

    def _seal_hypotheses(self) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM hypothesis_sets WHERE visible_at_us IS NULL LIMIT 1").fetchone() is None:
                return
            seal = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, "hypothesis_sets", seal / 1e6)
            connection.execute("""UPDATE hypothesis_sets
                SET visible_at_us=MAX(?,written_at_us,as_of_us) WHERE visible_at_us IS NULL""", (seal,))

    def read_hypotheses(self, symbol: str, *, as_of: datetime) -> Tuple[ScenarioHypothesis, ...]:
        with self._connect() as connection:
            payloads = hypothesis_set_history(connection, symbol=symbol, as_of=as_of, limit=1)
        return tuple(ScenarioHypothesis.from_payload(item) for item in payloads[0]["hypotheses"]) if payloads else ()

    def record_hypotheses(
        self, symbol: str, hypotheses: Tuple[ScenarioHypothesis, ...], *, as_of: datetime,
        previous: Tuple[ScenarioHypothesis, ...] = (),
    ) -> bool:
        """CAS the whole normalized set, preserving episode clocks and terminal states."""
        if any(item.symbol != symbol or item.created_at > as_of for item in hypotheses):
            raise ValueError("hypothesis set symbol/cutoff mismatch")
        # ``created_at`` alone left the row's OTHER clocks unchecked, so a ledger entry stamped
        # after this cutoff could be stored and then scored at full strength by an earlier read
        # (astra A4 item 2). Same predicate the consume paths use, so what cannot be written here
        # also cannot be scored if it arrives by another route.
        late = [f"{item.hypothesis_id}:{'/'.join(names)}"
                for item in hypotheses for names in (item.future_state(as_of),) if names]
        if late:
            raise ValueError("hypothesis state is stamped after its cutoff: " + ", ".join(sorted(late)))
        if len({item.hypothesis_id for item in hypotheses}) != len(hypotheses):
            raise ValueError("duplicate hypothesis identity")
        digest = _hypothesis_set_digest(hypotheses)
        expected = _hypothesis_set_digest(previous)
        at = _evidence_time_us(as_of, "as_of")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("""SELECT set_digest,as_of_us,payload_json FROM hypothesis_sets
                WHERE symbol=? ORDER BY seq DESC LIMIT 1""", (symbol,)).fetchone()
            if prior is not None and at < prior["as_of_us"]:
                raise ValueError("hypothesis write is out of order")
            inserted = prior is None or prior["set_digest"] != digest
            if inserted:
                if prior is not None and not _stored_set_revision_matches(prior, expected):
                    raise ValueError("hypothesis set revision conflict")
                written_at_us = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
                attest_visibility_clock(connection, "hypothesis_sets", written_at_us / 1e6)
                connection.execute("""INSERT INTO hypothesis_sets
                    (symbol,as_of_us,set_digest,payload_json,written_at_us) VALUES (?,?,?,?,?)""", (
                        symbol, at, digest, json.dumps([item.payload() for item in hypotheses],
                        sort_keys=True, separators=(",", ":"), allow_nan=False),
                        written_at_us,
                    ))
        # A crash here leaves a committed but invisible set; reopening seals it at
        # recovery time. It never becomes historically visible at the earlier event.
        self._seal_hypotheses()
        return inserted

    @staticmethod
    def _migrate_setup_columns(connection: sqlite3.Connection) -> None:
        """Additive setup-dedup columns + 1회성 백필 (04-6, 2026-08-05).

        setup key(symbol·strategy_id·side)와 geometry_digest 는 종전엔 candidate_json 안에만
        있었다 — dedup 조회가 매 쓰기마다 전 row json 파싱이 되지 않도록 컬럼으로 승격하고
        색인한다. 레거시 row(컬럼 NULL)는 json 에서 1회 백필 — 백필 없이는 12k 급 기존
        backlog 가 setup 조회에 안 걸려 영영 정리되지 않는다.
        """
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(scenarios)").fetchall()
        }
        for column in ("symbol", "strategy_id", "side", "geometry_digest"):
            if column not in columns:
                connection.execute(f"ALTER TABLE scenarios ADD COLUMN {column} TEXT")
        leg_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(scenario_legs)").fetchall()
        }
        if "validation_json" not in leg_columns:
            connection.execute("ALTER TABLE scenario_legs ADD COLUMN validation_json TEXT")
        # S07 (R4 2-c): the per-candidate allocation stamp on the intent outbox. Additive; legacy
        # rows stay NULL, which reads as "admitted with no allocation context".
        intent_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(intents)").fetchall()
        }
        for column, sql_type in (
            ("allocation_version", "TEXT"),
            ("distribution_digest", "TEXT"),
            ("allocated_r", "REAL"),
            # U3 (astra A7b S2): the last instant at which ALL THREE premise axes were actually
            # re-verified against live sources. Additive and SEPARATE from ``intent_json`` on
            # purpose — the intent payload is the signed declaration whose digest the entry
            # evidence pair byte-compares, so a per-tick refresh may never be written into it.
            # Legacy rows stay NULL = "never re-verified since it was published".
            ("premise_validated_through", "TEXT"),
        ):
            if column not in intent_columns:
                connection.execute(
                    f"ALTER TABLE intents ADD COLUMN {column} {sql_type}"
                )
        # U3: the durable reason a leg revision was written (see the receipt DDL). Additive;
        # legacy rows stay NULL, which reads as "no recorded reason".
        receipt_columns = {
            row[1] for row in connection.execute(
                "PRAGMA table_info(scenario_leg_runtime_receipts_v1)"
            ).fetchall()
        }
        if receipt_columns and "disposition_reason" not in receipt_columns:
            connection.execute(
                "ALTER TABLE scenario_leg_runtime_receipts_v1 ADD COLUMN disposition_reason TEXT"
            )
        if receipt_columns:  # always true once the table exists (fresh and migrated alike)
            # SEAL-ONLY INVARIANT, RE-ASSERTED (astra A7 S2, reproduced on a fresh AND a migrated
            # DB): the trigger enumerates every receipt column it forbids changing, and the new
            # ``disposition_reason`` was not in that list — so a single UPDATE could rewrite the
            # durable WHY while performing the first ``visible_at_us`` seal. ``CREATE TRIGGER IF
            # NOT EXISTS`` cannot amend a trigger that already exists, and leaving the fresh path
            # to carry a stricter rule than every live DB is precisely the drift this project
            # warns about — so the trigger is recreated from the single definition above.
            #
            # ONLY WHEN IT IS ACTUALLY STALE. Reopening this store is a READ: an existing test
            # dumps the database before and after a reopen and requires them byte-identical
            # (``test_validation_unknown_reads_preserve_runtime_ready_and_allow_explicit_repair``),
            # and an unconditional DROP/CREATE rewrites ``sqlite_master`` on every single open.
            # Comparing the stored trigger text first makes the upgrade a one-time migration and
            # every later open a genuine no-op.
            current = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' "
                "AND name='leg_runtime_receipt_seal_only'"
            ).fetchone()
            if current is None or "disposition_reason" not in (current[0] or ""):
                connection.execute("DROP TRIGGER IF EXISTS leg_runtime_receipt_seal_only")
                connection.execute(_LEG_RUNTIME_RECEIPT_SEAL_ONLY_SQL)
        # ``created_at`` is a lexical SQL ordering key in setup selection and bounded oldest-first
        # cleanup. Normalize legacy aware offsets in place; otherwise equal/near instants encoded
        # as +09:00 and +00:00 can sort in the wrong chronological order. Naive/corrupt values are
        # preserved fail-closed for the per-row readers to quarantine/keep rather than guessed.
        for row in connection.execute(
            "SELECT scenario_id, created_at FROM scenarios"
        ).fetchall():
            try:
                created_at = datetime.fromisoformat(row[1])
                _require_aware(created_at, "legacy scenario created_at")
            except (TypeError, ValueError):
                continue
            normalized = created_at.astimezone(timezone.utc).isoformat()
            if normalized != row[1]:
                connection.execute(
                    "UPDATE scenarios SET created_at = ? WHERE scenario_id = ?",
                    (normalized, row[0]),
                )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_scenarios_setup "
            "ON scenarios(symbol, strategy_id, side, status)"
        )
        rows = connection.execute(
            "SELECT scenario_id, candidate_json FROM scenarios WHERE symbol IS NULL"
        ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row[1])
                connection.execute(
                    "UPDATE scenarios SET symbol = ?, strategy_id = ?, side = ?, "
                    "geometry_digest = ? WHERE scenario_id = ?",
                    (
                        payload["symbol"],
                        payload["strategy_id"],
                        payload["side"],
                        geometry_digest_from_payload(payload),
                        row[0],
                    ),
                )
            except (json.JSONDecodeError, KeyError, TypeError):
                # 손상 row 는 백필 불가 — sentinel 로 마킹해 다음 기동의 ``symbol IS NULL``
                # 재파싱 대상에서 뺀다(codex 검수 S2: 종전엔 NULL 로 남아 매 기동 재시도).
                # sentinel 은 실제 심볼(대문자 티커)과 절대 충돌하지 않으므로 setup 형제
                # 조회에도 영영 안 걸린다. row 자체는 reap 의 unreadable 보존 도리 소관
                # (finite expires_at 이면 clock reaper 가 제거) — 신규 누적은 없는 유한 집합.
                connection.execute(
                    "UPDATE scenarios SET symbol = ? WHERE scenario_id = ?",
                    (_UNREADABLE_SETUP_SENTINEL, row[0]),
                )
                continue
        # ── 지문 포맷 승격: 구 포맷으로 백필된 digest 전량 in-place 재계산 ──
        # (grok 검수 S2 — WHERE symbol IS NULL 백필만으로는 이전 코드가 이미 채운 구 포맷
        # digest 가 남아, 업그레이드 직후 동일 기하가 "드리프트"로 오판돼 전 setup 이 1회
        # SUPERSEDE + 대기창 리셋되는 웨이브가 생긴다.) UPDATE 만 — row 정체·created_at·
        # 레그는 건드리지 않으므로 대기창·진행 상태 전부 보존. 재해시 불가 row 는 sentinel.
        current_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if current_version < _GEOMETRY_DIGEST_VERSION:
            rows = connection.execute(
                "SELECT scenario_id, candidate_json FROM scenarios WHERE symbol != ?",
                (_UNREADABLE_SETUP_SENTINEL,),
            ).fetchall()
            for row in rows:
                try:
                    connection.execute(
                        "UPDATE scenarios SET geometry_digest = ? WHERE scenario_id = ?",
                        (geometry_digest_from_payload(json.loads(row[1])), row[0]),
                    )
                except (json.JSONDecodeError, KeyError, TypeError):
                    connection.execute(
                        "UPDATE scenarios SET symbol = ? WHERE scenario_id = ?",
                        (_UNREADABLE_SETUP_SENTINEL, row[0]),
                    )
            connection.execute(f"PRAGMA user_version = {_GEOMETRY_DIGEST_VERSION}")
        connection.commit()

    def write_candidate(
        self, candidate: ScenarioCandidate, *, status: str = STATUS_ACTIVE
    ) -> str:
        """Persist a candidate with SETUP-LEVEL dedup (04-6 봉합, 2026-08-05). Typed 결과 반환.

        전이 규칙 (codex 설계조사 — 원자 BEGIN IMMEDIATE 한 트랜잭션):

        * 동일 ``scenario_id`` 실재 → :data:`WRITE_REPLAY_NOOP` (같은 프레임 재생 — advanced leg
          를 절대 초기화하지 않는 기존 계약 유지). 단 semantic 계약이 다르면 ``ValueError``:
          기존 ID/원장/outbox는 불변이며 의미 개정은 생산자가 새 scenario_id로 전달해야 한다.
        * 같은 setup(symbol×strategy_id×side)의 ACTIVE 형제 중 **전 레그 WAITING/rev0(pristine)**
          이고 geometry_digest·semantic_digest 모두 동일한 row 실재 → 그 row 유지 + 나머지 pristine 형제 정리 후
          :data:`WRITE_REPLAY_NOOP` — created_at 을 갱신하지 않으므로 트리거 대기창은 재시작되지
          않는다(정책 불변).
        * 진행 레그(WAITING 아님 또는 rev>0)를 가진 형제 **또는 READY intent 가 참조하는 형제**
          실재 → 진행 보존, **모든 pristine 형제 정리**(same-geometry 포함 — progressed 가
          있으면 pristine 은 어느 것도 대표가 아니다), 신규는 :data:`WRITE_SKIPPED_PROGRESS`.
        * 전 레그가 종료 상태인 형제는 geometry 가 같아도 replay가 아니다. 기존 종료 row를
          물리 삭제하고 새 candidate를 삽입해 새 대기창을 연다.
        * 그 외: pristine/종료 형제 전부 물리 삭제 + 신규 삽입 —
          :data:`WRITE_SUPERSEDED`(형제 있었음) / :data:`WRITE_INSERTED`(신규).

        보호 권위 (codex 검수 S1 반영, 2026-08-05): pristine 판정은 레그 상태만이 아니라
        **같은 DB 의 intents outbox 도 본다** — READY intent 가 참조하는 형제는 레그가
        WAITING/rev0 이어도 절대 prune 하지 않는다(reap_dead_scenarios (C)와 같은 도리:
        "leg state alone is NOT a reliable resolution signal"). open position 은 교차 DB 라
        직접 조회하지 않되, 모든 코드 경로에서 포지션 실재 ⇒ 레그 INTENT_EMITTED(rev>0) 동결
        ⇒ not-pristine 이 성립하고(CAS+intent 원자 계약), fill 진행 창은 READY intent 가드가
        덮는다 — 남는 구멍은 레그 row 를 수동 편집으로 WAITING/rev0 되돌리는 out-of-band DB
        수술뿐이며, 이는 다른 모든 store 불변식과 같은 신뢰 경계다.

        soft SUPERSEDED status 는 두지 않는다 — 현행 reaper 는 ACTIVE 만 읽어 soft row 가 다시
        영구 누적된다(같은 조사). 삭제되는 것은 pristine(무 intent·무 effect)뿐이라 손실 0.
        """
        payload_text = serialize_candidate(candidate)
        payload = json.loads(payload_text)
        digest = geometry_digest_from_payload(payload)
        semantic_digest = semantic_digest_from_payload(payload)
        seal_scenario_ids: list[str] = []
        seal_campaign = False
        source_committed = False
        runtime_committed = False
        connection = self._connect()
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            withdrawn = connection.execute(
                "SELECT * FROM entry_declaration_withdrawals WHERE scenario_id = ?",
                (candidate.scenario_id,),
            ).fetchone()
            if withdrawn is not None:
                record = _entry_declaration_record(withdrawn)
                if record["original_semantic_digest"] != semantic_digest:
                    raise ValueError("scenario_id semantic conflict: use a new scenario_id")
            exists = connection.execute(
                "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
                (candidate.scenario_id,),
            ).fetchone()
            if exists is not None:
                existing_semantics = semantic_digest_from_payload(
                    json.loads(exists["candidate_json"])
                )
                if existing_semantics != semantic_digest:
                    raise ValueError("scenario_id semantic conflict: use a new scenario_id")
                connection.execute("COMMIT")
                return WRITE_REPLAY_NOOP

            siblings = connection.execute(
                """
                SELECT scenario_id, candidate_json, geometry_digest, created_at FROM scenarios
                WHERE symbol = ? AND strategy_id = ? AND side = ? AND status = ?
                ORDER BY created_at DESC, scenario_id DESC
                """,
                (
                    candidate.symbol,
                    candidate.strategy_id,
                    candidate.side.value,
                    STATUS_ACTIVE,
                ),
            ).fetchall()
            # 같은 DB 의 intents outbox — READY intent 가 참조하는 형제는 레그 상태와 무관하게
            # 보호(진행 취급). reap (C)와 같은 권위, 같은 트랜잭션 안이라 경합 창 없음.
            # per-row 격리(grok 검수 S2, 2026-08-05): 손상 intent_json 1건이 이 comprehension
            # 을 터뜨리면 전 심볼·전 setup 의 write_candidate 가 전역 정지한다 — 파싱 실패
            # row 는 스킵+경고. 잃는 보호는 0에 수렴한다: 정상 경로의 READY intent 는 레그
            # INTENT_EMITTED(비-pristine)와 원자로 묶여 레그 가드가 이미 보호하고, 이 가드
            # 자체가 out-of-band 상태 전용이다.
            ready_scenario_ids = set()
            for intent_row in connection.execute(
                "SELECT intent_id, intent_json FROM intents WHERE state = ?", (INTENT_READY,)
            ).fetchall():
                try:
                    ready_scenario_ids.add(
                        deserialize_intent(intent_row["intent_json"]).scenario_id
                    )
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                    quarantined = connection.execute(
                        "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                        (INTENT_QUARANTINED, intent_row["intent_id"], INTENT_READY),
                    ).rowcount
                    if quarantined != 1:
                        raise RuntimeError("READY intent quarantine lost CAS in setup write")
                    _LOG.error(
                        "scenario_store: quarantined unreadable READY intent %s during "
                        "write_candidate protection scan (%s)",
                        intent_row["intent_id"],
                        error,
                    )
            progressed = False
            # (id, geometry, semantics, pristine). Replay requires both identities and a pristine
            # sibling. A fully terminal sibling represents completed prior work, so a renewed
            # candidate must replace it even when its geometry is byte-identical.
            replaceable_rows: list[tuple[str, Optional[str], str, bool]] = []
            for sibling in siblings:
                if sibling["scenario_id"] in ready_scenario_ids:
                    progressed = True
                    try:
                        original, _ = _declaration_candidate(sibling["candidate_json"])
                        if original.scenario_id != sibling["scenario_id"]:
                            raise ValueError("stored sibling identity mismatch")
                    except (KeyError, TypeError, ValueError, AttributeError):
                        continue  # preserve an unreadable READY root, never fabricate proof
                    if self._record_entry_declaration(
                        connection, original, sibling["candidate_json"], candidate, payload_text,
                    ):
                        seal_scenario_ids.append(original.scenario_id)
                    continue
                leg_rows = connection.execute(
                    "SELECT leg_id, runtime_json, revision FROM scenario_legs WHERE scenario_id = ?",
                    (sibling["scenario_id"],),
                ).fetchall()
                try:
                    original, sibling_payload = _declaration_candidate(sibling["candidate_json"])
                    if original.scenario_id != sibling["scenario_id"]:
                        raise ValueError("stored sibling identity mismatch")
                    sibling_semantic_digest = semantic_digest_from_payload(sibling_payload)
                    roles = {
                        leg["leg_id"]: leg["role"]
                        for leg in sibling_payload.get("legs", ())
                    }
                    sibling_created = datetime.fromisoformat(sibling["created_at"])
                    _require_aware(sibling_created, "stored sibling created_at")
                    sibling_expiry_raw = sibling_payload.get("expires_at")
                    sibling_expiry = (
                        None
                        if sibling_expiry_raw is None
                        else datetime.fromisoformat(sibling_expiry_raw)
                    )
                    if sibling_expiry is not None:
                        _require_aware(sibling_expiry, "stored sibling expires_at")
                    deadlines = {}
                    for leg in sibling_payload.get("legs", ()):
                        trigger = leg["trigger"]
                        reference = (
                            sibling_created
                            if trigger.get("not_before") is None
                            else datetime.fromisoformat(trigger["not_before"])
                        )
                        _require_aware(reference, "stored sibling trigger not_before")
                        max_wait = float(trigger["max_wait_seconds"])
                        if not math.isfinite(max_wait) or max_wait <= 0.0:
                            raise ValueError("max_wait_seconds must be finite and positive")
                        deadline = reference + timedelta(seconds=max_wait)
                        if sibling_expiry is not None:
                            deadline = min(deadline, sibling_expiry)
                        deadlines[leg["leg_id"]] = deadline
                    runtimes = [
                        (
                            leg["leg_id"],
                            int(leg["revision"]),
                            deserialize_runtime(leg["runtime_json"]),
                        )
                        for leg in leg_rows
                    ]
                    if set(roles) != {leg_id for leg_id, _, _ in runtimes}:
                        raise ValueError("candidate/runtime leg coverage mismatch")
                    if any(
                        runtime.scenario_id != sibling["scenario_id"]
                        or runtime.leg_id != leg_id
                        or runtime.revision != revision
                        for leg_id, revision, runtime in runtimes
                    ):
                        raise ValueError("candidate/runtime leg identity mismatch")
                except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
                    progressed = True  # unreadable sibling is preserved fail-closed
                    continue
                pristine = bool(runtimes) and all(
                    revision == 0
                    and runtime.state is LegState.WAITING
                    and candidate.created_at < deadlines[leg_id]
                    for leg_id, revision, runtime in runtimes
                )
                resolved_terminal = bool(runtimes) and all(
                    runtime.state in _REPLACEABLE_TERMINAL_LEG_STATES
                    or (
                        roles.get(leg_id) == _ADD_ROLE_VALUE
                        and runtime.state is LegState.WAITING
                    )
                    or (
                        roles.get(leg_id) != _ADD_ROLE_VALUE
                        and runtime.state.value in _WATCHABLE_LEG_STATE_VALUES
                        and candidate.created_at >= deadlines[leg_id]
                    )
                    for leg_id, _, runtime in runtimes
                )
                if not pristine:
                    if not resolved_terminal:
                        progressed = True
                        if self._record_entry_declaration(
                            connection, original, sibling["candidate_json"], candidate, payload_text,
                        ):
                            seal_scenario_ids.append(original.scenario_id)
                        continue
                replaceable_rows.append(
                    (sibling["scenario_id"], sibling["geometry_digest"], sibling_semantic_digest, pristine)
                )

            def _prune(scenario_ids: list[str]) -> None:
                nonlocal seal_campaign
                from auto_trade.storage.trade_campaign_ledger import archive_campaign_episodes
                seal_campaign = archive_campaign_episodes(connection, scenario_ids, clock=self._knowledge_clock) or seal_campaign
                for stale_id in scenario_ids:
                    connection.execute(
                        "DELETE FROM scenario_legs WHERE scenario_id = ?", (stale_id,)
                    )
                    connection.execute(
                        "DELETE FROM scenarios WHERE scenario_id = ?", (stale_id,)
                    )

            if progressed:
                # 진행이 있으면 pristine 은 same-geometry 라도 대표가 아니다 — 전부 정리하고
                # 신규도 받지 않는다 (codex 검수 S2: 종전엔 same-geometry pristine 이 NOOP 로
                # 살아남아 진행/pristine 이중 잔존했다).
                _prune([scenario_id for scenario_id, _, _, _ in replaceable_rows])
                connection.execute("COMMIT")
                source_committed = True
                return WRITE_SKIPPED_PROGRESS

            same_contract_kept = next(
                (
                    scenario_id
                    for scenario_id, sibling_digest, sibling_semantics, pristine in replaceable_rows
                    if pristine and sibling_digest == digest and sibling_semantics == semantic_digest
                ),
                None,
            )  # DESC 첫 = 최신 하나만 유지
            pruned = [
                scenario_id
                for scenario_id, _, _, _ in replaceable_rows
                if scenario_id != same_contract_kept
            ]
            _prune(pruned)
            if same_contract_kept is not None:
                connection.execute("COMMIT")
                return WRITE_REPLAY_NOOP

            connection.execute(
                """
                INSERT INTO scenarios (
                    scenario_id, candidate_json, created_at, expires_at, status,
                    symbol, strategy_id, side, geometry_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate.scenario_id,
                    payload_text,
                    candidate.created_at.astimezone(timezone.utc).isoformat(),
                    (
                        _NO_CLOCK_EXPIRY_SENTINEL.isoformat()  # already UTC
                        if candidate.expires_at is None
                        # Normalize to UTC so the ``expires_at`` COLUMN is always a ``+00:00``
                        # isoformat (reap-path lexical order contract — 기존 주석 유지).
                        else candidate.expires_at.astimezone(timezone.utc).isoformat()
                    ),
                    status,
                    candidate.symbol,
                    candidate.strategy_id,
                    candidate.side.value,
                    digest,
                ),
            )
            actual = self._knowledge_clock()
            _require_aware(actual, "candidate source clock")
            attest_visibility_clock(connection, "scenario_candidates", actual.timestamp())
            receipt = connection.execute("SELECT candidate_json FROM scenario_candidate_receipts_v1 WHERE scenario_id=?",
                                         (candidate.scenario_id,)).fetchone()
            if receipt is not None and receipt[0] != payload_text:
                raise ValueError("candidate receipt immutable identity conflict")
            if receipt is None:
                connection.execute("INSERT INTO scenario_candidate_receipts_v1 VALUES (?,?,?,NULL)",
                                   (candidate.scenario_id, payload_text, max(actual, candidate.created_at).timestamp()))
                seal_campaign = True
            for leg in candidate.legs:
                runtime = LegRuntime(
                    scenario_id=candidate.scenario_id,
                    leg_id=leg.leg_id,
                    state=LegState.WAITING,
                    revision=0,
                    last_occurred_at=candidate.created_at,
                    seen_event_ids=frozenset(),
                )
                connection.execute(
                    """
                    INSERT INTO scenario_legs (
                        scenario_id, leg_id, runtime_json, revision
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        candidate.scenario_id,
                        leg.leg_id,
                        serialize_runtime(runtime),
                        0,
                    ),
                )
                self._record_leg_runtime_receipt(connection, runtime, written_at=actual)
            connection.execute("COMMIT")
            runtime_committed = True
            return WRITE_SUPERSEDED if pruned else WRITE_INSERTED
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
            if source_committed:
                for scenario_id in seal_scenario_ids:
                    self._seal_entry_declaration_soft(scenario_id)
            if seal_campaign:
                self._seal_campaign_archives_soft()
            if runtime_committed:
                self._seal_leg_runtime_receipts_soft()

    def _record_entry_declaration(
        self, connection: sqlite3.Connection, original: ScenarioCandidate, original_json: str,
        proposed: ScenarioCandidate, proposed_json: str,
    ) -> bool:
        """Called only for protected roots under write_candidate's existing write fence."""
        previous = connection.execute(
            "SELECT * FROM entry_declaration_withdrawals WHERE scenario_id = ?",
            (original.scenario_id,),
        ).fetchone()
        if previous is not None:
            record = _entry_declaration_record(previous)
            if record["original_candidate_json"] != original_json:
                raise ValueError("entry declaration original candidate conflict")
            return record["visible_at_us"] is None  # retry the original seal, never replace it
        if (original.symbol, original.strategy_id, original.side) != (
            proposed.symbol, proposed.strategy_id, proposed.side
        ):
            return False
        if proposed.created_at < original.created_at:
            return False
        if (original.blueprint_id == proposed.blueprint_id
                and proposed.blueprint_version < original.blueprint_version):
            return False
        record = {
            "scenario_id": original.scenario_id, "proposed_scenario_id": proposed.scenario_id,
            "original_candidate_json": original_json, "proposed_candidate_json": proposed_json,
            "schema_version": 1, "geometry_version": 4, "visible_at_us": None,
        }
        for prefix, raw in (("original", original_json), ("proposed", proposed_json)):
            payload = json.loads(raw)
            record[f"{prefix}_candidate_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            record[f"{prefix}_geometry_digest"] = geometry_digest_from_payload(payload)
            record[f"{prefix}_semantic_digest"] = semantic_digest_from_payload(payload)
        if (record["original_geometry_digest"] != record["proposed_geometry_digest"]
                or record["original_semantic_digest"] == record["proposed_semantic_digest"]):
            return False
        record["recorded_at_us"] = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
        _entry_declaration_record(record)
        attest_visibility_clock(connection, "entry_declaration_withdrawals", record["recorded_at_us"] / 1e6)
        connection.execute(
            """INSERT INTO entry_declaration_withdrawals (
                scenario_id, proposed_scenario_id, original_candidate_json, proposed_candidate_json,
                original_candidate_sha256, proposed_candidate_sha256, original_semantic_digest,
                proposed_semantic_digest, original_geometry_digest, proposed_geometry_digest,
                recorded_at_us, visible_at_us, schema_version, geometry_version
            ) VALUES (:scenario_id, :proposed_scenario_id, :original_candidate_json, :proposed_candidate_json,
                :original_candidate_sha256, :proposed_candidate_sha256, :original_semantic_digest,
                :proposed_semantic_digest, :original_geometry_digest, :proposed_geometry_digest,
                :recorded_at_us, :visible_at_us, :schema_version, :geometry_version)""", record,
        )
        return True

    def _seal_entry_declaration_soft(self, scenario_id: str) -> None:
        try:
            self._seal_entry_declaration(scenario_id)
        except Exception:
            try:
                _LOG.warning(
                    "entry declaration seal failed after source COMMIT for scenario_id=%s; "
                    "original preserved; withdrawal remains effective while unsealed",
                    scenario_id, exc_info=True,
                )
            except Exception:
                pass  # a broken logger cannot undo or misreport the durable source COMMIT

    def _seal_entry_declaration(self, scenario_id: str) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM entry_declaration_withdrawals WHERE scenario_id = ?", (scenario_id,),
            ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return False
            record = _entry_declaration_record(row)
            if record["visible_at_us"] is None:
                visible = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
                if visible < record["recorded_at_us"]:
                    raise ValueError("entry declaration seal clock precedes recorded/source time")
                attest_visibility_clock(connection, "entry_declaration_withdrawals", visible / 1e6)
                connection.execute(
                    "UPDATE entry_declaration_withdrawals SET visible_at_us = ? "
                    "WHERE scenario_id = ? AND visible_at_us IS NULL", (visible, scenario_id),
                )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_entry_declaration_denial(self, scenario_id: str, *, decision_as_of: datetime) -> str | None:
        connection = self._connect()
        try:
            return entry_declaration_denial(connection, scenario_id, decision_as_of=decision_as_of)
        finally:
            connection.close()

    def active_scenarios(
        self,
        now: datetime,
        *,
        include_scenario_ids: "frozenset[str] | None" = None,
    ) -> Tuple[StoredScenario, ...]:
        """Return active-status scenarios whose ``expires_at`` is still after ``now``, PLUS any
        active-status scenario whose id is in ``include_scenario_ids`` even after it expired.

        ``include_scenario_ids`` is the manage/exit join's expiry carve-out. A scenario held by a
        live shadow position is protected from the TTL reaper (``reap_expired``'s
        ``protected_scenario_ids``), so its row survives past expiry — but the plain expiry filter
        here would still drop it, and then the manage lane could no longer read the live position's
        SL/TP/invalidation/thesis spec (a join gap: reap protects the row, this join hides it). Pass
        the SAME open-position set the reaper protects (``effect_store.open_position_scenario_ids()``)
        so the two lanes stay on ONE SSOT — everything the reaper preserves this join can still
        surface, no divergent second source. Default ``None`` keeps the pure expiry semantics (the
        watch lane's call is unchanged and its ``active_scenarios`` count stays a pure non-expired
        count).
        """
        _require_aware(now, "now")
        include = include_scenario_ids or frozenset()
        with self._connect() as connection:
            scenario_rows = connection.execute(
                """
                SELECT scenario_id, candidate_json, expires_at
                FROM scenarios
                WHERE status = ?
                ORDER BY scenario_id
                """,
                (STATUS_ACTIVE,),
            ).fetchall()
            active: list[StoredScenario] = []
            for srow in scenario_rows:
                # PER-ROW 격리 (codex 검수 S2, 2026-08-05 — reap 의 per-row fail-safe 와 같은
                # 도리): 손상 payload row 하나가 전체 read 를 무너뜨리면 그 틱의 watch/manage
                # 전부가 죽는다(한 poison row = 봇 기능 정지). 못 읽는 row 는 loud 경고 후
                # 건너뛴다 — 조용한 폴백이 아니라 사유가 로그에 남고, reap 은 그 row 를
                # unreadable 로 보존하므로 증거도 사라지지 않는다.
                try:
                    expires_at = datetime.fromisoformat(srow["expires_at"])
                    _require_aware(expires_at, "stored expires_at")
                    if expires_at <= now and srow["scenario_id"] not in include:
                        continue
                    leg_rows = connection.execute(
                        """
                        SELECT leg_id, runtime_json, revision, validation_json
                        FROM scenario_legs
                        WHERE scenario_id = ?
                        ORDER BY leg_id
                        """,
                        (srow["scenario_id"],),
                    ).fetchall()
                    legs = tuple(
                        _stored_leg_from_row(
                            lrow["leg_id"], lrow["runtime_json"], int(lrow["revision"]), lrow["validation_json"]
                        )
                        for lrow in leg_rows
                    )
                    stored = StoredScenario(
                        candidate=deserialize_candidate(srow["candidate_json"]),
                        legs=legs,
                    )
                except LegRevisionMismatch:
                    raise  # CAS 무결성 위반은 국소 결함이 아니다 — 기존 tripwire 계약 유지
                except (ValueError, TypeError, KeyError) as error:
                    _LOG.warning(
                        "scenario_store: skipping unreadable scenario row %s (%s)",
                        srow["scenario_id"],
                        error,
                    )
                    continue
                active.append(stored)
        return tuple(active)

    def read_charter_spec(self, scenario_id: str) -> Optional[ManagementCharterSpec]:
        """The 04-declared charter spec of a stored scenario, or ``None`` (S1).

        The entry fill lane needs it to resolve the position's charter, and it deliberately runs off
        DURABLE state only (never the in-memory order / a market read), so this is a primary-key read
        like :meth:`read_scenario_available_at` — one index hit per entry fill, not per tick.

        ``None`` for every reason that is not an error: the scenario was reaped, the row predates the
        charter, or the weapon declared no thesis. The position then opens with no charter, which is
        the same state as every legacy position — so a missing spec is never an entry failure.
        """
        scenario_id = scenario_id.strip()
        if not scenario_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
                (scenario_id,),
            ).fetchone()
        if row is None:
            return None
        return _charter_spec_from(json.loads(row["candidate_json"]).get("charter_spec"))

    def read_entry_premise_context(
        self, scenario_id: str, leg_id: str
    ) -> EntryPremiseContext:
        """The stored candidate + leg spec + validation contract an intent is re-checked against.

        READ-ONLY and fail-soft by contract: an unreadable/absent row returns ``None`` fields,
        which ``entry/premise`` reads as "unobserved" and therefore NOT a breach. Raising here
        would let a corrupt row of one scenario cancel that scenario's live intent, which is a
        strictly worse failure than leaving the pre-U3 guards (kill, 06, boundary) in charge.
        """
        scenario_id, leg_id = scenario_id.strip(), leg_id.strip()
        if not scenario_id or not leg_id:
            return EntryPremiseContext(None, None, None)
        with self._connect() as connection:
            scenario_row = connection.execute(
                "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
                (scenario_id,),
            ).fetchone()
            leg_row = connection.execute(
                "SELECT validation_json FROM scenario_legs "
                "WHERE scenario_id = ? AND leg_id = ?",
                (scenario_id, leg_id),
            ).fetchone()
        candidate = None
        if scenario_row is not None:
            try:
                candidate = deserialize_candidate(scenario_row["candidate_json"])
            except (ValueError, TypeError, KeyError) as error:
                _LOG.warning(
                    "scenario_store: premise context unreadable for %s (%s)", scenario_id, error
                )
                candidate = None
        leg = None
        if candidate is not None:
            leg = next((item for item in candidate.legs if item.leg_id == leg_id), None)
        digest, observed, unobserved_reason, available_at = None, True, None, None
        if leg_row is not None and leg_row["validation_json"]:
            try:
                cursor = deserialize_validation(leg_row["validation_json"])
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                cursor, observed = None, False
                unobserved_reason = f"validation_unreadable:{type(error).__name__}"
            else:
                if cursor is None:
                    # ``deserialize_validation`` returns ``None`` for a corrupt proof as well as
                    # for an absent one; a row that EXISTS but decoded to nothing is the corrupt
                    # case, so it is unobserved rather than "no contract".
                    observed = False
                    unobserved_reason = "validation_row_did_not_decode"
                else:
                    digest = cursor.contract_digest
                    # The proof's own KNOWLEDGE clock travels with the digest. Without it the
                    # consumer cannot tell a contract we already knew from one a writer CAS-ed in
                    # with an availability the decision instant has not reached (astra A7b S0).
                    available_at = cursor.available_at
        if not observed:
            _LOG.warning(
                "scenario_store: validation contract unobservable for %s/%s (%s) — the trigger "
                "premise axis treats it as UNOBSERVED, never as a declaration change",
                scenario_id, leg_id, unobserved_reason,
            )
        return EntryPremiseContext(
            candidate, leg, digest, observed, unobserved_reason, available_at
        )

    def record_premise_revalidation(
        self, intent_id: str, validated_through: datetime
    ) -> bool:
        """Move a READY intent's durable premise proof instant FORWARD (U3, astra A7b S2).

        U3b kept this only in process memory, so "the premises were re-verified at t+10s" died
        with the process and the STORED ``validated_through`` still claimed the publication
        instant forever — the reviewer's point that the field was a refresh in name only.

        MONOTONIC AND READY-ONLY. The SQL itself refuses a retreat (``IS NULL OR < ?``), so a
        late tick, a duplicate call, or a racing worker can never move the proof backwards, and a
        consumed/quarantined intent is not re-stamped. Returns whether this call advanced it.

        THE WRITE LOCK IS NOT TAKEN UNLESS IT CAN LAND (astra A7c S2). U3c opened
        ``BEGIN IMMEDIATE``/``COMMIT`` on EVERY call — including the same-instant and
        retreating calls whose SQL predicate then matched nothing — so a no-op cost a writer
        lock on the main DB. The stored instant is now read first (a plain read, no lock) and
        a call that cannot advance returns without opening a transaction. The predicate stays
        in the UPDATE as well, so the read is an optimisation and never the guarantee.

        WORST-CASE WRITE RATE, measured in cadence rather than implied: at most ONE
        primary-key UPDATE per live READY intent per tick whose decision clock advanced. At
        the 5s watch cadence that is <= 12 UPDATEs/minute per READY intent, i.e. <= 12N for N
        outstanding READY intents. N is NOT bounded small by the allocator — the reviewer's
        arbiter admitted 100 small same-symbol claims — so the honest ceiling is ~1.2k
        row-updates/minute at N=100, on the main DB (not the observation-snapshot DB whose
        locking incident is on record). Live N and whether it ever stalls are UNMEASURED.

        This write does not join a caller transaction because there is none to join: the
        premise re-check runs before prepare/claim and the store's other writers each open
        their own connection. Inventing an ambient-transaction protocol for one column is a
        larger change than the defect justifies; what was removable — the lock on a no-op —
        is removed.
        """
        intent_id = intent_id.strip()
        if not intent_id:
            return False
        _require_aware(validated_through, "validated_through")
        stamp = validated_through.astimezone(timezone.utc).isoformat()
        stored = self.read_premise_revalidation(intent_id)
        if stored is not None and stored >= validated_through:
            return False
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE intents
                SET premise_validated_through = ?
                WHERE intent_id = ? AND state = ?
                  AND (premise_validated_through IS NULL OR premise_validated_through < ?)
                """,
                (stamp, intent_id, INTENT_READY, stamp),
            ).rowcount
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def record_premise_revalidations(
        self, instants: "Mapping[str, datetime]"
    ) -> int:
        """Advance MANY intents' premise proof instants in ONE transaction (astra A7d §7).

        WHY A BATCH. The per-intent form takes one writer lock each, so a tick with N READY
        intents produced N separate ``BEGIN IMMEDIATE``/``COMMIT`` pairs. Average throughput was
        never the worry — the reviewer's point is the BURST: entry, exit and kill share one
        reducer and a 10s busy timeout, and N small transactions arriving together contend far
        worse than one. The entry tick now collects the advances it decided and commits them
        together, so the lock is taken at most ONCE per tick regardless of N.

        The monotonic READY-only predicate is unchanged and still per row, so a racing writer
        that advanced one intent past this batch's instant simply leaves that row alone. An
        empty mapping takes no lock at all. Returns the number of rows actually advanced.
        """
        advances = []
        for intent_id, validated_through in instants.items():
            intent_id = intent_id.strip()
            if not intent_id:
                continue
            _require_aware(validated_through, "validated_through")
            advances.append(
                (validated_through.astimezone(timezone.utc).isoformat(), intent_id)
            )
        if not advances:
            return 0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = 0
            for stamp, intent_id in advances:
                updated += connection.execute(
                    """
                    UPDATE intents
                    SET premise_validated_through = ?
                    WHERE intent_id = ? AND state = ?
                      AND (premise_validated_through IS NULL
                           OR premise_validated_through < ?)
                    """,
                    (stamp, intent_id, INTENT_READY, stamp),
                ).rowcount
            connection.execute("COMMIT")
            return updated
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_premise_revalidation(self, intent_id: str) -> Optional[datetime]:
        """The durable premise proof instant, or ``None`` when never re-verified."""
        intent_id = intent_id.strip()
        if not intent_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT premise_validated_through FROM intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
        if row is None or not row["premise_validated_through"]:
            return None
        try:
            return datetime.fromisoformat(row["premise_validated_through"])
        except ValueError:
            _LOG.warning(
                "scenario_store: unparseable premise_validated_through for %s — treated as "
                "never re-verified", intent_id,
            )
            return None

    def read_leg_disposition_reasons(
        self, scenario_id: str, leg_id: str
    ) -> Tuple[Tuple[int, str], ...]:
        """Recorded ``(revision, reason)`` pairs for one leg's permanent runtime receipts."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT revision, disposition_reason FROM scenario_leg_runtime_receipts_v1 "
                "WHERE scenario_id = ? AND leg_id = ? AND disposition_reason IS NOT NULL "
                "ORDER BY revision",
                (scenario_id.strip(), leg_id.strip()),
            ).fetchall()
        return tuple((int(row["revision"]), str(row["disposition_reason"])) for row in rows)

    def read_leg(self, scenario_id: str, leg_id: str) -> Optional[StoredLeg]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT leg_id, runtime_json, revision, validation_json
                FROM scenario_legs
                WHERE scenario_id = ? AND leg_id = ?
                """,
                (scenario_id, leg_id),
            ).fetchone()
        if row is None:
            return None
        return _stored_leg_from_row(
            row["leg_id"], row["runtime_json"], int(row["revision"]), row["validation_json"]
        )

    def apply_leg_validation(
        self, scenario_id: str, leg_id: str, validation: ValidationCursor, *,
        expected_revision: int, expected_validation: Optional[ValidationCursor],
    ) -> bool:
        """CAS validation progress only; runtime, state revision and outbox remain untouched.

        Stale revision/cursor returns False. A matching writer proposing regressing proof
        raises ValueError. A new contract/timeframe may restart history, but availability
        never retreats. The caller owns proof completeness and evaluator semantics.
        """
        encoded = serialize_validation(validation)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if not _leg_validation_matches(
                connection, scenario_id, leg_id, validation,
                expected_revision=expected_revision, expected_validation=expected_validation,
            ):
                connection.execute("COMMIT")
                return False
            updated = connection.execute(
                "UPDATE scenario_legs SET validation_json = ? "
                "WHERE scenario_id = ? AND leg_id = ? AND revision = ?",
                (encoded, scenario_id, leg_id, expected_revision),
            ).rowcount
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def apply_leg_event(
        self,
        scenario_id: str,
        leg_id: str,
        runtime: LegRuntime,
        *,
        expected_revision: int,
        intent: Optional[EntryIntent] = None,
        allocation: Optional[object] = None,
        validation: Optional[ValidationCursor] = None,
        expected_validation: Optional[ValidationCursor] = None,
    ) -> bool:
        """Compare-and-swap the leg runtime forward by exactly one revision.

        ``runtime`` is the post-``reduce_leg`` state; the write only lands when the
        stored ``revision`` still equals ``expected_revision`` (the pre-event value).
        A concurrent frame that already advanced the row loses the CAS (rowcount 0 →
        returns False), and re-reads next tick — at-least-once safe, no divergent
        second payload. Enforces the +1 monotonic contract (reduce_leg advances by one).

        Durable intent handoff (I-3c): when ``intent`` is supplied (an INTENT_EMITTED
        transition), it is written to the ``intents`` outbox READY **inside the same
        transaction as the CAS** — so a landed CAS atomically persists the intent, and a
        lost CAS writes nothing (the crash between CAS-commit and consumption that
        watch.py flagged can no longer drop an emitted intent). ``INSERT OR IGNORE`` on
        the ``intent_id`` PK keeps the write idempotent under at-least-once replay: a
        conflicting row is tolerated **only when its validated payload matches** the emitting
        intent. A same-``intent_id`` row carrying different facts is a
        crash-replay divergence (the outbox already holds a different payload for this
        logical key), so the write raises and the transaction rolls back — including the
        CAS — restoring the "a landed CAS means *this* payload was recorded" contract.

        ``allocation`` (S07, R4 §2-c) is the ``AllocationBinding`` the 04 gate admitted THIS
        candidate under — its ``(allocation_version, distribution_digest, allocated_r)``. It rides
        the same transaction as the intent for the same reason the intent rides the CAS: a landed
        admission whose size ceiling did not persist would let the entry lane size the leg with no
        ceiling at all after a crash. ``None`` (a gate with no allocation context, a unit scope)
        writes NULLs, which the reader reports as "no binding recorded" — never as "ceiling 0".

        Explicit ``validation`` also CAS-compares the decoded old cursor in this transaction
        and commits the new cursor with the runtime/intent/evidence. ``None`` preserves the
        legacy revision-only CAS and leaves any existing cursor byte-for-byte unchanged.
        """
        if runtime.revision != expected_revision + 1:
            raise ValueError(
                "leg CAS requires a single monotonic revision advance (+1)"
            )
        if runtime.scenario_id != scenario_id or runtime.leg_id != leg_id:
            raise ValueError("runtime identity does not match target leg")
        if intent is not None and (
            intent.scenario_id != scenario_id or intent.leg_id != leg_id
        ):
            raise ValueError("intent does not belong to the advancing leg")
        validation_json = None if validation is None else serialize_validation(validation)
        connection = self._connect()
        seal_intent_id = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            if intent is not None and intent.leg_role is not LegRole.ADD and entry_declaration_denial(
                connection, intent.scenario_id, decision_as_of=intent.created_at,
            ) is not None:
                connection.execute("COMMIT")
                return False  # stale watch read: no leg/cursor/outbox/evidence mutation
            if validation is not None and not _leg_validation_matches(
                connection, scenario_id, leg_id, validation,
                expected_revision=expected_revision, expected_validation=expected_validation,
            ):
                connection.execute("COMMIT")
                return False
            updated = connection.execute(
                """
                UPDATE scenario_legs
                SET runtime_json = ?, revision = ?, validation_json = COALESCE(?, validation_json)
                WHERE scenario_id = ? AND leg_id = ? AND revision = ?
                """,
                (
                    serialize_runtime(runtime),
                    runtime.revision,
                    validation_json,
                    scenario_id,
                    leg_id,
                    expected_revision,
                ),
            ).rowcount
            if updated == 1:
                runtime_written, runtime_observed = self._record_leg_runtime_receipt(connection, runtime)
            if updated == 1 and intent is not None:
                intent_json = serialize_intent(intent)
                source_row = connection.execute(
                    "SELECT candidate_json FROM scenarios WHERE scenario_id = ?", (scenario_id,)
                ).fetchone()
                if source_row is None:
                    raise ValueError("entry evidence source candidate is missing")
                candidate_json = source_row["candidate_json"]
                candidate, _ = _entry_evidence_pair(candidate_json, intent_json)
                archived = connection.execute(
                    "SELECT * FROM entry_evidence WHERE intent_id = ?", (intent.intent_id,)
                ).fetchone()
                if archived is not None:
                    _entry_evidence_record(archived)
                    if archived["candidate_json"] != candidate_json or archived["intent_json"] != intent_json:
                        raise ValueError("entry evidence immutable same-ID payload digest conflict")
                inserted = connection.execute(
                    """
                    INSERT OR IGNORE INTO intents (
                        intent_id, intent_json, state, created_at,
                        allocation_version, distribution_digest, allocated_r
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        intent.intent_id,
                        intent_json,
                        INTENT_READY,
                        intent.created_at.isoformat(),
                        None if allocation is None else (allocation.allocation_version or None),
                        None if allocation is None else (allocation.distribution_digest or None),
                        None if allocation is None else float(allocation.allocated_r),
                    ),
                ).rowcount
                if inserted == 0:
                    existing_row = connection.execute(
                        "SELECT intent_json FROM intents WHERE intent_id = ?",
                        (intent.intent_id,),
                    ).fetchone()
                    existing = deserialize_intent(existing_row["intent_json"])
                    if (expected_entry_intent_payload_digest(existing) != existing.payload_digest
                            or serialize_intent(existing) != intent_json):
                        raise ValueError(
                            "intent outbox payload digest conflict for intent_id="
                            f"{intent.intent_id}: stored={existing.payload_digest} "
                            f"emitting={intent.payload_digest}"
                        )
                    # Legacy outbox replay must never manufacture an original entry record.
                elif archived is None:
                    # The leg CAS already observed the clock inside this TX; an exact receipt
                    # replay observed none, so genuinely new evidence takes its own reading.
                    event_us = _evidence_time_us(runtime.last_occurred_at, "runtime.last_occurred_at")
                    observed_at_us = (
                        runtime_observed if runtime_observed is not None
                        else _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
                    )
                    # Judge the gap on the RAW observation — the receipt's stamp is already floored
                    # at this same event, so measuring against it would always read zero. The event
                    # is a tick coordinate and the clock a raw reading, so they tie by microseconds;
                    # absorb THAT and nothing else. A clock genuinely behind the event is still a
                    # fault and still rolls the whole CAS back.
                    if event_us - observed_at_us > _CLOCK_TIEBREAK_TOLERANCE_US:
                        raise ValueError("entry evidence recorded clock precedes source leg event")
                    recorded_at_us = max(observed_at_us, event_us)
                    # Fence takes the RAW observation, the record takes the floored stamp — attesting
                    # the floor would raise this scope's high-water mark above the physical clock and
                    # the post-commit seal would then be refused as a regression that never happened.
                    attest_visibility_clock(connection, "entry_evidence", observed_at_us / 1e6)
                    record = {
                        "intent_id": intent.intent_id, "decision_id": intent.decision_id,
                        "scenario_id": scenario_id, "intent_payload_digest": intent.payload_digest,
                        "scenario_digest": candidate.input_digest, "candidate_json": candidate_json,
                        "intent_json": intent_json, "recorded_at_us": recorded_at_us,
                        "visible_at_us": None, "schema_version": 1,
                    }
                    _entry_evidence_record(record)
                    connection.execute(
                        """INSERT INTO entry_evidence (
                            intent_id, decision_id, scenario_id, intent_payload_digest,
                            scenario_digest, candidate_json, intent_json, recorded_at_us,
                            visible_at_us, schema_version
                        ) VALUES (:intent_id, :decision_id, :scenario_id, :intent_payload_digest,
                            :scenario_digest, :candidate_json, :intent_json, :recorded_at_us,
                            :visible_at_us, :schema_version)""", record,
                    )
                    seal_intent_id = intent.intent_id
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        # This is deliberately outside the source transaction's failure handler. A failed
        # visibility seal cannot turn a durable CAS success into a false failure/retry signal.
        if seal_intent_id is not None:
            try:
                self.seal_entry_evidence(seal_intent_id)
            except Exception:
                try:
                    _LOG.warning(
                        "entry evidence seal failed after source COMMIT for intent_id=%s; "
                        "CAS succeeded; evidence remains unsealed unless the seal commit landed",
                        seal_intent_id, exc_info=True,
                    )
                except Exception:
                    # A broken logging handler must not misreport a durable source CAS.
                    # The NULL seal remains the persistent indicator requiring recovery.
                    pass
        if updated == 1:
            self._seal_leg_runtime_receipts_soft()
        return updated == 1

    def seal_entry_evidence(self, intent_id: str) -> bool:
        """Seal an existing snapshot at present knowledge time; never create/backdate one.

        Recovery calls this explicitly after a failed/crashed post-source-commit seal.
        A sealed row is immutable, including on replay. Missing legacy evidence returns False.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM entry_evidence WHERE intent_id = ?", (intent_id,)
            ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return False
            record = _entry_evidence_record(row)
            if record["visible_at_us"] is None:
                observed = _evidence_time_us(self._knowledge_clock(), "knowledge_clock")
                if record["recorded_at_us"] - observed > _CLOCK_TIEBREAK_TOLERANCE_US:
                    raise ValueError("entry evidence seal clock precedes recorded/source time")
                # Fence takes the RAW observation; the row becomes visible at the later of the two so
                # it can never publish earlier than it was recorded. Attesting the floor instead
                # would raise this scope's high-water mark above the physical clock and refuse the
                # next seal as a regression that never happened (astra REFUTE S1, 2026-09-13).
                attest_visibility_clock(connection, "entry_evidence", observed / 1e6)
                visible = max(observed, record["recorded_at_us"])
                connection.execute(
                    "UPDATE entry_evidence SET visible_at_us = ? "
                    "WHERE intent_id = ? AND visible_at_us IS NULL", (visible, intent_id),
                )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_allocation_stamp(self, intent_id: str) -> Optional[Tuple[str, str, float]]:
        """``(allocation_version, distribution_digest, allocated_r)`` for one outbox intent.

        S07 (R4 §2-c). ``None`` = NO BINDING WAS RECORDED — an intent admitted by a gate with no
        allocation context, or a row written before these columns existed. The entry lane reads that
        as "no allocation ceiling and nothing to compare", which is honest: an unrecorded ceiling is
        not a ceiling of zero, and an unrecorded identity is neither a match nor a mismatch.
        """
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT allocation_version, distribution_digest, allocated_r "
                "FROM intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        version = row["allocation_version"]
        digest = row["distribution_digest"]
        if not version or not digest:
            return None
        allocated = row["allocated_r"]
        return (str(version), str(digest), 0.0 if allocated is None else float(allocated))

    def read_ready_intents(self) -> Tuple[EntryIntent, ...]:
        """Return the durable outbox intents still awaiting consumption (READY).

        Ordered by ``created_at`` then ``intent_id`` so the order lane consumes emitted
        intents in a stable, oldest-first sequence. A malformed row is atomically moved to
        ``QUARANTINED`` and retained verbatim for audit; it is never retried on every tick and it
        cannot prevent unrelated valid intents from reaching the order lane.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT intent_id, intent_json
                FROM intents
                WHERE state = ?
                ORDER BY created_at, intent_id
                """,
                (INTENT_READY,),
            ).fetchall()
            ready: list[EntryIntent] = []
            for row in rows:
                try:
                    ready.append(deserialize_intent(row["intent_json"]))
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                    updated = connection.execute(
                        "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                        (INTENT_QUARANTINED, row["intent_id"], INTENT_READY),
                    ).rowcount
                    if updated != 1:
                        raise RuntimeError(
                            "READY intent quarantine lost CAS for " + row["intent_id"]
                        )
                    _LOG.error(
                        "scenario_store: quarantined unreadable READY intent %s (%s)",
                        row["intent_id"],
                        error,
                    )
            connection.execute("COMMIT")
            return tuple(ready)
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def mark_consumed(self, intent_id: str) -> bool:
        """Compare-and-swap one outbox intent READY → CONSUMED.

        Returns True only when a READY row transitioned (exactly-once consumption); a
        second call, or a missing/already-consumed intent, returns False.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE intents
                SET state = ?
                WHERE intent_id = ? AND state = ?
                """,
                (INTENT_CONSUMED, intent_id, INTENT_READY),
            ).rowcount
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def resolve_intent(
        self,
        intent_id: str,
        *,
        event_kind: EntryEventType,
        occurred_at: datetime,
        reason: Optional[str] = None,
    ) -> bool:
        """Atomically consume a zero-exposure intent and terminalize its owning leg.

        The watch handoff writes ``INTENT_EMITTED + READY`` atomically; its zero-exposure order
        outcomes must close that same pair atomically. Otherwise a consumed intent leaves an
        ``INTENT_EMITTED`` sibling that blocks a renewed setup until maintenance reaps it.

        Only reducer-supported zero-exposure outcomes are accepted. Filled/partial outcomes keep
        using ``mark_consumed`` because their open shadow position is the durable liveness owner.
        """
        _require_aware(occurred_at, "occurred_at")
        allowed = {
            EntryEventType.RISK_DENIED: LegState.RISK_DENIED,
            EntryEventType.INVALIDATED: LegState.INVALIDATED,
            EntryEventType.EXPIRED: LegState.EXPIRED,
        }
        if event_kind not in allowed:
            raise ValueError("intent resolution event must be a zero-exposure terminal event")
        connection = self._connect()
        runtime_written = committed = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            intent_row = connection.execute(
                "SELECT intent_json, state FROM intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
            if intent_row is None or intent_row["state"] != INTENT_READY:
                connection.execute("COMMIT")
                return False
            intent = deserialize_intent(intent_row["intent_json"])
            leg_row = connection.execute(
                "SELECT runtime_json, revision FROM scenario_legs "
                "WHERE scenario_id = ? AND leg_id = ?",
                (intent.scenario_id, intent.leg_id),
            ).fetchone()
            if leg_row is None:
                # Legacy/out-of-band orphan: there is no lifecycle row left to strand. Do not
                # let one stale READY row stop the global entry lane; consume the proven
                # zero-exposure disposition and retain an explicit error log.
                updated_intent = connection.execute(
                    "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                    (INTENT_CONSUMED, intent_id, INTENT_READY),
                ).rowcount
                if updated_intent != 1:
                    raise RuntimeError("orphan intent resolution lost READY consume CAS")
                _LOG.error(
                    "scenario_store: consumed zero-exposure orphan READY intent %s "
                    "(%s/%s)",
                    intent_id,
                    intent.scenario_id,
                    intent.leg_id,
                )
                connection.execute("COMMIT")
                return True
            runtime = deserialize_runtime(leg_row["runtime_json"])
            revision = int(leg_row["revision"])
            if runtime.revision != revision:
                raise LegRevisionMismatch(
                    f"leg revision mismatch: column={revision} runtime={runtime.revision} "
                    f"(scenario={intent.scenario_id} leg={intent.leg_id})"
                )
            target_state = allowed[event_kind]
            if runtime.state is not target_state:
                event = EntryEvent(
                    event_id=f"intent-resolution:{intent_id}:{event_kind.value}",
                    scenario_id=intent.scenario_id,
                    leg_id=intent.leg_id,
                    kind=event_kind,
                    revision=revision + 1,
                    occurred_at=occurred_at,
                )
                resolved = reduce_leg(runtime, event)
                updated_leg = connection.execute(
                    "UPDATE scenario_legs SET runtime_json = ?, revision = ? "
                    "WHERE scenario_id = ? AND leg_id = ? AND revision = ?",
                    (
                        serialize_runtime(resolved),
                        resolved.revision,
                        intent.scenario_id,
                        intent.leg_id,
                        revision,
                    ),
                ).rowcount
                if updated_leg != 1:
                    raise RuntimeError("intent resolution lost owning-leg CAS")
                # U3: the WHY rides the permanent receipt (``disposition_reason``) — the leg
                # terminal alone could never say WHICH premise axis cancelled the intent, and a
                # WARNING in a rotating log is not durable evidence (§3-O②).
                self._record_leg_runtime_receipt(
                    connection, resolved, disposition_reason=reason
                )
                runtime_written = True
            updated_intent = connection.execute(
                "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                (INTENT_CONSUMED, intent_id, INTENT_READY),
            ).rowcount
            if updated_intent != 1:
                raise RuntimeError("intent resolution lost READY consume CAS")
            connection.execute("COMMIT")
            committed = True
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
            if committed and runtime_written:
                self._seal_leg_runtime_receipts_soft()

    def reap_intents(
        self,
        now: datetime,
        *,
        protected_intent_ids: "frozenset[str] | None" = None,
    ) -> int:
        """Delete outbox intents that are done or stale, capping the intents table.

        Mirrors ``reap_expired`` / ``reap_expired_reservations`` (BEGIN IMMEDIATE, row
        deletion). Two disjoint reap classes:

          * CONSUMED — the order lane finished with this intent (``mark_consumed`` CAS
            landed); the row is history and can be pruned.
          * READY but past its ``expires_at`` — an intent the order lane never consumed
            (persistently risk-denied, structurally un-tradeable, or simply outlived its
            window). It can no longer arm a fresh entry (06 denies a stale intent), so the
            durable row is pruned rather than left to accumulate. Expiry lives inside the
            serialized intent (there is no expiry column), so a READY row is deserialized to
            read ``expires_at``; a CONSUMED row is pruned without deserializing.

        ``protected_intent_ids`` are READY intents whose entry already FILLED but whose stop
        protection is not yet credited (a crash in the fill->protection window). They are the
        only recovery material for a later ``_place_protection``, so an expiry-passing one is
        PRESERVED rather than pruned — otherwise the reaper would strand an unprotected
        shadow position forever. A CONSUMED protected intent is still prunable (its lane
        finished); the guard covers the READY class only.

        This is the frame-independent bound the I-3c judgment ("intent 증폭 ... TTL 상한")
        assigned to the durable outbox — deletion, not a status flip, is what caps growth.
        """
        _require_aware(now, "now")
        protected = protected_intent_ids or frozenset()
        connection = self._connect()
        runtime_written = committed = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT intent_id, intent_json, state FROM intents"
            ).fetchall()
            doomed = []
            for row in rows:
                if row["state"] == INTENT_CONSUMED:
                    doomed.append(row["intent_id"])
                    continue
                if row["state"] == INTENT_READY:
                    try:
                        intent = deserialize_intent(row["intent_json"])
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                        updated = connection.execute(
                            "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                            (INTENT_QUARANTINED, row["intent_id"], INTENT_READY),
                        ).rowcount
                        if updated != 1:
                            raise RuntimeError(
                                "READY intent quarantine lost CAS in intent reap"
                            )
                        _LOG.error(
                            "scenario_store: quarantined unreadable READY intent %s during "
                            "intent reap (%s)",
                            row["intent_id"],
                            error,
                        )
                        continue
                    if row["intent_id"] in protected:
                        # A filled-but-unprotected entry: keep it so a later tick can place
                        # the deferred stop (an unprotected shadow position must never be
                        # stranded by the TTL reaper).
                        continue
                    expires_at = intent.expires_at
                    _require_aware(expires_at, "stored intent expires_at")
                    if expires_at <= now:
                        leg_row = connection.execute(
                            "SELECT runtime_json, revision FROM scenario_legs "
                            "WHERE scenario_id = ? AND leg_id = ?",
                            (intent.scenario_id, intent.leg_id),
                        ).fetchone()
                        if leg_row is not None:
                            expired_runtime = None
                            try:
                                runtime = deserialize_runtime(leg_row["runtime_json"])
                                revision = int(leg_row["revision"])
                                if (
                                    runtime.scenario_id != intent.scenario_id
                                    or runtime.leg_id != intent.leg_id
                                    or runtime.revision != revision
                                ):
                                    raise ValueError("expired intent owning-leg identity mismatch")
                                # A watcher/order-lane zero-exposure terminal fact may win just
                                # before the intent TTL. Preserve that causal disposition and reap
                                # only the READY outbox row; forcing EXPIRED over INVALIDATED or
                                # RISK_DENIED is both an illegal FSM transition and false evidence.
                                if runtime.state not in _REPLACEABLE_TERMINAL_LEG_STATES:
                                    expired = reduce_leg(
                                        runtime,
                                        EntryEvent(
                                            event_id=f"intent-expiry:{row['intent_id']}",
                                            scenario_id=intent.scenario_id,
                                            leg_id=intent.leg_id,
                                            kind=EntryEventType.EXPIRED,
                                            revision=revision + 1,
                                            occurred_at=now,
                                        ),
                                    )
                                    updated_leg = connection.execute(
                                        "UPDATE scenario_legs SET runtime_json = ?, revision = ? "
                                        "WHERE scenario_id = ? AND leg_id = ? AND revision = ?",
                                        (
                                            serialize_runtime(expired),
                                            expired.revision,
                                            intent.scenario_id,
                                            intent.leg_id,
                                            revision,
                                        ),
                                    ).rowcount
                                    if updated_leg != 1:
                                        raise RuntimeError("intent expiry lost owning-leg CAS")
                                    expired_runtime = expired
                            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                                updated = connection.execute(
                                    "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                                    (INTENT_QUARANTINED, row["intent_id"], INTENT_READY),
                                ).rowcount
                                if updated != 1:
                                    raise RuntimeError("expired intent quarantine lost CAS")
                                _LOG.error(
                                    "scenario_store: quarantined expired READY intent %s due "
                                    "to corrupt owning leg (%s)",
                                    row["intent_id"],
                                    error,
                                )
                                continue
                            if expired_runtime is not None:
                                # Outside corrupt-row quarantine: clock/receipt failure must
                                # roll back the entire runtime + outbox transaction.
                                self._record_leg_runtime_receipt(connection, expired_runtime)
                                runtime_written = True
                        doomed.append(row["intent_id"])
            for intent_id in doomed:
                connection.execute(
                    "DELETE FROM intents WHERE intent_id = ?", (intent_id,)
                )
            connection.execute("COMMIT")
            committed = True
            return len(doomed)
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
            if committed and runtime_written:
                self._seal_leg_runtime_receipts_soft()

    def reap_hypothesis_sets(
        self,
        now: datetime,
        *,
        retention_seconds: float = _HYPOTHESIS_SET_RETENTION_SECONDS,
        max_delete: Optional[int] = _HYPOTHESIS_SET_REAP_MAX_PER_TICK,
    ) -> int:
        """Prune the ``hypothesis_sets`` journal past its retention window. Append-only otherwise.

        ``record_hypotheses`` appends a row per symbol whenever the set's digest changes, and
        nothing ever deleted one — an unbounded table, the same shape as the 26k-row ``scenarios``
        accumulation the Layer-0 sweep exists for.

        THE ROW THAT IS NEVER REAPED is the newest per symbol, whatever its age. That single row is
        what an open episode is referenced BY: ``read_hypotheses`` returns it, ``build_hypothesis_set``
        continues its episodes from it (clocks, terminal states, declaration lineage), the updater
        continues its ledger, and ``record_hypotheses`` CASes against its ``set_digest``. Deleting
        it would restart every live episode with an empty ledger and let a TERMINAL one be reborn —
        so the runtime's live state is preserved by construction, with no protect-set to pass in and
        keep in sync. Older rows are pure history (the Desk timeline) and are what retention trims.

        NEWEST-BY-SEQ vs NEWEST-VISIBLE. ``read_hypotheses`` resolves the newest row whose
        ``as_of``/``written_at``/``visible_at`` are all at or before its cutoff, which for a
        historical cutoff is NOT ``MAX(seq)``. Keeping only ``MAX(seq)`` would therefore be unsound
        on its own — but it is not on its own: the delete is additionally filtered to rows older
        than ``retention_seconds``, so the two rules together keep ``MAX(seq)`` plus EVERY row
        inside the retention window. The runtime always reads at ~now, and any row it could resolve
        at ~now is seconds old, i.e. 30 days inside retention — so the row it reads is always
        retained, whether or not it is ``MAX(seq)`` (an unsealed crash-window row is covered by the
        same two rules: ``MAX(seq)`` if it is newest, retention otherwise). What a reap CAN shorten
        is a Desk query with a cutoff older than the retention window, which is display history, not
        a CAS baseline. ``test_hypothesis_reaper_keeps_every_row_the_runtime_could_resolve`` pins it.
        """
        _require_aware(now, "now")
        if not math.isfinite(retention_seconds) or retention_seconds <= 0:
            raise ValueError("hypothesis retention must be positive finite")
        if max_delete is not None and (type(max_delete) is not int or max_delete < 1):
            raise ValueError("hypothesis reap cap must be a positive int")
        cutoff = _evidence_time_us(now - timedelta(seconds=retention_seconds), "retention cutoff")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            # ``seq`` is the AUTOINCREMENT insert order, so "newest per symbol" is MAX(seq). All
            # three keep-rules are read inside the same write transaction as the delete, so a
            # concurrent append cannot make the row we decided to keep stale.
            keep = set()
            for query, parameters in (
                # (a) The newest row per symbol, at any age: the runtime's live episode state and
                #     the next write's CAS baseline.
                ("SELECT MAX(seq) FROM hypothesis_sets GROUP BY symbol", ()),
                # (b) The newest row per symbol BEFORE the window: a cutoff inside retention is
                #     answered by the last write preceding it, so the row immediately before the
                #     window is part of the window's history, not history to trim. Without this,
                #     day0=A / day40=B reaped at day40 left a read at day20 — inside a 30-day
                #     retention — returning nothing at all (astra A4 item 3).
                ("SELECT MAX(seq) FROM hypothesis_sets WHERE as_of_us < ? GROUP BY symbol",
                 (cutoff,)),
                # (c) The newest SEALED row per symbol: between a crash and the next seal the
                #     newest row is invisible to every read, so (a) alone would leave sealed reads
                #     empty. Keeping this one costs a single row and removes that window.
                ("SELECT MAX(seq) FROM hypothesis_sets WHERE visible_at_us IS NOT NULL "
                 "GROUP BY symbol", ()),
            ):
                keep.update(row[0] for row in connection.execute(query, parameters).fetchall()
                            if row[0] is not None)
            doomed = [row[0] for row in connection.execute(
                "SELECT seq FROM hypothesis_sets WHERE as_of_us < ? ORDER BY seq",
                (cutoff,)).fetchall() if row[0] not in keep]
            if max_delete is not None:
                doomed = doomed[:max_delete]
            for seq in doomed:
                connection.execute("DELETE FROM hypothesis_sets WHERE seq = ?", (seq,))
            connection.execute("COMMIT")
            return len(doomed)
        except Exception:
            # Same guard as ``reap_expired``: only roll back a transaction that actually began, or
            # a BEGIN IMMEDIATE that lost the write lock masks its own "database is locked" cause.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_expired(
        self,
        now: datetime,
        *,
        protected_scenario_ids: Optional[frozenset[str]] = None,
    ) -> int:
        """Delete scenarios (and their legs) whose TTL has lapsed.

        Row deletion — not a status flip — is what caps the ``seen_event_ids`` growth
        carried inside each leg runtime. ``protected_scenario_ids`` is never reaped even when
        expired: a scenario with a live shadow position must survive so the exit/manage lanes
        can still read its SL/TP/invalidation spec (its deletion would strand the open
        position's protective reconstruction and management).
        """
        _require_aware(now, "now")
        protected = protected_scenario_ids or frozenset()
        # Normalize to UTC so both sides of the lexical filter share the ``+00:00`` offset that
        # ``write_candidate`` stores (see the invariant locked there).
        now_iso = now.astimezone(timezone.utc).isoformat()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            # Only rows already past their stored expiry are reap candidates. Filtering in SQL
            # (index-backed via ``idx_scenarios_expires_at``) — instead of fetching EVERY row
            # and parsing its timestamp in Python — keeps the BEGIN IMMEDIATE write-lock hold
            # proportional to what is actually deleted, not to the whole (unbounded) table. This
            # is the fix for the live starvation: a no-clock-expiry setup stores
            # ``_NO_CLOCK_EXPIRY_SENTINEL`` (year 9999), and those accumulate without bound
            # (nothing reaps them), so the pre-filter's old full scan grew to tens of thousands
            # of rows and held the lock ~1s uncontended (far longer under scan-thread GIL load),
            # timing out every concurrent ``write_candidate``. Both sides are UTC ``+00:00``
            # isoformat (enforced at the write boundary), so ISO-8601 lexical order == chronological
            # order and the SQL ``<=`` set EQUALS the true expired set (the sentinel's 9999 is never
            # ``<= now`` → correctly excluded); the Python re-check below stays the AUTHORITY on the
            # exact per-row decision, so a microsecond-boundary row merely reaps one tick later —
            # reaping is cleanup, never time-critical, and never reaps early.
            rows = connection.execute(
                "SELECT scenario_id, expires_at FROM scenarios WHERE expires_at <= ?",
                (now_iso,),
            ).fetchall()
            expired = []
            for row in rows:
                if row["scenario_id"] in protected:
                    continue
                expires_at = datetime.fromisoformat(row["expires_at"])
                _require_aware(expires_at, "stored expires_at")
                if expires_at <= now:
                    expired.append(row["scenario_id"])
            from auto_trade.storage.trade_campaign_ledger import archive_campaign_episodes
            seal_campaign = archive_campaign_episodes(connection, expired, clock=self._knowledge_clock)
            for scenario_id in expired:
                connection.execute(
                    "DELETE FROM scenario_legs WHERE scenario_id = ?", (scenario_id,)
                )
                connection.execute(
                    "DELETE FROM scenarios WHERE scenario_id = ?", (scenario_id,)
                )
            connection.execute("COMMIT")
            if seal_campaign:
                self._seal_campaign_archives_soft()
            return len(expired)
        except Exception:
            # Guard the ROLLBACK: when ``BEGIN IMMEDIATE`` itself failed (SQLITE_BUSY — the write
            # lock was held past ``timeout`` by another writer), NO transaction is active, and an
            # unconditional ROLLBACK raises "cannot rollback - no transaction is active", MASKING
            # the real "database is locked" cause. Only roll back a transaction that actually began.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_dead_scenarios(
        self,
        now: datetime,
        *,
        protected_scenario_ids: Optional[frozenset[str]] = None,
        grace_seconds: float = _DEAD_SCENARIO_REAP_GRACE_SECONDS,
        batch_size: int = 500,
        max_delete: Optional[int] = None,
    ) -> int:
        """Delete scenarios that can no longer produce a NEW entry and hold no live position.

        The Layer-0 sweep for the no-clock-expiry accumulation ``reap_expired`` cannot reach (see
        the module note): a state-based reaper, not a clock one. A scenario is KEPT — never reaped —
        when ANY of these hold, and reaped only when NONE do:

          (A) **Protected** — ``scenario_id in protected_scenario_ids``. A live shadow position's
              scenario supplies its SL/TP/invalidation/thesis to the 08 manage lane and the boot
              orphan-stop reconstruction (manage_execution.py:901,3128); deleting it strands that
              position on a mark-only bracket. Pass the SAME set the clock reaper protects
              (``effect_store.open_position_scenario_ids()``) so both lanes share one SSOT.
          (B) **Watchable** — a non-ADD leg is in ``_WATCHABLE_LEG_STATE_VALUES`` ({WAITING,
              APPROACHING, ARMED}); the watch lane can still arm a fresh entry from it. ADD rungs are
              excluded (they sit WAITING until the manage lane fires them and only matter under an
              open position, already covered by (A)).
          (C) **Order in flight** — a READY intent in the outbox references this ``scenario_id``. It
              can still FILL and open a position. The order lane marks an intent CONSUMED only AFTER
              the position row exists (entry_execution → record_execution → open_position_scenario_ids
              → mark_consumed), so at every instant of order processing EITHER a READY intent (C) OR
              an open position (A) covers the scenario — there is no strand window. Leg state alone is
              NOT a reliable resolution signal (the leg freezes at INTENT_EMITTED; its true fate lives
              in the intents/effect stores), which is exactly why this checks the intent, not the leg.
          (D) **Fresh** — the scenario's last activity (max of ``created_at`` and every leg's
              ``last_occurred_at``) is within ``grace_seconds``; the late-fill backstop above.

        The doomed set is computed on a READ connection (no write lock held during the O(table) scan
        — the very hold that starved ``write_candidate`` before the db-lock fix), then deleted in
        bounded batches under short ``BEGIN IMMEDIATE`` transactions, so the write-lock hold is
        proportional to what is deleted, never to the whole (initially unbounded) table.

        ``max_delete`` caps deletions PER CALL (the doomed set is still computed in full, but at most
        this many rows are removed). It bounds worst-case write-lock contention when a large backlog
        exists (e.g. the one-time 26k accumulation on first run): the reaper then drains the backlog
        over several maintenance ticks instead of one long lock-holding burst. It is NOT a silent
        truncation — the caller compares the returned count to the cap and logs a still-draining
        backlog. Steady-state reaps a handful of rows per cycle, well under any cap. ``None`` = no cap
        (the one-time prune script uses this, run with the bot stopped so contention is a non-issue).

        TOCTOU-safe by construction: a doomed scenario has no watchable leg (so the watch lane cannot
        advance/arm it), no READY intent (so no order can fill it into a position), and is past grace
        — it is inert between the lock-free read and the batched delete, so no re-check is needed. A
        scenario that opens a position mid-pass necessarily had a READY intent (C) and was therefore
        never doomed. Deletion — not a status flip — is what caps growth, mirroring ``reap_expired``.
        """
        _require_aware(now, "now")
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        if max_delete is not None and max_delete < 0:
            raise ValueError("max_delete must be non-negative or None")
        protected = protected_scenario_ids or frozenset()
        fresh_after = now - timedelta(seconds=grace_seconds)

        # ── compute the doomed set on a READ connection (no write lock) ──
        # Per-row isolation (mirrors the watch tick's per-leg fail-closed): a single malformed
        # candidate/runtime row, or a naive-tz timestamp, must NOT abort the whole pass and let the
        # table silently regrow. On any parse fault the affected scenario is KEPT (never reaped) —
        # fail-safe, exactly like the (A)–(D) keep conditions.
        read_conn = self._connect()
        try:
            ready_scenario_ids: set[str] = set()
            quarantine_intent_ids: list[str] = []
            for row in read_conn.execute(
                "SELECT intent_id, intent_json FROM intents WHERE state = ?", (INTENT_READY,)
            ).fetchall():
                try:
                    ready_scenario_ids.add(
                        deserialize_intent(row["intent_json"]).scenario_id
                    )
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                    quarantine_intent_ids.append(row["intent_id"])
                    _LOG.error(
                        "scenario_store: unreadable READY intent %s queued for quarantine "
                        "during dead-scenario reap (%s)",
                        row["intent_id"],
                        error,
                    )
            scenario_rows = read_conn.execute(
                "SELECT scenario_id, candidate_json, created_at FROM scenarios "
                "WHERE status = ? ORDER BY created_at ASC, scenario_id ASC",
                (STATUS_ACTIVE,),
            ).fetchall()
            # leg_id → role/deadline and scenario birth, per active scenario. A watchable
            # runtime is live only until the immutable trigger deadline; otherwise a missed market
            # snapshot could leave WAITING/ARMED immortal even though the watcher can no longer
            # validly emit from it.
            roles_by_scenario: dict[str, dict[str, str]] = {}
            deadlines_by_scenario: dict[str, dict[str, datetime]] = {}
            activity_by_scenario: dict[str, datetime] = {}
            unreadable: set[str] = set()  # scenarios whose row/leg failed to parse → force KEEP
            for srow in scenario_rows:
                scenario_id = srow["scenario_id"]
                try:
                    payload = json.loads(srow["candidate_json"])
                    roles = {leg["leg_id"]: leg["role"] for leg in payload.get("legs", ())}
                    created = datetime.fromisoformat(srow["created_at"])
                    # Assert aware INSIDE the try: a naive-but-parseable timestamp would otherwise
                    # slip through here and raise at the ``<= fresh_after`` compare below (outside any
                    # guard), aborting the whole pass. Caught here → the scenario is kept (fail-safe).
                    _require_aware(created, "created_at")
                    scenario_expiry_raw = payload.get("expires_at")
                    scenario_expiry = (
                        None
                        if scenario_expiry_raw is None
                        else datetime.fromisoformat(scenario_expiry_raw)
                    )
                    if scenario_expiry is not None:
                        _require_aware(scenario_expiry, "scenario expires_at")
                    deadlines: dict[str, datetime] = {}
                    for leg in payload.get("legs", ()):
                        trigger = leg["trigger"]
                        not_before_raw = trigger.get("not_before")
                        reference = (
                            created
                            if not_before_raw is None
                            else datetime.fromisoformat(not_before_raw)
                        )
                        _require_aware(reference, "trigger not_before")
                        max_wait = float(trigger["max_wait_seconds"])
                        if not math.isfinite(max_wait) or max_wait <= 0.0:
                            raise ValueError("max_wait_seconds must be finite and positive")
                        deadline = reference + timedelta(seconds=max_wait)
                        if scenario_expiry is not None:
                            deadline = min(deadline, scenario_expiry)
                        deadlines[leg["leg_id"]] = deadline
                except (ValueError, TypeError, KeyError):
                    unreadable.add(scenario_id)  # corrupt/naive row — keep it (never reap)
                    continue
                roles_by_scenario[scenario_id] = roles
                deadlines_by_scenario[scenario_id] = deadlines
                activity_by_scenario[scenario_id] = created
            watchable_scenarios: set[str] = set()
            observed_leg_ids: dict[str, set[str]] = {
                scenario_id: set() for scenario_id in roles_by_scenario
            }
            for lrow in read_conn.execute(
                "SELECT scenario_id, leg_id, runtime_json, revision FROM scenario_legs"
            ).fetchall():
                scenario_id = lrow["scenario_id"]
                roles = roles_by_scenario.get(scenario_id)
                if roles is None:
                    continue  # leg of a non-active / already-gone / unreadable scenario — ignore
                try:
                    runtime = deserialize_runtime(lrow["runtime_json"])
                    if (
                        runtime.scenario_id != scenario_id
                        or runtime.leg_id != lrow["leg_id"]
                        or runtime.revision != int(lrow["revision"])
                    ):
                        raise ValueError("stored leg identity/revision mismatch")
                    occurred = runtime.last_occurred_at
                    _require_aware(occurred, "last_occurred_at")  # naive → keep (see above)
                    state = runtime.state.value
                except (ValueError, TypeError, KeyError):
                    # A leg we cannot read might be the one keeping the scenario alive — force KEEP.
                    unreadable.add(scenario_id)
                    continue
                observed_leg_ids[scenario_id].add(lrow["leg_id"])
                if occurred > activity_by_scenario[scenario_id]:
                    activity_by_scenario[scenario_id] = occurred
                deadline = deadlines_by_scenario[scenario_id].get(lrow["leg_id"])
                if deadline is None:
                    # Candidate/leg identity mismatch is an integrity defect local to this
                    # scenario. Keep it for inspection, but never let its KeyError abort cleanup
                    # for every unrelated row.
                    unreadable.add(scenario_id)
                    continue
                if (
                    roles.get(lrow["leg_id"]) != _ADD_ROLE_VALUE
                    and state in _WATCHABLE_LEG_STATE_VALUES
                    and now < deadline
                ):
                    watchable_scenarios.add(scenario_id)

            for scenario_id, expected in roles_by_scenario.items():
                if observed_leg_ids[scenario_id] != set(expected):
                    unreadable.add(scenario_id)

            doomed = [
                scenario_id
                for scenario_id in roles_by_scenario
                if scenario_id not in protected
                and scenario_id not in watchable_scenarios
                and scenario_id not in ready_scenario_ids
                and scenario_id not in unreadable
                and activity_by_scenario[scenario_id] <= fresh_after
            ]
            if quarantine_intent_ids:
                read_conn.execute("BEGIN IMMEDIATE")
                for intent_id in quarantine_intent_ids:
                    updated = read_conn.execute(
                        "UPDATE intents SET state = ? WHERE intent_id = ? AND state = ?",
                        (INTENT_QUARANTINED, intent_id, INTENT_READY),
                    ).rowcount
                    if updated not in (0, 1):
                        raise RuntimeError("READY intent quarantine updated multiple rows")
                read_conn.execute("COMMIT")
        finally:
            read_conn.close()

        # Cap deletions per call (a large backlog drains over several ticks, bounding lock
        # contention). The active-row query is explicitly oldest-first, so the cap deterministically
        # reaps the oldest dead rows first (never relying on SQLite's unspecified row order).
        if max_delete is not None and len(doomed) > max_delete:
            doomed = doomed[:max_delete]

        if not doomed:
            return 0

        # ── delete the doomed set in bounded batches (short write-lock holds) ──
        connection = self._connect()
        try:
            deleted = 0
            for start in range(0, len(doomed), batch_size):
                chunk = doomed[start : start + batch_size]
                placeholders = ",".join("?" * len(chunk))
                connection.execute("BEGIN IMMEDIATE")
                from auto_trade.storage.trade_campaign_ledger import archive_campaign_episodes
                seal_campaign = archive_campaign_episodes(connection, chunk, clock=self._knowledge_clock)
                connection.execute(
                    f"DELETE FROM scenario_legs WHERE scenario_id IN ({placeholders})",
                    chunk,
                )
                removed = connection.execute(
                    f"DELETE FROM scenarios WHERE scenario_id IN ({placeholders})",
                    chunk,
                ).rowcount
                connection.execute("COMMIT")
                if seal_campaign:
                    self._seal_campaign_archives_soft()
                # Count rows ACTUALLY removed, not chunk length: the watch-lane clock reaper shares
                # this protect-set SSOT and may have deleted a genuinely-dead row first, so an
                # already-gone id must not inflate the count (which the caller compares to the cap).
                deleted += removed if removed >= 0 else 0
            return deleted
        except Exception:
            # Same ROLLBACK guard the other mutators use: a failed ``BEGIN IMMEDIATE`` (SQLITE_BUSY)
            # leaves no active transaction, so an unconditional ROLLBACK would mask the real cause.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()


__all__ = [
    "INTENT_CONSUMED",
    "INTENT_QUARANTINED",
    "INTENT_READY",
    "SqliteScenarioStore",
    "StoredLeg",
    "StoredScenario",
    "deserialize_candidate",
    "deserialize_intent",
    "deserialize_runtime",
    "deserialize_validation",
    "serialize_candidate",
    "serialize_intent",
    "serialize_runtime",
    "serialize_validation",
    "read_entry_evidence",
    "validate_entry_evidence",
    "entry_declaration_denial",
    "EntryDeclarationInvalid",
]
