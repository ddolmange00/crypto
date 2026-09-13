"""Pure queries over a precomputed LevelBook."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import FrozenSet, Optional, Sequence, Tuple

from auto_trade.levels.models import Level, LevelBook, LevelKind, LevelRole
from auto_trade.observe.models import Timeframe, timeframe_seconds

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


def _obstacles(
    book: LevelBook,
    *,
    side: str,
    price: float,
    include_near: bool,
    exclude_bands: Sequence[Tuple[float, float]],
    min_timeframe: Optional[Timeframe],
):
    """``side`` 로 가는 길을 막는 레벨들을 (레벨, 거리)로 흘려보낸다 — 두 공개 질의의 공통 몸통.

    LONG 의 장애물은 진입 **위**의 저항, SHORT 의 장애물은 진입 **아래**의 지지다("반대 구조").
    경계는 role 이 맞는 레벨에 한해 **닫혀 있다**: 기준가가 그 밴드 안이거나 모서리에
    앉아 있으면 거리 0 인 장애물이다("그 구조 위에 서 있다"). 열린 부등호였다면 가장 충돌이
    심한 경우 — 지지 밴드 바로 위에서 파는 숏 — 이 **조용히 장애물 0 건**으로 읽혔다
    (SOLUSDT 2026-09-13 13:30Z 실사례). role 이 다른 레벨은 거리 0 에서 제외되며, 그 이유와
    두 반례는 아래 구현 주석에 있다.

    ``min_timeframe`` 은 S/R 파티션 **에만** 걸린다(``level_meets_min_timeframe``). 근거리 파티션은
    통과시키는 것이 의도다: 그 필터가 묻는 것은 "이 좌표가 구조라고 부를 만한가"이고, 저TF
    VPVR 노드에 대한 대답은 아니오(§이 파일 상단 유도 — 수수료 바닥이 이미 지운 요철)지만
    근거리 수평선에 대한 대답은 **예**다. 근거리 레벨은 TF 가 아니라 **셀 수 있는 증거**로
    자격을 얻는다(서로 다른 봉 2 회 이상 터치 = ``levels/swing._MIN_TOUCHES_FOR_A_LINE``).
    두 파티션에 같은 TF 필터를 걸면 이 슬라이스가 만든 사실이 그 자리에서 다시 지워진다.

    ``exclude_bands`` 는 **이 트레이드 자신의 목표 밴드들**이다. 목표는 장애물이 아니다 —
    목표까지 가는 것이 논지이므로, 그것을 장애물로 세면 구조를 향해 도는 모든 페이드/마그넷
    논지가 자기 목표 때문에 거절된다(L2 naked-POC 처럼 목표가 곧 구조인 무기 전부). 밴드
    **각각**과 겹치는지 보는 이유는, 합집합으로 한 번에 재면 TP1 과 TP3 **사이**의 진짜
    장애물까지 함께 지워지기 때문이다. 겹침 판정(포함이 아님)인 것은 같은 구조를 가리키는데
    좌표가 1 bin 어긋나는 경우를 통과시키기 위해서다.
    """
    normalized = side.strip().lower()
    if normalized not in ("long", "short"):
        raise ValueError("side must be 'long' or 'short'")
    if not math.isfinite(price) or price <= 0:
        raise ValueError("price must be finite and positive")
    # 장애물 자격은 **두 갈래**다. 두 반례가 각각 한 갈래를 요구했고, 둘 다 2026-09-13
    # 2렌즈 REFUTE 에서 나왔다.
    #
    # (A) **role 이 맞는 레벨은 거리 0 도 장애물이다.** 지지는 숏의 장애물이다 — 진입이 그
    #     밴드 안이거나 모서리에 앉아 있으면 "그 바닥 위에 서서 판다"이고, 그것이 SOLUSDT
    #     2026-09-13 13:30Z 사고 그 자체다(진입 99.50 · 3m 지지 밴드 [99.50, 99.51]).
    #
    # (B) **role 이 다른 레벨은 *엄격히 앞*에 있을 때만 장애물이다.** role 은 책이 **마크**
    #     기준으로 가른 것이라 진입가 기준으로는 뒤집힐 수 있다: 마크 100.00 · H1 밴드
    #     [99.88, 99.92] 는 지지(mid < mark)인데, 99.64 에서 사는 롱에게는 **머리 위 첫
    #     구조**다(quant REFUTE F3). 거꾸로 그 술어를 거리 0 까지 넓히면 자기 진입 앵커가
    #     자기 장애물이 된다 — 근거리 지지 [99.50, 99.51] 에 붙은 롱은 기준가가 99.51 이라
    #     거리 0 의 장애물로 읽혀 **100% 자기 거절**된다(strategy REFUTE F1). 진입 앵커는
    #     언제나 진입가의 **반대편 또는 그 자리**에 있으므로(LONG 은 아래, SHORT 은 위),
    #     "엄격히 앞"이라는 조건 하나가 그 자기 거절을 구성상 불가능하게 만든다.
    #
    # 진입 밴드를 예외 목록에 넣는 방법은 답이 아니다: 같은 밴드에 붙은 SHORT — 즉 (A) —
    # 까지 함께 살아난다.
    #
    # 두 갈래 규칙 덕분에 파티션을 **role 로 미리 고를 필요가 없다** — 세 파티션 전부를 한
    # 집합으로 훑고 위 두 조건이 자격을 가른다. 그래서 (B)가 S/R 파티션에도 똑같이 적용된다:
    # 마크 아래라서 SUPPORT 로 분류됐지만 진입가 **위**에 있는 H1 밴드는, 옛 구현에서 LONG 의
    # 후보 목록(``resistances``)에 아예 들어오지 못해 조용히 없는 셈이 됐다.
    near_ids = frozenset(level.id for level in book.near_levels)
    in_role = LevelRole.RESISTANCE if normalized == "long" else LevelRole.SUPPORT
    directional = book.supports + book.resistances + (
        tuple(book.near_levels) if include_near else ()
    )
    for level in directional:
        if any(level.lo <= band[1] and band[0] <= level.hi for band in exclude_bands):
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
        if distance <= 0.0 and level.role is not in_role:
            continue
        yield StructureObstacle(level, distance)


def structure_ahead(
    book: LevelBook,
    *,
    side: str,
    price: float,
    include_near: bool = True,
    exclude_bands: Sequence[Tuple[float, float]] = (),
    min_timeframe: Optional[Timeframe] = None,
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
            exclude_bands=tuple(exclude_bands),
            min_timeframe=min_timeframe,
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
    exclude_bands: Sequence[Tuple[float, float]] = (),
    min_timeframe: Optional[Timeframe] = None,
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
            exclude_bands=tuple(exclude_bands),
            min_timeframe=min_timeframe,
        )
        if obstacle.distance <= max_distance
        and (obstacle.level.evidence.touch_count or 0) >= min_touches
        and (obstacle.level.evidence.rejection_count or 0) >= min_rejections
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
