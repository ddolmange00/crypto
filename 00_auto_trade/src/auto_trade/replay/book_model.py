"""모델 북 — 리플레이 창에 존재하지 않는 호가를 **명시된 가정**으로 세우는 자리 (R1-6).

이 모듈이 만드는 top-of-book/depth 는 **측정된 사실이 아니다**. 아카이브는 이 창의 호가를
싣지 않는다(bookTicker 일 파티션 = 2024-03-31 이후 미발행 · bookDepth = ±% 누적 버킷이라 호가
레벨·``lastUpdateId`` 복원 불가 — lead 판정 2026-08-01 "합성 금지"). 그래서 두 선택지뿐이다:

1. 서빙하지 않는다 → 진입 레인이 book 을 **하드 요구**하므로(app/entry_execution.py:706,712)
   최근 창 리플레이는 구조적으로 체결 0 이다(R1-5 실측: entry_fills 0).
2. **모델 체결** — 북을 "이렇게 생겼다고 가정한다"고 선언하고, 그 가정을 성적표가 인용한다.

lead 판정은 2번이고(11_replay/plan.md "게이트 진행" ⑤ — *진입 집행 = 모델 체결 + fidelity 등급
명시(MODELED)*), 이 모듈은 그 가정의 **유일한** 자리다. 규율 셋:

* **측정인 척 금지** — 등급은 항상 ``MODELED`` 이고, 파라미터 전량이
  :meth:`ModeledBook.parameters` 로 노출되어 ``ReplayReport.fidelity`` 에 실린다. 성적표만 보고도
  "이 체결가가 어떤 가정 위에서 나왔는지" 재구성할 수 있어야 한다.
* **앵커는 데이터** — 가격 중심은 지어내지 않는다: 그 순간까지 **확정된 마지막 1m 봉의 종가**
  (아카이브 klines = 실거래 체결가)를 그대로 쓴다. 모델이 더하는 것은 그 위의 스프레드·깊이
  **형상**뿐이다.
* **보수 편향** — 모르는 값은 우리에게 불리한 쪽으로 잡는다(비용 과대추정은 성적을 낮추지만
  과소추정은 없는 알파를 만든다).

**실측 앵커 (2026-08-02, mainnet 공개 GET — 무인증·읽기 전용)**

``/fapi/v1/ticker/bookTicker?symbol=BTCUSDT`` → bid 63029.60 / ask 63029.70 (스프레드 0.1 USDT
= **0.0159 bp**, 틱 1개), 터치 명목가 bid 550,942 / ask 393,873 USDT.
``/fapi/v1/depth?symbol=BTCUSDT&limit=20`` → mid 63049.55, 20레벨 누적 명목가 ask 725,449 /
bid 1,138,590 USDT 가 **±0.36 bp** 안에 몰려 있음.

기본 파라미터는 그 실측 대비 **일부러 나쁘게** 잡았다(전부 이 모듈의 상수, 근거는 각 상수 옆):

| 파라미터            | 기본값  | 실측 대비                                    |
|---------------------|---------|----------------------------------------------|
| ``spread_bps``      | 1.0     | 실측 0.0159 bp 의 약 63배(넓게)              |
| ``level_step_bps``  | 1.0     | 실측 레벨 간격(≈0.016 bp)의 약 63배(성기게)  |
| ``level_count``     | 10      | 10레벨 = 터치에서 10 bp 까지만 유동성 인정   |
| ``level_notional_quote`` | 50,000 | 레벨당 5만 = 편측 총 50만(실측 72만~114만 하회) |

즉 모델 북은 실측보다 **넓고 성기고 얇다** — 같은 주문이 실제보다 더 나쁜 평단에 체결되고
capacity 도 더 빨리 마른다. 반대 방향(낙관)으로는 설계상 갈 수 없다.

**과거 창에 대한 정직한 한계**: 이 파라미터는 2026-08-02 의 BTCUSDT 를 보고 잡은 상수다.
2019년의 얇은 시장이나 변동성 급등 구간의 실제 호가는 이보다 훨씬 나빴을 수 있다 — 모델 북은
그 시점 유동성을 **재현하지 않는다**. 그래서 이 창의 체결은 등급이 ``MODELED`` 이고, 성적표는
그 등급과 파라미터를 함께 싣는다(숨김 금지). 창별 유동성 재현은 bookDepth 기반 capacity 신계약의
몫이며 이 슬라이스의 범위가 아니다.

이 모듈은 순수 계산이다 — 네트워크·시계·저장소 접근 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Mapping


#: 등급 어휘 SSOT — 리포트의 ``fidelity.top_of_book``/``order_book_depth``/``execution``.
MODELED_GRADE = "MODELED"

#: 전 스프레드(bp). 실측 0.0159 bp(1틱, 2026-08-02)의 ≈63배 — 과거 창·변동 구간의 확대와
#: 모델 자체의 무지를 한 상수로 흡수한다(보수 = 넓게).
DEFAULT_SPREAD_BPS = 1.0
#: 편측 레벨 수. 터치에서 ``level_count * level_step_bps`` bp 까지만 유동성으로 인정한다.
DEFAULT_LEVEL_COUNT = 10
#: 레벨 간격(bp). 실측은 0.1 USDT(≈0.016 bp) 틱 간격이지만 모델은 성기게 둔다 = 같은 수량이
#: 더 먼 레벨까지 걸어 올라가므로 impact 가 과대추정된다(보수).
DEFAULT_LEVEL_STEP_BPS = 1.0
#: 레벨당 명목가(quote). 편측 총 50만 USDT — 실측 편측 72만~114만을 밑돈다(보수 = 얇게).
DEFAULT_LEVEL_NOTIONAL_QUOTE = 50_000.0

#: 와이어 문자열 정밀도(Binance 공개 응답은 숫자를 문자열로 준다 — 파서 패리티).
_WIRE_DECIMALS = 8


def _positive(value: float, name: str) -> float:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def _wire(value: float) -> str:
    return f"{value:.{_WIRE_DECIMALS}f}"


@dataclass(frozen=True)
class ModeledBook:
    """호가 **모델** 하나 — 앵커 가격 위에 스프레드·사다리를 세운다(측정 아님).

    ``bid = anchor * (1 - spread_bps/2)``, ``ask = anchor * (1 + spread_bps/2)`` (bp 단위).
    각 편의 ``level_count`` 개 레벨은 터치에서 ``level_step_bps`` 씩 멀어지고, 레벨마다
    ``level_notional_quote`` 만큼의 명목가를 싣는다(수량 = 명목가/가격).
    """

    spread_bps: float = DEFAULT_SPREAD_BPS
    level_count: int = DEFAULT_LEVEL_COUNT
    level_step_bps: float = DEFAULT_LEVEL_STEP_BPS
    level_notional_quote: float = DEFAULT_LEVEL_NOTIONAL_QUOTE

    def __post_init__(self) -> None:
        _positive(self.spread_bps, "spread_bps")
        _positive(self.level_step_bps, "level_step_bps")
        _positive(self.level_notional_quote, "level_notional_quote")
        if isinstance(self.level_count, bool) or not isinstance(self.level_count, int):
            raise ValueError("level_count must be an integer")
        if self.level_count < 1:
            raise ValueError("level_count must be at least 1")

    # -- 가격 형상 -----------------------------------------------------------
    @property
    def half_spread_fraction(self) -> float:
        return self.spread_bps / 2.0 / 10_000.0

    def touch(self, anchor_price: float) -> tuple[float, float]:
        """``(bid, ask)`` — 앵커 종가 ± 반스프레드."""
        anchor = _positive(anchor_price, "anchor_price")
        half = self.half_spread_fraction
        bid = anchor * (1.0 - half)
        ask = anchor * (1.0 + half)
        if not bid < ask:
            # 스프레드가 부동소수 해상도 아래로 눌리면 교차한 북이 되어 소비자가 fail-closed 로
            # 거절한다. 그 전에 여기서 크게 실패한다(조용한 퇴화 금지).
            raise ValueError("modeled spread collapsed (bid >= ask) — widen spread_bps")
        return bid, ask

    def _levels(self, touch_price: float, *, ascending: bool, count: int) -> List[tuple]:
        """터치에서 멀어지는 ``count`` 개 ``(가격, 수량)`` — asks 는 오름차순, bids 는 내림차순."""
        levels: List[tuple] = []
        step = self.level_step_bps / 10_000.0
        for index in range(count):
            offset = 1.0 + step * index if ascending else 1.0 - step * index
            price = touch_price * offset
            if price <= 0:
                # 사다리가 0 이하로 내려가면(비현실적 step*count) 거기서 끊는다 —
                # 존재할 수 없는 가격을 만들지 않는다.
                break
            levels.append((price, self.level_notional_quote / price))
        if not levels:
            raise ValueError("modeled book produced no levels")
        return levels

    # -- 와이어 payload ------------------------------------------------------
    def book_ticker_payload(
        self, *, symbol: str, anchor_price: float, event_time_ms: int
    ) -> Dict[str, object]:
        """``/fapi/v1/ticker/bookTicker`` 와이어 객체 (프로덕션 파서가 그대로 읽는다).

        ``event_time_ms`` = 앵커 봉이 **닫힌** 시각. 이 견적은 그 봉의 종가에서 유도됐으므로
        "지금 찍힌 호가"라고 라벨하지 않는다(모델이라도 출처 시각은 정직하게).
        """
        bid, ask = self.touch(anchor_price)
        bid_quantity = self.level_notional_quote / bid
        ask_quantity = self.level_notional_quote / ask
        return {
            "symbol": symbol,
            "bidPrice": _wire(bid),
            "bidQty": _wire(bid_quantity),
            "askPrice": _wire(ask),
            "askQty": _wire(ask_quantity),
            "time": int(event_time_ms),
        }

    def depth_payload(
        self, *, anchor_price: float, limit: int, last_update_id: int
    ) -> Dict[str, object]:
        """``/fapi/v1/depth`` 와이어 객체 — ``limit`` 은 편측 레벨 수 상한(와이어 의미)."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("depth limit must be a positive integer")
        if last_update_id < 0:
            raise ValueError("lastUpdateId must be non-negative")
        bid, ask = self.touch(anchor_price)
        count = min(self.level_count, limit)
        bids = self._levels(bid, ascending=False, count=count)
        asks = self._levels(ask, ascending=True, count=count)
        return {
            "lastUpdateId": int(last_update_id),
            "bids": [[_wire(price), _wire(quantity)] for price, quantity in bids],
            "asks": [[_wire(price), _wire(quantity)] for price, quantity in asks],
        }

    # -- 성적표 인용 ---------------------------------------------------------
    def parameters(self) -> Mapping[str, object]:
        """리포트가 싣는 가정 전량 (등급 + 파라미터 + 실측 앵커 문장)."""
        return {
            "grade": MODELED_GRADE,
            "spread_bps": self.spread_bps,
            "level_count": self.level_count,
            "level_step_bps": self.level_step_bps,
            "level_notional_quote": self.level_notional_quote,
            "anchor": "last closed kline close (archive trade price)",
            "measurement_basis": (
                "conservative vs 2026-08-02 mainnet public GET (BTCUSDT bookTicker spread "
                "0.1 USDT = 0.0159 bp; depth 20 levels = 725k ask / 1.14M bid quote within "
                "0.36 bp) — modeled spread/step are ~63x wider and one side carries 500k"
            ),
        }


__all__ = [
    "DEFAULT_LEVEL_COUNT",
    "DEFAULT_LEVEL_NOTIONAL_QUOTE",
    "DEFAULT_LEVEL_STEP_BPS",
    "DEFAULT_SPREAD_BPS",
    "MODELED_GRADE",
    "ModeledBook",
]
