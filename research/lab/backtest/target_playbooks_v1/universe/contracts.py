"""Universal 4D Causal Universe contracts. No strategy-specific semantics here."""
from dataclasses import dataclass
from enum import IntEnum

class EventKind(IntEnum):
    GAP_RESET=1; TF_CLOSE=2; PIVOT_HIGH=3; PIVOT_LOW=4
    VOL_CHANGE=5; PRICE_CROSS=6; STRUCTURE_CHANGE=7

@dataclass(frozen=True)
class UniverseSpec:
    symbol: str
    base_tf: int = 300
    timeframes: tuple = (900,3600,14400)
    history: int = 96
    pivot_k: int = 2

@dataclass(frozen=True)
class StrategyProgram:
    """Full lifecycle program compiled later by StrategyCompiler."""
    name: str
    context_ops: tuple
    entry_ops: tuple
    management_ops: tuple
    exit_ops: tuple
