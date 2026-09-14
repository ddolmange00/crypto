"""수평 지지/저항 = 확정 스윙 피벗의 가격대 클러스터 (SWING 계보 생산자, DC-3 2026-07-26).

## 왜 (실측 갭)

레벨북은 지금까지 **VPVR 단일 계보**였다 — 구조 판정 전체가 "거래량이 어디에 쌓였나" 하나에만
의존했고, 트레이더가 가장 먼저 보는 구조인 **"여러 번 되돌려진 수평선"**은 책에 없었다.
``LevelKind.SWING``(levels/models.py)·``LevelEvidence.touch_count/age_bars/prominence_atr`` 슬롯과
무-룩어헤드 확정 피벗 함수(``observe/indicators.confirmed_swing_highs/lows``)는 **이미 전부 있었고
생산자만 없었다**. 이 모듈이 그 생산자다.

## 이 계보가 재사용하는 것 (신설 상수·신설 술어 0개)

* **피벗 정의** = ``observe/indicators`` 의 확정 피벗(양쪽 ``k`` 봉보다 strict, 오른쪽 ``k`` 봉이
  닫힌 뒤에만 확정 = 무-룩어헤드). 여기서 다시 구현하지 않는다 — 08 트레일/ADD/conviction 이 쓰는
  것과 **같은 함수, 같은 ``k``**(``LevelConfig.swing_pivot_k`` = 기존 소비자 기본값 2와 동일)라야
  트레일이 앵커로 삼는 피벗을 책이 부정하는 상태가 생기지 않는다.
* **"두 구조"의 분리 거리** = ``profile.structure_separation_distance`` (C5' 왕복 수수료 SSOT).
  수수료보다 가까운 두 피벗은 **같은 수평선의 두 번의 터치**다 — 그 사이 되돌림은 정보가 아니라
  비용이므로 두 개의 레벨로 발행하면 앵커가 노이즈에 붙는다.
* **판정 불가 윈도** = ``profile.structure_abstained``. 윈도 range 가 왕복 수수료 이하이면 SWING 도
  발행하지 않는다(VPVR 과 **같은 술어로 함께 침묵** — LV-1 계약이 계보별로 갈리면 "구조 없음"과
  "판정 못 함"의 구분이 무너진다).
* **구조 지평 하한** = ``query.STRUCTURAL_MIN_TIMEFRAME``. 아래 §타임프레임 참조.

## 클러스터링 규칙 (평균-연결 응집, 수수료 임계)

각 피벗을 단독 클러스터로 시작해, 인접한 두 클러스터 중 **아래 두 조건을 모두 만족하는 쌍 가운데
대표가(=멤버 가격 산술평균) 간격이 가장 작은 쌍**을 병합하고, 그런 쌍이 없을 때까지 반복한다.

  (1) 대표가 간격 <= 분리 거리 — "두 대표가는 같은 가격이다"
  (2) 병합 후 **스팬**(멤버 최고가 − 최저가) <= 분리 거리 — "합쳐도 여전히 하나의 구조다"

결정론적이며(간격 동률은 낮은 인덱스 우선) 종료가 보장된다(매 회 클러스터 수가 1 줄어든다).

*단일-연결(인접 피벗 간격만 보고 잇기)을 쓰지 않는 이유*: 0.9×분리거리 간격의 피벗이 줄줄이 있으면
체인이 무한히 길어져 "윈도 전체가 하나의 레벨"이 된다.
*조건 (2)가 필요한 이유(grok S2, 2026-07-26)*: 평균-연결만으로는 대표가가 가까워도 **스팬이 분리
거리를 넘길 수 있다**(아래 예시에서 120 > 118 재현). 그 스팬이 곧 레벨의 밴드·``uncertainty`` 가
되므로, 캡 없이는 수수료보다 두꺼운 지대가 하나의 "레벨"로 발행돼 터치 판정과 스톱이 함께 헐거워진다.

**최종 불변식 (정확히 이것만 참이다 — 초판의 과대 주장 정정)**
  ⓐ 발행된 모든 SWING 밴드 폭 <= 분리 거리 (따라서 ``uncertainty <= 분리거리/2``). **무조건.**
  ⓑ 인접한 두 레벨은 *대표가 간격 > 분리 거리* **이거나** *합집합 폭 > 분리 거리* 다.
     따라서 **얇은 레벨 둘이 수수료 안쪽에 함께 실릴 수는 없다**(둘 다 얇으면 합집합 ≈ 간격 이므로
     조건 (1)(2)를 모두 통과해 병합됐을 것이다). 두꺼운 레벨과 얇은 레벨은 간격이 분리 거리 안쪽일
     수 있다 — 이것은 캡(ⓐ)을 위해 의식적으로 내준 것이며, 그 경우 두 밴드의 합집합은 항상 수수료
     보다 넓다(= 서로 다른 두 구조라는 근거가 남아 있다).

## 산술 예시 (base 118,000 · 분리거리 = 0.0010 × 118,000 = 118.0)

(**클러스터 수 != 발행 수**: 서로 다른 봉 2개 미만인 클러스터는 발행되지 않는다 — F6.)

    피벗 118,000 / 118,050 / 118,300  (세 봉 모두 다른 봉)
      단독 대표가 간격 = 50(<=118) · 250(>118) -> 가장 가까운 50, 스팬 50 <= 118 -> 병합
      -> {118,000 · 118,050} 대표가 118,025 (touch_count 2, 밴드 [118,000 , 118,050])
      -> 남은 간격 118,300 - 118,025 = 275 > 118 -> 종료.
      -> 클러스터 2 · **발행 1**(118,300 은 단일 봉이라 선이 아니다).

    피벗 118,000 / 118,100 / 118,200 (체인 시도, 각 간격 100 <= 118)
      동률 -> 낮은 인덱스, 스팬 100 <= 118 -> 병합 -> {118,000 · 118,100} 대표가 118,050
      -> 118,200 - 118,050 = 150 > 118 -> 종료. 클러스터 2 · **발행 1**(체인 안 됨).

    피벗 118,000 / 118,060 / 118,120 (스팬 캡이 실제로 물리는 경우)
      동률 60 -> 낮은 인덱스 병합 -> {118,000 · 118,060} 대표가 118,030 · 스팬 60
      -> 다음 쌍: 간격 118,120 - 118,030 = 90 <= 118 이지만
         병합 스팬 = 118,120 - 118,000 = **120 > 118** -> (2) 위반 -> 병합 거부. 종료.
      -> 클러스터 2 · **발행 1**(밴드 60). 캡이 없었다면 폭 120 짜리 단일 "레벨"이 됐다 —
         캡의 효과는 발행 개수가 아니라 **발행된 밴드 폭 60 <= 118** 로 확인한다.

## 무엇이 "수평선"인가 — 서로 다른 봉 2개는 정의이지 다이얼이 아니다

**서로 다른 봉이 2개 미만인 클러스터는 발행하지 않는다.** 이것은 임계값 튜닝이 아니라 생산하는
객체의 정의다:
수평선을 그리려면 점이 두 개 필요하고(두 점이 직선을 정한다), 터치 1회는 "레벨"이 아니라 "스윙
포인트"다. 그 단일 포인트를 원하는 소비자는 이미 전용 레인을 갖고 있다 —
``manage/payoff._latest_swing_anchor`` 가 트레일 앵커로 **가장 최근 확정 피벗 하나**를 직접 읽는다.
그러므로 단일 터치를 책에 실으면 그 레인을 중복하면서 소비 표면만 오염시킨다. 그래서 config 다이얼로
노출하지 않았다 — 정의를 튜닝 대상으로 만들면 "터치 1.5회짜리 레벨" 같은 상태를 초대한다.

라이브 공개데이터 실측(2026-07-26, BTCUSDT/ETHUSDT × H1 264봉·H4 55봉)이 이 판정의 크기를 보여준다:
전 클러스터를 발행하면 H1 한 윈도에 **30~40 레벨**(대부분 단일 터치)이 실려, kind 를 안 거르는 무기
표면과 목표 선택 후보가 촘촘한 선으로 뒤덮인다. 터치 2회 이상만 남기면 BTC H1 30 -> 13 · ETH H1
40 -> 18 · H4 13 -> 2 로, "여러 번 되돌려진 가격"이라는 원래 뜻에 맞는 밀도가 된다.

## 증거(evidence) 정의

* ``touch_count`` = 클러스터가 덮은 **서로 다른 봉의 수**(피벗 수가 아니다 — F6). 스윙 고점과 저점이
  같은 가격대에 섞이는 것은 **정상**이며 강한 신호다(저항이었다가 지지가 된 가격 = 극성 전환).
  그래서 고·저를 한 축에서 함께 클러스터링한다. 단 한 봉이 고·저 피벗을 동시에 만족해도 그 봉은
  **1 로 센다**(같은 순간의 같은 사건이 두 점이 될 수는 없다).
* ``age_bars`` = 윈도 최신 봉에서 **가장 최근 터치 봉까지의 봉 수**. 0 은 불가능하다(확정 피벗은
  오른쪽 ``k`` 봉이 필요하므로 최소 ``k``).
* ``prominence_atr`` = 클러스터에서 **가장 강했던 터치의 국소 돌출폭 / ATR**. 국소 돌출폭은 피벗을
  중심으로 한 ``2k+1`` 봉 창 안에서 (고점 피벗) ``pivot_high − min(low)`` / (저점 피벗)
  ``max(high) − pivot_low`` — 창 폭을 고정한 표준 windowed-prominence 프록시(``scipy.signal.
  peak_prominences(wlen=...)`` 와 같은 형태)다. ATR 이 없으면(봉 부족) **None** — 0.0 으로 채우지
  않는다(0.0 은 "돌출이 전혀 없었다"는 실제 판독이다).

``base_strength`` = ``touch_count / (touch_count + 1)`` — 라플라스형 축소(pseudo-count 1). 발행 하한인
2회는 0.667, 3회 0.75, 6회 0.857 … 로 포화하며 1 에 닿지 않는다. "터치가 많을수록 강한 레벨"이라는
유일하게 셀 수 있는 사실만 쓰고, 소표본을 확신으로 만들지 않는다(프로젝트 shrinkage 도리와 동형).
``age_bars`` 를 강도에 접지 않는다 — "오래된 레벨은 약하다"와 "오래 살아남은 레벨은 강하다"가 둘 다
문헌에 있어 어느 부호가 맞는지 **모른다**. 그러니 증거로만 발행하고 접는 것은 학습에 맡긴다.

## 타임프레임 — H1 하한 (보수적 기본값)

``STRUCTURAL_MIN_TIMEFRAME`` 이상 윈도만 SWING 을 발행한다.

**근거는 소비 표면의 비대칭 하나다.** VPVR 저TF 노드에는 마이크로 봉이 심판자인 정당한 소비자가
있다(``manage/barrier_facts`` — M3 봉과 M3 ATR 로 돌파/거절을 판정하므로 레벨의 지평도 M3 여야
자·피심판자 스케일이 맞는다). 수평 피벗선에는 그런 소비자가 없고, 대신 **kind 를 안 거르는** 무기
blueprint/detector 가 ``level_book.supports/resistances`` 를 직접 순회하며 곧바로 읽는다(20여 곳).
즉 저TF SWING 은 필터 없는 표면으로 곧장 들어가고, 그것을 걸러줄 심판 레인이 없다.

**``levels/query.py`` 의 그리드 유도를 근거로 인용하지 않는다(F5 정정, 2026-07-26 퀀트 렌즈).** 그
유도는 "240-bin 히스토그램이 해상할 수 있는 최소 구조 폭"에 대한 것이고 이 계보는 히스토그램을 쓰지
않는다 — 게다가 그 논리를 그대로 적용하면 SWING 의 분리 거리(왕복 수수료 0.100%)는 비용 노이즈
바닥(0.303%)보다 작아 **모든 타임프레임이 실격**된다. 즉 그 축은 여기서 TF 판별자가 아니다.

그러므로 이 하한은 **측정 전의 보수적 기본값**이다(fail-closed). 넓히는 것은 한 줄이고 되돌리기도
쉬우므로, 페이퍼 표본이 저TF 수평선의 가치를 보이면 그때 근거를 갖고 넓힌다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

from auto_trade.structure.config import LevelConfig
from auto_trade.structure.profile import structure_abstained, structure_separation_distance
from auto_trade.market_data.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    wilder_atr,
)
from auto_trade.market_data.models import CandleBar, validate_closed_candles

#: 수평선의 정의 = **서로 다른 봉** 두 개. 다이얼이 아니다 — 모듈 docstring §"무엇이 수평선인가".
#: 봉 단위인 이유(F6, 2026-07-26 퀀트 렌즈): outside bar 하나가 고점 피벗과 저점 피벗을 **동시에**
#: 만족할 수 있고, 그 봉이 얇으면 두 피벗이 같은 클러스터에 들어가 "터치 2회"로 읽힌다 — 한 봉이
#: 두 점이 되는 것은 두 점이 아니다(같은 순간의 같은 사건). 그래서 세는 것은 피벗 수가 아니라
#: 그 피벗을 만든 **봉의 수**다.
_MIN_TOUCHES_FOR_A_LINE = 2

#: 수평선이 **뚫렸다**고 판정하기까지 필요한 연속 종가 이탈 봉 수 (U12b). 상세 근거는
#: ``_held_facts`` 안의 주석. # unverified initial
_BREAK_ACCEPTANCE_BARS = 2


def _aware_time(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class SwingTouch:
    """One confirmed pivot: a bar at which price turned away from a horizontal price."""

    bar_index: int
    price: float
    is_high: bool
    #: Close of the pivot bar itself — when the touch HAPPENED.
    touched_at: datetime
    #: Close of the bar that made the pivot confirmable (``bar_index + k``) — when the touch became
    #: KNOWABLE. Publishing both keeps the level honest about its own lookahead boundary.
    confirmed_at: datetime


@dataclass(frozen=True)
class SwingLevelFacts:
    """One horizontal level: the touch cluster's coordinates and its countable evidence."""

    price: float
    low: float
    high: float
    touch_count: int
    age_bars: int
    prominence_atr: Optional[float]
    base_strength: float
    newest_touch_at: datetime
    newest_confirmed_at: datetime
    #: 터치 봉 중 **레벨 밖으로 되돌아 마감한** 봉의 수 (U12, 2026-09-13). "여러 번 되돌려진
    #: 가격"이라는 이 계보의 정의에서 ``touch_count`` 는 *닿은 횟수*이고 이 값은 *튕겨 나간
    #: 횟수*다. 봉 단위로 세는 이유는 ``touch_count`` 와 같다(F6: 한 봉이 두 점이 될 수 없다).
    #: ``0 <= rejection_count <= touch_count`` 가 불변식이다.
    rejection_count: int = 0
    #: **극성 — 이 선이 바닥인가 천장인가** (U12b, 2026-09-14 · astra S1 accepted).
    #:
    #: ``"up"`` = 마지막 되돌림이 **위로** 났다(저점 피벗 봉이 밴드 위로 마감) = 바닥이 버텼다.
    #: ``"down"`` = 천장이 버텼다. ``None`` = 되돌림이 한 번도 확인되지 않았다.
    #:
    #: 왜 필요한가: 종전 게이트는 레벨이 지지인지 저항인지를 **마크 기준 role**(``levels/book``
    #: 이 ``price < mark`` 로 가른 값)으로 판정했다. 그래서 **같은 확정봉·같은 밴드에서 마크만
    #: 한 틱 내려가면**(99.52 → 99.50) 밴드 [99.50, 99.51] 이 SUPPORT → RESISTANCE 로 재분류되고
    #: SOL 숏이 ``held_counter_structure`` → 통과로 뒤집혔다(astra 재현). 바닥인지 천장인지는
    #: **가격이 어느 쪽으로 튕겼는가**라는 과거 사실이지 지금 마크의 위치가 아니다.
    held_direction: Optional[str] = None
    #: 마지막 되돌림이 **확인된 봉의 종가 시각**. ``None`` = 되돌림 없음.
    held_at: Optional[datetime] = None
    #: 마지막 되돌림 **이후** 그 방향을 깨고 마감한 확정봉이 없는가.
    #: 바닥(``"up"``)이면 "밴드 아래로 마감한 봉 없음", 천장이면 "밴드 위로 마감한 봉 없음".
    #: ``False`` = 그 선은 이미 뚫렸다 — 여전히 좌표이긴 하지만 **"버틴 자리"는 아니다**.
    #: 되돌림이 없으면(``held_direction is None``) 이 값은 ``False`` 다(주장할 사실이 없다).
    held_intact: bool = False

    def __post_init__(self) -> None:
        if not self.low <= self.price <= self.high:
            raise ValueError("swing level must satisfy low <= price <= high")
        if self.touch_count < _MIN_TOUCHES_FOR_A_LINE:
            raise ValueError("a swing level needs at least two touches to be a line")
        if self.age_bars < 0:
            raise ValueError("age_bars must be non-negative")
        if self.newest_confirmed_at < self.newest_touch_at:
            raise ValueError("confirmation cannot precede the touch")
        if not 0 <= self.rejection_count <= self.touch_count:
            raise ValueError("rejection_count must be within [0, touch_count]")
        if self.held_direction not in (None, "up", "down"):
            raise ValueError("held_direction must be 'up', 'down' or None")
        if (self.held_direction is None) != (self.held_at is None):
            raise ValueError("held direction and clock must be present together")
        if self.held_direction is None and self.held_intact:
            raise ValueError("held_intact cannot be true without a rejection")
        if self.held_at is not None:
            _aware_time(self.held_at, "held_at")
            if self.held_at > self.newest_confirmed_at:
                raise ValueError("held_at cannot postdate the newest confirmation")


def _touch(series: Sequence[CandleBar], bar_index: int, price: float, is_high: bool, k: int) -> SwingTouch:
    return SwingTouch(
        bar_index=bar_index,
        price=price,
        is_high=is_high,
        touched_at=series[bar_index].close_time,
        # Safe by the confirmed-pivot contract: ``confirmed_swing_*`` only returns indices with
        # ``bar_index <= len - 1 - k``, so the confirming bar exists inside the closed window.
        confirmed_at=series[bar_index + k].close_time,
    )


def _local_prominence(series: Sequence[CandleBar], touch: SwingTouch, k: int) -> float:
    low_bound = max(0, touch.bar_index - k)
    high_bound = min(len(series), touch.bar_index + k + 1)
    window = series[low_bound:high_bound]
    if touch.is_high:
        return touch.price - min(bar.low for bar in window)
    return max(bar.high for bar in window) - touch.price


def _cluster_price(cluster: Sequence[SwingTouch]) -> float:
    return sum(touch.price for touch in cluster) / len(cluster)


def _held_facts(
    series: Sequence[CandleBar],
    cluster: Sequence[SwingTouch],
    level_low: float,
    level_high: float,
) -> Tuple[int, Optional[str], Optional[datetime], bool]:
    """``(rejection_count, held_direction, held_at, held_intact)`` — 이 선이 **버텼는가**.

    세 가지를 한 번에 읽는다(같은 순회에서 나오므로 분리하면 그것이 이원화다):

    1. **되돌림 수** — 레벨 밖으로 되돌아 **마감한** 터치 봉의 수(봉 단위, ``touch_count`` 와
       같은 규칙). 저점 피벗은 종가가 밴드 **위**, 고점 피벗은 종가가 밴드 **아래**여야 한다.
       밴드 **안**에서 마감한 터치는 어느 쪽도 아니므로 세지 않는다(없는 증거로 게이트를
       만들지 않는다, 0-A).
    2. **마지막 되돌림의 방향과 시각** — 가장 늦은 터치 봉의 되돌림. 이것이 "바닥이냐 천장이냐"의
       **유일한 권위**다(U12b). 마크 기준 role 은 표시용이며 판정에 쓰지 않는다.
    3. **그 뒤로 뚫렸는가** — 마지막 되돌림 봉 **이후**의 확정봉 중 그 방향을 깨고 **마감한**
       봉이 하나라도 있으면 ``held_intact = False``. 바닥은 ``close < level_low``, 천장은
       ``close > level_high`` 가 깬 것이다. 꼬리로만 관통한 것은 깬 것이 아니다 — 이 계보 전체가
       **종가**로 판정한다(터치도 되돌림도 종가 기준).

    종가만 읽고 인덱스가 창을 벗어나지 않으므로 확정봉 창 안에서 무-룩어헤드다.

    **이 값이 얼마나 강한 증거인지 정직하게**: 단일 극성 클러스터에서 ``level_high`` 는 그 중 한
    봉의 자기 저가라, 그 봉에 대한 ``close > level_high`` 는 사실상 ``close > 자기 저가``다.
    따라서 ``rejection_count >= 1`` 은 거의 항상 참이고 실제로 거르는 것은 "극단에 마감한 봉"
    하나뿐이다. **U12b 가 게이트에서 쓰는 것은 그 카운트가 아니라 3번(뚫렸는가)**이며, 그쪽은
    창 전체의 종가를 보므로 구조상 자명하지 않다.
    """
    rejected: dict[int, bool] = {}
    for touch in cluster:
        close = series[touch.bar_index].close
        if touch.is_high:
            if close < level_low:
                rejected[touch.bar_index] = False  # 천장이 버텼다 = 아래로 튕김
        elif close > level_high:
            rejected.setdefault(touch.bar_index, True)  # 바닥이 버텼다 = 위로 튕김
    if not rejected:
        return 0, None, None, False
    last_index = max(rejected)
    is_up = rejected[last_index]
    direction = "up" if is_up else "down"
    held_at = series[last_index].close_time
    # **뚫림 = 수용(acceptance)이지 한 번의 이탈이 아니다.** 종가 한 개가 밴드 밖이면 그것은
    # 스윕이고, 연속 ``_BREAK_ACCEPTANCE_BARS`` 개가 밖이면 그것이 뚫린 것이다.
    #
    # 왜 이 정의인가: 대표님이 지목한 셋업 자체가 "여러 번 리테스트 → **플러시** → 반등"이다.
    # 한 봉의 이탈로 선을 죽이면 그 셋업이 구조상 성립할 수 없다. 레포 안 선례도 같은 방향이다 —
    # ``B_breakout_day`` 는 돌파를 종가 하나가 아니라 **수용된 리테스트**로 판정한다.
    # 2 는 "연속"의 최소값이다(``# unverified initial``): 1 은 스윕과 구분이 없고, 3 이상은
    # 이미 두 봉 동안 밖에서 거래된 선을 여전히 "버텼다"고 부르게 된다.
    run = 0
    intact = True
    for bar in series[last_index + 1 :]:
        through = (bar.close < level_low) if is_up else (bar.close > level_high)
        run = run + 1 if through else 0
        if run >= _BREAK_ACCEPTANCE_BARS:
            intact = False
            break
    return len(rejected), direction, held_at, intact


def _cluster_price(cluster: Sequence[SwingTouch]) -> float:
    return sum(touch.price for touch in cluster) / len(cluster)


def _rejection_bars(
    series: Sequence[CandleBar],
    cluster: Sequence[SwingTouch],
    level_low: float,
    level_high: float,
) -> int:
    """레벨 밖으로 되돌아 **마감한** 터치 봉의 수 (봉 단위 — ``touch_count`` 와 같은 규칙).

    판정은 그 터치가 어느 쪽 피벗이었는지로 갈린다: 저점 피벗은 봉 종가가 밴드 **위**
    (``close > level_high``)여야 "지지가 버텼다"이고, 고점 피벗은 종가가 밴드 **아래**
    (``close < level_low``)여야 "저항이 버텼다"이다. 밴드 **안**에서 마감한 터치는 어느 쪽도
    아니므로 세지 않는다 — 되돌림이 아직 확인되지 않은 상태이고, 여기서 그것을 되돌림으로
    세면 게이트가 없는 증거를 근거로 삼게 된다(0-A).

    한 봉이 고·저 피벗을 동시에 만족하면(outside bar) 그 봉은 **한 번만** 센다: 같은 순간의
    같은 사건이 두 번 되돌려질 수는 없다(F6 과 같은 이유). 종가만 읽으므로 확정봉 창 안에서
    무-룩어헤드다.

    **이 값이 얼마나 약한 증거인지 정직하게(quant REFUTE F4, 2026-09-13 accepted)**: 단일
    극성 클러스터(저점 피벗만 모인 지지선)에서 ``level_high`` 는 **그 중 한 봉의 자기 저가**다.
    그 봉에 대한 판정 ``close > level_high`` 는 사실상 ``close > 자기 저가``라 자기 저가에
    정확히 마감한 봉이 아니면 항상 참이다. 즉 ``rejection_count >= 1`` 은 발행된 거의 모든
    지지선에서 성립하고, 이 값이 실제로 거르는 것은 **극단에 마감한 봉**이라는 퇴화 경우
    하나뿐이다(회고 실측도 같은 말을 한다: ``rej>=2`` 82 건 vs ``rej>=1`` 83 건).
    그러므로 이 숫자는 "여러 번 되돌려졌다"의 **강한 증거가 아니다** — 클러스터 안에서 자기
    피벗이 아닌 가격까지 되돌린 터치의 수를 세려면 별도의 술어가 필요하고, 그 설계는 측정
    근거가 생긴 뒤의 일이다(없는 증거를 지금 지어내지 않는다, 0-A).
    """
    rejected = set()
    for touch in cluster:
        close = series[touch.bar_index].close
        if touch.is_high:
            if close < level_low:
                rejected.add(touch.bar_index)
        elif close > level_high:
            rejected.add(touch.bar_index)
    return len(rejected)


def _merged_span(left: Sequence[SwingTouch], right: Sequence[SwingTouch]) -> float:
    prices = [touch.price for touch in left] + [touch.price for touch in right]
    return max(prices) - min(prices)


def _cluster(touches: Sequence[SwingTouch], separation: float) -> List[List[SwingTouch]]:
    """Average-linkage agglomeration under the fee separation threshold (see module docstring).

    TWO conditions, both bounded by the same fee distance (grok S2, 2026-07-26): the representative
    gap must be within it (they are the same price) AND the merged **span** must stay within it (the
    published zone is still one structure). Average linkage alone satisfied only the first — a chain
    of near-threshold touches produced a 120-wide zone under a 118 separation, and that zone becomes
    the level's band, its ``uncertainty``, and therefore a looser stop/touch test. Capping the
    diameter keeps ``uncertainty <= separation / 2`` by construction.
    """
    clusters: List[List[SwingTouch]] = [
        [touch] for touch in sorted(touches, key=lambda item: (item.price, item.bar_index))
    ]
    while len(clusters) > 1:
        best_index: Optional[int] = None
        best_gap = math.inf
        for index in range(len(clusters) - 1):
            gap = _cluster_price(clusters[index + 1]) - _cluster_price(clusters[index])
            if gap > separation or gap >= best_gap:
                continue
            if _merged_span(clusters[index], clusters[index + 1]) > separation:
                continue
            best_index, best_gap = index, gap
        if best_index is None:
            break
        # Merging preserves the price ordering of the list because clusters are contiguous
        # segments of the price-sorted touch list and only adjacent segments ever merge — the
        # order invariant rests on that partition, NOT on mean arithmetic (a float mean can land
        # 1 ULP outside its members' bounds; see the drift clamp in ``build_swing_levels``).
        clusters[best_index : best_index + 2] = [
            clusters[best_index] + clusters[best_index + 1]
        ]
    return clusters


#: 확정봉 창의 피벗 사실 메모 크기 (U12b, astra F accepted).
#:
#: **캐시할 수 있는 이유가 곧 캐시해야 하는 이유다**: 이 함수의 산출은 *확정봉·정책*만의 함수이고
#: **현재 마크를 전혀 읽지 않는다**. 마크 기반 역할 분류(지지/저항)는 ``levels/book`` 이 뒤에서
#: 따로 하므로, 같은 확정봉 창을 다시 보는 호출은 **산술만** 반복하고 있었다. 실측(astra):
#: near 창 20개 생산 중앙값 약 2.54ms · 5심볼 전체 책 13.22ms, 그리고 같은 생산자가 **관리 레인의
#: 포지션마다** 다시 불린다(``app/manage_execution`` 의 ``_level_book(snapshot)``). 캐시를 여기
#: 두면 그 레인은 **배선 한 줄 없이** 적중한다 — 04 도 08 도 같은 확정봉 창을 넘기기 때문이다.
#:
#: 크기 근거는 ``levels/profile._HISTOGRAM_CACHE_SIZE`` 와 같은 계산이다: 한 틱의 작업 집합은
#: 심볼당 (구조 TF 6 + 근거리 TF 4) = 10 이므로 6심볼이면 60, 관리 레인의 포지션별 재호출까지
#: 더해도 그 두 배 남짓이다. 256 은 **직전 틱의 창까지 살아 있어 적중하고** 그 이상은 붙들지
#: 않는다(무한 캐시는 창이 미끄러질 때마다 죽은 창을 영구 보관한다).
_SWING_CACHE_SIZE = 256


@lru_cache(maxsize=_SWING_CACHE_SIZE)
def _swing_levels_cached(
    series: Tuple[CandleBar, ...],
    timeframe: str,
    watermark: datetime,
    config: LevelConfig,
) -> Tuple[SwingLevelFacts, ...]:
    """``build_swing_levels`` 의 순수 몸통 — 인자 밖의 어떤 상태도 읽지 않는다.

    계약 검사는 하나도 건너뛰지 않는다: 호출자가 ``validate_closed_candles`` 를 이 호출
    **앞에서** 매번 돌린다(적중해도 미확정 봉은 여전히 거절된다). 메모가 줄이는 것은 산술뿐이고
    결과는 정의상 byte-identical 이다. 리스트를 넘기면 조용히 통과하는 대신 ``TypeError`` 로
    크게 실패한다(해시 불가) — 새 호출자는 그 자리에서 드러난다.
    """
    return _build_swing_levels(series, timeframe=timeframe, watermark=watermark, config=config)


def build_swing_levels(
    candles: Sequence[CandleBar],
    *,
    timeframe: str,
    watermark: datetime,
    config: LevelConfig,
) -> Tuple[SwingLevelFacts, ...]:
    """Horizontal levels of one closed-bar window. Empty tuple = this window resolves none.

    Abstains (empty) when the window is shorter than ``minimum_candles``, when its range fits inside
    one round trip (``structure_abstained`` — same predicate as the VPVR lineage), when no pivot is
    confirmed yet, or when no price gathered the two touches a line needs. Never raises on "no
    structure"; it raises only on a broken input contract
    (unclosed candles, blank timeframe) because that is a caller bug, not a market state.
    """
    series = tuple(candles)
    if not timeframe.strip():
        raise ValueError("timeframe must be non-empty")
    if len(series) < config.minimum_candles:
        return ()
    # 계약 검사는 **캐시 앞**에서 매번 돈다 — 적중해도 미확정 봉은 거절된다.
    validate_closed_candles(series, watermark=watermark)
    return _swing_levels_cached(series, timeframe, watermark, config)


def _build_swing_levels(
    series: Tuple[CandleBar, ...],
    *,
    timeframe: str,
    watermark: datetime,
    config: LevelConfig,
) -> Tuple[SwingLevelFacts, ...]:

    price_min = min(bar.low for bar in series)
    price_max = max(bar.high for bar in series)
    if structure_abstained(price_min, price_max, config):
        return ()
    separation = structure_separation_distance(price_min, price_max, config)
    if not math.isfinite(separation) or separation <= 0:
        return ()

    k = config.swing_pivot_k
    touches = [
        _touch(series, index, price, True, k)
        for index, price in confirmed_swing_highs(series, k)
    ] + [
        _touch(series, index, price, False, k)
        for index, price in confirmed_swing_lows(series, k)
    ]
    if not touches:
        return ()

    atr = wilder_atr(series, config.swing_atr_period)
    newest_bar = len(series) - 1
    facts: List[SwingLevelFacts] = []
    for cluster in _cluster(touches, separation):
        # F6: 터치 수가 아니라 **서로 다른 봉의 수**가 선의 조건이다(위 상수 주석 참조).
        touched_bars = {touch.bar_index for touch in cluster}
        if len(touched_bars) < _MIN_TOUCHES_FOR_A_LINE:
            continue
        prices = [touch.price for touch in cluster]
        level_low = min(prices)
        level_high = max(prices)
        # The float mean of n equal touches can land 1 ULP outside [min, max] in either direction
        # (sum([p] * 6) / 6 < p and sum([p] * 3) / 3 > p both occur at real prices), which would
        # fail the facts contract on an ordinary market state — equal-price double tops are common
        # on the tick grid. Clamp only that numeric drift: summation error is bounded by
        # ~(n - 1) * eps * price, so an excursion past the relative tolerance is a logic bug and
        # must still reach the contract check unclamped (the clamp must not become a silent snap).
        mean = _cluster_price(cluster)
        clamped = min(max(mean, level_low), level_high)
        representative = clamped if abs(mean - clamped) <= 1e-9 * level_high else mean
        newest_touch = max(cluster, key=lambda item: (item.bar_index, item.price))
        prominence = max(_local_prominence(series, touch, k) for touch in cluster)
        held = _held_facts(series, cluster, level_low, level_high)
        facts.append(
            SwingLevelFacts(
                price=representative,
                low=level_low,
                high=level_high,
                touch_count=len(touched_bars),
                age_bars=newest_bar - newest_touch.bar_index,
                prominence_atr=(prominence / atr) if atr is not None else None,
                base_strength=len(touched_bars) / (len(touched_bars) + 1),
                newest_touch_at=newest_touch.touched_at,
                newest_confirmed_at=newest_touch.confirmed_at,
                rejection_count=held[0],
                held_direction=held[1],
                held_at=held[2],
                held_intact=held[3],
            )
        )
    return tuple(facts)


__all__ = ["SwingLevelFacts", "SwingTouch", "build_swing_levels"]
