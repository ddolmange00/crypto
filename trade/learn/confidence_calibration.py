"""메타인지 organ — 확신(conviction) 캘리브레이션 진단 (OFFLINE observe-only, brain-design).

뇌 비전(BRAIN_ARCHITECTURE_VISION) 메타인지 갭: **확신 캘리브레이션(reliability)=0**.
시스템은 진입마다 `conviction`(다근거 점수)을 산출하지만, "확신이 높다고 실제로 더 자주
이겼는가?"를 한 번도 측정한 적이 없다 — ACC(전대상피질) 자가모니터링 회로가 비어 있다.

## 조인 (IMP-280 3a 경험체인 join key 활용 — Codex 적대검증 후 정정)
예측신호(`conviction`)는 `data/entry_decisions.jsonl` 에, 실현결과(net-R)는 `trade_log.json`
(→ reconstructor)에 있고, **둘은 `decision_id` 로 결정론적으로 연결된다**(IMP-280 3a).
- **EXACT(주)**: CleanPosition.opener_id → trade_log opener.decision_id → entry_decision.conviction.
- **FUZZY(보조 fallback)**: decision_id 미보유(IMP-280 이전) opener 만 (symbol, side, entry_price≈,
  ts≈) 퍼지조인. **인과창 강제**: decision.ts ≤ open_ts(+clock skew grace)만 허용(미래 결정이
  과거 체결에 매칭되는 lookahead 차단 — Codex S1).

## 정직한(가정-최소) 지표 (0-A: conviction 은 확률이 아님 — max>2.4 관측)
- **AUC**(discrimination): P(승리거래 conviction > 패배거래 conviction). 0.5=무변별, 1.0=완전변별.
- **Spearman**(conviction, net_r): 단조 순위 상관.
- **Reliability table**: conviction 분위 bin 별 실현 win-rate·avg net-R.
- breakeven(net_r==0)은 win/loss 변별에서 제외(별도 카운트 — Codex S3 advisory).

## 안전/경계 (CLAUDE.md)
- **OFFLINE 진단 전용** — 런타임 매매로직 무변경.
- outcome 은 **reconstructor SSOT**(build_learning_positions: net-R + fill-artifact/stale 격리)만 사용
  ([[feedback_cohort_stats_use_reconstructor]]).
- 검증: 실데이터 EXACT 60% 매칭, fuzzy 단독 대비 12% 오배정 제거(Codex 교차).
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

__all__ = (
    "MatchedPair",
    "BinStat",
    "CalibrationResult",
    "build_opener_decision_ids",
    "join_predictions_to_outcomes",
    "compute_auc",
    "spearman",
    "reliability_bins",
    "calibrate",
    "format_report",
)


# ── 시간/방향 정규화 ──────────────────────────────────────────────────────────

def _parse_iso(ts: Any) -> Optional[datetime]:
    """ISO8601(±tz) → **aware** datetime. entry_decisions(+09:00 KST)·reconstructor(+00:00 UTC)
    혼재 — naive 입력은 UTC 로 가정해 aware 통일(정렬·차이계산 시 naive/aware 혼합 crash 방지)."""
    if not ts:
        return None
    s = str(ts).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _norm_dir(x: Any) -> str:
    """LONG/BUY → LONG, SHORT/SELL → SHORT, 그 외 대문자 그대로."""
    u = str(x or "").strip().upper()
    if u in ("LONG", "BUY"):
        return "LONG"
    if u in ("SHORT", "SELL"):
        return "SHORT"
    return u


def _valid_conviction(c: Any, *, drop_nonpositive: bool) -> bool:
    if not isinstance(c, (int, float)):
        return False
    if math.isnan(c) or math.isinf(c):
        return False
    if drop_nonpositive and c <= 0:
        return False
    return True


# ── 자료구조 ─────────────────────────────────────────────────────────────────

@dataclass
class MatchedPair:
    """예측(conviction) ↔ 실현(net-R) 1:1 매칭. win=None → breakeven(net_r==0)."""
    conviction: float
    net_r: float
    win: Optional[bool]
    method: str          # "exact" | "fuzzy"
    symbol: str
    direction: str
    open_ts: str
    dt_sec: float        # fuzzy 근접도(exact=0.0)


@dataclass
class BinStat:
    lo: float
    hi: float
    n: int
    win_rate: Optional[float]   # 비-breakeven 분모. 전부 breakeven 이면 None
    avg_net_r: float
    median_net_r: float


@dataclass
class CalibrationResult:
    n_positions: int
    n_matched: int
    n_exact: int
    n_fuzzy: int
    n_breakeven: int
    match_rate: float
    n_wins: int
    n_losses: int
    auc: Optional[float]
    spearman_net_r: Optional[float]
    spearman_win: Optional[float]
    bins: list[BinStat] = field(default_factory=list)
    monotonic_winrate: bool = False
    notes: list[str] = field(default_factory=list)


# ── 조인 ─────────────────────────────────────────────────────────────────────

def build_opener_decision_ids(trades: list[dict]) -> dict[str, str]:
    """trade_log opener row(id) → decision_id 맵(IMP-280 3a; decision_id 는 open 에만 기록)."""
    out: dict[str, str] = {}
    for t in trades:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        did = t.get("decision_id")
        if tid and did:
            out[str(tid)] = str(did)
    return out


def _mk_pair(conv: float, net_r: float, method: str, p: Any, dt_sec: float) -> MatchedPair:
    win: Optional[bool] = None if net_r == 0.0 else (net_r > 0.0)
    return MatchedPair(
        conviction=conv, net_r=net_r, win=win, method=method,
        symbol=str(getattr(p, "symbol", "") or ""),
        direction=_norm_dir(getattr(p, "direction", "")),
        open_ts=str(getattr(p, "open_ts", "")), dt_sec=dt_sec,
    )


# #14 (Codex thread 019eec66): 인과창 미래-grace 단일 상수 — 과거 120s 누설(fill 2분後 decision
# 매칭=측정 lookahead, audit S1)을 2.0s clock-skew 로 좁힌 안전상수. 두 시그니처(:join/:run)가
# 같은 상수를 참조해 한쪽만 미래 편집으로 120s 재발하는 drift 를 차단. attribution.py 와 값 공유.
_TS_FUTURE_GRACE_SEC = 2.0


def join_predictions_to_outcomes(
    decisions: list[dict],
    positions: list,
    *,
    opener_decision_ids: Optional[dict[str, str]] = None,
    price_tol_frac: float = 0.0015,
    ts_lookback_sec: float = 1800.0,
    ts_future_grace_sec: float = _TS_FUTURE_GRACE_SEC,   # 단일상수(120s 누설 재발 방지, #14)
    drop_nonpositive_conviction: bool = True,
) -> list[MatchedPair]:
    """clean closed position(outcome) 각각에 conviction 예측을 1:1 매칭.

    1) **EXACT**: opener_decision_ids[opener_id] == entry_decision.decision_id (결정론·인과적).
    2) **FUZZY fallback**(exact 미매칭 position 만): (symbol, side, entry_price≈, ts≈) 매칭.
       **인과창**: -ts_future_grace_sec ≤ (open_ts - decision_ts) ≤ ts_lookback_sec
       (decision 이 체결 약간 후(skew grace)까지만 허용 — 미래 결정 매칭=lookahead 차단).

    미래 누설 없음: 매칭은 진입시점 정보(decision_id/ts/price/side)만, outcome(net_r)은 매칭 후 read.
    한 decision(by decision_id 또는 pred index)은 한 position 에만 소비(1:1).
    """
    by_id: dict[str, dict] = {}
    for d in decisions:
        if not isinstance(d, dict):
            continue
        did = d.get("decision_id")
        if did and did not in by_id and _valid_conviction(
            d.get("conviction"), drop_nonpositive=drop_nonpositive_conviction
        ):
            by_id[str(did)] = d

    omap = opener_decision_ids or {}
    used_ids: set[str] = set()
    used_pred: set[int] = set()
    out: list[MatchedPair] = []

    # position 을 open_ts 순(결정론). 파싱 실패는 (True,_EPOCH)로 뒤로.
    pos_sorted = sorted(
        positions,
        key=lambda p: (_parse_iso(getattr(p, "open_ts", None)) is None,
                       (_parse_iso(getattr(p, "open_ts", None)) or _EPOCH)),
    )

    def _net_r(p) -> Optional[float]:
        nr = getattr(p, "r_multiple_net", None)
        if nr is None:
            return None
        if isinstance(nr, float) and (math.isnan(nr) or math.isinf(nr)):
            return None
        return float(nr)

    # ── pass 1: EXACT ──
    pending: list = []
    for p in pos_sorted:
        nr = _net_r(p)
        if nr is None:
            continue
        did = omap.get(str(getattr(p, "opener_id", "") or ""))
        if did:
            # opener 가 권위 키(decision_id)를 가지면 EXACT 만 시도 — 실패(by_id 부재/중복소비)해도
            # fuzzy 로 '다른' decision 에 오배정하지 않고 미매칭으로 둔다(Codex S2: 권위키 우선).
            if did in by_id and did not in used_ids:
                used_ids.add(did)
                out.append(_mk_pair(float(by_id[did]["conviction"]), nr, "exact", p, 0.0))
        else:
            # decision_id 없는 레거시(IMP-280 이전) opener 만 fuzzy fallback 후보.
            pending.append((p, nr))

    # ── pass 2: FUZZY fallback (남은 position) ──
    preds: list[tuple] = []   # (ts, symbol, dir, entry_price, conviction, decision_id_or_None)
    for d in decisions:
        if not isinstance(d, dict):
            continue
        did = d.get("decision_id")
        if did and str(did) in used_ids:   # exact 에 이미 소비
            continue
        ts = _parse_iso(d.get("ts"))
        ep = d.get("entry_price")
        if ts is None or not isinstance(ep, (int, float)) or not ep:
            continue
        if not _valid_conviction(d.get("conviction"), drop_nonpositive=drop_nonpositive_conviction):
            continue
        preds.append((ts, str(d.get("symbol") or ""), _norm_dir(d.get("side")),
                      float(ep), float(d["conviction"]), str(did) if did else None))

    for p, nr in pending:
        pts = _parse_iso(getattr(p, "open_ts", None))
        pentry = getattr(p, "avg_entry_price", None)
        if pts is None or not isinstance(pentry, (int, float)) or not pentry:
            continue
        psym = str(getattr(p, "symbol", "") or "")
        pdir = _norm_dir(getattr(p, "direction", ""))
        best_i: Optional[int] = None
        best_key: Optional[tuple] = None
        for i, (ts, sym, d, ep, conv, _did) in enumerate(preds):
            if i in used_pred or sym != psym or d != pdir:
                continue
            dprice = abs(ep - pentry) / ep
            if dprice > price_tol_frac:
                continue
            signed = (pts - ts).total_seconds()   # >0: decision 이 체결 이전(정상)
            if signed < -ts_future_grace_sec or signed > ts_lookback_sec:
                continue
            # 결정론적 tiebreak: (ts근접, price근접, conviction, ts문자열) — 입력순서 무관
            key = (abs(signed), dprice, conv, ts.isoformat())
            if best_key is None or key < best_key:
                best_key = key
                best_i = i
        if best_i is None:
            continue
        used_pred.add(best_i)
        out.append(_mk_pair(preds[best_i][4], nr, "fuzzy", p, best_key[0] if best_key else 0.0))
    return out


_EPOCH = datetime.fromisoformat("1970-01-01T00:00:00+00:00")


# ── 변별/상관 지표 (순위 기반, 확률 가정 없음) ────────────────────────────────

def _avg_ranks(values: list[float]) -> list[float]:
    """동률 평균순위(1-based). Spearman/AUC 동률 보정 공용."""
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0   # 평균순위(1-based)
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def compute_auc(scores: list[float], labels: list[bool]) -> Optional[float]:
    """AUC = P(점수[양성] > 점수[음성]) (동률 0.5). Mann-Whitney U 의 순위합 동치.

    AUC = (R_pos - n_pos·(n_pos+1)/2) / (n_pos · n_neg), R_pos=양성 평균순위 합.
    양성·음성 둘 다 ≥1 필요. 아니면 None(변별 정의 불가)."""
    if len(scores) != len(labels) or not scores:
        return None
    n_pos = sum(1 for l in labels if l)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    ranks = _avg_ranks(scores)
    r_pos = sum(r for r, l in zip(ranks, labels) if l)
    return (r_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def spearman(xs: list[float], ys: list[float]) -> Optional[float]:
    """Spearman ρ = 순위 Pearson. n≥3 & 양쪽 순위 분산>0 필요, 아니면 None."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx = _avg_ranks(xs)
    ry = _avg_ranks(ys)
    mx = statistics.fmean(rx)
    my = statistics.fmean(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def reliability_bins(pairs: list[MatchedPair], n_bins: int = 3) -> list[BinStat]:
    """conviction 분위(거의 등개수) bin 별 실현 win-rate·net-R. n<2*n_bins 면 bin 수 자동 축소.
    win_rate 분모는 **비-breakeven**(win is not None)만."""
    if not pairs:
        return []
    n = len(pairs)
    n_bins = max(1, min(n_bins, n // 2)) if n >= 2 else 1
    ordered = sorted(pairs, key=lambda m: m.conviction)
    bins: list[BinStat] = []
    base = n // n_bins
    rem = n % n_bins
    idx = 0
    for b in range(n_bins):
        size = base + (1 if b < rem else 0)
        if size <= 0:
            continue
        grp = ordered[idx: idx + size]
        idx += size
        nrs = [m.net_r for m in grp]
        decided = [m for m in grp if m.win is not None]
        wins = sum(1 for m in decided if m.win)
        bins.append(BinStat(
            lo=grp[0].conviction, hi=grp[-1].conviction, n=len(grp),
            win_rate=(wins / len(decided)) if decided else None,
            avg_net_r=statistics.fmean(nrs),
            median_net_r=statistics.median(nrs),
        ))
    return bins


# ── 종합 ─────────────────────────────────────────────────────────────────────

def calibrate(
    decisions: list[dict],
    positions: list,
    *,
    opener_decision_ids: Optional[dict[str, str]] = None,
    n_bins: int = 3,
    price_tol_frac: float = 0.0015,
    ts_lookback_sec: float = 1800.0,
    ts_future_grace_sec: float = _TS_FUTURE_GRACE_SEC,   # 단일상수(120s 누설 재발 방지, #14)
    drop_nonpositive_conviction: bool = True,
) -> CalibrationResult:
    """entry_decisions(conviction) ↔ clean positions(net-R) 캘리브레이션 진단 종합."""
    pairs = join_predictions_to_outcomes(
        decisions, positions,
        opener_decision_ids=opener_decision_ids,
        price_tol_frac=price_tol_frac, ts_lookback_sec=ts_lookback_sec,
        ts_future_grace_sec=ts_future_grace_sec,
        drop_nonpositive_conviction=drop_nonpositive_conviction,
    )
    n_pos_total = sum(
        1 for p in positions if getattr(p, "r_multiple_net", None) is not None
    )
    n_matched = len(pairs)
    n_exact = sum(1 for m in pairs if m.method == "exact")
    n_fuzzy = n_matched - n_exact
    decided = [m for m in pairs if m.win is not None]
    n_breakeven = n_matched - len(decided)

    convs_d = [m.conviction for m in decided]
    wins_bool = [bool(m.win) for m in decided]
    n_wins = sum(1 for w in wins_bool if w)
    n_losses = len(decided) - n_wins

    convs_all = [m.conviction for m in pairs]
    nrs_all = [m.net_r for m in pairs]

    notes: list[str] = []
    if n_matched < n_pos_total:
        notes.append(
            f"미매칭 {n_pos_total - n_matched}건 — IMP-280 이전(decision_id 부재) opener 거나 "
            f"퍼지 인과창 밖. (exact={n_exact}, fuzzy={n_fuzzy})"
        )
    if n_breakeven:
        notes.append(f"breakeven(net_r==0) {n_breakeven}건 — win/loss 변별에서 제외.")
    if len(decided) < 20:
        notes.append("결정표본<20 — 지표 신뢰도 낮음(데이터 누적 후 재측정).")
    notes.append("testnet net-R 은 가짜 SL 스파이크 오염 가능([[feedback_backtest_vs_testnet]]) — "
                 "절대수익이 아닌 '변별력' 해석에 한정.")

    result = CalibrationResult(
        n_positions=n_pos_total,
        n_matched=n_matched,
        n_exact=n_exact,
        n_fuzzy=n_fuzzy,
        n_breakeven=n_breakeven,
        match_rate=(n_matched / n_pos_total) if n_pos_total else 0.0,
        n_wins=n_wins,
        n_losses=n_losses,
        auc=compute_auc(convs_d, wins_bool),
        spearman_net_r=spearman(convs_all, nrs_all),
        spearman_win=spearman(convs_d, [1.0 if w else 0.0 for w in wins_bool]),
        bins=reliability_bins(pairs, n_bins=n_bins),
        notes=notes,
    )
    decided_bins = [b for b in result.bins if b.win_rate is not None]
    result.monotonic_winrate = all(
        decided_bins[i].win_rate <= decided_bins[i + 1].win_rate
        for i in range(len(decided_bins) - 1)
    ) if len(decided_bins) >= 2 else False
    return result


def format_report(r: CalibrationResult) -> str:
    """사람이 읽는 진단 리포트 텍스트."""
    lines = [
        "═══ conviction 캘리브레이션 진단 (메타인지 organ · OFFLINE) ═══",
        f"clean closed positions : {r.n_positions}",
        f"matched                : {r.n_matched}  (match-rate {r.match_rate*100:.0f}%; "
        f"exact={r.n_exact}, fuzzy={r.n_fuzzy})",
        f"  wins/losses/breakeven: {r.n_wins}/{r.n_losses}/{r.n_breakeven}",
        "",
        "─ 변별/상관 (순위 기반, 확률 가정 없음) ─",
        f"  AUC (conviction→win)        : {_fmt(r.auc)}   (0.5=무변별, >0.5=고확신일수록 승)",
        f"  Spearman(conviction, net_R) : {_fmt(r.spearman_net_r)}",
        f"  Spearman(conviction, win)   : {_fmt(r.spearman_win)}",
        "",
        "─ reliability table (conviction 분위 bin) ─",
        "   conviction[lo..hi]      n   win%   avg_netR  med_netR",
    ]
    for b in r.bins:
        wr = f"{b.win_rate*100:4.0f}%" if b.win_rate is not None else "  n/a"
        lines.append(
            f"   [{b.lo:6.3f}..{b.hi:6.3f}]  {b.n:4d}  {wr}  "
            f"{b.avg_net_r:+8.3f}  {b.median_net_r:+8.3f}"
        )
    lines.append("")
    lines.append(f"  monotonic win-rate(고확신 bin 일수록 승률↑): {r.monotonic_winrate}")
    if r.notes:
        lines.append("")
        lines.append("─ notes ─")
        for n in r.notes:
            lines.append(f"  • {n}")
    return "\n".join(lines)


def _fmt(x: Optional[float]) -> str:
    return f"{x:+.3f}" if isinstance(x, (int, float)) else "n/a"
