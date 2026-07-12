#!/usr/bin/env python3
"""배포 시 변경일지(build_id) 1줄 기록 — data/version_log.jsonl SSOT.

매매 row 는 write 시점의 current_build_id() 를 자동 stamp 하므로, 배포 직후 이 스크립트로
한 줄 남기면 이후 매매가 그 build_id 로 귀속된다 (어느 업데이트가 발전/퇴보인지 추적).

사용법:
    # build_id 자동 생성(v-YYYYMMDD-<letter>) + 요약만 작성
    python3 scripts/set_build.py "SEQ 임계 1.5→2.0 상향"

    # 변경된 설정 플래그 명시 (Phase 4 epoch 자동분류 입력)
    python3 scripts/set_build.py "Kelly fraction 0.5→0.4" --flags CRYPTO_KELLY_FRACTION

    # build_id 직접 지정
    python3 scripts/set_build.py "..." --id v-20260603-c

    # 현재 stamp 될 build_id 확인 / 최근 일지 보기
    python3 scripts/set_build.py --show
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from trade.learn.version_log import (  # noqa: E402
    append_version,
    current_build_id,
    load_version_log,
    suggest_build_id,
)
from trade.infra.common.time_utils import iso_now_kst  # noqa: E402


def _show() -> int:
    entries = load_version_log()
    print(f"current build_id (stamp 대상): {current_build_id()}")
    print(f"version_log 항목 수: {len(entries)}")
    for e in entries[-10:]:
        flags = ",".join(e.get("flags_changed") or []) or "-"
        print(f"  {e.get('build_id'):<16} {e.get('date'):<12} [{flags}] {e.get('note')}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="배포 변경일지(build_id) 1줄 기록")
    parser.add_argument("note", nargs="?", default="", help="한 줄 변경 요약")
    parser.add_argument("--id", dest="build_id", default="", help="build_id 직접 지정 (생략 시 자동)")
    parser.add_argument("--flags", default="", help="변경된 설정 플래그 (쉼표 구분)")
    parser.add_argument("--show", action="store_true", help="현재 build_id + 최근 일지 출력 후 종료")
    args = parser.parse_args(argv)

    if args.show:
        return _show()

    if not args.note.strip():
        parser.error("note(한 줄 요약)는 필수입니다. (--show 로 조회만 가능)")

    build_id = args.build_id.strip() or suggest_build_id(iso_now_kst()[:10])
    flags = [f.strip() for f in args.flags.split(",") if f.strip()]
    entry = append_version(build_id, args.note, flags)

    print("✅ 변경일지 기록 완료")
    print(f"  build_id : {entry['build_id']}  (이후 매매가 이 id 로 stamp 됨)")
    print(f"  date     : {entry['date']}")
    print(f"  flags    : {','.join(entry['flags_changed']) or '-'}")
    print(f"  note     : {entry['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
