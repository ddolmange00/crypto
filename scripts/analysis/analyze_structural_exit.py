#!/usr/bin/env python3
"""B4 structural-exit (홀딩시간) cohort — "구조 도달 전에 timed-out 으로 잘렸나" 측정 (§16 관리층).

§16 B4 / m2_exit_timing.py barrier 미러를 **라이브 종료 트레이드**에 적용. 봇은 SCALP 60분
TIME_STOP 이 지배(trade_log exit_reason 대다수 TIME_STOP) → "구조(다음 반대 zone=B3 eqr_room_fav_r)에
*도달하기 전에* 시간컷으로 잘렸나"를 측정한다. 이게 §16 관리층의 핵심 레버(구조청산 +0.43R, G6).

## 조인 (전부 기존 observe 스트림, 추가 배관 0)
- reconstructor `build_learning_positions`(fill-artifact/stale/external-close 제외) → 깨끗한 net-R SSOT.
- entry_decisions(B3): `eqr_room_fav_r`(진입 시점 다음 반대 zone 까지 R = **구조 목표**)·side.
- reports/mfe_path.jsonl(IMP-356): decision_id 별 **peak_r = max(current_r)**(도달한 MFE_R) + time_stop_due.
- trade_log closer: `exit_reason`(TIME_STOP/TRAILING/SL…)·mfe_pct/mae_pct.

## 구조청산 분류 (각 종료 포지션)
- `reached_structure`: peak_r ≥ room_fav_r — 구조 목표 도달(held-to-structure 성공).
- `invalidated`: SL/구조붕괴(exit_reason SL 계열 또는 net_r ≤ −0.95) — 청산이 옳음.
- `premature_cut`: timeout 계열(TIME_STOP/TRAILING) & peak_r < room_fav_r & 미붕괴 = **구조 살아있는데 시간컷**
  (= §16 winner 조기절단 후보). room_remaining = room−peak, giveback = peak−net (테이블에 남긴 R).
- `other`: 나머지(TP1 부분 등).

## 판정 (정직)
premature_cut n≥min_n & net-R < reached_structure & room_remaining median>0 → "시간컷이 구조 전에 자름"
= 구조청산(intact 동안 보유)·style-매칭 청산 레버 확인. ⚠️ **본 측정은 hold *내* 실현만** 본다 — 청산 후
지속(held-to-structure 가 *정말* 더 벌었을지)은 못 본다(라이브는 청산 후 가격 미추적). 그 counterfactual
입증은 backtest(m2)/shadow 가 소유. 즉 본 cohort 는 "구조 전 컷 *빈도·room·giveback*"을 측정해
backtest enforce 의 방아쇠를 당기는 instrument 지, 그 자체로 enforce 근거 아님.

net_R = reconstruct_positions SSOT(r_multiple_net). venue=paper.
Read-only. Usage: python3 scripts/analyze_structural_exit.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path
MFE_PATH = Settings.mfe_path_log_path
TRADE_LOG = Settings.trade_log_path

# 실제 exit_reason 어휘(trade_log): TIME_STOP·HARD_SL_HIT·TRAILING_SL_HIT·TP1/TP2_HIT·
# REVERSE_SIGNAL_EXIT·BREAKEVEN_SL_HIT·MANUAL_CLOSE·REPAIR_RECONSTRUCTED.
_TIMEOUT_REASONS = ("TIME_STOP", "TRAILING")     # 시간컷/트레일 = 구조 무관 컷 후보
_SL_REASONS = ("HARD_SL", "SL_HIT", "STOP_LOSS", "STOPLOSS", "DISASTER",
               "THESIS_INVALIDATED")  # 구조붕괴/손절(하드 SL) + ⑤-S4 thesis 구조무효화 청산(2026-06-23)


def _load_entry_targets(path: Path):
    """entry_decisions → {decision_id: {room_fav_r, side, room_sufficient}} (B3 계측된 것만)."""
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        room = ctx.get("eqr_room_fav_r")
        did = str(r.get("decision_id") or "")
        if did and room is not None:
            out[did] = {"room_fav_r": room, "side": str(r.get("side") or "").lower(),
                        "room_sufficient": ctx.get("eqr_room_sufficient")}
    return out


def _peak_r_by_decision(path: Path):
    """mfe_path → {decision_id: {peak_r, time_stop_seen}}. peak_r = max(current_r) (도달 MFE_R)."""
    peak = {}
    ts_seen = {}
    if not path.exists():
        return peak, ts_seen
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        did = str(r.get("decision_id") or "")
        if not did:
            continue
        cr = r.get("current_r")
        if isinstance(cr, (int, float)) and math.isfinite(cr):
            peak[did] = max(peak.get(did, cr), float(cr))
        if r.get("time_stop_due"):
            ts_seen[did] = True
    return peak, ts_seen


def _join_positions(venue: str, trades):
    """reconstructor 깨끗한 포지션 → [{decision_id, net_r, exit_reason}].

    ⚠️ TradeLogger 는 **decision_id 를 open row 에만**, **exit_reason 을 close row 에만** 기록한다
    (Codex S1: decision_id 로 exit_reason 직접 조인 시 0건 매칭=premature_cut 전멸). reconstructor 의
    opener_id(=open row id)·final_close_id(=종료 close row id)로 bridge: id→decision_id(open) +
    id→exit_reason(close). net-R 은 build_learning_positions SSOT(fill-artifact/stale/external 제외).
    """
    try:
        from engine.learn.review.position_reconstructor import build_learning_positions
    except ImportError:
        return []
    id_to_decision = {str(t.get("id")): str(t.get("decision_id"))
                      for t in trades if t.get("id") and t.get("decision_id")}
    id_to_exit_reason = {str(t.get("id")): str(t.get("exit_reason")).upper()
                         for t in trades if t.get("id") and t.get("exit_reason")}
    try:
        positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for pos in positions:
        did = id_to_decision.get(str(getattr(pos, "opener_id", "") or ""))
        nr = getattr(pos, "r_multiple_net", None)
        if not did or nr is None:
            continue
        er = id_to_exit_reason.get(str(getattr(pos, "final_close_id", "") or ""), "")
        out.append({"decision_id": did, "net_r": float(nr), "exit_reason": er})
    return out


def _classify(room_fav_r, peak_r, exit_reason, net_r):
    """구조청산 분류 — reached_structure / invalidated / premature_cut / other."""
    er = (exit_reason or "").upper()
    timeout_like = any(s in er for s in _TIMEOUT_REASONS)   # TIME_STOP/TRAILING = 구조무관 컷 후보
    # ⚠️ TRAILING_SL_HIT 는 'SL' 문자열을 포함하나 *트레일*(timeout 계열)이지 구조붕괴 아님 → hard_sl
    # 제외(timeout_like 우선). BREAKEVEN_SL_HIT 도 'SL_HIT' 포함하나 BE 익절보호(붕괴 아님)→제외(→other,
    # Codex S2). 하드 SL(HARD_SL_HIT/STOP_LOSS/DISASTER)만 invalidated.
    hard_sl = any(s in er for s in _SL_REASONS) and not timeout_like and "BREAKEVEN" not in er
    sl_like = hard_sl or (net_r is not None and net_r <= -0.95)
    reached = (peak_r is not None and room_fav_r is not None and peak_r >= room_fav_r)
    if reached:
        return "reached_structure"
    if sl_like:
        return "invalidated"
    # premature_cut: timeout 계열 & 구조목표·MFE peak *둘 다 계측* & peak<room. peak None(MFE 미계측)은
    # peak<room 증거 아님 → other(Codex S1: None→premature 오분류 = false-positive 게이트 차단).
    if timeout_like and room_fav_r is not None and peak_r is not None and peak_r < room_fav_r:
        return "premature_cut"
    return "other"


def _stats(vals):
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "median": None, "win_rate": None}
    return {"n": n, "mean": round(sum(vals) / n, 4), "median": round(st.median(vals), 4),
            "win_rate": round(sum(1 for v in vals if v > 0) / n, 3)}


def analyze(*, venue: str = "paper", min_n: int = 30,
            entry_path: Path = ENTRY_DECISIONS, mfe_path: Path = MFE_PATH,
            trade_log: Path = TRADE_LOG):
    targets = _load_entry_targets(entry_path)
    peak, _ts_seen = _peak_r_by_decision(mfe_path)
    try:
        raw = json.loads(trade_log.read_text(encoding="utf-8")) if trade_log.exists() else []
        trades = raw if isinstance(raw, list) else raw.get("trades", [])
    except (OSError, json.JSONDecodeError):
        trades = []
    positions = _join_positions(venue, trades)

    by_class = defaultdict(list)          # class → [net_r]
    room_remaining = defaultdict(list)    # class → [room - peak]
    giveback = []                         # premature_cut: peak - net_r
    joined = 0
    for jp in positions:
        did = jp["decision_id"]
        tgt = targets.get(did)
        if tgt is None:                   # B3 구조목표 없는 진입 제외(측정 불가)
            continue
        room = tgt["room_fav_r"]
        pk = peak.get(did)
        cls = _classify(room, pk, jp["exit_reason"], jp["net_r"])
        joined += 1
        by_class[cls].append(jp["net_r"])
        if room is not None and pk is not None:
            room_remaining[cls].append(round(room - pk, 4))
        if cls == "premature_cut" and pk is not None:
            giveback.append(round(pk - jp["net_r"], 4))

    prem = _stats(by_class.get("premature_cut", []))
    reached = _stats(by_class.get("reached_structure", []))
    prem_room = _stats(room_remaining.get("premature_cut", []))
    # 게이트: premature_cut n≥min_n & reached 존재 & premature net-R < reached net-R → 시간컷 cohort 가
    # 구조도달 cohort 보다 못 번다. ⚠️ room_remaining(>0)은 premature_cut 정의상 항상 참(peak<room)이라
    # 게이트 조건 아님 — *크기*만 verdict 에 보고(enforce 는 그 크기+backtest+codex 가 판단). post-exit
    # 지속(held-to-structure 가 정말 더 벌었을지)은 backtest(m2)가 입증.
    ready = (prem["n"] >= min_n and prem["mean"] is not None
             and reached["mean"] is not None and prem["mean"] < reached["mean"])
    total = len(positions)               # reconstructor 깨끗한 종료 포지션 수(B3 join 전)
    instrumented = joined                # 그 중 B3(eqr_room_fav_r) 계측된 진입
    if instrumented == 0:
        verdict = "데이터 없음 — 봇이 B3(eqr_room_fav_r) 계측 진입을 종료까지 누적해야(현재 join 0)"
    elif prem["n"] < min_n:
        verdict = (f"INSUFFICIENT: premature_cut n={prem['n']} < {min_n} — 누적 대기 "
                   f"(joined={instrumented}, clean_closed={total})")
    elif ready:
        verdict = (f"구조청산 레버 확인: premature_cut {prem['n']}건 net-R={prem['mean']}(median room "
                   f"남김 {prem_room['median']}R) < reached_structure {reached['mean']} → 시간컷이 구조 "
                   f"도달 전에 자름. ⚠️ post-exit 지속(held-to-structure 가 정말 더 벌었을지)은 backtest"
                   f"(m2)/shadow 가 입증 → /codex-quant + backtest 후 구조청산/style-매칭 청산 enforce 후보.")
    else:
        verdict = (f"구조컷 변별 약함: premature_cut {prem['mean']} vs reached {reached['mean']} "
                   f"(room 남김 median {prem_room['median']}) — 시간컷 조기절단 미입증 또는 room 미잔존. "
                   f"exit_reason 세분/style 별 재확인 필요.")
    return {
        "venue": venue, "min_n": min_n, "clean_closed": total, "joined": instrumented,
        "net_r_by_structural_class": {k: _stats(by_class[k]) for k in sorted(by_class)},
        "room_remaining_by_class": {k: _stats(room_remaining[k]) for k in sorted(room_remaining)},
        "premature_cut_giveback": _stats(giveback),
        "structural_exit_gate_ready": ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"structural-exit (홀딩시간) cohort — venue={res['venue']}, joined={res['joined']} "
          f"(clean_closed={res['clean_closed']})")
    print("  net-R by structural class (구조 도달/붕괴/조기컷):")
    for k, s in res["net_r_by_structural_class"].items():
        print(f"    {k:18s}: {s}")
    print("  room_remaining(R) by class (조기컷 시 남긴 구조 거리):")
    for k, s in res["room_remaining_by_class"].items():
        print(f"    {k:18s}: {s}")
    print(f"  premature_cut giveback(peak−net, 테이블에 남긴 R): {res['premature_cut_giveback']}")
    print(f"  structural_exit_gate_ready={res['structural_exit_gate_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
