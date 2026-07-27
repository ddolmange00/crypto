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
    # B6 감사 S1 (2026-07-27): continuation_break 의 obstacle 판독 2곳(long/short)은 role-파티션
    # 착시(진짜 held break 가 SUPPORT 로 재라벨돼 dead)라 role-agnostic ``levels_between`` 몸통
    # 관통 판정으로 대체 — nearest_* 호출 6 → 4.
    "manage/barrier_facts.py": 4,
}
# S6: barrier_facts 는 위 4곳(심판-대상, 미필터)에 더해 위치-앵커 호출 2곳을 갖는다 —
# pyramid_structure_reads 의 retest_level_band (포지션 뒤 구조 밴드, long/short). 심판은 소비자
# (adds._structural_retest_hold, 닫힌 M3 봉 2개)가 하지만 밴드 자체는 위치 앵커라 필터 대상.
_MIXED_CONSUMERS = {
    "manage/barrier_facts.py": (2, 4),
}
# 무기 blueprint 는 이제 nearest_* 를 전혀 쓰지 않는다 — TP 목표 선택은 비용 하한을 가진 공유
# 프리미티브(scenario/geometry_primitives/structural_target.py)가 SSOT 다. 여기 무기가 다시
# 나타나면 누군가 그 프리미티브를 우회한 것이다.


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
        **_MIXED_CONSUMERS,
    }
    assert sites == expected, (
        "nearest_support/nearest_resistance 호출부가 바뀌었습니다. 새 호출부는 "
        "levels/query.py 의 STRUCTURAL_MIN_TIMEFRAME 주석 기준으로 위치-앵커(필터)인지 "
        "심판-대상/진입-기하(미필터)인지 판정해 위 표에 등록하십시오.\n"
        f"실제={sites}\n기대={expected}"
    )


def test_weapon_blueprints_never_select_targets_without_the_cost_floor():
    """무기가 TP 목표를 직접 고르면(비용 하한 우회) 여기서 잡는다.

    2026-07-26 실측: 무기 9개가 같은 "진입 너머 최근접 레벨" 코드를 복제했고, 그 결과 라이브에서
    선택된 TP1 12건 중 **7건이 왕복 수수료(0.08%)보다 가까웠다** — 정확히 맞아도 손실인 목표.
    선택 로직은 structural_target 프리미티브로 통합됐다. 후보를 방향으로 거르는 것은 무기가 계속
    소유하지만(무기마다 진입 밴드 기준이 다름), **고르는 것**은 프리미티브만 한다.
    """
    offenders = []
    for path in (_SRC / "weapons").rglob("blueprint.py"):
        text = path.read_text(encoding="utf-8")
        picks = ("min(candidates, key" in text or "max(candidates, key" in text
                 or "min(targets, key" in text or "max(targets, key" in text)
        if picks:
            offenders.append(str(path.relative_to(_SRC)))
    assert offenders == [], (
        "무기가 목표를 직접 고르고 있습니다 — nearest_target_clearing_cost 를 쓰십시오: "
        f"{offenders}"
    )
