#!/usr/bin/env python3
"""Daily retro data pack assembler (read-only) — CRYPTO_PROJECT.

Assembles, for one KST day, ONE structured record per CLOSED trade joining every
data source on the universal key ``opener.id`` (== CleanPosition.opener_id ==
pair_id in mfe_path/response_log; entry side joins on ``decision_id``):

  {entry: engine/observe/regime/conviction/bases+conditions/entry/SL/TP/context,
   outcome: net_r / outcome / exit_reason / hold / fees,
   path:    MFE_r / giveback / reach,
   mgmt:    [LLM + static management actions w/ reasoning]}

This is the INPUT PACK a Claude-authored daily memoir + the per-trade chart
renderer consume. It computes nothing new — net-R comes from the SSOT
``reconstruct_positions(venue='paper')``; it only joins + projects.

Read-only: reads data/*.jsonl + data/trade_log.json, writes only the pack JSON
under reports/daily_review/<date>/. No orders, no risk, no params, no .env.

Usage:
    python3 scripts/daily_retro_pack.py [--date YYYY-MM-DD] [--venue paper]
                                        [--json] [--out PATH]

Default --date = yesterday (KST). Default --venue = paper (mainnet-price, the
doctrine SSOT venue; testnet net-R is fake-SL-contaminated).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.learn.review.position_reconstructor import reconstruct_positions  # noqa: E402
from engine.learn.review.archive_jsonl import load_jsonl_with_archives  # noqa: E402
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원

KST = timezone(timedelta(hours=9))
TRADE_LOG = Settings.trade_log_path
ENTRY_DECISIONS = Settings.entry_decisions_path
MFE_PATH = Settings.mfe_path_log_path
RESPONSE_LOG = Settings.response_log_path


def _kst_date(ts: str) -> str:
    """ISO ts (with or without offset) -> KST 'YYYY-MM-DD'."""
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return ts[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).strftime("%Y-%m-%d")


def _hold_min(open_ts: str, close_ts: str):
    try:
        a = datetime.fromisoformat(open_ts.replace("Z", "+00:00"))
        b = datetime.fromisoformat(close_ts.replace("Z", "+00:00"))
        return round((b - a).total_seconds() / 60.0, 1)
    except (ValueError, AttributeError):
        return None


def _yesterday_kst() -> str:
    return (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d")


def _load_trades() -> list:
    if not TRADE_LOG.exists():
        return []
    data = json.loads(TRADE_LOG.read_text(encoding="utf-8"))
    return data.get("trades", []) if isinstance(data, dict) else data


def _giveback(seq):
    """seq = [current_r ...] in ts order -> (mfe_r, giveback_r)."""
    vals = [v for v in seq if isinstance(v, (int, float))]
    if not vals:
        return None, None
    peak = vals[0]
    mfe = max(vals)
    max_gb = 0.0
    for v in vals:
        if v > peak:
            peak = v
        if peak > 0:
            max_gb = max(max_gb, peak - v)
    return round(mfe, 4), round(max_gb, 4)


def _scan_jsonl(path: Path):
    loaded = load_jsonl_with_archives(path)
    yield from loaded.records


def _aggregates(records, rnets) -> dict:
    """Quant panel aggregates (Codex review A-P1/A-P0/B-P2): R-distribution, max
    losing streak, KST-session breakdown, fee-drag, management-action effectiveness."""
    buckets = {"<=-1": 0, "-1~-0.5": 0, "-0.5~0": 0, "0~0.5": 0, "0.5~1": 0, ">=1": 0}
    for r in rnets:
        if r <= -1:
            buckets["<=-1"] += 1
        elif r < -0.5:
            buckets["-1~-0.5"] += 1
        elif r < 0:
            buckets["-0.5~0"] += 1
        elif r < 0.5:
            buckets["0~0.5"] += 1
        elif r < 1:
            buckets["0.5~1"] += 1
        else:
            buckets[">=1"] += 1

    ordered = sorted(records, key=lambda x: x.get("close_ts") or "")
    streak = mx = 0
    for r in ordered:
        if r.get("outcome") == "loss":
            streak += 1
            mx = max(mx, streak)
        else:
            streak = 0

    def _sess(ts: str) -> str:
        try:
            h = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(KST).hour
        except (ValueError, AttributeError):
            return "?"
        if 2 <= h < 6:
            return "02-06 thin"
        if 6 <= h < 15:
            return "06-15 Asia"
        if 15 <= h < 22:
            return "15-22 EU"
        return "22-02 US"

    sess: dict = {}
    for r in records:
        d = sess.setdefault(_sess(r.get("open_ts") or ""), {"n": 0, "win": 0, "sum_net_r": 0.0})
        d["n"] += 1
        if r.get("outcome") == "win":
            d["win"] += 1
        if r.get("r_multiple_net") is not None:
            d["sum_net_r"] += r["r_multiple_net"]
    for k in sess:
        sess[k]["sum_net_r"] = round(sess[k]["sum_net_r"], 3)

    macts: dict = {}
    for r in records:
        for a in (r.get("mgmt_actions") or []):
            m = macts.setdefault(f"{a.get('source')}:{a.get('action')}", {"count": 0, "executed": 0})
            m["count"] += 1
            if a.get("executed"):
                m["executed"] += 1

    return {
        "r_distribution": buckets,
        "max_losing_streak": mx,
        "by_session": sess,
        "fee_sum": round(sum(r.get("total_fee") or 0 for r in records), 4),
        "net_pnl_sum": round(sum(r.get("net_pnl") or 0 for r in records), 4),
        "mgmt_action_summary": macts,
    }


def build_pack(date_kst: str, venue: str) -> dict:
    trades = _load_trades()
    openers_by_id = {t.get("id"): t for t in trades if t.get("id")}
    closers_by_pid: dict = {}
    for t in trades:
        pid = t.get("pair_id")
        if pid is not None and t.get("id") != pid:  # close-side rows carry pair_id
            closers_by_pid.setdefault(pid, []).append(t)

    recon = reconstruct_positions(trades, venue=venue)
    day_positions = [p for p in recon.positions if _kst_date(p.close_ts) == date_kst]

    target_oids = {p.opener_id for p in day_positions if p.opener_id}
    target_dids = set()
    for p in day_positions:
        op = openers_by_id.get(p.opener_id) or {}
        did = op.get("decision_id")
        if did:
            target_dids.add(did)

    # entry side (decision_id) — single pass over the large jsonl, keep only ours
    entry_by_did: dict = {}
    for rec in _scan_jsonl(ENTRY_DECISIONS):
        rec = decode_record(rec)
        did = rec.get("decision_id")
        if did and did in target_dids and did not in entry_by_did:
            entry_by_did[did] = rec

    # mfe path (pair_id == opener_id)
    mfe_seq: dict = {}
    mfe_last: dict = {}
    for rec in _scan_jsonl(MFE_PATH):
        pid = rec.get("pair_id")
        if pid in target_oids:
            mfe_seq.setdefault(pid, []).append(rec.get("current_r"))
            mfe_last[pid] = rec  # ts-ordered file → last wins

    # management actions (pair_id == opener_id)
    mgmt_by_oid: dict = {}
    for rec in _scan_jsonl(RESPONSE_LOG):
        pid = rec.get("pair_id")
        if pid in target_oids:
            mgmt_by_oid.setdefault(pid, []).append({
                "source": rec.get("source"),
                "action": rec.get("action"),
                "trigger": rec.get("trigger"),
                "old_sl": rec.get("old_sl"),
                "new_sl": rec.get("new_sl"),
                "hold_min": rec.get("hold_min"),
                "executed": rec.get("executed"),
                "confidence": rec.get("confidence"),
                "reasoning": rec.get("reasoning"),
            })

    records = []
    for p in day_positions:
        oid = p.opener_id
        op = openers_by_id.get(oid) or {}
        did = op.get("decision_id")
        ent = entry_by_did.get(did, {})
        closers = closers_by_pid.get(oid, [])
        exit_reason = closers[-1].get("exit_reason") if closers else None
        mfe_r, giveback = _giveback(mfe_seq.get(oid, []))
        last_pt = mfe_last.get(oid, {})

        records.append({
            "opener_id": oid,
            "decision_id": did,
            "symbol": p.symbol,
            "side": p.direction,
            "engine": p.signal,
            "regime": p.regime or ent.get("regime"),
            "trade_style": op.get("trade_style") or ent.get("trade_style"),
            "open_ts": p.open_ts,
            "close_ts": p.close_ts,
            "hold_min": _hold_min(p.open_ts, p.close_ts),
            # anchors for the chart renderer
            "entry_price": op.get("price") or ent.get("entry_price"),
            "stop_loss": op.get("stop_loss") or ent.get("stop_loss"),
            "take_profit_1": op.get("tp1") or ent.get("take_profit_1"),
            "take_profit_2": op.get("tp2"),
            "sl_basis": op.get("sl_basis") or ent.get("sl_basis"),
            # why entered
            "conviction": ent.get("conviction"),
            "bases": ent.get("bases"),
            "context": ent.get("context"),
            # N1 (other session): entry-time news captured into entry_decisions
            # context['news'] when CRYPTO_NEWS_FEED_ENABLED=1. Empty until enabled
            # (forward-only; never backfilled).
            "news": (ent.get("context") or {}).get("news") or [],
            "grade": op.get("grade") or ent.get("grade"),
            # outcome (net-R SSOT)
            "outcome": p.outcome,
            "net_pnl": round(p.net_pnl, 4) if p.net_pnl is not None else None,
            "pnl_pct": round(p.pnl_pct, 4) if p.pnl_pct is not None else None,
            "r_multiple_net": p.r_multiple_net,
            "exit_reason": exit_reason,
            "total_fee": round(p.total_fee, 6) if p.total_fee is not None else None,
            # path quality
            "mfe_r": mfe_r,
            "giveback_r": giveback,
            "final_r": last_pt.get("current_r"),
            "tp1_hit": bool(last_pt.get("tp1_hit")),
            # management
            "mgmt_actions": mgmt_by_oid.get(oid, []),
            # learning hygiene flags
            "entry_stale_fake_win": p.entry_stale_fake_win,
            "external_close_estimate": p.external_close_estimate,
        })

    records.sort(key=lambda r: (r.get("r_multiple_net") if r.get("r_multiple_net") is not None else 0.0))

    wins = [r for r in records if r["outcome"] == "win"]
    losses = [r for r in records if r["outcome"] == "loss"]
    rnets = [r["r_multiple_net"] for r in records if r["r_multiple_net"] is not None]
    summary = {
        "date_kst": date_kst,
        "venue": venue,
        "n_closed": len(records),
        "n_win": len(wins),
        "n_loss": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / len(records), 1) if records else None,
        "sum_net_r": round(sum(rnets), 4) if rnets else None,
        "avg_net_r": round(sum(rnets) / len(rnets), 4) if rnets else None,
        "best": records[-1]["opener_id"] if records else None,
        "worst": records[0]["opener_id"] if records else None,
        "caveats": [
            "net-R via reconstructor SSOT (venue=%s); funding cost NOT in net-R" % venue,
            "n<30 / single-day = observation only, not enough for policy change",
            "low-TF testnet net-R invalid → venue=paper enforced",
        ],
    }
    summary.update(_aggregates(records, rnets))
    return {"summary": summary, "trades": records}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Daily retro data pack (read-only)")
    ap.add_argument("--date", default=None, help="KST YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--venue", default="paper", help="paper (default) | binance_virtual")
    ap.add_argument("--json", action="store_true", help="print pack JSON to stdout")
    ap.add_argument("--out", default=None, help="output path (default reports/daily_review/<date>/pack.json)")
    args = ap.parse_args(argv)

    date_kst = args.date or _yesterday_kst()
    pack = build_pack(date_kst, args.venue)

    out = Path(args.out) if args.out else (ROOT / "reports" / "daily_review" / date_kst / "pack.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    s = pack["summary"]
    if args.json:
        print(json.dumps(pack, ensure_ascii=False, indent=2))
    else:
        print(f"daily retro pack [{date_kst}] venue={args.venue}: "
              f"n_closed={s['n_closed']} win_rate={s['win_rate_pct']} "
              f"sum_net_r={s['sum_net_r']} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
