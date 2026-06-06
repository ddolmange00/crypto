#!/usr/bin/env python3
"""AB-0026~0031 활성화 readiness 체커 (observe→enforce 순차 승격 추적).

어느 세션이든(주인님이 잊으셔도) 한 명령으로 "지금 무엇이 ON/observe 중이고, 관측 게이트의
enforce 승격 조건(cohort n≥30)이 충족됐는지"를 본다.

사용: python3 scripts/activation_readiness.py [--json]

데이터: reports/trade_journal.jsonl (게이트 observe 이벤트가 append 되는 곳).
권위: aibrain/state/ACTIVATION.md (정책·순서·조건의 SSOT). 이 스크립트는 그 뷰.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = ROOT / "reports" / "trade_journal.jsonl"
READY_MIN_N = 30  # 프로젝트 cohort 관례(enforce_ready)와 동일

# 독립·검증분 (ON) — engine_name/journal 로 귀속 가능, 즉시 활성.
_INDEPENDENT = [
    ("D1 vol-state factor", "CRYPTO_VOL_STATE_ENABLED", "1"),
    ("D2 funding_extreme",  "CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", "1"),
    ("E10 VWAPBandReversion", "CRYPTO_VWAP_BAND_REVERSION_ENABLED", "1"),
    ("E4 NakedPOCRevisit",  "CRYPTO_NAKED_POC_ENABLED", "1"),
    ("E7 BasisExtremeFade", "CRYPTO_BASIS_EXTREME_FADE_ENABLED", "1"),
    ("E7 basis_pct wiring", "CRYPTO_BASIS_WIRING_ENABLED", "1"),
]
# 서로 영향 게이트 (observe→enforce 순차). (label, mode_flag, observe_event_type, enforce_seq)
_GATES = [
    ("AB-0028 vol-of-vol freeze", "CRYPTO_VOL_OF_VOL_FREEZE_MODE", "vol_of_vol_freeze_observe", 1),
    ("AB-0031 regime engine gate", "CRYPTO_REGIME_ENGINE_GATE_MODE", "regime_engine_gate_observe", 2),
    ("AB-0030 confluence boost",  "CRYPTO_CONFLUENCE_BOOST_MODE", "confluence_boost", 3),
]
# D3 RVOL-tod 는 engine-evaluate 레벨 게이트 → observe 신호가 trade_journal 이 아니라 로그
# (rvol_tod_observe). 2-플래그(ENABLED/ENFORCE) 상태만 표시(표본은 봇 로그 grep 으로 검토).


def _load_env_file() -> dict:
    """.env 파일 직접 파싱 — 봇이 실제 쓸 값(standalone 세션엔 os.environ 미주입)."""
    out: dict = {}
    envf = ROOT / ".env"
    if not envf.exists():
        return out
    for line in envf.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.split("#", 1)[0].strip()
    return out


_ENV_FILE = _load_env_file()


def _env(name: str, default: str = "") -> str:
    # os.environ 우선(런타임 override), 없으면 .env 파일값.
    return (os.environ.get(name) or _ENV_FILE.get(name, default)).strip()


def _count_events() -> dict:
    counts: dict = {}
    if not JOURNAL.exists():
        return counts
    with JOURNAL.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("event_type") or ev.get("type") or ""
            if t:
                counts[t] = counts.get(t, 0) + 1
    return counts


def build_report() -> dict:
    counts = _count_events()
    indep = [{"feature": f, "flag": fl, "mode": _env(fl, "off/0"),
              "on": _env(fl) not in ("", "0", "false", "off", "no")} for f, fl, _ in _INDEPENDENT]
    gates = []
    for label, flag, evt, seq in _GATES:
        n = counts.get(evt, 0)
        mode = _env(flag, "off")
        gates.append({
            "feature": label, "flag": flag, "mode": mode, "enforce_seq": seq,
            "observe_event": evt, "observe_count": n,
            "min_sample_met": n >= READY_MIN_N,
            "enforce_ready_hint": (n >= READY_MIN_N and mode == "observe"),
        })
    gates.sort(key=lambda g: g["enforce_seq"])
    def _on(flag: str) -> bool:
        return _env(flag) not in ("", "0", "false", "off", "no")
    d3 = {
        "feature": "AB-0027 D3 RVOL time-of-day",
        "enabled": _on("CRYPTO_RVOL_TOD_ENABLED"),
        "enforce": _on("CRYPTO_RVOL_TOD_ENFORCE"),
        "observe_signal": "log: rvol_tod_observe (engine-evaluate 레벨 → trade_journal 아님)",
        "note": "오프라인 시즌성 4.6x 측정됨. observe=compute+log(무변경), enforce=게이트 baseline 전환.",
    }
    d4 = {
        "feature": "AB-0027 D4 동적 세션",
        "enabled": _on("CRYPTO_SESSION_DYNAMIC_ENABLED"),
        "enforce": _on("CRYPTO_SESSION_DYNAMIC_ENFORCE"),
        "observe_signal": "log: session_dynamic_observe (would-change 델타)",
        "note": "정적 시계 ~20% 오류(아시아 폭증27%·US침체19%). 동적은 절대 BLOCK X(이벤트만).",
    }
    d5_mode = _env("CRYPTO_VOL_TARGET_SIZING_MODE", "off") or "off"
    d5 = {
        "feature": "AB-0027 D5 vol-targeting 사이징",
        "enabled": d5_mode in ("observe", "enforce"),
        "enforce": d5_mode == "enforce",
        "observe_signal": "journal: vol_target_sizing (factor≠1.0 시)",
        "note": "vol_state 이산 리스크예산 배수. enforce 기본 downside-only(Q1 안전). ⚠️ enforce 전 confluence vol_state 중첩 재조정.",
    }
    return {"journal": str(JOURNAL), "min_sample_n": READY_MIN_N,
            "independent_on": indep, "gates": gates, "rvol_tod": d3, "session_dynamic": d4,
            "vol_target": d5,
            "note": "enforce 승격 = n≥30(min sample) + 해당 cohort outcome 차등 확인(would-action 이 +EV). 한 번에 하나씩.",
            "ssot": "aibrain/state/ACTIVATION.md"}


def main() -> int:
    rep = build_report()
    if "--json" in sys.argv:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    print("=== AB-0026~0031 활성화 상태 (SSOT: aibrain/state/ACTIVATION.md) ===")
    print(f"journal: {rep['journal']}  | min sample n≥{rep['min_sample_n']}\n")
    print("[독립·검증분 — ON]")
    for r in rep["independent_on"]:
        print(f"  {'🟢' if r['on'] else '⚪'} {r['feature']:26s} {r['flag']}={r['mode']}")
    print("\n[서로 영향 게이트 — observe→enforce 순차]")
    for g in rep["gates"]:
        ready = "✅ min-sample 충족 → outcome 검토 후 enforce" if g["enforce_ready_hint"] else (
            "⏳ 표본 누적 중" if g["mode"] == "observe" else f"mode={g['mode']}")
        print(f"  [{g['enforce_seq']}] {g['feature']:28s} mode={g['mode']:8s} "
              f"observe={g['observe_count']:4d}  {ready}")
    def _state(d):
        return ("enforce(라이브 적용)" if d["enforce"]
                else ("observe(compute+log, 무변경)" if d["enabled"] else "off"))
    d3 = rep["rvol_tod"]
    print(f"  [4] {d3['feature']:28s} {_state(d3)}")
    print(f"      관측신호: {d3['observe_signal']}")
    d4 = rep["session_dynamic"]
    print(f"  [5] {d4['feature']:28s} {_state(d4)}")
    print(f"      관측신호: {d4['observe_signal']}")
    d5 = rep["vol_target"]
    print(f"  [6] {d5['feature']:28s} {_state(d5)}")
    print(f"      관측신호: {d5['observe_signal']}")
    print(f"\n{rep['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
