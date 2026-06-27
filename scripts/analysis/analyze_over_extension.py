#!/usr/bin/env python3
"""over_extension_gate enforce 판정: 끝자락(FOMO/overextended) 회피가 +EV 인가 데이터로 판정.

배경: over_extension_gate(engine/execute/execution/over_extension_gate.py)는 진입 geometry(끝자락 신장)
×flow(추격 확인) 2-factor 로 would_action(pass/block/size_down/queue_pullback)을 산출하나 현재
**observe**(executor.py:1039-1082, 임계 placeholder). observe 라 would_block 후보도 실제 진입됨 →
그 진입의 forward net-R 을 보면 "막았어야 했나"를 데이터로 판정할 수 있다(주인님 도리: PF 레버=
entry/selectivity, 끝자락 FOMO=악몽 회피). 데이터 미차단(over_extension_observe 11k+ 누적).

## EV 프레임 (enforce '끝자락 차단' vs baseline '전부 진입')
observe 에선 would_block 후보도 진입(net-R 측정 가능). enforce 시 would_block→진입 안 함(R=0).
per-signal EV delta(block) = 0 − baseline_net_R = −net_R. 즉 would_block 진입들의 net-R 합이
**음수**면 → 막는 게 손실 회피 = enforce +EV. would_pass(통과시킬 것)는 baseline 비교군.
size_down: delta = net_R·(frac−1). queue_pullback: 별 트랙(pullback EV, 여기선 분류만).

ext_score 검증: ext_score 버킷이 높을수록 net-R 이 나빠지면 = 게이트 점수가 손실 예측력 보유.

net_R = reconstruct_positions SSOT(r_multiple_net, fee 반영). decision_id→opener_id→trade_log
decision_id 환원으로 join(analyze_pullback_queue.py 패턴 재사용). venue=paper.

## enforce 게이트
would_block(또는 size_down) cohort n≥30 + join coverage 충분 + 그 cohort mean net-R 유의 음수
→ enforce 후보(즉, 막는 게 +EV). 미달/양수 → enforce 금지(feedback_trading_algo_vetting).

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/analyze_over_extension.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:   # 스크립트 직접 실행 시 engine import 가능하게(analyze_mfe_path 패턴)
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
JOURNAL = Settings.journal_path
_ACTIONS = ("pass", "block", "size_down", "queue_pullback")


def _load_events(journal: Path):
    if not journal.exists():
        return []
    out = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        # R9(2026-06-23): 저널 이벤트명 over_extension_observe → over_extension(observe 폐기).
        # 레거시 누적분(11k+)+신규 opt-in 데이터 둘 다 수집.
        if rec.get("event_type") not in ("over_extension", "over_extension_observe"):
            continue
        out.append(rec.get("payload", {}))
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


def _welch_t(a, b):
    """Welch t-stat for mean(a) − mean(b) (등분산 미가정). 반환 (t, df) 또는 (None, None).

    t<0 = a 평균이 b 보다 낮음. 표본<2 또는 분산 0 이면 (None, None)(검정 불가).
    scipy 미사용(stdlib statistics) — n≥30 양쪽이면 df 커서 normal 근사 유효."""
    import statistics
    a = [x for x in a if x is not None and math.isfinite(x)]
    b = [x for x in b if x is not None and math.isfinite(x)]
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None, None
    va, vb = statistics.variance(a), statistics.variance(b)
    sea, seb = va / na, vb / nb
    denom = sea + seb
    if denom <= 0:
        return None, None
    t = (statistics.mean(a) - statistics.mean(b)) / math.sqrt(denom)
    try:
        df = denom ** 2 / ((sea ** 2 / (na - 1)) + (seb ** 2 / (nb - 1)))
    except ZeroDivisionError:
        df = None
    return t, df   # raw(미반올림) — 게이트 비교는 raw, 표시만 반올림(Codex S2: round-before-compare 회피)


# one-sided 95% t-critical (보수): enforce 는 n≥30 양쪽 강제 → Welch df ≥ min(n)−1 = 29.
# t(df=29, one-sided .95)=1.699 > normal 1.645. df≥29 전 구간에서 임계가 단조감소하므로 1.70 이면
# *모든* df≥29 에서 보수적으로 유효(작은 df 에서 normal 1.645 가 anti-conservative 던 것 교정, Codex S2).
_WELCH_ONE_SIDED_95 = 1.70


def _ext_bucket(score):
    try:
        s = float(score)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(s):   # nan/inf 는 버킷 불가 → '?'
        return "?"
    if s < 0.2:
        return "0.0-0.2"
    if s < 0.4:
        return "0.2-0.4"
    if s < 0.6:
        return "0.4-0.6"
    if s < 0.8:
        return "0.6-0.8"
    return "0.8-1.0"


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_events(journal)
    netr = _netr_by_decision(venue)

    by_action = defaultdict(list)        # would_action -> [net_r]
    by_ext_bucket = defaultdict(list)    # ext bucket -> [net_r]
    action_counts = defaultdict(int)
    joined = 0
    for p in events:
        # R9(2026-06-23): 신규 over_extension 이벤트는 payload."action", 레거시는 "would_action".
        action = p.get("would_action") or p.get("action") or "?"
        action_counts[action] += 1
        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_action[action].append(nr)
        by_ext_bucket[_ext_bucket(p.get("ext_score"))].append(nr)

    n_total = len(events)
    block_stats = _stats(by_action.get("block", []))
    pass_stats = _stats(by_action.get("pass", []))
    size_down_stats = _stats(by_action.get("size_down", []))

    # ── enforce 게이트 (task 2-1 기준 = "block net-R 이 pass 보다 *유의하게* 나쁨", n≥30 양쪽) ──
    # ⚠️ 과거 기준(block<0 절대)은 task 게이트와 불일치 + marginal-negative false-positive:
    #   게이트가 *least-bad* cohort 를 block 으로 잡고 *worst* cohort 를 pass 시키면(=ext_score 역전)
    #   block<0 만 보면 "enforce +EV" 로 오green-light → 실은 better cohort 차단 + 진짜 손실원(pass) 방치.
    #   → block<0(국소 EV: 막으면 손실회피) AND block<pass 유의(게이트 변별 유효) AND n≥30 양쪽 전부 충족 필요.
    block_n, block_mean = block_stats["n"], block_stats["mean"]
    pass_n, pass_mean = pass_stats["n"], pass_stats["mean"]
    t_bp_raw, df_bp_raw = _welch_t(by_action.get("block", []), by_action.get("pass", []))
    # block 이 pass 보다 *유의하게* 낮은가 — raw t 로 비교(round-before-compare 회피, Codex S2).
    # 임계=df-aware 보수값(n≥30 양쪽→df≥29 보장→1.70 이 전 구간 유효).
    block_sig_worse = (t_bp_raw is not None and t_bp_raw <= -_WELCH_ONE_SIDED_95)
    t_bp = round(t_bp_raw, 3) if t_bp_raw is not None else None      # 표시용
    df_bp = round(df_bp_raw, 1) if df_bp_raw is not None else None
    both_n_ok = block_n >= min_n and pass_n >= min_n
    block_loss = block_mean is not None and block_mean < 0
    block_worse_than_pass = (block_mean is not None and pass_mean is not None and block_mean < pass_mean)
    enforce_block_ready = bool(both_n_ok and block_loss and block_sig_worse)

    if enforce_block_ready:
        verdict = (f"ENFORCE-BLOCK +EV: block 진입 {block_n}건 mean net-R={block_mean} < pass {pass_n}건 "
                   f"{pass_mean} (Welch t={t_bp}, df={df_bp}) → 게이트가 손실원 변별 + 끝자락 차단 +EV. "
                   f"/codex-quant 후 enforce 승격 후보")
    elif both_n_ok and not block_worse_than_pass:
        verdict = (f"ENFORCE 비권장(게이트 역전/비변별): block {block_n}건 mean net-R={block_mean} ≥ "
                   f"pass {pass_n}건 {pass_mean} → 게이트가 *덜 나쁜* cohort 를 차단·*더 나쁜* cohort 통과. "
                   f"막으면 better cohort 손실 + 진짜 손실원(pass) 방치. enforce 금지")
    elif both_n_ok and block_worse_than_pass and not block_sig_worse:
        verdict = (f"INSUFFICIENT(유의성): block {block_mean} < pass {pass_mean} 이나 Welch t={t_bp} "
                   f"> −1.645(노이즈 미분리). 표본 누적 대기. 즉흥 enforce 금지")
    elif both_n_ok and not block_loss:
        verdict = (f"ENFORCE-BLOCK 비권장: block 진입 {block_n}건 mean net-R={block_mean} (>=0) "
                   f"→ 막으면 오히려 +EV 진입 손실(끝자락 차단 무효)")
    else:
        _dir = ""
        if block_mean is not None and pass_mean is not None and not block_worse_than_pass:
            _dir = (f" ⚠️ 현 방향성 = enforce thesis 와 *반대*(block {block_mean} ≥ pass {pass_mean}, "
                    f"끝물이 덜 나쁨) — 표본 채워도 이 패턴 지속 시 enforce 불가")
        verdict = (f"INSUFFICIENT(표본): block n={block_n}/pass n={pass_n} (< {min_n} 양쪽 필요) — "
                   f"데이터 누적/매매빈도 대기 (join_total={joined}/{n_total}). 즉흥 enforce 금지{_dir}")

    # ext_score 버킷 예측력 = 게이트 전제("끝물↑ → net-R↓") 검증. ext↑ 인데 net-R↑(또는 무관)이면 전제 미성립.
    ext_buckets = {b: _stats(by_ext_bucket[b]) for b in sorted(by_ext_bucket)}
    _bt = [(b, st["mean"]) for b, st in ext_buckets.items() if st["mean"] is not None and st["n"] >= 3]
    ext_trend = None
    if len(_bt) >= 2:
        lo_mean, hi_mean = _bt[0][1], _bt[-1][1]  # 낮은 ext 버킷 vs 높은 ext 버킷 (key 오름차순)
        # 게이트 전제 성립 = 높은 ext 버킷이 더 나쁨(net-R 낮음). 반대면 'inverted'(전제 반증).
        ext_trend = {
            "low_bucket": _bt[0][0], "low_mean": lo_mean,
            "high_bucket": _bt[-1][0], "high_mean": hi_mean,
            "premise_holds": bool(hi_mean < lo_mean),
            "note": ("높은 ext 가 더 나쁨(전제 성립)" if hi_mean < lo_mean
                     else "높은 ext 가 더 좋음/무관(전제 반증 — 끝물↑≠손실↑)"),
        }

    return {
        "venue": venue, "min_n": min_n,
        "n_total_events": n_total,
        "forward_join": {"joined": joined, "coverage": round(joined / n_total, 4) if n_total else 0.0,
                         "netr_decisions_available": len(netr),
                         # Codex S2: over_extension_observe 는 fee/risk/fill 게이트 *전*에 기록 →
                         # joined cohort = '체결·청산까지 생존한 subset'(survivorship). block 이 이 subset 에서
                         # least-bad 라는 사실은 enforce 정당성을 *더* 약화(살아남은 끝물도 안 나쁨).
                         "caveat": "joined=fill+close-surviving subset (observe fires pre-fee/risk/fill)"},
        "action_counts": dict(action_counts),
        "net_r_by_action": {
            "block": block_stats, "pass": pass_stats, "size_down": size_down_stats,
            "queue_pullback": _stats(by_action.get("queue_pullback", [])),
        },
        "net_r_by_ext_bucket": ext_buckets,
        "block_vs_pass": {
            "block_mean": block_mean, "pass_mean": pass_mean,
            "delta": (round(block_mean - pass_mean, 4) if (block_mean is not None and pass_mean is not None)
                      else None),
            "welch_t": t_bp, "welch_df": df_bp,
            "block_worse_than_pass": block_worse_than_pass, "significant": block_sig_worse,
            "both_n_ok": both_n_ok,
        },
        "ext_score_premise": ext_trend,
        "enforce_block_ready": enforce_block_ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--journal", default=str(JOURNAL))
    args = ap.parse_args(argv)
    res = analyze(Path(args.journal), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"over_extension cohort (venue={res['venue']}, events={res['n_total_events']})")
    print(f"  action counts: {res['action_counts']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} coverage={fj['coverage']} netr_avail={fj['netr_decisions_available']}")
    print("  net-R by would_action:")
    for a, st in res["net_r_by_action"].items():
        print(f"    {a:14s}: {st}")
    print("  net-R by ext_score bucket (게이트 점수 예측력):")
    for b, st in res["net_r_by_ext_bucket"].items():
        print(f"    {b}: {st}")
    bvp = res["block_vs_pass"]
    print(f"  block vs pass: delta={bvp['delta']} welch_t={bvp['welch_t']} "
          f"worse={bvp['block_worse_than_pass']} sig={bvp['significant']} both_n_ok={bvp['both_n_ok']}")
    prem = res["ext_score_premise"]
    if prem:
        print(f"  ext_score 전제(끝물↑→net-R↓): premise_holds={prem['premise_holds']} — {prem['note']}")
    print(f"  enforce_block_ready={res['enforce_block_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
