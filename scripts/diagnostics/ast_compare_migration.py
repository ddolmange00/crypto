"""Wave 5 이주 AST-identical 대조 하니스 (flow_V2/08_infra_ops/plan.md §0 계약).

원본(git HEAD 의 구 경로) vs 이주본(워킹트리 신 경로)을 **Import/ImportFrom 전량 제거 후
AST dump 동일성**으로 대조 — "import-only diff + AST-identical" 계약의 집행부.
Wave 3 E1/Wave 4 L-B 스크래치 하니스(ast_compare.py)를 재사용 슬라이스가 많은 Wave 5 용으로
scripts/에 정식화(매 슬라이스 PAIRS 를 인자로 주입).

사용:
    python3 scripts/diagnostics/ast_compare_migration.py old_path1:new_path1 [old:new ...]
    # old = git HEAD 기준 경로(삭제됐어도 git show 로 읽음), new = 워킹트리 경로
종료코드: 0=전건 identical, 1=불일치 존재(파일별 verdict 출력).
"""
from __future__ import annotations

import ast
import subprocess
import sys

ROOT = "/Users/ljm/CRYPTO_PROJECT"


class StripImports(ast.NodeTransformer):
    def visit_Import(self, node):  # noqa: N802
        return None

    def visit_ImportFrom(self, node):  # noqa: N802
        return None


def normalized(src: str) -> str:
    tree = ast.parse(src)
    tree = StripImports().visit(tree)
    ast.fix_missing_locations(tree)
    return ast.dump(tree)


def git_head(path: str) -> str:
    out = subprocess.run(
        ["git", "-C", ROOT, "show", f"HEAD:{path}"],
        capture_output=True, text=True, check=True,
    )
    return out.stdout


def main(pairs: list[str]) -> int:
    if not pairs:
        print("usage: ast_compare_migration.py old_path:new_path [...]")
        return 2
    bad = 0
    for pair in pairs:
        old, new = pair.split(":", 1)
        try:
            old_src = git_head(old)
            with open(f"{ROOT}/{new}", encoding="utf-8") as f:
                new_src = f.read()
            same = normalized(old_src) == normalized(new_src)
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR  {old} -> {new}: {exc}")
            bad += 1
            continue
        print(f"{'IDENTICAL' if same else 'MISMATCH '}  {old} -> {new}")
        if not same:
            bad += 1
    print(f"-- {len(pairs) - bad}/{len(pairs)} identical --")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
