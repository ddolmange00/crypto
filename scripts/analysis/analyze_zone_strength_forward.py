#!/usr/bin/env python3
"""R-3 — ZoneStrength forward 검증 (SR_OBSERVE_REDESIGN.md §4, G2).

슬라이스 B 가 만든 compute_zone_strength 가 *실제로* zone hold/break 를 예측하는지(AUC>0.55) +
strength decile 이 hold-rate 와 단조 증가하는지(등급 정당화) offline 실증한다. 봇 데이터 불요 —
공개 klines 직접(정책 허용 무인증 가격읽기). R-1(base strength)·R-2(approach_mod) 둘 다 검증.

방법(lookahead 차단 — analyze_sr_quality 규율 재사용):
 - 각 bar i(warmup 후) candles[:i+1] *만* 으로 build_tf_levels(find_swing=right-confirmation → 미확정
   swing 미포함) → nearest 지지/저항 GradedZone.
 - 그 zone 의 ZoneStrength 를 *재계산 없이 라이브와 동일 함수*(compute_zone_features→compute_zone_strength,
   S4 이후 trade.levels.cluster)로 산출. ctx(VP/VWAP/EMA proximity)는 hist 에서 빌드
   (engine_profile._zone_strength_ctx 로직 동형).
 - forward 라벨: fwd 봉 [i+1, i+K] 에서 _react(zone, side) → (tested, reacted=hold/break). detection 은
   과거봉, 라벨은 미래봉 = 누설 없음.
 - tested 표본만 (strength, reacted) 적재 → decile hold-rate 단조성 + compute_auc(strength, hold).
   base(approach_mod=0) vs approach-adjusted(R-2) AUC 비교 = R-2 정당화 검정.
   ⚠️ auc_approach 는 *근사*(Codex S2): approach_character 임계는 15m 튜닝인데 1h/4h hist 를 candles_15m 로
   래핑해 적용 → 비-15m TF 에선 라이브 R-2 와 완전 동일 입력 아님. base AUC 가 주 결과(이건 정확).
   ⚠️ select_directional_sr(generic nearest touch) — 라이브 zstr 은 select_style_sr(squeeze-aware target).
   즉 본 검증 = *generic S/R touch 에서 현 가중치가 hold/break 가르나*(라이브 setup-entry 전용 AUC 아님, 보수적 하한).

read-only. 봇/데이터 무변경. Usage:
  python3 scripts/analyze_zone_strength_forward.py [--symbols BTCUSDT,ETHUSDT] [--tfs 1h,4h]
      [--bars 1000] [--fwd 20] [--step 2] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 재사용(재구현 0): klines fetch + forward 라벨러 + 상수 — analyze_sr_quality SSOT.
from scripts.analysis.analyze_sr_quality import _klines, _react  # noqa: E402
from trade.levels.api import (  # noqa: E402
    build_tf_levels, select_directional_sr, SRLevelMap,
)
from trade.levels.cluster import (  # noqa: E402  (S4: 구 engine/observe/analysis/zone_score 승계)
    compute_zone_features, compute_zone_strength, ZoneScoreContext,
)
from engine.observe.analysis.volume_profile import compute_volume_profile  # noqa: E402
from engine.observe.analysis.vwap import compute_vwap  # noqa: E402
from engine.observe.analysis.technical import ema_series  # noqa: E402
from engine.observe.analysis.approach_character import (  # noqa: E402
    classify_approach_character, approach_strength_mod,
)
from engine.learn.review.confidence_calibration import compute_auc  # noqa: E402

_WARMUP = 200       # build_tf_levels + VP/EMA200 안정 표본
_N_DECILES = 10


def _build_ctx(hist, atr: float):
    """hist → (vol_ref, ZoneScoreContext) — engine_profile._zone_strength_ctx 로직 동형(재구현 아닌 미러)."""
    vols = sorted(float(getattr(c, "volume", 0.0) or 0.0) for c in hist[-20:])
    vol_ref = vols[len(vols) // 2] if vols else None
    if atr <= 0:
        return vol_ref, None
    try:
        vp = compute_volume_profile(hist)
        vw = compute_vwap(hist)
        closes = [float(getattr(c, "close", 0.0) or 0.0) for c in hist]
        emas = tuple((p, ema_series(closes, p)[-1]) for p in (20, 50, 100, 200) if len(closes) >= p)
        # R-4: liq density map(hist 캔들, lookahead-safe) → 직교 family 입력(라이브 _zone_strength_ctx 동형)
        _liq = ()
        try:
            from engine.observe.analysis.liquidation_map import build_liquidation_density_map
            _lqm = build_liquidation_density_map(hist)
            if _lqm is not None:
                _liq = tuple((float(z.price), float(getattr(z, "notional_weight", 0.0) or 0.0))
                             for z in (list(_lqm.long_zones) + list(_lqm.short_zones)) if getattr(z, "price", 0.0))
        except Exception:  # noqa: BLE001
            _liq = ()
        return vol_ref, ZoneScoreContext(
            atr=atr, poc=vp.poc if vp else None, vah=vp.vah if vp else None,
            val=vp.val if vp else None, vwap=vw.vwap if vw else None, emas=emas,
            liq_levels=_liq,
        )
    except Exception:  # noqa: BLE001 — proximity 실패 = base feature 만(ctx None)
        return vol_ref, None


def _strength(zone, vol_ref, ctx, approach_mod: float) -> float:
    feat = compute_zone_features(zone, vol_ref=vol_ref, ctx=ctx)
    return float(compute_zone_strength(feat, approach_mod=approach_mod).strength)


def _strength_full(zone, vol_ref, ctx):
    """R-4b: (strength, floor_ok, n_fam) — 모집단 분할 subset 조건 산출용. n_fam = present confluence family 수
    (struct 항상 + vwap/ema/liq 비-None). floor_ok = 절대floor 통과(touch≥1∧prom≥micro∧coverage≥thr)."""
    feat = compute_zone_features(zone, vol_ref=vol_ref, ctx=ctx)
    zs = compute_zone_strength(feat)
    n_fam = 1 + sum(1 for x in (feat.vwap_proximity, feat.ema_proximity, feat.liq_proximity) if x is not None)
    return float(zs.strength), bool(zs.floor_ok), n_fam


def _approach_char(hist, side: str):
    """hist → approach character(orderly/panic/neutral). 모집단 필터(setup-entry-like)용."""
    snap = types.SimpleNamespace(candles_15m=tuple(hist))
    appr = classify_approach_character(snap, side)
    return (appr or {}).get("character", "neutral")


def _approach_mod(hist, side: str, zone_role: str) -> float:
    """hist 를 snapshot wrap → classify_approach_character → approach_strength_mod(다가가는 zone)."""
    snap = types.SimpleNamespace(candles_15m=tuple(hist))   # candles_attr 기본 'candles_15m' 재사용
    appr = classify_approach_character(snap, side)
    return approach_strength_mod(appr, zone_role)


def _decile_holdrates(pairs):
    """[(strength, hold)] → decile 별 (n, hold_rate) + 단조성(증가 쌍 비율)."""
    if len(pairs) < _N_DECILES * 2:
        return [], None
    ps = sorted(pairs, key=lambda x: x[0])
    out = []
    step = len(ps) / _N_DECILES
    for d in range(_N_DECILES):
        seg = ps[int(d * step):int((d + 1) * step)]
        if not seg:
            continue
        hr = sum(1 for _, h in seg if h) / len(seg)
        out.append((len(seg), round(hr, 3)))
    rates = [hr for _, hr in out]
    # 단조성 = 인접 decile 비감소 비율(1.0=완전단조 증가)
    mono = (sum(1 for a, b in zip(rates, rates[1:]) if b >= a) / (len(rates) - 1)
            if len(rates) > 1 else None)
    return out, (round(mono, 3) if mono is not None else None)


def _subset_auc(samples, pred):
    """pred(rec)==True 인 sample subset 의 pooled AUC + n + hold_rate. None if 표본부족/단일클래스."""
    sub = [r for r in samples if pred(r)]
    if len(sub) < 30:
        return {"n": len(sub), "auc": None, "hold": None}
    auc = compute_auc([r["s"] for r in sub], [r["hold"] for r in sub])
    hr = sum(1 for r in sub if r["hold"]) / len(sub)
    return {"n": len(sub), "auc": (round(auc, 4) if auc is not None else None), "hold": round(hr, 3)}


def analyze(symbols, tfs, bars, fwd, step):
    out = {}
    pool = []   # R-4b: 전역 pooled sample 기록(모집단 분할 subset AUC) — {s, hold, floor_ok, n_fam, orderly}
    for sym in symbols:
        for tf in tfs:
            try:
                cs = _klines(sym, tf, bars)[:-1]   # 마지막 진행봉 drop(Codex S3 — forming candle 미사용)
            except Exception as exc:  # noqa: BLE001
                out[f"{sym}:{tf}"] = {"error": str(exc)}
                continue
            base, appr = [], []   # (strength, hold)
            n = len(cs)
            for i in range(_WARMUP, n - fwd, step):
                hist = cs[:i + 1]
                mark = hist[-1].close
                tl = build_tf_levels(hist, tf, mark)
                if tl is None or tl.atr <= 0:
                    continue
                atr = tl.atr
                srmap = SRLevelMap(current_price=mark, by_tf={tf: tl})
                d = select_directional_sr(srmap, (tf,), mark)
                vol_ref, ctx = _build_ctx(hist, atr)
                fwd_c = cs[i + 1:i + 1 + fwd]
                for zone, side, role, aside in (
                    (d.nearest_support, "support", "support", "long"),
                    (d.nearest_resistance, "resistance", "resistance", "short"),
                ):
                    if zone is None:
                        continue
                    lvl = float(zone.center)
                    if side == "support" and lvl >= mark:
                        continue
                    if side == "resistance" and lvl <= mark:
                        continue
                    tested, reacted = _react(lvl, side, fwd_c, atr)
                    if not tested:
                        continue
                    s_base, floor_ok, n_fam = _strength_full(zone, vol_ref, ctx)
                    base.append((s_base, bool(reacted)))
                    amod = _approach_mod(hist, aside, role)
                    appr.append((_strength(zone, vol_ref, ctx, amod), bool(reacted)))
                    pool.append({"s": s_base, "hold": bool(reacted), "floor_ok": floor_ok,
                                 "n_fam": n_fam, "orderly": _approach_char(hist, aside) == "orderly"})
            base_dec, base_mono = _decile_holdrates(base)
            out[f"{sym}:{tf}"] = {
                "samples": len(base),
                "hold_rate": round(sum(1 for _, h in base if h) / len(base), 3) if base else None,
                "auc_base": (round(a, 4) if (a := compute_auc([s for s, _ in base], [h for _, h in base])) is not None else None),
                "auc_approach": (round(a, 4) if (a := compute_auc([s for s, _ in appr], [h for _, h in appr])) is not None else None),
                "monotonicity_base": base_mono,
            }
    # R-4b 모집단 분할(pooled, 결정적): generic 전체 vs setup-entry-like subset.
    out["__subsets__"] = {
        "all": _subset_auc(pool, lambda r: True),
        "floor_ok": _subset_auc(pool, lambda r: r["floor_ok"]),
        "orderly": _subset_auc(pool, lambda r: r["orderly"]),
        "n_fam>=3": _subset_auc(pool, lambda r: r["n_fam"] >= 3),
        "floor_ok&orderly": _subset_auc(pool, lambda r: r["floor_ok"] and r["orderly"]),
    }
    return out


def _fmt(res):
    lines = ["", "ZoneStrength forward 검증 — AUC>0.55 ∧ decile 단조 증가 시 strength=hold 예측 정당(G2).", ""]
    subsets = res.pop("__subsets__", None)
    auc_b, auc_a, ns = [], [], 0
    for k in sorted(res):
        r = res[k]
        if "error" in r:
            lines.append(f"  {k:16s} ERROR {r['error']}")
            continue
        ns += r["samples"]
        if r["auc_base"] is not None:
            auc_b.append(r["auc_base"])
        if r["auc_approach"] is not None:
            auc_a.append(r["auc_approach"])
        lines.append(f"  {k:16s} n={r['samples']:5d} hold={r['hold_rate']} "
                     f"AUC_base={r['auc_base']} AUC_appr={r['auc_approach']} mono={r['monotonicity_base']}")
    if auc_b:
        mb = round(sum(auc_b) / len(auc_b), 4)
        ma = round(sum(auc_a) / len(auc_a), 4) if auc_a else None
        lines += ["", f"  종합 n={ns} | per-slice AUC 평균(pooled 아님) base={mb} appr={ma}(근사)",
                  f"  평결: {'✅ strength 예측력 有(AUC>0.55)' if mb > 0.55 else '❌ 변별 미달(AUC≤0.55)'}"
                  f" | approach 기여: {'＋' if (ma and ma > mb) else '中立/－'}"]
    # R-4b 모집단 분할(pooled) — generic 전체 vs setup-entry-like subset 의 AUC 비교(결정적).
    if subsets:
        lines += ["", "  ── 모집단 분할(pooled AUC) — subset 이 generic 0.49 와 유의差면 'static quality는 *선택* 모집단서 정보적' ──"]
        _all = subsets.get("all", {})
        for name in ("all", "floor_ok", "orderly", "n_fam>=3", "floor_ok&orderly"):
            sv = subsets.get(name, {})
            delta = (f" Δ={round(sv['auc'] - _all['auc'], 4):+}" if (sv.get("auc") and _all.get("auc")) else "")
            lines.append(f"    {name:18s} n={sv.get('n',0):5d} AUC={sv.get('auc')} hold={sv.get('hold')}{delta}")
        lines.append("    → subset AUC 가 0.55+ 또는 all 대비 유의 상승이면 R-6 정당(선택 모집단서 변별), "
                     "아니면 static zone-quality 약함 확정→R-5/R-6 pivot.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tfs", default="1h,4h")
    ap.add_argument("--bars", type=int, default=1000)
    ap.add_argument("--fwd", type=int, default=20)
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = analyze(a.symbols.split(","), a.tfs.split(","), a.bars, a.fwd, a.step)
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else _fmt(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
