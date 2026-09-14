"""Shared fakes for the I-2 scan-pipeline tests (no network — canned public GETs).

``FakeScanTransport`` implements the injected ``PublicRestTransport`` Protocol with
recorded requests: field endpoints return canned bodies, and ``/fapi/v1/klines`` is
synthesized per (interval, limit) so all five timeframes get correctly-spaced bars from a
single transport. ``fake_firing_assembly`` builds a minimal ``WeaponAssembly`` whose one
active weapon deterministically fires, so the scan pipeline can be exercised end-to-end
without depending on a real weapon's market-data trigger.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Dict, FrozenSet, List, Optional, Tuple
from urllib.parse import parse_qsl, urlsplit

from auto_trade.app.loops.scan_loop import _derive_fetch_limits
from auto_trade.storage.market_data import PublicRestRequest
from auto_trade.market_data.models import Timeframe, timeframe_seconds
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource,
    DEPTH_PATH,
    FUNDING_RATE_HISTORY_PATH,
    FUNDING_RATE_INFO_PATH,
    GLOBAL_LSR_PATH,
    OPEN_INTEREST_HIST_PATH,
    KLINES_PATH,
    OPEN_INTEREST_PATH,
    PREMIUM_INDEX_PATH,
    TAKER_RATIO_PATH,
    TOP_ACCOUNT_LSR_PATH,
    TOP_LSR_PATH,
)
from auto_trade.setup.blueprint import (
    AnchorContract,
    BlueprintCannotMaterialize,
    ScenarioBlueprint,
)
from auto_trade.setup.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import EvidenceGroup, SignalDetection, Side
from auto_trade.strategies.registry import StrategyRegistry
from auto_trade.strategies.spec import StrategySpec, StrategyState

from tests.auto_trade.weapon_fixtures import assembly


# Per-tick kline fetch window, derived once from the real arsenal (the same values
# ScanPipeline injects into capture). Tests inject this so capture stays layer-clean.
SCAN_FETCH_LIMITS = _derive_fetch_limits(assembly())


BASE = datetime(2026, 7, 18, 12, 0, 0, tzinfo=timezone.utc)  # aligned to 3m/5m/15m/1h/4h
BASE_MS = int(BASE.timestamp() * 1000)
BUCKET_MS = int((BASE - timedelta(minutes=5)).timestamp() * 1000)
RECEIVED_MONOTONIC = 5000.0
CLOCK_MONOTONIC = 5001.0
BASE_PRICE = 64000.0


def clock() -> Tuple[datetime, float]:
    return BASE, CLOCK_MONOTONIC


def _response(body: str, *, status: int = 200, headers=()) -> TransportResponse:
    return TransportResponse(
        status_code=status,
        body=body,
        headers=tuple(headers),
        received_time=BASE,
        received_monotonic=RECEIVED_MONOTONIC,
    )


def _premium_body(*, funding: float = 0.0001) -> str:
    return json.dumps(
        {"markPrice": f"{BASE_PRICE}", "lastFundingRate": f"{funding}", "time": BASE_MS}
    )


def _open_interest_body() -> str:
    return json.dumps({"openInterest": "12345.6", "time": BASE_MS})


def _ratio_body(value: float, key: str) -> str:
    return json.dumps([{key: f"{value}", "timestamp": BUCKET_MS}])


def synthetic_kline_rows(interval: str, limit: int) -> List[list]:
    """``limit`` strictly-increasing klines ending in a still-forming bar (open_time =
    BASE, close_time = BASE + interval > captured_at), so the builder truncates it."""
    seconds = timeframe_seconds(Timeframe(interval))
    step = timedelta(seconds=seconds)
    anchor = BASE - (limit - 1) * step
    rows: List[list] = []
    for index in range(limit):
        open_time = anchor + index * step
        open_ms = int(open_time.timestamp() * 1000)
        price = BASE_PRICE * (1.0 + 0.0005 * math.sin(index / 5.0))
        rows.append(
            [
                open_ms,
                f"{price * 0.9995}",
                f"{price * 1.001}",
                f"{price * 0.999}",
                f"{price}",
                f"{100.0 + index}",
            ]
        )
    return rows


class FakeScanTransport:
    """Injected fake transport: canned field bodies + synthesized per-TF klines."""

    def __init__(
        self,
        *,
        funding: float = 0.0001,
        fail_paths: FrozenSet[str] = frozenset(),
        cooldown_paths: FrozenSet[str] = frozenset(),
        raise_on_symbol_path: Optional[Tuple[str, str]] = None,
    ) -> None:
        # raise_on_symbol_path = (symbol_substring, path) -> raise a network-style error
        # for that symbol/path to exercise per-symbol isolation.
        # cooldown_paths -> return HTTP 429 (source raises CooldownRequired).
        self._fail_paths = fail_paths
        self._cooldown_paths = cooldown_paths
        self._raise_on = raise_on_symbol_path
        self.requests: List[PublicRestRequest] = []
        self._field_bodies: Dict[str, str] = {
            PREMIUM_INDEX_PATH: _premium_body(funding=funding),
            FUNDING_RATE_HISTORY_PATH: json.dumps(
                [
                    {
                        "symbol": "BTCUSDT",
                        # Latest completed settlement precedes the scan/open instant.  A fact at
                        # exactly BASE would make the synthetic entry share a boundary whose
                        # venue-side before/after ordering the fixture cannot prove.
                        # Offset the last exact settlement from the synthetic entry instant.  This
                        # fixture does not model venue ordering for an entry that lands on the same
                        # millisecond as a funding boundary; the next projected 8h boundary must be
                        # strictly after the round-trip close.
                        "fundingTime": BASE_MS - 1 * 60 * 60 * 1000,
                        "fundingRate": f"{funding}",
                        "markPrice": f"{BASE_PRICE}",
                    }
                ]
            ),
            # An empty successful fundingInfo response means the venue-default 8h cadence.
            FUNDING_RATE_INFO_PATH: "[]",
            OPEN_INTEREST_PATH: _open_interest_body(),
            GLOBAL_LSR_PATH: _ratio_body(1.6, "longShortRatio"),
            TAKER_RATIO_PATH: _ratio_body(1.05, "buySellRatio"),
            # U4: capture 가 매 틱 한 번 부르는 OI 이력 창(openInterestHist). 한 행이라
            # 변화율은 표본 부족으로 결측이 되고, 기존 필드 판정은 그대로다.
            OPEN_INTEREST_HIST_PATH: json.dumps(
                [
                    {
                        "symbol": "BTCUSDT",
                        "sumOpenInterest": "1234.5",
                        "sumOpenInterestValue": "79000000.0",
                        "timestamp": BUCKET_MS,
                    }
                ]
            ),
            TOP_LSR_PATH: _ratio_body(1.48, "longShortRatio"),
            # D-3: capture 의 positioning_fields 가 매 틱 부르는 세 번째 ratio 경로
            # (top-trader ACCOUNT 비율). 한 행짜리 창이라 파생쌍은 baseline 부족으로
            # 결측이 되고, 그 결과 기존 필드 판정은 그대로다.
            TOP_ACCOUNT_LSR_PATH: _ratio_body(1.52, "longShortRatio"),
            DEPTH_PATH: json.dumps(
                {
                    "lastUpdateId": 42,
                    "bids": [["63999.0", "2.0"], ["63995.0", "1.0"]],
                    "asks": [["64001.0", "1.0"], ["64005.0", "1.0"]],
                }
            ),
        }

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        self.requests.append(request)
        split = urlsplit(request.url)
        path = split.path
        query = dict(parse_qsl(split.query))
        if self._raise_on is not None:
            symbol_substr, target_path = self._raise_on
            if path == target_path and query.get("symbol", "").find(symbol_substr) >= 0:
                raise ConnectionError("synthetic transport failure")
        if path in self._cooldown_paths:
            return _response("", status=429)
        if path in self._fail_paths:
            return _response("", status=500)
        if path == KLINES_PATH:
            rows = synthetic_kline_rows(query["interval"], int(query["limit"]))
            return _response(json.dumps(rows))
        return _response(self._field_bodies[path])


def fake_source(**kwargs) -> BinancePublicRestSource:
    return BinancePublicRestSource(transport=FakeScanTransport(**kwargs))


@dataclass(frozen=True)
class FakeFiringDetector:
    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup
    side: Side
    produced_anchor_kinds: FrozenSet[str] = frozenset()

    def evaluate(self, context: DetectionContext) -> SignalDetection:
        return SignalDetection(
            detector_id=self.detector_id,
            strategy_id=self.strategy_id,
            symbol=context.snapshot.symbol,
            side=self.side,
            evidence_group=self.evidence_group,
            strength=0.8,
            reliability=0.8,
            observed_at=context.evaluated_at,
            expires_at=context.evaluated_at + timedelta(minutes=30),
            frame_id=context.snapshot.frame_id,
            facts={"fired": True},
            reason="fake fired",
        )


class UnsatisfiableAnchorBlueprint(ScenarioBlueprint):
    """Materializes never — its anchor contract requires a kind the level book never
    emits, so ``materialize_scenario`` DEFERs at the anchor check (before ``materialize``
    is called), giving a deterministic non-MATERIALIZED path through the boundary."""

    declared_trigger_keys = frozenset({("break", "close")})
    declared_invalidation_rules = frozenset({"close_break"})

    def materialize(
        self, opinion, level_book, snapshot, *, target_policy=None
    ):  # pragma: no cover - unreachable
        raise BlueprintCannotMaterialize("unreachable_materialize", defer=True)


@dataclass(frozen=True)
class FakeRaisingDetector:
    """Detector that raises inside ``evaluate`` to exercise per-weapon fail-closed
    isolation — one weapon's exception must abstain only that weapon, never abort the
    whole symbol."""

    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup
    side: Side
    produced_anchor_kinds: FrozenSet[str] = frozenset()

    def evaluate(self, context: DetectionContext) -> SignalDetection:
        raise RuntimeError("synthetic weapon evaluation failure")


class SatisfiableAnchorBlueprint(ScenarioBlueprint):
    """Materializes a valid ScenarioCandidate deterministically — its anchor contract
    requires the ``vpvr_poc`` kind the synthetic level book always emits, so
    ``materialize_scenario`` reaches MATERIALIZED (the counter path the e2e test locks)."""

    declared_trigger_keys = frozenset({("reclaim", "close")})
    declared_invalidation_rules = frozenset({"close_below"})

    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        created = snapshot.captured_at
        leg = LegSpec(
            leg_id="leg-1",
            role=LegRole.LEG1,
            anchor_id="poc-anchor",
            # U13: 좌표를 합성 테이프의 실제 스케일에 맞춘다. 구 판은 진입 [63000, 64000] ·
            # 스톱 62000 = **3.1% 스톱**(합성 15m/1h ATR 의 15 배)이라 어떤 무기도 내지 않는
            # 기하였고, 구조-스탑 관문이 붙자 그 비현실성이 ``stop_beyond_reach`` 로 드러났다.
            # 이제 진입은 테이프 바로 위, 스톱은 0.3%(~1.5 ATR)이며 sine 테이프의 확정 피벗이
            # 그 아래를 받친다 — e2e 가 **프로덕션 경로 전부**(U13 + U12 포함)를 지난다.
            band=PriceBand(
                low=BASE_PRICE * 0.9995, high=BASE_PRICE, reference=BASE_PRICE * 0.9995
            ),
            trigger=TriggerSpec(
                event="reclaim", confirmation="close", max_wait_seconds=3600
            ),
            allocation_frac=1.0,
            on_fail="abort",
        )
        return ScenarioCandidate(
            scenario_id="scn-1",
            input_digest="digest-1",
            strategy_id=opinion.strategy_id,
            blueprint_id=self.blueprint_id,
            blueprint_version=self.version,
            opinion_id=opinion.opinion_id,
            frame_id=opinion.frame_id,
            symbol=opinion.symbol,
            side=opinion.side,
            style=opinion.style,
            created_at=created,
            expires_at=created + timedelta(hours=1),
            legs=(leg,),
            invalidation=InvalidationSpec(
                anchor_id="poc-anchor",
                boundary=BASE_PRICE * 0.997,
                observation_rule="close_below",
                noise_buffer=10.0,
            ),
            payoff=PayoffPlan(
                targets=(
                    TargetSpec(
                        target_id="t1",
                        anchor_id="target-anchor",
                        band=PriceBand(
                            low=BASE_PRICE * 1.010,
                            high=BASE_PRICE * 1.012,
                            reference=BASE_PRICE * 1.011,
                        ),
                        exit_frac=1.0,
                    ),
                ),
                runner_policy="none",
                max_holding_seconds=3600,
            ),
            allocation=AllocationPlan(
                leg_fractions={LegRole.LEG1: 1.0}, add_reserve_frac=0.0, reason="full"
            ),
            thesis_plan=ThesisPlan(
                thesis_id="th-1",
                claim="poc magnet reclaim",
                evidence_refs=("vpvr_poc",),
                disqualifiers=("none",),
                eligibility_conditions=("healthy",),
                geometry_refs=("leg-1",),
                expected_path="reclaim_and_run",
                invalidation_ref="close_below",
            ),
        )


def _fake_spec(strategy_id: str, detector_id: str, blueprint_id: str, *, family: str):
    return StrategySpec(
        strategy_id=strategy_id,
        label="Fake",
        family=family,
        variant="fake_variant",
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        style="swing",
        detector_ids=(detector_id,),
        blueprint_id=blueprint_id,
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
        supported_sides=frozenset({Side.LONG}),
    )


def _fake_assembly(specs, detectors, blueprints):
    strategy_registry = StrategyRegistry(
        specs=tuple(specs),
        blueprint_ids=frozenset(spec.blueprint_id for spec in specs),
        revision=1,
    )
    return replace(
        assembly(),
        strategy_registry=strategy_registry,
        blueprint_registry=BlueprintRegistry(blueprints),
        detectors={detector.detector_id: detector for detector in detectors},
    )


def _unsatisfiable_blueprint(blueprint_id: str, owner_strategy_id: str):
    return UnsatisfiableAnchorBlueprint(
        blueprint_id=blueprint_id,
        version=1,
        owner_strategy_id=owner_strategy_id,
        supported_sides=frozenset({Side.LONG}),
        anchor_contract=AnchorContract(all_of=frozenset({"nonexistent_anchor"})),
    )


def fake_firing_assembly(*, side: Side = Side.LONG, family: str = "pilot_family"):
    spec = _fake_spec("fake_strat", "fake_det", "FAKE_BP_V1", family=family)
    detector = FakeFiringDetector(
        detector_id="fake_det",
        strategy_id="fake_strat",
        evidence_group=EvidenceGroup.STRUCTURE,
        side=side,
    )
    blueprint = _unsatisfiable_blueprint("FAKE_BP_V1", "fake_strat")
    return _fake_assembly((spec,), (detector,), [blueprint])


def fake_materializing_assembly(*, family: str = "pilot_family"):
    """One weapon that fires LONG and materializes (satisfiable anchor + valid geometry),
    so the scan lane exercises the MATERIALIZED branch and materializer pass-through."""
    spec = _fake_spec("fake_strat", "fake_det", "FAKE_BP_V1", family=family)
    detector = FakeFiringDetector(
        detector_id="fake_det",
        strategy_id="fake_strat",
        evidence_group=EvidenceGroup.STRUCTURE,
        side=Side.LONG,
    )
    blueprint = SatisfiableAnchorBlueprint(
        blueprint_id="FAKE_BP_V1",
        version=1,
        owner_strategy_id="fake_strat",
        supported_sides=frozenset({Side.LONG}),
        anchor_contract=AnchorContract(one_of=frozenset({"vpvr_poc"})),
    )
    return _fake_assembly((spec,), (detector,), [blueprint])


def fake_mixed_assembly(*, family: str = "pilot_family"):
    """One firing weapon + one weapon whose detector raises — for per-weapon isolation."""
    fire_spec = _fake_spec("fire_strat", "fire_det", "FIRE_BP_V1", family=family)
    boom_spec = _fake_spec("boom_strat", "boom_det", "BOOM_BP_V1", family=family)
    fire_detector = FakeFiringDetector(
        detector_id="fire_det",
        strategy_id="fire_strat",
        evidence_group=EvidenceGroup.STRUCTURE,
        side=Side.LONG,
    )
    boom_detector = FakeRaisingDetector(
        detector_id="boom_det",
        strategy_id="boom_strat",
        evidence_group=EvidenceGroup.STRUCTURE,
        side=Side.LONG,
    )
    return _fake_assembly(
        (fire_spec, boom_spec),
        (fire_detector, boom_detector),
        [
            _unsatisfiable_blueprint("FIRE_BP_V1", "fire_strat"),
            _unsatisfiable_blueprint("BOOM_BP_V1", "boom_strat"),
        ],
    )
