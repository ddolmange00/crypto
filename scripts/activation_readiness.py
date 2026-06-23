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
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = ROOT / "reports" / "trade_journal.jsonl"
LOG_PATH = os.environ.get("CRYPTO_LOG_FILE", "/tmp/cryptobot.log")
READY_MIN_N = 30  # 프로젝트 cohort 관례(enforce_ready)와 동일

# 로그로만 나가는 observe 마커(journal 아님) — 2026-06-07 검증: 이 게이트들은 engine/position/risk
# 경로에서 logger.info 로 관측신호를 낸다. activation 추적이 journal 만 보면 영원히 0 으로 오인 →
# 로그도 카운트한다. ⚠️ 로그는 세션 스코프(재시작 시 회전) → "현재 세션" 표본. journal=누적.
_LOG_MARKERS = {
    "rvol_tod_observe": "rvol_tod_observe",                 # D3 (engine-evaluate, pre-gate)
    "session_dynamic_observe": "session_dynamic_observe",   # D4 (per-scan, changed 시만)
    "exit_vol_chandelier": r"\[exit_vol\] chandelier",      # D6 (position 경로)
    "exit_vol_partial": r"\[exit_vol\] partial",            # D6
    "exit_vol_maxhold": r"\[exit_vol\] max_hold",           # D6
    "d8_observe_would_tighten": "d8_observe_would_tighten", # D8 (regime OFF 시만)
}

# 게이트별 "0 표본"의 구조적 사유 — dormant ≠ broken 을 구분(2026-06-07 end-to-end 검증).
# fill_gated: executor 경로(체결 0 → 0). position_gated: position monitor(오픈 0 → 0).
# regime_gated: macro regime OFF 일 때만. pre_gate: 체결 무관 상시 수집.
_DORMANCY = {
    "vol_target_sizing": "fill_gated", "confluence_boost": "fill_gated",
    "vol_of_vol_freeze_observe": "fill_gated", "regime_engine_gate_observe": "fill_gated",
    "rvol_tod_observe": "pre_gate", "session_dynamic_observe": "pre_gate(changed-only)",
    "exit_vol_chandelier": "position_gated", "exit_vol_partial": "position_gated",
    "exit_vol_maxhold": "position_gated", "d8_observe_would_tighten": "regime_gated",
}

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
    ("AB-0031 regime engine gate", "CRYPTO_REGIME_ENGINE_GATE_MODE", "regime_engine_gate_observe", 2),
    # AB-0030 confluence boost = R9(2026-06-23) observe 제거 → live 고정(CRYPTO_CONFLUENCE_BOOST_ENABLED) → 게이트 졸업.
    # AB-0028 vol-of-vol freeze = R9(2026-06-23) observe 제거 → live 고정(CRYPTO_VOL_OF_VOL_FREEZE_ENABLED) → 게이트 졸업.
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


def _count_log_markers() -> dict:
    """봇 로그에서 observe 마커 카운트(세션 스코프). 파일 없으면 모두 0."""
    counts = {k: 0 for k in _LOG_MARKERS}
    p = Path(LOG_PATH)
    if not p.exists():
        return counts
    pats = {k: re.compile(v) for k, v in _LOG_MARKERS.items()}
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                for k, rx in pats.items():
                    if rx.search(line):
                        counts[k] += 1
    except OSError:
        pass
    return counts


def build_report() -> dict:
    counts = _count_events()
    log_counts = _count_log_markers()

    def _obs(marker: str) -> int:
        """marker 표본수 = journal(누적) + log(세션) 중 해당 소스 값."""
        return counts.get(marker, 0) + log_counts.get(marker, 0)

    indep = [{"feature": f, "flag": fl, "mode": _env(fl, "off/0"),
              "on": _env(fl) not in ("", "0", "false", "off", "no")} for f, fl, _ in _INDEPENDENT]
    gates = []
    for label, flag, evt, seq in _GATES:
        n = _obs(evt)
        mode = _env(flag, "off")
        gates.append({
            "feature": label, "flag": flag, "mode": mode, "enforce_seq": seq,
            "observe_event": evt, "observe_count": n, "dormancy": _DORMANCY.get(evt, "?"),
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
        "observe_count": _obs("rvol_tod_observe"), "dormancy": _DORMANCY["rvol_tod_observe"],
        "note": "오프라인 시즌성 4.6x 측정됨. observe=compute+log(무변경), enforce=게이트 baseline 전환.",
    }
    d4 = {
        "feature": "AB-0027 D4 동적 세션",
        "enabled": _on("CRYPTO_SESSION_DYNAMIC_ENABLED"),
        "enforce": _on("CRYPTO_SESSION_DYNAMIC_ENFORCE"),
        "observe_signal": "log: session_dynamic_observe (would-change 델타)",
        "observe_count": _obs("session_dynamic_observe"), "dormancy": _DORMANCY["session_dynamic_observe"],
        "note": "정적 시계 ~20% 오류(아시아 폭증27%·US침체19%). 동적은 절대 BLOCK X(이벤트만). "
                "changed-only 로깅 → elevated+OFF mult 상쇄·downgrade-only 시 0(benign).",
    }
    # default ON (live downside-only) — module enabled() 와 동일 semantic.
    d5_on = _env("CRYPTO_VOL_TARGET_SIZING_ENABLED", "1") not in ("0", "false", "off", "no")
    d5 = {
        "feature": "AB-0027 D5 vol-targeting 사이징",
        "enabled": d5_on,
        "enforce": d5_on,   # R9: observe 제거 — enabled=live downside-only
        "observe_signal": "journal: vol_target_sizing (factor≠1.0 시)",
        "observe_count": _obs("vol_target_sizing"), "dormancy": _DORMANCY["vol_target_sizing"],
        "note": "vol_state 이산 리스크예산 배수. live 기본 downside-only(Q1 안전, size-up 별도 opt-in). confluence vol_state 중첩=의도된 보수레이어(R9).",
    }
    d6_mode = _env("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "off") or "off"
    d6 = {
        "feature": "AB-0027 D6 적응형청산(chandelier)",
        "enabled": d6_mode in ("observe", "enforce"),
        "enforce": d6_mode == "enforce",
        "observe_signal": "log [exit_vol] chandelier + response_log details.vol_state",
        "observe_count": _obs("exit_vol_chandelier"), "dormancy": _DORMANCY["exit_vol_chandelier"],
        "note": "trail mult vol 적응(panic wider/calm tighter). ⚠️ 방향 검증 핵심(observe). 하드클램프 [1.0,4.0]. slice 1만.",
    }
    d6p_mode = _env("CRYPTO_EXIT_VOL_PARTIAL_MODE", "off") or "off"
    d6p = {
        "feature": "AB-0027 D6 적응형청산(partial)",
        "enabled": d6p_mode in ("observe", "enforce"),
        "enforce": d6p_mode == "enforce",
        "observe_signal": "log [exit_vol] partial",
        "observe_count": _obs("exit_vol_partial"), "dormancy": _DORMANCY["exit_vol_partial"],
        "note": "TP1 pct vol 적응(panic 더 잠금/calm 덜, elevated 평균회귀 지지). 하드클램프 [0.10,0.99] runner 보존.",
    }
    d6m_mode = _env("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "off") or "off"
    d6m = {
        "feature": "AB-0027 D6 적응형청산(max-hold)",
        "enabled": d6m_mode in ("observe", "enforce"),
        "enforce": d6m_mode == "enforce",
        "observe_signal": "log [exit_vol] max_hold",
        "observe_count": _obs("exit_vol_maxhold"), "dormancy": _DORMANCY["exit_vol_maxhold"],
        "note": "panic/elevated 단축(노출↓). 치명방향(panic 연장) 2층 구조차단. downside-only 기본.",
    }
    d8 = {
        "feature": "AB-0027 D8 regime 리스크한도",
        "enabled": _on("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED"),
        "enforce": _on("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE"),
        "observe_signal": "log d8_observe_would_tighten (would_block)",
        "observe_count": _obs("d8_observe_would_tighten"), "dormancy": _DORMANCY["d8_observe_would_tighten"],
        "note": "risk-OFF 타이트닝(concurrent/single). TIGHTEN-ONLY(루즈닝 4중게이트). correlation 미터치. slice1만.",
    }
    return {"journal": str(JOURNAL), "log_path": LOG_PATH, "min_sample_n": READY_MIN_N,
            "independent_on": indep, "gates": gates, "rvol_tod": d3, "session_dynamic": d4,
            "vol_target": d5, "exit_vol_chandelier": d6, "exit_vol_partial": d6p,
            "exit_vol_maxhold": d6m, "d8_regime_limits": d8,
            "note": "enforce 승격 = n≥30(min sample) + 해당 cohort outcome 차등 확인(would-action 이 +EV). 한 번에 하나씩.",
            "ssot": "aibrain/state/ACTIVATION.md"}


def main() -> int:
    rep = build_report()
    if "--json" in sys.argv:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    print("=== AB-0026~0031 활성화 상태 (SSOT: aibrain/state/ACTIVATION.md) ===")
    print(f"journal: {rep['journal']}  | log: {rep['log_path']}  | min sample n≥{rep['min_sample_n']}")
    print("표본 = journal(누적) + log(현재 세션). dormancy: pre_gate=상시수집 / "
          "fill_gated=체결0→0 / position_gated=오픈0→0 / regime_gated=regime-OFF시만\n")
    print("[독립·검증분 — ON]")
    for r in rep["independent_on"]:
        print(f"  {'🟢' if r['on'] else '⚪'} {r['feature']:26s} {r['flag']}={r['mode']}")
    print("\n[서로 영향 게이트 — observe→enforce 순차]")

    def _ready_txt(g):
        if g.get("enforce_ready_hint"):
            return "✅ min-sample 충족 → outcome 검토 후 enforce"
        if g.get("enforce"):
            return "🔴 enforce(라이브)"
        if g.get("enabled", g.get("mode") == "observe"):
            dm = g.get("dormancy", "")
            if dm and dm not in ("pre_gate",) and g.get("observe_count", 0) == 0:
                return f"💤 dormant({dm}) — 표본0은 정상(버그아님)"
            return "⏳ 표본 누적 중"
        return "off"

    for g in rep["gates"]:
        print(f"  [{g['enforce_seq']}] {g['feature']:28s} mode={g['mode']:8s} "
              f"observe={g['observe_count']:4d} [{g.get('dormancy','?')}]  {_ready_txt(g)}")

    def _state(d):
        return ("enforce(라이브 적용)" if d["enforce"]
                else ("observe(compute+log, 무변경)" if d["enabled"] else "off"))
    order = [("4", "rvol_tod"), ("5", "session_dynamic"), ("6", "vol_target"),
             ("7", "exit_vol_chandelier"), ("8", "exit_vol_partial"),
             ("9", "exit_vol_maxhold"), ("10", "d8_regime_limits")]
    for num, key in order:
        d = rep[key]
        oc = d.get("observe_count", 0)
        dm = d.get("dormancy", "?")
        tail = _ready_txt({"enforce": d["enforce"], "enabled": d["enabled"],
                           "dormancy": dm, "observe_count": oc, "mode": "observe" if d["enabled"] else "off"})
        print(f"  [{num:>2}] {d['feature']:28s} {_state(d):26s} observe={oc:4d} [{dm}] {tail}")
        print(f"      관측신호: {d['observe_signal']}")
    print(f"\n{rep['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
