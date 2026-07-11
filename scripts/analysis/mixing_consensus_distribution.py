#!/usr/bin/env python3
"""오프라인 검증 — ρ̂-shrinkage 결합기(레버 #2) 배수 분포 (W2-S5, 교체 전 검증).

목적(plan.md §2 W2-S5 게이트 2·3):
  과거 entry_decisions 로그(기존 소스 재사용)에서 최근 표본으로
    ① **구(등가중 가정)** vs **신(N_eff 할인)** consensus 사이즈 배수 분포 비교,
    ② ρ̄ 추정이 fade family 에서 실제 높게 나오는지(research 실측 N_eff≈1.9 재현),
    ③ Ledoit-Wolf δ̂ 소표본 자가적응(타깃 수렴) 확인.
  → 배수가 [MIN,MAX] 안에서 합리적으로 퍼지는지, ρ̄ 이 상관 family 에서 높은지 출력 인용.

데이터 소스(SSOT, 신규 수집 신설 0):
  data/learning/entry_decisions.jsonl `bases`(결정별 동시발화 엔진×side) — build_engine_corr_map.py 와
  동일. 런타임 ρ̂ 제공자 = build_engine_corr_map.build() 의 `side_corr`(조건부 방향상관 = N_eff 입력).
  LW 추정기(trade.strategy.mixing) = research 정식 EWMA→LW 실증.

Read-only(봇 로직·.env 무변경). 파일은 스트리밍(--tail = bounded memory).
Usage:
  python3 scripts/analysis/mixing_consensus_distribution.py --tail 20000
  python3 scripts/analysis/mixing_consensus_distribution.py --tail 50000 --top-engines 25
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402
from scripts.analysis.build_engine_corr_map import build as build_corr_map  # noqa: E402
from trade.strategy import mixing as mx  # noqa: E402

ENTRY_DECISIONS = Settings.entry_decisions_path


class _Sig:
    """consensus_size_mult 입력용 경량 신호."""
    __slots__ = ("symbol", "side", "engine_name")

    def __init__(self, symbol: str, side: str, engine: str) -> None:
        self.symbol = symbol
        self.side = side
        self.engine_name = engine


def _percentiles(vals: List[float]) -> Dict[str, float]:
    if not vals:
        return {}
    s = sorted(vals)
    n = len(s)

    def q(p: float) -> float:
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return s[idx]

    return {
        "n": n, "min": s[0], "p10": q(0.10), "median": statistics.median(s),
        "mean": statistics.fmean(s), "p90": q(0.90), "max": s[-1],
    }


def _fmt(d: Dict[str, float]) -> str:
    if not d:
        return "(빈 표본)"
    return (f"n={d['n']} min={d['min']:.3f} p10={d['p10']:.3f} median={d['median']:.3f} "
            f"mean={d['mean']:.3f} p90={d['p90']:.3f} max={d['max']:.3f}")


def _iter_tail(path: Path, tail: int):
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        yield from (deque(f, maxlen=tail) if tail > 0 else f)


def run(path: Path, tail: int, top_engines: int) -> int:
    if not path.exists():
        print(f"입력 없음: {path}", file=sys.stderr)
        return 1

    # ── (A) 런타임 ρ̂ 제공자 = side_corr 맵(build_engine_corr_map 재사용) ──────────────────────
    corr_map = build_corr_map(path, min_cofire=20, tail=tail)
    side_corr_lookup: Dict[Any, Optional[float]] = {}
    for meta in (corr_map.get("pairs") or {}).values():
        if meta.get("low_confidence") or meta.get("side_corr") is None:
            continue
        a, b = str(meta.get("a")), str(meta.get("b"))
        side_corr_lookup[f"{a}+{b}"] = float(meta["side_corr"])
        side_corr_lookup[f"{b}+{a}"] = float(meta["side_corr"])
    print(f"[corr map] scope=tail({tail}) rows={corr_map.get('n_rows')} "
          f"pairs={corr_map.get('n_pairs')} (min_cofire=20, low_conf 제외 후 lookup "
          f"페어={len(side_corr_lookup)//2}) rho_bar_side_corr={corr_map.get('rho_bar_side_corr')}")

    # ── (B) 배수 분포: 구(등가중 ρ̄=0) vs 신(side_corr N_eff 할인) ──────────────────────────────
    mult_old: List[float] = []
    mult_new: List[float] = []
    neff_old: List[float] = []
    neff_new: List[float] = []
    rho_new: List[float] = []
    k_agree_all: List[float] = []
    n_multi = 0

    # ── (C) LW 실증용 관측벡터(top-N 활성 엔진) ─────────────────────────────────────────────
    top_engs = [e for e, _ in sorted(
        ((e, meta.get("n_fires", 0)) for e, meta in (corr_map.get("engines") or {}).items()),
        key=lambda kv: -kv[1])[:top_engines]]
    # W2-S9 S3: 문서화된 CRYPTO_MIXING_EWMA_LAMBDA(mixing.py:52·ENV_FLAGS_HISTORY '오프라인 전용')를
    # 실제 소비 — 유령 노브 해소. 미설정/비숫자 → 0.97 기본(OnlineCorrEstimator._finite 가 sanitize).
    est = mx.OnlineCorrEstimator(top_engs, lambda_=os.getenv("CRYPTO_MIXING_EWMA_LAMBDA") or 0.97)
    obs_matrix: List[List[float]] = []
    idx = {e: i for i, e in enumerate(top_engs)}

    for line in _iter_tail(path, tail):
        line = line.strip()
        if not line:
            continue
        try:
            rec = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        bases = rec.get("bases")
        if not isinstance(bases, list) or not bases:
            continue
        chosen_side = str(rec.get("side") or "").lower()
        chosen_eng = str(rec.get("chosen_engine") or "")
        symbol = str((rec.get("context") or {}).get("symbol") or rec.get("symbol") or "BTCUSDT")
        if not chosen_side or not chosen_eng:
            continue
        cands = [_Sig(symbol, str(b.get("side") or ""), str(b.get("engine") or ""))
                 for b in bases if isinstance(b, dict) and b.get("engine")]
        chosen = _Sig(symbol, chosen_side, chosen_eng)

        r_old = mx.consensus_size_mult(cands, chosen, corr_lookup=_ZeroCorr())   # 등가중(ρ̄=0)
        r_new = mx.consensus_size_mult(cands, chosen, corr_lookup=side_corr_lookup)
        mult_old.append(r_old.size_mult)
        mult_new.append(r_new.size_mult)
        neff_old.append(r_old.n_eff_agree)
        neff_new.append(r_new.n_eff_agree)
        k_agree_all.append(r_old.k_agree)
        if r_new.k_agree > 1:
            rho_new.append(r_new.rho_bar_agree)
            n_multi += 1

        # LW 관측벡터: 동시발화 엔진 side sign(top-N 만).
        sides = {str(b.get("engine")): b.get("side") for b in bases if isinstance(b, dict)}
        est.update(sides)
        vec = [0.0] * len(top_engs)
        for eng, sd in sides.items():
            i = idx.get(eng)
            if i is not None:
                vec[i] = float(mx._side_sign(sd))
        obs_matrix.append(vec)

    print()
    print("=== consensus 사이즈 배수 분포 (구 등가중 ρ̄=0  vs  신 side_corr N_eff 할인) ===")
    print(f"  동의 엔진 수 K       : {_fmt(_percentiles(k_agree_all))}")
    print(f"  구(등가중) 배수      : {_fmt(_percentiles(mult_old))}")
    print(f"  신(N_eff 할인) 배수  : {_fmt(_percentiles(mult_new))}")
    print(f"  구 N_eff_agree(=K)   : {_fmt(_percentiles(neff_old))}")
    print(f"  신 N_eff_agree(할인) : {_fmt(_percentiles(neff_new))}")
    print(f"  신 ρ̄(K>1 동의만)    : {_fmt(_percentiles(rho_new))}  (다엔진 합의 결정 {n_multi}건)")

    # ── (D) fade family ρ̄·N_eff (research 실측 N_eff≈1.9 재현) ───────────────────────────────
    fade_family = ["Breakdown", "LongShortRatioFlatFunding", "LiquidityGap", "AlBrooks2nd",
                   "LongShortRatioExtreme"]
    present = [e for e in fade_family if e in (corr_map.get("engines") or {})]
    if len(present) >= 2:
        rho_fam = mx.average_pairwise_corr(side_corr_lookup, present, rho_prior=0.8)
        neff_fam = mx.effective_breadth(side_corr_lookup, present, rho_prior=0.8)
        print()
        print(f"=== fade family {present} ===")
        print(f"  ρ̄={rho_fam:.3f}  N_eff={neff_fam:.3f}  (구 등가중 N_eff={len(present)}) "
              f"→ research N_eff≈1.9 대조")

    # ── (E) Ledoit-Wolf δ̂ (research EWMA→LW 실증) ────────────────────────────────────────────
    if len(obs_matrix) >= 2 and len(top_engs) >= 2:
        _, delta_full, r_bar_full = mx.ledoit_wolf_constant_corr(obs_matrix)
        _, delta_small, r_bar_small = mx.ledoit_wolf_constant_corr(obs_matrix[:30])
        print()
        print("=== Ledoit-Wolf constant-corr shrinkage (top 활성 엔진 side-시그널) ===")
        print(f"  전체 표본 T={len(obs_matrix)}: δ̂={delta_full:.4f}  r̄={r_bar_full:.4f}")
        print(f"  소표본  T=30 : δ̂={delta_small:.4f}  r̄={r_bar_small:.4f}  "
              f"(소표본일수록 δ̂↑ = 타깃 수렴 자가적응)")
        print(f"  EWMA(λ=0.97) 유효표본 T_eff≈{est.n_eff_sample():.1f}, n_obs={est.n_obs}")

    print()
    print("[해석] 신 배수가 구 배수보다 좁게(중복 할인) 분포하고, fade family ρ̄ 이 높아 N_eff 가 K 보다 "
          "크게 축소되면 레버 #2 가 이중카운트를 해소하는 것. 배수는 env [MIN,MAX] 안(0 금지).")
    return 0


class _ZeroCorr:
    """등가중(구) 가정 — 모든 페어 상관 0(할인 없음, N_eff=K)."""
    def __call__(self, a: str, b: str) -> float:
        return 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    ap.add_argument("--tail", type=int, default=20000, help="최근 N 결정만(bounded memory)")
    ap.add_argument("--top-engines", type=int, default=20, help="LW 관측벡터 열 수(최활성 엔진)")
    args = ap.parse_args(argv)
    return run(Path(args.path), args.tail, args.top_engines)


if __name__ == "__main__":
    raise SystemExit(main())
