#!/usr/bin/env python3
"""소셜·센티멘트 관측 피드 생산자 — 무키 공개 소스 fetch (대표님 2026-07-23, 품질 테스트용).

대시보드 '소셜 · 헤드라인 이벤트'(mbSocial) 패널을 채우는 **프로세스-밖 관측자**. 봇은 현재
소셜을 전혀 관측하지 않는다(V2 Nitter 는 불안정으로 purge). 대표님 결정 = "일단 대시보드에만
노출해 품질을 보고, 좋으면 그때 봇이 매매에 쓰게 한다"(observe-first → promote).

⚠️ 관측/표시 전용 — 봇 매매·파라미터·kill 에 **절대 영향 없음(매매 미사용)**. 대시보드=봇 거울:
봇이 아직 안 읽는 신호이므로 패널에 '매매 미사용 · 관측 참고' 라벨로 격리한다.

소스(무키·안정 — Reddit 은 OAuth 차단(403)이라 제외):
  ① Fear & Greed 지수 (alternative.me) — 크립토 군중 공포/탐욕 센티멘트 게이지(0~100).
  ② CoinGecko 트렌딩 (search/trending) — 검색 관심 상위 코인(= 군중 attention 소셜 신호).
소스별 fail-soft(하나 실패해도 나머지 저장).

사용:
  python3 scripts/social/fetch_social_feed.py
  python3 scripts/social/fetch_social_feed.py --data-dir data/auto_trade_runtime
주기 실행 = cron(예: 30분마다 — 센티멘트/트렌딩은 느리게 변한다).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.request
from pathlib import Path

_STORE_NAME = "social_observations.sqlite3"
_UA = "crypto-dashboard/1.0 (observation-only social feed)"
_FNG_URL = "https://api.alternative.me/fng/?limit=2"
_TRENDING_URL = "https://api.coingecko.com/api/v3/search/trending"


def _store_path(data_dir: Path) -> Path:
    return data_dir / _STORE_NAME


def _ensure_store(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS social_sentiment ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"  # 단일 최신행
        "  fng_value INTEGER, fng_class TEXT, fng_prev INTEGER, source TEXT, fetched_at TEXT)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS social_trending ("
        "  rank INTEGER PRIMARY KEY, symbol TEXT, name TEXT, market_cap_rank INTEGER, fetched_at TEXT)"
    )
    return con


def _get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _fetch_fng() -> dict | None:
    """Fear & Greed: data[0]=오늘, data[1]=어제(변화 계산용). 실패 시 None."""
    try:
        d = _get_json(_FNG_URL)
        rows = d.get("data") or []
        if not rows:
            return None
        today = rows[0]
        prev = rows[1] if len(rows) > 1 else {}
        return {
            "value": int(today["value"]),
            "classification": str(today.get("value_classification") or ""),
            "prev": int(prev["value"]) if prev.get("value") is not None else None,
        }
    except Exception as exc:  # noqa: BLE001 — 소스 실패는 fail-soft
        print(f"  [warn] Fear&Greed fetch 실패: {type(exc).__name__}: {exc}")
        return None


def _fetch_trending(limit: int = 10) -> list[dict]:
    """CoinGecko 트렌딩 상위 코인. 실패 시 빈 리스트."""
    try:
        d = _get_json(_TRENDING_URL)
        out = []
        for i, c in enumerate(d.get("coins") or []):
            item = c.get("item") or {}
            out.append(
                {
                    "rank": i + 1,
                    "symbol": str(item.get("symbol") or "").upper(),
                    "name": str(item.get("name") or ""),
                    "market_cap_rank": item.get("market_cap_rank"),
                }
            )
            if len(out) >= limit:
                break
        return out
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] CoinGecko 트렌딩 fetch 실패: {type(exc).__name__}: {exc}")
        return []


def _now_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/auto_trade_runtime")
    args = ap.parse_args()
    dd = Path(args.data_dir)

    print("소셜·센티멘트 피드 수집(무키 공개 소스) ...")
    fng = _fetch_fng()
    trending = _fetch_trending()
    if fng is None and not trending:
        print("두 소스 모두 실패 — 저장 생략(기존 값 보존).")
        return 0
    now = _now_iso()
    con = _ensure_store(_store_path(dd))
    if fng is not None:
        con.execute(
            "INSERT OR REPLACE INTO social_sentiment VALUES (1,?,?,?,?,?)",
            (fng["value"], fng["classification"], fng["prev"], "alternative.me", now),
        )
        print(f"  Fear&Greed: {fng['value']} ({fng['classification']})"
              + (f" · 어제 {fng['prev']}" if fng["prev"] is not None else ""))
    if trending:
        con.execute("DELETE FROM social_trending")  # 전체 교체(최신 트렌딩만 유지)
        con.executemany(
            "INSERT INTO social_trending VALUES (?,?,?,?,?)",
            [(t["rank"], t["symbol"], t["name"], t["market_cap_rank"], now) for t in trending],
        )
        print(f"  트렌딩 {len(trending)}건: {', '.join(t['symbol'] for t in trending[:6])}")
    con.commit()
    con.close()
    print(f"완료 → {_store_path(dd)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
