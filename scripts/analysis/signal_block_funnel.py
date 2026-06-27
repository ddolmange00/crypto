#!/usr/bin/env python3
"""scripts/signal_block_funnel.py — 진입 차단 퍼널 진단 (read-only).

목적
----
"왜 체결이 안 되나"를 단계별로 정량화한다. 라이브 봇은 매 스캔에서 신호를 만들지만
여러 게이트(rvol floor · alt_gate · adx · micro · SEQ · fee_edge · duplicate · live-reprice)
중 어디서 얼마나 떨어져 나가는지가 fill-rate(=clean 데이터 누적속도)를 결정한다.
이 스크립트는 **두 소스**를 합쳐 게이트별 차단 횟수를 센다:

  1. 로그(`/tmp/cryptobot.log`)  — 진입 전 게이트: rvol/alt_gate/adx/micro/regime/entry-floor
  2. 저널(`reports/trade_journal.jsonl`) — 실행경로 게이트: seq_blocked · fee_edge_blocked
     · duplicate_blocked · signal_blocked(live reprice drift) + 실제 체결(executions)

왜 이 도구인가 (S++ 자율루프 진단)
-----------------------------------
clean paper 표본이 1차 병목([[project_performance_reality]]). 표본이 안 쌓이는 이유 =
fill-rate. 그 fill-rate 를 무엇이 깎는지 game 단위가 아니라 게이트 단위로 본다.
⚠️ **review-only**: 임계/주문/리스크/.env 무변경. 게이트 "완화" 판단의 입력 데이터일 뿐,
완화 자체는 owner 결정(리스크표면 변경). 저변동에서 0 체결은 *정상*일 수 있다
([[project_performance_reality]]: quiet/저변동 = 문서화된 손실원 → 게이트가 거르는 게 맞음).

사용
----
  python3 scripts/signal_block_funnel.py                 # 오늘
  python3 scripts/signal_block_funnel.py --date 2026-06-07
  python3 scripts/signal_block_funnel.py --log /tmp/cryptobot.log --journal reports/trade_journal.jsonl
  python3 scripts/signal_block_funnel.py --json

롤백: 실행 안 하면 됨(상태 변경 0).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

_DEFAULT_LOG = "/tmp/cryptobot.log"
_DEFAULT_JOURNAL = str(Settings.journal_path)

# 진입 전 게이트(로그) — 메시지 본문의 reason 키워드 → 정규화된 게이트명.
# 순서 = 대략적 파이프라인 단계(앞쪽이 더 이른 차단). per-candidate 추적이 아니라
# 게이트별 "차단 횟수 인구조사"이므로 동일 후보가 여러 줄에 잡힐 수 있다(중복은 stage 합계에 반영).
_LOG_GATES = [
    ("low_rvol", "rvol_floor:mtf_swing(<1.50)"),
    ("phase_2d_hard_gate", "rvol_floor:alt_gate(<0.80)"),
    ("major_alt_btc_misalign", "alt_gate:btc_misalign"),
    ("micro", "micro_gate"),
    ("adx_gate", "adx_gate(<18)"),
    ("ADX", "adx_gate(<18)"),
    ("entry_distance_floor", "entry_distance_floor"),
    ("ENTRY-FLOOR", "entry_distance_floor"),
    ("vol_of_vol", "vol_of_vol_freeze"),
    ("correlation", "correlation_guard"),
    ("heat", "heat_cap"),
    ("kill", "kill_switch"),
    ("cooldown", "cooldown"),
]

# 실행경로 게이트(저널 event_type) → 정규화 단계명.
_JOURNAL_BLOCKS = {
    "seq_blocked": "seq_quality",
    "fee_edge_blocked": "fee_edge",
    "duplicate_blocked": "duplicate/portfolio",
    "signal_blocked": "live_reprice_drift",
    # S4d(2026-06-26): regime_engine_gate 가 binary block → score_penalty 강등되며 이벤트명이
    # signal_blocked → regime_engine_penalty 로 변경. 감점도 '어느 게이트가 진입을 깎나' 귀속 대상이라
    # funnel 집계(미갱신 시 regime_engine_gate 항상 0 오표시 = 진단 회귀). penalty=차단 아님(귀속만).
    "regime_engine_penalty": "regime_engine_gate",
}


def _parse_log_ts(line: str) -> Optional[str]:
    # "2026-06-07 03:36:45 [INFO] ..."
    m = re.match(r"(\d{4}-\d{2}-\d{2})", line)
    return m.group(1) if m else None


# 차단/스킵 토큰 — 정밀 word-boundary(소문자 "block" 단독은 blockchain 등 오탐 → 제외).
_BLOCK_TOKEN_RE = re.compile(r"\bSKIP\b|\bBLOCK\b|\bskip\b|\breject")


def _is_block_line(line: str) -> bool:
    return bool(_BLOCK_TOKEN_RE.search(line))


def _classify_log_line(line: str) -> Optional[str]:
    """차단/스킵 줄이면 정규화 게이트명, 아니면 None."""
    if not _is_block_line(line):
        return None
    for kw, norm in _LOG_GATES:
        if kw in line:
            return norm
    return None


def _is_scan_cycle(line: str) -> bool:
    # RS leaders 라인 = 스캔 사이클당 1회.
    return ("RS]" in line and "leaders:" in line)


def _is_fill_log(line: str) -> bool:
    return bool(re.search(r"(executed|filled|opened position|order placed|진입 체결|position opened)", line, re.I))


def scan_log(path: str, day: str) -> dict:
    gate_counts: Counter = Counter()
    scan_cycles = 0
    fills = 0
    total_block_lines = 0
    uncategorized = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if _parse_log_ts(line) != day:
                    continue
                if _is_scan_cycle(line):
                    scan_cycles += 1
                if _is_fill_log(line):
                    fills += 1
                if _is_block_line(line):
                    total_block_lines += 1
                    g = _classify_log_line(line)
                    if g:
                        gate_counts[g] += 1
                    else:
                        uncategorized += 1
    except OSError as e:
        return {"error": f"log read fail: {e}", "available": False}
    return {
        "available": True,
        "scan_cycles": scan_cycles,
        "fills_log": fills,
        "total_block_lines": total_block_lines,
        "uncategorized_blocks": uncategorized,
        "gate_counts": dict(gate_counts),
    }


def scan_journal(path: str, day: str) -> dict:
    block_counts: Counter = defaultdict(int)
    live_cycles = 0
    static_cycles = 0
    live_executions = 0
    fee_edge_reason_sample: Counter = Counter()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if day not in line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = str(d.get("timestamp", ""))
                if ts[:10] != day:
                    continue
                et = d.get("event_type")
                p = d.get("payload", {}) or {}
                if et in _JOURNAL_BLOCKS:
                    # signal_blocked 는 다중 layer 공용 — payload.block_layer 로 분기(기본 live_reprice_drift).
                    # R9(2026-06-23): vol_of_vol_freeze / regime_engine_gate default-ON 차단이
                    # live_reprice_drift 로 오집계되면 과차단 진단 불가 → block_layer 명시 시 그 layer 로 귀속(Codex S2).
                    if et == "signal_blocked":
                        _layer = str(p.get("block_layer", "") or "")
                        block_counts[_layer if _layer else _JOURNAL_BLOCKS[et]] += 1
                    else:
                        block_counts[_JOURNAL_BLOCKS[et]] += 1
                    if et == "fee_edge_blocked":
                        r = str(p.get("reason", ""))
                        m = re.search(r"breakeven_wr=([\d.]+)", r)
                        if m:
                            fee_edge_reason_sample[f"be_wr~{round(float(m.group(1)),2)}"] += 1
                elif et == "binance_virtual_once":
                    if p.get("data_source") == "static" or p.get("execution_enabled") is False:
                        static_cycles += 1
                    else:
                        live_cycles += 1
                    live_executions += len(p.get("executions", []) or [])
    except OSError as e:
        return {"error": f"journal read fail: {e}", "available": False}
    return {
        "available": True,
        "block_counts": dict(block_counts),
        "live_once_cycles": live_cycles,
        "static_once_cycles": static_cycles,
        "executions": live_executions,
        "fee_edge_be_wr_hist": dict(fee_edge_reason_sample),
    }


def build_report(day: str, log_path: str, journal_path: str) -> dict:
    log = scan_log(log_path, day)
    jr = scan_journal(journal_path, day)

    # 통합 게이트 census (단계 순서 보존).
    stage_order = [
        "rvol_floor:mtf_swing(<1.50)", "rvol_floor:alt_gate(<0.80)", "alt_gate:btc_misalign",
        "adx_gate(<18)", "micro_gate", "entry_distance_floor", "vol_of_vol_freeze",
        "regime_engine_gate",  # R9: vol_of_vol_freeze 직후 실행(둘 다 live block_layer)
        "seq_quality", "fee_edge", "duplicate/portfolio", "correlation_guard", "heat_cap",
        "live_reprice_drift", "kill_switch", "cooldown",
    ]
    merged: Counter = Counter()
    if log.get("available"):
        merged.update(log["gate_counts"])
    if jr.get("available"):
        merged.update(jr["block_counts"])

    total_blocks = sum(merged.values())
    funnel = []
    for stage in stage_order:
        if stage in merged:
            funnel.append({"stage": stage, "blocks": merged[stage],
                           "share_pct": round(merged[stage] / total_blocks * 100, 1) if total_blocks else 0.0})
    # 누락 stage(주문 순서 밖) 잔여
    for k, v in merged.items():
        if k not in stage_order:
            funnel.append({"stage": k, "blocks": v,
                           "share_pct": round(v / total_blocks * 100, 1) if total_blocks else 0.0})

    fills = (log.get("fills_log", 0) or 0) + (jr.get("executions", 0) or 0)
    dominant = max(funnel, key=lambda x: x["blocks"]) if funnel else None

    return {
        "date": day,
        "scan_cycles": log.get("scan_cycles", 0),
        "total_blocks": total_blocks,
        "fills": fills,
        "fill_rate_pct": round(fills / log["scan_cycles"] * 100, 2) if log.get("scan_cycles") else None,
        "dominant_gate": dominant,
        "funnel": funnel,
        "log_source": {k: log.get(k) for k in ("available", "scan_cycles", "fills_log",
                                               "total_block_lines", "uncategorized_blocks", "error")},
        "journal_source": {k: jr.get(k) for k in ("available", "live_once_cycles",
                                                  "static_once_cycles", "executions", "error")},
        "fee_edge_be_wr_hist": jr.get("fee_edge_be_wr_hist", {}),
    }


def _fmt(report: dict) -> str:
    L = []
    L.append("=" * 72)
    L.append(f"진입 차단 퍼널 (read-only 진단) · {report['date']}")
    L.append("=" * 72)
    L.append(f"스캔 사이클: {report['scan_cycles']}   총 차단: {report['total_blocks']}   "
             f"체결: {report['fills']}   fill-rate: {report['fill_rate_pct']}%/cycle")
    dg = report["dominant_gate"]
    if dg:
        L.append(f"⭐ 지배 게이트: {dg['stage']}  ({dg['blocks']} blocks, {dg['share_pct']}%)")
    L.append("")
    L.append(f"{'stage':32} {'blocks':>8} {'share':>7}")
    L.append("-" * 50)
    for row in report["funnel"]:
        L.append(f"{row['stage']:32} {row['blocks']:>8} {row['share_pct']:>6.1f}%")
    L.append("-" * 50)
    js = report["journal_source"]
    L.append(f"저널: live_once={js.get('live_once_cycles')} static_once={js.get('static_once_cycles')} "
             f"executions={js.get('executions')}")
    ls = report["log_source"]
    L.append(f"로그: block_lines={ls.get('total_block_lines')} uncategorized={ls.get('uncategorized_blocks')}")
    if report["fee_edge_be_wr_hist"]:
        L.append(f"fee_edge breakeven_wr 분포: {report['fee_edge_be_wr_hist']}")
    L.append("")
    L.append("해석 가이드:")
    L.append("  · rvol_floor 가 지배 = 저변동 시장. quiet-vol 은 문서화된 손실원이므로")
    L.append("    게이트가 거르는 것이 *정상*(0 체결이 버그 아님). 완화는 owner 결정.")
    L.append("  · seq/fee_edge/reprice 가 지배 = 후보는 통과하나 품질/수수료/슬리피지에서 탈락")
    L.append("    → 진입 타이밍·임계 정합 검토 대상(enforce 전 cohort 데이터 필요).")
    return "\n".join(L)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="진입 차단 퍼널 진단 (read-only)")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD (기본=오늘 UTC)")
    ap.add_argument("--log", default=_DEFAULT_LOG)
    ap.add_argument("--journal", default=_DEFAULT_JOURNAL)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    day = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    report = build_report(day, args.log, args.journal)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_fmt(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
