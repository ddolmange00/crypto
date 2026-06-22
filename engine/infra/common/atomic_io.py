"""engine/infra/common/atomic_io.py — atomic JSON write SSOT (PIPELINE_RESTRUCTURE R1-4, 2026-06-13).

산재하던 atomic write(tmp + os.replace) 패턴을 단일 소스로. 스케줄러 write ↔ 봇 read 경합에서
부분쓰기(torn write) 방지가 목적. 호출부는 자기 기존 json 인자(indent/ensure_ascii/sort_keys)를
그대로 넘겨 **byte-identical 출력**을 보존한다(통합은 위치 통일이지 포맷 변경 아님).

⚠️ tmp 파일명·write 방식은 최종 파일 내용에 무관(replace 후 동일) → 기존 사이트들의 tmp 명명 변이는
출력에 영향 없음. parent mkdir(exist_ok)은 안전(이미 있으면 no-op).
⚠️ #16(미러스윕, #9 적발): tmp 명을 **pid-unique**(`{p}.{pid}.tmp`)로 — 다른 프로세스(CLI `--apply`
도구·외부 스크립트)가 같은 path 를 동시 기록할 때 공유 ".tmp" 를 서로 덮어써 torn write →
os.replace 가 손상 tmp 를 이동하는 cross-process race 차단. risk_engine._save_persisted_state(pid-unique)
하드닝 패턴과 정합. (os.replace last-writer-wins 은 상태파일 의미상 허용 — 각자 완전한 파일을 씀.)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def atomic_write_json(
    path: Any,
    data: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    trailing_newline: bool = False,
) -> None:
    """data 를 path 에 atomic(tmp→os.replace) JSON 기록. 호출부가 자기 기존 인자를 넘긴다.

    indent/ensure_ascii/sort_keys 는 기존 호출부의 json.dump 인자와 1:1 — 포맷 보존용.
    trailing_newline=True 면 json 뒤 "\\n" 1개 추가(`json.dumps(...)+"\\n"` 패턴 호출부 byte-identical, #17).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # pid-unique tmp: cross-process(예: CLI --apply ↔ 봇) 동시 기록 시 공유 tmp 덮어쓰기 손상 차단(#16).
    tmp = f"{str(p)}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys)
        if trailing_newline:
            f.write("\n")
    os.replace(tmp, str(p))


__all__ = ["atomic_write_json"]
