"""Causal market/event contracts; timestamps are UTC epoch seconds."""
from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class Bar:
    symbol: str
    open_at: int
    close_at: int
    available_at: int
    o: float
    h: float
    l: float
    c: float
    volume: float
    source: str = 'canonical'

    def __post_init__(self):
        values = (self.o, self.h, self.l, self.c, self.volume)
        if not all(isfinite(x) for x in values):
            raise ValueError('NONFINITE_BAR')
        if min(values[:4]) <= 0 or self.volume < 0:
            raise ValueError('INVALID_BAR_VALUE')
        if self.l > min(self.o, self.c) or self.h < max(self.o, self.c):
            raise ValueError('INVALID_OHLC')
        if not self.open_at < self.close_at <= self.available_at:
            raise ValueError('INVALID_BAR_TIME')


@dataclass(frozen=True)
class Fact:
    value: float
    unit: str
    observed_at: int
    available_at: int
    expires_at: int
    source: str
    version: str

    def usable(self, at: int, unit: str) -> bool:
        return (isfinite(self.value) and self.unit == unit
                and self.observed_at <= self.available_at <= at <= self.expires_at
                and bool(self.source) and bool(self.version))


@dataclass(frozen=True)
class Event:
    event_id: str
    opportunity_id: str
    symbol: str
    side: int
    kind: str
    observed_at: int
    available_at: int
    anchor: float
    invalidation: float
    target: float | None = None
    playbook: str = ''
    facts: dict[str, Fact] = field(default_factory=dict)
    level_id: str = ''
    ambiguous: bool = False
    entry_price: float | None = None

    def __post_init__(self):
        if self.side not in (-1, 1) or self.observed_at > self.available_at:
            raise ValueError('INVALID_EVENT_TIME_OR_SIDE')
        if not self.event_id or not self.opportunity_id or not self.level_id:
            raise ValueError('MISSING_EVENT_LINEAGE')
        if not all(isfinite(x) and x > 0 for x in (self.anchor, self.invalidation)):
            raise ValueError('INVALID_EVENT_GEOMETRY')
        if self.entry_price is not None and (not isfinite(self.entry_price) or self.entry_price <= 0):
            raise ValueError('INVALID_ENTRY_REFERENCE')
        if self.target is not None and (not isfinite(self.target) or self.target <= 0):
            raise ValueError('INVALID_TARGET')


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    strategy_id: str
    opportunity_id: str
    symbol: str
    side: int
    born_at: int
    expires_at: int
    entry_low: float
    entry_high: float
    invalidation: float
    initial_stop: float
    target: float | None
    event_ids: tuple[str, ...]
    level_id: str
    policy_version: str = 'target-v1-research'


@dataclass(frozen=True)
class Intent:
    intent_id: str
    action: str
    event_id: str
    available_at: int
    role: str = ''
    price: float | None = None
    reason: str = ''
