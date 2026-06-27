"""P8 Tier5b bot_scan 추출 계약 (scan core).

_run_scan_once + _run_scan_once_impl(거래 심장) → bot_scan.py.
behavior-preserving: bot.py 재노출 동일객체(_scan_loop·handle_scan 호환),
symtable 권위 분석으로 외부 의존 확정(잔류 bot.py 함수 참조 0 = 순환 없음).
"""

from __future__ import annotations

import ast
import builtins
import importlib
import symtable
from pathlib import Path


def test_core_owned_and_reexported():
    bot = importlib.import_module("bot")
    sc = importlib.import_module("bot_app.scan")
    for name in ("_run_scan_once", "_run_scan_once_impl"):
        assert hasattr(sc, name)
        assert getattr(bot, name) is getattr(sc, name)
    # 공유 lock/state identity (wrapper try_lock·_state 변이 정합)
    assert bot._scan_execution_lock is sc._scan_execution_lock
    assert bot._state is sc._state


def test_core_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "_run_scan_once" not in defined
    assert "_run_scan_once_impl" not in defined


def test_bot_scan_no_circular_to_bot():
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "scan.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
    assert "from bot_app.scan_helpers import" in src


def test_bot_scan_no_unresolved_globals():
    """closure 회귀가드(5a 교훈): bot_scan.py 의 free global 이 전부 import/정의/builtin 으로
    해소되는지 symtable 로 검증. 유일 예외 = _grade_regime(`in locals()` 가드된 dead 참조, byte-identical)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "scan.py").read_text()
    st = symtable.symtable(src, "bot_app/scan.py", "exec")
    top = set(st.get_identifiers())
    bset = set(dir(builtins))
    undef = set()

    def walk(table):
        for child in table.get_children():
            if child.get_type() == "function":
                for sym in child.get_symbols():
                    if sym.is_global() and not sym.is_local():
                        nm = sym.get_name()
                        if nm not in top and nm not in bset:
                            undef.add(nm)
                walk(child)

    walk(st)
    # _grade_regime 은 `_grade_regime if "_grade_regime" in locals() else "neutral"` 가드 →
    # 로컬 미할당이라 항상 else 평가 = NameError 불가(원본과 byte-identical).
    assert undef <= {"_grade_regime"}, f"미해결 global: {sorted(undef)}"
