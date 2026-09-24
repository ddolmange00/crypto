#!/usr/bin/env python3
"""I30-a C30-10: Arm A 관리 코드의 runtime-reachable 심볼 × STRATEGY §14-8 처분표 대조 (읽기 전용).

원천은 문서가 아니라 ``legacy_git_sha`` 커밋의 git 객체다(작업 트리의 다른 세션 미커밋 변경을 읽지 않는다).

도달성 정의(정적, 과대 근사):
1. 모듈 도달 = ``auto_trade.app.__main__`` 과 조립 walk(``app/composition.py``: ``strategies/<family>/<weapon>/manifest.py``)
   에서 import 엣지(함수 안 지연 import 포함)로 닿는 모듈.
2. 심볼 도달 = 이름 참조 그래프에서 루트 단위(도달 모듈의 모듈 수준 실행문 · ``__main__`` 블록 · 무기 ``WEAPON``)에서
   닿는 최상위 def/class/상수. 클래스는 모든 메서드 본문을 포함한다. 타입 주석만의 참조와 패키지 ``__init__``
   재수출 import 문은 도달로 세지 않는다(실제 사용 지점만 센다).

판정: 범위 모듈의 공개 최상위 def/class/대문자 상수 중 도달 심볼이 처분표 행에 없으면 ``undisposed``.
처분표 토큰이 그 커밋에 없는 이름이면 ``unknown_refs``(지어낸 심볼 차단).

실행: ``.venv-win/Scripts/python.exe scripts/research/manage_disposition_audit.py [--json]``
요약 줄: ``i30a_disposition legacy_git_sha=… scope_modules=… runtime_reachable=… disposed=… undisposed=0 …``
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._console import configure_utf8_console
from scripts.research.golden_export_harness import (
    GOLDEN_ROOT,
    LEGACY_GIT_SHA,
    PRIMITIVE_CATALOG,
)

SRC_PREFIX = "00_auto_trade/src/auto_trade/"
STRATEGY_PATH = ROOT / "STRATEGY.md"
TABLE_HEADING = "### §14-8."
VERDICTS = frozenset(
    {"KEEP-AS-IS", "PORT-SEMANTICS", "ADAPT", "DEMOTE-TO-EVIDENCE", "RETIRE-RESEARCH"}
)
T_IDS = ("T12", "T13", "T15", "T17", "T21", "T31", "T32", "T35", "T36")
CONST_TOKEN = "*CONST"
SCOPE_PATTERNS = (
    r"position/[a-z_]+\.py",
    r"risk/management\.py",
    r"execution/protection\.py",
    r"entry/(lifecycle|premise|invalidation)\.py",
    r"setup/geometry_primitives/[a-z_]+\.py",
    r"structure/swing\.py",
    r"storage/kill\.py",
    r"app/manage_execution\.py",
)
WEAPON_MANIFEST = re.compile(r"strategies/[a-z_]+/[A-Za-z0-9_]+/manifest\.py")
ROOT_MODULE = "auto_trade.app.__main__"


# ---------------------------------------------------------------- git 원천 읽기


def load_sources(rev: str) -> Dict[str, str]:
    """``rev`` 커밋의 ``auto_trade`` 패키지 .py 원문 (상대경로 → 텍스트)."""
    listing = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", rev, "--", SRC_PREFIX],
        cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout.split("\n")
    paths = [p for p in listing if p.endswith(".py")]
    request = "".join(f"{rev}:{p}\n" for p in paths).encode("utf-8")
    raw = subprocess.run(
        ["git", "cat-file", "--batch"], cwd=ROOT, check=True, input=request,
        capture_output=True,
    ).stdout
    out: Dict[str, str] = {}
    cursor = 0
    for path in paths:
        header_end = raw.index(b"\n", cursor)
        header = raw[cursor:header_end].decode("utf-8").split(" ")
        if len(header) != 3 or header[1] != "blob":
            raise RuntimeError(f"git cat-file 응답 이상: {path} {header}")
        size = int(header[2])
        start = header_end + 1
        out[path[len(SRC_PREFIX):]] = raw[start:start + size].decode("utf-8")
        cursor = start + size + 1
    return out


# ---------------------------------------------------------------- 모듈 색인


@dataclass
class ModuleInfo:
    name: str
    rel: str
    is_pkg: bool
    tree: ast.Module
    defs: Dict[str, ast.stmt] = field(default_factory=dict)
    assigns: Dict[str, ast.stmt] = field(default_factory=dict)
    aliases: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    star_sources: List[str] = field(default_factory=list)
    import_edges: Set[str] = field(default_factory=set)
    methods: Dict[str, Set[str]] = field(default_factory=dict)


def module_name(rel: str) -> str:
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(["auto_trade", *parts])


def resolve_relative(info: ModuleInfo, node: ast.ImportFrom) -> str:
    if node.level == 0:
        return node.module or ""
    base = info.name.split(".")
    if not info.is_pkg:
        base = base[:-1]
    if node.level > 1:
        base = base[: len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def build_index(sources: Dict[str, str]) -> Dict[str, ModuleInfo]:
    modules: Dict[str, ModuleInfo] = {}
    for rel, text in sources.items():
        name = module_name(rel)
        modules[name] = ModuleInfo(name, rel, rel.endswith("__init__.py"), ast.parse(text))
    for info in modules.values():
        for stmt in info.tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                info.defs[stmt.name] = stmt
                if isinstance(stmt, ast.ClassDef):
                    info.methods[stmt.name] = {
                        item.name for item in stmt.body
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    }
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                for target in targets:
                    for leaf in ast.walk(target):
                        if isinstance(leaf, ast.Name):
                            info.assigns.setdefault(leaf.id, stmt)
        for node in ast.walk(info.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    for i in range(1, len(parts) + 1):
                        if ".".join(parts[:i]) in modules:
                            info.import_edges.add(".".join(parts[:i]))
                    if alias.asname:
                        info.aliases[alias.asname] = ("mod", alias.name)
                    else:
                        info.aliases.setdefault(parts[0], ("mod", parts[0]))
            elif isinstance(node, ast.ImportFrom):
                base = resolve_relative(info, node)
                parts = base.split(".")
                for i in range(1, len(parts) + 1):
                    if ".".join(parts[:i]) in modules:
                        info.import_edges.add(".".join(parts[:i]))
                for alias in node.names:
                    if alias.name == "*":
                        info.star_sources.append(base)
                        continue
                    sub = f"{base}.{alias.name}"
                    if sub in modules:
                        info.import_edges.add(sub)
                        info.aliases[alias.asname or alias.name] = ("mod", sub)
                    else:
                        info.aliases[alias.asname or alias.name] = ("sym", base, alias.name)
    return modules


def resolve_name(
    modules: Dict[str, ModuleInfo], mod: str, name: str, depth: int = 0
) -> Optional[Tuple[str, ...]]:
    """``mod`` 안의 이름 ``name`` → ("sym", 정의 모듈, 이름) | ("mod", 모듈) | None(외부·지역)."""
    info = modules.get(mod)
    if info is None or depth > 20:
        return None
    if name in info.defs or name in info.assigns:
        return ("sym", mod, name)
    target = info.aliases.get(name)
    if target is not None:
        if target[0] == "mod":
            return target if target[1] in modules else None
        return resolve_name(modules, target[1], target[2], depth + 1)
    if f"{mod}.{name}" in modules:
        return ("mod", f"{mod}.{name}")
    for source in info.star_sources:
        found = resolve_name(modules, source, name, depth + 1)
        if found is not None:
            return found
    return None


# ---------------------------------------------------------------- 참조 그래프


def _strip_annotations(node: ast.AST) -> Iterable[ast.AST]:
    """주석(annotation) 하위 트리를 건너뛰고 나머지 노드를 낸다."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        for name, value in ast.iter_fields(current):
            if name in {"annotation", "returns"}:
                continue
            if isinstance(value, list):
                stack.extend(item for item in value if isinstance(item, ast.AST))
            elif isinstance(value, ast.AST):
                stack.append(value)


def _attr_chain(node: ast.Attribute) -> Optional[List[str]]:
    chain: List[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        chain.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    chain.append(current.id)
    return list(reversed(chain))


def unit_references(
    modules: Dict[str, ModuleInfo], mod: str, node: ast.AST
) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for item in _strip_annotations(node):
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load):
            found = resolve_name(modules, mod, item.id)
            if found and found[0] == "sym":
                refs.add((found[1], found[2]))
        elif isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Load):
            chain = _attr_chain(item)
            if not chain:
                continue
            found = resolve_name(modules, mod, chain[0])
            for attr in chain[1:]:
                if found is None or found[0] != "mod":
                    break
                found = resolve_name(modules, found[1], attr)
            if found and found[0] == "sym":
                refs.add((found[1], found[2]))
    return refs


def build_units(
    modules: Dict[str, ModuleInfo],
) -> Tuple[Dict[Tuple[str, str], Set[Tuple[str, str]]], Dict[str, Set[Tuple[str, str]]]]:
    """단위 → 참조 집합, 모듈 → 모듈 수준 실행문의 참조 집합."""
    units: Dict[Tuple[str, str], Set[Tuple[str, str]]] = defaultdict(set)
    module_level: Dict[str, Set[Tuple[str, str]]] = defaultdict(set)
    for mod, info in modules.items():
        for stmt in info.tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body_refs = unit_references(modules, mod, stmt)
                units[(mod, stmt.name)] |= body_refs
                if stmt.decorator_list:
                    deco_refs: Set[Tuple[str, str]] = set()
                    for deco in stmt.decorator_list:
                        deco_refs |= unit_references(modules, mod, deco)
                    module_level[mod] |= deco_refs
                    if any(ref[0].startswith("auto_trade.") for ref in deco_refs):
                        # 등록형 데코레이터 = import 시점에 정의를 레지스트리에 건다.
                        module_level[mod].add((mod, stmt.name))
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                value = stmt.value
                refs = unit_references(modules, mod, value) if value is not None else set()
                for target in targets:
                    for leaf in ast.walk(target):
                        if isinstance(leaf, ast.Name) and leaf.id != "__all__":
                            units[(mod, leaf.id)] |= refs
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            else:
                module_level[mod] |= unit_references(modules, mod, stmt)
    return units, module_level


def import_reachable(modules: Dict[str, ModuleInfo]) -> Set[str]:
    roots = {ROOT_MODULE} | {
        info.name for info in modules.values() if WEAPON_MANIFEST.fullmatch(info.rel)
    }
    reached: Set[str] = set()
    queue = deque(roots)
    while queue:
        mod = queue.popleft()
        if mod in reached or mod not in modules:
            continue
        reached.add(mod)
        parts = mod.split(".")
        queue.extend(".".join(parts[:i]) for i in range(1, len(parts)))
        queue.extend(modules[mod].import_edges)
    return reached


def symbol_reachable(
    modules: Dict[str, ModuleInfo],
    reached_modules: Set[str],
    units: Dict[Tuple[str, str], Set[Tuple[str, str]]],
    module_level: Dict[str, Set[Tuple[str, str]]],
) -> Tuple[Set[Tuple[str, str]], Dict[Tuple[str, str], Set[str]]]:
    """도달 단위 집합과 단위별 참조자(참조한 단위 표기) 사전."""
    roots: Set[Tuple[str, str]] = set()
    for mod in reached_modules:
        roots |= module_level.get(mod, set())
        if WEAPON_MANIFEST.fullmatch(modules[mod].rel) and "WEAPON" in modules[mod].assigns:
            roots.add((mod, "WEAPON"))
    referrers: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    reached: Set[Tuple[str, str]] = set()
    queue = deque(sorted(roots))
    for root in roots:
        referrers[root].add(f"{root[0]}:<module>")
    while queue:
        unit = queue.popleft()
        if unit in reached:
            continue
        reached.add(unit)
        for ref in units.get(unit, ()):
            if ref[0] != unit[0] or ref[1] != unit[1]:
                referrers[ref].add(f"{unit[0]}:{unit[1]}")
            if ref not in reached:
                queue.append(ref)
    return reached, referrers


# ---------------------------------------------------------------- 범위 심볼


def in_scope(rel: str) -> bool:
    return any(re.fullmatch(pattern, rel) for pattern in SCOPE_PATTERNS)


def public_constants(info: ModuleInfo) -> List[str]:
    return sorted(
        name for name in info.assigns
        if name.isupper() and not name.startswith("_") and name not in info.defs
    )


@dataclass(frozen=True)
class ScopeSymbol:
    rel: str
    name: str
    kind: str  # def | class | const
    reachable: bool


def collect_scope(
    modules: Dict[str, ModuleInfo], reached_units: Set[Tuple[str, str]]
) -> List[ScopeSymbol]:
    out: List[ScopeSymbol] = []
    for info in sorted(modules.values(), key=lambda item: item.rel):
        if not in_scope(info.rel):
            continue
        for name, stmt in info.defs.items():
            if name.startswith("_"):
                continue
            kind = "class" if isinstance(stmt, ast.ClassDef) else "def"
            out.append(ScopeSymbol(info.rel, name, kind, (info.name, name) in reached_units))
        for name in public_constants(info):
            out.append(ScopeSymbol(info.rel, name, "const", (info.name, name) in reached_units))
    return out


# ---------------------------------------------------------------- 처분표 파싱


@dataclass
class TableCheck:
    rows: int = 0
    disposed: Dict[str, Set[str]] = field(default_factory=lambda: defaultdict(set))
    const_modules: Set[str] = field(default_factory=set)
    symbol_verdicts: Dict[Tuple[str, str], str] = field(default_factory=dict)
    const_verdicts: Dict[str, str] = field(default_factory=dict)
    unknown_refs: List[str] = field(default_factory=list)
    bad_verdicts: List[str] = field(default_factory=list)
    golden_refs: Set[str] = field(default_factory=set)
    t_sources: Dict[str, str] = field(default_factory=dict)
    declared_sha: str = ""
    verdict_counts: Dict[str, int] = field(default_factory=lambda: defaultdict(int))


def _cells(line: str) -> List[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def read_table(modules: Dict[str, ModuleInfo]) -> TableCheck:
    text = STRATEGY_PATH.read_text(encoding="utf-8")
    start = text.find(f"\n{TABLE_HEADING}")
    if start < 0:
        raise SystemExit(f"STRATEGY.md에 '{TABLE_HEADING}' 절이 없다")
    body = text[start + 1:]
    stop = re.search(r"\n(### |## )", body[4:])
    section = body[: stop.start() + 4] if stop else body
    check = TableCheck()
    sha = re.search(r"legacy_git_sha\s*=\s*`?([0-9a-f]{40})", section)
    check.declared_sha = sha.group(1) if sha else ""
    by_rel = {info.rel: info for info in modules.values()}
    mode = ""
    for line in section.splitlines():
        if not line.startswith("|"):
            mode = ""
            continue
        cells = _cells(line)
        if cells[:4] == ["#", "모듈", "legacy symbol", "판정"]:
            mode = "disposition"
            continue
        if cells[:2] == ["T", "legacy source"]:
            mode = "tsource"
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if mode == "disposition":
            check.rows += 1
            module_tokens = re.findall(r"`([^`]+)`", cells[1])
            symbol_tokens = re.findall(r"`([^`]+)`", cells[2])
            verdict = cells[3].replace("*", "").strip()
            check.verdict_counts[verdict] += len(symbol_tokens)
            if verdict not in VERDICTS:
                check.bad_verdicts.append(f"row{check.rows}:{verdict}")
            if len(cells) > 6:
                check.golden_refs |= set(re.findall(r"`([a-z0-9_]+)`", cells[6]))
            if len(module_tokens) != 1 or module_tokens[0] not in by_rel:
                check.unknown_refs.append(f"row{check.rows}:module:{cells[1]}")
                continue
            info = by_rel[module_tokens[0]]
            for token in symbol_tokens:
                if token == CONST_TOKEN:
                    check.const_modules.add(info.rel)
                    check.const_verdicts.setdefault(info.rel, verdict)
                    continue
                head, _, method = token.partition(".")
                if head not in info.defs and head not in info.assigns:
                    check.unknown_refs.append(f"{info.rel}::{token}")
                    continue
                if method and method not in info.methods.get(head, set()):
                    check.unknown_refs.append(f"{info.rel}::{token}")
                    continue
                check.disposed[info.rel].add(head)
                if not method:
                    check.symbol_verdicts.setdefault((info.rel, head), verdict)
        elif mode == "tsource" and cells and re.fullmatch(r"T\d+", cells[0]):
            source = cells[1] if len(cells) > 1 else ""
            check.t_sources[cells[0]] = source
            for rel, symbol in re.findall(r"`([a-z_/]+\.py)::([A-Za-z_][A-Za-z0-9_]*)`", source):
                info = by_rel.get(rel)
                if info is None or (symbol not in info.defs and symbol not in info.assigns):
                    check.unknown_refs.append(f"{cells[0]}:{rel}::{symbol}")
    return check


# ---------------------------------------------------------------- 실행


def run(rev: str) -> Dict[str, object]:
    modules = build_index(load_sources(rev))
    reached_modules = import_reachable(modules)
    units, module_level = build_units(modules)
    reached_units, referrers = symbol_reachable(modules, reached_modules, units, module_level)
    scope = collect_scope(modules, reached_units)
    table = read_table(modules)
    reachable = [s for s in scope if s.reachable]
    undisposed = [
        f"{s.rel}::{s.name}" for s in reachable
        if not (
            s.name in table.disposed.get(s.rel, set())
            or (s.kind == "const" and s.rel in table.const_modules)
        )
    ]
    unreachable_undisposed = [
        f"{s.rel}::{s.name}" for s in scope
        if not s.reachable and not (
            s.name in table.disposed.get(s.rel, set())
            or (s.kind == "const" and s.rel in table.const_modules)
        )
    ]
    reachable_verdicts: Dict[str, int] = defaultdict(int)
    for s in reachable:
        verdict = table.symbol_verdicts.get((s.rel, s.name))
        if verdict is None and s.kind == "const":
            verdict = table.const_verdicts.get(s.rel)
        reachable_verdicts[verdict or "UNDISPOSED"] += 1
    t_missing = [t for t in T_IDS if not table.t_sources.get(t, "").strip(" -—")]
    golden_missing = sorted(
        ref for ref in table.golden_refs
        if ref in PRIMITIVE_CATALOG and not (GOLDEN_ROOT / ref / "cases.jsonl").is_file()
    )
    golden_unknown = sorted(ref for ref in table.golden_refs if ref not in PRIMITIVE_CATALOG)
    scope_modules = sorted({s.rel for s in scope} | {
        info.rel for info in modules.values() if in_scope(info.rel)
    })
    not_live_modules = sorted(
        rel for rel in scope_modules
        if not any(s.reachable for s in scope if s.rel == rel)
        and any(True for s in scope if s.rel == rel)
    )
    return {
        "legacy_git_sha": rev,
        "declared_sha": table.declared_sha,
        "scope_modules": len(scope_modules),
        "import_reachable_modules": sum(
            1 for info in modules.values() if in_scope(info.rel) and info.name in reached_modules
        ),
        "public_symbols": len(scope),
        "runtime_reachable": len(reachable),
        "not_reachable": len(scope) - len(reachable),
        "disposition_rows": table.rows,
        "disposed": len(reachable) - len(undisposed),
        "undisposed": undisposed,
        "unreachable_undisposed": unreachable_undisposed,
        "unknown_refs": table.unknown_refs,
        "bad_verdicts": table.bad_verdicts,
        "verdict_counts": dict(sorted(table.verdict_counts.items())),
        "reachable_verdicts": dict(sorted(reachable_verdicts.items())),
        "t_sources": table.t_sources,
        "t_sources_missing": t_missing,
        "golden_refs": sorted(table.golden_refs),
        "golden_missing": golden_missing,
        "golden_unknown": golden_unknown,
        "not_live_modules": not_live_modules,
        "symbols": [
            {
                "module": s.rel, "symbol": s.name, "kind": s.kind, "reachable": s.reachable,
                "referrers": sorted(
                    r for r in referrers.get((module_name(s.rel), s.name), set())
                )[:6],
            }
            for s in scope
        ],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--rev", default=LEGACY_GIT_SHA, help="감사할 커밋(기본 = 고정 legacy_git_sha)")
    parser.add_argument("--json", action="store_true", help="심볼별 도달성·참조자 JSON 출력")
    args = parser.parse_args(argv)
    report = run(args.rev)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    sha_mismatch = int(report["declared_sha"] != report["legacy_git_sha"])
    failures = (
        len(report["undisposed"]) + len(report["unknown_refs"]) + len(report["bad_verdicts"])
        + len(report["t_sources_missing"]) + len(report["golden_missing"])
        + len(report["golden_unknown"]) + sha_mismatch
    )
    for label in ("undisposed", "unknown_refs", "bad_verdicts", "t_sources_missing",
                  "golden_missing", "golden_unknown"):
        for item in report[label]:
            print(f"  {label}: {item}")
    print(
        "i30a_verdicts(runtime_reachable) "
        + " ".join(f"{key}={value}" for key, value in report["reachable_verdicts"].items())
    )
    print(
        "i30a_modules not_live(0 reachable symbols)="
        + (",".join(report["not_live_modules"]) or "-")
    )
    print(
        "i30a_disposition "
        f"legacy_git_sha={report['legacy_git_sha']} "
        f"scope_modules={report['scope_modules']} "
        f"public_symbols={report['public_symbols']} "
        f"runtime_reachable={report['runtime_reachable']} "
        f"disposed={report['disposed']} "
        f"undisposed={len(report['undisposed'])} "
        f"unreachable_undisposed={len(report['unreachable_undisposed'])} "
        f"unknown_refs={len(report['unknown_refs'])} "
        f"bad_verdicts={len(report['bad_verdicts'])} "
        f"t_sources_missing={len(report['t_sources_missing'])} "
        f"golden_missing={len(report['golden_missing'])} "
        f"sha_mismatch={sha_mismatch}"
    )
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
