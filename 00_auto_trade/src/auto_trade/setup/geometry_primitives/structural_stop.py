"""구조 스탑 + 추격 금지 — **전 무기 공통 단일 관문** (U13, 2026-09-14).

## 왜 이 파일이 생겼나 (실측)

대표님 2026-09-14: *"지금 계속 봇이 개병신같은 자리에서 들어가서 손절나잖아 그게 최우선
해결해야할 문제야."*

섀도우 80 건 부검(``research/T1_trader_diagnosis_20260914.md`` · 본 슬라이스 보고서
``research/U13_structural_stop_audit.md`` §1 이 1 차 출처 쿼리를 싣는다):

* 어느 무기도 **"시장이 내 논지를 반증하는 자리"** 를 묻지 않는다. 스탑은 전부 변동성 단위
  (RF3 ``1.30×ATR`` · RF4 ``1.2×ATR`` · RF6 ``1.0×ATR``)이거나 패턴 국소 극값이다.
* 그래서 진입 시점의 **뒤를 받치는 구조까지의 거리**와 스탑이 서로 아무 관계가 없다:
  실측 중앙값은 스탑 1.23 ATR · 뒤 구조 1.73 ATR 이고 둘의 상관은 설계상 존재하지 않는다.
* 패자 49 건 중 24 건이 **+0.25R 도 못 보고 역행**했다(임펄스 끝 진입 = 추격).

## 이 관문이 하는 일 (무기는 제안, 관문이 집행)

하나의 좌표 질문을 네 걸음으로 푼다 — 전부 같은 자(**트리거 TF ATR**)로 잰다.

1. **backing structure** — 진입 뒤를 받치는 첫 구조. 출처가 둘이고 **더 가까운 쪽**을 쓴다:
   레벨북(``levels/query.structure_ahead`` 를 *반대 방향*으로 = U12 가 ``backing_ratio`` 를
   재는 바로 그 질의)과 트리거 TF 의 확정 스윙 피벗(``observe/indicators`` — U12
   ``levels/swing`` 과 08 ``manage/payoff`` 가 공유하는 같은 원시 함수). 레벨북 계보만 쓰면
   ``OWN_STRUCTURE`` 무기(추세선·FVG·EMA·슈퍼트렌드·naked POC·GEX·포지셔닝)는 받치는
   구조가 책 밖이라 영원히 "구조 없음"이 되고, 피벗만 쓰면 책이 아는 H1+ 구조를 버린다.
2. **structural stop** — 그 구조의 **먼 쪽 끝** 너머 ``buffer_atr × ATR``.
   최종 경계 = ``farther_of(무기 제안, 구조 스탑)`` — 관문은 **넓히기만** 한다.
3. **noise floor** — 최종 스탑이 ``noise_floor_atr × ATR`` 보다 좁으면 거기까지 넓힌다.
4. **reach limit(추격 금지)** — 진입 기준가 → 최종 경계 거리가 ``reach_atr(style) × ATR``
   을 넘으면 그 자리는 **자리가 아니다**: ``DEFER``.

**reach 가 곧 위치 규칙이다** (astra A8 §E). "받치는 구조에서 K×ATR 안에서만 진입한다"는
한 부등식이 (a) 스탑을 구조에 두는 것과 (b) 임펄스 끝 추격을 막는 것을 동시에 집행한다 —
그래서 fade 계열(RF1/RF3/RF4/RF6)이 U12 통과 후에도 아무 데서나 발화하던 구멍이 여기서
닫힌다. 위치 술어를 하나 더 만들지 않는 이유가 이것이다: 같은 질문을 두 번 물으면 두 답이
갈리고, 그것이 §3-J 가 말하는 latent coupling 이다.

## 왜 04 물질화 경계인가 (무기 blueprint 가 아니라)

``ScenarioCandidate`` 를 만드는 곳이 **18 군데**다(무기 15 직접 + ``single_leg``(B·S) +
``pattern_retest``(C1·C2) + ``infra/scenario_store`` 복원 — grep 실측). 무기 쪽에 얹으면
20 번째 무기가 또 우회한다(§3-K) — 그래서
``scenario/geometry.validate_scenario_geometry`` 와 ``scenario/structure_location`` 이 이미
서 있는 **모든 후보가 반드시 지나는 그 한 자리**에 둔다.

## 순서 (materializer 안에서 고정)

``무기 제안 → validate_scenario_geometry → 이 관문 → structure_location(U12)``.

U12 뒤가 아니라 **앞**이어야 하는 이유: U12 의 ``room_ratio``/``backing_ratio``/
``degenerate_stop`` 은 전부 **스탑 거리를 자로** 쓰는데, 이 관문이 그 자를 바꾼다. U12 를
먼저 돌리면 그 판정은 **버려진 좌표**에 대한 판정이 된다(astra A8 §E).

정직 표기: U12 의 runway 하한(``room_floor``)은 **가격 분수**(왕복 비용)라 스탑 거리에
비례하지 않는다. 따라서 스탑을 넓혀도 runway 거절은 늘지 않고, ``backing_ratio`` 는
오히려 **작아져** ``AT_STRUCTURE`` 판정이 느슨해진다(분모가 커진다). 두 게이트의 실제
상호작용은 보고서 §4 에 수치로 적는다 — "더 빡빡해진다"는 서술은 실측과 반대다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping, Optional, Sequence, Tuple

from auto_trade.structure.book import LEVEL_BOOK_STRUCTURAL_WINDOW_BARS
from auto_trade.structure.models import LevelBook
from auto_trade.structure.query import STRUCTURAL_MIN_TIMEFRAME, TargetStructure, structure_ahead
from auto_trade.market_data.horizons import PER_BAR_CONVENTIONS, PIVOT_K
from auto_trade.market_data.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    warmed_wilder_atr,
)
from auto_trade.market_data.models import SymbolSnapshot, Timeframe
from auto_trade.setup.models import LegRole, ScenarioCandidate
from auto_trade.strategies.models import Side


#: 구조선과 스탑 사이의 완충 — **저장소가 이미 쓰는 폭**이지 새 직관이 아니다.
#: ``weapons/L3_trendline_bounce_day`` (추세선 ±0.25 ATR) · ``C1_topping_reversal_swing`` /
#: ``C2_bear_continuation_swing`` (패턴 ±0.25 ATR) · ``L1_fvg_reclaim_day`` (갭폭 0.25) 가
#: 같은 0.25 를 쓴다. 회고 실측(premature_stop 35 건, 보고서 §1-b): 완충 0 → 27/35,
#: 0.10 → 28/35, 0.25 → 29/35, 0.50 → 31/35 이 스탑 뒤 마크 피크까지 **살아남았을** 것이다.
#: 0.50 이 더 많이 살리지만 그만큼 수량을 깎고 reach 거절을 늘리므로, 저장소 관례와 일치하고
#: 이득의 대부분을 가져오는 0.25 를 택한다.
BUFFER_ATR = 0.25                                                    # unverified initial

#: 노이즈 바닥 — 최종 스탑이 이보다 좁으면 여기까지 넓힌다(사이징이 수량을 자동으로 줄인다,
#: ``risk/sizing.py`` ``risk_cash = quantity × stop_distance``).
#:
#: **근거(보고서 §1-a/§1-b)**: 80 건 중 스탑 < 0.50 ATR 인 3 건은 **승 0 · 평균 −1.35R**
#: 이었고, 같은 표본에서 거래가 실제로 **필요로 했던** 스탑 폭(진입→마크 피크 사이의 최대
#: 역행)의 p25 가 **0.62 ATR** 이다 — 즉 이 표본의 어떤 거래도 0.5 ATR 미만을 필요로 하지
#: 않았다. 넓히기만 하고 거절하지 않으므로 과차단 위험이 없다(§7-3).
NOISE_FLOOR_ATR = 0.50                                               # unverified initial

#: 도달 한계(추격 금지) — 스타일별. 진입 기준가에서 최종 스탑까지가 이 배수를 넘으면 DEFER.
#:
#: **근거 두 갈래**:
#: (a) 저장소 상수 — ``weapons/B_breakout_day._ACCEPTANCE_MAX_REACH_ATR = 1.50`` 이 이미
#:     "스톱이 구조가 아니게 되는 거리"를 1.5 ATR 로 부르고 있고, A5/A6 의 스윙±ATR 버퍼도
#:     1.5 다. scalp 하한을 그 값에 맞춘다(같은 뜻의 숫자를 두 개 만들지 않는다).
#: (b) 실측 — 80 건이 **실제로 필요로 했던** 스탑 폭은 중앙 0.96 ATR · p75 1.78 · p90 2.56
#:     (패자 56 건 기준). 2.56 ATR 보다 넓은 스탑은 이 표본에서 노이즈 보호를 사는 것이
#:     아니라 그냥 구조에서 먼 것이다. swing 상한을 그 p90 자리(2.5)에 둔다.
#: day 는 두 값 사이(2.0)다 — 보간이며 독립 근거가 없다.
#:
#: **정직 표기(§3-N)**: 이 표본에서 K 를 낮추는 것이 실현 R 을 **개선하지 않는다**.
#: K=2.0 에서 걸리는 55 건의 평균이 −0.295R, 통과하는 25 건이 −0.455R 로 오히려 반대
#: 방향이다(보고서 §1-c 표). 그러므로 이 상수들은 **수익 필터로 검증된 값이 아니라**
#: "스탑이 구조에 닿아 있어야 한다"는 규칙의 집행 폭이다. 표본 n≥40 재측정 전까지
#: 효과를 주장하지 않는다.
REACH_ATR_BY_STYLE: Mapping[str, float] = MappingProxyType(
    {
        # lead 2026-09-14 06:1x: the per-style 1.5/2.0/2.5 draft deferred 42/80 of the retro sample and
        # the deferred cohort was the BETTER one (-0.264R vs kept -0.631R, t=-1.84, in-sample), so K is
        # NOT a profit filter. It stays a guard against absurd stops only: flat 3.0 ATR (measured
        # 17/80 deferred, mostly BM2/A6 whose "scalp" stops sit at ~3 ATR). Re-measure at n>=40.
        "scalp": 3.0,                                                # unverified initial (guard)
        "day": 3.0,                                                  # unverified initial (guard)
        "swing": 3.0,                                                # unverified initial (guard)
    }
)
#: 스타일 라벨이 표에 없을 때. 표에 없는 스타일은 **존재하지 않아야** 하지만(manifest 가
#: 셋 중 하나를 선언한다), 표를 조용히 넓히는 대신 가장 보수적인 값(가장 좁은 허용)으로
#: 닫는다 — 미지의 스타일이 가장 관대한 취급을 받는 것은 fail-open 이다.
DEFAULT_REACH_ATR = min(REACH_ATR_BY_STYLE.values())

#: ATR 기간 — **관례 등록부에서 읽는다**(``observe/horizons.PER_BAR_CONVENTIONS``).
#: ``levels/config.LevelConfig.swing_atr_period`` 와 같은 출처라 책·08 트레일·이 관문이
#: 한 자를 쓴다(``materializer._CHARTER_ATR_PERIOD`` 의 거울 14 와도 같은 값).
ATR_PERIOD = PER_BAR_CONVENTIONS["atr"].bar_periods[0]


#: 거절 사유 코드. 생산자인 이 모듈이 문자열 SSOT 다(``structure_location`` 와 같은 규율 —
#: 원장 ``learn/scan_disposition`` 과 테스트가 같은 상수를 읽는다).
STRUCTURAL_STOP_PREFIX = "structural_stop"
#: 트리거 TF 를 못 정했거나 그 TF 의 ATR 을 못 구했다 = **자가 없다**. 자 없이 통과시키는
#: 것이 바로 조용한 폴백이므로(§3-O②) 거절하되, 다음 프레임이면 달라지는 데이터 조건이라
#: DEFER 다(``data_unusable`` 과 같은 계급).
NO_ATR_CODE = f"{STRUCTURAL_STOP_PREFIX}:no_atr"
#: 진입 뒤를 받치는 구조가 **어느 계보에도 없다** = 레인지 한복판이다. 대표님 요구
#: ("fade 는 구조에 붙어서만")의 집행점이고, 시장 조건이므로 DEFER 다.
NO_STRUCTURE_CODE = f"{STRUCTURAL_STOP_PREFIX}:no_structure"
#: 구조까지 너무 멀다 = 임펄스 끝에서 추격하고 있다.
BEYOND_REACH_CODE = f"{STRUCTURAL_STOP_PREFIX}:stop_beyond_reach"


@dataclass(frozen=True)
class StructuralStopPolicy:
    """이 관문의 임계 묶음 — 값 객체(주입 가능, 테스트가 갈아끼운다)."""

    buffer_atr: float = BUFFER_ATR
    noise_floor_atr: float = NOISE_FLOOR_ATR
    reach_atr_by_style: Mapping[str, float] = REACH_ATR_BY_STYLE
    default_reach_atr: float = DEFAULT_REACH_ATR
    #: ``False`` = **명시적 비활성**. 무기 기하 자체를 검증하는 기존 테스트가 무기가 실은
    #: 좌표를 그대로 읽을 수 있어야 하기 때문이고(그 픽스처들의 밴드는 가격의 2% 폭이라
    #: 구조 질의가 뜻을 갖지 않는다), 그 선택은 **호출부에 사유와 함께** 남는다. 라이브
    #: 합성 루트는 기본값을 쓰고, 그 사실은 계약 테스트가 잠근다.
    enforced: bool = True

    def __post_init__(self) -> None:
        for name in ("buffer_atr", "noise_floor_atr", "default_reach_atr"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                # 음수는 부등호를 조용히 뒤집는다(완충이 스탑을 *좁히고*, 바닥이 거꾸로 된다).
                raise ValueError(f"{name} must be finite and non-negative")
        if not isinstance(self.enforced, bool):
            raise ValueError("enforced must be a bool")
        table = dict(self.reach_atr_by_style)
        for style, value in table.items():
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"reach limit for {style!r} must be finite and positive")
        object.__setattr__(self, "reach_atr_by_style", MappingProxyType(table))

    def reach_for(self, style: object) -> float:
        return self.reach_atr_by_style.get(
            str(style).strip().lower(), self.default_reach_atr
        )


DEFAULT_STRUCTURAL_STOP_POLICY = StructuralStopPolicy()


@dataclass(frozen=True)
class StructuralStopVerdict:
    """관문의 전체 판독 — 사유 하나가 아니라 **잰 값**까지 돌려준다.

    ``reason is None`` 이면 통과다. ``boundary`` 는 통과했을 때 후보가 가져야 할 **최종**
    무효화 경계이고, 거절이면 마지막으로 계산된 값이다(감사용). 나머지 필드는 통과/거절과
    무관하게 채워지므로 회고 분석과 테스트가 같은 숫자를 읽는다 — 게이트가 무엇을 보고 그렇게
    판정했는지 재구성할 수 없으면 그 판정은 감사할 수 없다(U12 verdict 와 같은 규율).
    """

    reason: Optional[str]
    entry_reference: float
    weapon_boundary: float
    boundary: float
    #: 받치는 구조의 **먼 쪽 끝**(스탑이 넘어가야 하는 좌표). 못 찾았으면 ``None``.
    anchor_edge: Optional[float]
    #: ``"level_book:<level id>"`` | ``"swing_pivot:<timeframe>"`` | ``None``.
    anchor_source: Optional[str]
    atr: Optional[float]
    #: 진입 기준가 → 최종 경계 거리 ÷ ATR (보고용 무차원값; ATR 이 없으면 ``None``).
    reach_atr: Optional[float]
    #: 이 후보에 적용된 도달 한계(ATR 배수).
    reach_limit_atr: float
    #: 관문이 스탑을 실제로 넓혔는가.
    widened: bool


def worst_entry_reference(candidate: ScenarioCandidate) -> Optional[float]:
    """위치를 재는 기준 진입가 = LEG1 밴드의 **가장 불리한 끝**.

    LONG 은 밴드 상단(가장 비싸게 사는 경우), SHORT 은 밴드 하단(가장 싸게 파는 경우).
    ``scenario/geometry._reward_fraction`` 이 보상을 재는 자와 **같은 끝**이고
    ``scenario/structure_location`` 이 위치를 재는 자와도 같다 — 세 판정이 서로 다른 체결가를
    말하면 같은 후보에 대해 서로 다른 트레이드를 이야기하게 된다. 이 함수가 그 정의의 한
    집이다(U13: U12 의 사본을 지우고 여기로 모았다).
    """
    for leg in candidate.legs:
        if leg.role is LegRole.LEG1:
            return leg.band.high if candidate.side is Side.LONG else leg.band.low
    return None


def target_bands(candidate: ScenarioCandidate) -> Tuple[Tuple[float, float], ...]:
    """구조 질의에서 제외할 밴드 = 이 후보 **자기 목표**들.

    자기 목표가 자기 장애물/자기 받침으로 읽히면 목표가 곧 구조인 무기(L2 naked POC 등)가
    자기 논지 때문에 거절된다 — ``levels/query._obstacles`` 의 ``exclude_bands`` 계약 그대로다.
    U12 위치 게이트와 이 관문이 **같은 제외 목록**을 써야 두 판정이 같은 구조를 센다.
    """
    return tuple(
        (target.band.low, target.band.high) for target in candidate.payoff.targets
    )


def _judgment_timeframe(candidate: ScenarioCandidate) -> Optional[Timeframe]:
    """이 시나리오의 판정 지평 = 진입 레그들이 합의한 트리거 TF, 없으면 ``None``.

    ``materializer._build_management_charter`` 가 birth ATR 을 재는 규칙과 **같은 규칙**이다
    (ADD 레그 제외 · 단일 합의 요구). 두 곳이 다른 봉을 고르면 도면의 스탑과 관리의 자가
    서로 다른 시간을 보게 된다.
    """
    labels = {leg.trigger.timeframe for leg in candidate.legs if leg.role is not LegRole.ADD}
    if len(labels) != 1:
        return None
    try:
        return Timeframe(next(iter(labels)))
    except ValueError:
        return None


def _structural_window(timeframe: Timeframe, candles: Sequence) -> Tuple:
    """피벗을 찾는 창 = 레벨북의 **구조 창과 같은 접미사**.

    ``levels/book.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS`` 를 그대로 읽는다 — 책이 "구조"라고
    부르는 지평과 이 관문이 피벗을 찾는 지평이 달라지면, 같은 차트에서 두 층이 서로 다른
    구조를 본다. 표에 없는 TF 는 창 전체(더 넓게)로 둔다(책의 ``_structural_window`` 와
    같은 폴백).
    """
    limit = LEVEL_BOOK_STRUCTURAL_WINDOW_BARS.get(timeframe)
    series = tuple(candles)
    return series if limit is None else series[-limit:]


def _pivot_edge(
    candidate: ScenarioCandidate,
    snapshot: SymbolSnapshot,
    timeframe: Timeframe,
    reference: float,
) -> Optional[float]:
    """진입 뒤 **가장 가까운** 확정 스윙 피벗(LONG=아래 저점 / SHORT=위 고점).

    "가장 가까운"인 이유(실측): 같은 80 건에서 **가장 최근** 피벗은 중앙 2.74 ATR 떨어져
    있고 **가장 가까운** 피벗은 1.73 ATR 이다. 논지를 반증하는 것은 진입 바로 뒤에 있는
    구조이고, 그것이 U12 ``structure_ahead`` 가 돌려주는 "첫 장애물"의 정의이기도 하다 —
    두 계보가 같은 규칙("첫 구조")을 쓰게 만든다.

    피벗 정의·``k`` 는 ``observe/indicators`` 와 ``horizons.PIVOT_K`` 그대로다(여기서 다시
    구현하지 않는다): ``levels/swing`` 도 08 ``manage/payoff`` 트레일도 같은 함수를 쓴다.
    확정 피벗은 오른쪽 ``k`` 봉이 닫힌 뒤에만 나오므로 무-룩어헤드다.
    """
    k = PIVOT_K.get(timeframe)
    if k is None:
        return None
    series = _structural_window(timeframe, snapshot.candles.get(timeframe, ()))
    if len(series) < 2 * k + 1:
        return None
    if candidate.side is Side.LONG:
        prices = [price for _index, price in confirmed_swing_lows(series, k) if price < reference]
        return max(prices) if prices else None
    prices = [price for _index, price in confirmed_swing_highs(series, k) if price > reference]
    return min(prices) if prices else None


def _book_edge(
    candidate: ScenarioCandidate, level_book: LevelBook, reference: float
) -> Tuple[Optional[float], Optional[str]]:
    """받치는 레벨의 **먼 쪽 끝**과 그 레벨 id.

    "받치는 구조 = 반대 방향의 첫 장애물"이라는 U12 의 유도를 그대로 쓴다(``backing`` 을
    구하는 그 호출). LONG 을 받치는 것은 진입 아래의 지지이고, 그것은 *SHORT 로 갈 때의 첫
    장애물*과 정확히 같은 집합이다 — 질의를 하나 더 만들지 않고 방향만 뒤집는다.
    목표 밴드를 제외하는 것도 같은 이유다(자기 목표가 자기 구조로 읽히면 안 된다).
    """
    opposite = "short" if candidate.side is Side.LONG else "long"
    # U12b changed ``structure_ahead`` to exclude a candidate's OWN targets by anchor id / mid
    # containment (``targets=``) instead of raw band overlap (``exclude_bands=``); the backing
    # query mirrors ``structure_location``'s own backing call (``require_held_at_zero=False``).
    targets = tuple(
        TargetStructure(anchor_id=target.anchor_id, reference=target.band.reference)
        for target in candidate.payoff.targets
    )
    backing = structure_ahead(
        level_book,
        side=opposite,
        price=reference,
        targets=targets,
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME,
        require_held_at_zero=False,
    )
    if backing is None:
        return None, None
    edge = backing.level.lo if candidate.side is Side.LONG else backing.level.hi
    return edge, f"level_book:{backing.level.id}"


def resolve_structural_stop(
    candidate: ScenarioCandidate,
    level_book: LevelBook,
    snapshot: SymbolSnapshot,
    *,
    policy: StructuralStopPolicy = DEFAULT_STRUCTURAL_STOP_POLICY,
) -> StructuralStopVerdict:
    """이 후보의 스탑이 구조에 닿아 있는가, 그리고 그 구조가 손 닿는 거리인가.

    순수 함수다(입출력 외 상태 없음). 던지지 않는 이유는 ``assess_structure_location`` 와
    같다: 호출부(04 물질화 경계)가 이미 ``BlueprintCannotMaterialize`` 어휘를 갖고 있고,
    회고 분석은 **거절하지 않고 재기만** 해야 하므로 판정과 집행을 분리해 둔다.

    잴 수 없는 **좌표**(레그 없음·스톱 거리 0)는 통과로 돌려준다 — 그 상태는
    ``validate_scenario_geometry`` 가 이미 거절한 기하 위반이고, 여기서 한 번 더 죽이면 같은
    결함이 두 사유 코드로 갈려 퍼널 진단이 오염된다. 잴 수 없는 **자**(ATR)는 반대로
    거절한다: 좌표는 다른 게이트가 이미 봤지만 자가 없으면 이 관문의 네 판정이 전부
    무음으로 통과하기 때문이다(§3-O② 조용한 폴백 금지).
    """
    if not isinstance(policy, StructuralStopPolicy):
        raise TypeError("policy must be a StructuralStopPolicy")
    weapon_boundary = candidate.invalidation.boundary
    reference = worst_entry_reference(candidate)
    reach_limit = policy.reach_for(candidate.style)
    if reference is None or not math.isfinite(reference) or reference <= 0:
        return StructuralStopVerdict(
            None, float("nan"), weapon_boundary, weapon_boundary,
            None, None, None, None, reach_limit, False,
        )
    stop_distance = abs(weapon_boundary - reference)
    if not math.isfinite(stop_distance) or stop_distance <= 0:
        return StructuralStopVerdict(
            None, reference, weapon_boundary, weapon_boundary,
            None, None, None, None, reach_limit, False,
        )
    if not policy.enforced:
        return StructuralStopVerdict(
            None, reference, weapon_boundary, weapon_boundary,
            None, None, None, None, reach_limit, False,
        )

    timeframe = _judgment_timeframe(candidate)
    atr = (
        None
        if timeframe is None
        else warmed_wilder_atr(snapshot.candles.get(timeframe, ()), ATR_PERIOD)
    )
    if atr is None or not math.isfinite(atr) or atr <= 0:
        return StructuralStopVerdict(
            NO_ATR_CODE, reference, weapon_boundary, weapon_boundary,
            None, None, None, None, reach_limit, False,
        )

    book_edge, book_source = _book_edge(candidate, level_book, reference)
    pivot_edge = _pivot_edge(candidate, snapshot, timeframe, reference)
    # 두 계보 중 **진입에 더 가까운** 쪽이 받치는 구조다(위 §1). LONG 은 진입 아래이므로
    # 더 큰 값이, SHORT 은 진입 위이므로 더 작은 값이 더 가깝다.
    candidates = [
        (edge, source)
        for edge, source in (
            (book_edge, book_source),
            (pivot_edge, f"swing_pivot:{timeframe.value}" if pivot_edge is not None else None),
        )
        if edge is not None
    ]
    if not candidates:
        return StructuralStopVerdict(
            NO_STRUCTURE_CODE, reference, weapon_boundary, weapon_boundary,
            None, None, None, stop_distance / atr, reach_limit, False,
        )
    anchor_edge, anchor_source = (
        max(candidates, key=lambda item: item[0])
        if candidate.side is Side.LONG
        else min(candidates, key=lambda item: item[0])
    )

    buffer = policy.buffer_atr * atr
    floor = policy.noise_floor_atr * atr
    if candidate.side is Side.LONG:
        boundary = min(weapon_boundary, anchor_edge - buffer, reference - floor)
    else:
        boundary = max(weapon_boundary, anchor_edge + buffer, reference + floor)
    reach = abs(reference - boundary)
    # ``boundary <= 0`` 은 산술적으로만 가능한 퇴화(구조가 가격만큼 멀다)이고, 그 경우 reach
    # 는 이미 reference 이상이라 어떤 합리적 K 에서도 아래 부등식이 먼저 잡는다. 명시적으로
    # 함께 닫아 두어 K 가 커졌을 때 ``InvalidationSpec`` 이 ValueError 로 죽는 경로를 없앤다.
    if boundary <= 0 or reach > reach_limit * atr:
        return StructuralStopVerdict(
            BEYOND_REACH_CODE, reference, weapon_boundary, boundary,
            anchor_edge, anchor_source, atr, reach / atr, reach_limit, False,
        )
    return StructuralStopVerdict(
        None, reference, weapon_boundary, boundary,
        anchor_edge, anchor_source, atr, reach / atr, reach_limit,
        boundary != weapon_boundary,
    )


def apply_structural_stop(
    candidate: ScenarioCandidate, verdict: StructuralStopVerdict
) -> ScenarioCandidate:
    """판정이 넓힌 경계를 후보에 싣는다(넓히지 않았으면 **같은 객체**를 돌려준다).

    ``noise_buffer`` 도 함께 다시 쓴다: 이 필드의 소비자는 08
    (``app/manage_execution``)이 ``boundary ± noise_buffer`` 를 "하드 무효화 전에 판정을
    시작하는 가격"으로 읽는 곳 하나뿐이고, 관문이 스탑을 옮긴 뒤에도 옛 완충을 남기면 그
    판정선이 **아무 구조도 가리키지 않는 좌표**가 된다. 새 값은 ``|경계 − 구조선|`` 이라
    판정선이 정확히 **구조선 그 자리**에 선다 — "구조가 깨지면 판정을 시작하고, 완충을
    넘으면 무효"라는 문장이 코드가 된다.
    """
    if verdict.reason is not None:
        raise ValueError("a refused verdict must not be applied")
    if not verdict.widened:
        return candidate
    noise_buffer = (
        abs(verdict.boundary - verdict.anchor_edge)
        if verdict.anchor_edge is not None
        else candidate.invalidation.noise_buffer
    )
    return replace(
        candidate,
        invalidation=replace(
            candidate.invalidation,
            boundary=verdict.boundary,
            noise_buffer=noise_buffer,
        ),
    )


__all__ = [
    "ATR_PERIOD",
    "BEYOND_REACH_CODE",
    "BUFFER_ATR",
    "DEFAULT_REACH_ATR",
    "DEFAULT_STRUCTURAL_STOP_POLICY",
    "NOISE_FLOOR_ATR",
    "NO_ATR_CODE",
    "NO_STRUCTURE_CODE",
    "REACH_ATR_BY_STYLE",
    "STRUCTURAL_STOP_PREFIX",
    "StructuralStopPolicy",
    "StructuralStopVerdict",
    "apply_structural_stop",
    "target_bands",
    "resolve_structural_stop",
    "worst_entry_reference",
]
