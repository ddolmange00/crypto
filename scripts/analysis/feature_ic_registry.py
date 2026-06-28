"""scripts/feature_ic_registry.py — Feature Registry / IC 측정 (#4, 2026-06-14). READ-ONLY.

TARGET_ARCHITECTURE 원칙 2: Feature → **IC** → Calibration → Score. 각 candidate feature 의 단독 net-R
변별력을 *한 곳에서* 랭킹해, IC 유의미한 feature 만 후속 Score(가중합성)에 넣게 한다(conviction AUC 0.49
재방지). 기존 cohort analyzer(per-feature ad-hoc)와 달리 **전 feature 통합 IC 랭킹**.

join: build_learning_positions(venue, net-R SSOT — fill-artifact/stale/external-close 제외, sibling
analyze_conditional_ev 와 동일) ↔ entry_decisions.jsonl context. 연속형=Spearman IC, 범주형=net-R spread.
⚠️ 작은 n 에서 IC 는 노이즈 → verdict 는 표시용(라이브 Score 게이트는 forward OOS+codex 후, 원칙 2).

Usage: python3 scripts/feature_ic_registry.py [--venue paper] [--min-n 20] [--cat-min-n 8] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
from engine.learn.review.feature_ic import categorical_net_r, ic_verdict, spearman_ic  # noqa: E402

# 연속형 feature(context 기록 스칼라) — 없는 키는 None→자동 제외(robust).
NUMERIC = [
    "rvol_15m", "fear_greed", "rs_percentile", "rs_vs_btc_pct", "oi_change_pct", "funding_rate",
    "atr_pct_15m", "long_short_ratio", "long_short_ratio_pct", "room_fav_r", "eqr_room_fav_r",
    "eqs_rr", "tp1_r", "tp_room_ratio", "conviction", "n_bases", "sector_percentile", "speed_pct",
    # ①-갭1/갭2 + C-slice A→A' 결정채널·시장상태 신호(2026-06-21) — entry_decisions context 영속분의
    # forward-IC 측정 대상 등록(이전엔 journal 만 되고 측정 누락=measurement dead-link 해소). 봇ON 데이터 후 IC.
    "market_state_score", "market_conviction", "market_br_eff", "market_coverage",
    "sq_score", "zstr_sup_strength", "zstr_res_strength",
    "scn_pa_confidence", "of_state_confidence", "consensus_strength", "consensus_boost_v2",
]
# 범주형 feature(context/top-level) — net-R spread 로 변별력 측정.
CATEGORICAL = [
    "chosen_engine", "symbol", "side", "regime", "regime_label", "trend_1h", "trend_4h",
    "regime_verdict", "elig_verdict", "appr_character", "appr_thesis_aligned",
    "capitulation_1h", "btc_thesis_aligned", "tp_vs_structure",
    # C-slice A→A' 범주 신호(2026-06-21) — forward-IC 변별 측정 대상.
    "of_state", "scn_pa_route_agrees", "scn_pa_class", "pattern_tier",
]


def _load_netr(venue: str) -> dict:
    from engine.learn.review.position_reconstructor import build_learning_positions
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(Settings.trade_log_path)
    id2dec = {str(t.get("id")): str(t.get("decision_id"))
              for t in trades if t.get("id") and t.get("decision_id")}
    out = {}
    for p in build_learning_positions(trades, venue=venue, apply_fill_guard=True):
        oid = getattr(p, "opener_id", "") or ""
        nr = getattr(p, "r_multiple_net", None)
        did = id2dec.get(str(oid))
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _load_context() -> dict:
    decs = {}
    fp = Settings.entry_decisions_path
    if not fp.exists():
        return decs
    for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            d = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        did = d.get("decision_id")
        if did:
            decs[did] = d
    return decs


def _get(dec: dict, key: str):
    """context 우선, 없으면 top-level."""
    c = dec.get("context", {}) or {}
    if key in c:
        return c[key]
    return dec.get(key)


def build_registry(venue: str, min_n: int, cat_min_n: int) -> dict:
    netr = _load_netr(venue)
    ctx = _load_context()
    joined = [(ctx[did], nr) for did, nr in netr.items() if did in ctx]

    numeric_out = {}
    for key in NUMERIC:
        pairs = [(_get(dec, key), nr) for dec, nr in joined]
        valid = [(f, r) for f, r in pairs if f is not None]
        ic = spearman_ic(pairs)
        numeric_out[key] = {"n": len(valid), "ic": ic,
                            "verdict": ic_verdict(ic, len(valid), min_n=min_n)}

    categorical_out = {}
    for key in CATEGORICAL:
        groups = defaultdict(list)
        for dec, nr in joined:
            v = _get(dec, key)
            if v is not None:
                groups[str(v)].append(nr)
        categorical_out[key] = categorical_net_r(groups, min_n=cat_min_n)

    return {"venue": venue, "n_joined": len(joined),
            "numeric": numeric_out, "categorical": categorical_out}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=20)
    ap.add_argument("--cat-min-n", type=int, default=8)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    reg = build_registry(args.venue, args.min_n, args.cat_min_n)
    out_path = ROOT / "data" / "feature_ic_registry.json"
    try:
        out_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    if args.json:
        print(json.dumps(reg, ensure_ascii=False, indent=2))
        return 0

    print(f"=== Feature IC Registry (venue={reg['venue']}, joined n={reg['n_joined']}) ===")
    if reg["n_joined"] < args.min_n:
        print(f"⚠️ 표본 부족(n={reg['n_joined']} < {args.min_n}) — IC 잠정·노이즈. 누적 후 재실행.")
    print("\n[연속형 — |IC| 내림차순]  (KEEP=정보있음·부호=방향 / DROP=무변별 / INSUFF=표본부족)")
    for key, v in sorted(reg["numeric"].items(),
                         key=lambda kv: abs(kv[1]["ic"] or 0.0), reverse=True):
        ic = v["ic"]
        print(f"  {key:<22} n={v['n']:<4} IC={ic if ic is not None else '  n/a':>7} {v['verdict']}")
    print("\n[범주형 — net-R spread 내림차순]")
    for key, v in sorted(reg["categorical"].items(),
                         key=lambda kv: (kv[1]["spread"] or -9), reverse=True):
        sp = v["spread"]
        if sp is None:
            print(f"  {key:<22} n_qual={v['n_qualified']:<3} spread=  n/a  (표본부족)")
        else:
            print(f"  {key:<22} n_qual={v['n_qualified']:<3} spread={sp:>+7} "
                  f"best={v['best']}({reg['categorical'][key]['per_category'][v['best']]['mean_net_r']:+}) "
                  f"worst={v['worst']}({reg['categorical'][key]['per_category'][v['worst']]['mean_net_r']:+})")
    print(f"\n→ data/feature_ic_registry.json 저장. ⚠️ 라이브 Score 게이트는 forward OOS+codex 후(원칙 2).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
