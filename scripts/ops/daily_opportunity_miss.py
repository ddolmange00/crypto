"""일일 회고 "기회 포착 미스" 섹션 — 차단된 진입 중 '쳤으면 좋았을' 기회 분석 (read-only).

주인님 요청(2026-06-10): 매매회고 브리핑에 "이런 기회가 있었는데 못 잡았다"를 넣고,
어느 기준값에 얼마나 부족해서 안 쳤는지 + 그 기준을 고정값 vs 범위로 갈지 + borderline이면
배율↓/비중↓ 같은 발전방향까지 제시.

설계 원칙
- **read-only**: 주문·관리·파라미터 무변경. shadow ledger(이미 ledger-only)와
  gate_opportunity_cost(review-only)만 소비한다.
- **새 측정기 0개**: 차단 신호의 가상결과(would_net_pnl_pct/mfe/horizon)는 이미
  ``data/shadow_trades.jsonl``(shadow_kind='blocked_opportunity')에 쌓이고,
  ``engine.infra.policy.gate_opportunity_cost``가 게이트별 over_blocking 평결을 낸다 — 재사용만.
- **발전방향 = advisory only**: "고정값→범위 / borderline이면 배율↓·비중↓"은 *제안 텍스트*다.
  자동 파라미터 변경 절대 금지. enforce 는 n≥30 + Codex + 대표님 승인 후에만.
- gate_opportunity_cost 의 해석 가드를 그대로 전파: over_blocking 은 **재검토 신호지
  완화 지시가 아니다**(게이트는 tail 손실·자본점유 보호 — counterfactual 미반영).

데이터 한계(정직 표기)
- shadow outcome = horizon 가정치(실 SL/TP 경로 아님, IMP-278), 미청산 제외.
- '신호조차 안 난' near-miss(임계 미달로 evaluate None)는 shadow 에 안 남음 → 본 섹션은
  '신호 생성 → 게이트 차단' 기회만 다룬다.
- margin(값/임계)은 block_reason 텍스트 파싱이라 게이트별 포맷 의존 — 파싱 실패 시 None(날조 안 함).
- BTC/ETH(major tier) 차단 기회는 ``CRYPTO_POLICY_SHADOW_BLOCKED_ENABLED=1`` 켜야 ledger 에 쌓인다
  (기본은 small-alt tier 만). 미설정 시 major miss 표본 0.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
SHADOW_PATH = Settings.shadow_trades_path
KST = ZoneInfo("Asia/Seoul")

# borderline = value 가 threshold 의 이 비율 이상이지만 미달(아슬아슬하게 놓침).
DEFAULT_BORDERLINE_LO = 0.85
# '쳤으면 좋았을' 기회 = horizon 종료 시 net 양수.
PROFIT_EPS = 0.0


# ── 데이터 로드 ────────────────────────────────────────────────────────────

def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


def load_blocked_opportunities(
    *, day_kst: Optional[str] = None, path: Path = SHADOW_PATH,
) -> List[dict]:
    """shadow_trades.jsonl 의 blocked_opportunity 레코드 로드 (옵션 KST 일자 필터)."""
    if not path.exists():
        return []
    out: List[dict] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("shadow_kind") != "blocked_opportunity":
                continue
            if day_kst:
                ts = _parse_ts(rec.get("ts"))
                if ts is None or ts.astimezone(KST).strftime("%Y-%m-%d") != day_kst:
                    continue
            out.append(rec)
    return out


# ── margin 파싱 ("어느 기준값에 얼마나 부족") ──────────────────────────────

# 패턴: "rvol 0.61x < min 1.50x" / "low_rvol (1.32 < 1.50)" / "rr 1.20 < 1.50"
_CMP_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*x?\s*<\s*(?:min\s*)?([+-]?\d+(?:\.\d+)?)")
# 패턴: "score=2, thresh=70"  /  "score=2 ... threshold=70"
_SCORE_RE = re.compile(r"score\s*=\s*([+-]?\d+(?:\.\d+)?)")
_THRESH_RE = re.compile(r"(?:thresh|threshold)\s*=\s*([+-]?\d+(?:\.\d+)?)")


def parse_margin(block_reason: str) -> Optional[Dict[str, float]]:
    """block_reason 텍스트에서 (value, threshold, ratio) 추출. 실패 시 None(날조 금지).

    ratio = value / threshold. lower-bound 게이트(통과하려면 value ≥ threshold) 기준이라
    ratio < 1.0 = 미달. ratio ∈ [borderline_lo, 1.0) = 아슬아슬(borderline).
    """
    if not block_reason:
        return None
    text = str(block_reason)
    m = _CMP_RE.search(text)
    if m:
        value, threshold = float(m.group(1)), float(m.group(2))
    else:
        ms, mt = _SCORE_RE.search(text), _THRESH_RE.search(text)
        if not (ms and mt):
            return None
        value, threshold = float(ms.group(1)), float(mt.group(1))
    if threshold == 0:
        return None
    return {
        "value": round(value, 4),
        "threshold": round(threshold, 4),
        "ratio": round(value / threshold, 4),
        "shortfall_pct": round((1.0 - value / threshold) * 100.0, 1),
    }


# SL 거리가 이 미만이면 R 환산 신뢰불가(degenerate 압축SL → R 폭발). None 처리.
_MIN_SL_DIST_PCT = 0.1


def to_net_r(rec: Mapping[str, Any]) -> Optional[float]:
    """would_net_pnl_pct 를 R 단위로 환산 (SL 거리 기준). SL/entry 부재·degenerate 시 None.

    sl_dist < _MIN_SL_DIST_PCT(0.1%)면 None — 압축SL(저변동)에서 R 이 폭발해 오도하므로
    날조 대신 미산출(% 수익률은 그대로 robust 하게 표시됨).
    """
    entry = rec.get("would_entry_price")
    sl = rec.get("stop_loss")
    net = rec.get("would_net_pnl_pct")
    if not isinstance(entry, (int, float)) or not isinstance(sl, (int, float)):
        return None
    if not isinstance(net, (int, float)) or entry == 0:
        return None
    sl_dist_pct = abs(entry - sl) / entry * 100.0
    if sl_dist_pct < _MIN_SL_DIST_PCT:
        return None
    return round(net / sl_dist_pct, 3)


# ── 집계 ───────────────────────────────────────────────────────────────────

def build_opportunity_miss(
    records: Sequence[Mapping[str, Any]],  # type: ignore[name-defined]
    *,
    min_sample: int = 30,
    borderline_lo: float = DEFAULT_BORDERLINE_LO,
    top_n: int = 8,
) -> Dict[str, Any]:
    """'기회 포착 미스' 구조화 산출. read-only — 행동 무변경."""
    from engine.infra.policy.gate_opportunity_cost import analyze_gate_opportunity_cost

    closed = [r for r in records
              if isinstance(r, dict) and r.get("status") == "closed"
              and isinstance(r.get("would_net_pnl_pct"), (int, float))]

    # '쳤으면 좋았을' = horizon net 양수. R 환산 첨부.
    missed: List[dict] = []
    for r in closed:
        net = float(r["would_net_pnl_pct"])
        if net <= PROFIT_EPS:
            continue
        margin = parse_margin(str(r.get("block_reason", "")))
        missed.append({
            "symbol": r.get("symbol"),
            "side": r.get("side"),
            "gate": r.get("source"),
            "engine": r.get("preset_name"),
            "regime": r.get("regime"),
            "tier": r.get("tier"),
            "would_net_pnl_pct": round(net, 4),
            "net_r": to_net_r(r),
            "mfe_pct": r.get("mfe_pct"),
            "touched_tp": bool(r.get("touched_tp")),
            "block_reason": r.get("block_reason"),
            "margin": margin,  # None 가능(파싱 실패)
        })
    missed.sort(key=lambda x: -(x["would_net_pnl_pct"] or 0.0))

    # 게이트별 over_blocking 평결 (기존 분석기 재사용 — 가드/CI 포함).
    gate_cost = analyze_gate_opportunity_cost(
        list(closed), min_sample=min_sample, group_by="source")

    # borderline 코호트: 아슬아슬하게 놓쳤는데(+margin∈[lo,1)) net 양수였던 기회.
    borderline: List[dict] = []
    for m in missed:
        mg = m["margin"]
        if mg and borderline_lo <= mg["ratio"] < 1.0:
            borderline.append(m)
    bl_gate: Dict[str, Dict[str, Any]] = {}
    for m in borderline:
        g = bl_gate.setdefault(str(m["gate"]), {"n": 0, "sum_net_pct": 0.0, "examples": []})
        g["n"] += 1
        g["sum_net_pct"] += m["would_net_pnl_pct"]
        if len(g["examples"]) < 3:
            g["examples"].append({
                "symbol": m["symbol"], "side": m["side"],
                "value": mg["value"], "threshold": mg["threshold"],
                "shortfall_pct": mg["shortfall_pct"],
                "would_net_pnl_pct": m["would_net_pnl_pct"],
            })
    for g in bl_gate.values():
        g["avg_net_pct"] = round(g["sum_net_pct"] / g["n"], 4) if g["n"] else 0.0

    # 발전방향 제안 (advisory only — 자동변경 금지).
    dev = _dev_suggestions(gate_cost, bl_gate, min_sample=min_sample, borderline_lo=borderline_lo)

    n_profitable = len(missed)
    sum_missed = round(sum(m["would_net_pnl_pct"] for m in missed), 4)
    return {
        "n_closed_blocked": len(closed),
        "n_missed_profitable": n_profitable,
        "sum_missed_net_pct": sum_missed,
        "top_misses": missed[:top_n],
        "by_gate_verdict": gate_cost["groups"],
        "overall_verdict": gate_cost["overall"],
        "coverage": gate_cost["coverage"],
        "borderline": {
            "borderline_lo": borderline_lo,
            "n": len(borderline),
            "by_gate": bl_gate,
        },
        "dev_suggestions": dev,
        "guards": [
            "advisory only — 자동 파라미터 변경 금지. enforce 는 n≥30 + Codex + 대표님 승인 후.",
            "over_blocking 은 재검토 신호지 완화 지시 아님 (게이트는 tail 손실·자본점유 보호, "
            "counterfactual 미반영).",
            "shadow outcome = horizon 가정치(실 SL/TP 경로 아님), 미청산 제외. 신호 미생성 "
            "near-miss 는 미포함.",
        ],
    }


def _dev_suggestions(
    gate_cost: Dict[str, Any], bl_gate: Dict[str, Dict[str, Any]],
    *, min_sample: int, borderline_lo: float,
) -> List[Dict[str, Any]]:
    """게이트별 '고정값 vs 범위 / borderline 배율↓' 제안 (advisory)."""
    out: List[Dict[str, Any]] = []
    verdict_by_gate = {g["group"]: g for g in gate_cost.get("groups", [])}
    for gate, bl in sorted(bl_gate.items(), key=lambda kv: -kv[1]["n"]):
        gv = verdict_by_gate.get(gate, {})
        n_gate = gv.get("n", 0)
        verdict = gv.get("verdict", "accumulating")
        # borderline 이 +EV 이고 게이트 전체도 over_blocking 이면 '범위 게이팅' 후보.
        bl_positive = bl["avg_net_pct"] > 0 and bl["n"] >= 1
        if bl_positive and verdict == "over_blocking":
            rec = (f"이 게이트는 borderline(임계의 {int(borderline_lo*100)}~100%) 구간 차단이 "
                   f"+EV(avg {bl['avg_net_pct']:+.3f}%, n={bl['n']}). "
                   f"고정 차단 대신 *범위 게이팅* 검토 후보: borderline 구간은 차단 대신 "
                   f"size_mult↓·leverage↓로 진입(차단↔진입 사이 중간단). "
                   f"⚠️ enforce 전 게이트 전체 n≥{min_sample}(현 {n_gate})·Codex·승인 필수.")
            action = "consider_range_gating"
        elif bl_positive:
            rec = (f"borderline 차단이 +EV(avg {bl['avg_net_pct']:+.3f}%, n={bl['n']})이나 "
                   f"게이트 전체 평결={verdict}(n={n_gate}) — 표본 더 쌓고 재검토(아직 범위화 근거 부족).")
            action = "accumulate"
        else:
            rec = (f"borderline 차단이 −EV 또는 표본부족(avg {bl['avg_net_pct']:+.3f}%, n={bl['n']}) "
                   f"— 현 고정 임계 유지 타당(아슬아슬해도 진입 시 평균 손해).")
            action = "keep_fixed"
        out.append({
            "gate": gate, "action": action,
            "borderline_n": bl["n"], "borderline_avg_net_pct": bl["avg_net_pct"],
            "gate_verdict": verdict, "gate_n": n_gate,
            "recommendation": rec,
        })
    return out


# ── 렌더 (텔레그램/브리핑용 텍스트) ────────────────────────────────────────

def render_text(data: Dict[str, Any], *, max_misses: int = 5) -> str:
    """기회 포착 미스 섹션 텍스트 (HTML/plain 겸용 간결판)."""
    lines: List[str] = []
    nm = data["n_missed_profitable"]
    if nm == 0:
        return ("📉 기회 포착 미스: 당일 차단 신호 중 '쳤으면 좋았을'(horizon net 양수) "
                f"기회 0건 (분석표본 {data['n_closed_blocked']}건). 게이트가 손실을 잘 막은 날.")
    lines.append(f"📉 기회 포착 미스 — 놓친 +EV 기회 {nm}건 "
                 f"(합산 가정수익 {data['sum_missed_net_pct']:+.2f}%, 표본 {data['n_closed_blocked']})")
    ov = data.get("overall_verdict") or {}
    verdict_kr = {"over_blocking": "게이트가 수익 막는 경향(재검토 신호)",
                  "correct_block": "게이트가 손실 올바로 막음",
                  "inconclusive": "차단신호 평균 EV는 통계적 +아님(개별 +EV는 −EV/tail 로 상쇄)",
                  "accumulating": "표본 부족(판정 보류)"}.get(ov.get("verdict"), ov.get("verdict"))
    if verdict_kr:
        lines.append(f"  └ 전체 평결: {verdict_kr} "
                     f"(차단신호 평균 net {ov.get('avg_net_pct') if 'avg_net_pct' in ov else ov.get('avg_net_pnl_pct')}%)")
    for m in data["top_misses"][:max_misses]:
        mg = m.get("margin")
        rstr = f"{m['net_r']:+.2f}R" if m.get("net_r") is not None else "R?"
        if mg:
            short = (f"{m['gate']} 미달 {mg['value']}<{mg['threshold']} "
                     f"({mg['shortfall_pct']:.0f}% 부족)")
        else:
            short = f"{m['gate']} 차단"
        lines.append(f"  • {m['symbol']} {m['side']} — {short} → 놓친 {m['would_net_pnl_pct']:+.2f}% ({rstr})")
    # 발전방향
    if data["dev_suggestions"]:
        lines.append("발전방향(advisory — 자동변경 안 함):")
        for d in data["dev_suggestions"][:4]:
            lines.append(f"  ▸ [{d['gate']}] {d['recommendation']}")
    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="일일 기회 포착 미스 분석 (read-only)")
    ap.add_argument("--day", help="KST 일자 YYYY-MM-DD (미지정=전체)")
    ap.add_argument("--min-sample", type=int, default=30)
    ap.add_argument("--borderline-lo", type=float, default=DEFAULT_BORDERLINE_LO)
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    args = ap.parse_args(argv)

    recs = load_blocked_opportunities(day_kst=args.day)
    data = build_opportunity_miss(
        recs, min_sample=args.min_sample, borderline_lo=args.borderline_lo)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_text(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
