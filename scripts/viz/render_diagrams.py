#!/usr/bin/env python3
"""scripts/render_diagrams.py — 블로그 초안의 Mermaid/Graphviz 블록 → PNG 자동 렌더링

사용:
  python3 scripts/render_diagrams.py pipeline/blog/drafts/YYYY-MM-DD_topic.md

동작:
1. 초안의 ```mermaid 블록 추출
2. mmdc (mermaid-cli) 또는 https://mermaid.ink (web fallback) 으로 PNG 렌더링
3. drafts/assets/{basename}_diagram_N.png 저장
4. 원본 마크다운의 mermaid 블록 옆에 `![Diagram N](assets/{basename}_diagram_N.png)` 임베드

선택 — Graphviz:
- ```dot 블록도 동일 처리 (dot CLI 필요)

참조: memory/feedback_blog_team.md
"""
import argparse
import base64
import re
import subprocess
import sys
import urllib.request
import zlib
from pathlib import Path


def _try_mmdc(mermaid_src: str, out_png: Path) -> bool:
    """mermaid-cli (mmdc) 시도. 실패 시 False."""
    try:
        tmp_mmd = out_png.with_suffix(".mmd")
        tmp_mmd.write_text(mermaid_src)
        r = subprocess.run(
            ["mmdc", "-i", str(tmp_mmd), "-o", str(out_png), "-b", "white"],
            capture_output=True, text=True, timeout=30,
        )
        tmp_mmd.unlink(missing_ok=True)
        return r.returncode == 0 and out_png.exists()
    except FileNotFoundError:
        return False
    except Exception as e:
        print(f"  [mmdc] 예외: {e}", file=sys.stderr)
        return False


_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def _try_kroki(mermaid_src: str, out_png: Path) -> bool:
    """Kroki.io POST API."""
    try:
        req = urllib.request.Request(
            "https://kroki.io/mermaid/png", data=mermaid_src.encode("utf-8"),
            headers={"Content-Type": "text/plain", "User-Agent": _UA},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        out_png.write_bytes(data)
        return out_png.stat().st_size > 100
    except Exception as e:
        print(f"  [kroki] 실패: {e}", file=sys.stderr)
        return False


def _try_mermaid_ink(mermaid_src: str, out_png: Path) -> bool:
    """mermaid.ink — pako 인코딩 + User-Agent."""
    try:
        compressed = zlib.compress(mermaid_src.encode("utf-8"), 9)
        encoded = base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
        req = urllib.request.Request(
            f"https://mermaid.ink/img/pako:{encoded}?type=png",
            headers={"User-Agent": _UA},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        out_png.write_bytes(data)
        return out_png.stat().st_size > 100
    except Exception as e:
        print(f"  [mermaid.ink] 실패: {e}", file=sys.stderr)
        return False


def _try_dot(dot_src: str, out_png: Path) -> bool:
    """graphviz dot CLI."""
    try:
        r = subprocess.run(
            ["dot", "-Tpng", "-o", str(out_png)],
            input=dot_src, capture_output=True, text=True, timeout=30,
        )
        return r.returncode == 0 and out_png.exists()
    except FileNotFoundError:
        return False
    except Exception as e:
        print(f"  [dot] 예외: {e}", file=sys.stderr)
        return False


def process_file(md_path: Path) -> int:
    """초안 1개 처리. 성공 렌더 수 반환."""
    if not md_path.exists():
        print(f"❌ 파일 없음: {md_path}", file=sys.stderr)
        return 0
    src = md_path.read_text()
    # 2026-05-18: 날짜별 서브폴더 (assets/YYYY-MM-DD/)
    # 파일명 prefix YYYY-MM-DD 추출, 없으면 today 사용
    import re as _re
    from datetime import date as _date
    m = _re.match(r"^(\d{4}-\d{2}-\d{2})", md_path.stem)
    day = m.group(1) if m else _date.today().isoformat()
    assets_dir = md_path.parent / "assets" / day
    assets_dir.mkdir(parents=True, exist_ok=True)
    basename = md_path.stem

    # Mermaid 블록 추출
    mermaid_pattern = re.compile(r"```mermaid\n(.*?)\n```", re.DOTALL)
    dot_pattern = re.compile(r"```dot\n(.*?)\n```", re.DOTALL)

    rendered = 0
    new_blocks = []
    last_end = 0

    for i, m in enumerate(mermaid_pattern.finditer(src), start=1):
        mermaid_src = m.group(1)
        out_png = assets_dir / f"{basename}_diagram_{i}.png"
        ok = _try_mmdc(mermaid_src, out_png) or _try_kroki(mermaid_src, out_png) or _try_mermaid_ink(mermaid_src, out_png)
        if ok:
            print(f"✅ Diagram {i}: {out_png.name}")
            rendered += 1
            embed = f"\n\n![Diagram {i}](assets/{day}/{out_png.name})\n"
            new_blocks.append((m.end(), embed))
        else:
            print(f"❌ Diagram {i}: 렌더 실패 (mmdc 또는 mermaid.ink 둘 다 실패)")

    # dot 블록도 같은 방식
    for j, m in enumerate(dot_pattern.finditer(src), start=1):
        dot_src = m.group(1)
        out_png = assets_dir / f"{basename}_dot_{j}.png"
        if _try_dot(dot_src, out_png):
            print(f"✅ Graphviz {j}: {out_png.name}")
            rendered += 1
            embed = f"\n\n![Graph {j}](assets/{day}/{out_png.name})\n"
            new_blocks.append((m.end(), embed))

    # 임베드 (블록 직후에 이미지 마크다운 삽입)
    if new_blocks:
        new_blocks.sort(reverse=True)
        out_src = src
        for pos, embed in new_blocks:
            if embed not in out_src:  # 중복 임베드 방지
                out_src = out_src[:pos] + embed + out_src[pos:]
        md_path.write_text(out_src)
        print(f"📝 임베드 갱신: {md_path}")

    return rendered


def main() -> int:
    p = argparse.ArgumentParser(description="블로그 초안 Mermaid/Graphviz 자동 렌더")
    p.add_argument("paths", nargs="+", help="초안 .md 파일 경로 (1개 이상)")
    args = p.parse_args()

    total = 0
    for path in args.paths:
        total += process_file(Path(path))

    print(f"\n=== 총 {total}개 다이어그램 렌더 완료 ===")
    return 0 if total > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
