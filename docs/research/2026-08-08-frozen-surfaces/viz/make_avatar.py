#!/usr/bin/env python3
"""에이전트 캐릭터 크롭 → 원형 페더 토큰(투명 PNG) 변환기.

사용:
  python3 viz/make_avatar.py <입력PNG> <agent_id> [--feather 0.62]

<agent_id> = claude | codex | researcher | qa | review | deploy
결과 → viz/assets/<agent_id>.png  (서버가 자동으로 아바타에 적용)

배경 자동 키잉이 어려운(갈색-on-갈색) 목업 시트용:
어두운 사각 배경을 원형 마스크로 부드럽게 페이드 → 아바타 원과 자연스럽게 블렌딩.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
VALID = {"claude", "codex", "researcher", "qa", "review", "deploy"}


def remove_black_bg(img: Image.Image, tol: int = 40) -> Image.Image:
    """순수 검정(또는 거의 검정) 배경을 투명으로 제거. 테두리 flood-fill 방식."""
    from collections import deque
    img = img.convert("RGBA")
    arr = np.array(img).astype(np.int16)
    H, W = arr.shape[:2]
    rgb = arr[:, :, :3]
    visited = np.zeros((H, W), bool)
    bg = np.zeros((H, W), bool)
    q: deque = deque()
    for x in range(W):
        q.append((0, x)); q.append((H-1, x))
    for y in range(H):
        q.append((y, 0)); q.append((y, W-1))
    while q:
        y, x = q.popleft()
        if y < 0 or y >= H or x < 0 or x >= W or visited[y, x]:
            continue
        visited[y, x] = True
        px = rgb[y, x]
        bright = int(px[0]) + int(px[1]) + int(px[2])
        if bright < tol * 3:
            bg[y, x] = True
            for dy, dx in ((1,0),(-1,0),(0,1),(0,-1)):
                q.append((y+dy, x+dx))
    arr[bg, 3] = 0
    return Image.fromarray(arr.astype(np.uint8), "RGBA")


def make_token(src_path: str, agent_id: str, inner: float = 0.62,
               outer: float = 0.98, size: int = 320, out_name: str | None = None,
               remove_bg: bool = False) -> Path:
    base = (out_name or agent_id).split("_")[0]
    if base not in VALID:
        raise SystemExit(f"agent_id 는 {sorted(VALID)} 중 하나여야 함")
    img = Image.open(src_path).convert("RGBA")
    # 검정 배경 제거 옵션
    if remove_bg:
        img = remove_black_bg(img)
    w, h = img.size
    side = max(w, h)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ox = (side - w) // 2
    oy = (side - h) // 2
    canvas.paste(img, (ox, oy), img)
    canvas = canvas.resize((size, size), Image.LANCZOS)

    # 원형 페더 알파
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    cx = cy = (size - 1) / 2.0
    r = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / (size / 2.0)
    a = np.clip((outer - r) / (outer - inner), 0.0, 1.0)
    arr = np.array(canvas).astype(np.float32)
    arr[:, :, 3] = arr[:, :, 3] * a
    out = Image.fromarray(arr.astype(np.uint8))

    ASSETS.mkdir(parents=True, exist_ok=True)
    dst = ASSETS / f"{out_name or agent_id}.png"
    out.save(dst)
    return dst


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    feather = 0.62
    rmbg = "--rmbg" in sys.argv
    for i, a in enumerate(sys.argv):
        if a == "--feather" and i + 1 < len(sys.argv):
            feather = float(sys.argv[i + 1])
    if len(args) < 2:
        raise SystemExit(__doc__)
    out_name = args[1]
    dst = make_token(args[0], out_name, inner=feather, out_name=out_name, remove_bg=rmbg)
    print(f"저장: {dst}")


if __name__ == "__main__":
    main()
