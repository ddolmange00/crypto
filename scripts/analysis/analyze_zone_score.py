#!/usr/bin/env python3
"""S/R zone_score S2 — component IC + 다중공선성 상관행렬 (S3 가중치 도출 토대).

⚠️ [Wave1 S4 2026-07-11] zf_* 상시 emit 은 프룬됨(H-8, 강도 SSOT = trade/levels/cluster.py) — 본 분석기는
**프룬 이전 과거 entry_decisions 로그 전용**(신규 데이터 미축적). 재계측이 필요하면 emit 복원이 선행.

구 zone_score S1/S1-rest 가 진입마다 9 component 정규화 feature(zf_sup_*/zf_res_*)를 entry_decisions
context 에 observe 기록했다. 본 분석기는 forward net-R(reconstruct SSOT)과 join 해:
- **component 별 Spearman IC**(feature↔net-R) + verdict(KEEP/DROP/INSUFFICIENT) — IC>0 만 S3 가중 대상
  (IC≤0 = 무변별/역방향 → weight 0). 박사패널 established: 가중 전 IC 측정(conviction AUC 0.49 재방 차단).
- **component 간 상관행렬**(다중공선성 — 같은 OHLC 파생 그룹 정량). |corr| 높은 쌍 = S3 그룹보정 대상
  (가격기하 그룹 내부 max, 유동성 그룹 가산 + effective-N).

side-매칭: long → 지지존(zf_sup_*), short → 저항존(zf_res_*) = 진입이 실제 쓴 setup zone 품질.
net_R = build_learning_positions SSOT(r_multiple_net, apply_fill_guard). venue=paper(메인넷-가격).
⚠️ Read-only 측정 도구. S3 가중/등급 enforce 는 본 IC + /codex-quant(다중공선성·다중검정 PBO) 후 별도.
Usage: python3 scripts/analyze_zone_score.py [--venue paper] [--json] [--min-n 20]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path

# 구 zone_score(현 trade/levels/cluster.py) ZoneFeatures.as_observe_dict 키(zf_ 접두 제거) — 과거 로그 스키마.
_COMPONENTS = [
    "pivot_prominence", "retest", "family_diversity", "recency", "width_precision",
    "volume_at_level", "vp_proximity", "vwap_proximity", "ema_proximity",
    "liq_proximity",   # R-4: 청산 magnet 직교 family — IC loop 측정 대상(noise면 R-6 down-weight)
]
# 박사패널 상관 그룹(다중공선성): 가격기하(OHLC 파생, 高상관 의심) vs 유동성/거래량(준독립).
_PRICE_GEO_GROUP = {"pivot_prominence", "retest", "family_diversity", "recency", "width_precision"}
_LIQUIDITY_GROUP = {"volume_at_level", "vp_proximity", "vwap_proximity", "ema_proximity", "liq_proximity"}


def _load(path: Path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        side = str(r.get("side") or "").lower()
        if side not in ("long", "short"):
            continue
        ctx = r.get("context") or {}
        pre = "zf_sup_" if side == "long" else "zf_res_"   # long=지지존, short=저항존
        feats = {}
        for comp in _COMPONENTS:
            v = ctx.get(pre + comp)
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(fv):   # Codex S2: NaN/Inf(legacy JSONL) 거짓 IC 차단
                feats[comp] = fv
        if not feats:
            continue
        out.append({"decision_id": str(r.get("decision_id") or ""), "side": side, "feats": feats})
    return out


def _netr_by_decision(venue: str):
    """decision_id → r_multiple_net (build_learning_positions SSOT). exit_depth/eligibility 와 동형."""
    try:
        from engine.learn.review.position_reconstructor import build_learning_positions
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
    id_to_decision = {str(t.get("id")): str(t.get("decision_id"))
                      for t in trades if t.get("id") and t.get("decision_id")}
    try:
        positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in positions:
        did = id_to_decision.get(str(getattr(pos, "opener_id", "") or ""))
        nr = getattr(pos, "r_multiple_net", None)
        if did and nr is not None:
            out[did] = float(nr)
    return out


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 20):
    from engine.learn.review.feature_ic import spearman_ic, ic_verdict

    rows = _load(path)
    netr = _netr_by_decision(venue)
    joined = []   # (feats, net_r)
    for r in rows:
        did = r["decision_id"]
        if did and did in netr:
            joined.append((r["feats"], netr[did]))

    # 1. component 별 IC (feature ↔ net-R). 부호 명시(KEEP+ = +IC, KEEP- = 역방향 → S3 가중서 제외/반전).
    def _dir_verdict(ic, n):
        base = ic_verdict(ic, n, min_n=min_n)
        if base != "KEEP" or ic is None:
            return base
        return "KEEP+" if ic > 0 else "KEEP-"   # Codex S2: 음IC 를 KEEP 로 오채택 차단

    comp_ic = {}
    for comp in _COMPONENTS:
        pairs = [(f.get(comp), nr) for f, nr in joined]
        n = sum(1 for f, _ in joined if f.get(comp) is not None)
        ic = spearman_ic(pairs)
        comp_ic[comp] = {
            "ic": ic, "n": n, "verdict": _dir_verdict(ic, n),
            "group": "price_geo" if comp in _PRICE_GEO_GROUP else "liquidity",
        }

    # 2. 상관행렬 (다중공선성 — spearman_ic 를 (feat_a, feat_b) 쌍에 재사용 = 순위상관).
    # Codex S1: 표본수 게이트(pair_n>=min_n) — 3표본 우연상관이 S3 그룹보정으로 새는 것 차단.
    corr = {}
    high_pairs = []   # |corr|>=0.7 ∧ n>=min_n = 중복가중 위험(S3 그룹보정 대상)
    for i, a in enumerate(_COMPONENTS):
        for b in _COMPONENTS[i + 1:]:
            pair_vals = [(f.get(a), f.get(b)) for f, _ in joined]
            pair_n = sum(1 for x, y in pair_vals if x is not None and y is not None)
            c = spearman_ic(pair_vals)
            if c is not None:
                corr[f"{a}×{b}"] = {"corr": c, "n": pair_n}
                if pair_n >= min_n and abs(c) >= 0.7:
                    same_grp = (a in _PRICE_GEO_GROUP) == (b in _PRICE_GEO_GROUP)
                    high_pairs.append({"pair": f"{a}×{b}", "corr": c, "n": pair_n,
                                       "same_group": same_grp})

    keep = [c for c, v in comp_ic.items() if v["verdict"] == "KEEP+"]
    n_joined = len(joined)
    if n_joined == 0:
        verdict = ("데이터 없음 — zf_* emit 은 S4(2026-07-11)에서 프룬됨(신규 미축적). "
                   "본 분석기는 프룬 이전 과거 로그 전용 — 재계측하려면 emit 복원 선행.")
    elif n_joined < min_n:
        verdict = f"INSUFFICIENT: joined n={n_joined} < {min_n} — 섀도우 누적 대기(rows={len(rows)})."
    else:
        verdict = (f"IC 측정 가능(n={n_joined}). KEEP(+IC) component: {keep or '없음'}. "
                   f"高상관(|r|≥0.7) 쌍 {len(high_pairs)}개 → S3 그룹보정. "
                   f"다음: IC>0 그룹보정 가중(S3) + /codex-quant(다중공선성·다중검정 PBO·단조성).")
    return {
        "venue": venue, "min_n": min_n, "rows": len(rows), "joined": n_joined,
        "component_ic": comp_ic,
        "high_corr_pairs": sorted(high_pairs, key=lambda x: -abs(x["corr"])),
        "n_corr_pairs": len(corr),
        "keep_components": keep,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    args = ap.parse_args(argv)
    res = analyze(Path(args.path), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"zone_score component IC — venue={res['venue']}, rows={res['rows']}, joined={res['joined']}")
    print("  component IC (feature ↔ net-R):")
    for comp, v in res["component_ic"].items():
        ic = v["ic"] if v["ic"] is not None else "—"
        print(f"    {comp:18s} [{v['group']:9s}] IC={ic} n={v['n']} {v['verdict']}")
    print(f"  高상관(|r|≥0.7) 쌍 ({len(res['high_corr_pairs'])}/{res['n_corr_pairs']}, 다중공선성):")
    for p in res["high_corr_pairs"][:10]:
        print(f"    {p['pair']:40s} r={p['corr']} same_group={p['same_group']}")
    print(f"  KEEP(+IC): {res['keep_components']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
