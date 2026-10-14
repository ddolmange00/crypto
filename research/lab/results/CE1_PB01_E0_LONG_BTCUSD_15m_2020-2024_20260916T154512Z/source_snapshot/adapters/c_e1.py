"""C-E1 candidate adapter (isolated interface).

C-E1 signal -> PB01 scenario -> Campaign -> Layer -> Management Matrix.

Production is READ-ONLY: we lazily probe well-known read-only model paths and
record what was imported. If production contract differs from STRATEGY.md target
contract, we do NOT patch production — Lab implements the target contract itself.
Production pyramid/BE/rung policies are baseline/comparator only.

probed_imports() returns the list for the final report section 4/5.
"""
from __future__ import annotations

import importlib

from ..config import CE1FrozenParams
from ..data.models import Bar, EntrySignal
from ..playbooks.pb01 import pb01_entry

_PROBED: list[str] = []
_IMPORTED: dict[str, str] = {}


def _probe(module: str, attr: str) -> None:
    name = f"{module}:{attr}"
    if name in _PROBED:
        return
    _PROBED.append(name)
    try:
        mod = importlib.import_module(module)
        obj = getattr(mod, attr, None)
        if obj is not None:
            _IMPORTED[name] = type(obj).__name__
    except Exception:
        return


def probed_imports() -> list[str]:
    for m, a in [
        ("auto_trade.strategies.models", "StrategyOpinion"),
        ("auto_trade.setup.models", "ScenarioCandidate"),
        ("auto_trade.entry.models", "EntryIntent"),
        ("auto_trade.position.models", "ManageDecision"),
    ]:
        _probe(m, a)
    return list(_PROBED)


def imported_ok() -> dict[str, str]:
    probed_imports()
    return dict(_IMPORTED)


def c_e1_signals(bars: list[Bar], pivots: list, params: CE1FrozenParams,
                 side: str = "LONG") -> list[EntrySignal]:
    """Frozen C-E1 candidate: causal PB01 resume check per bar (both sides optional).

    This is the Lab target-contract implementation. Any production signal with the
    same interface could be substituted here without touching Lab logic.
    """
    probed_imports()  # read-only probe only
    out: list[EntrySignal] = []
    for as_of in range(len(bars)):
        for s in (("LONG", "SHORT") if side == "BOTH" else (side,)):
            intent = pb01_entry(bars, as_of, pivots, side=s,
                                epsilon_bps=params.resume_epsilon_bps)
            if intent is not None:
                bar = bars[as_of]
                out.append(EntrySignal(bar_idx=as_of, available_at=as_of, side=s,
                                       ref_price=intent.price or bar.close,
                                       thesis_id=f"C-E1/{params.version}"))
                break  # one signal per bar max
    return out
