"""scripts/viz/build_cryptoplan.py — D08-b(C00-09): --check 3종 · 진행률 3배지 · T/ID 링크 · crate 지도 · --json."""
import json
import re

import pytest

from scripts.viz import build_cryptoplan as bc

TICK_IDS = {10: ["I20", "I20-b"], 20: ["I21"], 30: ["I23"], 40: ["I24"], 50: ["I26"],
            60: ["I28"], 70: ["I30"], 80: ["I31"], 90: ["I33"], 100: ["I35"]}
SUMMARY = re.compile(r"^parse_failures=(\d+) evidence_missing=(\d+) state_mismatch=(\d+)$")


def _checks(tick):
    owned = ["C%02d-%02d" % (tick, i + 1) for i in range(len(TICK_IDS[tick]))]
    return owned, "C%02d-%02d" % (tick, len(owned) + 1)


def _docs(rows=None, states=None, heading_tick=None):
    """서로 맞는 PLAN.md · plan 원문 한 벌. rows = {눈금: §1 상태}, states = {ID: §2 상태 칸}."""
    rows, states, heading_tick = rows or {}, states or {}, heading_tick or {}
    r1 = ["| %d%% | 눈금 %d | %s | T01 T112c | %s |" % (t, t, " · ".join(ids), rows.get(t, "⬜"))
          for t, ids in TICK_IDS.items()]
    r2 = ["| D08 | 0 | 설계 동결 | — | C00-01~03 | %s |" % states.get("D08", "🟡 C00-03(D08-b)만 열림"),
          "| D08-b | 0 | 생성기 | D08 | C00-03 | %s |" % states.get("D08-b", "⬜")]
    for t, ids in TICK_IDS.items():
        for token, cid in zip(ids, _checks(t)[0], strict=True):
            r2.append("| %s | %d | 작업 %s | D08 | %s | %s |" % (token, t, token, cid, states.get(token, "⬜")))
    plan = "\n".join([
        "# PLAN", "", "## 0. 큰 그림", "", "| 목표 | 완성 기준 | 귀속 ID |", "|---|---|---|", "| G1 | 동결 | D08 |", "",
        "## 1. 진행률", "", "| 눈금 | 이름 | 포함 ID | 수용 게이트 | 상태 |", "|---|---|---|---|---|", *r1, "",
        "## 2. 작업 ID", "", "| ID | 눈금 | 작업 | 선행 | 수용 | 상태 |", "|---|---|---|---|---|---|", *r2, "",
        "## 3. 대표님 결정 대기", "", "| ID | 항목 | 내용 |", "|---|---|---|", "| OWN-H | 생성기 | 승인 대기 |", "",
        "## 4. 안전 경계", "",
    ])
    gates = []
    for i, (t, ids) in enumerate(TICK_IDS.items(), start=1):
        owned, common = _checks(t)
        groups = " · ".join("%s(%s)" % (tok, cid) for tok, cid in zip(ids, owned, strict=True))
        gates += ["### §1-%d %d%% — 눈금 %d" % (i, t, t), "| 항목 | 내용 |", "|---|---|",
                  "| 포함 ID · check | %s · 공통 %s(⑦ 회귀). n = %d |" % (groups, common, len(owned) + 1), ""]
    heads = ["### D08 · 설계 동결 (0%)", "", "### D08-b · 생성기 v3 (0% 열린 항목)", ""]
    for t, ids in TICK_IDS.items():
        heads += ["### %s · 작업 (%d%%)" % (tok, heading_tick.get(tok, t)) for tok in ids] + [""]
    detail = "\n".join([
        "# plan", "", "## §0. 진행률", "", "### §0-3 식",
        "  | 눈금 | %s |" % " | ".join(str(t) for t in TICK_IDS), "  |%s" % ("---|" * 11),
        "  | n | %s |" % " | ".join(str(len(_checks(t)[0]) + 1) for t in TICK_IDS), "",
        "### §0-4 %를 올리지 않는 것", "", "## §1. 체크포인트 게이트", "",
        "### §1-0 0% 시작점 — 설계 동결 (D08)", "| check | 내용 | 소유 |", "|---|---|---|",
        "| C00-01 | a | D08 |", "| C00-02 | b | D08 |", "| C00-03 | 생성기 | **D08-b(열린 항목)** |", "",
        *gates, "## §2. ID 상세", "", *heads, "## §3. 산출물", "",
    ])
    return plan, detail


def _model(tmp_path, status=None, **kw):
    plan, detail = _docs(**kw)
    return bc.build_progress(plan, detail, "", status, tmp_path)


def _counts(model):
    return tuple(len(model["issues"][k]) for k in bc.CHECK_KINDS)


def test_consistent_docs_have_no_findings_and_three_separate_badges(tmp_path):
    model = _model(tmp_path, status="- **현재**: 진행률 0%(설계 동결 시작점)")
    assert _counts(model) == (0, 0, 0), model["issues"]
    badges = model["badges"]
    assert badges["platform"]["label"] == "0% (다음 눈금 0/3)"
    assert badges["design"] == {"g": 2, "n": 3, "open": ["C00-03"], "label": "설계 2/3"}  # `C00-03…만 열림`
    assert badges["economics"] == {"M0": "NOT_RUN", "M1": "NOT_RUN", "M2": "NOT_RUN", "M3": "NOT_RUN"}  # I33 ⬜
    assert [r["pct"] for r in model["rungs"]] == list(range(10, 101, 10))
    assert model["decisions_pending"] == [{"id": "OWN-H", "title": "생성기", "text": "승인 대기"}]


def test_platform_pct_is_done_rows_over_ten_and_green_checks_are_display_only(tmp_path):
    (tmp_path / "pipeline" / "results").mkdir(parents=True)
    (tmp_path / "pipeline" / "results" / "session_x.md").write_text("증거", encoding="utf-8")
    done = "완료 · `session_x.md`"
    model = _model(
        tmp_path, status="- **현재**: 진행률 20%", rows={10: "완료", 20: "완료", 30: "🟡"},
        states={"I20": done, "I20-b": done, "I21": done, "I23": "🟡 C30-01 green"},
    )
    assert _counts(model) == (0, 0, 0), model["issues"]
    assert model["platform_pct"] == 20  # 완료 2행 ÷ 10 — 다음 눈금 green 1건은 %에 가산 0
    assert model["badges"]["platform"]["label"] == "20% (다음 눈금 1/2)"
    assert model["rungs"][0]["detail"]["g"] == 3  # 행 완료 = 공통 check 포함 전량 green


def test_evidence_missing_for_done_without_existing_session_file(tmp_path):
    rows = {10: "🟡"}
    assert _counts(_model(tmp_path, rows=rows, states={"I20": "완료"})) == (0, 1, 0)
    cited_absent = _model(tmp_path, rows=rows, states={"I20": "완료 · `session_absent.md`"})
    assert _counts(cited_absent) == (0, 1, 0)
    assert "session_absent.md" in cited_absent["issues"]["evidence_missing"][0]


@pytest.mark.parametrize(
    "kw",
    [
        {"rows": {30: "⬜"}, "states": {"I23": "🟡"}},  # 행 미착수 ↔ ID 진행
        {"rows": {10: "완료"}, "states": {"I20": "완료 · `session_x.md`"}},  # 행 완료 ↔ I20-b ⬜
        {"heading_tick": {"I24": 50}},  # PLAN §2 눈금 40 ↔ plan §2 헤딩 50%
        {"rows": {10: "🟡"}, "states": {"I20": "🟡 C10-01 green", "I20-b": "🟡 C10-01 red"}},  # 같은 check green·red
        {"rows": {10: "🟡"}, "states": {"I20": "🟡 C10-02 green"}},  # I20-b ⬜ 인데 그 check green
        {"status": "- **현재**: 진행률 30%"},  # STATUS 커서 ↔ PLAN §1 계산
    ],
)
def test_each_cross_document_state_disagreement_is_one_mismatch(tmp_path, kw):
    (tmp_path / "pipeline" / "results").mkdir(parents=True)
    (tmp_path / "pipeline" / "results" / "session_x.md").write_text("증거", encoding="utf-8")
    assert _counts(_model(tmp_path, **kw))[2] == 1


def test_checkmark_instead_of_done_word_is_a_parse_failure(tmp_path):
    model = _model(tmp_path, rows={10: "✅"})
    assert _counts(model)[0] >= 1
    assert any("`완료`" in item for item in model["issues"]["parse_failures"])


def test_economics_reads_only_recorded_verdicts_of_the_owner_row(tmp_path):
    model = _model(tmp_path, rows={90: "🟡"}, states={"I33": "🟡 M0 PASS · M1 PENDING_FORWARD(41/390일)"})
    assert _counts(model) == (0, 0, 0), model["issues"]
    assert model["badges"]["economics"] == {"M0": "PASS", "M1": "PENDING_FORWARD(41/390일)", "M2": None, "M3": None}


def test_t_and_id_links_cover_three_digit_and_suffix_forms(monkeypatch):
    monkeypatch.setattr(bc, "T_ANCHORS", {"T05", "T112"})
    monkeypatch.setattr(bc, "PLAN_OPEN_IDS", {"I20-b": "", "I35": ""})
    t_html = bc.link_t_ids("T05 T112c T999 LAB-T12")
    assert '<a href="%s#T05">T05</a>' % bc.P_STRAT in t_html
    assert '<a href="%s#T112">T112c</a>' % bc.P_STRAT in t_html
    assert "T999" in t_html and "#T999" not in t_html and "#T12" not in t_html
    id_html = bc.link_plan_ids("I20-b · I35-a · LAB-R00 · I99")
    assert '<a href="%s#id-I20-b">I20-b</a>' % bc.P_PLAN in id_html
    assert '<a href="%s#id-I35">I35</a>-a' % bc.P_PLAN in id_html
    assert "#id-R00" not in id_html and "#id-I99" not in id_html


def test_crate_layout_follows_manifest_dependencies():
    crates = [{"name": "a", "deps": []}, {"name": "b", "deps": ["a"]}, {"name": "c", "deps": ["a", "b"]},
              {"name": "d", "deps": ["a"]}]
    assert bc.crate_layout(crates) == {"a": (0, 0), "b": (1, 0), "c": (2, 0), "d": (1, 1)}
    assert bc.reduced_edges(crates) == [("b", "a"), ("c", "b"), ("d", "a")]  # c→a 는 b 를 거쳐 닿는다
    with pytest.raises(ValueError):
        bc.crate_layout([{"name": "x", "deps": ["y"]}, {"name": "y", "deps": ["x"]}])


def test_check_writes_no_html_and_json_carries_progress_contract(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bc, "DOCS", tmp_path / "docs")
    out = tmp_path / "preview" / "progress.json"
    rc = bc.main(["--check", "--json", str(out)])
    summary = SUMMARY.match(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary, "요약 줄 형식"
    assert rc == (1 if any(int(n) for n in summary.groups()) else 0)
    assert not (tmp_path / "docs").exists()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert {"generated_at", "platform_pct", "badges", "rungs", "ids", "decisions_pending"} <= set(payload)
    assert set(payload["badges"]) == {"platform", "design", "economics"}
    assert payload["platform_pct"] == 10 * sum(1 for r in payload["rungs"] if r["status"] == "완료")
    assert {"id", "rung", "title", "status_text", "state"} == set(payload["ids"][0])


def test_default_run_still_writes_five_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "DOCS", tmp_path / "docs")
    assert bc.main([]) == 0
    assert sorted(p.name for p in (tmp_path / "docs").iterdir()) == sorted(name for name, *_ in bc.PAGES)
