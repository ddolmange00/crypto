"""Level value types (leaf module — 순환참조 방지).

``KeyLevel`` 은 과거 ``key.py`` 에 정의됐는데, ``round_number.py`` 가 이 타입을
런타임 생성용으로 필요로 했고 ``key.py`` 는 다시 ``round_number.find_round_numbers``
를 top-level import → 순환(circular import)을 이뤘다. 타입만 이 leaf 로 분리해
근본 해소한다(상위 의존 0).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KeyLevel:
    price: float
    level_type: str    # pdh | pdl | pwh | pwl | swing_high | swing_low | round_number
    timeframe: str     # 1d | 1w | intraday
    strength: int      # 1-5 (higher = more significant)

    def is_support(self) -> bool:
        return self.level_type in {"pdl", "pwl", "swing_low"}

    def is_resistance(self) -> bool:
        return self.level_type in {"pdh", "pwh", "swing_high", "round_number"}
