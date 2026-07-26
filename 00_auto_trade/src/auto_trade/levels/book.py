"""Single assembler for immutable level books."""

from __future__ import annotations

import hashlib
import math
from typing import List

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
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.models import SymbolSnapshot, Timeframe
from auto_trade.observe.quality import FieldQuality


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
    for timeframe, candles in sorted(snapshot.candles.items(), key=lambda item: item[0].value):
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
    naked_pocs = build_naked_poc_facts(
        snapshot.candles.get(Timeframe.H1, ()),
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
    )


__all__ = ["build_level_book"]
