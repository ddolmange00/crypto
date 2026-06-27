#!/usr/bin/env python3
"""enforce-readiness 통합 모니터 — observe 코호트들이 enforce 게이트에 도달했는지 한 번에 점검.

데이터-게이트된 enforce 후보들(over_extension·풀백큐·SEQ 3축)의 cohort 누적 현황을 한 화면으로.
봇 저빈도 매매가 모든 게이트의 공통 율속이므로, 주기 실행으로 "어느 게 먼저 enforce_ready 되나"를 추적.
enforce_ready 도달 시 /codex-quant(또는 deep-review) 후 임계 결정 — 즉흥 enforce 금지.

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/enforce_readiness_monitor.py [--venue paper] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)


def collect(venue: str = "paper", min_n: int = 30):
    out = {"venue": venue, "min_n": min_n, "tracks": {}}
    # over_extension
    try:
        from scripts.analysis.analyze_over_extension import analyze as oe_analyze
        oe = oe_analyze(venue=venue, min_n=min_n)
        out["tracks"]["over_extension"] = {
            "events": oe["n_total_events"], "joined": oe["forward_join"]["joined"],
            "block_cohort": oe["net_r_by_action"]["block"],
            "ready": oe["enforce_block_ready"], "verdict": oe["verdict"],
        }
    except Exception as exc:  # noqa: BLE001
        out["tracks"]["over_extension"] = {"error": str(exc)}
    # pullback queue
    try:
        from scripts.analysis.analyze_pullback_queue import analyze as pb_analyze
        pb = pb_analyze(venue=venue, min_n=min_n)
        out["tracks"]["pullback_queue"] = {
            "events": pb["n_total"], "joined": pb["forward_join"]["joined"],
            "ev_delta_total_R": pb["forward_join"]["ev_delta_total_R"],
            "ready": pb["enforce_ready"], "verdict": pb["verdict"],
        }
    except Exception as exc:  # noqa: BLE001
        out["tracks"]["pullback_queue"] = {"error": str(exc)}
    # LSR 임계 (절대 2.5/0.4 → self-relative percentile 치환 +EV?)
    try:
        from scripts.analysis.analyze_lsr_threshold import analyze as lsr_analyze
        lsr = lsr_analyze(venue=venue, min_n=min_n)
        out["tracks"]["lsr_threshold"] = {
            "events": lsr["n_total_events"], "joined": lsr["forward_join"]["joined"],
            "fire_counts": lsr["fire_counts"],
            "baseline_cohort": lsr["net_r_by_relative"]["false"],
            "ready": lsr["enforce_percentile_ready"], "verdict": lsr["verdict"],
        }
    except Exception as exc:  # noqa: BLE001
        out["tracks"]["lsr_threshold"] = {"error": str(exc)}
    # SEQ 3축 — 분석기 미작성(decision_id enrich 후 cohort 누적 대기). 현황만 보고.
    try:
        from collections import Counter
        journal = Settings.journal_path
        seq_n = 0
        seq_with_did = 0
        if journal.exists():
            for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("event_type") == "seq_health_observe":
                    seq_n += 1
                    if rec.get("payload", {}).get("decision_id"):
                        seq_with_did += 1
        out["tracks"]["seq_3axis"] = {
            "events": seq_n, "with_decision_id": seq_with_did,
            "ready": False,
            "verdict": (f"분석기 미작성 + decision_id 동반 {seq_with_did}/{seq_n} "
                        f"(enrich 후 누적 대기 → analyze_seq_health.py 작성 시점=cohort 충분 후)"),
        }
    except Exception as exc:  # noqa: BLE001
        out["tracks"]["seq_3axis"] = {"error": str(exc)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = collect(args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"=== enforce-readiness monitor (venue={res['venue']}, gate n>={res['min_n']}) ===")
    for name, t in res["tracks"].items():
        if "error" in t:
            print(f"  [{name}] ERROR: {t['error']}")
            continue
        ready = "✅READY" if t.get("ready") else "⏳"
        print(f"  [{name}] {ready} events={t.get('events')} joined={t.get('joined','-')}")
        print(f"      {t.get('verdict','')[:160]}")
    any_ready = any(t.get("ready") for t in res["tracks"].values() if isinstance(t, dict))
    print(f"\n  → {'enforce 후보 있음 — /codex-quant 후 결정' if any_ready else '전부 누적 대기(즉흥 enforce 금지)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
