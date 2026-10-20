"""Desk news feed — collect → classify → `data/runtime_v3/deskfeed/news.json` (STRATEGY D-41: news is low weight,
display only; nothing here feeds an engine decision).

One `--once` run, self-throttled (skips while news.json is younger than THROTTLE_S), single-instance (OS lock):
  1. `python -m crypto_etl text collect` (official RSS + Finnhub when FINNHUB_API_KEY is in env or `.env`; the key
     is passed to the child env only, never printed).
  2. prune `data/lake/text/raw_events.v1.json` to RAW_KEEP_DAYS by `received_at_us` (no store-contract entry, no
     runtime reader; whole-file rewrite each collect, so it must not grow forever).
     The outbox (`data/exchange_v3/semantic/outbox/<YYYY-MM>.jsonl`) is NOT pruned here: it is storage-policy store
     `n` (SOR_PERMANENT, append-only, monthly sealing by `crypto-runtime maintain`).
  3. `python -m crypto_semantic classify` on at most MAX_CLASSIFY newest unclassified rows of the display window,
     bounded by CLASSIFY_TIMEOUT_S — only when Ollaya (127.0.0.1:11435) answers a TCP connect. Ollaya down → skip:
     the classifier would otherwise write a permanent FALLBACK(TIMEOUT) row per item (the outbox skips any known
     input_hash forever), burning those items for when the model comes back.
  4. join raw rows ↔ outbox by input_hash and write news.json atomically (tmp + replace). Unclassified items are
     included with direction null so the panel is never empty when the model is down.
Never raises out; any failure keeps the previous news.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LAKE = ROOT / "data" / "lake"
RAW = LAKE / "text" / "raw_events.v1.json"
RAW_SCHEMA = "crypto.v3.text_raw_events.v1"
OUTBOX = ROOT / "data" / "exchange_v3" / "semantic" / "outbox"
OUTBOX_SCHEMA = "crypto.v3.classification_outbox.v1"
NEWS = ROOT / "data" / "runtime_v3" / "deskfeed" / "news.json"
LOCK = NEWS.with_suffix(".lock")
PY_SRC = ROOT / "python" / "src"
V3_PY = ROOT / "python" / ".venv" / "Scripts" / "python.exe"

# Owner request 2026-10-21 (desk news panel): refresh ≤ every 15 min, last 48h, ≤ 60 items, raw store 30 days.
THROTTLE_S = 15 * 60
WINDOW_S = 48 * 3600
MAX_ITEMS = 60
RAW_KEEP_DAYS = 30
# `# unverified initial` — per-run classifier budget (Ollaya ~tens of ms/item; Ollama escalation up to 120 s/item).
MAX_CLASSIFY = 20
CLASSIFY_TIMEOUT_S = 300
COLLECT_TIMEOUT_S = 150
OLLAYA_ADDR = ("127.0.0.1", 11435)

DIRECTION = {"POSITIVE": "long", "NEGATIVE": "short", "MIXED": "neutral", "UNCLEAR": "neutral"}


def log(msg: str) -> None:
    print(f"[news-feed] {msg}", flush=True)


# ---------- pure mapping (tested) ----------

def classifier_text(row: dict[str, Any]) -> str:
    """Exactly the text `crypto_semantic.__main__.run_classify` hashes."""
    return f"{row.get('headline', '')}. {row.get('summary', '')}".strip()


def compute_input_hash(row: dict[str, Any]) -> str:
    """Mirror of `crypto_semantic.outbox.compute_input_hash(source_id, event_id, text)`."""
    return hashlib.sha256(f"{row['source_id']}|{row['event_id']}|{classifier_text(row)}".encode("utf-8")).hexdigest()


def index_outbox(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """input_hash → envelope; a later row for the same hash wins (file then line order)."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        env = row.get("envelope") or {}
        if env.get("input_hash"):
            out[env["input_hash"]] = env
    return out


def build_item(row: dict[str, Any], env: dict[str, Any] | None) -> dict[str, Any]:
    cls = (env or {}).get("classification") if (env or {}).get("validation_status") == "VALID" else None
    conf = cls.get("confidence") if cls else None
    affected = cls.get("affected") if cls else None
    return {
        "id": row["event_id"],
        "at": int(row["published_at_us"]) // 1_000_000,
        "source": row["source_id"],
        "title": row.get("headline") or "",
        "title_ko": None,  # no stage of this pipeline produces Korean text (laya = enums, Ollama reasoning = EN)
        "symbols": list(affected) if affected else list(row.get("instrument_ids") or []),
        "direction": DIRECTION.get(cls["direction"]) if cls else None,
        "risk": cls.get("risk") if cls else None,
        "magnitude": cls.get("magnitude") if cls else None,
        "horizon": cls.get("horizon") if cls else None,
        "confidence": round(int(conf) / 1e8, 3) if conf is not None else None,
        "event_kind": cls.get("event_kind") if cls else None,
        "status": (env or {}).get("validation_status"),  # VALID | FALLBACK | None (not classified yet)
        "url": row.get("url") or None,
    }


def window_rows(raw_rows: list[dict[str, Any]], now_s: float) -> list[dict[str, Any]]:
    """Rows published in the last WINDOW_S (future-dated rows clamp in), newest first."""
    cut_us = (now_s - WINDOW_S) * 1_000_000
    rows = [r for r in raw_rows if r.get("published_at_us") is not None and r["published_at_us"] >= cut_us]
    rows.sort(key=lambda r: (r["published_at_us"], r["event_id"]), reverse=True)
    return rows


def build_news(raw_rows: list[dict[str, Any]], outbox_rows: list[dict[str, Any]], now_s: float) -> dict[str, Any]:
    by_hash = index_outbox(outbox_rows)
    items = [build_item(r, by_hash.get(compute_input_hash(r))) for r in window_rows(raw_rows, now_s)[:MAX_ITEMS]]
    return {"at": int(now_s), "items": items}


def prune_raw(document: dict[str, Any], now_s: float) -> tuple[dict[str, Any], int]:
    cut_us = (now_s - RAW_KEEP_DAYS * 86400) * 1_000_000
    events = document.get("events") or []
    kept = [r for r in events if r.get("received_at_us", 0) >= cut_us]
    return {**document, "events": kept}, len(events) - len(kept)


# ---------- IO ----------

def read_raw() -> dict[str, Any]:
    if not RAW.exists():
        return {"schema": RAW_SCHEMA, "events": []}
    return json.loads(RAW.read_text(encoding="utf-8"))


def read_outbox() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not OUTBOX.is_dir():
        return rows
    for path in sorted(OUTBOX.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue  # torn last line of a killed append; the next append starts a fresh line
            if row.get("schema") == OUTBOX_SCHEMA:
                rows.append(row)
    return rows


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_raw(document: dict[str, Any]) -> None:
    """Same canonical bytes as `crypto_etl.macro_calendar.write_canonical_json` (sorted keys, compact, LF)."""
    write_atomic(RAW, (json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))


def child_python() -> str:
    return str(V3_PY) if V3_PY.exists() else sys.executable


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PY_SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    if not env.get("FINNHUB_API_KEY"):
        try:
            for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
                key, sep, value = line.strip().partition("=")
                if sep and key.strip().removeprefix("export ").strip() == "FINNHUB_API_KEY":
                    value = value.strip().strip('"').strip("'")
                    if value:
                        env["FINNHUB_API_KEY"] = value
                    break
        except OSError:
            pass
    return env


def run_child(args: list[str], timeout_s: float) -> tuple[int | None, str]:
    try:
        out = subprocess.run([child_python(), *args], cwd=ROOT, env=child_env(), capture_output=True,
                             timeout=timeout_s, check=False)
        text = (out.stdout + out.stderr).decode("utf-8", "replace")
        return out.returncode, text
    except subprocess.TimeoutExpired:
        return None, f"timeout after {timeout_s:.0f}s"
    except OSError as error:
        return None, f"spawn failed: {error}"


def ollaya_up() -> bool:
    try:
        with socket.create_connection(OLLAYA_ADDR, timeout=2):
            return True
    except OSError:
        return False


def step_collect() -> None:
    code, text = run_child(["-m", "crypto_etl", "text", "collect", "--lake-root", str(LAKE)], COLLECT_TIMEOUT_S)
    try:
        doc = json.loads(text[text.index("{"):text.rindex("}") + 1])
        log(f"collect rc={code} new={doc.get('new_rows')} fetched={doc.get('fetched')} errors={doc.get('errors')} "
            f"finnhub={doc.get('finnhub_key_present')}")
    except ValueError:
        log(f"collect rc={code}: {text.strip()[-300:]}")


def step_prune(now_s: float) -> None:
    document = read_raw()
    if document.get("schema") != RAW_SCHEMA:
        log(f"raw schema {document.get('schema')!r} — prune skipped")
        return
    pruned, dropped = prune_raw(document, now_s)
    if dropped:
        write_raw(pruned)
        log(f"raw pruned {dropped} rows older than {RAW_KEEP_DAYS}d")


def step_classify(now_s: float, max_items: int) -> None:
    if not ollaya_up():
        log(f"classify skipped: Ollaya not reachable at {OLLAYA_ADDR[0]}:{OLLAYA_ADDR[1]} (items stay unclassified)")
        return
    known = set(index_outbox(read_outbox()))
    todo = [r for r in window_rows(read_raw().get("events") or [], now_s)
            if classifier_text(r) and compute_input_hash(r) not in known][:max_items]
    if not todo:
        log("classify: nothing new")
        return
    scratch = Path(tempfile.gettempdir()) / "crypto_news_feed"
    scratch.mkdir(parents=True, exist_ok=True)
    batch = scratch / f"batch_{os.getpid()}.json"
    try:
        batch.write_text(json.dumps(todo, ensure_ascii=False), encoding="utf-8")
        code, text = run_child(["-m", "crypto_semantic", "classify", "--input", str(batch), "--out", str(OUTBOX)],
                               CLASSIFY_TIMEOUT_S)
        log(f"classify rc={code} batch={len(todo)}: {' '.join(text.split())[-300:]}")
    finally:
        batch.unlink(missing_ok=True)


def acquire_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def run_once(force: bool, max_classify: int) -> None:
    now_s = time.time()
    if not force and NEWS.exists() and now_s - NEWS.stat().st_mtime < THROTTLE_S:
        log(f"skip: news.json {now_s - NEWS.stat().st_mtime:.0f}s old (< {THROTTLE_S}s)")
        return
    lock = acquire_lock()
    if lock is None:
        log("skip: another run holds the lock")
        return
    try:
        for name, step in (("collect", step_collect), ("prune", lambda: step_prune(now_s)),
                           ("classify", lambda: step_classify(time.time(), max_classify))):
            try:
                step()
            except Exception as error:  # noqa: BLE001 — one failed step must not blank the panel
                log(f"{name} failed: {type(error).__name__}: {error}")
        news = build_news(read_raw().get("events") or [], read_outbox(), time.time())
        write_atomic(NEWS, json.dumps(news, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        valid = sum(1 for i in news["items"] if i["status"] == "VALID")
        log(f"news.json {len(news['items'])} items ({valid} classified)")
    finally:
        lock.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="one collect→classify→write run (the only mode)")
    ap.add_argument("--force", action="store_true", help="ignore the 15-min throttle")
    ap.add_argument("--max-classify", type=int, default=MAX_CLASSIFY)
    args = ap.parse_args(argv)
    try:
        run_once(args.force, max(0, args.max_classify))
    except Exception as error:  # noqa: BLE001 — never raise out; previous news.json stays
        log(f"failed, previous news.json kept: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
