"""Paired challenger A/B (PnL 개편 Phase 5b) — challenger 가 live champion 을 이기나(같은 캔들).

같은 스캔(스냅샷)에서 champion(live preset)과 challenger(ab_preset 대체 preset)를 동일 기준
(horizon shadow)으로 로깅 → (symbol, 시각버킷) 페어링 → delta = challenger_net − champion_net.
**같은 캔들 비교라 시장 regime 교란이 제거된 인과적 A/B**(Phase 4 epoch=관측, 5a gate=준인과
보다 깨끗). champion = shadow_kind "paired_champion"(bot.py 라이브 훅), challenger = "ab_preset"
(shadow_preset_runtime). both closed(would_net_pnl_pct) → 페어.

verdict(challenger preset 별 delta 평균):
- challenger_better: LCB>0 → challenger 가 champion 대비 유의하게 우수(승격 후보).
- champion_better: UCB<0 → live 가 더 나음(challenger 기각).
- inconclusive / accumulating(N<min).

net 기준(왕복비용 차감). horizon 가정치(IMP-278). ⚠️ challenger 미설정(CRYPTO_AB_SHADOW_PRESETS)
시 데이터 0 — forward-looking. 페어링은 (symbol, ±window_sec) — 인접 스캔 오페어 차단(Codex S2).
⚠️ champion = 게이트 *이전* 선택 신호(preset 신호품질 비교지 실제 체결 보장 아님 — 게이트 차단
여부는 Phase 5a gate_ab 의 몫). 즉 "preset A vs preset B 가 같은 캔들에서 어느 쪽이 나은 신호를
뽑나"의 비교다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from engine.learn.review.ci_stats import ci_z_bonferroni, mean_ci

MIN_SAMPLE = 20      # 페어 누적이 느려 epoch/gate(30)보다 낮춤
PAIR_WINDOW_SEC = 20.0   # champion↔challenger 페어링 시간창(< scan_interval 30s → 인접스캔 오페어 차단, Codex S2)


def _parse_ts(ts: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(ts))
    except (ValueError, TypeError):
        return None


def _net(r: Mapping[str, Any]) -> Any:
    v = r.get("would_net_pnl_pct")
    return v if isinstance(v, (int, float)) else None


def analyze_paired_challenger(
    records: Sequence[Mapping[str, Any]],
    *,
    min_sample: int = MIN_SAMPLE,
    window_sec: float = PAIR_WINDOW_SEC,
) -> Dict[str, Any]:
    """champion↔challenger 페어 delta 분석. challenger preset 별 우열 판정.

    페어링: 각 challenger 를 **같은 symbol·시간창(window_sec) 내 가장 가까운 champion** 1개와
    매칭(challenger 1개=페어 1개 최대). minute-bucket 대신 window → 같은 분 2회 스캔 오페어 차단.
    """
    champs: List[tuple] = []   # (symbol, ts_dt, net)
    challs: List[tuple] = []   # (symbol, ts_dt, net, preset)
    for r in records:
        if not isinstance(r, dict) or r.get("status") != "closed":
            continue
        net = _net(r)
        if net is None:
            continue
        ts = _parse_ts(r.get("ts"))
        if ts is None:
            continue
        sym = str(r.get("symbol", "")).upper()
        kind = r.get("shadow_kind")
        if kind == "paired_champion":
            champs.append((sym, ts, float(net)))
        elif kind == "ab_preset":
            challs.append((sym, ts, float(net), str(r.get("preset_name") or "?")))

    champs_by_sym: Dict[str, List[tuple]] = {}
    for c in champs:
        champs_by_sym.setdefault(c[0], []).append(c)

    pairs: List[dict] = []
    for sym, ts, ch_net, preset in challs:
        best = None
        best_dt = None
        for c in champs_by_sym.get(sym, []):
            diff = abs((ts - c[1]).total_seconds())
            if diff <= window_sec and (best_dt is None or diff < best_dt):
                best, best_dt = c, diff
        if best is None:
            continue
        pairs.append({
            "symbol": sym,
            "challenger_preset": preset,
            "champion_net": round(best[2], 4),
            "challenger_net": round(ch_net, 4),
            "delta": ch_net - best[2],
        })

    by_preset: Dict[str, List[float]] = {}
    for p in pairs:
        by_preset.setdefault(p["challenger_preset"], []).append(p["delta"])

    k = sum(1 for v in by_preset.values() if len(v) >= min_sample)
    z = ci_z_bonferroni(k)

    groups: List[dict] = []
    for preset in sorted(by_preset, key=lambda g: -len(by_preset[g])):
        deltas = by_preset[preset]
        n, mean, std, lcb, ucb = mean_ci(deltas, z)
        wins = sum(1 for d in deltas if d > 0)
        if n < min_sample:
            verdict = "accumulating"
        elif lcb is not None and lcb > 0:
            verdict = "challenger_better"
        elif ucb is not None and ucb < 0:
            verdict = "champion_better"
        else:
            verdict = "inconclusive"
        groups.append({
            "challenger_preset": preset,
            "n_pairs": n,
            "avg_delta_pct": round(mean, 4),
            "lcb": round(lcb, 4) if lcb is not None else None,
            "ucb": round(ucb, 4) if ucb is not None else None,
            "challenger_win_rate": round(wins / n * 100.0, 1) if n else 0.0,
            "verdict": verdict,
        })

    return {
        "groups": groups,
        "n_pairs": len(pairs),
        "n_champions": len(champs),
        "n_challenger_signals": len(challs),
        "window_sec": window_sec,
        "min_sample": min_sample,
        "ci_z": round(z, 4),
        "ci_method": "wald_normal_bonferroni_2sided",
        "outcome_basis": "horizon_counterfactual_paired",   # 실 SL/TP 아님(IMP-278)
        "note": "같은 캔들 challenger vs champion delta(regime 교란 제거). challenger 미설정 시 0.",
    }
