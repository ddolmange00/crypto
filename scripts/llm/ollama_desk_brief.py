#!/usr/bin/env python3
"""Ollama AI 데스크 해석 생산자 — 미장 스냅샷을 로컬 LLM 이 서사로 해석 (대표님 2026-07-23).

대시보드 'AI 데스크 해석'(dbBody) 패널을 채우는 생산자. 봇이 관측한 미장 실데이터(SPY/QQQ·VIX·
10Y·달러 변화율 + 다가오는 FOMC/CPI/NFP + 열린 포지션)를 재료로 Ollama(qwen2.5:14b)가
① 시장 국면(market_thesis) ② 미장→크립토 함의(us_impact_on_crypto — 봇 핵심 논지 '미국지수
관계성'과 정렬) ③ 이벤트 워치(event_watch) ④ 주의(caveats)를 **한국어**로 낸다.

⚠️ 관측/해석 전용 — 봇은 이 서사로 매매하지 않는다(대시보드=봇 거울: 봇 밖 LLM 해석은 '매매
미사용' 라벨로 격리). 미장 값은 봇 관측 그대로 인용, 서사만 LLM. 재판정 0.

결과는 dedicated store(``ollama_desk_brief.sqlite3``)에 단일 최신행 upsert, 대시보드가 mode=ro
직독한다(``_read_ollama_desk_brief`` → ``_build_desk_brief`` SSOT).

사용:
  python3 scripts/llm/ollama_desk_brief.py
  python3 scripts/llm/ollama_desk_brief.py --model qwen2.5:14b
주기 실행 = cron(예: 30분마다 — 시장 논지는 느리게 변한다).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

# dashboard.crypto_reader 재사용(미장 조립 SSOT — 중복 금지). 루트에서 실행 전제.
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_OLLAMA_URL = "http://localhost:11434/api/generate"
_STORE_NAME = "ollama_desk_brief.sqlite3"

_SYSTEM = (
    "You are a disciplined crypto-futures market DESK analyst. You are given the bot's own observed "
    "US-market snapshot (index proxies SPY/QQQ, VIX, 10Y yield, dollar — with % change), the upcoming "
    "US macro events (FOMC/CPI/NFP with D-day), and the bot's currently open positions. Write a SHORT "
    "desk read. The bot's core thesis is the US-index -> crypto relationship + event-driven direction, "
    "so anchor your read there. Judge from the given facts ONLY (no invented numbers). Produce FOUR "
    "Korean-only fields (한국어 전용, 한자·영어 문장 금지; 지수명 SPY/QQQ/VIX 약어는 허용):\n"
    " - market_thesis: 오늘 미장 국면 한두 문장(위험선호/회피, 지수·VIX·금리 종합).\n"
    " - us_impact_on_crypto: 이 미장 국면이 크립토(BTC/ETH 선물)에 주는 함의 한두 문장.\n"
    " - event_watch: 다가오는 매크로 이벤트 중 주시할 것 + 그 이유 한 문장(없으면 '임박 이벤트 없음').\n"
    " - caveats: 이 해석의 한계·주의 한 문장(관측 해석일 뿐 봇 매매 신호 아님을 포함).\n"
    "Each field <= 3 sentences. Return STRICT JSON only: {\"market_thesis\":\"...\","
    "\"us_impact_on_crypto\":\"...\",\"event_watch\":\"...\",\"caveats\":\"...\"}."
)


def _store_path(data_dir: Path) -> Path:
    return data_dir / _STORE_NAME


def _ensure_store(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS desk_brief ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"  # 단일 최신행
        "  market_thesis TEXT, us_impact_on_crypto TEXT, event_watch TEXT, caveats TEXT,"
        "  model TEXT, generated_at TEXT)"
    )
    return con


def _gather_facts(data_dir: Path) -> dict:
    from dashboard.crypto_reader import _build_macro_calendar, _build_market_brief
    from datetime import datetime, timezone

    mb = _build_market_brief(data_dir)
    us = mb.get("us_indices") or {}
    cal = _build_macro_calendar(datetime.now(timezone.utc))
    upcoming = [
        {"kind": e["kind"], "d_days": e["d_days"], "iso": e["iso"]}
        for e in (cal.get("events") or [])[:3]
    ]
    positions = _open_positions(data_dir)
    # us_indices 에서 서사에 필요한 스칼라만 추린다(regime dict 등 잡음 제거)
    us_slim = {
        k: v for k, v in us.items()
        if isinstance(v, (int, float, str)) and ("price" in k or "change_pct" in k or "level" in k)
    }
    return {"us_indices": us_slim, "upcoming": upcoming, "open_positions": positions}


def _open_positions(data_dir: Path) -> list[dict]:
    runtime = data_dir / "runtime.sqlite3"
    if not runtime.exists():
        return []
    try:
        rc = sqlite3.connect(f"{runtime.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        rows = rc.execute("SELECT symbol, side FROM shadow_account_positions").fetchall()
        rc.close()
    except sqlite3.Error:
        return []
    return [{"symbol": r[0], "side": r[1]} for r in rows]


def _call_ollama(model: str, facts: dict) -> dict:
    prompt = _SYSTEM + "\n\nSNAPSHOT:\n" + json.dumps(facts, ensure_ascii=False)
    body = json.dumps(
        {"model": model, "prompt": prompt, "stream": False, "format": "json",
         "options": {"temperature": 0.3}}
    ).encode()
    req = urllib.request.Request(_OLLAMA_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        payload = json.loads(resp.read())
    return json.loads(payload["response"])


def _now_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/auto_trade_runtime")
    ap.add_argument("--model", default="qwen2.5:14b")
    args = ap.parse_args()
    dd = Path(args.data_dir)

    facts = _gather_facts(dd)
    if not facts.get("us_indices"):
        print("미장 스냅샷 없음(macro_observations 축적 대기) — 데스크 해석 생략.")
        return 0
    print(f"Ollama({args.model}) 데스크 해석 생성 ...")
    r = _call_ollama(args.model, facts)
    con = _ensure_store(_store_path(dd))
    con.execute(
        "INSERT OR REPLACE INTO desk_brief VALUES (1,?,?,?,?,?,?)",
        (
            str(r.get("market_thesis") or "")[:1200],
            str(r.get("us_impact_on_crypto") or "")[:1200],
            str(r.get("event_watch") or "")[:800],
            str(r.get("caveats") or "")[:800],
            args.model, _now_iso(),
        ),
    )
    con.commit()
    con.close()
    print(f"완료: 데스크 해석 → {_store_path(dd)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
