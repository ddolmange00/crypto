"""scripts/p4_counterfactual_analytics.py — P4 Counterfactual (READ-ONLY, offline).

목표(독트린): 동적 포지션 관리(static SL 조임/TP/BE/Chandelier 등)가 **실제로 가치를 더했나**를
이미 수집된 데이터(response_log + trade_log + MFE/MAE)로 정직하게 평가한다.

설계 확정(GPT-Pro xhigh + 주인님 우선순위, IMP-297 R 좌표 위):
- 기준 R = **strategy_r** (initial_entry + initial_sl 좌표, IMP-297). 학습 좌표계.
- MFE/MAE 는 **전체 보유기간 극값**(액션 이후 구간 아님) → censoring/path-dependence 한계 정직 인정.
- clean / censored / indeterminate 를 **절대 섞지 않는다**. 현재는 **review-only diagnostic**이며
  clean subset 평균은 selection-biased → **P8 정책 입력 금지**(표본·편향 보정 후에만 후속 검토).

엄밀히 가능(sound now):
  ① 청산 pair 의 actual strategy_r/net_r
  ② original SL/TP2 unique-barrier baseline (MFE/MAE touch 판정) → management_value_add
  ③ SL 조임 액션의 stop_delta_r = R(new_sl) − R(old_sl)
  ④ censored(관리가 exit 를 만든) 라벨링 — 값 판단 금지
  ⑤ action/trigger/engine/observe/regime 별 clean-only 집계

tick/candle path 필요(미래, 본 MVP 미주장):
  · SL·TP 둘 다 touch 시 선후 · 액션 이후 MFE/MAE · stop-out 후 회복 · per-action full ablation

가드: 이 스크립트는 주문/리스크/.env 를 바꾸지 않는다. 롤백 = 그냥 실행 안 함.

IMP-317 (2026-06-03): LLM 액션(`data/ai_native_actions.jsonl`)도 소비. IMP-316 이 pair_id
linkage 를 배선한 뒤 → executed SL-change 액션을 broker_meta.old_sl/new_sl 로 정규화해
static 과 **분리된** `by_action_llm`/`llm_actions` 로 집계(blocked/unlinked 는 별도 카운트).
단 selection-bias·whole-hold MFE/MAE 한계는 static 과 동일 → **여전히 review-only, P8 정책
입력 금지**(인과 value-add 아님). historical 액션은 키 없음 → 재시작 후 신규부터 누적.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

# Codex S3: 직접 실행(`python3 scripts/..py`) 시에도 import 되게 repo root 보장.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 검증된 pair-window join 재사용 (중복 발산 방지)
from scripts.llm.llm_tp_sl_outcome_analytics import (
    build_trade_windows,
    _safe_float,
)
from engine.learn.review.archive_jsonl import load_jsonl_with_archives
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)

_DEFAULT_TRADE_LOG = Settings.trade_log_path
_DEFAULT_RESPONSE_LOG = Settings.response_log_path
_DEFAULT_ACTION_LOG = Settings.ai_native_actions_path  # IMP-317 LLM 액션 저널
SCHEMA = "p4_counterfactual_v1"


# ── R / excursion helpers (strategy_r 좌표) ──────────────────────────────────

def _r_at(price: Optional[float], entry: float, risk: float, side: str) -> Optional[float]:
    """price 에서의 strategy_r (initial_entry + risk 기준)."""
    if price is None or price <= 0 or risk <= 0:
        return None
    if side == "LONG":
        return (price - entry) / risk
    if side == "SHORT":
        return (entry - price) / risk
    return None


def _excursion_pct(price: Optional[float], entry: float, side: str) -> Optional[float]:
    """진입 대비 favorable-방향 excursion %(MFE/MAE 와 동일 부호계)."""
    if price is None or price <= 0 or entry <= 0:
        return None
    if side == "LONG":
        return (price - entry) / entry * 100.0
    if side == "SHORT":
        return (entry - price) / entry * 100.0
    return None


def _touched_stop(mae_pct: Optional[float], stop_excursion: Optional[float]) -> Optional[bool]:
    """stop(불리방향) 이 MAE 로 닿았나. mae_pct/stop_excursion 둘 다 있을 때만."""
    if mae_pct is None or stop_excursion is None:
        return None
    return mae_pct <= stop_excursion  # 둘 다 음수 영역; 더 깊이 갔으면 touch


def _touched_target(mfe_pct: Optional[float], tp_excursion: Optional[float]) -> Optional[bool]:
    if mfe_pct is None or tp_excursion is None:
        return None
    return mfe_pct >= tp_excursion


# ── per-trade counterfactual ─────────────────────────────────────────────────

def _opener_field(opener: Mapping[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        v = _safe_float(opener.get(k))
        if v is not None:
            return v
    return None


def _sl_action_records(
    resp: List[Mapping[str, Any]],
    *,
    initial_entry: float,
    risk: float,
    side: str,
    mae: Optional[float],
    exited_by_sl: Optional[bool],
) -> List[dict]:
    """SL 변경 액션 → stop_delta_r + 반사실 라벨. static/LLM 공용(IMP-317).

    입력 레코드는 top-level ``old_sl``/``new_sl``/``action``/``trigger``/``source`` 스키마.
    LLM 액션(broker_meta.old_sl/new_sl)은 run() 에서 이 스키마로 정규화해 전달한다.
    """
    out: List[dict] = []
    for r in resp:
        old_sl = _safe_float(r.get("old_sl"))
        new_sl = _safe_float(r.get("new_sl"))
        if old_sl is None or new_sl is None or abs(old_sl - new_sl) < 1e-9:
            continue  # SL 변경 액션만
        r_old = _r_at(old_sl, initial_entry, risk, side)
        r_new = _r_at(new_sl, initial_entry, risk, side)
        stop_delta_r = round(r_new - r_old, 4) if (r_old is not None and r_new is not None) else None
        # 라벨: SL 조임이 exit 를 만들었나(censored) / 무실현효과(clean) / 불명
        old_sl_exc = _excursion_pct(old_sl, initial_entry, side)
        old_sl_touched = _touched_stop(mae, old_sl_exc)
        if exited_by_sl is None:
            label = "unknown_exit_reason"      # Codex S2: exit 경로 불명 → 값판단 금지
        elif exited_by_sl and old_sl_touched is False:
            label = "censored_by_management"  # new_sl 로 털림, old_sl 은 (전체 MAE상) 미터치 → 값판단 금지
        elif exited_by_sl is False:
            label = "risk_reduction_only"      # SL 안 맞고 TP/TIME 종료 — 조임은 위험만 줄임(clean_no_realized_effect)
        else:
            label = "bounded_only"
        out.append({
            "action": r.get("action"), "trigger": r.get("trigger"), "source": r.get("source"),
            "old_sl": old_sl, "new_sl": new_sl, "stop_delta_r": stop_delta_r, "label": label,
        })
    return out


def analyze_trade(window, responses_by_pair: Dict[str, List[Mapping[str, Any]]],
                  pairs_with_partial: Optional[set] = None,
                  llm_responses_by_pair: Optional[Dict[str, List[Mapping[str, Any]]]] = None) -> Optional[dict]:
    opener = window.opener
    closer = window.closer
    if closer is None:
        return None  # 미청산 — 평가 불가
    pair_id = str(opener.get("id") or "")
    side = str(opener.get("direction") or "").upper()
    # Codex S1-1: partial close 는 trade 단위가 아님 → skip(full close 만 평가).
    if str(closer.get("note") or "").lower() == "partial_close":
        return None
    # Codex S1(2라운드): partial 청산이 **있었던 pair 전체**는 clean 금지 — 부분 디리스크된
    # 포지션엔 "initial SL/TP2 그대로 hold" 반사실이 성립 안 함(잔량만 full close).
    pair_had_partial = bool(pairs_with_partial and pair_id in pairs_with_partial)
    # Codex S1-1: add-on(pyramid) 포지션은 MFE/MAE 가 가중평균 entry 로 리베이스되어
    # initial-entry 기준 excursion touch 판정이 깨짐 → clean 금지(저신뢰 분리).
    addon = _safe_float(opener.get("addon_count")) or _safe_float(opener.get("pyramid_legs")) or 0.0
    is_addon = addon and addon > 0
    # Codex S1-1: 진짜 initial_* 가 있어야 clean. fallback(price/stop_loss)만 있으면 저신뢰.
    has_true_initial = (_safe_float(opener.get("initial_entry_price")) is not None
                        and _safe_float(opener.get("initial_stop_loss")) is not None)
    initial_entry = _opener_field(opener, "initial_entry_price", "price")
    initial_sl = _opener_field(opener, "initial_stop_loss", "stop_loss")
    tp1 = _opener_field(opener, "tp1", "take_profit_1")
    tp2 = _opener_field(opener, "tp2", "take_profit_2")
    exit_price = _safe_float(closer.get("price"))
    # MFE/MAE 는 closer 우선, 없으면 opener
    mfe = _safe_float(closer.get("mfe_pct"))
    mae = _safe_float(closer.get("mae_pct"))
    if mfe is None:
        mfe = _safe_float(opener.get("mfe_pct"))
    if mae is None:
        mae = _safe_float(opener.get("mae_pct"))

    if initial_entry is None or initial_sl is None or side not in ("LONG", "SHORT"):
        return {"pair_id": pair_id, "symbol": window.symbol, "side": side,
                "confidence": "invalid_or_low_confidence", "reason": "missing initial entry/sl/side"}

    risk = abs(initial_entry - initial_sl)
    if risk <= 0:
        return {"pair_id": pair_id, "symbol": window.symbol, "side": side,
                "confidence": "invalid_or_low_confidence", "reason": "zero risk"}

    actual_r = _r_at(exit_price, initial_entry, risk, side)

    # ── baseline: initial SL / TP2 unique-barrier ──
    sl_exc = _excursion_pct(initial_sl, initial_entry, side)
    tp2_exc = _excursion_pct(tp2, initial_entry, side) if tp2 else None
    sl_touch = _touched_stop(mae, sl_exc)
    tp2_touch = _touched_target(mfe, tp2_exc) if tp2_exc is not None else None

    baseline: Dict[str, Any] = {"status": None, "cf_r": None, "confidence": None}
    if is_addon or not has_true_initial or pair_had_partial:
        # Codex S1: add-on/리베이스 또는 fallback-only 또는 partial-디리스크된 pair → clean 금지.
        _why = "addon_or_fallback" if (is_addon or not has_true_initial) else "pair_had_partial"
        baseline.update(status=_why, cf_r=None, confidence="invalid_or_low_confidence")
    elif sl_touch and not tp2_touch:
        baseline.update(status="initial_sl_hit", cf_r=-1.0, confidence="clean_unique_barrier")
    elif tp2_touch and not sl_touch:
        baseline.update(status="initial_tp2_hit", cf_r=_r_at(tp2, initial_entry, risk, side),
                        confidence="clean_unique_barrier")
    elif sl_touch and tp2_touch:
        baseline.update(status="both_touched", cf_r=None, confidence="indeterminate_path_order")
    elif sl_touch is None or (tp2 and tp2_touch is None):
        baseline.update(status="unknown_touch", cf_r=None, confidence="invalid_or_low_confidence")
    else:
        # 둘 다 미터치 → cf 포지션은 actual close 시점에 여전히 열려있음(실현 R 아님)
        baseline.update(status="open_at_actual_close", cf_r=None, confidence="bounded_only")

    mgmt_value_add = None
    if baseline["cf_r"] is not None and actual_r is not None:
        mgmt_value_add = round(actual_r - baseline["cf_r"], 4)

    # ── per-action (pair_id clean join) ──
    # Codex S2: exit_reason 누락 시 SL exit 단정 금지(unknown).
    _exit_reason = str(closer.get("exit_reason") or "").upper()
    _note = str(closer.get("note") or "").lower()
    if _exit_reason:
        exited_by_sl: Optional[bool] = "SL" in _exit_reason
    elif _note in ("sl_hit", "stop_hit"):
        exited_by_sl = True
    else:
        # Codex S2(2R): full_close 는 '방식'이지 '이유' 아님 — exit_reason 비면 불명(과신 금지).
        exited_by_sl = None
    _common = dict(initial_entry=initial_entry, risk=risk, side=side,
                   mae=mae, exited_by_sl=exited_by_sl)
    # static(response_log) per-action
    action_records = _sl_action_records(responses_by_pair.get(pair_id, []), **_common)
    # IMP-317: LLM(ai_native_actions, pair_id linkage 후) per-action — static 과 분리 집계.
    llm_action_records = _sl_action_records(
        (llm_responses_by_pair or {}).get(pair_id, []), **_common)

    return {
        "pair_id": pair_id,
        "decision_id": opener.get("decision_id"),
        "symbol": window.symbol,
        "side": side,
        "signal_engine": opener.get("signal") or opener.get("signal_engine"),
        "regime": opener.get("regime"),
        "entry_mode": opener.get("entry_mode"),
        "actual": {
            "gross_strategy_r": round(actual_r, 4) if actual_r is not None else None,
            "mfe_pct": mfe, "mae_pct": mae, "exit_price": exit_price,
        },
        "baseline_initial_sl_tp2": baseline,
        "management_value_add_strategy_r": mgmt_value_add,
        "actions": action_records,
        "llm_actions": llm_action_records,
        "confidence": baseline["confidence"],
    }


def _load_jsonl(path: Path) -> List[dict]:
    return load_jsonl_with_archives(path).records


def run(trade_log: Path, response_log: Path, max_rows: Optional[int] = None,
        action_log: Optional[Path] = None) -> dict:
    raw = json.loads(trade_log.read_text(encoding="utf-8")) if trade_log.exists() else []
    trades = raw if isinstance(raw, list) else []
    windows, _issues = build_trade_windows(trades)

    # Codex S1(2R): partial 청산이 있었던 pair_id 집합 + 유효 opener id 집합 사전 계산.
    opener_ids: set = set()
    pairs_with_partial: set = set()
    for t in trades:
        tid = str(t.get("id") or "")
        side = str(t.get("side") or "").upper()
        direction = str(t.get("direction") or "").upper()
        is_opener = (direction == "LONG" and side == "BUY") or (direction == "SHORT" and side == "SELL")
        if is_opener and tid:
            opener_ids.add(tid)
        if str(t.get("note") or "").lower() == "partial_close" and t.get("pair_id"):
            pairs_with_partial.add(str(t.get("pair_id")))

    read_issues: List[dict] = []
    response_load = load_jsonl_with_archives(response_log)
    read_issues.extend({"source": "response_log", **issue} for issue in response_load.issues)
    responses = response_load.records
    responses_by_pair: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    for r in responses:
        pid = r.get("pair_id")
        # Codex S2: static + executed + **유효 opener id** 만 (LLM/형식불량 섞임 방지).
        if (pid and str(pid) in opener_ids
                and str(r.get("source") or "") == "static"
                and r.get("executed", True) is not False):
            responses_by_pair[str(pid)].append(r)

    # IMP-317: LLM 액션(ai_native_actions.jsonl, IMP-316 pair_id linkage 후) 소비.
    # broker_meta.old_sl/new_sl → static 과 동일 top-level 스키마로 정규화. executed 만
    # (blocked=early_sl_guard 등은 SL 미변경 → delta 없음, 별도 카운트). pid∈opener_ids 만.
    llm_responses_by_pair: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    llm_stats = {"n_total": 0, "n_linked": 0, "n_unlinked": 0,
                 "n_executed_linked": 0, "n_blocked_linked": 0, "n_sl_change_linked": 0}
    if action_log is not None:
        action_load = load_jsonl_with_archives(action_log)
        read_issues.extend({"source": "action_log", **issue} for issue in action_load.issues)
        for a in action_load.records:
            llm_stats["n_total"] += 1
            pid = a.get("pair_id")
            if not pid or str(pid) not in opener_ids:
                llm_stats["n_unlinked"] += 1
                continue
            llm_stats["n_linked"] += 1
            executed = a.get("executed", False) is True
            if executed:
                llm_stats["n_executed_linked"] += 1
            else:
                llm_stats["n_blocked_linked"] += 1
                continue  # blocked → SL 미변경(broker_meta old/new 없음)
            bm = a.get("broker_meta") or {}
            old_sl = bm.get("old_sl")
            new_sl = bm.get("new_sl")
            if old_sl is None or new_sl is None:
                continue  # SL 변경 액션(TIGHTEN_SL 등) 만 delta 평가 대상
            llm_stats["n_sl_change_linked"] += 1
            llm_responses_by_pair[str(pid)].append({
                "action": a.get("action"),
                "trigger": (a.get("context_meta") or {}).get("scenario"),
                "source": "llm",
                "old_sl": old_sl,
                "new_sl": new_sl,
            })

    records: List[dict] = []
    for w in windows:
        rec = analyze_trade(w, responses_by_pair, pairs_with_partial=pairs_with_partial,
                            llm_responses_by_pair=llm_responses_by_pair)
        if rec is not None:
            records.append(rec)
    if max_rows:
        records = records[:max_rows]

    # ── aggregates (clean-only 분리) ──
    conf_mix: Dict[str, int] = defaultdict(int)
    va_clean: List[float] = []

    def _new_agg():
        return defaultdict(lambda: {"n": 0, "sum_delta_r": 0.0, "labels": defaultdict(int)})

    def _accumulate(agg, action_list):
        for a in action_list:
            slot = agg[str(a.get("action"))]
            slot["n"] += 1
            if a.get("stop_delta_r") is not None:
                slot["sum_delta_r"] += a["stop_delta_r"]
            slot["labels"][a.get("label")] += 1

    def _agg_out(agg):
        return {
            k: {"n": v["n"], "avg_stop_delta_r": round(v["sum_delta_r"] / v["n"], 4) if v["n"] else None,
                "labels": dict(v["labels"])}
            for k, v in agg.items()
        }

    by_action = _new_agg()       # static (response_log)
    by_action_llm = _new_agg()   # IMP-317: LLM (ai_native_actions)
    for rec in records:
        conf_mix[rec.get("confidence") or "none"] += 1
        if rec.get("management_value_add_strategy_r") is not None and rec.get("confidence") == "clean_unique_barrier":
            va_clean.append(rec["management_value_add_strategy_r"])
        _accumulate(by_action, rec.get("actions", []))
        _accumulate(by_action_llm, rec.get("llm_actions", []))

    by_action_out = _agg_out(by_action)
    by_action_llm_out = _agg_out(by_action_llm)
    clean_va_avg = round(sum(va_clean) / len(va_clean), 4) if va_clean else None

    return {
        "schema": SCHEMA,
        "read_only": True,
        "n_trades_evaluated": len(records),
        "confidence_mix": dict(conf_mix),
        "clean_management_value_add": {
            "n_clean": len(va_clean),
            "avg_strategy_r_vs_initial_sl_tp2": clean_va_avg,
            "note": ("REVIEW-ONLY conditional diagnostic. ⚠️ NOT representative, NOT a P8 policy input. "
                     "clean_unique_barrier subset 은 censored/indeterminate/add-on 을 체계적으로 제외 → "
                     "selection-biased. 전체 동적관리 가치의 추정치가 아님. partial/add-on 제외·whole-hold "
                     "MFE/MAE 극값 기반이라 tick-path 진실 아님. P8 투입 전 표본·편향 보정 필요."),
        },
        "by_action": by_action_out,
        "by_action_llm": by_action_llm_out,
        "llm_link_stats": llm_stats,
        "read_issues": read_issues,
        "not_claimed": [
            "SL·TP 둘 다 touch 시 선후관계(tick path 필요)",
            "stop-out 이후 회복 여부(포지션 닫혀 경로 단절)",
            "액션 이후 구간 MFE/MAE(전체 보유 극값만 보유)",
            "per-action full ablation",
            "LLM 액션 value-add 인과(IMP-317 로 linkage·집계는 가능해졌으나 selection-bias·whole-hold "
            "MFE/MAE 한계는 static 과 동일 — clean subset 은 P8 정책입력 금지)",
        ],
        "trade_records": records,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="P4 Counterfactual (read-only) — 동적관리 가치 평가")
    ap.add_argument("--trade-log", default=str(_DEFAULT_TRADE_LOG))
    ap.add_argument("--response-log", default=str(_DEFAULT_RESPONSE_LOG))
    ap.add_argument("--action-log", default=str(_DEFAULT_ACTION_LOG),
                    help="LLM 액션 저널(ai_native_actions.jsonl, IMP-317). 'none'=비활성")
    ap.add_argument("--max-rows", type=int, default=None)
    ap.add_argument("--json", action="store_true", help="전체 JSON 출력")
    ap.add_argument("--summary", action="store_true", help="trade_records 제외 요약만")
    args = ap.parse_args(argv)

    action_log = None if str(args.action_log).lower() == "none" else Path(args.action_log)
    result = run(Path(args.trade_log), Path(args.response_log), max_rows=args.max_rows,
                 action_log=action_log)
    if args.summary:
        result = {k: v for k, v in result.items() if k != "trade_records"}
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
