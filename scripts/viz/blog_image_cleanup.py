#!/usr/bin/env python3
"""scripts/blog_image_cleanup.py — 블로그 이미지 retention 자동 정리

규칙:
- pipeline/blog/drafts/assets/ 하위의 날짜 폴더 (YYYY-MM-DD/)
- 7일 초과 폴더 → 삭제 (이미 발행되어 네이버 CDN으로 옮겨갔으므로 로컬 삭제 안전)

사용:
  python3 scripts/blog_image_cleanup.py            # dry-run
  python3 scripts/blog_image_cleanup.py --apply    # 실제 삭제
"""
import argparse
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ASSETS = ROOT / "pipeline" / "blog" / "drafts" / "assets"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RETENTION_DAYS = 7


def main() -> int:
    p = argparse.ArgumentParser(description="블로그 이미지 retention 정리")
    p.add_argument("--apply", action="store_true", help="실제 삭제 (없으면 dry-run)")
    p.add_argument("--retention", type=int, default=RETENTION_DAYS, help="보관 일수 (default 7)")
    args = p.parse_args()

    if not ASSETS.exists():
        print(f"❌ {ASSETS} 없음")
        return 1

    cutoff = date.today() - timedelta(days=args.retention)
    to_delete = []
    kept = []

    for sub in sorted(ASSETS.iterdir()):
        if not sub.is_dir():
            continue
        if not DATE_RE.match(sub.name):
            kept.append((sub.name, "비-날짜 폴더 (skip)"))
            continue
        try:
            folder_date = date.fromisoformat(sub.name)
        except Exception:
            kept.append((sub.name, "날짜 파싱 실패"))
            continue
        if folder_date < cutoff:
            size_kb = sum(f.stat().st_size for f in sub.rglob("*") if f.is_file()) // 1024
            to_delete.append((sub, size_kb))
        else:
            kept.append((sub.name, f"보관 ({(date.today() - folder_date).days}일 전)"))

    print(f"=== 블로그 이미지 retention ({args.retention}일) ===")
    print(f"cutoff: {cutoff.isoformat()} 이전 폴더 삭제 대상")
    print()
    print(f"📁 보관 ({len(kept)}건):")
    for name, reason in kept:
        print(f"   {name} — {reason}")
    print()
    print(f"🗑️ 삭제 대상 ({len(to_delete)}건):")
    total_kb = 0
    for sub, size_kb in to_delete:
        print(f"   {sub.name} — {size_kb} KB")
        total_kb += size_kb
    print(f"   소계: {total_kb} KB ({total_kb/1024:.1f} MB)")
    print()

    if not to_delete:
        print("✅ 삭제 대상 없음")
        return 0

    if not args.apply:
        print("ℹ️ dry-run 모드. --apply 추가하여 실제 삭제.")
        return 0

    for sub, _ in to_delete:
        try:
            shutil.rmtree(sub)
            print(f"   ✅ 삭제: {sub.name}")
        except Exception as e:
            print(f"   ❌ 실패: {sub.name} — {e}")
    print(f"\n총 {len(to_delete)}개 폴더, {total_kb} KB 정리 완료.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
