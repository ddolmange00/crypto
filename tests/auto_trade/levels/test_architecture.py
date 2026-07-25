from pathlib import Path


LEVELS_ROOT = Path("00_auto_trade/src/auto_trade/levels")


def test_levels_package_does_not_read_environment_directly():
    offenders = []
    for path in LEVELS_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "os.getenv" in text or "os.environ" in text:
            offenders.append(str(path))
    assert offenders == []


def test_levels_package_has_no_broad_exception_pass():
    offenders = []
    for path in LEVELS_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "except Exception" in text and "pass" in text:
            offenders.append(str(path))
    assert offenders == []


# ── 구조 TF 필터: 어느 호출부가 걸고 어느 곳이 안 거는지 (2026-07-26) ──────────
#
# 검수 지적: "min_timeframe 을 반드시 넘겨야 하는 호출부를 열거하는 아키텍처 테스트가 없어서
# weapons blueprint 가 조용히 누락됐다." 그 드리프트를 여기서 잠근다. 새 소비자가 생기면 이
# 테스트가 먼저 깨지고, 개발자는 **의도적으로** 어느 쪽인지 선언하게 된다.
#
# 분류 기준(SSOT = levels/query.py 의 STRUCTURAL_MIN_TIMEFRAME 주석):
#   FILTERED   = 레벨을 **위치 앵커**로만 쓰는 곳(심판하는 봉이 없음)
#   UNFILTERED = 마이크로 봉이 레벨을 **심판**하거나(돌파·거절·M3 ATR room), 진입 기하(target)라
#                별도 슬라이스인 곳
_SRC = Path("00_auto_trade/src/auto_trade")

_FILTERED_CONSUMERS = {
    "manage/payoff.py": 2,     # runner_trail_stop 트레일 앵커 (long/short)
    "manage/evidence.py": 2,   # _structure_evidence conviction 입력 (support/resistance)
}
_UNFILTERED_CONSUMERS = {
    # M3 봉·M3 ATR 이 레벨을 심판한다 -> 레벨만 H1 로 올리면 자·피심판자 스케일이 어긋난다.
    "manage/barrier_facts.py": 6,
    # 시나리오 TP target 선택 = 진입 기하. 별도 슬라이스(§3-K 미완 항목으로 명시 추적).
    "weapons/A_pullback_swing/blueprint.py": 2,
    "weapons/S_sweep_reversal_swing/blueprint.py": 2,
}


def _nearest_call_sites():
    """(relative path) -> (필터 건 호출 수, 안 건 호출 수)."""
    out = {}
    for path in _SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        # 호출 단위로 세려면 인자 목록까지 봐야 한다(줄바꿈 래핑 있음).
        calls = []
        for marker in ("nearest_support(", "nearest_resistance("):
            start = 0
            while (idx := text.find(marker, start)) != -1:
                start = idx + len(marker)
                if text[max(0, idx - 4):idx].endswith("def "):
                    continue
                depth, end = 1, start
                while end < len(text) and depth:
                    depth += (text[end] == "(") - (text[end] == ")")
                    end += 1
                calls.append(text[start:end])
        if calls:
            rel = str(path.relative_to(_SRC))
            filtered = sum("min_timeframe=" in c for c in calls)
            out[rel] = (filtered, len(calls) - filtered)
    return out


def test_structural_filter_is_applied_to_exactly_the_declared_call_sites():
    sites = _nearest_call_sites()
    expected = {
        **{k: (v, 0) for k, v in _FILTERED_CONSUMERS.items()},
        **{k: (0, v) for k, v in _UNFILTERED_CONSUMERS.items()},
    }
    assert sites == expected, (
        "nearest_support/nearest_resistance 호출부가 바뀌었습니다. 새 호출부는 "
        "levels/query.py 의 STRUCTURAL_MIN_TIMEFRAME 주석 기준으로 위치-앵커(필터)인지 "
        "심판-대상/진입-기하(미필터)인지 판정해 위 표에 등록하십시오.\n"
        f"실제={sites}\n기대={expected}"
    )
