#!/usr/bin/env python3
"""Build AppIcon.icns from AppIcon-1024.png (pure-Python PNG-in-ICNS).

iconutil on some macOS builds rejects otherwise-valid .iconset folders, so we
write the ICNS container directly. macOS 10.7+ accepts PNG payloads in icp*/ic0*
/ic1* OSTypes — verified via `sips`/`file` on the output.
"""
from __future__ import annotations

import io
import struct
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
MASTER = HERE / "AppIcon-1024.png"
ICNS = HERE / "AppIcon.icns"

# OSType → pixel size (PNG payloads). See Apple Icon Image format.
TYPES: list[tuple[bytes, int]] = [
    (b"icp4", 16),
    (b"icp5", 32),
    (b"icp6", 64),
    (b"ic07", 128),
    (b"ic08", 256),
    (b"ic09", 512),
    (b"ic10", 1024),
    (b"ic11", 32),   # 16@2x
    (b"ic12", 64),   # 32@2x
    (b"ic13", 256),  # 128@2x
    (b"ic14", 512),  # 256@2x
]


def build_icns(master_path: Path) -> bytes:
    master = Image.open(master_path).convert("RGBA")
    chunks: list[bytes] = []
    for ostype, px in TYPES:
        img = master.resize((px, px), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()
        length = 8 + len(png)
        chunks.append(ostype + struct.pack(">I", length) + png)
    body = b"".join(chunks)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main() -> int:
    if not MASTER.is_file():
        print(f"missing master: {MASTER}", file=sys.stderr)
        return 1
    data = build_icns(MASTER)
    ICNS.write_bytes(data)
    print(f"wrote {ICNS} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
