#!/usr/bin/env python3
"""boot_audit size_mismatch 데이터 복구 (2026-06-01).

근본원인: 19:01~19:53 구동 코드의 log_trade() leverage kwarg 시그니처 불일치 →
TypeError 삼킴 → 진입/청산 5건 미기록 → trade_log 의 close/open 누락 + 오답 페어링.

순수 order-log(reports/binance_virtual_orders.jsonl, ground truth) 기반. 추정/날조 0.
reconstructor(IMP-229)는 pair_id 그래프 + opener/closer 가격·수량·fee 로 pnl 재계산하므로
복구 핵심 = (1) 올바른 pair 그래프 (2) 정확한 5행 추가. 기존 2 closer 의 stored pnl 도
reconstructor 공식(line 141-164)과 동일하게 재계산해 raw 소비자 정합 유지.

DRY-RUN 기본. 적용은 --apply.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PATH = Path("/Users/ljm/CRYPTO_PROJECT/data/trade_log.json")

# ── order-log 실측 (ground truth) — 누락 5건 + 오답 페어 2건 ──────────────────
# 기존 행(수정 대상): adaadad1(18:58 BNB opener), 7f1a5720(20:14 BNB closer),
#                      7f1a9e46(18:40 BTC Breakdown opener), d5f499fc(19:58 BTC Day15m closer)
NEW_ROWS = [
    # BNB RT1 close (18:58 opener adaadad1 의 실제 청산)
    {"id": "rep_bnb_close_1918", "ts": "2026-06-01T19:18:24+09:00", "symbol": "BNBUSDT",
     "side": "SELL", "direction": "LONG", "qty": 3.15, "price": 705.22,
     "signal": "DonchianVolumeBreakout", "mode": "binance_virtual", "note": "full_close",
     "pair_id": "adaadad1", "fee": 0.8885772000000002, "leverage": 2, "trade_style": "scalp",
     "exit_reason": "REPAIR_RECONSTRUCTED", "repair_source": "orders.jsonl@19:18:24"},
    # BNB RT2 open (20:14 closer 7f1a5720 의 실제 진입)
    {"id": "rep_bnb_open_1948", "ts": "2026-06-01T19:48:21+09:00", "symbol": "BNBUSDT",
     "side": "BUY", "direction": "LONG", "qty": 3.22, "price": 699.34,
     "signal": "Scalp1mAlma", "mode": "binance_virtual", "note": "",
     "pair_id": "7f1a5720", "fee": 0.9007499200000001, "leverage": 2, "trade_style": "scalp",
     "stop_loss": 682.1633737278306, "tp1": 716.3966262721693, "tp2": 727.8077104536155,
     "initial_entry_price": 699.34, "initial_stop_loss": 682.1633737278306,
     "entry_reason": "Scalp1mAlma long (reconstructed)", "repair_source": "orders.jsonl@19:48:21"},
    # BTC RT3 partial close (18:40 Breakdown short 7f1a9e46 의 1차 청산)
    {"id": "rep_btc_close_1937", "ts": "2026-06-01T19:37:44+09:00", "symbol": "BTCUSDT",
     "side": "BUY", "direction": "SHORT", "qty": 0.015, "price": 72613.8,
     "signal": "Breakdown", "mode": "binance_virtual", "note": "partial_close",
     "pair_id": "7f1a9e46", "fee": 0.43568280000000004, "leverage": 5, "trade_style": "scalp",
     "exit_reason": "REPAIR_RECONSTRUCTED", "repair_source": "orders.jsonl@19:37:44"},
    # BTC RT3 final close (2차 = 전량 청산)
    {"id": "rep_btc_close_1940", "ts": "2026-06-01T19:40:50+09:00", "symbol": "BTCUSDT",
     "side": "BUY", "direction": "SHORT", "qty": 0.016, "price": 72637.4,
     "signal": "Breakdown", "mode": "binance_virtual", "note": "full_close",
     "pair_id": "7f1a9e46", "fee": 0.46487936, "leverage": 5, "trade_style": "scalp",
     "exit_reason": "REPAIR_RECONSTRUCTED", "repair_source": "orders.jsonl@19:40:50"},
    # BTC RT4 open (19:58 closer d5f499fc 의 실제 진입 = Day15m short)
    {"id": "rep_btc_open_1942", "ts": "2026-06-01T19:42:06+09:00", "symbol": "BTCUSDT",
     "side": "SELL", "direction": "SHORT", "qty": 0.031, "price": 72679.41871,
     "signal": "Day15m", "mode": "binance_virtual", "note": "",
     "pair_id": "d5f499fc", "fee": 0.901224792004, "leverage": 5, "trade_style": "swing",
     "stop_loss": 73128.8828518172, "tp1": 72007.6757222742, "tp2": 71334.95144454837,
     "initial_entry_price": 72679.41871, "initial_stop_loss": 73128.8828518172,
     "entry_reason": "Day15m short (reconstructed)", "repair_source": "orders.jsonl@19:42:06"},
]

# pair_id 재지정: 기존행 id → 올바른 상대 id
REPOINT = {
    "adaadad1": "rep_bnb_close_1918",   # 18:58 opener → 19:18 closer
    "7f1a5720": "rep_bnb_open_1948",    # 20:14 closer → 19:48 opener
    "7f1a9e46": "rep_btc_close_1940",   # 18:40 opener → 19:40 final closer
    "d5f499fc": "rep_btc_open_1942",    # 19:58 closer → 19:42 opener
}

# 기존행 존재/정합 검증용 기대값 (qty,price) — 불일치 시 abort
EXPECT = {
    "adaadad1": (3.15, 714.11), "7f1a5720": (3.22, 705.88),
    "7f1a9e46": (0.031, 72950.4), "d5f499fc": (0.031, 72742.0968),
}


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _recompute_closer_stats(opener, closers, closer_row):
    """reconstructor(line 141-164) 동일 공식으로 closer stored pnl 재계산."""
    entry = _f(opener["price"]); oqty = _f(opener["qty"])
    is_long = opener["direction"] == "LONG"
    gross = 0.0
    for c in closers:
        cp = _f(c["price"]); cq = _f(c["qty"])
        gross += (cp - entry) * cq if is_long else (entry - cp) * cq
    total_fee = _f(opener.get("fee")) + sum(_f(c.get("fee")) for c in closers)
    net = gross - total_fee
    notional = entry * oqty
    pnl_pct = (net / notional * 100.0) if notional > 0 else 0.0
    outcome = "win" if net > 0 else ("loss" if net < 0 else "breakeven")
    init_entry = _f(opener.get("initial_entry_price", entry), entry) or entry
    init_sl = opener.get("initial_stop_loss", opener.get("stop_loss"))
    r_mult = r_net = None
    closed_qty = sum(_f(c["qty"]) for c in closers)
    if init_sl is not None and closed_qty > 0:
        risk = abs(init_entry - _f(init_sl))
        if risk > 0:
            exit_notional = sum(_f(c["price"]) * _f(c["qty"]) for c in closers)
            avg_exit = exit_notional / closed_qty
            r_mult = ((avg_exit - init_entry) if is_long else (init_entry - avg_exit)) / risk
            r_net = net / (risk * oqty)
    closer_row["pnl_pct"] = round(pnl_pct, 4)
    closer_row["outcome"] = outcome
    closer_row["r_multiple"] = round(r_mult, 4) if r_mult is not None else None
    return net, outcome, round(pnl_pct, 4)


def main(apply: bool):
    mtime0 = PATH.stat().st_mtime  # race guard: bot 동시 write 감지용
    rows = json.loads(PATH.read_text(encoding="utf-8"))
    by_id = {r.get("id"): r for r in rows}

    # 1) 기존행 존재/정합 검증 (race / 예상밖 변경 abort)
    for tid, (q, p) in EXPECT.items():
        r = by_id.get(tid)
        if r is None:
            sys.exit(f"ABORT: 기존행 {tid} 없음 — 봇이 변경했을 수 있음")
        if abs(_f(r["qty"]) - q) > 1e-6 or abs(_f(r["price"]) - p) > 0.5:
            sys.exit(f"ABORT: {tid} qty/price 불일치 cur=({r['qty']},{r['price']}) exp=({q},{p})")
    for nr in NEW_ROWS:
        if nr["id"] in by_id:
            sys.exit(f"ABORT: 신규 id {nr['id']} 이미 존재 (재실행?)")

    # 2) pair_id 재지정 + 수정행 표시
    for tid, new_pair in REPOINT.items():
        old = by_id[tid].get("pair_id")
        by_id[tid]["pair_id"] = new_pair
        by_id[tid]["repair_note"] = f"pair_id {old}->{new_pair} (boot_audit_repair 2026-06-01)"

    # 3) 신규 5행 추가
    rows.extend(NEW_ROWS)
    by_id = {r.get("id"): r for r in rows}

    # 4) 오답 closer 2건 stored pnl 재계산 (correct pair 기준)
    #    BNB 7f1a5720 (closer) ↔ rep_bnb_open_1948 (opener)
    n1 = _recompute_closer_stats(by_id["rep_bnb_open_1948"], [by_id["7f1a5720"]], by_id["7f1a5720"])
    #    BTC d5f499fc (closer) ↔ rep_btc_open_1942 (opener)
    n2 = _recompute_closer_stats(by_id["rep_btc_open_1942"], [by_id["d5f499fc"]], by_id["d5f499fc"])

    # 5) ts 정렬
    rows.sort(key=lambda r: r.get("ts", ""))

    print(f"rows: {len(rows)} (was {len(rows)-5})")
    print(f"BNB 20:14 closer 재계산: net/outcome/pnl% = {n1}")
    print(f"BTC 19:58 closer 재계산: net/outcome/pnl% = {n2}")

    if not apply:
        print("\n[DRY-RUN] --apply 로 실제 기록. (백업 이미 존재)")
        return

    # race guard: read 이후 bot 이 trade_log 를 건드렸으면 abort (덮어쓰기 방지)
    if PATH.stat().st_mtime != mtime0:
        sys.exit("ABORT: trade_log.json 이 read 이후 변경됨 (봇 동시 write) — 재실행 필요")
    tmp = PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PATH)
    print(f"\n✅ APPLIED → {PATH}")


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
