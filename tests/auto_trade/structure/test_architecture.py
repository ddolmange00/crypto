import re
from pathlib import Path


LEVELS_ROOT = Path("00_auto_trade/src/auto_trade/structure")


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
# 분류 기준(SSOT = structure/query.py 의 STRUCTURAL_MIN_TIMEFRAME 주석):
#   FILTERED   = 레벨을 **위치 앵커**로만 쓰는 곳(심판하는 봉이 없음)
#   UNFILTERED = 마이크로 봉이 레벨을 **심판**하거나(돌파·거절·M3 ATR room), 진입 기하(target)라
#                별도 슬라이스인 곳
_SRC = Path("00_auto_trade/src/auto_trade")

_FILTERED_CONSUMERS = {
    "position/payoff.py": 2,     # runner_trail_stop 트레일 앵커 (long/short)
    "position/evidence.py": 2,   # _structure_evidence conviction 입력 (support/resistance)
}
_UNFILTERED_CONSUMERS = {
    # M3 봉·M3 ATR 이 레벨을 심판한다 -> 레벨만 H1 로 올리면 자·피심판자 스케일이 어긋난다.
    # B6 감사 S1 (2026-07-27): continuation_break 의 obstacle 판독 2곳(long/short)은 role-파티션
    # 착시(진짜 held break 가 SUPPORT 로 재라벨돼 dead)라 role-agnostic ``levels_between`` 몸통
    # 관통 판정으로 대체 — nearest_* 호출 6 → 4.
    "position/barrier_facts.py": 4,
}
# S6: barrier_facts 는 위 4곳(심판-대상, 미필터)에 더해 위치-앵커 호출 2곳을 갖는다 —
# pyramid_structure_reads 의 retest_level_band (포지션 뒤 구조 밴드, long/short). 심판은 소비자
# (adds._structural_retest_hold, 닫힌 M3 봉 2개)가 하지만 밴드 자체는 위치 앵커라 필터 대상.
_MIXED_CONSUMERS = {
    "position/barrier_facts.py": (2, 4),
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
            rel = path.relative_to(_SRC).as_posix()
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
        "structure/query.py 의 STRUCTURAL_MIN_TIMEFRAME 주석 기준으로 위치-앵커(필터)인지 "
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
    for path in (_SRC / "strategies").rglob("blueprint.py"):
        text = path.read_text(encoding="utf-8")
        picks = ("min(candidates, key" in text or "max(candidates, key" in text
                 or "min(targets, key" in text or "max(targets, key" in text)
        if picks:
            offenders.append(str(path.relative_to(_SRC)))
    assert offenders == [], (
        "무기가 목표를 직접 고르고 있습니다 — nearest_target_clearing_cost 를 쓰십시오: "
        f"{offenders}"
    )


# ── TP 앵커 kind 계약: 생산자 유니버스 × 무기 소비 표 (B6 감사 이월, 2026-07-28) ──────
#
# ``build_level_book`` 이 S/R role 로 방출하는 kind 는 오늘 {VPVR_HVN, SWING} 뿐이다 — POC/LVN 은
# role=NODE 로 ``nodes`` 에만 실린다(levels/book.py). 무기 blueprint 의 TP 목표 후보는 이 S/R
# 표면(``level_book.supports/resistances``)을 직접 순회하므로, 여기에 새 kind 가 실리는 순간
# (DC-8 백로그: SESSION/ROUND/AVWAP/PROJECTED_LIQUIDATION) **kind 를 거르지 않는 무기 10종의 TP
# 앵커가 무결정으로 그 kind 를 물기 시작한다** — book.py DC-3 주석이 명명한 잠복 결합(§3-J)이다.
# 아래 두 계약이 그 결합을 의사결정 게이트로 바꾼다: 생산자 유니버스가 넓어지면 이 테스트가 먼저
# 깨지고, 개발자는 소비 표의 무기 전수를 재판정해 **의도적으로** 표를 갱신해야 한다.
#
# 런타임 반쪽(실제 build_level_book 산출물의 kind 부분집합 검증)은 tests/auto_trade/structure/
# test_book_query.py 가 이 선언을 import 해 잠근다 — 생산·소비 쌍 + 소스·런타임 2층.

BOOK_SR_KINDS = {"VPVR_HVN", "SWING"}       # S/R role 로 방출되는 kind (TP 앵커 후보 표면)
BOOK_NODE_KINDS = {"VPVR_LVN", "VPVR_POC"}  # role=NODE 로만 방출 (S/R 표면 밖)

#: 무기별 TP 목표 후보의 kind 허용 계약: (허용, nearest_target_clearing_cost 호출 수).
#: "swing"  = 후보 comprehension 이 ``.kind is _LEVEL_KIND`` (= LevelKind.SWING) 로 거른다.
#: "any_sr" = 무필터 — 책의 S/R 표면 전부를 후보로 받는다(오늘 = VPVR_HVN + SWING).
#:            BOOK_SR_KINDS 가 넓어지면 이 10종이 재판정 대상이다.
_TP_ANCHOR_KIND_CONTRACT = {
    "A_pullback_swing": ("swing", 2),
    "B_breakout_day": ("swing", 2),
    "S_sweep_reversal_swing": ("swing", 2),
    "A5_htf_day_pullback": ("any_sr", 2),
    "A6_breakdown_short_swing": ("any_sr", 1),
    "BM2_vol_contraction_scalp": ("any_sr", 2),
    "BM3_day5m_transition_day": ("any_sr", 2),
    "L1_fvg_reclaim_day": ("any_sr", 2),
    "L3_trendline_bounce_day": ("any_sr", 2),
    "RF1_band_fade_scalp": ("any_sr", 2),
    "RF3_crowd_fade_scalp": ("any_sr", 2),
    "RF4_funding_fade_scalp": ("any_sr", 2),
    "RF6_lsr_flat_funding_scalp": ("any_sr", 2),
}


def test_level_book_names_exactly_the_declared_kind_universe():
    """levels/book.py 가 이름 짓는 LevelKind 리터럴 == 선언 유니버스 (생산자 쪽 잠금).

    한계(정직 표기): 이 잠금은 book.py 안에서 kind 를 **이름 짓는** 생산자를 잡는다. 완성된
    ``Level`` 객체를 통째로 반환하는 미래 생산자 모듈은 여기 안 걸리므로, 런타임 부분집합 검증
    (test_book_query.py)이 두 번째 층이다.
    """
    text = (LEVELS_ROOT / "book.py").read_text(encoding="utf-8")
    named = set(re.findall(r"LevelKind\.([A-Z_0-9]+)", text))
    assert named == BOOK_SR_KINDS | BOOK_NODE_KINDS, (
        "levels/book.py 의 kind 유니버스가 바뀌었습니다. 새 kind 를 S/R role 로 방출한다면 "
        "TP 앵커 소비 표(_TP_ANCHOR_KIND_CONTRACT)의 any_sr 무기 전수를 재판정한 뒤 "
        "BOOK_SR_KINDS/BOOK_NODE_KINDS 와 표를 함께 갱신하십시오.\n"
        f"실제={sorted(named)}\n선언={sorted(BOOK_SR_KINDS | BOOK_NODE_KINDS)}"
    )


def _tp_target_kind_admissions():
    """(weapon 폴더명) -> (kind 허용 분류, nearest_target_clearing_cost 호출 수)."""
    out = {}
    for path in (_SRC / "strategies").rglob("blueprint.py"):
        text = path.read_text(encoding="utf-8")
        calls = text.count("nearest_target_clearing_cost(")
        if not calls:
            continue
        filtered = bool(re.search(r"\.kind\s+is\s+_LEVEL_KIND", text))
        declared = re.search(r"_LEVEL_KIND\s*=\s*LevelKind\.([A-Z_0-9]+)", text)
        kind = declared.group(1).lower() if (filtered and declared) else "any_sr"
        out[path.parent.name] = (kind, calls)
    return out


def test_consumer_kind_sets_are_subsets_of_the_surface_they_read():
    """kind 집합 선언 ⊆ 그 쿼리가 실제로 읽는 표면의 kind (B6 이월 'POC nodes 사문' 판정 잠금).

    사문 기전: POC 는 role=NODE 로 ``book.nodes`` 에만 실리는데 manage 소비자 3곳이 S/R 쿼리의
    kinds 에 POC 를 선언(결코 매칭 안 됨), pattern_retest 는 반대로 nodes 스캔에 HVN 을 선언
    (nodes 엔 HVN 이 없음)했다. 죽은 멤버는 무해해 보여도 "선언이 실효를 말하지 않는" 드리프트
    (§3-J)다. 이 계약이 클래스째 잠근다 — POC 를 S/R 로 승격하려면 book.py 방출을 바꾸고
    (위 유니버스 테스트가 깨짐) 소비자 집합을 의도적으로 되넓히는 것이 절차다.
    """
    from auto_trade.position.barrier_facts import _MAJOR_BARRIER_KINDS
    from auto_trade.position.evidence import _MAJOR_ANCHOR_KINDS as _EVIDENCE_KINDS
    from auto_trade.position.payoff import _MAJOR_ANCHOR_KINDS as _PAYOFF_KINDS
    from auto_trade.setup.geometry_primitives.pattern_retest import _NODE_TARGET_KINDS

    sr_readers = {
        "payoff._MAJOR_ANCHOR_KINDS": _PAYOFF_KINDS,
        "evidence._MAJOR_ANCHOR_KINDS": _EVIDENCE_KINDS,
        "barrier_facts._MAJOR_BARRIER_KINDS": _MAJOR_BARRIER_KINDS,
    }
    for name, kinds in sr_readers.items():
        names = {kind.name for kind in kinds}
        assert names <= BOOK_SR_KINDS, f"{name} 에 S/R 표면 밖 kind: {names - BOOK_SR_KINDS}"
    node_names = {kind.name for kind in _NODE_TARGET_KINDS}
    assert node_names <= BOOK_NODE_KINDS, (
        f"pattern_retest._NODE_TARGET_KINDS 에 nodes 표면 밖 kind: {node_names - BOOK_NODE_KINDS}"
    )


def test_weapon_tp_anchor_kind_admission_is_declared():
    """무기 13종의 TP 후보 kind 허용이 위 표와 정확히 일치해야 한다 (소비자 쪽 잠금).

    새 무기가 프리미티브를 쓰기 시작하거나, 기존 무기의 후보 필터가 바뀌면 여기가 깨진다 —
    그 변경은 버그가 아니라 **선언 의무**다: 그 무기의 논지에 맞는 kind 허용을 판정해 표에
    등록하십시오. 런타임 실증(any_sr 이 실제로 VPVR 을 물고, swing 이 실제로 VPVR 을 건너뜀)은
    tests/auto_trade/strategies/weapons/test_tp_anchor_kind_contract.py 가 잠근다.
    """
    assert _tp_target_kind_admissions() == _TP_ANCHOR_KIND_CONTRACT, (
        "TP 목표 후보의 kind 허용이 표와 다릅니다. 후보 comprehension 의 kind 필터를 "
        "확인하고 _TP_ANCHOR_KIND_CONTRACT 를 의도적으로 갱신하십시오.\n"
        f"실제={_tp_target_kind_admissions()}"
    )
