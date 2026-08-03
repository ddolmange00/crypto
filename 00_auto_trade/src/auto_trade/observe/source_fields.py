"""Transport-free source/field-name constants — the 01 API surface weapons may import.

Split out of ``observe/sources/binance_rest.py`` (2026-08-01): weapon manifests need the
SOURCE_NAME / field-name strings to declare ``StrategyFieldRequirement``s, but importing them
from the transport module put a network-capable module on the 02/03 import graph — exactly
what the 01 Goal contract ("02/03이 본 층 API만 읽음, 직접 REST 우회 0") forbids and what the
arch test ``tests/auto_trade/strategy/test_architecture.py::
test_levels_strategy_weapons_never_import_observe_transport`` now locks. The transport module
re-imports these names, so every existing producer-side reference stays byte-identical.
"""

from __future__ import annotations

SOURCE_NAME = "binance_usdm_public_rest"

CORE_FIELD_NAMES = (
    "mark_price",
    "funding_rate",
    "long_short_ratio",
    "taker_buy_sell_ratio",
    "open_interest",
)
# Additive positioning fields (not part of the CORE contract): the top-trader
# ("smart money") ratio and the derived crowd<->smart-money divergence pair.
TOP_LONG_SHORT_RATIO_FIELD = "top_long_short_ratio"
CROWD_TOP_DIVERGENCE_FIELD = "crowd_top_divergence"
CROWD_TOP_DIVERGENCE_Z_FIELD = "crowd_top_divergence_z"
# basis 축(2026-08-02): premiumIndex 응답의 현물 지수가 — CORE 계약 밖 additive 필드
# (요건 미선언 = 부재/실패가 어떤 게이트도 흔들지 않는다). basis = (mark-index)/index.
INDEX_PRICE_FIELD = "index_price"

__all__ = [
    "CORE_FIELD_NAMES",
    "CROWD_TOP_DIVERGENCE_FIELD",
    "CROWD_TOP_DIVERGENCE_Z_FIELD",
    "SOURCE_NAME",
    "TOP_LONG_SHORT_RATIO_FIELD",
]
