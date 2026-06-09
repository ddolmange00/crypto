"""크래시-내성 selectivity 배치 (배터리 불안정 노트북 대응 — 2026-06-08).

워크플로(10 병렬 에이전트)가 정전으로 2회 사망 → 각 에이전트가 피처를 매번 재빌드해 느렸고
완료 전 죽으면 0건. 본 배치는: ① 피처/신호 **1회만 빌드해 메모리 캐시**(전체 ~2분) ② 각 필터
결과를 **즉시 jsonl append+flush**(crash 시 부분결과 보존) ③ 재시작시 done set skip(resume).

질문(메이커 연구 후속): 선별 필터가 1m −EV 이벤트를 *OOS*(시간분할+held-out 심볼)에서 +EV로
뒤집는가? survivor = test_net>0 AND holdout_net>0 AND n_test≥150 (TRAIN만 개선=과적합 기각).

usage: python3 scripts/run_selectivity_batch.py          # 실행/이어하기
       python3 scripts/run_selectivity_batch.py --report # 결과 요약(생존자 정렬)
출력: pipeline/results/selectivity_batch_results.jsonl
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import scalp_selectivity_study as sss
from scalp_selectivity_study import (Features, build_features, evaluate, gen_signals,
                                     load, parse_filter, passes_filter)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "pipeline" / "results" / "selectivity_batch_results.jsonl"

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
HOLDOUTS = ["SOLUSDT", "ETHUSDT"]
MODES = ["meanrev", "momentum"]
TRAIN_FRAC = 0.7
K, DROP, GAP = 10, 0.01, 10
TP, SL, WINDOW, HORIZON, OFFSET = 0.005, 0.005, 2, 10, 2.0
THROUGH = True
N_MIN = 150  # OOS 최소 표본

# ── 가설 그리드 (워크플로 10 패밀리를 필터 spec 으로 평탄화) ────────────────────────
FILTERS: List[str] = [
    "",  # baseline
    # rsi_extreme
    "rsi<20", "rsi<25", "rsi<30", "rsi>70", "rsi>75", "rsi>80",
    # rvol_regime
    "rvol>2", "rvol>3", "rvol>4", "rvol<1",
    # geometry_stretch
    "stretch_abs>2", "stretch_abs>3", "stretch_abs>4", "stretch<-3", "stretch>3",
    # htf_trend (flags)
    "htf_aligned", "htf_counter",
    # vol_regime
    "atrpct>0.003", "atrpct<0.002",
    # consec_exhaust
    "consec>=4", "consec>=5", "consec>=6",
    # conviction_trigger
    "body>0.6", "cum_abs>0.015", "cum_abs>0.02",
    # session_time (UTC)
    "hour>=13,hour<=21", "hour>=7,hour<=15", "hour>=0,hour<=8",
    # multifactor_stack
    "rsi<25,rvol>2", "rsi<25,htf_aligned", "stretch_abs>2,rvol>3",
    "rsi<25,rvol>2,htf_aligned", "consec>=5,rsi<30", "rsi<25,rvol>3,stretch_abs>2",
]


def _key(spec: str, mode: str, holdout: str) -> str:
    return f"{spec}|{mode}|{holdout}"


def _load_done() -> set:
    if not OUT.exists():
        return set()
    done = set()
    with open(OUT) as f:
        for line in f:
            try:
                d = json.loads(line)
                done.add(_key(d["spec"], d["mode"], d["holdout"]))
            except Exception:
                continue
    return done


def _wavg(pairs: List[Tuple[float, int]]) -> float:
    tot = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / tot if tot else 0.0


def eval_group(data: Dict[str, List], feats: Dict[str, Features],
               sigs: Dict[Tuple[str, str], List[Tuple[int, str]]],
               sym_list: List[str], mode: str, lo: float, hi: float,
               terms) -> Optional[dict]:
    """sym_list 의 [lo,hi) 봉구간 신호에 필터 적용 후 evaluate. weighted 집계."""
    tk: List[Tuple[float, int]] = []
    mk: List[Tuple[float, int]] = []
    fr: List[Tuple[float, int]] = []
    af: List[Tuple[float, int]] = []
    am: List[Tuple[float, int]] = []
    n_tot = 0
    for s in sym_list:
        bars = data[s]
        sss.bars_ref = bars  # hour 피처용 전역
        fx = feats[s]
        n = len(bars)
        i0, i1 = int(n * lo), int(n * hi)
        sub = [(i, sd) for (i, sd) in sigs[(s, mode)]
               if i0 <= i < i1 and (not terms or passes_filter(fx, i, sd, terms))]
        e = evaluate(bars, sub, tp=TP, sl=SL, window=WINDOW, horizon=HORIZON,
                     offset_bps=OFFSET, through=THROUGH)
        if e is None:
            continue
        tk.append((e.taker_net, e.n)); mk.append((e.maker_port, e.n))
        fr.append((e.fill_rate, e.n)); af.append((e.advsel_filled, e.n))
        am.append((e.advsel_missed, e.n)); n_tot += e.n
    if n_tot == 0:
        return None
    return {"n": n_tot, "taker_net": _wavg(tk), "maker_port": _wavg(mk),
            "fill": _wavg(fr), "advsel_filled": _wavg(af), "advsel_missed": _wavg(am)}


def run() -> None:
    print("=== selectivity 배치 — 피처/신호 1회 빌드(캐시) ===")
    data: Dict[str, List] = {}
    feats: Dict[str, Features] = {}
    for s in SYMBOLS:
        b = load(s)
        if len(b) < 5000:
            print(f"  {s}: 1m 데이터 부족 skip"); continue
        data[s] = b
        feats[s] = build_features(b, load(s, "15m"), K)
        print(f"  {s}: features built ({len(b)} bars)")
    sigs: Dict[Tuple[str, str], List[Tuple[int, str]]] = {}
    for s in data:
        for mode in MODES:
            sigs[(s, mode)] = gen_signals(data[s], K, DROP, GAP, mode == "momentum")
    print(f"  signals cached. 그리드: {len(FILTERS)} 필터 × {len(MODES)} mode × {len(HOLDOUTS)} holdout")

    done = _load_done()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    n_new = 0
    with open(OUT, "a") as out:
        for spec in FILTERS:
            terms = parse_filter(spec) if spec else []
            for mode in MODES:
                for holdout in HOLDOUTS:
                    k = _key(spec, mode, holdout)
                    if k in done:
                        continue
                    select = [s for s in data if s != holdout]
                    tr = eval_group(data, feats, sigs, select, mode, 0.0, TRAIN_FRAC, terms)
                    te = eval_group(data, feats, sigs, select, mode, TRAIN_FRAC, 1.0, terms)
                    ho = eval_group(data, feats, sigs, [holdout], mode, 0.0, 1.0, terms) if holdout in data else None
                    survivor = bool(te and ho and te["taker_net"] > 0 and ho["taker_net"] > 0
                                    and te["n"] >= N_MIN and ho["n"] >= N_MIN)
                    rec = {"spec": spec or "(baseline)", "mode": mode, "holdout": holdout,
                           "train": tr, "test": te, "holdout_eval": ho, "survivor": survivor}
                    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    out.flush()
                    n_new += 1
                    tag = "★SURV" if survivor else ""
                    tn = f"{te['taker_net']*100:+.4f}" if te else "n/a"
                    hn = f"{ho['taker_net']*100:+.4f}" if ho else "n/a"
                    print(f"  [{spec or 'baseline':28s}] {mode:8s} ho={holdout:8s} "
                          f"test={tn}% hold={hn}% {tag}")
    print(f"\n완료(+{n_new} new). 총 결과: {len(done)+n_new}. → {OUT}")
    report()


def report() -> None:
    if not OUT.exists():
        print("결과 없음"); return
    recs = []
    with open(OUT) as f:
        for line in f:
            try:
                recs.append(json.loads(line))
            except Exception:
                continue
    survs = [r for r in recs if r.get("survivor")]
    print(f"\n=== SURVIVOR ({len(survs)}/{len(recs)}) — test_net>0 & holdout_net>0 & n≥{N_MIN} ===")
    # spec+mode 별로 양 holdout 모두 survivor 인지(진짜 robust)
    by_sm: Dict[Tuple[str, str], List[dict]] = {}
    for r in recs:
        by_sm.setdefault((r["spec"], r["mode"]), []).append(r)
    robust = []
    for (spec, mode), rs in by_sm.items():
        surv_ho = [r for r in rs if r.get("survivor")]
        if len(surv_ho) >= 2:  # 양 holdout 모두 생존
            avg_test = st.mean(r["test"]["taker_net"] for r in rs if r.get("test"))
            robust.append((avg_test, spec, mode, len(surv_ho)))
    robust.sort(reverse=True)
    print(f"\n=== ROBUST (양 holdout 모두 생존) {len(robust)}개 ===")
    if not robust:
        print("  없음 — 1m 일반 selectivity 로는 OOS +EV 엣지 미발견(강한 결론).")
    for avg_test, spec, mode, nho in robust:
        print(f"  {spec:30s} {mode:8s} avg_test_net={avg_test*100:+.4f}%  holdouts={nho}/2")
    # baseline 참고
    print("\n=== baseline (참고) ===")
    for r in recs:
        if r["spec"] == "(baseline)" and r["test"]:
            print(f"  {r['mode']:8s} ho={r['holdout']:8s} test={r['test']['taker_net']*100:+.4f}% "
                  f"hold={r['holdout_eval']['taker_net']*100:+.4f}%" if r["holdout_eval"] else "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.report:
        report()
    else:
        run()


if __name__ == "__main__":
    main()
