"""Single assembler for immutable level books."""

from __future__ import annotations

import hashlib
import math
from types import MappingProxyType
from typing import List, Mapping, Optional, Sequence, Tuple

from auto_trade.levels.config import LevelConfig
from auto_trade.levels.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.levels.naked_poc import build_naked_poc_facts
from auto_trade.levels.profile import VolumeNode, build_volume_profile
from auto_trade.levels.query import STRUCTURAL_MIN_TIMEFRAME, timeframe_rank_seconds
from auto_trade.levels.round_grid import RoundLevelFact, build_round_levels
from auto_trade.levels.swing import SwingLevelFacts, build_swing_levels
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.models import SymbolSnapshot, Timeframe
from auto_trade.observe.quality import FieldQuality


# The transitional LevelBook used the whole snapshot window.  Indicator warm-up and
# weapon-roster changes therefore moved VPVR/SWING/round-grid geometry even though no
# level policy changed.  Pin the pre-warm-up structural horizons explicitly: fetch may
# carry a wider recursive-indicator prefix, but structure keeps its own suffix.
LEVEL_BOOK_STRUCTURAL_WINDOW_BARS: Mapping[Timeframe, int] = MappingProxyType(
    {
        Timeframe.M1: 8,
        Timeframe.M3: 31,
        Timeframe.M5: 45,
        Timeframe.M15: 105,
        Timeframe.H1: 269,
        Timeframe.H4: 155,
    }
)


def _structural_window(timeframe: Timeframe, candles: Sequence) -> tuple:
    limit = LEVEL_BOOK_STRUCTURAL_WINDOW_BARS.get(timeframe)
    series = tuple(candles)
    return series if limit is None else series[-limit:]


def _book_quality(state: DataHealthState) -> LevelBookQuality:
    if state is DataHealthState.HEALTHY:
        return LevelBookQuality.VALID
    if state is DataHealthState.UNUSABLE:
        return LevelBookQuality.UNUSABLE
    return LevelBookQuality.DEGRADED


def _level_id(symbol: str, timeframe: str, kind: LevelKind, price: float) -> str:
    payload = f"{symbol}|{timeframe}|{kind.value}|{price:.12g}"
    suffix = hashlib.sha256(payload.encode("ascii")).hexdigest()[:16]
    return f"{symbol}:{timeframe}:{kind.value}:{suffix}"


def _level_from_node(
    *,
    snapshot: SymbolSnapshot,
    timeframe: str,
    kind: LevelKind,
    role: LevelRole,
    node: VolumeNode,
    bin_size: float,
) -> Level:
    provenance = LevelProvenance(
        source="vpvr_range_overlap",
        timeframe=timeframe,
        observed_at=snapshot.coherent_watermark,
        confirmed_at=snapshot.coherent_watermark,
        input_frame_id=snapshot.frame_id,
    )
    return Level(
        id=_level_id(snapshot.symbol, timeframe, kind, node.price),
        symbol=snapshot.symbol,
        role=role,
        kind=kind,
        lo=max(node.price - bin_size / 2, snapshot.fields["mark"].value * 1e-12),
        mid=node.price,
        hi=node.price + bin_size / 2,
        base_strength=max(0.0, min(1.0, node.volume_share)),
        uncertainty=bin_size / 2,
        evidence=LevelEvidence(
            volume_share=max(0.0, min(1.0, node.volume_share)),
            source_families=frozenset({"vpvr"}),
        ),
        provenance=(provenance,),
        metadata={"allocation_method": "range_overlap_uniform"},
    )


def _level_from_swing(
    *,
    snapshot: SymbolSnapshot,
    timeframe: str,
    role: LevelRole,
    facts: SwingLevelFacts,
) -> Level:
    """One horizontal pivot-cluster level (SWING lineage, DC-3).

    Provenance is the pivot's own clock, not the frame watermark: ``observed_at`` = the close of the
    touching bar, ``confirmed_at`` = the close of the bar that made it confirmable. That is strictly
    more honest than stamping both with the watermark (as the VPVR lineage must, because a profile is
    a whole-window aggregate with no single event time) and it puts this level's no-lookahead
    boundary in the book where a replay can audit it.

    The band is the ACTUAL touched-price dispersion (lowest..highest pivot in the cluster), not a
    fabricated tolerance, and the producer caps that dispersion at one round trip
    (``levels/swing._cluster`` condition 2) so ``uncertainty <= separation / 2`` always. A ZERO-width
    band therefore means "two or more touches landed on the identical price", not "single touch" —
    single-touch clusters are never published (``_MIN_TOUCHES_FOR_A_LINE``). Widening the band to some
    tick multiple would loosen every ``level.hi < entry.low`` style test in the consumers for no
    evidence.
    """
    provenance = LevelProvenance(
        source="swing_pivot_cluster",
        timeframe=timeframe,
        observed_at=facts.newest_touch_at,
        confirmed_at=facts.newest_confirmed_at,
        input_frame_id=snapshot.frame_id,
    )
    return Level(
        id=_level_id(snapshot.symbol, timeframe, LevelKind.SWING, facts.price),
        symbol=snapshot.symbol,
        role=role,
        kind=LevelKind.SWING,
        lo=facts.low,
        mid=facts.price,
        hi=facts.high,
        base_strength=max(0.0, min(1.0, facts.base_strength)),
        uncertainty=(facts.high - facts.low) / 2.0,
        evidence=LevelEvidence(
            touch_count=facts.touch_count,
            age_bars=facts.age_bars,
            prominence_atr=facts.prominence_atr,
            source_families=frozenset({"swing"}),
        ),
        provenance=(provenance,),
        metadata={"cluster_rule": "fee_separated_average_linkage"},
    )


def _publishes_swing(timeframe: Timeframe) -> bool:
    """Is this window's horizon structural enough to carry a horizontal level? (see levels/swing.py)"""
    return timeframe_rank_seconds(timeframe) >= timeframe_rank_seconds(
        STRUCTURAL_MIN_TIMEFRAME
    )


def _empty_book(
    snapshot: SymbolSnapshot, config: LevelConfig, quality: LevelBookQuality, error: str
) -> LevelBook:
    return LevelBook(
        symbol=snapshot.symbol,
        frame_id=snapshot.frame_id,
        as_of=snapshot.captured_at,
        watermark=snapshot.coherent_watermark,
        config_fingerprint=config.fingerprint,
        supports=(),
        resistances=(),
        nodes=(),
        quality=quality,
        errors=(error,),
    )


def build_level_book(snapshot: SymbolSnapshot, config: LevelConfig) -> LevelBook:
    mark = snapshot.fields.get("mark")
    if (
        mark is None
        or mark.meta.quality is not FieldQuality.VALID
        or mark.value is None
        or not isinstance(mark.value, (int, float))
        or not math.isfinite(float(mark.value))
        or float(mark.value) <= 0
    ):
        return _empty_book(
            snapshot, config, LevelBookQuality.UNUSABLE, "mark field is unavailable or invalid"
        )
    mark_price = float(mark.value)
    quality = _book_quality(snapshot.data_health.state)
    if quality is LevelBookQuality.UNUSABLE:
        return _empty_book(snapshot, config, quality, "observation health is unusable")

    supports: List[Level] = []
    resistances: List[Level] = []
    nodes: List[Level] = []
    errors = []
    abstained_timeframes: List[str] = []
    structural_candles = {
        timeframe: _structural_window(timeframe, candles)
        for timeframe, candles in snapshot.candles.items()
    }
    for timeframe, candles in sorted(structural_candles.items(), key=lambda item: item[0].value):
        if len(candles) < config.minimum_candles:
            # B1 (2026-07-27): a window too SHORT to even attempt a profile is an UNJUDGED horizon
            # (the same abstain family as LV-1's sub-fee-range windows), not a book defect. The
            # pre-B1 implicit contract "every fetched window is profilable" broke when the cascade
            # instrument added a 1m window sized for ONE closed bar — treating it as an error
            # DEGRADED the book and deferred every materialization (실측: pinned e2e 전 결렬).
            # Behaviour-neutral for every pre-B1 window (arsenal declarations all exceed the
            # minimum); consumers already distinguish abstained horizons from empty ones.
            abstained_timeframes.append(timeframe.value)
            continue
        profile = build_volume_profile(
            candles,
            timeframe=timeframe.value,
            watermark=snapshot.coherent_watermark,
            config=config,
        )
        if profile is None:
            errors.append(f"{timeframe.value}: profile unavailable")
            continue
        if profile.structure_abstained:
            # LV-1 (2026-07-26): 이 윈도는 구조 질문에 답하지 못한다(range <= 왕복 수수료). HVN/LVN 은
            # C5' 가 이미 비웠지만 POC 는 히스토그램 argmax 라 병합 술어와 무관하게 살아남아, 같은
            # 윈도에서 "가짜 구조 미발행" 계약을 우회한 채 major 배리어·구조 TP 앵커로 소비돼 왔다.
            # 노드 전체를 동반 abstain 하고, 그 사실을 책에 기록해 소비자가 "전방에 레벨 없음"과
            # "그 지평을 판정하지 못함"을 구분할 수 있게 한다.
            abstained_timeframes.append(timeframe.value)
            continue
        # ── SWING 계보 (DC-3, 2026-07-26): 수평 피벗 클러스터. VPVR 과 **공존**한다 ──
        # kind 가 다르므로 기존 소비자의 kind 필터(``_MAJOR_ANCHOR_KINDS``/``_MAJOR_BARRIER_KINDS``/
        # ``_NODE_TARGET_KINDS`` = 전부 VPVR 집합)는 자연히 이 계보를 구분한다 — 트레일 앵커·배리어
        # 심판은 지금 그대로 VPVR 만 읽는다. 반대로 kind 를 안 거르는 표면(무기 blueprint/detector 의
        # ``level_book.supports`` 직접 순회)은 이 계보를 즉시 소비한다.
        #
        # abstain 판정의 **단일 권위는 위 ``profile.structure_abstained``** 다(F11, 2026-07-26 퀀트
        # 렌즈). ``build_swing_levels`` 도 같은 술어를 자체 가드로 갖지만, 그것은 원가격 min/max 로
        # 재는 반면 프로파일은 격자로 재구성한 ``price_min + bins*bin_size`` 로 잰다 — 두 값은 1 ULP
        # 어긋날 수 있고, 그러면 "abstain 으로 기록된 TF 가 SWING 은 발행"하는 상태가 생겨
        # ``LevelBook.structure_abstained_timeframes`` 불변식(models.py)이 깨진다. 그래서 이 블록을
        # abstain ``continue`` **뒤에** 두어, 책 안에서는 판정이 한 곳에서만 내려지게 한다(swing 쪽
        # 자체 가드는 직접 호출 API 를 위한 다중 방어로 남는다).
        if _publishes_swing(timeframe):
            for facts in build_swing_levels(
                candles,
                timeframe=timeframe.value,
                watermark=snapshot.coherent_watermark,
                config=config,
            ):
                swing_role = (
                    LevelRole.SUPPORT if facts.price < mark_price else LevelRole.RESISTANCE
                )
                swing_level = _level_from_swing(
                    snapshot=snapshot,
                    timeframe=timeframe.value,
                    role=swing_role,
                    facts=facts,
                )
                (
                    supports if swing_role is LevelRole.SUPPORT else resistances
                ).append(swing_level)
        for node in profile.hvn:
            role = LevelRole.SUPPORT if node.price < mark_price else LevelRole.RESISTANCE
            level = _level_from_node(
                snapshot=snapshot,
                timeframe=timeframe.value,
                kind=LevelKind.VPVR_HVN,
                role=role,
                node=node,
                bin_size=profile.bin_size,
            )
            (supports if role is LevelRole.SUPPORT else resistances).append(level)
        for node in profile.lvn:
            nodes.append(
                _level_from_node(
                    snapshot=snapshot,
                    timeframe=timeframe.value,
                    kind=LevelKind.VPVR_LVN,
                    role=LevelRole.NODE,
                    node=node,
                    bin_size=profile.bin_size,
                )
            )
        poc_index = max(range(len(profile.histogram)), key=lambda index: profile.histogram[index])
        poc_volume = profile.histogram[poc_index]
        nodes.append(
            _level_from_node(
                snapshot=snapshot,
                timeframe=timeframe.value,
                kind=LevelKind.VPVR_POC,
                role=LevelRole.NODE,
                node=VolumeNode(price=profile.poc, volume=poc_volume, volume_share=1.0),
                bin_size=profile.bin_size,
            )
        )

    supports.sort(key=lambda level: level.mid, reverse=True)
    resistances.sort(key=lambda level: level.mid)
    nodes.sort(key=lambda level: (level.mid, level.kind.value))
    # ── ROUND 계보 (S3, 2026-08-03): 별도 파티션 — S/R 표면 불진입 ──
    # 라운드 격자는 산술 좌표라 구조 품질과 무관하다: TF 별 profile abstain(LV-1/B1) 은 "그 지평의
    # 구조를 판정하지 못함"이지 "십진 좌표가 없음"이 아니므로, abstain 루프 **밖**에서 관측 도메인
    # 전체(전 TF 확정봉의 최저~최고)로 1회 산출한다(F11 의 단일-판정 계약은 구조 계보에만 적용된다).
    # 유효한 마크는 위 mark 가드가 이미 보장했다 — UNUSABLE 책은 여기 도달 전에 반환되므로 라운드
    # 좌표도 자연히 비어 있다(척도의 권위인 마크가 없는 책에 격자를 싣지 않는다). 여기서
    # "전 TF"는 fetch 전체가 아니라 위에서 고정한 LevelBook 구조 suffix다.
    round_levels = _round_levels_from_domain(structural_candles, mark_price)
    naked_pocs = build_naked_poc_facts(
        structural_candles.get(Timeframe.H1, ()),
        symbol=snapshot.symbol,
        source_frame_id=snapshot.frame_id,
        watermark=snapshot.coherent_watermark,
        config=config,
        max_age_sessions=config.naked_poc_max_age_sessions,
    )
    if errors and quality is LevelBookQuality.VALID:
        quality = LevelBookQuality.DEGRADED
    return LevelBook(
        symbol=snapshot.symbol,
        frame_id=snapshot.frame_id,
        as_of=snapshot.captured_at,
        watermark=snapshot.coherent_watermark,
        config_fingerprint=config.fingerprint,
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=tuple(nodes),
        quality=quality,
        errors=tuple(errors),
        naked_pocs=naked_pocs,
        structure_abstained_timeframes=tuple(abstained_timeframes),
        round_levels=round_levels,
    )


def _observed_domain(
    candles_by_timeframe: Mapping[Timeframe, Sequence],
) -> Optional[Tuple[float, float]]:
    """고정 구조 suffix 전체의 ``(최저 low, 최고 high)`` — 라운드 격자의 관측 도메인.

    입력 캔들은 전부 watermark 로 절단된 확정봉이며, fetch의 indicator-only prefix는 호출 전
    제거된다. 따라서 unrelated warm-up/roster 변경이 라운드 도메인을 움직이지 않는다.
    캔들이 하나도 없으면 도메인이 없다(``None``)
    — 격자를 마크 주변 임의 창으로 만들어내지 않는다(§50 무한 grid 금지).
    """
    lows = [bar.low for series in candles_by_timeframe.values() for bar in series]
    highs = [bar.high for series in candles_by_timeframe.values() for bar in series]
    if not lows:
        return None
    return min(lows), max(highs)


def _round_levels_from_domain(
    candles_by_timeframe: Mapping[Timeframe, Sequence], mark_price: float
) -> Tuple[RoundLevelFact, ...]:
    domain = _observed_domain(candles_by_timeframe)
    if domain is None:
        return ()
    return build_round_levels(mark_price, domain[0], domain[1])


__all__ = ["LEVEL_BOOK_STRUCTURAL_WINDOW_BARS", "build_level_book"]
