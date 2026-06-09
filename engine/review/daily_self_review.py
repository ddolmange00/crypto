"""engine/review/daily_self_review.py — 일일 자가검토 데이터 수집 + 분석.

⭐ 2026-05-27 신규 (Phase 6 우회 / Phase 3 ops 보강).

## 역할
하루 단위로 4종 데이터 소스를 통합하여 자가발전용 진단 리포트를 생성.

## 데이터 소스 (모두 read-only)
- `data/trade_log.json`            — BUY/SELL pair (engine.review.trade_logger).
  ⭐ 2026-05-30 루프 #1: closed 통계는 `position_reconstructor.reconstruct_positions`
  (partial+final 병합·수수료 합산·R 초기기준)를 SSOT 로 소비 — 무수수료/이중집계 산식 폐기.
- `data/ai_native_actions.jsonl`   — LLM 관리 액션 (TP/SL/HOLD/EXIT)
- `data/ai_native_entry_params.jsonl` — entry SL/TP 정책 결정
- `data/kill_switch.json`          — 킬스위치 상태

## 산출물
DailyReport dict — 다음 5개 섹션
1. ``metrics`` — 일일 통계 (closed/open, win_rate, daily_pnl, avg_R)
2. ``engines`` — 엔진별 entry 수 / win_rate / avg_pnl
3. ``ai_native_actions`` — action 분포, confidence 평균, fallback 비율
4. ``entry_params`` — applied/fallback/link rate
5. ``anomalies`` — loss streak / kill switch / floor 위반 등

## 원칙 (CLAUDE.md §0-A / §0-B / §0-C)
- read-only — 데이터 소스 절대 수정 X
- 추정 금지 — 임계치는 환경변수 또는 명시 상수
- 자동 적용 X — proposer 모듈이 별도로 처리, 본 모듈은 진단만
- default OFF env 토글 불필요 — 호출자가 명시적으로 실행 (CLI 또는 daemon)
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from engine.review.position_reconstructor import reconstruct_positions
from engine.review.ledger_venue import (
    resolve_active_venue,
    filter_trades_by_venue,
    PROJECT_ENV_PATH,
)
from engine.time_utils import KST, now_kst

logger = logging.getLogger("crypto.engine.review.daily_self_review")

# ─────────────────────────────────────────────────────────────────────────────
# Path SSOT
# ─────────────────────────────────────────────────────────────────────────────
_PROJECT_ROOT = Path("/Users/ljm/CRYPTO_PROJECT")
_TRADE_LOG = _PROJECT_ROOT / "data" / "trade_log.json"
_AI_ACTIONS = _PROJECT_ROOT / "data" / "ai_native_actions.jsonl"
_AI_ENTRY_PARAMS = _PROJECT_ROOT / "data" / "ai_native_entry_params.jsonl"
_KILL_SWITCH = _PROJECT_ROOT / "data" / "kill_switch.json"

# ─────────────────────────────────────────────────────────────────────────────
# Anomaly 임계 (환경변수 오버라이드 가능)
# ─────────────────────────────────────────────────────────────────────────────
LOSS_STREAK_THRESHOLD = int(os.getenv("CRYPTO_DAILY_REVIEW_LOSS_STREAK", "3") or 3)
HOLD_RATIO_THRESHOLD = float(os.getenv("CRYPTO_DAILY_REVIEW_HOLD_RATIO", "0.9") or 0.9)
LLM_FALLBACK_RATIO_THRESHOLD = float(
    os.getenv("CRYPTO_DAILY_REVIEW_LLM_FALLBACK_RATIO", "0.5") or 0.5
)
WIN_RATE_FLOOR = float(os.getenv("CRYPTO_DAILY_REVIEW_WIN_RATE_FLOOR", "0.30") or 0.30)
ENGINE_MIN_TRADES = int(os.getenv("CRYPTO_DAILY_REVIEW_ENGINE_MIN_TRADES", "3") or 3)


# ─────────────────────────────────────────────────────────────────────────────
# Dataclasses
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class Anomaly:
    severity: str  # "info" / "warn" / "critical"
    category: str  # "loss_streak" / "kill_switch" / "hold_ratio" / "llm_fallback" / "engine_underperform" / "floor_violation"
    detail: str
    evidence: dict = field(default_factory=dict)


@dataclass
class DailyReport:
    date_kst: str
    generated_at: str
    metrics: dict
    engines: dict
    ai_native_actions: dict
    entry_params: dict
    anomalies: list[Anomaly]

    def to_dict(self) -> dict:
        return {
            "date_kst": self.date_kst,
            "generated_at": self.generated_at,
            "metrics": self.metrics,
            "engines": self.engines,
            "ai_native_actions": self.ai_native_actions,
            "entry_params": self.entry_params,
            "anomalies": [asdict(a) for a in self.anomalies],
        }


# ─────────────────────────────────────────────────────────────────────────────
# Loaders (모두 read-only, 실패 시 빈 구조 반환 — silent fallback 명시)
# ─────────────────────────────────────────────────────────────────────────────
def _load_trades(path: Path = _TRADE_LOG) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[daily_self_review] trade_log read fail: %s", exc)
        return []


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[daily_self_review] jsonl read fail %s: %s", path, exc)
    return out


def _load_kill_switch(path: Path = _KILL_SWITCH) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


# ─────────────────────────────────────────────────────────────────────────────
# 날짜 필터 (KST 기준)
# ─────────────────────────────────────────────────────────────────────────────
def _parse_ts_kst(ts: str) -> Optional[datetime]:
    """ISO ts → KST datetime. tz 없거나 UTC면 KST 변환."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        # naive → KST 가정 (기존 로그 호환)
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _is_date_match(ts: str, target_date: str) -> bool:
    dt = _parse_ts_kst(ts)
    if dt is None:
        return False
    return dt.date().isoformat() == target_date


def _yesterday_kst() -> str:
    return (now_kst().date() - timedelta(days=1)).isoformat()


# ─────────────────────────────────────────────────────────────────────────────
# 1. Daily Metrics — position 기준 (SSOT: position_reconstructor)
# ─────────────────────────────────────────────────────────────────────────────
def _pair_closed_trades_for_date(trades: list[dict], target_date: str) -> list[dict]:
    """그날 *완전 청산* 된 포지션(merged·fee-aware)을 반환.

    SSOT 배선 (2026-05-30 자가발전 루프 #1): partial+final 을 closer ts 기준 *독립 거래*로
    세던 구식 산식(이중집계) + 무수수료 가격차 산식(``_compute_pnl_pct``)을 폐기하고,
    ``position_reconstructor.reconstruct_positions`` 가 결정적으로 병합·수수료 합산·R(초기기준)
    산출한 CleanPosition 을 소비한다. 날짜 필터는 포지션 최종 청산 ts(``close_ts``) 기준.
    """
    # venue 정합(Codex S3 2026-06-09): reconstructor 와 아래 표시용 메타맵을 같은 active venue
    # 기준으로 만든다. 초입에서 한 번 필터하지 않으면 동일 (open_ts,symbol,direction) 의 타 venue
    # opener 가 entry_reason/exit_reason/symbol_tier 메타를 오염시킨다(helper 자체 일관성).
    trades = filter_trades_by_venue(trades, resolve_active_venue(PROJECT_ENV_PATH))
    recon = reconstruct_positions(trades)

    # 표시용 메타(exit_reason/entry_reason/symbol_tier) best-effort 복구.
    # CleanPosition 은 opener id 를 보유하지 않으므로 (open_ts, symbol, direction) 키로 원본
    # opener 를 역매핑하고, 그 opener 를 가리키는 마지막 청산 leg 에서 exit_reason 을 추출한다.
    opener_by_key: dict[tuple, dict] = {}
    closers_by_opener_id: dict[Any, list[dict]] = {}
    for t in trades:
        is_opener = (t.get("direction") == "LONG" and t.get("side") == "BUY") or (
            t.get("direction") == "SHORT" and t.get("side") == "SELL"
        )
        if is_opener:
            opener_by_key[(t.get("ts"), t.get("symbol"), t.get("direction"))] = t
            continue
        is_closer = (t.get("direction") == "LONG" and t.get("side") == "SELL") or (
            t.get("direction") == "SHORT" and t.get("side") == "BUY"
        )
        if is_closer and t.get("pair_id") is not None:
            closers_by_opener_id.setdefault(t["pair_id"], []).append(t)

    closed: list[dict] = []
    for p in recon.positions:
        if not _is_date_match(p.close_ts, target_date):
            continue
        exit_reason = ""
        entry_reason = ""
        symbol_tier = ""
        opener = opener_by_key.get((p.open_ts, p.symbol, p.direction))
        if opener is not None:
            entry_reason = opener.get("entry_reason", "") or ""
            symbol_tier = opener.get("symbol_tier", "") or ""
            legs = closers_by_opener_id.get(opener.get("id"), [])
            if legs:
                final_leg = max(legs, key=lambda c: c.get("ts", "") or "")
                exit_reason = final_leg.get("exit_reason", "") or ""
        closed.append(
            {
                "open_ts": p.open_ts,
                "close_ts": p.close_ts,
                "symbol": p.symbol,
                "direction": p.direction,
                "signal": p.signal,
                "open_price": p.avg_entry_price,
                "qty": p.total_qty,
                "pnl_pct": p.pnl_pct,          # net (fee 반영)
                "net_pnl": p.net_pnl,
                "total_fee": p.total_fee,
                "r_multiple": p.r_multiple,
                "n_legs": p.n_legs,
                "outcome": p.outcome,
                "win": p.outcome == "win",
                "regime": p.regime,            # Step1 학습 셀 라벨 (참조경로 연결)
                "exit_reason": exit_reason,
                "entry_reason": entry_reason,
                "symbol_tier": symbol_tier,
            }
        )
    return closed


def _opened_on_date(trades: list[dict], target_date: str) -> list[dict]:
    """그날 open 된 entry (BUY for LONG / SELL for SHORT)."""
    out: list[dict] = []
    for t in trades:
        is_opener = (t.get("direction") == "LONG" and t.get("side") == "BUY") or (
            t.get("direction") == "SHORT" and t.get("side") == "SELL"
        )
        if not is_opener:
            continue
        if not _is_date_match(t.get("ts", ""), target_date):
            continue
        out.append(t)
    return out


def collect_day_metrics(target_date: str, trades: Optional[list[dict]] = None) -> dict:
    """그날 거래 통계 종합 (position 기준, SSOT=position_reconstructor).

    Returns dict:
        n_opened, n_closed, win_count, loss_count, win_rate_pct,
        total_pnl_pct, avg_pnl_pct, avg_r, total_net_pnl,
        best_trade, worst_trade, symbols_traded, closed_trades (list)
    """
    if trades is None:
        trades = _load_trades()
    # venue 정합(Codex S2 2026-06-09): opened/closed 를 같은 active venue 기준으로 정렬.
    # 미필터면 opened 는 전체(testnet 포함)·closed 는 paper-only(_pair_…가 내부 venue 필터)
    # 로 갈려 n_opened/n_closed 기준이 불일치한다. 여기서 한 번 필터 → 둘 다 동일 venue.
    trades = filter_trades_by_venue(trades, resolve_active_venue(PROJECT_ENV_PATH))
    opened = _opened_on_date(trades, target_date)
    closed = _pair_closed_trades_for_date(trades, target_date)

    n_opened = len(opened)
    n_closed = len(closed)
    wins = [c for c in closed if c["win"]]
    losses = [c for c in closed if not c["win"]]
    pnls = [c["pnl_pct"] for c in closed]

    win_rate = (len(wins) / n_closed * 100.0) if n_closed > 0 else 0.0
    total_pnl = sum(pnls) if pnls else 0.0
    avg_pnl = (total_pnl / n_closed) if n_closed > 0 else 0.0

    best = max(closed, key=lambda c: c["pnl_pct"]) if closed else None
    worst = min(closed, key=lambda c: c["pnl_pct"]) if closed else None

    symbols = sorted({c["symbol"] for c in closed if c.get("symbol")})

    # SSOT(position_reconstructor) 파생 — R(초기기준) 평균 + 통화단위 순손익(수수료 반영).
    rs = [c["r_multiple"] for c in closed if c.get("r_multiple") is not None]
    avg_r = round(sum(rs) / len(rs), 4) if rs else None
    total_net_pnl = round(sum(float(c.get("net_pnl", 0.0) or 0.0) for c in closed), 8)

    return {
        "n_opened": n_opened,
        "n_closed": n_closed,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate_pct": round(win_rate, 2),
        "total_pnl_pct": round(total_pnl, 4),
        "avg_pnl_pct": round(avg_pnl, 4),
        "avg_r": avg_r,
        "total_net_pnl": total_net_pnl,
        "best_trade": best,
        "worst_trade": worst,
        "symbols_traded": symbols,
        "closed_trades": closed,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. Engine Performance
# ─────────────────────────────────────────────────────────────────────────────
def analyze_engines(closed_trades: list[dict]) -> dict:
    """엔진별 entry/win/loss/avg_pnl 집계."""
    by_engine: dict[str, dict] = {}
    for c in closed_trades:
        sig = c.get("signal") or "UNKNOWN"
        bucket = by_engine.setdefault(
            sig,
            {"signal": sig, "n_trades": 0, "wins": 0, "losses": 0, "pnls": [], "symbols": set()},
        )
        bucket["n_trades"] += 1
        if c["win"]:
            bucket["wins"] += 1
        else:
            bucket["losses"] += 1
        bucket["pnls"].append(c["pnl_pct"])
        if c.get("symbol"):
            bucket["symbols"].add(c["symbol"])

    out: dict[str, dict] = {}
    for sig, b in by_engine.items():
        n = b["n_trades"]
        wr = (b["wins"] / n * 100.0) if n > 0 else 0.0
        total = sum(b["pnls"])
        avg = total / n if n > 0 else 0.0
        # Profit factor = sum(wins) / abs(sum(losses)); inf 회피
        win_sum = sum(p for p in b["pnls"] if p > 0)
        loss_sum_abs = abs(sum(p for p in b["pnls"] if p <= 0))
        pf = (win_sum / loss_sum_abs) if loss_sum_abs > 0 else (float("inf") if win_sum > 0 else 0.0)
        out[sig] = {
            "n_trades": n,
            "wins": b["wins"],
            "losses": b["losses"],
            "win_rate_pct": round(wr, 2),
            "total_pnl_pct": round(total, 4),
            "avg_pnl_pct": round(avg, 4),
            "profit_factor": (round(pf, 3) if pf != float("inf") else "inf"),
            "symbols": sorted(b["symbols"]),
        }
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 3. AI Native Actions
# ─────────────────────────────────────────────────────────────────────────────
def analyze_ai_native_actions(target_date: str, actions: Optional[list[dict]] = None) -> dict:
    """그날 LLM action 분포 / confidence / fallback / dry_run 비율."""
    if actions is None:
        actions = _load_jsonl(_AI_ENTRY_PARAMS.parent / "ai_native_actions.jsonl")

    day_actions = [a for a in actions if _is_date_match(a.get("ts", ""), target_date)]
    n = len(day_actions)
    if n == 0:
        return {
            "n_actions": 0,
            "by_action": {},
            "avg_confidence": 0.0,
            "fallback_count": 0,
            "fallback_ratio": 0.0,
            "dry_run_count": 0,
            "executed_count": 0,
        }

    by_action: dict[str, int] = {}
    conf_sum = 0.0
    conf_n = 0
    fallback_n = 0
    dry_run_n = 0
    executed_n = 0
    for a in day_actions:
        act = (a.get("action") or "UNKNOWN").upper()
        by_action[act] = by_action.get(act, 0) + 1
        conf = a.get("confidence")
        if isinstance(conf, (int, float)) and conf == conf:  # NaN guard
            conf_sum += float(conf)
            conf_n += 1
        if a.get("fallback"):
            fallback_n += 1
        if a.get("dry_run"):
            dry_run_n += 1
        if a.get("executed"):
            executed_n += 1

    return {
        "n_actions": n,
        "by_action": by_action,
        "avg_confidence": round(conf_sum / conf_n, 3) if conf_n > 0 else 0.0,
        "fallback_count": fallback_n,
        "fallback_ratio": round(fallback_n / n, 3) if n > 0 else 0.0,
        "dry_run_count": dry_run_n,
        "executed_count": executed_n,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 4. Entry Params Policy
# ─────────────────────────────────────────────────────────────────────────────
def analyze_entry_params(target_date: str, decisions: Optional[list[dict]] = None) -> dict:
    """그날 entry param 결정 통계 (applied=True / fallback / llm_unavailable)."""
    if decisions is None:
        decisions = _load_jsonl(_AI_ENTRY_PARAMS)

    day = [d for d in decisions if _is_date_match(d.get("ts", ""), target_date)]
    n = len(day)
    if n == 0:
        return {
            "n_decisions": 0,
            "applied_count": 0,
            "applied_ratio": 0.0,
            "reasons": {},
            "llm_unavailable": 0,
            "avg_latency_ms": 0.0,
        }

    applied = sum(1 for d in day if d.get("applied"))
    reasons: dict[str, int] = {}
    llm_unavail = 0
    latencies: list[float] = []
    for d in day:
        r = d.get("reason") or "ok"
        reasons[r] = reasons.get(r, 0) + 1
        if r == "llm_unavailable":
            llm_unavail += 1
        lat = (d.get("llm_meta") or {}).get("latency_ms")
        if isinstance(lat, (int, float)):
            latencies.append(float(lat))

    return {
        "n_decisions": n,
        "applied_count": applied,
        "applied_ratio": round(applied / n, 3) if n > 0 else 0.0,
        "reasons": reasons,
        "llm_unavailable": llm_unavail,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 5. Anomaly Detection
# ─────────────────────────────────────────────────────────────────────────────
def _detect_loss_streak(closed_trades: list[dict]) -> list[Anomaly]:
    out: list[Anomaly] = []
    if not closed_trades:
        return out
    sorted_trades = sorted(closed_trades, key=lambda c: c.get("close_ts") or "")
    streak = 0
    max_streak = 0
    streak_start: Optional[str] = None
    streak_max_start: Optional[str] = None
    streak_max_end: Optional[str] = None
    cur_end: Optional[str] = None
    for c in sorted_trades:
        if not c["win"]:
            if streak == 0:
                streak_start = c.get("close_ts")
            streak += 1
            cur_end = c.get("close_ts")
            if streak > max_streak:
                max_streak = streak
                streak_max_start = streak_start
                streak_max_end = cur_end
        else:
            streak = 0
            streak_start = None
    if max_streak >= LOSS_STREAK_THRESHOLD:
        out.append(
            Anomaly(
                severity="warn" if max_streak < LOSS_STREAK_THRESHOLD + 2 else "critical",
                category="loss_streak",
                detail=f"연속 {max_streak} 손절 감지 (임계 {LOSS_STREAK_THRESHOLD})",
                evidence={
                    "max_streak": max_streak,
                    "start_ts": streak_max_start,
                    "end_ts": streak_max_end,
                },
            )
        )
    return out


def _detect_kill_switch(kill_state: dict) -> list[Anomaly]:
    out: list[Anomaly] = []
    if kill_state.get("active"):
        out.append(
            Anomaly(
                severity="critical",
                category="kill_switch",
                detail=f"킬스위치 active. mode={kill_state.get('mode')} reason={kill_state.get('reason')}",
                evidence={
                    "mode": kill_state.get("mode"),
                    "reason": kill_state.get("reason"),
                    "activated_at": kill_state.get("activated_at"),
                },
            )
        )
    return out


def _detect_hold_ratio(action_stats: dict) -> list[Anomaly]:
    out: list[Anomaly] = []
    n = action_stats.get("n_actions", 0)
    if n < 5:  # 표본 부족
        return out
    hold_n = action_stats.get("by_action", {}).get("HOLD", 0)
    ratio = hold_n / n if n > 0 else 0.0
    if ratio >= HOLD_RATIO_THRESHOLD:
        out.append(
            Anomaly(
                severity="info",
                category="hold_ratio",
                detail=f"LLM action 의 {ratio:.0%} 가 HOLD ({hold_n}/{n}). trigger weight 또는 confidence floor 검토 가능",
                evidence={"hold_count": hold_n, "total": n, "ratio": round(ratio, 3)},
            )
        )
    return out


def _detect_llm_fallback(entry_param_stats: dict) -> list[Anomaly]:
    out: list[Anomaly] = []
    n = entry_param_stats.get("n_decisions", 0)
    if n < 10:
        return out
    unavail = entry_param_stats.get("llm_unavailable", 0)
    ratio = unavail / n if n > 0 else 0.0
    if ratio >= LLM_FALLBACK_RATIO_THRESHOLD:
        out.append(
            Anomaly(
                severity="warn",
                category="llm_fallback",
                detail=f"Entry param LLM 호출의 {ratio:.0%} 가 llm_unavailable ({unavail}/{n}). Ollama 가용성/timeout 점검 필요",
                evidence={"unavailable": unavail, "total": n, "ratio": round(ratio, 3)},
            )
        )
    return out


def _detect_engine_underperform(engine_stats: dict) -> list[Anomaly]:
    out: list[Anomaly] = []
    for sig, s in engine_stats.items():
        if s["n_trades"] < ENGINE_MIN_TRADES:
            continue
        wr = s["win_rate_pct"] / 100.0
        if wr < WIN_RATE_FLOOR and s["total_pnl_pct"] < 0:
            out.append(
                Anomaly(
                    severity="info",
                    category="engine_underperform",
                    detail=f"엔진 '{sig}' win_rate {wr:.0%} (n={s['n_trades']}, total_pnl {s['total_pnl_pct']}%). 임시 OFF 또는 파라미터 검토 권장",
                    evidence={
                        "signal": sig,
                        "n_trades": s["n_trades"],
                        "win_rate_pct": s["win_rate_pct"],
                        "total_pnl_pct": s["total_pnl_pct"],
                        "profit_factor": s["profit_factor"],
                    },
                )
            )
    return out


def detect_anomalies(
    closed_trades: list[dict],
    engine_stats: dict,
    action_stats: dict,
    entry_param_stats: dict,
    kill_state: dict,
) -> list[Anomaly]:
    out: list[Anomaly] = []
    out.extend(_detect_loss_streak(closed_trades))
    out.extend(_detect_kill_switch(kill_state))
    out.extend(_detect_hold_ratio(action_stats))
    out.extend(_detect_llm_fallback(entry_param_stats))
    out.extend(_detect_engine_underperform(engine_stats))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 메인 진입점
# ─────────────────────────────────────────────────────────────────────────────
def generate_daily_report(
    target_date: Optional[str] = None,
    *,
    trades: Optional[list[dict]] = None,
    actions: Optional[list[dict]] = None,
    entry_params: Optional[list[dict]] = None,
    kill_state: Optional[dict] = None,
) -> DailyReport:
    """하루 자가검토 종합 보고서.

    Args:
        target_date: YYYY-MM-DD KST. None 이면 어제.
        trades / actions / entry_params / kill_state: 테스트용 명시 주입.

    Returns:
        DailyReport
    """
    if target_date is None:
        target_date = _yesterday_kst()

    if trades is None:
        trades = _load_trades()
    if actions is None:
        actions = _load_jsonl(_AI_ACTIONS)
    if entry_params is None:
        entry_params = _load_jsonl(_AI_ENTRY_PARAMS)
    if kill_state is None:
        kill_state = _load_kill_switch()

    closed = _pair_closed_trades_for_date(trades, target_date)
    metrics = collect_day_metrics(target_date, trades=trades)
    engines = analyze_engines(closed)
    action_stats = analyze_ai_native_actions(target_date, actions=actions)
    entry_param_stats = analyze_entry_params(target_date, decisions=entry_params)
    anomalies = detect_anomalies(closed, engines, action_stats, entry_param_stats, kill_state)

    return DailyReport(
        date_kst=target_date,
        generated_at=now_kst().isoformat(timespec="seconds"),
        metrics=metrics,
        engines=engines,
        ai_native_actions=action_stats,
        entry_params=entry_param_stats,
        anomalies=anomalies,
    )


__all__ = [
    "Anomaly",
    "DailyReport",
    "collect_day_metrics",
    "analyze_engines",
    "analyze_ai_native_actions",
    "analyze_entry_params",
    "detect_anomalies",
    "generate_daily_report",
]
