"""Immutable contracts for structural price levels."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.structure.naked_poc import NakedPocFact
from auto_trade.structure.round_grid import RoundLevelFact


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _non_empty(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


class LevelRole(str, Enum):
    SUPPORT = "support"
    RESISTANCE = "resistance"
    NODE = "node"


class LevelKind(str, Enum):
    VPVR_HVN = "vpvr_hvn"
    VPVR_POC = "vpvr_poc"
    VPVR_LVN = "vpvr_lvn"
    SWING = "swing"
    SESSION = "session"
    ROUND = "round"
    AVWAP = "avwap"
    PROJECTED_LIQUIDATION = "projected_liquidation"


class LevelBookQuality(str, Enum):
    VALID = "valid"
    DEGRADED = "degraded"
    UNUSABLE = "unusable"


@dataclass(frozen=True)
class LevelProvenance:
    source: str
    timeframe: str
    observed_at: datetime
    confirmed_at: datetime
    input_frame_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", _non_empty(self.source, "source"))
        object.__setattr__(self, "timeframe", _non_empty(self.timeframe, "timeframe"))
        object.__setattr__(
            self, "input_frame_id", _non_empty(self.input_frame_id, "input_frame_id")
        )
        _aware(self.observed_at, "observed_at")
        _aware(self.confirmed_at, "confirmed_at")
        if self.confirmed_at < self.observed_at:
            raise ValueError("confirmed_at cannot precede observed_at")


@dataclass(frozen=True)
class LevelEvidence:
    volume_share: Optional[float] = None
    touch_count: Optional[int] = None
    age_bars: Optional[int] = None
    prominence_atr: Optional[float] = None
    source_families: frozenset[str] = frozenset()
    liquidation_density: Optional[float] = None
    #: 터치 중 **되돌려진**(레벨 밖으로 마감한) 봉의 수 — SWING 계보만 채운다
    #: (``levels/swing.SwingLevelFacts.rejection_count``). ``None`` = 그 계보가 세지 않는
    #: 사실(VPVR 는 봉 단위 터치라는 개념이 없다)이고 ``0`` 은 "닿았지만 한 번도 되돌려지지
    #: 않았다"는 실제 판독이다 — 두 상태를 섞지 않는다.
    #: ``touch_count`` 가 있을 때 ``rejection_count <= touch_count`` 가 불변식이다.
    rejection_count: Optional[int] = None
    #: 마지막 되돌림의 **방향** — ``"up"`` 이면 이 선은 바닥으로 버텼고 ``"down"`` 이면 천장으로
    #: 버텼다. ``None`` = 그 계보가 세지 않거나 되돌림이 없었다. **마크 기준 role 과 독립**이다
    #: (U12b, astra S1: 마크 한 틱으로 role 이 뒤집혀 버틴 바닥이 장애물에서 사라졌다).
    held_direction: Optional[str] = None
    #: 그 되돌림 **이후** 방향을 깨고 마감한 확정봉이 없는가. ``None`` = 미측정 계보.
    held_intact: Optional[bool] = None

    def __post_init__(self) -> None:
        for name in ("volume_share", "liquidation_density"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError(f"{name} must be in [0, 1]")
        if self.prominence_atr is not None:
            if not math.isfinite(self.prominence_atr) or self.prominence_atr < 0:
                raise ValueError("prominence_atr must be finite and non-negative")
        for name in ("touch_count", "age_bars", "rejection_count"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative")
        if (
            self.rejection_count is not None
            and self.touch_count is not None
            and self.rejection_count > self.touch_count
        ):
            raise ValueError("rejection_count cannot exceed touch_count")
        if self.held_direction not in (None, "up", "down"):
            raise ValueError("held_direction must be 'up', 'down' or None")
        if self.held_intact and self.held_direction is None:
            # 방향 없는 "버텼다"는 주장할 수 없는 사실이다 — fail-closed.
            raise ValueError("held_intact requires a held_direction")
        families = frozenset(_non_empty(value, "source family") for value in self.source_families)
        object.__setattr__(self, "source_families", families)


@dataclass(frozen=True)
class Level:
    id: str
    symbol: str
    role: LevelRole
    kind: LevelKind
    lo: float
    mid: float
    hi: float
    base_strength: float
    uncertainty: float
    evidence: LevelEvidence
    provenance: Tuple[LevelProvenance, ...]
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _non_empty(self.id, "level id"))
        object.__setattr__(self, "symbol", _non_empty(self.symbol, "symbol").upper())
        for name in ("lo", "mid", "hi", "base_strength", "uncertainty"):
            _finite(getattr(self, name), name)
        if self.lo <= 0 or not self.lo <= self.mid <= self.hi:
            raise ValueError("level geometry must satisfy 0 < lo <= mid <= hi")
        if not 0 <= self.base_strength <= 1:
            raise ValueError("base_strength must be in [0, 1]")
        if self.uncertainty < 0:
            raise ValueError("uncertainty must be non-negative")
        if self.kind is LevelKind.VPVR_LVN and self.role is not LevelRole.NODE:
            raise ValueError("LVN must use node role")
        if not self.provenance:
            raise ValueError("level provenance must be non-empty")
        object.__setattr__(self, "provenance", tuple(self.provenance))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True)
class LevelBook:
    symbol: str
    frame_id: str
    as_of: datetime
    watermark: datetime
    config_fingerprint: str
    supports: Tuple[Level, ...]
    resistances: Tuple[Level, ...]
    nodes: Tuple[Level, ...]
    quality: LevelBookQuality
    errors: Tuple[str, ...] = ()
    naked_pocs: Tuple[NakedPocFact, ...] = ()
    #: Timeframes whose window was narrower than one round trip and therefore resolved NO structure
    #: (LV-1, 2026-07-26 — ``profile.structure_abstained``). This is NOT an error: the profile built
    #: fine and answered honestly that the question is unanswerable at that horizon, so it does NOT
    #: degrade ``quality`` (a DEGRADED book stops scenario materialization system-wide). It exists so
    #: a consumer can tell "no level on that side" (a real, informative read) apart from "that horizon
    #: was never judged" (an absence of information) — the two must not both read as clear runway.
    #: Covers EVERY lineage of that timeframe, not just VPVR: the SWING producer (``levels/swing.py``)
    #: applies the identical predicate, so an abstained timeframe publishes no level of any kind.
    structure_abstained_timeframes: Tuple[str, ...] = ()
    #: Round-number grid coordinates inside the observed domain (``levels/round_grid.py``), ascending.
    #: A SEPARATE partition on purpose (same stance as ``naked_pocs``): these are arithmetic
    #: coordinates, not structural levels, and the S/R partitions are consumed kind-blind by weapon
    #: blueprints and the scenario materializer. Publishing them there would put a TP anchor on a
    #: number nobody traded. Design contract = ``01_flow_V3/02_levels/CODEX_DESIGN.md`` §50
    #: (``D02_07_QUERY_CONTEXT_ONLY``): query-time context only, no persistent major promotion.
    round_levels: Tuple[RoundLevelFact, ...] = ()
    #: **단기 다중-터치 수평선** (U12, 2026-09-13) — 3m/5m/15m 처럼 SWING 계보의 구조 하한
    #: (``query.STRUCTURAL_MIN_TIMEFRAME`` = H1)에 못 미치는 창이 최근 몇 시간 안에서 만든,
    #: 두 봉 이상이 되돌린 가격. ``supports``/``resistances`` 와 **같은 ``Level`` 타입**이고
    #: role 도 마크 기준으로 정상적으로 붙지만 **별도 파티션**이다.
    #:
    #: 왜 별도인가 (``round_levels``·``naked_pocs`` 와 같은 입장): S/R 파티션은 무기 도면과
    #: 04 목표 선택이 **kind 를 안 거르고 그대로 순회**하는 표면이다(구조 TP 앵커·A/B/S 의
    #: 진입 앵커). 저TF 수평선을 거기 실으면 11 개 무기의 TP 좌표와 3 개 무기의 진입 앵커가
    #: 근거 없이 한꺼번에 옮겨간다 — 이 파티션의 목적은 "진입 위치가 근처 구조와 충돌하는가"를
    #: 묻는 **판정용 사실**이고, 그 위에 **명시적으로 이 필드를 읽기로 선언한 소비자**만 닿는다.
    #: 현재 소비자 전량(2026-09-13): ``levels/query._obstacles`` (그리고 그것을 쓰는
    #: ``structure_ahead``/``held_counter_levels``) · ``scenario/structure_location`` ·
    #: ``scenario/materializer`` 의 앵커 kind 존재 검사 · ``scenario/geometry_primitives/
    #: opinion_anchor.require_opinion_anchor`` · 무기 두 곳(``A_pullback_swing``·
    #: ``S_sweep_reversal_swing``)의 후보 순회와 무효화 앵커 풀. 뒤의 셋은 이 슬라이스가
    #: **의도적으로** 넓힌 표면이다(대표님이 지적한 셋업을 표현하려면 진입 앵커가 이 계보에서
    #: 나와야 한다). 나머지 17 무기의 TP/앵커 선택은 종전 그대로다.
    #:
    #: **구조 지평 주장이 아니다**: 이 레벨들은 ``level_horizon_seconds`` 로 재면 저TF 이고
    #: ``level_meets_min_timeframe`` 필터를 통과하지 못한다. 그것이 의도다 — "여기 최근에
    #: 여러 번 되돌려진 가격이 있다"는 사실과 "이것은 구조적 major 레벨이다"는 주장은 다르다.
    near_levels: Tuple[Level, ...] = ()

    def __post_init__(self) -> None:
        symbol = _non_empty(self.symbol, "symbol").upper()
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "frame_id", _non_empty(self.frame_id, "frame_id"))
        object.__setattr__(
            self,
            "config_fingerprint",
            _non_empty(self.config_fingerprint, "config_fingerprint"),
        )
        _aware(self.as_of, "as_of")
        _aware(self.watermark, "watermark")
        if self.as_of < self.watermark:
            raise ValueError("as_of cannot precede watermark")

        partitions = (
            ("support", LevelRole.SUPPORT, tuple(self.supports)),
            ("resistance", LevelRole.RESISTANCE, tuple(self.resistances)),
            ("node", LevelRole.NODE, tuple(self.nodes)),
        )
        seen = set()
        for name, expected_role, levels in partitions:
            object.__setattr__(self, f"{name}s" if name != "resistance" else "resistances", levels)
            for level in levels:
                if level.role is not expected_role:
                    raise ValueError(f"{name} partition contains a non-{name} level")
                if level.symbol != symbol:
                    raise ValueError("level symbol differs from book symbol")
                if level.id in seen:
                    raise ValueError("duplicate level id across book partitions")
                seen.add(level.id)
                for provenance in level.provenance:
                    if (
                        provenance.observed_at > self.watermark
                        or provenance.confirmed_at > self.watermark
                    ):
                        raise ValueError("level provenance exceeds book watermark")
        object.__setattr__(self, "errors", tuple(self.errors))
        abstained = tuple(
            _non_empty(value, "abstained timeframe") for value in self.structure_abstained_timeframes
        )
        if len(set(abstained)) != len(abstained):
            raise ValueError("duplicate abstained timeframe")
        object.__setattr__(self, "structure_abstained_timeframes", abstained)
        naked_pocs = tuple(self.naked_pocs)
        if any(not isinstance(fact, NakedPocFact) for fact in naked_pocs):
            raise ValueError("naked_pocs must contain NakedPocFact")
        if len({fact.profile_id for fact in naked_pocs}) != len(naked_pocs):
            raise ValueError("duplicate naked POC profile identity")
        for fact in naked_pocs:
            if fact.symbol != symbol or fact.source_frame_id != self.frame_id:
                raise ValueError("naked POC context differs from level book")
            if fact.source_watermark > self.watermark:
                raise ValueError("naked POC fact exceeds book watermark")
        object.__setattr__(self, "naked_pocs", naked_pocs)
        round_levels = tuple(self.round_levels)
        if any(not isinstance(fact, RoundLevelFact) for fact in round_levels):
            raise ValueError("round_levels must contain RoundLevelFact")
        prices = [fact.price for fact in round_levels]
        if len(set(prices)) != len(prices):
            raise ValueError("duplicate round level coordinate")
        # Ascending order is part of the contract, not a courtesy: every consumer of this partition
        # reads it as a price ladder (nearest above / nearest below), and an unsorted producer would
        # make those reads silently wrong instead of loudly broken.
        if prices != sorted(prices):
            raise ValueError("round_levels must be ordered by ascending price")
        object.__setattr__(self, "round_levels", round_levels)
        near_levels = tuple(self.near_levels)
        for level in near_levels:
            if not isinstance(level, Level):
                raise ValueError("near_levels must contain Level values")
            if level.symbol != symbol:
                raise ValueError("level symbol differs from book symbol")
            if level.role is LevelRole.NODE:
                # 이 파티션의 뜻은 "방향이 있는 근거리 구조"다. NODE 는 방향이 없으므로
                # 실리면 게이트가 어느 쪽 구조인지 물을 수 없다 — fail-closed.
                raise ValueError("near_levels must carry a directional role")
            if level.id in seen:
                raise ValueError("duplicate level id across book partitions")
            seen.add(level.id)
            for provenance in level.provenance:
                if (
                    provenance.observed_at > self.watermark
                    or provenance.confirmed_at > self.watermark
                ):
                    raise ValueError("level provenance exceeds book watermark")
        # 가격 오름차순: 소비자가 사다리로 읽는다(``supports`` 가 내림, ``resistances`` 가
        # 오름인 것과 달리 이 파티션은 두 role 이 섞이므로 단일 가격 순서가 유일하게 옳다).
        if [level.mid for level in near_levels] != sorted(level.mid for level in near_levels):
            raise ValueError("near_levels must be ordered by ascending price")
        object.__setattr__(self, "near_levels", near_levels)


def near_level_summary(level: Level) -> Mapping[str, object]:
    """근거리 레벨 하나 → 평범한 JSON dict (U14 — **직렬화 SSOT**).

    왜 이 파일에 있나: 같은 파티션을 두 생산자가 싣는다 — 봇의 관측 원장
    (``app/scan._summarize_levels`` → ``observation_snapshots.levels_json``)과 데스크의 표시용
    라이브 평면(``scripts/ops/desk_data._build_live_structure``). 각자 dict 를 쓰면 키 하나만
    어긋나도 **같은 화면의 두 소스가 다른 모양**을 갖고, 리더는 그중 하나를 조용히 빈 목록으로
    읽는다(§3-O①). 그래서 모양은 여기 하나뿐이고 소비자는 둘 다 이것을 부른다.

    담는 것과 그 이유:

    * ``id`` — ``scenario/structure_location`` 판정의 ``room_level_id`` / ``held_counter_level_id``
      와 붙일 수 있는 유일한 키. 이것이 없으면 "왜 거기서 숏을 쳤나"가 사유 코드에서 멈춘다.
    * ``lo``/``mid``/``hi`` — 밴드. 진입이 밴드 **안**이면 그 구조 위에 서 있는 것이고 위/아래면
      아니다. 중심값 하나로는 그 질문에 답할 수 없다.
    * ``touch_count``/``rejection_count`` — 게이트가 실제로 세는 증거(``min_rejections``).
      ``rejection_count`` 의 ``None``("그 계보가 세지 않는 사실")과 ``0``("닿았지만 되돌리지
      않았다")은 **다른 판독**이라 여기서 합치지 않는다.
    * ``newest_touch_at``/``confirmed_at`` — 피벗 자신의 시계(``levels/book._level_from_swing``).
      **epoch 초**로 싣는 이유는 관측 원장의 ``observed_at`` 컬럼이 같은 단위이기 때문이다
      (사후 질의가 두 형식을 파싱하지 않게 한다).

    ``timeframe`` 은 대표 근거(``provenance[0]``)다 — 교차-TF 병합 레벨은 느린 축이 앞에 오고,
    이는 ``app/scan._level_summary`` 가 S/R 에 쓰는 규칙과 같다.
    """
    provenance = level.provenance[0] if level.provenance else None
    return {
        "id": level.id,
        "lo": level.lo,
        "mid": level.mid,
        "hi": level.hi,
        "role": level.role.value,
        "timeframe": provenance.timeframe if provenance is not None else None,
        "touch_count": level.evidence.touch_count,
        "rejection_count": level.evidence.rejection_count,
        "newest_touch_at": None if provenance is None else provenance.observed_at.timestamp(),
        "confirmed_at": None if provenance is None else provenance.confirmed_at.timestamp(),
        "base_strength": level.base_strength,
    }


__all__ = [
    "Level",
    "LevelBook",
    "LevelBookQuality",
    "LevelEvidence",
    "LevelKind",
    "LevelProvenance",
    "LevelRole",
    "near_level_summary",
]
