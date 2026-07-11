#!/usr/bin/env python3
"""LongShortRatioExtreme 임계 enforce 판정: 절대 2.5/0.4 → self-relative percentile 치환이 +EV 인가.

배경(2026-06-11 ground-truth, Binance 공개 globalLongShortAccountRatio 실분포):
LongShortRatioExtreme 는 군중 LSR 이 절대 2.5(롱과열)/0.4(숏과열)일 때 역행 진입한다. 그러나 군중 LSR
baseline 은 심볼·레짐마다 크게 다르다(BTC p50≈1.73·max 2.31<2.5=영구 미발화 / ETH p50≈2.61 /
SOL p50≈3.41·p10>2.5=매스캔 발화). 즉 절대 2.5 는 '극단'이 아니라 '이 심볼이 알트인가'를 잰다.
실측(data/entry_decisions.jsonl, 전 진입결정): LSR-endorsed(lsr>=2.5 & short) 진입이 **전체의 35%**,
lsr 값분포 p50≈2.80(임계 바로 위=baseline), **100% short**(0.4 롱쪽은 사실상 사멸 — 군중이 절대
net-short 안 됨). self-relative percentile(자기 분포 대비)은 그 baseline 을 제거해 '진짜 극단'만 남긴다.

## 데이터 레이어 = entry_decisions.jsonl (attribution SSOT, alt_gate 상류)
8,032 과발화는 신호생성/attribution 레이어(build_entry_decision)에 산다. 거기 context 에 lsr +
(2026-06-11~) lsr_pct 가 decision_id 와 함께 적재된다. executor observe 는 alt_gate 하류라 alt 숏이
대부분 드롭돼 cohort 가 안 쌓임 → 본 분석기는 attribution 레이어(전 모집단)를 읽는다.

## EV 프레임 (percentile enforce vs baseline '절대임계 전부 진입')
LSR-endorsed 진입 각각의 lsr_pct(self-relative)와 forward net-R 측정. enforce(percentile 치환) 시
would_fire_relative=False 진입(절대로는 극단이나 자기분포로는 baseline)은 발화 안 함(R=0). per-signal
EV delta(cut) = 0 − net_R = −net_R. 즉 would_fire_relative=False cohort 의 net-R 합이 **음수**면 →
그것들을 거르는 게 손실 회피 = percentile enforce +EV. would_fire_relative=True(진짜 극단)는 비교군.

net_R = reconstruct_positions SSOT(r_multiple_net, fee 반영). decision_id→opener_id→trade_log
decision_id 환원으로 join(analyze_over_extension.py 패턴 재사용). venue=paper.
※ lsr_pct 는 2026-06-11 instrument 이후만 채워짐(historical=None → 'none' 버킷, would_relative=None).
   historical 도 lsr *값* 분포·net-R 은 측정 가능(over-firing 가시화).

## enforce 게이트
would_fire_relative=False cohort n≥min_n + 그 cohort mean net-R 유의 음수
→ percentile enforce 후보. 미달/양수 → enforce 금지(feedback_trading_algo_vetting).

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/analyze_lsr_threshold.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:   # 스크립트 직접 실행 시 engine import 가능하게(analyze_over_extension 패턴)
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path

# 절대 임계 = 신호 모듈 SSOT(매직넘버 드리프트 방지). import 실패 시 실측 상수 폴백.
try:
    from trade.strategy.engines.long_short_ratio_signal import (
        _LSR_LONG_EXTREME as LSR_LONG_EXTREME,
        _LSR_SHORT_EXTREME as LSR_SHORT_EXTREME,
    )
except Exception:  # noqa: BLE001
    LSR_LONG_EXTREME, LSR_SHORT_EXTREME = 2.5, 0.4


def _is_lsr_endorsed(lsr, side):
    """LSR 절대극단이 이 진입 *방향*을 endorse 했나(engine 선택과 독립)."""
    if not isinstance(lsr, (int, float)) or not math.isfinite(lsr):
        return False
    return ((lsr >= LSR_LONG_EXTREME and side == "short")
            or (lsr <= LSR_SHORT_EXTREME and side == "long"))


def _would_fire_relative(lsr_pct, side):
    """self-relative 극단 발화 여부: short=자기분포 상위(>=90), long=하위(<=10). pct 없으면 None."""
    if not isinstance(lsr_pct, (int, float)) or not math.isfinite(lsr_pct):
        return None
    return (lsr_pct >= 90.0) if side == "short" else (lsr_pct <= 10.0)


def _load_records(path: Path):
    """entry_decisions.jsonl 에서 LSR-endorsed 진입만 정규화하여 반환."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        side = str(r.get("side") or "").lower()
        ctx = r.get("context") or {}
        lsr = ctx.get("long_short_ratio")
        if not _is_lsr_endorsed(lsr, side):
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "side": side,
            "engine": r.get("chosen_engine") or "",
            "lsr": float(lsr),
            "lsr_pct": ctx.get("long_short_ratio_pct"),
        })
    return out


def _netr_by_decision(venue: str):
    """decision_id → 진입 트레이드 net-R (reconstruct SSOT, opener_id→trade_log decision_id 환원)."""
    try:
        from engine.learn.review.position_reconstructor import reconstruct_positions
    except ImportError:
        return {}
    tl = Settings.trade_log_path
    if not tl.exists():
        return {}
    try:
        from engine.learn.review.trade_log_reader import load_raw_trades
        raw = load_raw_trades(tl)
        trades = raw if isinstance(raw, list) else raw.get("trades", [])
    except (OSError, json.JSONDecodeError):
        return {}
    id_to_decision = {}
    for t in trades:
        tid, did = t.get("id"), t.get("decision_id")
        if tid and did:
            id_to_decision[str(tid)] = str(did)
    try:
        result = reconstruct_positions(trades, venue=venue)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in getattr(result, "positions", []) or []:
        did = id_to_decision.get(str(getattr(pos, "opener_id", "") or ""))
        nr = getattr(pos, "r_multiple_net", None)
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _stats(vals):
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sum": 0.0, "win_rate": None}
    s = sum(vals)
    wins = sum(1 for v in vals if v > 0)
    return {"n": n, "mean": round(s / n, 4), "sum": round(s, 3), "win_rate": round(wins / n, 3)}


def _pct_bucket(pct):
    """lsr_pct(0~100) 버킷. None/비유한 → '?'(percentile 미가용=historical)."""
    try:
        p = float(pct)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(p):
        return "?"
    if p < 50:
        return "<50"
    if p < 70:
        return "50-70"
    if p < 90:
        return "70-90"
    return ">=90"


def _val_bucket(lsr):
    """lsr 절대값 버킷(historical 도 동작 — over-firing 가시화)."""
    if lsr < 2.6:
        return "2.5-2.6"
    if lsr < 2.8:
        return "2.6-2.8"
    if lsr < 3.2:
        return "2.8-3.2"
    return ">=3.2"


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    records = _load_records(path)
    netr = _netr_by_decision(venue)

    by_relative = defaultdict(list)    # would_fire_relative(true/false/none) -> [net_r]
    by_pct_bucket = defaultdict(list)  # lsr_pct bucket -> [net_r]
    by_val_bucket = defaultdict(list)  # lsr value bucket -> [net_r] (historical 동작)
    by_engine = defaultdict(int)       # chosen_engine -> 발화 카운트
    rel_counts = defaultdict(int)      # would_fire_relative -> 발화 카운트(과발화 가시화)
    side_counts = defaultdict(int)
    joined = 0
    for rec in records:
        side = rec["side"]
        side_counts[side] += 1
        by_engine[rec["engine"]] += 1
        rel = _would_fire_relative(rec["lsr_pct"], side)
        rel_key = "true" if rel is True else ("false" if rel is False else "none")
        rel_counts[rel_key] += 1
        did = rec["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_relative[rel_key].append(nr)
        by_pct_bucket[_pct_bucket(rec["lsr_pct"])].append(nr)
        by_val_bucket[_val_bucket(rec["lsr"])].append(nr)

    n_total = len(records)
    false_stats = _stats(by_relative.get("false", []))   # 절대극단이나 자기분포 baseline = cut 후보
    true_stats = _stats(by_relative.get("true", []))      # 진짜 self-relative 극단

    false_n = false_stats["n"]
    false_mean = false_stats["mean"]
    enforce_percentile_ready = (false_n >= min_n and false_mean is not None and false_mean < 0)

    pct_available = rel_counts.get("true", 0) + rel_counts.get("false", 0)
    if enforce_percentile_ready:
        verdict = (f"PERCENTILE-ENFORCE +EV: baseline 발화(would_relative=False) 진입 {false_n}건 "
                   f"mean net-R={false_mean} (<0) → 자기분포 percentile 게이트가 손실 회피. "
                   f"/codex-quant 후 enforce(절대→percentile 치환) 후보")
    elif false_n >= min_n and false_mean is not None and false_mean >= 0:
        verdict = (f"PERCENTILE-ENFORCE 비권장: baseline 발화 {false_n}건 mean net-R={false_mean} (>=0) "
                   f"→ 거르면 오히려 +EV 진입 손실(절대임계로 충분)")
    elif pct_available == 0:
        verdict = (f"PCT 미적재: lsr_pct 동반 발화 0건 (2026-06-11 instrument 이후 누적). historical "
                   f"{n_total}건은 lsr *값*·net-R 만 가용(over-firing 가시화). 봇 가동하며 pct cohort 대기")
    else:
        verdict = (f"INSUFFICIENT: would_relative=False join n={false_n} < {min_n} — pct cohort 누적/"
                   f"매매빈도 대기 (join_total={joined}/{n_total}). 즉흥 enforce 금지")

    return {
        "venue": venue, "min_n": min_n,
        "n_total_events": n_total,
        "side_counts": dict(side_counts),     # 100% short 면 0.4 롱쪽 사멸 확인
        "fire_counts": dict(rel_counts),      # false≫true → 절대임계 baseline 과발화
        "by_engine": dict(sorted(by_engine.items(), key=lambda kv: -kv[1])[:10]),
        "forward_join": {"joined": joined, "coverage": round(joined / n_total, 4) if n_total else 0.0,
                         "netr_decisions_available": len(netr)},
        "net_r_by_relative": {
            "true": true_stats, "false": false_stats,
            "none": _stats(by_relative.get("none", [])),
        },
        "net_r_by_pct_bucket": {b: _stats(by_pct_bucket[b]) for b in sorted(by_pct_bucket)},
        "net_r_by_val_bucket": {b: _stats(by_val_bucket[b]) for b in sorted(by_val_bucket)},
        "enforce_percentile_ready": enforce_percentile_ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    args = ap.parse_args(argv)
    res = analyze(Path(args.path), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"LSR-endorsed cohort (venue={res['venue']}, n={res['n_total_events']})")
    print(f"  side: {res['side_counts']}  # 100% short → 0.4 롱쪽 사멸(군중 절대 net-short 안 됨)")
    print(f"  fire counts (would_fire_relative): {res['fire_counts']}  # false≫true → baseline 과발화")
    print(f"  by chosen_engine: {res['by_engine']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} coverage={fj['coverage']} netr_avail={fj['netr_decisions_available']}")
    print("  net-R by would_fire_relative:")
    for k, st in res["net_r_by_relative"].items():
        print(f"    {k:6s}: {st}")
    print("  net-R by lsr_pct bucket (self-relative, forward only):")
    for b, st in res["net_r_by_pct_bucket"].items():
        print(f"    {b:6s}: {st}")
    print("  net-R by lsr value bucket (historical 동작):")
    for b, st in res["net_r_by_val_bucket"].items():
        print(f"    {b:8s}: {st}")
    print(f"  enforce_percentile_ready={res['enforce_percentile_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
