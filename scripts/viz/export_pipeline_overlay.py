#!/usr/bin/env python3
"""Read-only live overlay export for docs/architecture/trading_pipeline_diagram.html.

Pulls scenario_queue / position_state / cooldown / pullback_queue /
funnel_events (tail) / paper ledger positions into a single snapshot JSON.
Does NOT touch bot runtime, brokers, kill_switch, or .env.

Usage (repo root):
  python3 scripts/viz/export_pipeline_overlay.py
  python3 scripts/viz/export_pipeline_overlay.py --embed
  python3 scripts/viz/export_pipeline_overlay.py --funnel-tail 5000

Rollback: delete docs/architecture/live_overlay_snapshot.json and re-run without
--embed, or restore HTML from git. No order/risk path changes.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data" / "state"
LEDGER = ROOT / "data" / "ledger"
# 2026-09-15: 출력 대상을 flow_V2 에서 docs/architecture 로 옮겼다.
# flow_V2/PIPELINE_FLOW_MAP.html 과 docs/architecture/trading_pipeline_diagram.html 은
# 내용이 완전히 같았고(md5 c14d154c…), flow_V2 는 2026-07-20 V3 cutover 로 은퇴한 폴더다.
OUT_JSON = ROOT / "docs" / "architecture" / "live_overlay_snapshot.json"
OUT_HTML = ROOT / "docs" / "architecture" / "trading_pipeline_diagram.html"
ARCH_HTML = OUT_HTML

# Marker pair for optional embed injection (keep unique in HTML).
EMBED_BEGIN = "/* __LIVE_SNAPSHOT_BEGIN__ */"
EMBED_END = "/* __LIVE_SNAPSHOT_END__ */"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            return default
        return json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        return {"_error": f"{path.name}: {exc}", "_default": default}


def _tail_jsonl(path: Path, n: int) -> list[dict[str, Any]]:
    if not path.exists() or n <= 0:
        return []
    try:
        # Efficient-ish tail for large funnel files.
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            block = 65536
            data = b""
            while size > 0 and data.count(b"\n") <= n:
                step = min(block, size)
                size -= step
                fh.seek(size)
                data = fh.read(step) + data
            lines = data.splitlines()[-n:]
        out: list[dict[str, Any]] = []
        for raw in lines:
            try:
                obj = json.loads(raw.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out
    except OSError:
        return []


def _summarize_funnel(events: list[dict[str, Any]]) -> dict[str, Any]:
    outcomes: Counter[str] = Counter()
    gates: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    by_symbol: Counter[str] = Counter()
    for e in events:
        outcomes[str(e.get("outcome") or "?")] += 1
        gates[str(e.get("gate") or "?")] += 1
        if e.get("reason"):
            reasons[str(e["reason"])] += 1
        if e.get("symbol"):
            by_symbol[str(e["symbol"])] += 1
    return {
        "n": len(events),
        "outcomes": outcomes.most_common(12),
        "gates": gates.most_common(16),
        "reasons": reasons.most_common(16),
        "symbols": by_symbol.most_common(12),
        "recent": events[-40:],
    }


def _norm_queue(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return [x for x in raw["items"] if isinstance(x, dict)]
    return []


def _norm_positions(raw: Any) -> list[dict[str, Any]]:
    """Flatten position_state or paper ledger into display rows."""
    rows: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        return rows

    # position_state.json: {"positions": {sym: {...}}}
    pos = raw.get("positions")
    if isinstance(pos, dict):
        for sym, rec in pos.items():
            if not isinstance(rec, dict):
                continue
            row = dict(rec)
            row.setdefault("symbol", sym)
            row["_source"] = "position_state"
            rows.append(row)
    elif isinstance(pos, list):
        for rec in pos:
            if isinstance(rec, dict):
                r = dict(rec)
                r["_source"] = "position_state"
                rows.append(r)

    # paper ledger may nest under same key or top-level dict of symbols
    if not rows and isinstance(raw.get("open_positions"), (dict, list)):
        op = raw["open_positions"]
        if isinstance(op, dict):
            for sym, rec in op.items():
                if isinstance(rec, dict):
                    r = dict(rec)
                    r.setdefault("symbol", sym)
                    r["_source"] = "ledger"
                    rows.append(r)
        else:
            for rec in op:
                if isinstance(rec, dict):
                    r = dict(rec)
                    r["_source"] = "ledger"
                    rows.append(r)

    return rows


def _stage_hints(queue: list[dict], positions: list[dict], funnel: dict) -> dict[str, Any]:
    """Map live state → pipeline stage pulse hints (UI only)."""
    states = Counter(str(q.get("state") or "?") for q in queue)
    watchish = sum(
        states[s]
        for s in (
            "WATCH",
            "APPROACH_CONFIRM",
            "RETESTING",
            "RECLAIMED",
        )
        if s in states
    )
    enterish = sum(states[s] for s in ("ENTER_1", "ENTER_2", "MANAGE") if s in states)
    n_pos = len(positions)
    n_pass = 0
    for k, v in funnel.get("outcomes") or []:
        if str(k) in ("pass", "allow", "ok"):
            n_pass += int(v)
    n_block = 0
    for k, v in funnel.get("outcomes") or []:
        if str(k) == "block":
            n_block += int(v)

    active: list[str] = []
    if watchish:
        active.append("05")  # scenario / queue wait
        active.append("07")  # entry waiting fire
    if enterish or n_pos:
        active.append("09")  # manage
        active.append("08")  # risk still on
    if n_block and not watchish and not n_pos:
        active.append("05")  # factory rejecting
    if n_pass:
        active.append("05")
    # unique preserve order
    seen: set[str] = set()
    ordered = []
    for a in active:
        if a not in seen:
            seen.add(a)
            ordered.append(a)
    return {
        "active_stage_ids": ordered,
        "queue_by_state": states.most_common(),
        "open_positions": n_pos,
        "funnel_pass": n_pass,
        "funnel_block": n_block,
    }


def build_snapshot(funnel_tail: int = 4000) -> dict[str, Any]:
    queue_raw = _read_json(STATE / "scenario_queue.json", [])
    pos_state = _read_json(STATE / "position_state.json", {})
    cooldown = _read_json(STATE / "scenario_cooldown.json", {})
    pullback = _read_json(STATE / "pullback_queue.json", [])
    paper = _read_json(LEDGER / "positions_paper.json", {})

    queue = _norm_queue(queue_raw)
    positions = _norm_positions(pos_state if isinstance(pos_state, dict) else {})
    # If meta empty, try paper ledger open positions
    if not positions and isinstance(paper, dict):
        positions = _norm_positions(paper)
        # paper broker format: positions may be empty while cash exists
        if not positions and isinstance(paper.get("positions"), dict):
            for sym, rec in paper["positions"].items():
                if isinstance(rec, dict) and rec:
                    r = dict(rec)
                    r.setdefault("symbol", sym)
                    r["_source"] = "paper_positions"
                    positions.append(r)

    funnel_events = _tail_jsonl(STATE / "funnel_events.jsonl", funnel_tail)
    funnel = _summarize_funnel(funnel_events)

    paper_meta: dict[str, Any] = {}
    if isinstance(paper, dict):
        paper_meta = {
            "cash_balance": paper.get("cash_balance"),
            "saved_at": paper.get("saved_at"),
            "resting_orders_n": len(paper.get("resting_orders") or {}),
            "filled_resting_n": len(paper.get("filled_resting") or {}),
            "open_positions_n": len(paper.get("positions") or {}),
        }

    cooldown_n = len(cooldown) if isinstance(cooldown, dict) and "_error" not in cooldown else 0
    pullback_items = _norm_queue(pullback)

    snap = {
        "generated_at": _now_iso(),
        "source": "scripts/viz/export_pipeline_overlay.py",
        "read_only": True,
        "paths": {
            "scenario_queue": str(STATE / "scenario_queue.json"),
            "position_state": str(STATE / "position_state.json"),
            "scenario_cooldown": str(STATE / "scenario_cooldown.json"),
            "pullback_queue": str(STATE / "pullback_queue.json"),
            "funnel_events": str(STATE / "funnel_events.jsonl"),
            "positions_paper": str(LEDGER / "positions_paper.json"),
        },
        "counts": {
            "queue": len(queue),
            "positions": len(positions),
            "cooldown": cooldown_n,
            "pullback": len(pullback_items),
            "funnel_tail": len(funnel_events),
        },
        "queue": queue,
        "positions": positions,
        "cooldown": cooldown if isinstance(cooldown, dict) else {},
        "pullback_queue": pullback_items,
        "paper": paper_meta,
        "funnel": funnel,
        "stage_hints": _stage_hints(queue, positions, funnel),
    }
    return snap


def write_snapshot(snap: dict[str, Any], path: Path = OUT_JSON) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def embed_into_html(snap: dict[str, Any], html_path: Path) -> bool:
    if not html_path.exists():
        return False
    text = html_path.read_text(encoding="utf-8")
    payload = json.dumps(snap, ensure_ascii=False, default=str)
    block = (
        f"{EMBED_BEGIN}\n"
        f"window.__LIVE_SNAPSHOT__ = {payload};\n"
        f"{EMBED_END}"
    )
    pat = re.compile(
        re.escape(EMBED_BEGIN) + r".*?" + re.escape(EMBED_END),
        re.DOTALL,
    )
    if pat.search(text):
        text = pat.sub(block, text)
    else:
        # inject before </script> of last main script or before </body>
        marker = "window.__LIVE_SNAPSHOT__ = null;"
        if marker in text:
            text = text.replace(
                marker,
                block + "\n// previous null placeholder replaced",
                1,
            )
        else:
            inject = f"<script>\n{block}\n</script>\n"
            if "</body>" in text:
                text = text.replace("</body>", inject + "</body>", 1)
            else:
                text += inject
    html_path.write_text(text, encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--funnel-tail", type=int, default=4000)
    ap.add_argument(
        "--embed",
        action="store_true",
        help="Embed snapshot into flow_V2/PIPELINE_FLOW_MAP.html (and architecture copy if present)",
    )
    ap.add_argument("--out", type=Path, default=OUT_JSON)
    args = ap.parse_args(argv)

    snap = build_snapshot(funnel_tail=max(100, args.funnel_tail))
    out = write_snapshot(snap, args.out)
    print(f"wrote {out.relative_to(ROOT)} counts={snap['counts']}")
    print(f"  stage_hints={snap['stage_hints']}")

    if args.embed:
        for hp in dict.fromkeys((OUT_HTML, ARCH_HTML)):  # 같은 경로면 한 번만 쓴다
            ok = embed_into_html(snap, hp)
            rel = hp.relative_to(ROOT) if hp.is_relative_to(ROOT) else hp
            print(f"  embed {'ok' if ok else 'skip'} {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
