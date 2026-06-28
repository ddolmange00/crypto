#!/usr/bin/env python3
"""레짐 verdict cohort — "block 으로 판정된 진입이 allow 보다 net-R 이 나쁜가" 측정 (§Part 2 레짐 게이트).

근거: ``pipeline/board/reports/SYSTEM_DIAGNOSIS_REPORT_2026-06-12.md`` §Part 2. ``regime_classifier.
classify_momentum_verdict`` 이 진입 시점 시장상태(trend×vol×funding×OI)를 momentum verdict(allow/block/neutral)
로 합성한다. 본 분석기는 forward net-R 을 그 verdict 로 stratify 해 **레짐 게이트가 손실을 줄였을지**를
cohort 로 확정한다(enforce 전 검증).

## 중요 — verdict 는 *raw 필드에서 재유도* (engine_profile 의 observe 기록 키에 의존하지 않음)
``regime_classifier.classify_momentum_verdict`` 을 각 진입의 raw context(regime/trend_1h·4h/rvol_15m/funding_rate/
oi_change_pct)에 적용해 verdict 를 *재계산*한다. 이 raw 필드들은 IMP-280 이래 전 진입에 기록돼 있으므로
**``CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED`` 가 OFF(기본)여도** 기존 진입 전부에서 cohort 측정이 된다.
(observe 기록 키 regime_verdict 는 forward 편의·교차검증용이지 본 분석기의 의존성이 아니다.)

## 판정 프레임 (§Part 2-3)
- 가설: block(up_chop ∪ mid_rvol ∪ TF_mixed ∪ funding_neg) cohort 의 net-R 이 allow
  (trend_aligned ∩ OI_up ∩ (high_rvol ∨ funding_flat)) 보다 *유의하게 낮으면* → 레짐 게이트가
  손실을 구조적으로 줄인다(enforce 후보).
- ⚠️ 정직(표본): n=97 directional. allow cohort 는 좁아 thin(n<min_n) 가능 → 그땐 INSUFFICIENT.
  enforce(verdict→진입차단)는 cohort n≥min_n + /codex-quant 후에만(즉흥 금지).

net_R = reconstruct_positions SSOT(``build_learning_positions``: fill-artifact·stale·external-close
제외). decision_id→opener_id→trade_log join. venue=paper.

min_n: ``regime_gate_ready``(enforce 후보) cohort 문턱. **기본 30** — sibling gate-analyzer
(analyze_approach_character/analyze_exit_depth) + enforce 도리(n≥30, /codex-quant 후)와 일치. thin
포켓 탐색은 ``--min-n 8``(analyze_conditional_ev 스타일)로 명시 하향.

Read-only. Usage: python3 scripts/analyze_regime_ev.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path


def _load(path: Path):
    """entry_decisions → [{decision_id, verdict, regime_label, block_reasons, allow_met}].

    verdict 는 raw context 에서 classify_momentum_verdict 으로 *재유도*(observe 기록 키 비의존). classify_momentum_verdict
    이 None(전 입력 미상) 인 행은 제외.
    """
    from engine.observe.regime.regime_classifier import classify_momentum_verdict
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        rv = classify_momentum_verdict(
            regime_label=ctx.get("regime") or r.get("regime"),
            trend_1h=ctx.get("trend_1h"),
            trend_4h=ctx.get("trend_4h"),
            rvol_15m=ctx.get("rvol_15m"),
            funding_rate=ctx.get("funding_rate"),
            oi_change_pct=ctx.get("oi_change_pct"),
        )
        if rv is None:
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "verdict": rv["momentum_verdict"],
            "regime_label": rv["regime_label"],
            "block_reasons": rv["block_reasons"],
            "allow_met": rv["allow_conditions_met"],
        })
    return out


def _netr_by_decision(venue: str):
    # 학습 위생 SSOT(build_learning_positions: fill-artifact·stale·external-close 제외) 경유
    # (analyze_exit_depth / analyze_approach_character 와 동일 — bare reconstruct 오염 차단).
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


def _stats(vals):
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sum": 0.0, "win_rate": None, "pf": None}
    s = sum(vals)
    gw = sum(v for v in vals if v > 0)
    gl = -sum(v for v in vals if v < 0)
    pf = round(gw / gl, 2) if gl > 0 else (float("inf") if gw > 0 else 0.0)
    return {"n": n, "mean": round(s / n, 4), "sum": round(s, 3),
            "win_rate": round(sum(1 for v in vals if v > 0) / n, 3), "pf": pf}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_verdict = defaultdict(list)
    by_label = defaultdict(list)
    by_block_reason = defaultdict(list)   # 한 행이 복수 reason 이면 각 reason 에 가산
    block_vs_rest = defaultdict(list)     # "block" vs "non_block"(allow+neutral)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        v = r["verdict"]
        by_verdict[v].append(nr)
        by_label[r["regime_label"]].append(nr)
        for reason in (r["block_reasons"] or []):
            by_block_reason[reason].append(nr)
        block_vs_rest["block" if v == "block" else "non_block"].append(nr)

    block = _stats(by_verdict.get("block", []))
    allow = _stats(by_verdict.get("allow", []))
    neutral = _stats(by_verdict.get("neutral", []))
    blk = _stats(block_vs_rest.get("block", []))
    nonblk = _stats(block_vs_rest.get("non_block", []))

    # 게이트: *양 cohort* n≥min_n & block.mean < allow.mean → 레짐 게이트(allow/block) 손실 절감 후보.
    # 비교군 표본 바닥에 vacuous true 차단(Codex S2 — exit_depth/approach 와 동일 정합).
    gate_ready = (
        block["n"] >= min_n and allow["n"] >= min_n
        and block["mean"] is not None and allow["mean"] is not None
        and block["mean"] < allow["mean"]
    )
    # 보조: block vs non_block(=allow+neutral, 실제 enforce 가 suppress 할 집합)도 같은 게이트 형태로.
    block_vs_rest_ready = (
        blk["n"] >= min_n and nonblk["n"] >= min_n
        and blk["mean"] is not None and nonblk["mean"] is not None
        and blk["mean"] < nonblk["mean"]
    )

    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — entry_decisions 에 raw regime 필드 보유 진입 없음"
    elif joined == 0:
        verdict = f"join 0 — netr_available={len(netr)} 와 decision_id 교집합 없음(venue={venue})"
    elif block["n"] < min_n or allow["n"] < min_n:
        verdict = (f"INSUFFICIENT: block n={block['n']}·allow n={allow['n']} (둘 다 ≥{min_n} 필요) — "
                   f"누적 대기 (rows={n_total}, joined={joined}). allow 는 좁은 셀이라 thin 가능. "
                   f"참고: block_vs_non_block(block={blk['mean']} vs non_block={nonblk['mean']}, "
                   f"n={blk['n']}/{nonblk['n']}).")
    elif gate_ready:
        verdict = (f"레짐 게이트 손실절감 후보: block {block['n']}건 net-R={block['mean']} < allow "
                   f"{allow['n']}건 {allow['mean']} → §Part 2-3 'chop/극단funding 차단 + 추세/OI상승 허용' "
                   f"확증. ⚠️ enforce(verdict→진입차단)는 /codex-quant + (표본 확대) 후에만(directional n).")
    else:
        verdict = (f"변별 약함: block {block['mean']} vs allow {allow['mean']} — 레짐 verdict 가 net-R "
                   f"변별 미입증(또는 표본 부족). block_reason 세분/임계 재보정 또는 누적 필요.")

    return {
        "venue": venue, "min_n": min_n, "n_total": n_total, "joined": joined,
        "netr_available": len(netr),
        "net_r_by_verdict": {k: _stats(by_verdict[k]) for k in sorted(by_verdict)},
        "net_r_by_block_vs_rest": {"block": blk, "non_block": nonblk},
        "net_r_by_regime_label": {k: _stats(by_label[k]) for k in sorted(by_label)},
        "net_r_by_block_reason": {k: _stats(by_block_reason[k]) for k in sorted(by_block_reason)},
        "regime_gate_ready": gate_ready,
        "block_vs_rest_ready": block_vs_rest_ready,
        "verdict": verdict,
    }


def _fmt(st):
    if st["n"] == 0:
        return "n=0"
    pf = st.get("pf")
    pf_s = "inf" if pf == float("inf") else pf
    return (f"n={st['n']} mean={st['mean']:+.4f}R win={st['win_rate']} pf={pf_s} sum={st['sum']:+.2f}R")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    args = ap.parse_args(argv)
    res = analyze(Path(args.path), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0
    print(f"레짐 verdict cohort — venue={res['venue']}, rows={res['n_total']}, joined={res['joined']}, "
          f"netr_avail={res['netr_available']}, min_n={res['min_n']}")
    print("  net-R by verdict (allow/block/neutral):")
    for k in ("allow", "block", "neutral"):
        if k in res["net_r_by_verdict"]:
            print(f"    {k:8s}: {_fmt(res['net_r_by_verdict'][k])}")
    print("  net-R by block vs non_block (enforce 가 suppress 할 집합):")
    for k, st in res["net_r_by_block_vs_rest"].items():
        print(f"    {k:10s}: {_fmt(st)}")
    print("  net-R by block_reason (어느 조건이 더 출혈하나):")
    for k, st in res["net_r_by_block_reason"].items():
        print(f"    {k:12s}: {_fmt(st)}")
    print("  net-R by regime_label (stratify):")
    for k, st in res["net_r_by_regime_label"].items():
        print(f"    {k:12s}: {_fmt(st)}")
    print(f"  regime_gate_ready(block<allow, 둘 다 n≥{res['min_n']})={res['regime_gate_ready']} | "
          f"block_vs_rest_ready={res['block_vs_rest_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
