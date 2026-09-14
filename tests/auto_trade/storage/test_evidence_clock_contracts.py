"""재발 감사 (§3-O⑥) — evidence 저장소의 시계·봉인 계약을 AST 로 못박는다.

세 결함이 2026-08-10 에 봉합됐다. 셋 다 "지금 고쳤다"로는 닫히지 않는 클래스다 — 다음 리팩터가
조용히 되돌리면 증상이 라이브에서 몇 주 뒤에야, 그것도 다른 얼굴로 나타난다. 그래서 시간이 아니라
테스트가 증명하게 만든다.

* **봉인 누락** — 봉인 대상 테이블에 쓰는 경로가 COMMIT 직후 seal 하지 않으면, 호출자가 만든
  ``as_of`` 보다 seal 시계가 늦어 **자기가 쓴 행을 자기 read 가 못 본다**(self-blinding read).
  read 경로 seal 은 크래시 폴백이지 정상 경로가 아니다.
* **벽시계 재유입** — 주입 시계를 받는 store 안에서 ``datetime.now()`` 를 직접 부르면 한 행 안에
  두 시간축이 섞인다. 가상시계 replay 는 그 순간 자기 데이터를 못 본다.
* **주입 누락** — store 가 ``knowledge_clock`` 을 받아도 bootstrap 이 안 넘기면 그 수정은 프로덕션에서
  무동작이다(실제로 그렇게 한 번 새어나갔다 — §3-O①).

경로는 ``__file__`` 기준 절대 경로다. CWD 상대 경로로 잡으면 다른 디렉터리에서 실행할 때 파일을
못 찾고 **조용히 통과**한다(형제 arch 테스트가 가진 취약점을 여기서는 반복하지 않는다).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SRC = _REPO_ROOT / "00_auto_trade" / "src" / "auto_trade"
_EFFECT_STORE = _SRC / "storage" / "effect_store.py"
_BOOTSTRAP = _SRC / "app" / "bootstrap.py"

# ``_seal_effect_transition_visibility`` seals exactly these three planes.
_SEALED_TABLES = (
    "effect_transitions_v1",
    "shadow_account_fills",
    "shadow_fill_economics_revisions_v1",
)
# Exempt from "must seal": the sealing machinery itself writes these tables, and schema setup /
# migration backfills touch them before any evidence exists (a NULL ``visible_at`` left by a column
# addition is exactly what the read-path fallback is for).
_SEALING_MACHINERY = frozenset(
    {"_seal_effect_transition_visibility", "_seal_after_commit", "_initialize"}
)
# Stores that take a ``knowledge_clock`` and seal ``visible_at`` from it. Listed explicitly so a new
# sibling has to be added here deliberately rather than escaping the audit by being new.
_CLOCKED_STORES = (
    (_EFFECT_STORE, "SqliteEffectStore"),
    (_SRC / "research" / "learn" / "capture_completeness.py", "SqliteCaptureCompletenessManifest"),
    (_SRC / "research" / "learn" / "calibration.py", "SqliteCalibrationStore"),
    (_SRC / "research" / "learn" / "exit_review.py", "SqliteExitReviewStore"),
)


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _class_of(module: ast.Module, name: str) -> ast.ClassDef:
    for node in module.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found — update this audit deliberately")


def _methods(class_node: ast.ClassDef) -> dict[str, ast.FunctionDef]:
    return {
        node.name: node
        for node in class_node.body
        if isinstance(node, ast.FunctionDef)
    }


def _self_calls(node: ast.AST) -> set[str]:
    """Names this function invokes on itself (``self.x`` / ``cls.x``)."""
    names: set[str] = set()
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and isinstance(child.func.value, ast.Name)
            and child.func.value.id in ("self", "cls")
        ):
            names.add(child.func.attr)
    return names


def _string_literals(node: ast.AST) -> str:
    parts = [
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    ]
    return re.sub(r"\s+", " ", " ".join(parts))


def _writes_a_sealed_table(node: ast.FunctionDef) -> bool:
    body = _string_literals(node)
    return any(
        f"INSERT INTO {table}" in body
        or f"INSERT OR IGNORE INTO {table}" in body
        or f"UPDATE {table}" in body
        for table in _SEALED_TABLES
    )


def _commits(node: ast.FunctionDef) -> bool:
    return 'connection.execute("COMMIT")' in ast.unparse(node) or (
        "COMMIT" in _string_literals(node)
        and any(
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr == "execute"
            for child in ast.walk(node)
        )
    )


def test_every_committing_writer_of_a_sealed_table_seals_at_commit() -> None:
    """재발 감사 #2 — 봉인 테이블에 쓰고 커밋하는 경로는 반드시 커밋 직후 seal 한다.

    전이 폐포로 판정한다: 헬퍼가 테이블을 쓰고 public 메서드가 그 헬퍼를 (몇 단계를 거쳐서든) 부르며
    스스로 COMMIT 하면, 그 메서드가 봉인 책임자다. 2026-08-10 배선에서 실제로 이 방식이 아니었다면
    ``terminalize_settled_orders`` 와 ``reconcile_exact_funding`` 이 그대로 빠졌을 것이다(둘 다
    "transition 을 쓰는 경로" 라는 좁은 클래스 정의에서는 보이지 않았다).
    """
    methods = _methods(_class_of(_parse(_EFFECT_STORE), "SqliteEffectStore"))

    writers = {
        name
        for name, node in methods.items()
        if name not in _SEALING_MACHINERY and _writes_a_sealed_table(node)
    }
    assert writers, "no sealed-table writer found — the audit lost its target"

    # Transitive closure: a caller of a writer is itself a writer.
    changed = True
    while changed:
        changed = False
        for name, node in methods.items():
            if name in writers or name in _SEALING_MACHINERY:
                continue
            if _self_calls(node) & writers:
                writers.add(name)
                changed = True

    unsealed = sorted(
        name
        for name in writers
        if _commits(methods[name]) and "_seal_after_commit" not in _self_calls(methods[name])
    )
    assert unsealed == [], (
        "these commit a sealed-table write without sealing it — the rows stay invisible to the very "
        f"read that seals them (self-blinding read): {unsealed}"
    )


def test_clocked_stores_never_hardcode_the_wall_clock() -> None:
    """재발 감사 #3a — 주입 시계를 받는 store 안에서 ``datetime.now()`` 직접 호출 금지.

    생성자의 기본값(``knowledge_clock or (lambda: datetime.now(timezone.utc))``)만 예외다. 그것이
    시계를 주입하지 않는 호출자에게 이전과 동일한 라이브 거동을 보장하는 지점이기 때문이다.
    """
    violations: list[str] = []
    for path, class_name in _CLOCKED_STORES:
        class_node = _class_of(_parse(path), class_name)
        for name, method in _methods(class_node).items():
            if name == "__init__":
                continue  # the default-factory lives here by design
            for child in ast.walk(method):
                if (
                    isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and child.func.attr == "now"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "datetime"
                ):
                    violations.append(f"{path.name}:{class_name}.{name}")
    assert violations == [], (
        "these stamp a durable clock from the wall clock while the store's visibility clock is "
        f"injected — the two axes split and a virtual-clock replay hides its own rows: {violations}"
    )


def _injection_by_class(path: Path, wanted: set[str]) -> dict[str, bool]:
    """Per class, whether EVERY construction of it in ``path`` passes ``knowledge_clock=``."""
    found: dict[str, bool] = {}
    for node in ast.walk(_parse(path)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in wanted
        ):
            injected = any(kw.arg == "knowledge_clock" for kw in node.keywords)
            found[node.func.id] = found.get(node.func.id, True) and injected
    return found


def test_the_runtime_assembly_injects_the_shared_clock_into_every_clocked_store() -> None:
    """재발 감사 #3b — 런타임 조립부가 그 store 들에 시계를 실제로 주입한다.

    store 안에서 ``self._knowledge_clock()`` 을 쓰도록 고쳐도 조립부가 인자를 안 넘기면 기본값(벽시계)이
    남아 **프로덕션에서 무동작**이다. 2026-08-10 에 정확히 그렇게 한 번 새어나갔다(§3-O①: 생산자만
    고치고 소비자 표면을 재배선하지 않음).

    ``SqliteEffectStore`` 만 조립 지점이 ``app/fees.py`` 다(수수료 co-injection). 그래서 두 층을 본다 —
    fees 가 store 를 시계와 함께 만드는지, 그리고 bootstrap 이 그 시계를 fees 로 넘기는지. CLI 의
    status/dry-run 경로(``app/__main__.py``)는 판정을 만들지 않으므로 대상이 아니다.
    """
    bootstrap_assembled = {"SqliteCaptureCompletenessManifest", "SqliteCalibrationStore", "SqliteExitReviewStore"}
    injected = _injection_by_class(_BOOTSTRAP, bootstrap_assembled)
    missing = sorted(bootstrap_assembled - set(injected))
    assert missing == [], (
        f"bootstrap no longer assembles these clocked stores; injection is unprovable: {missing}"
    )
    uninjected = sorted(name for name, ok in injected.items() if not ok)
    assert uninjected == [], (
        f"bootstrap assembles these without knowledge_clock=, so their clock fix is inert: {uninjected}"
    )

    # The effect store is built inside the fee co-injection, which forwards caller kwargs verbatim.
    # Two links must hold: bootstrap names the clock, and fees passes its kwargs through.
    forwards = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "build_fee_injected_stores"
        and any(kw.arg == "knowledge_clock" for kw in node.keywords)
        for node in ast.walk(_parse(_BOOTSTRAP))
    )
    assert forwards, "bootstrap must pass knowledge_clock= into build_fee_injected_stores"

    relays = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "SqliteEffectStore"
        and any(
            kw.arg == "knowledge_clock" or kw.arg is None  # explicit, or **kwargs relay
            for kw in node.keywords
        )
        for node in ast.walk(_parse(_SRC / "app" / "fees.py"))
    )
    assert relays, (
        "app/fees.py must relay its kwargs (or name knowledge_clock) into SqliteEffectStore — it is "
        "the only assembly point the runtime uses, so a dropped kwarg is silent in production"
    )
