#!/usr/bin/env python3
"""R1 — ``auto_trade/`` 하위 패키지를 도메인 이름으로 옮기는 **멱등** 실행기.

RF1_brief (2026-09-14, 대표님 승인) 의 매핑 표를 그대로 집행한다. 동작 변경 0:
파일은 ``git mv`` 로 이력을 보존한 채 옮기고, 옛 import 경로는 ``_legacy_paths``
별칭 shim 이 **동일 모듈/클래스 객체**로 계속 돌려준다(복사본 금지 — durable
저장소에 박힌 ``module:qualname`` 문자열이 그대로 디코드돼야 한다).

실행:  python3 scripts/ops/refactor_move_packages.py [--dry-run]

멱등: 이미 옮겨진 파일은 건너뛰고, import 재작성 정규식은 새 이름에 다시 걸리지
않는다(``auto_trade\\.strategy\\b`` 는 ``auto_trade.strategies`` 를 매치하지 않는다).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "00_auto_trade" / "src" / "auto_trade"
TESTS = ROOT / "tests" / "auto_trade"

# ── 매핑 표 (RF0_brief 정본) ────────────────────────────────────────────────
#: 옛 패키지 → 새 패키지 (src 트리, 디렉터리 내용물을 통째로 옮긴다)
PACKAGE_MOVES: Tuple[Tuple[str, str], ...] = (
    ("observe", "market_data"),
    ("levels", "structure"),
    ("scenario", "setup"),
    ("execute", "execution"),
    ("manage", "position"),
    ("learn", "research/learn"),
    ("replay", "research/replay"),
    ("infra", "storage"),
    ("strategy", "strategies"),
)

#: 무기 → F1 ``family_id`` 폴더 (무기 폴더 내부 파일명은 불변 = R2 소관)
WEAPON_FAMILY: Dict[str, str] = {
    "A_pullback_swing": "trend_resume",
    "A5_htf_day_pullback": "trend_resume",
    "A6_breakdown_short_swing": "trend_resume",
    "C2_bear_continuation_swing": "trend_resume",
    "L3_trendline_bounce_day": "trend_resume",
    "B_breakout_day": "breakout",
    "BM1_momentum_burst_scalp": "breakout",
    "BM2_vol_contraction_scalp": "breakout",
    "BM3_day5m_transition_day": "breakout",
    "C1_topping_reversal_swing": "breakout",
    "L1_fvg_reclaim_day": "failed_auction",
    "S_sweep_reversal_swing": "failed_auction",
    "L2_naked_poc_magnet_scalp": "mean_reversion",
    "L4_scalp3m_mr_scalp": "mean_reversion",
    "R_gex_reversal_scalp": "mean_reversion",
    "RF1_band_fade_scalp": "mean_reversion",
    "RF3_crowd_fade_scalp": "crowding",
    "RF4_funding_fade_scalp": "crowding",
    "RF6_lsr_flat_funding_scalp": "crowding",
}

FAMILIES: Tuple[str, ...] = tuple(sorted(set(WEAPON_FAMILY.values())))

#: ``app/`` 루프 파일 정렬 (내용 분할 없음 = R2 소관)
APP_FILE_MOVES: Tuple[Tuple[str, str], ...] = (
    ("app/loops.py", "app/loops/cadence.py"),
    ("app/scan.py", "app/loops/scan_loop.py"),
    ("app/watch.py", "app/loops/watch_loop.py"),
)

#: tests 미러 (같은 이름으로 이동)
TEST_MOVES: Tuple[Tuple[str, str], ...] = (
    ("observe", "market_data"),
    ("levels", "structure"),
    ("scenario", "setup"),
    ("execute", "execution"),
    ("manage", "position"),
    ("learn", "research/learn"),
    ("replay", "research/replay"),
    ("infra", "storage"),
    ("strategy", "strategies"),
    ("weapons", "strategies/weapons"),
)

# ── import·경로 문자열 재작성 규칙 ─────────────────────────────────────────
# 순서 의존 없음: 각 패턴은 자기 출력에 다시 매치되지 않는다(\b 경계).
_DOTTED = (
    ("observe", "market_data"),
    ("levels", "structure"),
    ("scenario", "setup"),
    ("execute", "execution"),
    ("manage", "position"),
    ("learn", "research.learn"),
    ("replay", "research.replay"),
    ("infra", "storage"),
    ("strategy", "strategies"),
)
_SLASHED = (
    ("observe", "market_data"),
    ("levels", "structure"),
    ("scenario", "setup"),
    ("execute", "execution"),
    ("manage", "position"),
    ("learn", "research/learn"),
    ("replay", "research/replay"),
    ("infra", "storage"),
    ("strategy", "strategies"),
)


def _rules() -> Tuple[Tuple[re.Pattern, str], ...]:
    rules: List[Tuple[re.Pattern, str]] = []
    # 무기: 가장 구체적인 규칙이 먼저 걸려야 한다(auto_trade.weapons.<id>).
    for weapon, family in sorted(WEAPON_FAMILY.items()):
        rules.append(
            (re.compile(rf"auto_trade\.weapons\.{re.escape(weapon)}\b"),
             f"auto_trade.strategies.{family}.{weapon}")
        )
        rules.append(
            (re.compile(rf"auto_trade/weapons/{re.escape(weapon)}\b"),
             f"auto_trade/strategies/{family}/{weapon}")
        )
    # tests 미러의 weapons 패키지 (소스 무기 경로와 달리 한 폴더로 남는다)
    rules.append((re.compile(r"tests\.auto_trade\.weapons\b"), "tests.auto_trade.strategies.weapons"))
    rules.append((re.compile("tests/auto_trade/" + "weapons" + r"\b"), "tests/auto_trade/strategies/weapons"))
    for old, new in _DOTTED:
        rules.append((re.compile(rf"auto_trade\.{old}\b"), f"auto_trade.{new}"))
    for old, new in _SLASHED:
        rules.append((re.compile(rf"auto_trade/{old}\b"), f"auto_trade/{new}"))
    # app 루프 파일
    rules.append((re.compile(r"auto_trade\.app\.scan\b"), "auto_trade.app.loops.scan_loop"))
    rules.append((re.compile(r"auto_trade\.app\.watch\b"), "auto_trade.app.loops.watch_loop"))
    rules.append((re.compile(r"auto_trade/app/scan\.py\b"), "auto_trade/app/loops/scan_loop.py"))
    rules.append((re.compile(r"auto_trade/app/watch\.py\b"), "auto_trade/app/loops/watch_loop.py"))
    return tuple(rules)


REWRITE_RULES = _rules()

REWRITE_SUFFIXES = (".py", ".md", ".json", ".toml", ".js", ".cjs", ".mjs", ".txt", ".sh", ".ps1", ".bat")
#: 재작성 대상 트리 (pipeline/·flow_V2/ 등 이력 기록은 건드리지 않는다)
REWRITE_ROOTS: Tuple[str, ...] = (
    "00_auto_trade", "tests", "scripts", "dashboard", "utils", "ops", "viz",
    "config", "desktop", "docs", ".claude/rules", ".claude/hooks", ".claude/workflows",
)
REWRITE_FILES: Tuple[str, ...] = (
    "AGENTS.md", "ARCHITECTURE.md", "CLAUDE.md", "README.md", "ctl", "ctl.ps1", "ctl.bat",
    "01_flow_V3/PLAN.md",
)
REWRITE_GLOBS: Tuple[str, ...] = ("01_flow_V3/*/plan.md",)
SKIP_DIR_NAMES = {".git", "__pycache__", ".pytest_cache", ".venv", ".venv-win", "node_modules"}
#: 옛 이름을 **일부러** 들고 있는 파일 — 재작성에서 제외한다(멱등 재실행이 지우면 안 된다).
#: shim 본문·durable 디코더 allowlist·훅 접두어(신·구 병기)·무기 import 린트 픽스처.
REWRITE_EXCLUDE: Tuple[str, ...] = (
    "00_auto_trade/src/auto_trade/observe/__init__.py",
    "00_auto_trade/src/auto_trade/levels/__init__.py",
    "00_auto_trade/src/auto_trade/scenario/__init__.py",
    "00_auto_trade/src/auto_trade/execute/__init__.py",
    "00_auto_trade/src/auto_trade/manage/__init__.py",
    "00_auto_trade/src/auto_trade/learn/__init__.py",
    "00_auto_trade/src/auto_trade/replay/__init__.py",
    "00_auto_trade/src/auto_trade/infra/__init__.py",
    "00_auto_trade/src/auto_trade/strategy/__init__.py",
    "00_auto_trade/src/auto_trade/weapons/__init__.py",
    "00_auto_trade/src/auto_trade/app/scan.py",
    "00_auto_trade/src/auto_trade/app/watch.py",
    "00_auto_trade/src/auto_trade/position/evaluations.py",
    "scripts/diagnostics/safety_invariant_check.py",
    "scripts/diagnostics/impact_scope.py",
    "tests/auto_trade/app/test_composition.py",
)

# ── shim 본문 ──────────────────────────────────────────────────────────────
SHIM_HEADER = "# R1 (2026-09-14): 옛 경로 호환 shim — 한 릴리스 유지 후 제거한다.\n"


def _shim_package(old_pkg: str, new_pkg: str, exclude: Sequence[str] = ()) -> str:
    excl = ""
    if exclude:
        excl = ",\n    exclude=(" + ", ".join(repr(name) for name in exclude) + ",),"
    return (
        f'"""``auto_trade.{old_pkg}`` 는 ``auto_trade.{new_pkg}`` 로 옮겼다 (R1).\n\n'
        "이 모듈은 **같은 객체**를 돌려주는 별칭이다(복사본 아님): durable 원장·설정\n"
        "문자열에 박힌 옛 ``module:qualname`` 이 그대로 디코드돼야 한다.\n"
        '"""\n\n'
        + SHIM_HEADER
        + "from auto_trade._legacy_paths import alias_package\n\n"
        + f'alias_package(__name__, "auto_trade.{new_pkg}"{excl})\n'
    )


def _shim_module(old_mod: str, new_mod: str) -> str:
    return (
        f'"""``auto_trade.{old_mod}`` 는 ``auto_trade.{new_mod}`` 로 옮겼다 (R1)."""\n\n'
        + SHIM_HEADER
        + "from auto_trade._legacy_paths import alias_module\n\n"
        + f'alias_module(__name__, "auto_trade.{new_mod}")\n'
    )


def _shim_weapons() -> str:
    entries = "\n".join(
        f'    "{weapon}": "auto_trade.strategies.{family}.{weapon}",'
        for weapon, family in sorted(WEAPON_FAMILY.items())
    )
    return (
        '"""``auto_trade.weapons.<id>`` 는 ``auto_trade.strategies.<family>/<id>`` 로 옮겼다 (R1).\n\n'
        "무기별로 F1 ``family_id`` 폴더가 달라 접두어 하나로 접히지 않는다 — 무기 id →\n"
        "새 패키지 이름을 명시적으로 건다. 돌려주는 객체는 새 패키지와 **동일**하다.\n"
        '"""\n\n'
        + SHIM_HEADER
        + "from auto_trade._legacy_paths import alias_children\n\n"
        + "WEAPON_PACKAGES = {\n" + entries + "\n}\n\n"
        + "alias_children(__name__, WEAPON_PACKAGES)\n"
    )


# ── git 도우미 ─────────────────────────────────────────────────────────────
def run_git(args: Sequence[str], dry_run: bool) -> None:
    if dry_run:
        print("  [dry] git " + " ".join(args))
        return
    subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def _shim_paths() -> frozenset:
    """이동 후 옛 자리에 다시 쓰는 shim 파일들 — 재실행 때 다시 옮기면 안 된다."""
    paths = {SRC / old / "__init__.py" for old, _ in PACKAGE_MOVES}
    paths.add(SRC / "weapons" / "__init__.py")
    paths.add(SRC / "app" / "scan.py")
    paths.add(SRC / "app" / "watch.py")
    return frozenset(paths)


SHIM_PATHS = _shim_paths()


def git_mv(src: Path, dst: Path, dry_run: bool, moved: List[str]) -> None:
    if not src.exists():
        return
    if src in SHIM_PATHS and dst.exists():
        return  # 멱등: 이미 옮겼고 옛 자리에는 shim 만 있다
    if dst.exists():
        raise SystemExit(f"destination already exists: {dst}")
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
    run_git(["mv", str(src.relative_to(ROOT)).replace("\\", "/"),
             str(dst.relative_to(ROOT)).replace("\\", "/")], dry_run)
    moved.append(f"{src.relative_to(ROOT)} -> {dst.relative_to(ROOT)}")


def move_tree(src_dir: Path, dst_dir: Path, dry_run: bool, moved: List[str]) -> None:
    """``src_dir`` 의 내용물을 ``dst_dir`` 로 옮긴다 (dst 는 이미 README 만 있을 수 있다)."""
    if not src_dir.is_dir():
        return
    for entry in sorted(src_dir.iterdir()):
        if entry.name in SKIP_DIR_NAMES:
            continue
        git_mv(entry, dst_dir / entry.name, dry_run, moved)


# ── 단계 ───────────────────────────────────────────────────────────────────
def phase_move(dry_run: bool) -> List[str]:
    moved: List[str] = []
    for old, new in PACKAGE_MOVES:
        src_dir = SRC / old
        dst_dir = SRC / new
        if old == "strategy":
            # 평면 모듈만 strategies/ 루트로 (무기는 family 폴더로 따로 간다)
            if src_dir.is_dir():
                for entry in sorted(src_dir.glob("*.py")):
                    git_mv(entry, dst_dir / entry.name, dry_run, moved)
            continue
        move_tree(src_dir, dst_dir, dry_run, moved)
    # 무기 → strategies/<family>/<weapon>
    weapons_dir = SRC / "weapons"
    for weapon, family in sorted(WEAPON_FAMILY.items()):
        git_mv(weapons_dir / weapon, SRC / "strategies" / family / weapon, dry_run, moved)
    # app 루프 파일
    for old_rel, new_rel in APP_FILE_MOVES:
        git_mv(SRC / old_rel, SRC / new_rel, dry_run, moved)
    # tests 미러
    for old, new in TEST_MOVES:
        move_tree(TESTS / old, TESTS / new, dry_run, moved)
    return moved


def phase_init(dry_run: bool) -> List[str]:
    """새로 생긴 패키지의 ``__init__.py`` (없을 때만)."""
    created: List[str] = []
    targets = [
        (SRC / "research" / "__init__.py",
         '"""결과 분석·학습(learn) + 리플레이(replay) — R1 통합 패키지."""\n'),
        (SRC / "app" / "loops" / "__init__.py",
         '"""앱 루프 — 케이던스 프리미티브(cadence) + 레인별 틱 모듈."""\n\n'
         "from auto_trade.app.loops.cadence import (\n"
         "    DEFAULT_CONSECUTIVE_FAILURE_BUDGET,\n"
         "    CadencedLoop,\n"
         "    LoopEscalation,\n"
         "    LoopPolicy,\n"
         ")\n\n"
         '__all__ = [\n'
         '    "DEFAULT_CONSECUTIVE_FAILURE_BUDGET",\n'
         '    "CadencedLoop",\n'
         '    "LoopEscalation",\n'
         '    "LoopPolicy",\n'
         "]\n"),
        (TESTS / "research" / "__init__.py", ""),
    ]
    for family in FAMILIES:
        targets.append((SRC / "strategies" / family / "__init__.py",
                        f'"""{family} 계열 무기 패키지 (F1 family_id)."""\n'))
    for path, body in targets:
        if path.exists():
            continue
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        created.append(str(path.relative_to(ROOT)))
    return created


def _rewrite_targets() -> Iterable[Path]:
    # 이 파일 자신은 제외한다: 매핑 표의 문자열 리터럴이 자기 규칙에 재작성돼 규칙이
    # 무력화된다(2026-09-14 1차 실행에서 실제로 발생).
    seen = {Path(__file__).resolve()}
    for rel in REWRITE_ROOTS:
        base = ROOT / rel
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in path.parts):
                continue
            if path.suffix.lower() not in REWRITE_SUFFIXES:
                continue
            if path.relative_to(ROOT).as_posix() in REWRITE_EXCLUDE:
                continue
            if path not in seen:
                seen.add(path)
                yield path
    for rel in REWRITE_FILES:
        path = ROOT / rel
        if path.is_file() and path not in seen:
            seen.add(path)
            yield path
    for pattern in REWRITE_GLOBS:
        for path in ROOT.glob(pattern):
            if path.is_file() and path not in seen:
                seen.add(path)
                yield path


def phase_rewrite(dry_run: bool) -> List[str]:
    changed: List[str] = []
    for path in _rewrite_targets():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        updated = text
        for pattern, replacement in REWRITE_RULES:
            updated = pattern.sub(replacement, updated)
        if updated != text:
            if not dry_run:
                path.write_text(updated, encoding="utf-8")
            changed.append(str(path.relative_to(ROOT)).replace("\\", "/"))
    return changed


def phase_shims(dry_run: bool) -> List[str]:
    written: List[str] = []
    specs: List[Tuple[Path, str]] = []
    for old, new in PACKAGE_MOVES:
        dotted_new = new.replace("/", ".")
        exclude = FAMILIES if old == "strategy" else ()
        specs.append((SRC / old / "__init__.py", _shim_package(old, dotted_new, exclude)))
    specs.append((SRC / "weapons" / "__init__.py", _shim_weapons()))
    specs.append((SRC / "app" / "scan.py", _shim_module("app.scan", "app.loops.scan_loop")))
    specs.append((SRC / "app" / "watch.py", _shim_module("app.watch", "app.loops.watch_loop")))
    for path, body in specs:
        if path.exists() and path.read_text(encoding="utf-8") == body:
            continue
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        written.append(str(path.relative_to(ROOT)).replace("\\", "/"))
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    moved = phase_move(args.dry_run)
    created = phase_init(args.dry_run)
    # 재작성이 먼저다: shim 본문에는 옛 이름이 리터럴로 들어가므로 재작성 패스가 그 이름을
    # 새 이름으로 바꿔 버리면 안내문이 "X 는 X 로 옮겼다" 가 된다(2026-09-14 1차 실행 실측).
    changed = phase_rewrite(args.dry_run)
    shims = phase_shims(args.dry_run)

    print(f"moved:   {len(moved)}")
    for line in moved:
        print(f"  {line}")
    print(f"created: {len(created)}")
    for line in created:
        print(f"  {line}")
    print(f"shims:   {len(shims)}")
    for line in shims:
        print(f"  {line}")
    print(f"rewrote: {len(changed)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
