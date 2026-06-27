#!/usr/bin/env python3
"""게이트 observe↔outcome 페어링 파이프라인 (OFFLINE, read-only) — 게이트 enforce 결정의 KEYSTONE.

검증 평결(w5vj9ge00)의 #1 blocker: reversal/SR 게이트의 would-be-block(observe) 이벤트를
실제 결과(reconstructed net-R)에 연결하는 파이프라인이 없어 "차단됐을 숏이 실제로 졌나?"가
계산 불가 → enforce 판단 불가. observe 모드에선 차단 안 하므로 would-be-blocked 신호가 *실제
진입*함 → 그 포지션의 net-R = "차단했다면 피했을/놓쳤을 결과". net-R<0 이면 차단이 도움(enforce
근거), net-R≥0 이면 과차단(observe 유지).

데이터:
    reports/trade_journal.jsonl — reversal_gate_observe / sr_gate_observe / signal_blocked
        (payload.block_layer in reversal_entry/sr_entry) 이벤트.
    data/trade_log.json — reconstructor(net-R SSOT, 오염 제외) 포지션.

페어링: 이벤트(symbol, side, entry_price, ts) ↔ 포지션(symbol, direction, avg_entry_price,
open_ts) — symbol+side 일치 + entry_price 허용오차 + open_ts 윈도우 fuzzy join.

enforce 게이트(평결 기준): n≥30 distinct blocked + ≥3 symbols + ≥5 sessions, mean net-R<-0.10R
AND ≥60% 패 → ENFORCE 후보. 아니면 KEEP_OBSERVE + 부족분 명시. ⚠️ 절대 net-R 보수해석
(testnet 오염, [[feedback_backtest_vs_testnet]]).
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.position_reconstructor import build_learning_positions  # noqa: E402

_GATE_EVENT_TYPES = {"reversal_gate_observe", "sr_gate_observe"}
_GATE_BLOCK_LAYERS = {"reversal_entry", "sr_entry"}


def _parse_ts(s: str) -> float:
    try:
        return datetime.fromisoformat(str(s)).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _load_gate_events(journal: Path) -> list[dict]:
    out = []
    if not journal.exists():
        return out
    with journal.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            et = rec.get("event_type")
            p = rec.get("payload") or {}
            layer = p.get("block_layer")
            if et in _GATE_EVENT_TYPES or (et == "signal_blocked" and layer in _GATE_BLOCK_LAYERS):
                gate = "reversal" if (layer == "reversal_entry" or et == "reversal_gate_observe") else "sr"
                out.append({
                    "gate": gate,
                    "symbol": p.get("symbol"),
                    "side": str(p.get("side") or "").lower(),
                    "entry_price": float(p.get("entry_price") or 0.0),
                    "ts": _parse_ts(rec.get("timestamp")),
                    "ts_iso": rec.get("timestamp"),
                    "strat": p.get("horizon") if gate == "reversal" else p.get("level_type"),
                    "enforced": bool(p.get("enforced")),
                })
    return out


def _pos_index(positions):
    idx = []
    for p in positions:
        nr = getattr(p, "r_multiple_net", None)
        if nr is None:
            continue
        if getattr(p, "entry_stale_fake_win", False) or getattr(p, "external_close_estimate", False):
            continue
        idx.append({
            "symbol": getattr(p, "symbol", None),
            "side": "short" if "short" in str(getattr(p, "direction", "")).lower() else "long",
            "entry": float(getattr(p, "avg_entry_price", 0.0) or 0.0),
            "open_ts": _parse_ts(getattr(p, "open_ts", None)),
            "net_r": float(nr),
        })
    return idx


def _pair(ev, pos_idx, price_tol, ts_window_s):
    best, best_d = None, price_tol + 1
    for p in pos_idx:
        if p["symbol"] != ev["symbol"] or p["side"] != ev["side"]:
            continue
        if p["entry"] <= 0 or ev["entry_price"] <= 0:
            continue
        d = abs(p["entry"] - ev["entry_price"]) / ev["entry_price"]
        if d > price_tol:
            continue
        if ts_window_s and p["open_ts"] and ev["ts"] and abs(p["open_ts"] - ev["ts"]) > ts_window_s:
            continue
        if d < best_d:
            best, best_d = p, d
    return best


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="gate observe↔net-R pairing (OFFLINE)")
    ap.add_argument("--journal", default=str(Settings.journal_path))
    ap.add_argument("--trade-log", default=str(Settings.trade_log_path))
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--price-tol", type=float, default=0.01, help="entry_price 매칭 허용(비율)")
    ap.add_argument("--ts-window-min", type=float, default=45.0)
    args = ap.parse_args(argv)

    jp = ROOT / args.journal if not Path(args.journal).is_absolute() else Path(args.journal)
    tl = ROOT / args.trade_log if not Path(args.trade_log).is_absolute() else Path(args.trade_log)
    events = _load_gate_events(jp)
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(tl)
    trades = trades if isinstance(trades, list) else trades.get("trades", [])
    venue = None if str(args.venue).lower() in ("none", "all", "") else args.venue
    pos_idx = _pos_index(build_learning_positions(trades, venue=venue))

    print(f"═══ gate observe↔net-R pairing (venue={venue or 'ALL'}) ═══")
    print(f"gate observe/block events: {len(events)} | reconstructed positions: {len(pos_idx)}")

    by_gate = defaultdict(list)
    for ev in events:
        by_gate[ev["gate"]].append(ev)

    ts_window = args.ts_window_min * 60.0
    for gate in ("reversal", "sr"):
        evs = by_gate.get(gate, [])
        print(f"\n── GATE {gate.upper()} ── observe/block events: {len(evs)}")
        if not evs:
            print("   (이벤트 0 — 미발화. 발화 시작해야 측정 가능"
                  + (" — WS-scalp 커버리지 갭 의심)" if gate == "sr" else ")"))
            continue
        paired = []
        for ev in evs:
            m = _pair(ev, pos_idx, args.price_tol, ts_window)
            if m is not None:
                paired.append((ev, m))
        # distinct positions (한 포지션에 여러 이벤트 매칭 가능 → entry+symbol+side 로 dedup)
        seen = {}
        for ev, m in paired:
            key = (m["symbol"], m["side"], round(m["entry"], 6), round(m["open_ts"]))
            seen.setdefault(key, (ev, m))
        uniq = list(seen.values())
        nets = [m["net_r"] for _, m in uniq]
        symbols = {m["symbol"] for _, m in uniq}
        sessions = {(ev["ts_iso"] or "")[:10] for ev, _ in uniq}
        n = len(nets)
        print(f"   matched distinct positions: {n} | symbols: {len(symbols)} {sorted(symbols)} | sessions: {len(sessions)}")
        if n:
            losers = sum(1 for r in nets if r < 0)
            mean_r = st.fmean(nets)
            print(f"   blocked-would-be net-R: mean {mean_r:+.3f}R | losers {losers}/{n} ({losers/n*100:.0f}%)")
            # 층화
            strat = defaultdict(list)
            for ev, m in uniq:
                strat[ev["strat"] or "?"].append(m["net_r"])
            for s, rs in sorted(strat.items()):
                print(f"      [{s}] n={len(rs)} mean {st.fmean(rs):+.3f}R")
            # 평결 기준
            ok = (n >= 30 and len(symbols) >= 3 and len(sessions) >= 5
                  and mean_r < -0.10 and losers / n >= 0.60)
            if ok:
                print("   >>> ENFORCE 후보: 기준 충족(n≥30·심볼≥3·세션≥5·mean<-0.10R·패≥60%). Codex-quant 후 enforce 검토.")
            else:
                miss = []
                if n < 30: miss.append(f"n {n}<30")
                if len(symbols) < 3: miss.append(f"symbols {len(symbols)}<3")
                if len(sessions) < 5: miss.append(f"sessions {len(sessions)}<5")
                if n and mean_r >= -0.10: miss.append(f"mean {mean_r:+.3f}R≥-0.10(과차단?)")
                if n and losers / n < 0.60: miss.append(f"패율 {losers/n*100:.0f}%<60")
                print(f"   >>> KEEP_OBSERVE — 부족: {', '.join(miss)}")
        else:
            print("   >>> KEEP_OBSERVE — 페어링된 포지션 0(이벤트는 있으나 매칭 진입 미확인; 축적 대기)")
    print("\n⚠️ 절대 net-R 보수해석(testnet 오염). enforce 는 본 기준 + Codex-quant 통과 후만.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
