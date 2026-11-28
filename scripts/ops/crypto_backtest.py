"""Desk backtests — queued requests → `crypto-runtime perf replay --single` → results the desk reads.

Store (ARCHITECTURE §3-2 row ab): `data/runtime_v3/desk_backtests/{requests/<id>.json, runs/<id>.json}`.
  requests/  written by crypto-surface `POST /api/v1/requests/backtest` (validated, queue ≤ 3), removed when run.
  runs/      one result per run (request, command, binary/registry sha256, summary without the bounded package trace
             rows), newest 50 kept.
The desk index is `data/runtime_v3/deskfeed/backtests.json`, one run's chart file `deskfeed/bt/<id>.json` (row z):
equity curve (engine account read hourly and at every fill/campaign step), campaigns (open/close/stop rows with
their fills) and the run's lake bars per symbol. Runs under python/.venv (polars reads the lake).

Verbs:
  drain   commander job `crypto-backtest-runner` (every minute): if nothing runs, start the oldest request detached.
  run     worker: one request → replay (BELOW_NORMAL) → result → index. A replay is internal shadow evaluation only;
          it changes no operating authority and writes no order anywhere.
  index   rebuild backtests.json (also imports the earlier recorded runs under pipeline/results as history).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "data" / "runtime_v3" / "desk_backtests"
REQ, RUNS = BASE / "requests", BASE / "runs"
LOCK = BASE / "worker.lock"
INDEX = ROOT / "data" / "runtime_v3" / "deskfeed" / "backtests.json"
DETAIL = ROOT / "data" / "runtime_v3" / "deskfeed" / "bt"
LAKE = ROOT / "data" / "lake" / "binance_um"
DIGITS = {"BTC": 1, "ETH": 2, "SOL": 2, "BNB": 2, "XRP": 4}
EXE = ROOT / "rust" / "target" / "debug" / "crypto-runtime.exe"
REGISTRIES = {"draft": "config/v3/strategy_registry.major_draft.v1.toml", "operating": "config/v3/strategy_registry.v1.toml"}
SYMS = {"BTC", "ETH", "SOL", "XRP", "BNB"}
KEEP_RUNS = 50
# Byte bounds under the declared caps (row ab 100MB with requests/registries; row z 40MB with the ~6MB feed and books):
# a run file can reach ~4MB (order trace 2MB + campaign trace + equity) and a chart file ~0.9MB (31 days × 5 symbols).
RUNS_CAP_BYTES = 90 * 1024 * 1024
DETAIL_CAP_BYTES = 30 * 1024 * 1024
SCOPED = BASE / "registries"
HISTORY_GLOB = "pipeline/results/session_20261006_resident_completion_assets/major_core5_basic_backtest*.json"


def sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def write_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def validate(req: dict) -> dict:
    """Same rules the surface applies; repeated here because a request file is input to a process."""
    f, t = datetime.strptime(req["from"], "%Y-%m-%d"), datetime.strptime(req["to"], "%Y-%m-%d")
    if not 0 < (t - f).days <= 31:
        raise ValueError("기간은 1~31일")
    syms = [s for s in req["symbols"] if s in SYMS]
    if not syms or len(syms) != len(req["symbols"]):
        raise ValueError("심볼은 BTC·ETH·SOL·XRP·BNB 중에서")
    if req.get("registry", "draft") not in REGISTRIES:
        raise ValueError("레지스트리는 draft 또는 operating")
    return {"from": req["from"], "to": req["to"], "symbols": syms, "registry": req.get("registry", "draft"), "requested_at": req.get("requested_at")}


def scope_registry(name: str, symbols: list[str], rid: str) -> Path:
    """The engine admits a binding only when its symbols are inside the replay's symbols (admission.rs). A desk run on
    fewer symbols therefore uses a copy of the chosen registry whose `symbols` lists are intersected with the request;
    packages, hashes, priorities and TFs are untouched. The copy is kept beside the result (row ab) and hashed in it."""
    src = (ROOT / REGISTRIES[name]).read_text(encoding="utf-8")
    want = set(symbols)

    def narrow(m: re.Match) -> str:
        kept = [s for s in re.findall(r'"([A-Z]+)"', m.group(1)) if s in want]
        return "symbols = [" + ", ".join(f'"{s}"' for s in kept) + "]"

    out = re.sub(r"^symbols = \[([^\]]*)\]", narrow, src, flags=re.M)
    # a binding left with no symbol is invalid for the engine: drop that [[initial.active]] block
    blocks = re.split(r"(?=^\[\[initial\.active\]\])", out, flags=re.M)
    out = "".join(b for b in blocks if not (b.startswith("[[initial.active]]") and "symbols = []" in b))
    path = SCOPED / f"{rid}.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(out, encoding="utf-8")
    return path


def summarize(doc: dict) -> dict:
    """Keep what the desk shows; the bounded package trace rows (≈2MB) stay out, its counts stay in."""
    pt = doc.get("package_trace") or {}
    return {k: doc.get(k) for k in ("name", "run_key", "fingerprint_digest", "package_set_hash", "decision_hash", "transitions", "steps", "funnel", "quarantined",
                                     "economics", "final_orders", "order_trace", "equity_curve", "equity_curve_truncated", "campaign_trace")} \
        | {"package_trace": {k: pt.get(k) for k in ("schema", "rows_seen", "truncated_rows", "schema_counts")}}


def e16(v) -> float | None:
    return None if v is None else int(v) / 1e16


def e8(v) -> float | None:
    return None if v is None else int(v) / 1e8


def load_bars(sym: str, start_s: int, end_s: int, sec: int) -> list[list]:
    """The run's own lake 1m bars (latest revision) aggregated to `sec` — the prices the replay read, for the chart."""
    import polars as pl  # python/.venv
    files = sorted(glob.glob(str(LAKE / sym / "bars_1m" / "**" / "*.parquet"), recursive=True))
    if not files:
        return []
    lo, hi = datetime.fromtimestamp(start_s, timezone.utc), datetime.fromtimestamp(end_s, timezone.utc)
    df = (pl.scan_parquet(files).select(["open_time", "revision", "open_e8", "high_e8", "low_e8", "close_e8", "volume_e8"])
          .filter((pl.col("open_time") >= lo) & (pl.col("open_time") < hi)).collect()
          .sort(["open_time", "revision"]).unique("open_time", keep="last").sort("open_time"))
    if df.is_empty():
        return []
    # volume_e8 is Decimal(38, 8) = the value itself in the core lake (prices are Int64 × 1e8) — crypto_desk_feed.real_units
    vdiv = 1.0 if isinstance(df.schema["volume_e8"], pl.Decimal) else 1e8
    df = (df.with_columns((pl.col("open_time").dt.epoch("s") // sec * sec).alias("k"),
                          *(pl.col(f"{c}_e8").cast(pl.Float64) for c in ("open", "high", "low", "close", "volume")))
          .group_by("k", maintain_order=True)
          .agg(pl.col("open_e8").first(), pl.col("high_e8").max(), pl.col("low_e8").min(), pl.col("close_e8").last(), pl.col("volume_e8").sum()))
    dg = DIGITS.get(sym, 4)
    return [[int(k), round(o / 1e8, dg), round(h / 1e8, dg), round(lo_ / 1e8, dg), round(c / 1e8, dg), round(v / vdiv, 2)]
            for k, o, h, lo_, c, v in df.iter_rows()]


def build_campaigns(summary: dict) -> list[dict]:
    """One row per campaign from the engine's campaign trace (open/close/stop) and its fills (order trace)."""
    camps: dict[str, dict] = {}
    for r in (summary.get("campaign_trace") or {}).get("rows") or []:
        f, kind = r.get("fields") or {}, r.get("kind")
        at = (r.get("available_at_us") or r.get("decision_at_us")) // 1_000_000
        cid = f.get("campaign_id")
        if not cid:
            continue
        c = camps.setdefault(cid, {"id": cid, "stops": [], "fills": []})
        for key in ("symbol", "side", "stf", "alignment", "rank"):
            c[key] = f.get(key) or c.get(key)
        if kind == "CampaignOpened":
            c["opened_at"], c["r0"] = at, e16(f.get("r0_plan_e16"))
        elif kind == "CampaignClosed":
            c["closed_at"], c["exit"] = at, f.get("exit")
            c["realized"], c["fees"], c["funding"] = e16(f.get("realized_e16")), e16(f.get("fees_e16")), e16(f.get("funding_e16"))
            c["net"] = (c["realized"] or 0) - (c["fees"] or 0) - (c["funding"] or 0)
            c["r"] = c["net"] / c["r0"] if c.get("r0") else None
        elif f.get("realtime_stop_e8") is not None:
            c["stops"].append([at, e8(f.get("realtime_stop_e8"))])
    for r in (summary.get("order_trace") or {}).get("rows") or []:
        f = r.get("fields") or {}
        if r.get("kind") != "FillObserved" or f.get("campaign_id") not in camps:
            continue
        reduce = bool(f.get("reduce_only") or f.get("reduce"))
        at = (f.get("filled_at_us") or r.get("available_at_us")) // 1_000_000
        camps[f["campaign_id"]]["fills"].append([at, e8(f.get("px_e8")), abs(e8(f.get("qty_e8")) or 0), "reduce" if reduce else "add", e16(f.get("fee_e16"))])

    def vwap(xs: list[list]) -> float | None:
        q = sum(x[2] for x in xs)
        return sum(x[1] * x[2] for x in xs) / q if q else None

    for c in camps.values():
        c["entry_px"] = vwap([x for x in c["fills"] if x[3] == "add"])
        c["exit_px"] = vwap([x for x in c["fills"] if x[3] == "reduce"])
    return sorted(camps.values(), key=lambda c: c.get("opened_at") or c.get("closed_at") or 0)


def write_detail(rid: str, req: dict, summary: dict) -> None:
    """`deskfeed/bt/<id>.json` — what the desk draws for one run (equity curve, campaigns, prices)."""
    init = e16((summary.get("economics") or {}).get("equity_init_e16"))
    equity = [[s["at_us"] // 1_000_000, e16(s.get("equity_e16")), e16(s.get("realized_e16")), e16(s.get("unrealized_e16")),
               e16(s.get("fees_e16")), e16(s.get("funding_e16")), s.get("open_campaigns")] for s in summary.get("equity_curve") or []]
    start_s = int(datetime.strptime(req["from"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    end_s = int(datetime.strptime(req["to"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    sec = 300 if end_s - start_s <= 4 * 86400 else 900
    bars = {}
    for s in req["symbols"]:
        try:
            bars[s] = load_bars(s, start_s, end_s, sec)
        except Exception as error:  # noqa: BLE001 — the chart shows the missing price; the result itself stands
            bars[s] = []
            print(f"bars {s}: {type(error).__name__}: {error}", flush=True)
    write_atomic(DETAIL / f"{rid}.json", {"id": rid, "request": req, "init": init, "tf_s": sec,
                                          "equity_cols": ["t", "equity", "realized", "unrealized", "fees", "funding", "open"],
                                          "equity": equity, "equity_truncated": summary.get("equity_curve_truncated"),
                                          "campaigns": build_campaigns(summary), "bars": bars})


def run(req_path: Path) -> int:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(str(os.getpid()))
    rid = req_path.stem
    try:
        req = validate(json.loads(req_path.read_text(encoding="utf-8")))
        registry = scope_registry(req["registry"], req["symbols"], rid)
        cmd = [str(EXE), "perf", "replay", "--single", "--venue", "binance_um", "--symbols", ",".join(req["symbols"]),
               "--from", f"{req['from']}T00:00:00Z", "--to", f"{req['to']}T00:00:00Z", "--registry-manifest", str(registry.relative_to(ROOT))]
        write_atomic(RUNS / f"{rid}.json", {"id": rid, "request": req, "state": "RUNNING", "started_at": time.time(), "command": cmd[1:]})
        index()
        t0 = time.time()
        done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=4 * 3600,
                              creationflags=0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS — the resident keeps priority
        result = {"id": rid, "request": req, "command": cmd[1:], "started_at": t0, "finished_at": time.time(), "seconds": round(time.time() - t0),
                  "binary_sha256": sha256(EXE), "registry_sha256": sha256(registry), "registry_source": REGISTRIES[req["registry"]], "rc": done.returncode}
        if done.returncode == 0:
            result |= {"state": "DONE", "summary": summarize(json.loads(done.stdout))}
            write_detail(rid, req, result["summary"])
        else:
            result |= {"state": "FAILED", "error": (done.stderr or done.stdout).strip()[-1500:]}
    except Exception as error:  # noqa: BLE001 — the desk shows the failure instead of a silent queue
        result = {"id": rid, "state": "FAILED", "error": f"{type(error).__name__}: {error}"[:1500], "finished_at": time.time()}
        try:
            result["request"] = json.loads(req_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    write_atomic(RUNS / f"{rid}.json", result)
    req_path.unlink(missing_ok=True)
    prune()
    LOCK.unlink(missing_ok=True)
    index()
    return 0


def prune() -> None:
    """Oldest runs go (result, registry copy and chart file together) while more than KEEP_RUNS are kept or a byte
    bound is exceeded; the newest run always stays. Derived and re-runnable (row ab/z on_expiry)."""
    size = lambda p: p.stat().st_size if p.is_file() else 0
    runs = sorted(RUNS.glob("*.json"), key=lambda p: p.stat().st_mtime)
    total, detail = sum(size(p) for p in runs), sum(size(DETAIL / p.name) for p in runs)
    while len(runs) > 1 and (len(runs) > KEEP_RUNS or total > RUNS_CAP_BYTES or detail > DETAIL_CAP_BYTES):
        old = runs.pop(0)
        total, detail = total - size(old), detail - size(DETAIL / old.name)
        old.unlink(missing_ok=True)
        (SCOPED / f"{old.stem}.toml").unlink(missing_ok=True)
        (DETAIL / old.name).unlink(missing_ok=True)


def worker_alive() -> bool:
    try:
        pid = int(LOCK.read_text().strip())
    except (OSError, ValueError):
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace").stdout
    if str(pid) in out:
        return True
    LOCK.unlink(missing_ok=True)  # worker died: its RUNNING result is marked by index()
    return False


def drain() -> int:
    if worker_alive():
        return 0
    queued = sorted(REQ.glob("*.json"))
    if not queued:
        index()
        return 0
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    log = open(ROOT / "logs" / "crypto_backtest.log", "ab")
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run", str(queued[0])], cwd=ROOT, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, creationflags=flags)
    print(f"backtest started pid={child.pid} request={queued[0].name}")
    return 0


def row_of(doc: dict, rid: str, source: str) -> dict:
    s = doc.get("summary") or doc
    e, f = s.get("economics") or {}, s.get("funnel") or {}
    tr = f.get("transitions") if isinstance(f.get("transitions"), dict) else {}  # top-level "transitions" is the count
    req = doc.get("request") or {}
    return {"id": rid, "source": source, "state": doc.get("state", "DONE"), "request": req, "seconds": doc.get("seconds"), "finished_at": doc.get("finished_at"),
            "error": doc.get("error"), "cards": tr.get("ScenarioCreated"), "campaigns": e.get("campaigns_seen"), "orders": (s.get("final_orders") or {}).get("total_orders"),
            "fills": (s.get("order_trace") or {}).get("rows_seen"), "realized": e16(e.get("realized_e16")), "fees": e16(e.get("fees_e16")), "funding": e16(e.get("funding_e16")),
            "net": e16(e.get("net_e16")), "funnel": {k: f.get(k) for k in ("observed_eligible", "dropped", "dropped_total", "closed", "stage_reasons")}, "transitions": tr,
            "order_rows": ((s.get("order_trace") or {}).get("rows") or [])[:200], "binary_sha256": doc.get("binary_sha256"), "registry_sha256": doc.get("registry_sha256"),
            "detail": (DETAIL / f"{rid}.json").is_file()}


def index() -> int:
    rows = []
    for p in RUNS.glob("*.json"):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if doc.get("state") == "RUNNING" and not worker_alive():
            doc["state"] = "FAILED"; doc["error"] = "작업자가 끝나지 않고 멈춤"
        rows.append(row_of(doc, p.stem, "desk"))
    for p in sorted(glob.glob(str(ROOT / HISTORY_GLOB))):
        try:
            doc = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = Path(p).stem.replace("major_core5_basic_backtest", "기록").strip("_") or "기록"
        r = row_of({"summary": doc, "state": "DONE"}, name, "pipeline/results")
        r["request"] = {"label": name, "symbols": ["BTC", "ETH", "SOL", "XRP", "BNB"]}
        rows.append(r)
    queued = []
    for p in sorted(REQ.glob("*.json")):
        try:
            queued.append({"id": p.stem, "request": json.loads(p.read_text(encoding="utf-8"))})
        except (OSError, ValueError):
            pass
    rows.sort(key=lambda r: -(r.get("finished_at") or 0))
    write_atomic(INDEX, {"at": time.time(), "running": worker_alive(), "queued": queued, "runs": rows})
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("verb", choices=["drain", "run", "index", "detail"])
    ap.add_argument("request", nargs="?")
    a = ap.parse_args()
    REQ.mkdir(parents=True, exist_ok=True)
    RUNS.mkdir(parents=True, exist_ok=True)
    (ROOT / "logs").mkdir(exist_ok=True)
    if a.verb == "run":
        return run(Path(a.request))
    if a.verb == "detail":  # rebuild one run's chart file from its stored result
        doc = json.loads((RUNS / f"{a.request}.json").read_text(encoding="utf-8"))
        write_detail(a.request, doc["request"], doc["summary"])
        return index()
    return drain() if a.verb == "drain" else index()


if __name__ == "__main__":
    raise SystemExit(main())
