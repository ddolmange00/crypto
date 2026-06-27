#!/usr/bin/env python3
"""scripts/check_autonomy_state.py — 자가 진화 자율성 상태 자동 권고

매 세션 시작 시 메인 클로드가 호출하여 직전 세션에서 결정된
autonomy 레벨(L1/L3)을 자동 인지하고 행동 변경.

사용:
  python3 scripts/check_autonomy_state.py            # 현재 상태 표시 (전체)
  python3 scripts/check_autonomy_state.py --json     # JSON 출력
  python3 scripts/check_autonomy_state.py --short    # 1줄 요약 (세션 시작 알림용)
"""
import argparse
import json
from pathlib import Path
from datetime import timezone, timedelta

ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = ROOT / "data" / "autonomy_state.json"
KST = timezone(timedelta(hours=9))


def get_state() -> dict:
    if not STATE_PATH.exists():
        return {
            "level": "L1",
            "reason": "default (no history)",
            "trigger_ts": None,
            "history": [],
        }
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        return {
            "level": "L1",
            "reason": f"state load error: {e}",
            "trigger_ts": None,
            "history": [],
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--short", action="store_true",
        help="1줄 요약 (세션 시작 알림용)",
    )
    args = parser.parse_args()

    state = get_state()
    level = state.get("level", "L1")
    reason = state.get("reason", "default")
    trigger = state.get("trigger_ts")

    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0

    if args.short:
        if level == "L1":
            print("✅ Autonomy: L1 (자율 정정 활성)")
        elif level == "L3":
            print(f"⚠️ Autonomy: L3 (보수화) — {reason}")
            print("   메인 클로드 권고: 자율 정정 자제, 사용자 결정 우선")
        else:
            print(f"📊 Autonomy: {level} — {reason}")
        return 0

    # 전체 출력
    print("\n=== STOCKBOT_V2 Autonomy 상태 ===\n")
    print(f"현재 레벨: {level}")
    print(f"사유: {reason}")
    if trigger:
        print(f"트리거 시각: {trigger}")

    history = state.get("history", [])
    if history:
        print(f"\n최근 전환 이력 ({len(history)}건):")
        for h in history[-5:]:
            ts = str(h.get("ts", "?"))[:19]
            trans = h.get("transition", "?")
            acc = h.get("accuracy_pct", 0)
            reg = h.get("regression_pct", 0)
            print(
                f"  • {ts} — {trans} "
                f"(정확도 {acc:.1f}% / 회귀율 {reg:.1f}%)"
            )

    print("\n임계값:")
    print("  보수화 (L1→L3): 정확도 < 80% 또는 회귀율 > 20%")
    print("  복귀 (L3→L1): 정확도 ≥ 95% 그리고 회귀율 ≤ 5%")

    if level == "L3":
        print(
            "\n⚠️ **메인 클로드 권고**: "
            "자율 정정 자제, 사용자 결정 우선 (L3 보수화 모드)"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
