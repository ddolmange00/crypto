"""Pure queries over a precomputed LevelBook."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import FrozenSet, Optional, Sequence, Tuple

from auto_trade.structure.models import Level, LevelBook, LevelKind, LevelRole
from auto_trade.market_data.models import Timeframe, timeframe_seconds

#: Slowest-wins floor for reads that mean "*structural* level", not "any level".
#:
#: ``build_level_book`` profiles EVERY timeframe the arsenal fetches (levels/book.py:114), so a
#: 3m HVN and a 4h HVN land in the same book with the same ``VPVR_HVN`` kind. Filtering on kind
#: alone therefore let a 3m node win "nearest major level".
#:
#: WHY H1 — the basis is GRID RESOLUTION, not "slower is better" (this replaces a first-cut
#: rationale that two review lenses refuted; the honest derivation is below). A profile is a
#: fixed 240-bin histogram over its window's price range, and ``_nodes`` separates HVN peaks by
#: ``peak_separation_fraction`` = 5% of the bins = 5% of that range (levels/profile.py,
#: levels/config.py). So a timeframe's FINEST resolvable feature = 5% × (window price range),
#: and the window is ``_derive_fetch_limits`` bars (app/scan.py:174) — weapon-declared, NOT
#: chosen for structural significance. Measured 2026-07-26 with the live limits and BTCUSDT:
#:
#:     TF   bars  window range   min HVN spacing
#:     3m     31        0.370%           0.019%
#:     5m     45        0.371%           0.019%
#:     15m   105        0.849%           0.042%
#:     1h    269        6.885%           0.344%
#:     4h     55        6.889%           0.344%
#:
#: (BAR COUNTS ARE THE 2026-07-26 MEASUREMENT, not a live mirror. The H4 structural window has since
#: been widened to 155 bars — ``levels/book.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS`` is the SSOT — and the
#: range/spacing columns have NOT been re-measured under that window. A wider window can only widen
#: the price range, so H4's spacing does not fall back under the floor; the conclusion below stands
#: on H1, which is unchanged, and the H4 row is kept as the dated record it is.)
#:
#: The fee-derived floor is the round trip carried through the same 1/0.33 cost-to-reward
#: invariant: ~0.303% (0.0010 × 1/0.33 at the 2026-07-26 taker rate 0.05%; it read 0.242% while
#: the code assumed 0.04%). **H1/H4 are exactly the timeframes whose grid can resolve a feature
#: wider than that floor (0.344% > 0.303%); 3m/5m/15m grids resolve 0.019–0.042%, an order of
#: magnitude INSIDE it.** That is the whole justification: below this floor a "level" cannot carry
#: information the fee floor does not already erase.
#:
#: TWO CAVEATS ON THAT MARGIN (FEE-1, stated rather than smoothed over): (a) H1 now clears by only
#: 1.14x (0.344% / 0.303%), where the pre-2026-07-26 numbers implied 1.42x — a further fee rise
#: would put H1 inside the floor and this cut would need re-deriving, not re-rounding. (b) The
#: PROTECTIVE-STOP floor (``noise_floor_distance``) is a strictly larger quantity: it prices the
#: full round-trip COST (fees + latency slippage on both legs, ~0.364% at the injected default),
#: so an H1-resolution feature is NOT guaranteed to clear the stop floor. The two are deliberately
#: different questions — "is this structure information?" (fee) vs "can this stop afford to be
#: hit?" (cost) — and the stop lane clamps distance itself (see the first caveat below).
#:
#: UPDATE (C5', 2026-07-26) — the grid above is unchanged (240 bins, so every "window range" and
#: "bin" figure still holds), but the "min HVN spacing" column is now a MAX of the 5%-of-range term
#: and an absolute round-trip-fee distance (``min_structure_separation_fraction``, levels/profile.py
#: ``_nodes``). The low-TF rows therefore read 0.100% rather than 0.019–0.042%; H1/H4 are unmoved
#: (5% of range = 0.344% already dominates 0.100%). The conclusion below is unaffected: 0.100% is
#: still well inside the 0.303% floor, so low-TF nodes remain non-structural.
#:
#: INDEPENDENT CORROBORATION (2026-07-26 문헌 조사) — the same H1 cut falls out of sampling theory,
#: on an axis that has nothing to do with fees. A volume profile IS a histogram, and the minimum bin
#: width a sample of n observations can support is standard statistics: Scott (1979) ``h = 3.49·σ·
#: n^(-1/3)``, Freedman–Diaconis ``h = 2·IQR·n^(-1/3)``. Applied to the live windows above
#: (σ approximated from the window range) the statistically supportable bin width is 3m 0.074%,
#: 5m 0.066%, 15m 0.114%, 1h 0.674%, 4h 1.144% — **only H1/H4 clear the 0.303% floor, exactly the
#: same split.** Two facts follow: (a) the fixed 240-bin grid is 24–48× over-partitioned versus any
#: standard rule (31 bars supports ~5 bins, not 240), and (b) a 3m profile cannot produce a
#: structural level even with a corrected grid, because its statistically honest bin width (0.074%)
#: is still inside the fee floor. Fixing the bin count at the source is the deeper repair and is
#: deliberately NOT done here — it would move every level in the system and needs its own campaign.
#:
#: CAVEATS this filter does NOT cover (do not re-derive them as new claims):
#:   * NOT a distance guarantee. Grid resolution bounds the level's *width*, not its distance
#:     from the mark — measured the same day, H1 nodes still sat at 0.085%/0.190%/0.222%, inside
#:     the floor. Distance remains ``noise_floored_stop``'s job (manage/service.py:1423 clamps
#:     every tighten candidate class-wide); this filter deliberately does not duplicate it. A
#:     distance predicate in noise-floor units is the more direct instrument and is deferred.
#:   * NOT an emptiness guarantee. H1 klines are always fetched (app/scan.py:201) so an H1
#:     profile always builds, but that does not put a node on the side you asked for: in the same
#:     probe 1 of 11 faces had NO structural level. A filtered ``None`` is ROUTINE — every
#:     consumer must be safe on it (the trail falls back to its swing anchor and otherwise
#:     abstains; stops never loosen — ``_structure_evidence`` abstains).
#:   * NOT for reads where a MICRO BAR JUDGES THE LEVEL. ``manage/barrier_facts.py`` decides
#:     break/rejection/room with M3 bars and an M3 ATR; raising only the level's horizon there
#:     would leave the ruler at M3. It is deliberately unfiltered — see the note in that file.
#:   * TF order is not window order. Ranking by CADENCE is a proxy for structural weight, not the
#:     mechanism — the mechanism is the window a profile actually covers, and the two are set
#:     independently (``levels/book.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS``: H1 269 bars ≈ 11.2 days,
#:     H4 155 bars ≈ 25.8 days). The proxy holds at the H1 floor because both clear the noise floor;
#:     do not read the ranking as a claim about which of H1/H4 is "more structural" — change the
#:     bar table and the calendar order changes with it while the ranking does not.
STRUCTURAL_MIN_TIMEFRAME = Timeframe.H1

#: MO1 has no fixed cadence so ``timeframe_seconds`` refuses it; ranking still needs it to sort
#: as the slowest bucket. Ordering-only approximation, never used as a duration.
_MONTH_RANK_SECONDS = 2_592_000


def timeframe_rank_seconds(timeframe: Timeframe) -> int:
    """Cadence of ``timeframe`` in seconds, for ORDERING only (MO1 approximated, never a duration).

    Public because the SWING producer needs the same ranking to decide which windows may publish a
    horizontal level at all (``levels/swing.py``): if the producer ranked timeframes with its own
    table, "structural" would mean two different things in the producer and in this filter.
    """
    if timeframe is Timeframe.MO1:
        return _MONTH_RANK_SECONDS
    return timeframe_seconds(timeframe)


def level_horizon_seconds(level: Level) -> Optional[int]:
    """Slowest provenance timeframe of ``level``, in seconds — its structural weight.

    Slowest-wins because provenance is the set of profiles that produced the level: a node
    confirmed on both 3m and 4h is a 4h node that 3m also sees, not a 3m node. Returns ``None``
    when no provenance timeframe parses to a known cadence (an unrankable level).

    NOTE this is LIVE behaviour, not a forward-looking contract: ``build_level_book`` merges
    same-kind levels that different timeframes place at the same coordinate into ONE level carrying
    every contributing provenance, and this rule decides that merged level's horizon. A level only
    one profile produced still carries a single provenance, for which slowest-wins is the identity.
    """
    best: Optional[int] = None
    for provenance in level.provenance:
        try:
            seconds = timeframe_rank_seconds(Timeframe(provenance.timeframe))
        except ValueError:
            continue
        if best is None or seconds > best:
            best = seconds
    return best


def level_precision(level: Level, *, scale_fraction: float) -> float:
    """무차원 [0,1] 좌표 정밀도 — 밴드가 좁을수록 1, ``scale_fraction`` 만큼 두꺼우면 0.

    **왜 이 함수가 필요한가 (C9, 2026-07-26 실물림).** ``Level.uncertainty`` 는 **절대 가격**(밴드
    반폭)이다. 소비자들이 그것을 ``clamp01(1.0 - level.uncertainty)`` 로 [0,1] 신뢰도로 취급해 왔고,
    그 식은 가격 단위를 확률처럼 읽는다 — BTC H1 VPVR 레벨의 unc 는 약 9.5(USDT)라 결과가 **상시
    0.0**, SWING 클러스터(unc 12~42)도 상시 0.0 이다. reliability=0 은 confluence 의 STRUCTURE 그룹을
    통째로 무력화한다(그 그룹의 유일 증거가 구조 검출기다).

    올바른 무차원화는 밴드 반폭을 **가격 대비 분수**로 만들고, 그 무기가 이미 선언한 **판정 스케일**과
    견주는 것이다: ``uncertainty / (mid × scale_fraction)``. 이 비교는 새 상수가 아니라 코드베이스에
    이미 있는 관용구다 — A/B 검출기는 터치 판정 분모로 ``max(level.mid * tolerance, level.hi -
    level.lo)`` 를 이미 쓰고 있다(같은 두 양의 비교). 뜻: *"레벨의 밴드가 내 터치 허용오차만큼
    두꺼우면 그 좌표는 나에게 정보를 주지 못한다."*

    ``scale_fraction`` 은 호출하는 무기가 이미 소유한 무차원 파라미터를 넘긴다(A/B = retest/pullback
    tolerance, S = 최소 sweep 깊이). 여기서 기본값을 주지 않는 이유가 그것이다 — 스케일은 판정하는
    쪽의 것이고, 이 함수는 **산식 한 곳**만 소유한다(세 무기가 같은 식을 복제하지 않게).

    비양수 ``scale_fraction`` 이나 비유한 입력은 **0.0**(정보 없음)으로 fail-closed 한다.

    열린 질문 (F13, 2026-07-26 — 이번 슬라이스에서 고치지 않음): 0.0 은 "정보 없음"인데
    ``strategy/confluence`` 는 증거의 **존재**로 그룹 충족을 세고 점수는 가중치로만 쓴다. 따라서
    reliability 0.0 짜리 증거도 그룹을 "채운" 것으로 읽힐 수 있다. 무차원화로 상시-0 은 사라졌지만
    (그것이 이 함수의 목적) "0 점 증거 = 부재로 취급"해야 하는지는 confluence 층의 계약 문제이므로
    그 층의 슬라이스에서 판정한다.
    """
    if not math.isfinite(scale_fraction) or scale_fraction <= 0:
        return 0.0
    if not math.isfinite(level.uncertainty) or not math.isfinite(level.mid) or level.mid <= 0:
        return 0.0
    ratio = (level.uncertainty / level.mid) / scale_fraction
    return max(0.0, min(1.0, 1.0 - ratio))


def level_meets_min_timeframe(level: Level, min_timeframe: Optional[Timeframe]) -> bool:
    """``level`` 의 구조 지평이 ``min_timeframe`` 이상인가(``None`` = 필터 없음 = 전부 통과).

    PUBLIC (2026-09-05): 04 도면이 목표 후보를 거를 때 같은 술어를 쓴다. day/swing 무기의 TP 는
    3m/5m/15m VPVR 노드가 아니라 H1+ 구조여야 하는데, 그 판정을 무기마다 복제하면 "구조"의 뜻이
    ``nearest_support``/``nearest_resistance`` 와 갈린다 — 여기 하나만 소유한다.
    랭크 불가 레벨은 fail-closed 로 배제한다(구조로 인정하면 필터가 있으나 마나가 된다).
    """
    if min_timeframe is None:
        return True
    horizon = level_horizon_seconds(level)
    if horizon is None:
        return False  # unrankable -> excluded from structural reads (fail-closed)
    return horizon >= timeframe_rank_seconds(min_timeframe)


#: 이 모듈 안의 기존 호출부가 쓰는 이름(위 함수와 동일 객체 — 판정 갈래 없음).
_timeframe_ok = level_meets_min_timeframe


def nearest_support(
    book: LevelBook,
    price: float,
    *,
    kinds: Optional[FrozenSet[LevelKind]] = None,
    min_timeframe: Optional[Timeframe] = None,
) -> Optional[Level]:
    candidates = [
        level
        for level in book.supports
        if level.mid < price
        and (kinds is None or level.kind in kinds)
        and _timeframe_ok(level, min_timeframe)
    ]
    return max(candidates, key=lambda level: level.mid) if candidates else None


def nearest_resistance(
    book: LevelBook,
    price: float,
    *,
    kinds: Optional[FrozenSet[LevelKind]] = None,
    min_timeframe: Optional[Timeframe] = None,
) -> Optional[Level]:
    candidates = [
        level
        for level in book.resistances
        if level.mid > price
        and (kinds is None or level.kind in kinds)
        and _timeframe_ok(level, min_timeframe)
    ]
    return min(candidates, key=lambda level: level.mid) if candidates else None


def levels_between(
    book: LevelBook, price_a: float, price_b: float, *, include_nodes: bool = False
) -> Tuple[Level, ...]:
    low, high = sorted((price_a, price_b))
    levels = book.supports + book.resistances
    if include_nodes:
        levels += book.nodes
    return tuple(sorted((level for level in levels if low <= level.mid <= high), key=lambda x: (x.mid, x.id)))


def invalidation_candidates(
    book: LevelBook, side: str, entry_band: Tuple[float, float]
) -> Tuple[Level, ...]:
    normalized_side = side.strip().lower()
    entry_low, entry_high = entry_band
    if entry_low <= 0 or entry_high < entry_low:
        raise ValueError("entry_band must satisfy 0 < low <= high")
    if normalized_side == "long":
        return tuple(
            sorted(
                (level for level in book.supports if level.hi < entry_low),
                key=lambda level: (-level.mid, level.id),
            )
        )
    if normalized_side == "short":
        return tuple(
            sorted(
                (level for level in book.resistances if level.lo > entry_high),
                key=lambda level: (level.mid, level.id),
            )
        )
    raise ValueError("side must be 'long' or 'short'")


@dataclass(frozen=True)
class StructureObstacle:
    """방향 ``side`` 로 가는 길을 막고 선 구조 하나와 거기까지의 **가격 거리**.

    거리는 레벨 밴드의 **가까운 쪽 끝**에서 잰다 — 밴드 안 아무 가격에서나 반응이 시작될 수
    있으므로 ``mid`` 로 재면 이미 밴드에 들어와 있는 상태를 "아직 멀다"로 읽는다
    (``structural_target.target_clears_cost`` 가 목표 거리를 재는 규칙과 같은 자).
    기준가가 밴드 **안**이면 거리는 ``0.0`` 이다(음수가 아니다 — 이미 닿아 있다는 뜻).
    """

    level: Level
    distance: float


def _is_same_structure_as_a_target(level: Level, targets: Sequence["TargetStructure"]) -> bool:
    """이 레벨이 **그 트레이드의 목표 자체**인가 (U12b — astra S2 accepted).

    종전에는 목표 밴드와 **1 bin 이라도 겹치면** 장애물에서 지웠다. 그것은 너무 넓다: astra 반례
    — LONG 기준가 100 · 목표 [100.13, 100.16] · 별개 장애물 [100.05, 100.13] — 에서 진짜 장애물이
    **경계 한 점을 공유한다는 이유로** 사라졌고, 그 장애물의 시작(0.05)은 손익분기 하한(0.120072)
    **안쪽**이었다. 즉 거절돼야 할 트레이드가 통과했다.

    "같은 구조"의 판정은 둘 중 하나여야 한다:
      (1) **같은 레벨 id** — 무기가 레벨북에서 고른 목표는 앵커 id 가 곧 그 레벨의 id 다
          (``RF3._nearest_fade_level`` 등 11 무기가 그렇게 만든다).
      (2) 레벨 밴드가 **목표의 중심을 품는다** — 좌표가 1 bin 어긋난 같은 구조를 통과시키기 위한
          여유이고, 경계 접촉만으로는 성립하지 않는다(중심이 밖이면 다른 구조다).
    """
    for target in targets:
        if target.anchor_id and level.id == target.anchor_id:
            return True
        if level.lo <= target.reference <= level.hi:
            return True
    return False


@dataclass(frozen=True)
class TargetStructure:
    """장애물 판정에서 제외할 **이 트레이드 자신의 목표**의 정체(밴드가 아니라 정체다)."""

    anchor_id: Optional[str]
    reference: float


def _held_as(level: Level, direction: str) -> bool:
    """이 레벨이 ``direction`` 쪽으로 **버틴 상태인가** (U12b).

    ``"up"`` = 바닥으로 버텼다(마지막 되돌림이 위로 났고 그 뒤 밴드 아래로 마감한 봉이 없다),
    ``"down"`` = 천장으로 버텼다. 증거를 세지 않는 계보(VPVR)는 항상 ``False`` 다 —
    **없는 증거로 판정하지 않는다**(0-A).
    """
    return (
        level.evidence.held_direction == direction
        and bool(level.evidence.held_intact)
    )


def _obstacles(
    book: LevelBook,
    *,
    side: str,
    price: float,
    include_near: bool,
    targets: Sequence[TargetStructure],
    min_timeframe: Optional[Timeframe],
    anchor_ids: FrozenSet[str],
    require_held_at_zero: bool,
):
    """``side`` 로 가는 길을 막는 레벨들을 (레벨, 거리)로 흘려보낸다 — 두 공개 질의의 공통 몸통.

    LONG 의 장애물은 진입 **위**의 구조, SHORT 의 장애물은 진입 **아래**의 구조다.

    **자격은 세 갈래다** (U12b — 두 렌즈 + astra 가 각각 한 갈래를 요구했다).

    (A) **극성으로 버틴 레벨은 거리 0 도 장애물이다.** "버텼다"의 정의는 마크가 아니라 **과거
        사실**이다: 마지막 되돌림이 그 방향으로 났고, 그 뒤로 밴드를 깨고 마감한 봉이 없다
        (``_held_as``). SHORT 의 장애물은 **위로 버틴 바닥**, LONG 의 장애물은 **아래로 버틴
        천장**이다. 종전 판(마크 기준 role)은 **같은 확정봉에서 마크만 한 틱 움직여도**
        [99.50, 99.51] 이 SUPPORT↔RESISTANCE 로 뒤집혀 SOL 숏의 거절이 사라졌다(astra S1).

    (B) **그 밖의 레벨은 *엄격히 앞*에 있을 때만 장애물이다.** 거리 0 까지 넓히면 자기 진입
        앵커가 자기 장애물이 되고, 좁히면 마크 아래라 SUPPORT 로 분류됐지만 진입가 **위**에
        있는 H1 밴드를 롱이 못 본다. 두 반례를 동시에 만족하는 경계가 "엄격히 앞"이다.

    (C) **후보 자신의 앵커는 어떤 거리에서도 장애물이 아니다.** 종전에는 "거리 0 의 반대 역할
        레벨"을 통째로 지웠는데, 그것은 **무관한 구조까지 지웠다**(astra S1). 이제 ``anchor_ids``
        로 **그 레벨이 정말 이 후보의 앵커인지 id 로 확인**한다.

    ``targets`` 는 이 트레이드 자신의 목표들이다 — 목표는 장애물이 아니다(``_is_same_structure_as_a_target``).
    ``require_held_at_zero`` 는 (A)를 켜고 끈다. **장애물** 질의에서는 항상 켠다("내 앞을 막는
    것인가"). **받침** 질의(``AT_STRUCTURE`` 의 backing)에서는 끈다 — 거기서 거리 0 은 "내가 그
    구조 위에 서 있다"는 뜻이고, 그것이 바로 찾던 답이기 때문이다. 같은 규칙을 양쪽에 걸면
    자기 앵커 위에 선 A/B/S 가 ``no_backing_structure`` 로 죽는다(실측 회귀).

    ``min_timeframe`` 은 S/R 파티션에만 걸린다: 근거리 레벨은 TF 가 아니라 **셀 수 있는 증거**로
    자격을 얻는다(서로 다른 봉 2 회 이상 터치).
    """
    normalized = side.strip().lower()
    if normalized not in ("long", "short"):
        raise ValueError("side must be 'long' or 'short'")
    if not math.isfinite(price) or price <= 0:
        raise ValueError("price must be finite and positive")
    near_ids = frozenset(level.id for level in book.near_levels)
    held_direction = "down" if normalized == "long" else "up"
    directional = book.supports + book.resistances + (
        tuple(book.near_levels) if include_near else ()
    )
    for level in directional:
        if level.id in anchor_ids:
            continue
        if _is_same_structure_as_a_target(level, targets):
            continue
        if level.id not in near_ids and not level_meets_min_timeframe(level, min_timeframe):
            continue
        if normalized == "long":
            if level.hi < price:
                continue
            distance = max(0.0, level.lo - price)
        else:
            if level.lo > price:
                continue
            distance = max(0.0, price - level.hi)
        if require_held_at_zero and distance <= 0.0 and not _held_as(level, held_direction):
            continue
        yield StructureObstacle(level, distance)


def structure_ahead(
    book: LevelBook,
    *,
    side: str,
    price: float,
    include_near: bool = True,
    targets: Sequence[TargetStructure] = (),
    min_timeframe: Optional[Timeframe] = None,
    anchor_ids: FrozenSet[str] = frozenset(),
    require_held_at_zero: bool = True,
) -> Optional[StructureObstacle]:
    """``price`` 에서 ``side`` 방향으로 처음 만나는 반대 구조. 없으면 ``None``.

    ``None`` 은 **"앞이 비어 있다"가 아니라 "이 책 안에서는 못 찾았다"**이다 — 소비자는
    ``LevelBook.structure_abstained_timeframes`` 로 "판정 못 한 지평"을 함께 읽어야 한다
    (``models.LevelBook`` 의 같은 필드 주석). 동률 거리는 ``level.id`` 로 깨서 같은 책이
    항상 같은 장애물을 돌려준다(결정론).
    """
    obstacles = list(
        _obstacles(
            book,
            side=side,
            price=price,
            include_near=include_near,
            targets=tuple(targets),
            min_timeframe=min_timeframe,
            anchor_ids=anchor_ids,
            require_held_at_zero=require_held_at_zero,
        )
    )
    if not obstacles:
        return None
    return min(obstacles, key=lambda item: (item.distance, item.level.id))


def held_counter_levels(
    book: LevelBook,
    *,
    side: str,
    price: float,
    max_distance: float,
    min_touches: int = 2,
    min_rejections: int = 1,
    targets: Sequence[TargetStructure] = (),
    min_timeframe: Optional[Timeframe] = None,
    anchor_ids: FrozenSet[str] = frozenset(),
) -> Tuple[StructureObstacle, ...]:
    """``max_distance`` 안에 있으면서 **실제로 되돌린 적이 있는** 반대 구조들 (가까운 순).

    ``structure_ahead`` 와 같은 장애물 집합을 쓰되 **증거**로 한 번 더 거른다: 서로 다른 봉
    ``min_touches`` 회 이상 닿았고(선의 정의 — ``levels/swing._MIN_TOUCHES_FOR_A_LINE``),
    그중 ``min_rejections`` 회 이상이 레벨 밖으로 되돌아 마감했을 것
    (``LevelEvidence.rejection_count``). 증거를 세지 않는 계보(VPVR: ``touch_count`` 가
    ``None``)는 통과하지 못한다 — 이 질의는 "여기서 되돌려진 적이 있다"는 **셀 수 있는**
    사실만 근거로 삼는다(0-A: 없는 증거로 게이트를 만들지 않는다).
    """
    if not math.isfinite(max_distance) or max_distance < 0:
        raise ValueError("max_distance must be finite and non-negative")
    if min_touches < 1 or min_rejections < 0:
        raise ValueError("touch/rejection floors must be non-negative counts")
    found = [
        obstacle
        for obstacle in _obstacles(
            book,
            side=side,
            price=price,
            include_near=True,
            targets=tuple(targets),
            min_timeframe=min_timeframe,
            anchor_ids=anchor_ids,
            require_held_at_zero=True,
        )
        if obstacle.distance <= max_distance
        and (obstacle.level.evidence.touch_count or 0) >= min_touches
        and (obstacle.level.evidence.rejection_count or 0) >= min_rejections
        # 이 질의의 뜻은 "**최근에 실제로 되돌린** 반대 구조"다. ``_obstacles`` 가 거리 0 에서만
        # 극성을 요구하므로, 여기서는 거리와 무관하게 한 번 더 요구한다 — 그래야 "옛날에
        # 뚫린 선이 그냥 앞에 있는 것"과 "방금 버틴 자리"가 섞이지 않는다(astra D).
        and _held_as(obstacle.level, "up" if side.strip().lower() == "short" else "down")
    ]
    return tuple(sorted(found, key=lambda item: (item.distance, item.level.id)))


def round_levels_between(book: LevelBook, a: float, b: float):
    """가격창 안(경계 포함)의 라운드 좌표 — S3 query-time context 소비 표면.

    ``round_levels`` 파티션은 구조 레벨이 아니라 산술 좌표라(``levels/round_grid.py``) 소비자가
    명시적으로 이 헬퍼를 불러야만 닿는다(kind-blind 순회 표면에 없음 — CODEX_DESIGN §50). 경계는
    양쪽 포함이고 인자 순서는 무관하다(창은 창이지 방향이 아니다). 파티션이 비면 빈 튜플.
    """
    low, high = (a, b) if a <= b else (b, a)
    return tuple(fact for fact in book.round_levels if low <= fact.price <= high)


__all__ = [
    "STRUCTURAL_MIN_TIMEFRAME",
    "StructureObstacle",
    "TargetStructure",
    "held_counter_levels",
    "invalidation_candidates",
    "level_horizon_seconds",
    "level_meets_min_timeframe",
    "level_precision",
    "levels_between",
    "nearest_resistance",
    "nearest_support",
    "round_levels_between",
    "structure_ahead",
    "timeframe_rank_seconds",
]
