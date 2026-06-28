#!/usr/bin/env python3
"""P4 — TF-blind vs TF-aware S/R 좌표 괴리 측정 (TF_STYLE_SR_REDESIGN P4).

대표님 "지지구간을 잘못보고있다" 의 정량화. 현 진입(confluence zone_map)이 쓰는 **merged**
S/R(zone_support/resist_price)은 전 TF 병합 + 순수 근접이라 *대부분 1d/htf* 를 가리킨다는
가설을, engine_profile 가 진입마다 함께 기록한 **TF-aware** per-TF 스윙 S/R(sr_15m/1h/4h)과
대조해 검증한다.

측정:
 - long → 거래대상 레벨 = support. merged(zone_support_price) ↔ sr_15m/1h/4h_sup 각 %거리.
 - short → resistance. merged(zone_resist_price) ↔ sr_15m/1h/4h_res 각 %거리.
 - merged 와 **가장 가까운** TF = merged 가 실제로 추종하는 TF. trade_style 별 stratify →
   "scalp/day 인데 merged 가 4h 를 추종(15m 과 먼)" = TF-mismatch(조기청산 손실 뿌리) 정량화.

Read-only. net-R 채점은 P5(별건). 본 분석기는 *좌표 괴리*만 측정(서술).
Usage: python3 scripts/analyze_tf_sr_divergence.py [--json] [--min-n 30] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path

_TFS = ("15m", "1h", "4h")


def _f(v):
    try:
        x = float(v)
        return x if x == x else None  # NaN guard
    except (TypeError, ValueError):
        return None


def _load(path: Path, limit: int = 0):
    """진입행 중 merged + per-TF S/R 둘 다 있는 것만. side 별 거래대상 레벨로 정규화."""
    if not path.exists():
        return []
    out = []
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    if limit > 0:
        lines = lines[-limit:]   # 최근 N행(신규 키는 최근에만 채워짐)
    for line in lines:
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        side = str(r.get("side") or "").lower()
        entry = _f(r.get("entry_price"))
        if not entry or entry <= 0 or side not in ("long", "short"):
            continue
        # 거래대상 레벨: long=support / short=resistance.
        if side == "long":
            merged = _f(ctx.get("zone_support_price"))
            tf_levels = {tf: _f(ctx.get(f"sr_{tf}_sup")) for tf in _TFS}
        else:
            merged = _f(ctx.get("zone_resist_price"))
            tf_levels = {tf: _f(ctx.get(f"sr_{tf}_res")) for tf in _TFS}
        if merged is None or all(v is None for v in tf_levels.values()):
            continue
        gaps = {tf: (abs(merged - lv) / entry * 100.0) for tf, lv in tf_levels.items()
                if lv is not None}
        if not gaps:
            continue
        out.append({
            "style": str(r.get("trade_style") or "?").lower(),
            "side": side,
            "engine": str(r.get("chosen_engine") or "?"),
            "gaps": gaps,                                  # tf → %거리
            "closest_tf": min(gaps, key=gaps.get),         # merged 가 추종하는 TF
        })
    return out


def _fmt(x):
    return "—" if x is None else f"{x:.3f}%"


def analyze(path: Path = ENTRY_DECISIONS, min_n: int = 30, limit: int = 0):
    rows = _load(path, limit=limit)
    n = len(rows)
    by_style_gap = defaultdict(lambda: defaultdict(list))   # style → tf → [gap]
    by_style_closest = defaultdict(lambda: defaultdict(int))  # style → closest_tf → count
    for r in rows:
        for tf, g in r["gaps"].items():
            by_style_gap[r["style"]][tf].append(g)
        by_style_closest[r["style"]][r["closest_tf"]] += 1

    report = {"n": n, "min_n": min_n, "by_style": {}}
    for style in sorted(by_style_gap):
        gaps = by_style_gap[style]
        closest = by_style_closest[style]
        sn = sum(closest.values())
        med = {tf: (round(median(gaps[tf]), 4) if gaps.get(tf) else None) for tf in _TFS}
        # merged 가 추종하는 TF = median 괴리 최소.
        valid_med = {tf: m for tf, m in med.items() if m is not None}
        tracks = min(valid_med, key=valid_med.get) if valid_med else None
        report["by_style"][style] = {
            "n": sn,
            "median_gap_to": med,                                  # merged↔각 TF median %거리
            "tracks_tf": tracks,                                   # merged 가 추종하는 TF
            "closest_tf_dist": {tf: closest.get(tf, 0) for tf in _TFS},  # 진입별 최근접 TF 분포
        }
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--limit", type=int, default=0, help="최근 N행만(신규 키는 최근에만 채워짐)")
    args = ap.parse_args()
    rep = analyze(min_n=args.min_n, limit=args.limit)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return
    print(f"\n=== TF-blind vs TF-aware S/R 괴리 (n={rep['n']}, min_n={rep['min_n']}) ===")
    if rep["n"] == 0:
        print("데이터 없음 — engine_profile per-TF S/R(P4) 계측 진입 누적 필요(봇 재시작 후).")
        return
    # 스타일별 적정 S/R TF (StyleSpec sr_tfs 의 대표 TF). merged 가 이와 다른 TF 추종 = mismatch.
    _expected_tf = {"scalp": "15m", "day": "1h", "swing": "4h"}
    for style, s in rep["by_style"].items():
        flag = ""
        exp = _expected_tf.get(style)
        if s["n"] >= args.min_n and exp is not None and s["tracks_tf"] != exp:
            flag = f"  ⚠️ TF-MISMATCH (merged S/R 이 {s['tracks_tf']} 추종, {style} 적정={exp})"
        print(f"\n[{style}] n={s['n']}{flag}")
        print(f"  merged ↔ TF median 거리: "
              + " | ".join(f"{tf}={_fmt(s['median_gap_to'][tf])}" for tf in _TFS))
        print(f"  merged 가 추종하는 TF(거리 최소): {s['tracks_tf']}")
        print(f"  진입별 최근접 TF 분포: "
              + " | ".join(f"{tf}={s['closest_tf_dist'][tf]}" for tf in _TFS))
    print("\n(좌표 괴리 서술 — net-R 채점=P5. enforce 전 /codex-quant.)")


if __name__ == "__main__":
    main()
