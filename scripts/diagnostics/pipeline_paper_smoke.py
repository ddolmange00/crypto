#!/usr/bin/env python3
"""A-G0 — 파이프라인 paper smoke 게이트 (단일경로 · 주문 0 · S0 점검).

캠페인 종료 조건: Observe→Scenario 도면→확증 계약→fire 신호 어댑터→manage 상속 메타가
import 가능하고, 오프라인 미니 경로가 예외 없이 통과하며, mainnet 주문 경로가 코드에 없다.

Usage:
  python3 scripts/diagnostics/pipeline_paper_smoke.py
  python3 scripts/diagnostics/pipeline_paper_smoke.py --json

Exit: 0 = PASS · 1 = FAIL
Rollback: 실행만 — 디스크/주문/.env 무변경 (임시 queue 파일은 자체 tmp 사용).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

# project root
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _check(name: str, ok: bool, detail: str = "") -> Dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def run_smoke() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    s0_hits: List[str] = []

    # ── 1) 핵심 모듈 import ──────────────────────────────────────────
    try:
        from trade.strategy.scenario.types import ZoneScenario, WATCH, ENTER_1
        from trade.manage.scenario_inherit import inherit_from_queue_rec
        from trade.strategy.scenario.observe_schema import (
            resolve_focus_symbols, build_decision_schema_fields,
        )
        from trade.strategy.scenario.fire import build_scenario_signal
        from trade.strategy.scenario import queue as sq
        from trade.strategy.strategies import s_fire_disposition
        checks.append(_check("import_scenario_stack", True))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("import_scenario_stack", False, repr(exc)))
        return {"ok": False, "checks": checks, "s0": s0_hits, "summary": "import fail"}

    try:
        disp = s_fire_disposition()
        checks.append(_check(
            "s_fire_hard_path_off",
            disp.get("hard_k_of_n_fire") is False,
            str(disp.get("status")),
        ))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("s_fire_hard_path_off", False, repr(exc)))

    # ── 2) focus 6 심볼 ─────────────────────────────────────────────
    focus = resolve_focus_symbols()
    checks.append(_check(
        "focus_symbols_count",
        len(focus) >= 4,
        f"n={len(focus)} {focus}",
    ))
    checks.append(_check(
        "focus_includes_btc",
        "BTCUSDT" in focus,
        str(focus),
    ))

    # ── 3) decision 스키마 키 ────────────────────────────────────────
    dec = build_decision_schema_fields({
        "side": "long", "enter1": 100.0, "sl": 97.0, "tp1": 110.0,
        "trade_style": "swing", "scenario_type": "breakout_retest_long",
        "queue_state": "WATCH", "confirm_mode": "retest_reclaim",
        "leg_policy": "single", "strategy_id": "B_breakout_day",
    })
    need = {"archetype", "trade_style", "sl_basis", "planned_rr", "confirm_result"}
    checks.append(_check(
        "decision_schema_keys",
        need.issubset(set(dec.keys())) and dec.get("planned_rr") is not None,
        str({k: dec.get(k) for k in need}),
    ))

    # ── 4) 오프라인 큐 enqueue → 상태전이 (주문 0) ───────────────────
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        sq._STATE_PATH = tdp / "scenario_queue.json"
        sq._LOCKFILE = tdp / "scenario_queue.lock"
        sq._COOLDOWN_PATH = tdp / "scenario_cooldown.json"
        sq._JOURNAL_PATH = tdp / "scenario_transitions.jsonl"
        try:
            scn = ZoneScenario(
                symbol="BTCUSDT", side="long", engine="TrendPullback",
                enqueue_ts="", target_lo=98.0, target_hi=100.0, atr=1.0,
                enter1=100.0, structural_sl=97.0, tp=110.0,
                trade_style="day", density=1, leg_policy="single",
                entry_mode="limit", confirm_mode="zone_touch",
                scenario_type="", strategy_id="A_pullback_swing",
            )
            out = sq.enqueue_scenario(scn)
            checks.append(_check("enqueue_ok", out is not None, str(getattr(out, "scenario_id", None))))
            # mark far → WATCH stay or approach; mark touch → ENTER
            rec = scn.as_dict()
            rec["state"] = WATCH
            rec["ttl_min"] = 240.0
            ns, ab = sq._next_state(
                {**rec, "state": "APPROACH_CONFIRM"},
                mark=100.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=None,
            )
            # zone_touch APPROACH + mark at enter1 → ENTER_1
            ok_trans = ns in (ENTER_1, "ENTER_1", "APPROACH_CONFIRM", WATCH)
            checks.append(_check("queue_transition", ok_trans, f"to={ns} ab={ab}"))
            # fire signal adapter (no order)
            rec2 = {**rec, "state": ENTER_1, "scenario_id": "smoke1", "decision_id": "dsmoke"}
            sig = build_scenario_signal(rec2, "leg1", 100.0)
            # 2026-07-16: zone funnel 폐기 — sl_basis 라벨 "zone_scenario" →
            # own_level / scenario_structural (fire.py:305). scenario_type="" 인 이
            # 스모크 rec 은 "scenario_structural" 로 스탬프된다.
            checks.append(_check(
                "fire_signal",
                sig is not None and getattr(sig, "sl_basis", "") == "scenario_structural",
                f"sig={sig is not None} sl_basis={getattr(sig, 'sl_basis', None)}",
            ))
            # manage inherit
            inh = inherit_from_queue_rec(rec2)
            checks.append(_check(
                "manage_inherit",
                inh.structural_invalidation == 97.0,
                str(inh.structural_invalidation),
            ))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("offline_queue_path", False, repr(exc)))

    # ── 5) S0 정적 점검 (safety_invariant_check) ───────────────────
    try:
        import subprocess
        r = subprocess.run(
            [sys.executable, str(_ROOT / "scripts/diagnostics/safety_invariant_check.py"),
             "--paths",
             "trade/strategy/scenario",
             "trade/manage/scenario_inherit.py",
             "trade/entry/executor.py"],
            cwd=str(_ROOT), capture_output=True, text=True, timeout=60,
        )
        out = (r.stdout or "") + (r.stderr or "")
        ok_s = r.returncode == 0 and "PASS" in out
        checks.append(_check("safety_invariant", ok_s, out[-300:]))
        if not ok_s:
            s0_hits.append("safety_invariant_check non-PASS")
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("safety_invariant", False, repr(exc)))
        s0_hits.append(f"safety_check_error:{exc!r}")

    # ── 6) mainnet order domain 정적 스캔 (scenario 한정; 리터럴 조립으로 self-flag 회피)
    ban = (
        "fapi.binance.com" + "/fapi/v1/order",
        "api.binance.com" + "/api/v3/order",
    )
    scoped = [
        _ROOT / "trade/strategy/scenario",
        _ROOT / "trade/manage/scenario_inherit.py",
    ]
    found_ban = []
    for path in scoped:
        if path.is_file():
            files = [path]
        else:
            files = list(path.rglob("*.py"))
        for fp in files:
            try:
                txt = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for b in ban:
                if b in txt:
                    found_ban.append(f"{fp.name}:banned_host")
    checks.append(_check("no_mainnet_order_endpoint_in_scope", not found_ban, str(found_ban[:3])))
    if found_ban:
        s0_hits.extend(found_ban)

    ok_all = all(c["ok"] for c in checks) and not s0_hits
    return {
        "ok": ok_all,
        "checks": checks,
        "s0": s0_hits,
        "focus": list(focus),
        "summary": "PASS" if ok_all else "FAIL",
        "gate": "A-G0_paper_smoke",
    }


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A-G0 pipeline paper smoke")
    ap.add_argument("--json", action="store_true", help="JSON stdout")
    args = ap.parse_args(argv)
    # isolate: never touch live queue
    os.environ.setdefault("CRYPTO_SCENARIO_COORD_OBSERVE", "1")
    result = run_smoke()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"[A-G0 paper smoke] {result['summary']}")
        for c in result["checks"]:
            mark = "OK" if c["ok"] else "FAIL"
            print(f"  [{mark}] {c['name']}: {c.get('detail', '')}")
        if result["s0"]:
            print("  S0 hits:", result["s0"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
