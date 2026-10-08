"""ARCHITECTURE.md §4-3 / appendix S-11: ONE inbox writer and an allowlisted set of callers.

Repository source = ``git ls-files --cached --others --exclude-standard`` (tracked + new files, minus the
ignored ``data/``, venvs and caches). Code is read as bytes/AST only — Arm A is never imported (ARCH §4-4).
Test directories are out of scope: tests may read an inbox they created under a temp dir.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WRITER = PurePosixPath("python/src/crypto_contracts/operator_inbox.py")
KILL_MODULE = PurePosixPath("00_auto_trade/src/auto_trade/storage/kill.py")
CTL_MODULE = PurePosixPath("scripts/ops/crypto_ctl.py")
#: §4-3 호출자 허용목록: Arm A bridge and the native CLI wrapper (C100-10).
#: The v3 surface Telegram caller joins only when implemented and explicitly approved (C100-03).
ALLOWED_CALLERS = frozenset({KILL_MODULE, CTL_MODULE})
#: §3-2 row e reader = "runtime RO". The crypto-runtime control module joins here when it is built
#: (C90-10) — as a reader only: the table-write rule below still applies to it.
INBOX_READERS: frozenset[PurePosixPath] = frozenset(map(PurePosixPath, (
    "rust/crypto-store/src/lib.rs",
    "rust/crypto-store/src/control_inbox.rs",
    "rust/crypto-runtime/src/lib.rs",
    "rust/crypto-runtime/src/control.rs",
    "rust/crypto-runtime/src/projection/operator.rs",
    "rust/crypto-runtime/src/projection/activation.rs",
    "rust/crypto-runtime/src/live/recorder/checkpoint/recovery.rs",
    "rust/crypto-runtime/src/live/recorder/resident.rs",
    "rust/crypto-runtime/src/live/recorder/resident/cold_recovery.rs",
    "rust/crypto-runtime/src/live/recorder/resident/services/activation.rs",
    "rust/crypto-runtime/src/live/recorder/resident/config.rs",
    "rust/crypto-runtime/src/live/recorder/resident/command.rs",
    "rust/crypto-runtime/src/live/recorder/resident/run.rs",
    "scripts/ops/crypto_ctl.py",
    "scripts/ops/native_cold_bundle/native_closure.py",
    "scripts/ops/publish_native_cold_bundle.py",
)))
#: kill.py "2곳": operator_command is called only inside this bridge, the bridge only from these two.
KILL_BRIDGE = "_record_operator_command"
KILL_BOTTLENECKS = ("clear_manual", "trip_manual")
WRITER_MODULE = "crypto_contracts.operator_inbox"
CODE_SUFFIXES = frozenset(
    {".py", ".pyw", ".rs", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".svelte", ".sh", ".ps1", ".psm1",
     ".bat", ".cmd"}
)
INBOX_FILE_MARKER = b"control_inbox"
TEST_MODULES = {
    PurePosixPath("rust/crypto-runtime/src/live/recorder/session/operator_tests.rs"):
        ("rust/crypto-runtime/src/live/recorder/session.rs", "operator_tests"),
    PurePosixPath("rust/crypto-runtime/src/live/recorder/session/activation_tests.rs"):
        ("rust/crypto-runtime/src/live/recorder/session.rs", "activation_tests"),
    PurePosixPath("rust/crypto-store/src/control_inbox/activation/tests.rs"):
        ("rust/crypto-store/src/control_inbox/activation.rs", "tests"),
}
#: SQL write forms only (``UPDATE … SET``), so prose such as "update `operator_command`" is not a hit.
TABLE_WRITE = re.compile(
    rb"\b(?:(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO|DELETE\s+FROM)\s+[\"'`\[]?(?:operator_command|package_activation)\b"
    rb"|\bUPDATE\s+[\"'`\[]?(?:operator_command|package_activation)[\"'`\]]?\s+SET\b",
    re.IGNORECASE,
)


def _is_code(path: Path, rel: PurePosixPath) -> bool:
    if rel.suffix.lower() in CODE_SUFFIXES:
        return True
    if rel.suffix:
        return False
    with path.open("rb") as handle:  # extensionless script (e.g. ./ctl)
        return handle.read(2) == b"#!"


@pytest.fixture(scope="module")
def sources() -> dict[PurePosixPath, bytes]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    files: dict[PurePosixPath, bytes] = {}
    for raw in listed:
        if not raw:
            continue
        rel = PurePosixPath(raw.decode("utf-8"))
        path = REPO_ROOT / rel
        if rel in TEST_MODULES:
            parent_path, module = TEST_MODULES[rel]
            parent = (REPO_ROOT / parent_path).read_bytes()
            assert re.search(rb"#\[cfg\(test\)\]\s*mod " + module.encode() + rb";", parent), "receipt fixture became production"
            continue
        if "tests" in rel.parts[:-1] or not path.is_file() or not _is_code(path, rel):
            continue
        files[rel] = path.read_bytes()
    assert WRITER in files and KILL_MODULE in files, "scan did not reach the writer and kill.py"
    return files


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _uses_writer(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (
            node.module == WRITER_MODULE
            or (node.module == "crypto_contracts" and any(a.name == "operator_inbox" for a in node.names))
        ):
            return True
        if isinstance(node, ast.Import) and any(
            alias.name == WRITER_MODULE or alias.name.startswith(f"{WRITER_MODULE}.")
            for alias in node.names
        ):
            return True
        if isinstance(node, ast.Call) and _callee(node) in ("operator_command", "package_activation"):
            return True
    return False


def _call_sites(tree: ast.AST, callee: str) -> list[str]:
    """Names of the functions whose bodies call ``callee`` (one entry per call)."""
    sites: list[str] = []

    def visit(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Call) and _callee(child) == callee:
                sites.append(owner)
            visit(child, owner)

    visit(tree, "<module>")
    return sites


def test_no_code_but_the_writer_and_its_readers_names_the_inbox_file(sources) -> None:
    offenders = sorted(
        str(rel)
        for rel, text in sources.items()
        if rel != WRITER and rel not in INBOX_READERS and INBOX_FILE_MARKER in text
    )
    assert offenders == [], f"code outside {WRITER} names the inbox file: {offenders}"
    assert INBOX_FILE_MARKER in sources[WRITER]


def test_table_write_matcher_bites_on_sql_and_ignores_prose() -> None:
    for sql in (
        b'"INSERT INTO operator_command (nonce) VALUES (?)"',
        b"insert or ignore into `operator_command` values (1)",
        b"REPLACE INTO operator_command VALUES (1)",
        b"DELETE FROM [operator_command]",
        b"UPDATE operator_command SET reason = ''",
        b"INSERT INTO package_activation (nonce) VALUES (?)",
        b"DELETE FROM package_activation",
        b"UPDATE package_activation SET request_body = ''",
    ):
        assert TABLE_WRITE.search(sql), sql
    for prose in (
        b"/// One `operator_command` inbox row",
        b"# callers never update `operator_command` rows directly",
        b"fn check_operator_command(fields: &OperatorCommandFields)",
    ):
        assert not TABLE_WRITE.search(prose), prose


def test_no_code_but_the_writer_writes_the_inbox_table(sources) -> None:
    offenders = sorted(
        str(rel) for rel, text in sources.items() if rel != WRITER and TABLE_WRITE.search(text)
    )
    assert offenders == [], f"code outside {WRITER} writes the operator_command table: {offenders}"
    assert TABLE_WRITE.search(sources[WRITER])


def test_only_the_allowlisted_modules_call_the_writer(sources) -> None:
    callers = {
        rel
        for rel, text in sources.items()
        if rel != WRITER
        and rel.suffix in (".py", ".pyw")
        and (b"operator_inbox" in text or b"operator_command" in text)
        and _uses_writer(ast.parse(text, filename=str(rel)))
    }
    assert callers == ALLOWED_CALLERS


def test_kill_module_reaches_the_writer_from_its_two_bottlenecks_only(sources) -> None:
    tree = ast.parse(sources[KILL_MODULE], filename=str(KILL_MODULE))

    assert _call_sites(tree, "operator_command") == [KILL_BRIDGE]
    assert sorted(_call_sites(tree, KILL_BRIDGE)) == sorted(KILL_BOTTLENECKS)
    # The v3 package is imported lazily inside the bridge: a broken v3 file can fail the inbox half,
    # never the import of the Arm A kill module (and so never the Arm A latch).
    top_level_imports = [
        ast.unparse(node) for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert not [line for line in top_level_imports if "crypto_contracts" in line]


def test_native_cli_reaches_the_writer_from_one_explicit_wrapper_only(sources) -> None:
    tree = ast.parse(sources[CTL_MODULE], filename=str(CTL_MODULE))
    assert _call_sites(tree, "operator_command") == ["queue_native_operator"]
    assert _call_sites(tree, "queue_native_operator") == ["dispatch_native"]
    assert _call_sites(tree, "package_activation") == ["queue_native_activation"]
    assert _call_sites(tree, "queue_native_activation") == ["dispatch_native"]
    assert _call_sites(tree, "initialize_operator_inbox") == ["prepare_native_inbox"]
    assert _call_sites(tree, "prepare_native_inbox") == ["dispatch_native"]
    top_level_imports = [
        ast.unparse(node) for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert not [line for line in top_level_imports if "crypto_contracts" in line]


def test_both_tables_share_one_private_connection_owner_and_are_append_only(sources) -> None:
    tree = ast.parse(sources[WRITER], filename=str(WRITER))
    assert _call_sites(tree, "connect") == ["_write_connection"]
    assert sorted(_call_sites(tree, "_write_connection")) == [
        "initialize_operator_inbox", "operator_command", "package_activation",
    ]
    assert not re.search(
        rb"\b(?:DELETE\s+FROM|UPDATE)\s+(?:operator_command|package_activation)\b",
        sources[WRITER], re.IGNORECASE,
    )
    assert _call_sites(ast.parse(sources[KILL_MODULE]), "package_activation") == []
