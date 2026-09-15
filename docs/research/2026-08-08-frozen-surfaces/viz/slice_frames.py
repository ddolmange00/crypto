#!/usr/bin/env python3
"""애니메이션 행 균등분할 → 프레임 정규화(크기 일치) → 원형 토큰.

각 프레임을 내용물 bbox로 자동 트림한 뒤, 동일 정사각 캔버스에 같은 높이로
중앙정렬 → 포즈/오브젝트마다 원본 크기가 달라도 화면에서 일정하게 보인다.

사용:
  python3 viz/slice_frames.py <sheet.png> <agent_id> <x0> <y0> <x1> <y1> <N> [--keep 0,2,3,4]

  <x0..y1> = 애니메이션 행 밴드 (원본 픽셀)
  <N>      = 균등분할 프레임 수
  --keep   = 사용할 프레임 인덱스만 선택(오브젝트 프레임 제외용). 생략시 전부.

결과 → viz/assets/<agent_id>_f0.png, _f1.png ...
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
CANVAS = 320          # 최종 토큰 크기
CONTENT_H = 250       # 캐릭터를 맞출 목표 높이(정규화 기준)
DARK_SUM = 165        # 이 합(R+G+B) 이하 = 배경(어두움)으로 간주


def content_bbox(rgb: np.ndarray) -> tuple[int, int, int, int] | None:
    """어두운 배경을 제외한 내용물 bounding box."""
    bright = rgb.sum(axis=2)
    mask = bright > DARK_SUM
    # 가장자리 노이즈 억제: 열/행 합이 일정 이상인 구간만
    ys = np.where(mask.any(axis=1))[0]
    xs = np.where(mask.any(axis=0))[0]
    if len(xs) == 0 or len(ys) == 0:
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def circular_feather(img: Image.Image, inner: float = 0.62, outer: float = 0.98) -> Image.Image:
    size = img.size[0]
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    c = (size - 1) / 2.0
    r = np.sqrt((xx - c) ** 2 + (yy - c) ** 2) / (size / 2.0)
    a = np.clip((outer - r) / (outer - inner), 0.0, 1.0)
    arr = np.array(img).astype(np.float32)
    arr[:, :, 3] = arr[:, :, 3] * a
    return Image.fromarray(arr.astype(np.uint8))


def normalize_frame(crop: Image.Image) -> Image.Image:
    """내용물 트림 → 동일 높이로 스케일 → 정사각 중앙정렬 → 원형 페더."""
    rgba = crop.convert("RGBA")
    rgb = np.array(rgba)[:, :, :3].astype(np.int16)
    bb = content_bbox(rgb)
    if bb:
        rgba = rgba.crop(bb)
    # 목표 높이로 스케일(비율 유지)
    w, h = rgba.size
    scale = CONTENT_H / h
    nw, nh = max(1, int(w * scale)), CONTENT_H
    rgba = rgba.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    ox = (CANVAS - nw) // 2
    oy = (CANVAS - nh) // 2
    canvas.paste(rgba, (ox, oy), rgba)
    return circular_feather(canvas)


def main():
    a = sys.argv
    pos = [x for x in a[1:] if not x.startswith("--")]
    if len(pos) < 7:
        raise SystemExit(__doc__)
    sheet, agent_id = pos[0], pos[1]
    x0, y0, x1, y1, n = map(int, pos[2:7])
    keep = None
    for i, x in enumerate(a):
        if x == "--keep" and i + 1 < len(a):
            keep = set(int(k) for k in a[i + 1].split(","))

    im = Image.open(sheet).convert("RGBA")
    band = im.crop((x0, y0, x1, y1))
    bw = band.size[0]
    step = bw / n
    ASSETS.mkdir(parents=True, exist_ok=True)
    out_i = 0
    for i in range(n):
        if keep is not None and i not in keep:
            continue
        cell = band.crop((int(i * step), 0, int((i + 1) * step), band.size[1]))
        tok = normalize_frame(cell)
        dst = ASSETS / f"{agent_id}_f{out_i}.png"
        tok.save(dst)
        print(f"  f{out_i} <- cell{i} -> {dst.name}")
        out_i += 1
    print(f"총 {out_i} 프레임 생성")


if __name__ == "__main__":
    main()
