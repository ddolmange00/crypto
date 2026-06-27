#!/usr/bin/env python3
"""scripts/fetch_unsplash.py — CRYPTO_PROJECT 블로그팀 Unsplash 미디어 도구

사용:
  python3 scripts/fetch_unsplash.py --query "crypto trading dashboard" --out pipeline/blog/drafts/assets/photo1.jpg
  python3 scripts/fetch_unsplash.py --query "team workflow" --orientation landscape --out X.jpg

API 인증: .env 의 UNSPLASH_ACCESS_KEY
참조: pipeline/prompts/media_planner.md
무료 라이선스 (commercial 가능, 크레딧 권장)
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent.parent


def _load_env_key() -> str:
    """현재 디렉토리 또는 CRYPTO_PROJECT .env 에서 UNSPLASH_ACCESS_KEY 추출."""
    env_path = Path(".env")
    if not env_path.exists():
        env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if line.startswith("UNSPLASH_ACCESS_KEY="):
                return line.split("=", 1)[1].strip()
    return os.getenv("UNSPLASH_ACCESS_KEY", "")


def fetch(query: str, out: Path, orientation: str = "landscape") -> dict:
    key = _load_env_key()
    if not key:
        print("❌ UNSPLASH_ACCESS_KEY 미설정 (.env 또는 환경변수)", file=sys.stderr)
        sys.exit(2)

    # 1. 검색 API
    params = urllib.parse.urlencode({
        "query": query,
        "orientation": orientation,
        "per_page": 1,
        "client_id": key,
    })
    search_url = f"https://api.unsplash.com/search/photos?{params}"
    try:
        with urllib.request.urlopen(search_url, timeout=15) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        print(f"❌ 검색 실패: {e}", file=sys.stderr)
        sys.exit(3)

    results = data.get("results", [])
    if not results:
        print(f"❌ 결과 없음: query={query!r}", file=sys.stderr)
        sys.exit(4)

    photo = results[0]
    img_url = photo.get("urls", {}).get("regular")
    if not img_url:
        print(f"❌ 이미지 URL 없음", file=sys.stderr)
        sys.exit(5)

    # 2. 이미지 다운로드
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(img_url, timeout=30) as resp:
            out.write_bytes(resp.read())
    except Exception as e:
        print(f"❌ 다운로드 실패: {e}", file=sys.stderr)
        sys.exit(6)

    # 3. 크레딧 정보 (Unsplash 가이드라인)
    author = photo.get("user", {}).get("name", "Unknown")
    author_link = photo.get("user", {}).get("links", {}).get("html", "")
    download_url = photo.get("links", {}).get("download")

    # 4. Download tracking (Unsplash API guideline)
    if download_url:
        try:
            urllib.request.urlopen(f"{download_url}?client_id={key}", timeout=5)
        except Exception:
            pass

    return {
        "path": str(out),
        "size_bytes": out.stat().st_size,
        "author": author,
        "author_link": author_link,
        "photo_url": photo.get("links", {}).get("html"),
        "alt": photo.get("alt_description") or photo.get("description") or query,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Unsplash 무료 사진 다운로드")
    p.add_argument("--query", required=True, help="검색 키워드 (영문 권장)")
    p.add_argument("--out", required=True, help="저장 경로")
    p.add_argument("--orientation", default="landscape",
                   choices=["landscape", "portrait", "squarish"])
    args = p.parse_args()

    result = fetch(args.query, Path(args.out), args.orientation)
    print(f"✅ 다운로드: {result['path']} ({result['size_bytes']} bytes)")
    print(f"   작가: {result['author']} ({result['author_link']})")
    print(f"   원본: {result['photo_url']}")
    print(f"   alt: {result['alt'][:80]}")
    print()
    print("💡 블로그 글에 크레딧 표기 권장 (Unsplash 라이선스):")
    print(f"   *Photo by [{result['author']}]({result['author_link']}) on [Unsplash]({result['photo_url']})*")
    return 0


if __name__ == "__main__":
    sys.exit(main())
