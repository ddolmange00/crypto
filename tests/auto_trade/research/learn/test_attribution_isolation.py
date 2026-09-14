"""Architecture guard: the M9-c attribution core is imported by NO decision/entry path.

``learn/attribution.py`` computes post-hoc markout from candles AFTER the exit, and
``learn/exit_review.py`` is its LIVE producer — it persists the post-hoc exit-regret verdict to a
durable plane. Both are safe ONLY because they are pure post-hoc consumers that can never feed a
decision. This AST test makes their "imported by NO decision/entry path" claim load-bearing: if a
future edit imports the attribution core OR the exit-review plane from the observe/scenario/strategy/
entry/manage/risk packages (the decision-forming plane), the lookahead firewall is breached and this
test fails closed. (The ``app`` package is NOT a decision plane — it wires the record-only review lane;
the verdict store is written there and read by nothing that forms a decision.)

Defence-in-depth (2026-07-21): two firewalls are asserted here.

1. **Inter-package firewall** (``DECISION_PLANE_PACKAGES``): no decision-plane package may import the
   attribution core or the exit-review plane at all. ``risk`` is included — a future edit that lets
   ``risk/sizing`` or ``risk/engine`` reach into the post-exit markout would size positions on data
   that did not exist at decision time.
2. **Intra-learn firewall** (``CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST``): ``learn/calibration.py``
   feeds p_win / Kelly, so it lives INSIDE the learn package and cannot be blanket-blocked from the
   attribution core (it legitimately needs the pure ``quantity_reconciles`` closure-tolerance helper).
   Instead it is symbol-whitelisted: only pure, post-exit-free helpers may cross. If a future edit
   imports ``compute_markout`` / ``attribute_position`` / ``classify_exit_regret`` (or the whole
   module) into calibration, post-exit continuation data would contaminate p_win / Kelly — the test
   fails closed.

These tests are TEST-ONLY hardening; no production behaviour changes. The current tree already
satisfies both firewalls (verified by the injection tests below, which prove the guards actually bite).
"""

from __future__ import annotations

import ast
from pathlib import Path


SRC_ROOT = Path("00_auto_trade/src/auto_trade")
DECISION_PLANE_PACKAGES = ("observe", "scenario", "strategy", "entry", "manage", "risk")
FORBIDDEN_IMPORTS = (
    "auto_trade.research.learn.attribution",
    "trade.learn.attribution",
    "auto_trade.research.learn.exit_review",
    "trade.learn.exit_review",
    # Record-only graduation proposals (auto-adjust slice 1): the proof runner's output plane. It is
    # written only and read by NOTHING on a decision path; a decision-plane import would be the first
    # step toward a proposal silently re-entering entry/sizing (a promotion applied without approval).
    "auto_trade.research.learn.graduation_proposals",
    "trade.learn.graduation_proposals",
)

# ── Intra-learn firewall: calibration ↔ attribution symbol allowlist ──────────────────────────────
CALIBRATION_MODULE = SRC_ROOT / "research" / "learn" / "calibration.py"
ATTRIBUTION_MODULES = ("auto_trade.research.learn.attribution", "trade.learn.attribution")
# ``from <parent> import <leaf>`` forms that pull in the WHOLE attribution module (which would bypass
# the symbol allowlist, since the module namespace then exposes every post-exit function).
ATTRIBUTION_PARENT_LEAF = (("auto_trade.research.learn", "attribution"), ("trade.learn", "attribution"))
# Only pure, post-exit-FREE helpers may cross from the attribution core into calibration.
# ``quantity_reconciles`` is a stateless quantity-closure tolerance check (no candle / markout / exit
# continuation data). By contrast ``compute_markout`` / ``attribute_position`` / ``classify_exit_regret``
# (and the Markout / ExitRegret / PositionAttribution structures) carry data observed AFTER the exit —
# importing any of them here would leak lookahead into p_win / Kelly. Widening this set is a conscious,
# reviewed act; the test fails closed on anything not listed.
CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST = frozenset({"quantity_reconciles"})


def _iter_import_modules(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return _iter_import_modules(tree)


def _calibration_attribution_imports(tree: ast.AST) -> tuple[list[str], list[str]]:
    """Split how a module reaches the attribution core.

    Returns ``(from_symbols, whole_module_forms)`` where
    * ``from_symbols`` are names pulled via ``from <attribution module> import X`` (checked against
      the allowlist), and
    * ``whole_module_forms`` are import statements that pull in the ENTIRE attribution module namespace
      (``import auto_trade.research.learn.attribution`` or ``from auto_trade.research.learn import attribution``) — always
      a violation, because they bypass the per-symbol allowlist.
    """
    from_symbols: list[str] = []
    whole_module_forms: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ATTRIBUTION_MODULES:
                    whole_module_forms.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.module in ATTRIBUTION_MODULES:
                from_symbols.extend(alias.name for alias in node.names)
            else:
                for parent, leaf in ATTRIBUTION_PARENT_LEAF:
                    if node.module == parent:
                        for alias in node.names:
                            if alias.name == leaf:
                                whole_module_forms.append(f"from {parent} import {leaf}")
    return from_symbols, whole_module_forms


# ── Firewall 1: inter-package (decision plane must not touch the attribution core) ────────────────


def test_decision_plane_does_not_import_the_attribution_core():
    offenders = []
    for package in DECISION_PLANE_PACKAGES:
        for path in (SRC_ROOT / package).rglob("*.py"):
            if any(name.startswith(FORBIDDEN_IMPORTS) for name in _imports(path)):
                offenders.append(str(path))
    assert offenders == [], (
        f"attribution core (post-exit markout) must not be imported by the decision plane: {offenders}"
    )


def test_decision_plane_firewall_bites_on_injected_attribution_import():
    """Injection proof: a forbidden attribution import in a decision-plane file IS detected.

    Guards against a silently-broken matcher (e.g. a typo in ``FORBIDDEN_IMPORTS``) that would let the
    firewall pass vacuously. Each forbidden form must trip the same ``startswith`` matcher the real
    scan uses.
    """
    for src in (
        "from auto_trade.research.learn.attribution import attribute_position",
        "import auto_trade.research.learn.attribution",
        "from auto_trade.research.learn.exit_review import ExitReviewer",
        "from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore",
        "import auto_trade.research.learn.graduation_proposals",
    ):
        names = _iter_import_modules(ast.parse(src))
        assert any(name.startswith(FORBIDDEN_IMPORTS) for name in names), src

    # ...and a benign import in the same plane must NOT trip it (no false-positive firewall).
    benign = _iter_import_modules(ast.parse("from auto_trade.research.learn.effective_n import effective_sample_size"))
    assert not any(name.startswith(FORBIDDEN_IMPORTS) for name in benign)


# ── Firewall 2: intra-learn (calibration may import only pure post-exit-free helpers) ─────────────


def test_calibration_imports_only_pure_helpers_from_attribution_core():
    tree = ast.parse(CALIBRATION_MODULE.read_text(encoding="utf-8"), filename=str(CALIBRATION_MODULE))
    from_symbols, whole_module_forms = _calibration_attribution_imports(tree)

    assert whole_module_forms == [], (
        "calibration.py must not import the WHOLE attribution module — that bypasses the post-exit "
        f"symbol allowlist and exposes markout/regret to p_win/Kelly: {whole_module_forms}"
    )
    forbidden = sorted(set(from_symbols) - CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST)
    assert forbidden == [], (
        "calibration.py may import only pure post-exit-free helpers "
        f"{sorted(CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST)} from the attribution core; these symbols "
        f"carry POST-EXIT continuation data and would leak lookahead into p_win/Kelly: {forbidden}"
    )


def test_calibration_firewall_bites_on_post_exit_symbol_import():
    """Injection proof: pulling a post-exit symbol into calibration IS rejected."""
    tree = ast.parse("from auto_trade.research.learn.attribution import quantity_reconciles, compute_markout")
    from_symbols, whole_module_forms = _calibration_attribution_imports(tree)
    forbidden = set(from_symbols) - CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST
    assert forbidden == {"compute_markout"}, forbidden
    assert whole_module_forms == []

    # attribute_position / classify_exit_regret are likewise rejected.
    for symbol in ("attribute_position", "classify_exit_regret", "Markout"):
        tree = ast.parse(f"from auto_trade.research.learn.attribution import {symbol}")
        from_symbols, _ = _calibration_attribution_imports(tree)
        assert set(from_symbols) - CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST == {symbol}


def test_calibration_firewall_bites_on_whole_module_import():
    """Injection proof: whole-module imports (which sidestep the symbol allowlist) ARE rejected."""
    for src in (
        "import auto_trade.research.learn.attribution",
        "from auto_trade.research.learn import attribution",
    ):
        _, whole_module_forms = _calibration_attribution_imports(ast.parse(src))
        assert whole_module_forms, src


def test_calibration_allowlisted_helper_is_not_rejected():
    """The pure helper calibration actually uses must NOT trip the firewall (no false positive)."""
    tree = ast.parse("from auto_trade.research.learn.attribution import quantity_reconciles")
    from_symbols, whole_module_forms = _calibration_attribution_imports(tree)
    assert set(from_symbols) - CALIBRATION_ATTRIBUTION_IMPORT_ALLOWLIST == set()
    assert whole_module_forms == []
