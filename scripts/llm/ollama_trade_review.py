#!/usr/bin/env python3
"""Ollama 매매 복기 생산자 — 청산된 매매를 로컬 LLM(기본 `ollama_client.DEFAULT_MODEL` = gemma4:12b, 2026-09-05 실측 교체)이 사후 채점 (대표님 2026-07-23).

대시보드 ⑥ AI 매매 복기 패널("Ollama 분석 대기")을 채우는 생산자. 봇이 이미 남긴 청산 사실
(exit_reviews verdict·regret·실현 net-R·markout + 엔진/레짐/스타일)을 **재료**로, Ollama 가 각
매매의 진입 품질(signal_quality_score 0~100)·청산 타이밍(exit_timing_score 0~100)·한 줄 소견을
낸다. 결과는 dedicated store(``ollama_reviews.sqlite3``)에 append/upsert 하고 대시보드가 mode=ro
직독한다(대시보드=봇 거울: 봇 값은 인용, LLM 해석은 "매매 미사용" 격리 라벨로 표시).

⚠️ 관측/표시 전용 — 매매 로직·파라미터·kill 에 절대 영향 없음(재판정 0). 실거래 차단 불변.

컨텍스트 계약(2026-08-17, §2-D L1): 이 생산자는 "지금 상태"를 쓰지 않는다 — 재료가 전부
**청산된 매매의 건별 사실**(exit_reviews 의 verdict·regret_kind·realized_net_r·markout_final_r +
그 포지션의 엔진/레짐)이고, 공유 컨텍스트 ``desk_data.llm_context`` 는 오늘 집계(closes/wins/
net_r_sum)만 담지 건별 markout 을 담지 않는다. 그래서 여기 추출을 유지한다 — 공유 조립에 없는
필드를 상상해 쓰지 않고, 있는 필드를 중복 조립하지도 않는다는 같은 규칙의 반대쪽 결론이다.

배치 1콜(모델 로드 비용 상각): 최근 N 매매를 한 프롬프트로 보내고 JSON 배열로 회수(format=json).

사용:
  python3 scripts/llm/ollama_trade_review.py                 # 최근 20건 복기
  python3 scripts/llm/ollama_trade_review.py --limit 40 --model gemma4:12b
  python3 scripts/llm/ollama_trade_review.py --data-dir data/auto_trade_runtime
주기 실행 = cron/슬로우워커(예: 10분마다). 미채점 매매만 새로 채점(이미 있는 position_id skip).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.llm.ollama_client import generate_json, ollama_model  # noqa: E402

_STORE_NAME = "ollama_reviews.sqlite3"

_SYSTEM = (
    "You are a disciplined crypto-futures trading reviewer. You are given already-closed trades with "
    "the bot's own recorded facts (verdict, regret_kind, realized R-multiple, post-exit markout R, "
    "engine, regime). For EACH trade, judge two things from the facts ONLY (do not invent prices):\n"
    " - signal_quality_score (0-100): how good the ENTRY setup looks given the engine/regime and how "
    "the trade actually developed (a winner that came from a clean setup scores high; a loser that "
    "reversed immediately scores low).\n"
    " - exit_timing_score (0-100): how well-timed the EXIT was. Use markout: a large POSITIVE post-exit "
    "markout (price kept going our way) = we exited TOO EARLY = low timing score; a negative markout "
    "(price reversed after we left) = good/decisive exit = high score. regret_kind 'premature_stop'/"
    "'missed_runner' = low exit timing; 'captured'/'correct_invalidation' = high.\n"
    "Also give a note (<=12 words) naming the single biggest lesson. The note MUST be written ONLY in "
    "Korean (한국어) — no Chinese characters (한자 금지), no English words. e.g. '추세 살아있는데 너무 일찍 "
    "청산' or '역추세 숏 — 진입 자체가 약함'. Return STRICT JSON only: "
    '{"reviews":[{"position_id":"...","signal_quality_score":0-100,"exit_timing_score":0-100,'
    '"note":"..."}]} — one object per input trade, same position_id.'
)


def _store_path(data_dir: Path) -> Path:
    return data_dir / _STORE_NAME


def _ensure_store(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS ollama_reviews ("
        "  position_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, engine TEXT, regime TEXT,"
        "  net_r REAL, verdict TEXT, regret_kind TEXT,"
        "  signal_quality_score REAL, exit_timing_score REAL, note TEXT,"
        "  model TEXT, closed_at TEXT, reviewed_at TEXT)"
    )
    return con


def _load_trades(data_dir: Path, limit: int) -> list[dict]:
    learning = data_dir / "learning.sqlite3"
    runtime = data_dir / "runtime.sqlite3"
    lc = sqlite3.connect(f"{learning.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    rc = sqlite3.connect(f"{runtime.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    cols = [c[1] for c in lc.execute("PRAGMA table_info(exit_reviews)")]
    rows = [
        dict(zip(cols, r))
        for r in lc.execute(
            "SELECT * FROM exit_reviews ORDER BY closed_at DESC LIMIT ?", (limit,)
        )
    ]
    trades = []
    for d in rows:
        pid = d["position_id"]
        sid = str(pid).split(":")[0]
        side = str(pid).split(":")[-1] if ":" in str(pid) else "?"
        eng = rc.execute(
            "SELECT strategy_id, regime FROM execution_order_facts WHERE scenario_id=? LIMIT 1",
            (sid,),
        ).fetchone()
        trades.append(
            {
                "position_id": pid,
                "symbol": d.get("symbol"),
                "side": side,
                "engine": eng[0] if eng else None,
                "regime": eng[1] if eng else None,
                "net_r": d.get("realized_net_r"),
                "verdict": d.get("verdict"),
                "regret_kind": d.get("regret_kind"),
                "markout_final_r": d.get("markout_final_r"),
                "closed_at": d.get("closed_at"),
            }
        )
    lc.close()
    rc.close()
    return trades


def _call_ollama(model: str, trades: list[dict]) -> dict:
    # facts-only view for the model (no prices — judge from R/verdict/markout)
    facts = [
        {
            "position_id": t["position_id"],
            "symbol": t["symbol"],
            "side": t["side"],
            "engine": t["engine"],
            "regime": t["regime"],
            "realized_r": round(t["net_r"], 3) if t["net_r"] is not None else None,
            "markout_r": round(t["markout_final_r"], 3) if t["markout_final_r"] is not None else None,
            "verdict": t["verdict"],
            "regret_kind": t["regret_kind"],
        }
        for t in trades
    ]
    prompt = _SYSTEM + "\n\nTRADES:\n" + json.dumps(facts, ensure_ascii=False)
    return generate_json(prompt, model=model, timeout=600.0, temperature=0.2)


def _clamp(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return 0.0 if f < 0 else 100.0 if f > 100 else f


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/auto_trade_runtime")
    # 최신 N 건 창 안에서 "미채점"만 채점한다. 기본 20 이면 스케줄러(30분)가 그 창 밖의 미채점 건을 영영
    # 건너뛴다(실측 2026-09-05: 09-02 XRP 롱 1건이 32/33 으로 남음). 비용은 미채점 건에만 들므로 창을 넓힌다.
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--model", default=ollama_model())
    ap.add_argument("--force", action="store_true", help="이미 채점된 것도 재채점")
    args = ap.parse_args()
    dd = Path(args.data_dir)

    con = _ensure_store(_store_path(dd))
    done = {r[0] for r in con.execute("SELECT position_id FROM ollama_reviews")}
    trades = _load_trades(dd, args.limit)
    todo = trades if args.force else [t for t in trades if t["position_id"] not in done]
    if not todo:
        con.close()
        print(f"복기 대상 없음 (최근 {len(trades)}건 모두 이미 채점됨).")
        return 0
    print(f"Ollama({args.model}) 배치 채점: {len(todo)}건 ...")

    scored = _call_ollama(args.model, todo)
    by_pid = {r.get("position_id"): r for r in (scored.get("reviews") or [])}
    now = _now_iso(dd)
    n = 0
    for t in todo:
        r = by_pid.get(t["position_id"])
        if not isinstance(r, dict):
            print(f"missing LLM response for {t['position_id']} — empty review not stored")
            continue
        signal_score = _clamp(r.get("signal_quality_score"))
        exit_score = _clamp(r.get("exit_timing_score"))
        if signal_score is None or exit_score is None:
            print(f"invalid LLM scores for {t['position_id']} — row not stored")
            continue
        con.execute(
            "INSERT OR REPLACE INTO ollama_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                t["position_id"], t["symbol"], t["side"], t["engine"], t["regime"],
                t["net_r"], t["verdict"], t["regret_kind"],
                signal_score, exit_score,
                str(r.get("note") or "")[:120],
                args.model, t["closed_at"], now,
            ),
        )
        n += 1
    con.commit()
    con.close()
    print(f"완료: {n}건 채점 → {_store_path(dd)}")
    return 0


def _now_iso(dd: Path) -> str:
    # reviewed_at = 최신 청산 관측 시각 근사(Date.now 미사용 원칙 대신 표준 시각 사용 — 표시 전용)
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
