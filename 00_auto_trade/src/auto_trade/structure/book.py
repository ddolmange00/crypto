"""Single assembler for immutable level books."""

from __future__ import annotations

import hashlib
import math
from dataclasses import replace
from types import MappingProxyType
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, TypeVar

from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.structure.naked_poc import build_naked_poc_facts
from auto_trade.structure.profile import (
    VolumeNode,
    build_volume_profile,
    structure_separation_distance,
)
from auto_trade.structure.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    level_horizon_seconds,
    timeframe_rank_seconds,
)
from auto_trade.structure.round_grid import RoundLevelFact, build_round_levels
from auto_trade.structure.swing import SwingLevelFacts, build_swing_levels
from auto_trade.market_data.health import DataHealthState
from auto_trade.market_data.horizons import PIVOT_K, STRUCTURE, bars_for
from auto_trade.market_data.models import SymbolSnapshot, Timeframe
from auto_trade.market_data.quality import FieldQuality


# The transitional LevelBook used the whole snapshot window.  Indicator warm-up and
# weapon-roster changes therefore moved VPVR/SWING/round-grid geometry even though no
# level policy changed.  Pin the pre-warm-up structural horizons explicitly: fetch may
# carry a wider recursive-indicator prefix, but structure keeps its own suffix.
#
# 그 PIN 은 유지하되 **숫자의 출처가 바뀌었다**(U9-b2). 구 표는 TF 별로 손으로 적은 봉 수라
# 시간으로 환산하면 8분(M1)~25.8일(H4)로 불균일했다 — 같은 "구조 창"이라는 이름이 TF 마다 전혀
# 다른 구조를 보고 있었다는 뜻이다. 이제는 정책 ``horizons.STRUCTURE`` 의 **M(중기) 지평**에서
# 파생한다: R3 최종표 "HH/HL structure 50/100/200 봉"의 가운데 값이라 어느 TF 에서도 같은 수의
# 확정 스윙 다리를 본다(계급 = 봉단위 구조 관례라 봉 수가 TF 공통인 것이 정상이다).
LEVEL_BOOK_STRUCTURAL_WINDOW_BARS: Mapping[Timeframe, int] = MappingProxyType(
    {
        timeframe: bars_for(STRUCTURE[timeframe][1], timeframe)
        for timeframe in (
            Timeframe.M1,
            Timeframe.M3,
            Timeframe.M5,
            Timeframe.M15,
            Timeframe.H1,
            Timeframe.H4,
        )
    }
)


def _publishes_swing(timeframe: Timeframe) -> bool:
    """Is this window's horizon structural enough to carry a horizontal level? (see levels/swing.py)"""
    return timeframe_rank_seconds(timeframe) >= timeframe_rank_seconds(
        STRUCTURAL_MIN_TIMEFRAME
    )


def _structural_window(timeframe: Timeframe, candles: Sequence) -> tuple:
    limit = LEVEL_BOOK_STRUCTURAL_WINDOW_BARS.get(timeframe)
    series = tuple(candles)
    return series if limit is None else series[-limit:]


# 단기 다중-터치 창 (U12, 2026-09-13). 위 구조 창이 정책 ``STRUCTURE`` 의 **M(중기)** 지평인
# 것과 짝으로, 이 창은 같은 표의 **S(단기)** 지평이다 — 새 숫자를 도입하지 않고 이미 있는
# 정책 행에서 파생한다(R3 최종표 "HH/HL structure 50/100/200 봉"의 첫 값 = 50 봉).
# 시간으로는 M1 50분 · M3 2.5h · M5 4.2h · M15 12.5h 이고, "최근 몇 시간 안에서 여러 번
# 되돌려진 가격"이라는 이 파티션의 뜻과 정확히 맞는다.
# 표에 H1/H4 행이 **없는** 것은 의도다: 근거리 계보는 ``_publishes_swing`` 의 else 가지이므로
# 그 두 TF 는 이 창을 영원히 쓰지 않는다. 도달 불가능한 행을 남기면 "H1 에도 근거리 레벨이
# 있다"는 오독을 부른다(strategy REFUTE S3 accepted). 목록이 아니라 **술어**에서 파생하므로
# 구조 하한(``STRUCTURAL_MIN_TIMEFRAME``)이 움직이면 두 표가 함께 따라온다.
NEAR_STRUCTURE_WINDOW_BARS: Mapping[Timeframe, int] = MappingProxyType(
    {
        timeframe: bars_for(STRUCTURE[timeframe][0], timeframe)
        for timeframe in (
            Timeframe.M1,
            Timeframe.M3,
            Timeframe.M5,
            Timeframe.M15,
            Timeframe.H1,
            Timeframe.H4,
        )
        if not _publishes_swing(timeframe)
    }
)


def _near_window(timeframe: Timeframe, candles: Sequence) -> tuple:
    """그 TF 의 단기 창 — 이미 구조 suffix 로 잘린 시리즈의 **뒤쪽 부분집합**.

    구조 창의 부분집합이라는 것이 계약이다: 두 창이 같은 확정봉 접미사에서 나오므로 근거리
    레벨이 구조 레벨보다 **더 오래된** 봉을 볼 수 없다(워터마크·무-룩어헤드 동일).
    """
    limit = NEAR_STRUCTURE_WINDOW_BARS.get(timeframe)
    series = tuple(candles)
    return series if limit is None else series[-limit:]


def _swing_config(timeframe: Timeframe, config: LevelConfig) -> LevelConfig:
    """그 TF 의 확정-피벗 반폭(k)을 정책에서 입혀 돌려준다.

    피벗 k 는 "좌우 k 봉 확인" 이라는 **국소 기하**이고, TF 가 길수록 한 피벗이 대표하는 구조가
    커서 k 가 커진다(R3 §3: 1m/3m 2 · 5m/15m 3 · 1h/4h 4). 구 구현은 전 TF 가 2 였다.
    책이 스윙을 발행하는 TF 는 H1 이상뿐이므로(``_publishes_swing``) 실제로 움직이는 값은
    H1/H4 의 4 이고, 08 레인의 피벗 소비자(payoff/adds 는 관리 M3 봉)는 ``PIVOT_K[M3]`` = 2 로
    **종전과 같다** — 책과 08 이 같은 봉을 피벗이라 부른다는 불변식은 그대로다.
    """
    pivot_k = PIVOT_K.get(timeframe)
    if pivot_k is None or pivot_k == config.swing_pivot_k:
        return config
    return replace(config, swing_pivot_k=pivot_k)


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
            rejection_count=facts.rejection_count,
            held_direction=facts.held_direction,
            held_intact=facts.held_intact,
        ),
        provenance=(provenance,),
        metadata={"cluster_rule": "fee_separated_average_linkage"},
    )


#: One numeric evidence slot (``touch_count`` is int, the shares are float) — the combine helpers
#: below must preserve that type instead of widening every slot to float.
_Evidence = TypeVar("_Evidence", int, float)


def _provenance_rank(provenance: LevelProvenance) -> int:
    """Ordering rank of ONE provenance timeframe; an unparseable cadence ranks last (``-1``).

    Fail-closed on purpose: an unrankable timeframe must never decide which provenance leads a
    merged level (the display consumers read ``provenance[0]``), and ``query._timeframe_ok``
    already excludes unrankable levels from structural reads.
    """
    try:
        return timeframe_rank_seconds(Timeframe(provenance.timeframe))
    except ValueError:
        return -1


def _merge_anchor(levels: Sequence[Level]) -> Level:
    """The member whose COORDINATES the merged level keeps — slowest horizon, then strongest.

    The representative is a member, not an arithmetic mean: a merged level must still sit on a
    price the market actually printed (the same stance as ``levels/swing``'s cluster band). Full
    tie-break chain (horizon -> strength -> mid -> id) so a replay of one frame rebuilds the same
    book byte-for-byte.
    """

    def key(level: Level) -> Tuple[int, float, float, str]:
        horizon = level_horizon_seconds(level)
        return (
            -(horizon if horizon is not None else -1),
            -level.base_strength,
            level.mid,
            level.id,
        )

    return min(levels, key=key)


def _optional_max(values: Iterable[Optional[_Evidence]]) -> Optional[_Evidence]:
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _optional_min(values: Iterable[Optional[_Evidence]]) -> Optional[_Evidence]:
    present = [value for value in values if value is not None]
    return min(present) if present else None


def _newest_held(members: Sequence[Level]) -> Tuple[Optional[str], Optional[bool]]:
    """가장 최근에 되돌린 멤버의 ``(방향, 무결성)`` — 없으면 ``(None, None)``.

    "최근"의 자는 ``provenance`` 의 ``observed_at``(그 레벨의 마지막 터치 봉 종가)이다. 같은
    가격을 여러 창이 보면 **더 최근에 튕긴 창의 판독**이 그 가격의 현재 상태다 — 오래된 창이
    "버텼다"고 말해도 최근 창이 "뚫렸다"면 뚫린 것이다(보수적인 쪽이기도 하다).
    """
    best: Tuple[Optional[str], Optional[bool]] = (None, None)
    newest = None
    for level in members:
        if level.evidence.held_direction is None:
            continue
        stamp = max(item.observed_at for item in level.provenance)
        if newest is None or stamp > newest:
            newest = stamp
            best = (level.evidence.held_direction, level.evidence.held_intact)
    return best


def _merged_level(members: Sequence[Level]) -> Level:
    """Fuse one cluster of same-kind levels into the single structure they describe.

    Evidence is combined as FACTS ABOUT ONE PRICE, not as a sum of independent observations —
    ``touch_count`` takes the MAX because a 4h pivot bar physically contains the 1h pivot bars that
    made the same touch (summing would double-count one event and inflate ``base_strength``'s
    countable basis for every downstream read). ``age_bars`` takes the min (the freshest window that
    still sees the level), the [0,1] shares take the max, ``source_families`` unions.
    """
    anchor = _merge_anchor(members)
    lo = min(level.lo for level in members)
    hi = max(level.hi for level in members)
    # Slowest-first, stable: the display surfaces (``app/scan._level_summary``,
    # ``scripts/ops/desk_data._live_level_item``) read ``provenance[0].timeframe`` as THE timeframe
    # of the level, and ``query.level_horizon_seconds`` already means slowest-wins.
    provenance = tuple(
        sorted(
            (item for level in members for item in level.provenance),
            key=lambda item: -_provenance_rank(item),
        )
    )
    return Level(
        id=anchor.id,
        symbol=anchor.symbol,
        role=anchor.role,
        kind=anchor.kind,
        lo=lo,
        mid=anchor.mid,
        hi=hi,
        base_strength=max(level.base_strength for level in members),
        uncertainty=(hi - lo) / 2.0,
        evidence=LevelEvidence(
            volume_share=_optional_max(level.evidence.volume_share for level in members),
            touch_count=_optional_max(level.evidence.touch_count for level in members),
            age_bars=_optional_min(level.evidence.age_bars for level in members),
            prominence_atr=_optional_max(level.evidence.prominence_atr for level in members),
            source_families=frozenset(
                family for level in members for family in level.evidence.source_families
            ),
            liquidation_density=_optional_max(
                level.evidence.liquidation_density for level in members
            ),
            # ``touch_count`` 와 **같은 규칙**(MAX)이라야 한다: 되돌림도 "한 가격에 대한 사실"
            # 이고, 합치면 같은 사건을 두 번 센다. MAX 를 쓰면 불변식도 자동으로 지켜진다 —
            # 멤버마다 ``rej_i <= touch_i`` 이므로 ``max(rej) = rej_k <= touch_k <= max(touch)``.
            # 이 줄이 없으면 병합된 근거리 레벨의 되돌림 증거가 ``None`` 으로 사라져
            # ``query.held_counter_levels`` 가 그 레벨을 영원히 못 본다(조용한 증거 소실).
            rejection_count=_optional_max(
                level.evidence.rejection_count for level in members
            ),
            # 되돌림 **이력**은 MAX 로 합칠 수 없다 — 방향과 무결성은 한 사건의 두 얼굴이라
            # 따로 뽑으면 "위로 튕겼는데 뚫렸다"처럼 어느 멤버에도 없던 상태가 만들어진다.
            # 그래서 **가장 최근에 되돌린 멤버의 판독을 통째로** 물려받는다(``_newest_held``).
            held_direction=_newest_held(members)[0],
            held_intact=_newest_held(members)[1],
        ),
        provenance=provenance,
        metadata={
            **dict(anchor.metadata),
            "confluence": len(members),
            "merged_timeframes": tuple(item.timeframe for item in provenance),
        },
    )


def _merge_same_kind_across_timeframes(
    levels: Sequence[Level], *, separation: float
) -> Tuple[Level, ...]:
    """Same price + same kind, published by several windows = ONE level (2026-09-05).

    실측(2026-09-05, 6심볼 라이브 북): 4h/1d SWING 선과 1h SWING 선이 같은 가격에 각각 발행되고,
    15m/1h/4h VPVR_HVN 노드도 같은 가격에 각각 실려 데스크 존 합류가 한 가격대당 중복 멤버 2~6개로
    읽혔다. 이 중복은 정보가 아니라 **같은 구조를 여러 창에서 본 것**이다(``query.
    level_horizon_seconds`` 가 이미 "3m 과 4h 양쪽에서 확인된 노드는 4h 노드다"라고 계약해 두었고,
    지금까지 그 계약을 실현하는 생산자가 없었다).

    규칙은 ``levels/swing._cluster`` 와 **같은 2조건 평균-연결**이다(신설 임계 0개):
      (1) 대표가 간격 <= 분리 거리 — "두 대표가는 같은 가격이다"
      (2) 합집합 스팬(max hi − min lo) <= 분리 거리 — "합쳐도 여전히 하나의 구조다"
    조건 (2)가 캡이라 병합이 밴드를 수수료보다 두껍게 만들 수 없다(터치 판정·스톱이 헐거워지는
    경로 차단). 자기 밴드만으로 이미 분리 거리를 넘는 레벨은 어떤 병합도 통과하지 못하고 홀로
    남는다 — fail-closed.

    **kind 는 절대 넘지 않는다.** 소비자의 kind 필터(``manage/payoff._MAJOR_ANCHOR_KINDS`` =
    VPVR 집합, 무기 A/B/S 의 ``_LEVEL_KIND = SWING``)가 계보를 구분하는 유일한 축이므로, 같은
    가격의 SWING 선과 HVN 노드는 여전히 별개 레벨로 남는다.

    결정론: 그룹은 kind 값 순, 멤버는 (mid, id) 순으로 정렬해 시작하고 인접 쌍만 병합하므로
    (동률 간격은 낮은 인덱스 우선) 같은 입력은 같은 책을 만든다. 병합이 하나도 일어나지 않으면
    원본 ``Level`` 객체를 그대로 돌려준다(byte-identity 보존).
    """
    if not math.isfinite(separation) or separation <= 0:
        return tuple(levels)
    by_kind: Dict[LevelKind, List[Level]] = {}
    for level in levels:
        by_kind.setdefault(level.kind, []).append(level)
    merged: List[Level] = []
    for kind in sorted(by_kind, key=lambda item: item.value):
        clusters: List[List[Level]] = [
            [level] for level in sorted(by_kind[kind], key=lambda level: (level.mid, level.id))
        ]
        while len(clusters) > 1:
            best_index: Optional[int] = None
            best_gap = math.inf
            for index in range(len(clusters) - 1):
                left, right = clusters[index], clusters[index + 1]
                gap = _merge_anchor(right).mid - _merge_anchor(left).mid
                if gap > separation or gap >= best_gap:
                    continue
                union = left + right
                span = max(level.hi for level in union) - min(level.lo for level in union)
                if span > separation:
                    continue
                best_index, best_gap = index, gap
            if best_index is None:
                break
            # Adjacent-only merging keeps the cluster list price-ordered (each cluster is a
            # contiguous segment of the mid-sorted input), which is what makes the representative
            # gap non-negative and the loop terminating (one cluster fewer per pass).
            clusters[best_index : best_index + 2] = [
                clusters[best_index] + clusters[best_index + 1]
            ]
        merged.extend(
            cluster[0] if len(cluster) == 1 else _merged_level(cluster) for cluster in clusters
        )
    return tuple(merged)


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
    near_levels: List[Level] = []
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
                config=_swing_config(timeframe, config),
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
        else:
            # ── NEAR 계보 (U12, 2026-09-13): SWING 이 발행되지 **않는** 저TF 의 단기 수평선 ──
            # 같은 생산자(``build_swing_levels``)에 **더 짧은 창**을 준다. 새 클러스터링 규칙도
            # 새 임계도 없다 — 달라지는 것은 창 하나뿐이다.
            #
            # 왜 이 자리인가: abstain ``continue`` **뒤**라서 "그 지평을 판정하지 못한 TF"는
            # 근거리 레벨도 발행하지 않는다(``structure_abstained_timeframes`` 불변식이 계보별로
            # 갈리지 않게 — F11 과 같은 이유). ``build_swing_levels`` 자신도 더 짧은 창에 대해
            # 같은 abstain 술어를 다시 적용하므로, 좁은 창이 수수료 폭보다 좁으면 그 창은 조용히
            # 비어 나온다(가짜 근거리 구조 금지).
            #
            # ``_publishes_swing`` 의 else 가지인 것이 핵심이다: "구조 하한을 못 넘는 창"과
            # "근거리 파티션이 담당하는 창"이 **같은 술어의 양면**이라 둘 사이에 구멍도 중복도
            # 생기지 않는다(하한을 옮기면 두 파티션이 함께 따라 움직인다).
            for facts in build_swing_levels(
                _near_window(timeframe, candles),
                timeframe=timeframe.value,
                watermark=snapshot.coherent_watermark,
                config=_swing_config(timeframe, config),
            ):
                near_role = (
                    LevelRole.SUPPORT if facts.price < mark_price else LevelRole.RESISTANCE
                )
                near_levels.append(
                    _level_from_swing(
                        snapshot=snapshot,
                        timeframe=timeframe.value,
                        role=near_role,
                        facts=facts,
                    )
                )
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

    # ── 교차-TF 동종 병합 (2026-09-05) — 위 abstain 루프 뒤, 정렬 앞 ──
    # 자는 **하나**다: TF 별 윈도는 각자 조금씩 다른 분리 거리를 갖지만(실측 2026-09-05 BTC:
    # 1h 79.2 vs 4h 72.4), 병합은 책 전체에 걸친 하나의 술어라야 한다 — TF 마다 자가 다르면
    # "A 는 B 와 병합인데 B 는 A 와 아님" 같은 비대칭이 생기고 결과가 순회 순서에 의존한다.
    # 그래서 라운드 격자와 같은 관측 도메인(전 TF 확정봉 최저~최고)으로 거리를 1회만 잰다.
    # 도메인이 없으면(캔들 0) 병합도 없다 — 없는 척도로 구조를 합치지 않는다.
    domain = _observed_domain(structural_candles)
    if domain is not None:
        merge_separation = structure_separation_distance(domain[0], domain[1], config)
        supports = list(
            _merge_same_kind_across_timeframes(supports, separation=merge_separation)
        )
        resistances = list(
            _merge_same_kind_across_timeframes(resistances, separation=merge_separation)
        )
        nodes = list(_merge_same_kind_across_timeframes(nodes, separation=merge_separation))
        # 근거리 파티션도 같은 자로 합친다 — 3m 과 15m 이 같은 가격을 각자 발행하면 그것은
        # 두 구조가 아니라 한 구조를 두 창에서 본 것이다(위 §교차-TF 동종 병합과 같은 이유).
        # role 별로 나눠 합치는 이유: 병합 대표는 멤버의 role 을 물려받으므로 역할이 섞인
        # 목록을 그대로 넣으면 지지와 저항이 한 레벨로 합쳐질 수 있다(마크를 사이에 둔 두
        # 구조가 수수료 거리 안에 있는 경우) — 그것은 병합이 아니라 정보 파괴다.
        near_levels = list(
            _merge_same_kind_across_timeframes(
                [level for level in near_levels if level.role is LevelRole.SUPPORT],
                separation=merge_separation,
            )
        ) + list(
            _merge_same_kind_across_timeframes(
                [level for level in near_levels if level.role is LevelRole.RESISTANCE],
                separation=merge_separation,
            )
        )

    near_levels.sort(key=lambda level: (level.mid, level.id))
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
        near_levels=tuple(near_levels),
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


__all__ = [
    "LEVEL_BOOK_STRUCTURAL_WINDOW_BARS",
    "NEAR_STRUCTURE_WINDOW_BARS",
    "build_level_book",
]
